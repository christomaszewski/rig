"""Apply vehicle-local selections after ordinary Compose rendering and release pinning."""
from __future__ import annotations

import argparse
import copy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys

import yaml

from . import RigError, bake, dispatch
from .common import atomic_write_text, eprint, load_yaml, safe_component
from .manifest import project_name


def has_state(root):
    return bool(root and (Path(root) / "var/image-overrides/state.json").exists())


def _render(sensor, desc, env):
    try:
        proc = subprocess.run(dispatch.launcher_cmd(sensor, desc, "config"), cwd=desc.repo,
                              env=dispatch.instance_env(env, sensor, desc), capture_output=True,
                              text=True, timeout=30)
        if proc.returncode:
            raise RigError(f"{sensor.name}: cannot render Compose: {proc.stderr.strip()[:500]}")
        model = yaml.safe_load(proc.stdout)
    except (OSError, subprocess.TimeoutExpired, yaml.YAMLError) as exc:
        raise RigError(f"{sensor.name}: cannot render Compose: {exc}") from exc
    if not isinstance(model, dict) or not isinstance(model.get("services"), dict) or not model["services"]:
        raise RigError(f"{sensor.name}: launcher config did not produce Compose services")
    bake._require_images(model, sensor.name)
    bake._strip_build(model)
    bake._strip_profiles(model)
    return model


def _resolved_model(root, sensor, meta, model):
    """Use the artifact's pins, including bundle membership, before applying field selections."""
    from .image_catalog import canonical_ref
    bundle = meta.get("bundle") or {}
    pins = bundle.get("refs") or meta.get("images") or {}
    arch = (meta.get("target") or {}).get("arch")
    for component in model["services"].values():
        ref = component["image"]
        pinned = pins.get(ref) or pins.get(canonical_ref(ref))
        if bundle and not pinned and ref not in bundle.get("image_ids", {}):
            raise RigError(f"{sensor.name}: bundle does not contain {ref}")
        if pinned:
            component["image"] = pinned
        if bundle:
            component["pull_policy"] = "never"
        if arch:
            expected = "linux/" + arch
            requested = component.get("platform")
            if requested and requested not in (expected, expected + "/v8" if arch == "arm64" else expected):
                raise RigError(f"{sensor.name}: configured platform {requested} conflicts with {expected}")
            component["platform"] = expected
    return _generated_path(root, sensor.name, "base", model), model


def _generated_path(root, instance, kind, model):
    digest = hashlib.sha256(json.dumps(model, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return root / "var/image-overrides/compose" / safe_component(instance, what="instance") / f"{kind}-{digest}.yaml"


def materialize_model(path, model):
    """A content-addressed model remains available to inspect the prior container on rollback."""
    if path.exists():
        if load_yaml(path) != model:
            raise RigError(f"Compose model changed on disk: {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, yaml.safe_dump(model, sort_keys=False))


def base_model(root, manifest, descriptors, sensor, *, frozen=True):
    path = root / "compose" / safe_component(sensor.name, what="instance") / "docker-compose.yaml"
    meta = load_yaml(root / "metadata.yaml")
    if frozen and sensor.name in (meta.get("compose_only") or []):
        if not path.is_file():
            raise RigError(f"{sensor.name}: the baked Compose file is missing: {path}")
        model = load_yaml(path)
        bake._require_images(model, sensor.name)
        bundle = meta.get("bundle")
        if bundle:
            for ref in bake._service_images(model).values():
                if ref not in (bundle.get("image_ids") or {}):
                    raise RigError(f"{sensor.name}: frozen Compose references unbundled image {ref}")
        return path, model
    return _resolved_model(root, sensor, meta, _render(
        sensor, descriptors[sensor.service], dispatch.fleet_env(manifest, descriptors)))


def overlay_model(rows):
    return {"services": {key: {"image": row["effective_alias"], "pull_policy": "never"}
                         for key, row in rows.items()}}


def _compose_command(project, base, overlay, model, *, offline=False):
    compose = ["docker", "compose", "-p", project, "-f", str(base)]
    if overlay:
        compose.extend(["-f", str(overlay)])
    compose.extend(["up", "-d", "--no-build"])
    if offline:
        compose.extend(["--pull", "never"])
    volumes = bake._external_volume_names(model)
    if not volumes:
        return compose
    # All paths and volume arguments are quoted data in this tiny pre-start script.
    steps = ["docker volume create " + shlex.quote(v) + " >/dev/null" for v in volumes]
    steps.append("exec " + shlex.join(compose))
    return ["sh", "-ec", "\n".join(steps)]


def _launcher_pins(sensor, desc, env, original, base, rows, bundle):
    """Only a single desired ID per original reference is expressible by this launcher contract."""
    from .artifact_images import run_image_query
    from .image_catalog import canonical_ref
    from .runtime_images import _inspect, parse_inventory
    if "runtime-images" not in desc.verbs:
        return None

    def local_id(ref):
        if bundle:
            alias = bundle["refs"].get(ref) or bundle["refs"].get(canonical_ref(ref), ref)
            expected = bundle["image_ids"].get(alias)
            if not expected:
                raise RigError(f"{sensor.name}: bundle does not contain launcher image {ref}")
            accepted = bundle.get("accepted_ids", {}).get(alias, [expected])
            actual = _inspect(alias).get("image_id")
            if actual not in accepted:
                raise RigError(f"{sensor.name}: run ./load.sh to restore verified bundle image {alias}")
            return actual
        return _inspect(ref).get("image_id")

    info = parse_inventory(run_image_query(sensor, desc, env, verb="runtime-images"), instance=sensor.name)
    wanted = {}
    refs = bake._service_images(original)
    declared = set(info["images"])
    additional = declared.difference(refs.values())
    if not set(refs.values()).issubset(declared):
        raise RigError(f"{sensor.name}: launcher inventory omits a resolved Compose image")
    for key, ref in refs.items():
        row = rows.get(key)
        if row:
            image_id = row["effective_id"]
        else:
            image_id = local_id(base["services"][key]["image"])
            if not image_id:
                if additional:
                    raise RigError(f"{sensor.name}: load {base['services'][key]['image']} to pin the launcher images")
                return None
        if wanted.setdefault(ref, image_id) != image_id:
            if additional:
                raise RigError(f"{sensor.name}: launcher helpers and a split image reference require "
                               "a component-aware launcher")
            return None
    for ref in sorted(additional):
        image_id = local_id(ref)
        if not image_id:
            raise RigError(f"{sensor.name}: launcher also needs {ref}; load it before starting")
        wanted[ref] = image_id
    return json.dumps({"version": 1, "images": wanted})


@dataclass
class StartPlan:
    commands: dict
    baselines: dict
    rows: dict
    bundle: bool
    replicas: dict
    jobs: set


def prepare(root, manifest, descriptors, pairs, env, *, frozen=False, dry_run=False):
    """Preflight every selected override before creating containers or opening a run."""
    if not has_state(root):
        return None
    from . import field_images
    state = field_images.read_state(root)
    stored = state["selections"]
    selected = {s.name for s, _ in pairs}
    pending = (state.get("pending") or {}).get("instance")
    if pending in selected:
        raise RigError(f"{pending} has an interrupted image apply; use rig image apply or restore first")
    if not frozen and not selected.intersection(stored):
        return None
    meta = load_yaml(root / "metadata.yaml")
    bundle = bool(meta.get("bundle"))
    commands, baselines, effective, replicas = {}, {}, {}, {}
    jobs = set()
    for sensor, desc in pairs:
        if not (frozen or bundle or sensor.name in stored):
            path = root / "compose" / sensor.name / "docker-compose.yaml"
            if path.is_file():
                baselines[sensor.name] = bake._service_images(load_yaml(path))
            continue
        if frozen:
            if sensor.name not in (meta.get("compose_only") or []):
                raise RigError(f"{sensor.name}: no frozen Compose model in this deployment")
            path, model = base_model(root, manifest, descriptors, sensor)
        else:
            original = _render(sensor, desc, env)
            path, model = _resolved_model(root, sensor, meta, copy.deepcopy(original))
        rows = field_images.effective_rows(root, manifest, sensor.name, model) if sensor.name in stored else {}
        baselines[sensor.name] = bake._service_images(model)
        effective[sensor.name] = rows
        replicas[sensor.name] = {
            key: (service.get("deploy") or {}).get("replicas", service.get("scale", 1))
            for key, service in model["services"].items() if key in rows
        }
        for key, service in model["services"].items():
            if (service.get("deploy") or {}).get("mode") in ("replicated-job", "global-job"):
                jobs.add((sensor.name, key))
            dependencies = service.get("depends_on")
            if isinstance(dependencies, dict):
                jobs.update((sensor.name, dep) for dep, spec in dependencies.items()
                            if isinstance(spec, dict) and spec.get("condition") == "service_completed_successfully")
        if any(row["phase"] == "held" for row in rows.values()):
            eprint(f"{sensor.name}: failed field selection held; using the verified rollback image")
        instance_env = dispatch.instance_env(env, sensor, desc)
        if rows and not frozen and (not bundle or desc.declared_state_verbs or env.get("RIG_TARGET_STATE")):
            pins = _launcher_pins(sensor, desc, instance_env, original, model, rows, meta.get("bundle"))
            if pins:
                instance_env["RIG_RUNTIME_IMAGE_PINS"] = pins
                commands[sensor.name] = dispatch.launcher_cmd(sensor, desc, "up"), instance_env
                continue
        if rows and not frozen and (desc.declared_state_verbs or env.get("RIG_TARGET_STATE")):
            raise RigError(f"{sensor.name}: Compose-only start cannot preserve the requested launcher "
                           "posture with this field selection; use a pin-capable launcher or restore")
        overlay = None
        if rows:
            changes = overlay_model(rows)
            overlay = _generated_path(root, sensor.name, "selection", changes)
            if not dry_run:
                materialize_model(overlay, changes)
        if not dry_run:
            materialize_model(path, model)
        command = _compose_command(project_name(sensor.name, manifest.vehicle_id), path, overlay, model,
                                   offline=bundle)
        commands[sensor.name] = command, instance_env
    return StartPlan(commands, baselines, effective, bundle, replicas, jobs)


def _converge(root, manifest, plan, name, actual):
    from . import field_docker, field_images
    project = project_name(name, manifest.vehicle_id)
    verified = True
    for key, row in plan.rows.get(name, {}).items():
        observed = actual.get(key)
        expected = plan.replicas[name][key]
        if expected != 1 or observed is None:
            docs = field_docker.containers(project, key)
            if expected == 0 and not docs:
                eprint(f"{name}/{key}: zero replicas requested; selection remains staged")
                continue
            if len(docs) != expected:
                eprint(f"{name}/{key}: expected {expected} containers, Docker reported {len(docs)}")
                verified = False
                continue
            if observed is None and (name, key) in plan.jobs and all(
                c["State"].get("Status") == "exited" and c["State"].get("ExitCode") == 0
                and c["Image"] == row["effective_id"] for c in docs
            ):
                eprint(f"{name}/{key}: job completed with the selected image")
                observed = row["effective_id"]
        if observed == row["effective_id"]:
            field_images.converged(root, manifest, name, key, observed)
        else:
            eprint(f"{name}/{key}: expected {row['effective_id']}; "
                   f"Docker reported {observed or 'no unambiguous running image'}")
            verified = False
    return verified


def start(root, manifest, descriptors, pairs, env, plan, *, dry_run=False, frozen=False, open_run=None):
    from contextlib import nullcontext
    from . import field_docker, field_evidence
    from .replay_coordinator import project_locks
    names = [s.name for s, _ in pairs]
    outcomes = []
    failed = False
    with (nullcontext() if dry_run else project_locks(manifest, names, env)):
        for name in names:
            for container in field_docker.containers(project_name(name, manifest.vehicle_id)):
                field_docker.validate_owner(root, container)
        if plan.bundle and not dry_run:
            guard = subprocess.run([str(root / "ensure-images.sh")])
            if guard.returncode:
                return guard.returncode
        if open_run and not dry_run:
            open_run()
        try:
            outcomes = dispatch.run_lifecycle(pairs, env, "up", dry_run=dry_run, commands=plan.commands,
                                              stop_on_failure=frozen or plan.bundle)
            failures = [result.sensor.name for result in outcomes if result.returncode]
            failed = bool(failures)
            if failed:
                eprint("rig: startup failed for " + ", ".join(failures))
            if frozen and not failed and not dry_run and not plan.bundle:
                for original, pinned in (load_yaml(root / "metadata.yaml").get("images") or {}).items():
                    if pinned:
                        subprocess.run(["docker", "tag", pinned, original], capture_output=True)
        finally:
            if not dry_run:
                actual = field_evidence.record_start(root, manifest, names, baselines=plan.baselines)
                for result in outcomes:
                    name = result.sensor.name
                    if not result.returncode and not _converge(root, manifest, plan, name, actual.get(name, {})):
                        failed = True
    return int(failed)


def print_config(root, manifest, descriptors, pairs):
    from . import field_images
    for sensor, _ in pairs:
        _, model = base_model(root, manifest, descriptors, sensor, frozen=False)
        rows = field_images.effective_rows(root, manifest, sensor.name, model)
        for key, change in overlay_model(rows)["services"].items():
            model["services"][key].update(change)
        print(yaml.safe_dump(model, sort_keys=False, explicit_start=len(pairs) > 1), end="")


def verify(root, manifest, descriptors, pairs):
    if not has_state(root):
        return
    from . import field_images
    selected = field_images.read_state(root)["selections"]
    for sensor, _ in pairs:
        if sensor.name in selected:
            _, model = base_model(root, manifest, descriptors, sensor)
            field_images.effective_rows(root, manifest, sensor.name, model)


def shell(argv=None):
    """Invoked from the frozen entry point with its deployment lock still held on fd 9."""
    from . import cli, runs
    from .artifact_runtime import check_target
    from .session_runtime import active_session
    parser = argparse.ArgumentParser()
    parser.add_argument("verb", choices=("up", "verify"))
    parser.add_argument("--run-uuid", type=runs.parse_run_uuid)
    args = parser.parse_args(argv)
    root = Path.cwd()
    if active_session(root) and args.verb == "up":
        raise RigError("A saved session owns the deployment; end the session before ordinary up")
    manifest, _, descriptors = cli._load(root, render=False)
    check_target(root, manifest)
    pairs = cli._pairs(manifest, descriptors, [])
    if args.verb == "verify":
        verify(root, manifest, descriptors, pairs)
        return 0
    env = dispatch.fleet_env(manifest, descriptors)
    plan = prepare(root, manifest, descriptors, pairs, env, frozen=True)
    if plan is None:
        raise RigError("Field selection changed before startup; retry ./up.sh")
    if args.run_uuid and not manifest.data_dir:
        raise RigError("up --run-uuid requires data_dir")
    def open_run():
        if manifest.data_dir:
            runs.ensure(manifest, root, run_uuid=args.run_uuid)
            runs.snapshot(manifest, root, stacks=[s.name for s, _ in pairs])
    return start(root, manifest, descriptors, pairs, env, plan, frozen=True, open_run=open_run)


if __name__ == "__main__":
    try:
        sys.exit(shell())
    except RigError as exc:
        eprint(f"rig: {exc}")
        sys.exit(1)
