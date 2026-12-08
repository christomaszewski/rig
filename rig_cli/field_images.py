"""Persistent, extraction-local image selections for individual Compose services."""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

from . import RigError, field_docker as engine
from .common import atomic_write_text, eprint, load_yaml, print_table
from .manifest import project_name
from .replay_coordinator import project_locks
from .session_runtime import active_session, engine_id


def _state_path(root):
    return root / "var/image-overrides/state.json"


def _check_row(row):
    for key in ("baseline_id", "effective_id", "image_id"):
        if not engine.IMAGE_ID.fullmatch(row[key]):
            raise ValueError(f"invalid {key}")
    for key in ("baseline_ref", "effective_ref", "requested_ref", "effective_alias", "platform"):
        if not isinstance(row[key], str) or not row[key]:
            raise ValueError(f"invalid {key}")
    if row["phase"] not in ("staged", "restoring", "held", "active"):
        raise ValueError("invalid selection phase")
    if "last_verified_id" in row and (not engine.IMAGE_ID.fullmatch(row["last_verified_id"]) or
                                      not isinstance(row["last_verified_ref"], str)):
        raise ValueError("invalid last verified image")


def read_state(root):
    path = _state_path(root)
    if not path.exists():
        return {"version": 1, "selections": {}}
    try:
        doc = json.loads(path.read_text())
        if doc["version"] != 1 or not isinstance(doc["selections"], dict):
            raise ValueError("invalid field image selections or unsupported version")
        for values in doc["selections"].values():
            for key, row in values.items():
                if not engine.SERVICE_KEY.fullmatch(key):
                    raise ValueError("invalid component key")
                _check_row(row)
        pending = doc.get("pending")
        if pending is not None:
            if (pending["step"] not in ("applying", "rolling-back", "recovery-required") or
                    not engine.SERVICE_KEY.fullmatch(pending["component"]) or
                    not engine.IMAGE_ID.fullmatch(pending["previous_image"]) or
                    not all(isinstance(pending[k], str) and pending[k] for k in
                            ("instance", "operation", "model_digest", "previous_ref"))):
                raise ValueError("invalid pending image operation")
            _check_row(pending["candidate"])
            if pending.get("previous_selection") is not None:
                _check_row(pending["previous_selection"])
        if not isinstance(doc["identity"], dict):
            raise ValueError("missing field image ownership")
        return doc
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise RigError(f"cannot read field image state {path}: {exc}") from exc


def _identity(root, manifest):
    meta = root / "metadata.yaml"
    if not meta.is_file():
        raise RigError("field image selections require an extracted baked deployment (metadata.yaml)")
    return {"root": str(root.resolve()), "artifact": hashlib.sha256(meta.read_bytes()).hexdigest(),
            "vehicle": manifest.vehicle, "vehicle_id": manifest.vehicle_id, "engine": engine_id()}


def _validate(root, manifest, state):
    identity = _identity(root, manifest)
    if "identity" in state and state["identity"] != identity:
        raise RigError("field image state belongs to a different extraction, artifact, vehicle or Docker engine")
    return identity


def _save(root, state):
    path = _state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    if state["selections"] or state.get("pending"):
        state["generation"] = state.get("generation", 0) + 1
        atomic_write_text(path, json.dumps(state, indent=2, sort_keys=True) + "\n")
    else:
        path.unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _image_ids(state):
    result = set()
    for rows in state["selections"].values():
        for row in rows.values():
            result.update(row[k] for k in ("baseline_id", "image_id", "effective_id"))
            if row.get("last_verified_id"):
                result.add(row["last_verified_id"])
    pending = state.get("pending")
    if pending:
        result.add(pending["previous_image"])
        result.update(pending["candidate"][k] for k in ("baseline_id", "image_id", "effective_id"))
    return result


def _release(root, old_ids, state):
    for image_id in old_ids - _image_ids(state):
        name = engine.alias(root, image_id)
        try:
            held = engine.image(name, optional=True)
            if held and held["Id"] == image_id:
                engine.docker(["image", "rm", name])
        except RigError as exc:
            eprint(f"rig: could not release field tag {name}: {exc}")


def _store_row(state, instance, component, row):
    rows = state["selections"].setdefault(instance, {})
    if row:
        rows[component] = row
    else:
        rows.pop(component, None)
        if not rows:
            state["selections"].pop(instance, None)


def _verify_alias(root, row):
    image_id = row["effective_id"]
    alias = engine.alias(root, image_id)
    local = engine.image(alias, optional=True)
    if row["effective_alias"] != alias or not local or local["Id"] != image_id:
        raise RigError(f"field image {row['effective_ref']} needs exact local image {image_id} "
                       f"at {alias}; load the image and retag it, or run rig image restore")


def selections(root, manifest, *, verify=False):
    state = read_state(root)
    if state.get("identity"):
        _validate(root, manifest, state)
    if verify:
        for rows in state["selections"].values():
            for row in rows.values():
                _verify_alias(root, row)
    return state["selections"]


def _base_ref(meta, ref):
    return ((meta.get("bundle") or {}).get("refs") or {}).get(ref) or (
        meta.get("images") or {}).get(ref) or ref


def effective_rows(root, manifest, instance, model):
    state = read_state(root)
    if (state.get("pending") or {}).get("instance") == instance:
        raise RigError(f"{instance} has an interrupted image apply; inspect with rig image show and recover with rig image apply or restore")
    rows = state["selections"].get(instance, {})
    if rows:
        _validate(root, manifest, state)
        meta = load_yaml(root / "metadata.yaml")
        for key, row in rows.items():
            ref = model.get("services", {}).get(key, {}).get("image")
            if not ref or _base_ref(meta, ref) != _base_ref(meta, row["baseline_ref"]):
                raise RigError(f"{instance}/{key} baked image selection changed; review it before starting")
            _verify_alias(root, row)
    return rows


def converged(root, manifest, instance, component, observed_id):
    """Called by start under the lifecycle lock after recording the observed image."""
    state = read_state(root)
    row = state["selections"].get(instance, {}).get(component)
    if not row or row["effective_id"] != observed_id or row["phase"] not in ("staged", "restoring"):
        return
    old_ids = _image_ids(state)
    _store_row(state, instance, component,
               None if row["phase"] == "restoring" else _active(row))
    _save(root, state)
    _release(root, old_ids, state)


def _show(args, root, manifest, descriptors, state):
    from .field_runtime import base_model
    sensors = manifest.select([args.instance] if args.instance else [], enabled_only=False)
    output = []
    for sensor in sensors:
        if not sensor.enabled:
            output.append({"instance": sensor.name, "component": None, "status": "disabled"})
            continue
        _, model = base_model(root, manifest, descriptors, sensor)
        project = project_name(sensor.name, manifest.vehicle_id)
        key = getattr(args, "component", None)
        if key and key not in model["services"]:
            raise RigError(f"{sensor.name} has components {', '.join(model['services'])}")
        observed = engine.containers(project)
        for component, service in model["services"].items():
            if key and component != key:
                continue
            row = state["selections"].get(sensor.name, {}).get(component)
            try:
                held = engine.image(service["image"], optional=True)
            except RigError:
                held = None
            desired = row["effective_id"] if row else (held or {}).get("Id")
            matches = [c for c in observed if c["Config"]["Labels"].get("com.docker.compose.service") == component
                       and c["State"].get("Running")]
            ids = sorted({c["Image"] for c in matches})
            phase = (row or {}).get("phase")
            status = phase if phase in ("held", "restoring") else (
                "stopped" if not ids else "running" if ids == [desired] else
                "staged" if phase == "staged" else "drift" if desired else "unknown")
            pending = state.get("pending") or {}
            if (pending.get("instance"), pending.get("component")) == (sensor.name, component):
                status = "interrupted-apply"
            output.append({"instance": sensor.name, "component": component, "baseline_ref": service["image"],
                           "baseline_id": row["baseline_id"] if row else (held or {}).get("Id"),
                           "requested_ref": (row or {}).get("requested_ref"),
                           "requested_id": (row or {}).get("image_id"), "effective_id": desired,
                           "effective_ref": (row or {}).get("effective_ref", service["image"]),
                           "observed_ids": ids, "containers": [c["Id"] for c in matches], "status": status,
                           "phase": phase, "mounts": service.get("volumes", []),
                           "entrypoint_change": (row or {}).get("entrypoint_change")})
    if args.format == "json":
        print(json.dumps(output, indent=2))
    elif args.format == "id":
        if len(output) != 1:
            raise RigError("image show --format id needs exactly one enabled component; specify --component")
        item = output[0]
        ids = item.get("observed_ids") or [item.get("effective_id")]
        if len(ids) != 1 or not ids[0]:
            raise RigError("no single verified image ID is available")
        if not item.get("observed_ids"):
            engine.image(ids[0])
        print(ids[0])
    else:
        table = [("INSTANCE", "COMPONENT", "BAKED", "DESIRED", "OBSERVED ID", "STATE")]
        for item in output:
            table.append((item["instance"], item["component"] or "-", item.get("baseline_ref") or "-",
                          item.get("effective_ref") or "-", ",".join(item.get("observed_ids") or []) or "-",
                          item["status"]))
        print_table(table)
        if args.component and len(output) == 1:
            item = output[0]
            print(f"desired ID: {item.get('effective_id') or 'unknown'}")
            if item.get("phase") == "held":
                print(f"held candidate: {item['requested_ref']} ({item['requested_id']})")
            for volume in item.get("mounts") or []:
                print(f"mount: {volume}")
            if item.get("entrypoint_change"):
                print(f"image entrypoint change: {item['entrypoint_change']}")
    return 0


def _bundle_baseline(root, ref, image_id):
    bundle = load_yaml(root / "metadata.yaml").get("bundle") or {}
    if not bundle.get("refs"):
        return
    alias = bundle["refs"].get(ref, ref)
    allowed = (bundle.get("accepted_ids") or {}).get(alias) or [(bundle.get("image_ids") or {}).get(alias)]
    if image_id not in allowed:
        raise RigError(f"local {ref} does not match the baked bundle; run ./load.sh before selecting a field image")


def _base_row(root, manifest, ref, old, desired_ref):
    base = engine.image(old["baseline_id"] if old else ref)
    if old is None:
        _bundle_baseline(root, ref, base["Id"])
    candidate = engine.image(desired_ref)
    engine.check_platform(base, candidate, manifest)
    digests = candidate.get("RepoDigests") or []
    row = {"baseline_ref": ref, "baseline_id": base["Id"], "requested_ref": desired_ref,
           "image_id": candidate["Id"], "effective_id": candidate["Id"], "effective_ref": desired_ref,
           "effective_alias": engine.alias(root, candidate["Id"]), "phase": "staged",
           "platform": engine.platform(candidate), "repo_digests": digests, "requested_repo_digests": digests,
           "baseline_repo_digests": base.get("RepoDigests") or []}
    if old and old.get("last_verified_id"):
        row.update(last_verified_id=old["last_verified_id"], last_verified_ref=old["last_verified_ref"])
    before = base.get("Config") or {}
    after = candidate.get("Config") or {}
    if before.get("Entrypoint") != after.get("Entrypoint"):
        row["entrypoint_change"] = [before.get("Entrypoint"), after.get("Entrypoint")]
    return row


def _active(row):
    return dict(row, phase="active", last_verified_id=row["effective_id"],
                last_verified_ref=row["effective_ref"])


def _known_images(row):
    """The desired image and the most recent verified container may differ across many stages."""
    result = {row["baseline_id"]: row["baseline_ref"]}
    result[row["image_id"]] = row["requested_ref"]
    result[row["effective_id"]] = row["effective_ref"]
    if row.get("last_verified_id"):
        result[row["last_verified_id"]] = row["last_verified_ref"]
    return result


def _baseline(root, row):
    digests = row.get("baseline_repo_digests", [])
    return dict(row, phase="restoring", repo_digests=digests, requested_repo_digests=digests,
                image_id=row["baseline_id"], effective_id=row["baseline_id"],
                effective_alias=engine.alias(root, row["baseline_id"]), requested_ref=row["baseline_ref"],
                effective_ref=row["baseline_ref"], entrypoint_change=None)


def _record(root, manifest, instance, component, action, row, token, observed=None, detail=None):
    from .field_evidence import record_change
    record_change(root, manifest, instance, component, action, row, operation_id=token,
                  observed=observed, detail=detail)


def _finish(root, manifest, state, current):
    p = state["pending"]
    old_ids = _image_ids(state)
    row = dict(p["candidate"])
    restoring = row["phase"] == "restoring"
    if not restoring:
        row = _active(row)
    _record(root, manifest, p["instance"], p["component"], "restore" if restoring else "apply",
            row, p["operation"], current)
    _store_row(state, p["instance"], p["component"], None if restoring else row)
    del state["pending"]
    _save(root, state)
    _release(root, old_ids, state)


def _rollback(root, manifest, state, base, project, detail):
    p = state["pending"]
    if p["step"] == "rolling-back":
        raise RigError("rollback was interrupted; inspect the target, use down, then explicitly restore")
    p["step"] = "rolling-back"
    _save(root, state)
    previous = p["previous_image"]
    ref = engine.retain(root, previous)
    try:
        old_container = next((c for c in engine.containers(project, p["component"])
                              if c["Id"] == p.get("previous_container") and c["Image"] == previous), None)
        if old_container:
            # Failed/interrupted log capture can leave the stopped original intact.
            # Reuse it so its complete log is still available on the next attempt.
            if not old_container["State"].get("Running"):
                engine.docker(["start", old_container["Id"]])
        else:
            engine.recreate(root, base, project, p["component"], ref)
        current = engine.wait_ready(project, p["component"], previous)
    except RigError as exc:
        p["step"] = "recovery-required"
        _save(root, state)
        _record(root, manifest, p["instance"], p["component"], "rollback-failed",
                p["candidate"], p["operation"], detail=str(exc))
        raise RigError(f"{detail}; rollback failed: {exc}. Inspect with rig image show; stop the target and restore") from exc
    _finish_rollback(root, manifest, state, current, detail)


def _finish_rollback(root, manifest, state, current, detail):
    p = state["pending"]
    previous = p["previous_image"]
    ref = engine.alias(root, previous)
    prior = p.get("previous_selection")
    if prior and prior["effective_id"] == p["candidate"]["effective_id"]:
        prior = dict(prior, phase="held", held_phase=prior.get("held_phase", prior["phase"]),
                     effective_id=previous, effective_alias=ref, effective_ref=p["previous_ref"],
                     repo_digests=p.get("previous_repo_digests", []),
                     last_verified_id=previous, last_verified_ref=p["previous_ref"])
    old_ids = _image_ids(state)
    _store_row(state, p["instance"], p["component"], prior)
    evidence = prior or dict(_baseline(root, p["candidate"]), effective_id=previous,
                             effective_ref=p["previous_ref"], repo_digests=p.get("previous_repo_digests", []))
    _record(root, manifest, p["instance"], p["component"], "rollback", evidence, p["operation"], current, detail)
    del state["pending"]
    _save(root, state)
    _release(root, old_ids, state)


def _log_before_removal(manifest, container_id):
    if not manifest.data_dir:
        return
    from .runs import current_run
    current = current_run(Path(manifest.data_dir))
    if current:
        log_dir = current[1] / ".rig/logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        dest = log_dir / f"field-{container_id}.log"
        fd, tmp = tempfile.mkstemp(dir=log_dir, prefix=".field-log-")
        try:
            with os.fdopen(fd, "wb") as stream:
                proc = subprocess.run(["docker", "logs", "--timestamps", container_id],
                                      stdout=stream, stderr=subprocess.STDOUT)
                if proc.returncode:
                    raise RigError(f"docker logs failed for {container_id} (exit {proc.returncode})")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, dest)
        finally:
            Path(tmp).unlink(missing_ok=True)


def _recover(root, manifest, state, instance, component, base, project, model, explicit_restore):
    p = state.get("pending")
    if not p:
        return
    if (p["instance"], p["component"]) != (instance, component):
        raise RigError(f"recover interrupted image apply for {p['instance']}/{p['component']} first")
    containers = engine.containers(project, component)
    for container in containers:
        engine.validate_owner(root, container)
    if len(containers) > 1:
        raise RigError("cannot recover an ambiguous or scaled target")
    running = [c for c in containers if c["State"].get("Running")]
    if not running and explicit_restore:
        # Preserve the original baseline from the intent even on a first, interrupted swap.
        prior_ids = _image_ids(state)
        _store_row(state, instance, component, p.get("previous_selection") or _baseline(root, p["candidate"]))
        del state["pending"]
        _save(root, state)
        _release(root, prior_ids, state)
        return
    if p["model_digest"] != _model_digest(model):
        raise RigError("deployment configuration changed during image apply; stop the target and restore")
    if running and running[0]["Image"] == p["candidate"]["effective_id"] and p["step"] == "applying":
        try:
            current = engine.wait_ready(project, component, p["candidate"]["effective_id"])
        except RigError:
            pass
        else:
            _finish(root, manifest, state, current)
            return
    if running and running[0]["Image"] == p["previous_image"]:
        try:
            current = engine.wait_ready(project, component, p["previous_image"])
        except RigError:
            pass
        else:
            _finish_rollback(root, manifest, state, current, "verified previous image after interrupted apply")
            raise RigError("previous image is running; interrupted apply has been rolled back")
    if p["step"] != "applying":
        raise RigError("interrupted rollback requires inspection; stop target and explicitly restore its image")
    _rollback(root, manifest, state, base, project, "recovering interrupted image change")
    raise RigError("interrupted image change was rolled back; review image show before retrying")


def _model_digest(model):
    return hashlib.sha256(json.dumps(model, sort_keys=True).encode()).hexdigest()


def _change(args, root, manifest, descriptors, sensor, state, identity):
    from .field_runtime import base_model, materialize_model
    base, model = base_model(root, manifest, descriptors, sensor)
    project = project_name(sensor.name, manifest.vehicle_id)
    keys = list(model["services"])
    component = args.component or (keys[0] if len(keys) == 1 else None)
    if component not in keys or not engine.SERVICE_KEY.fullmatch(component):
        choices = ", ".join(f"{key} ({model['services'][key].get('image')})" for key in keys)
        raise RigError(f"{sensor.name}: choose --component from {choices}")
    dry = args.dry_run
    action = args.cmd.removeprefix("image-")
    live = action == "apply" or getattr(args, "apply", False)
    if not dry and (state.get("pending") or live) and not base.is_file():
        materialize_model(base, model)
    if not dry:
        _recover(root, manifest, state, sensor.name, component, base, project, model, action == "restore")
    elif state.get("pending"):
        raise RigError("interrupted image apply requires recovery before another change")
    old = state["selections"].get(sensor.name, {}).get(component)
    ref = model["services"][component]["image"]
    if old:
        meta = load_yaml(root / "metadata.yaml")
        if _base_ref(meta, old["baseline_ref"]) != _base_ref(meta, ref):
            raise RigError(f"{sensor.name}/{component} has a different baked image; review the deployment")
    if action == "swap":
        row = _base_row(root, manifest, ref, old, args.image)
        if old and old["phase"] == "held" and old["image_id"] == row["image_id"] and not live:
            raise RigError("this candidate is held after a failed apply; use image apply to retry explicitly")
    elif old is None:
        if action == "restore":
            print(f"{sensor.name}/{component} already selects the baked image")
            return 0
        raise RigError(f"{sensor.name}/{component} has no staged image")
    elif action == "restore":
        engine.image(old["baseline_id"])
        row = _baseline(root, old)
    else:
        # An explicit retry of a held selection uses the candidate, not its rollback target.
        row = dict(old)
        if row["phase"] == "held":
            row.update(phase=row.pop("held_phase", "staged"), effective_id=row["image_id"], effective_ref=row["requested_ref"],
                       repo_digests=row.get("requested_repo_digests", []),
                       effective_alias=engine.alias(root, row["image_id"]))
        engine.image(row["effective_id"])
    seen = engine.containers(project, component) if live else []
    for container in seen:
        engine.validate_owner(root, container)
    running = [c for c in seen if c["State"].get("Running")]
    current = running[0] if running else None
    if live and len(seen) > 1:
        raise RigError("live apply requires exactly one independently running replica; stage without --apply")
    if current:
        previous = current["Image"]
        if previous not in (_known_images(old) if old else {row["baseline_id"]: ref}):
            raise RigError(f"running image {previous} differs from the known baseline and field selection")
        previous_info = engine.image(previous)
        if previous != row["effective_id"]:
            engine.standalone(model, component, descriptors[sensor.service])
            if not base.is_file() and dry:
                raise RigError("live configuration must be materialized to verify running container")
            engine.check_config(base, project, component, current)
    kind = "recreate" if current and current["Image"] != row["effective_id"] else "select"
    print(f"{'would ' if dry else ''}{kind} {sensor.name}/{component}: "
          f"{row['effective_ref']} ({row['effective_id']})")
    if dry:
        return 0
    token = uuid.uuid4().hex
    previous_ids = _image_ids(state)
    state["identity"] = identity
    for image_id in {row["baseline_id"], row["effective_id"]}:
        engine.retain(root, image_id)
    if not current or kind == "select":
        if current and (current["State"].get("Health") or {}).get("Status") == "unhealthy":
            raise RigError("container already uses the selected image but is unhealthy")
        original_phase = row["phase"]
        if current and original_phase != "restoring":
            row = _active(row)
        elif old and old["phase"] == "active" and action == "swap" and old["image_id"] == row["image_id"]:
            row["phase"] = "active"
        if old == row and action != "restore":
            return 0
        _store_row(state, sensor.name, component, None if current and original_phase == "restoring" else row)
        _save(root, state)
        event = ("restore" if current else "restore-staged") if original_phase == "restoring" else (
            "apply" if current else "stage")
        _record(root, manifest, sensor.name, component, event, row, token, current)
        _release(root, previous_ids, state)
        return 0
    engine.retain(root, previous)
    p = {"instance": sensor.name, "component": component, "operation": token, "step": "applying",
         "started": dt.datetime.now(dt.timezone.utc).isoformat(), "previous_image": previous,
         "previous_ref": _known_images(old)[previous] if old else ref, "previous_container": current["Id"],
         "previous_repo_digests": previous_info.get("RepoDigests") or [],
         "previous_selection": old, "candidate": row, "model_digest": _model_digest(model)}
    state["pending"] = p
    _save(root, state)
    _record(root, manifest, sensor.name, component, "apply-begin", row, token, current)
    try:
        engine.docker(["stop", current["Id"]], timeout=None)
        _log_before_removal(manifest, current["Id"])
        engine.recreate(root, base, project, component, row["effective_alias"])
        healthy = engine.wait_ready(project, component, row["effective_id"])
    except (OSError, RigError) as exc:
        _record(root, manifest, sensor.name, component, "failed", row, token, detail=str(exc))
        _rollback(root, manifest, state, base, project, str(exc))
        raise RigError(f"image apply failed: {exc}; verified rollback to {previous}") from exc
    _finish(root, manifest, state, healthy)
    return 0


def command(args, root, manifest, descriptors):
    root = Path(root)
    state = read_state(root)
    identity = _validate(root, manifest, state)
    if args.cmd == "image-show":
        return _show(args, root, manifest, descriptors, state)
    if active_session(root):
        raise RigError("a replay or simulation session owns this deployment; end it before changing images")
    sensor, = manifest.select([args.instance], enabled_only=False)
    if not sensor.enabled:
        raise RigError(f"{sensor.name} is disabled; image selections apply to enabled deployment instances")
    lock = contextlib.nullcontext() if args.dry_run else project_locks(manifest, [sensor.name], {})
    with lock:
        return _change(args, root, manifest, descriptors, sensor, state, identity)
