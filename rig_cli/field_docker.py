"""Local Docker operations for selecting and recreating one baked Compose service."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from . import RigError

IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
SERVICE_KEY = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")


def docker(argv, *, required=True, timeout=60):
    try:
        result = subprocess.run(["docker", *argv], capture_output=True, text=True,
                                errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RigError(f"Docker {argv[0]}: {exc}") from exc
    if required and result.returncode:
        raise RigError(f"Docker {argv[0]}: {result.stderr.strip() or result.stdout.strip() or result.returncode}")
    return result


def image(ref, *, optional=False):
    if not isinstance(ref, str) or not ref or ref.startswith("-") or any(c.isspace() for c in ref):
        raise RigError(f"invalid local image reference {ref!r}")
    result = docker(["image", "inspect", ref], required=False)
    if result.returncode:
        if optional and ("no such" in result.stderr.lower() or "not found" in result.stderr.lower()):
            return None
        raise RigError(f"cannot inspect local image {ref!r}: {result.stderr.strip()}; "
                       "load the exact image or select a different local image")
    try:
        info, = json.loads(result.stdout)
        if IMAGE_ID.fullmatch(info["Id"]):
            return info
    except (KeyError, ValueError, TypeError):
        pass
    raise RigError(f"Docker returned an invalid image identity for {ref}")


def containers(project, component=None):
    filters = ["--filter", f"label=com.docker.compose.project={project}"]
    if component:
        filters.extend(["--filter", f"label=com.docker.compose.service={component}"])
    ids = docker(["ps", "-aq", "--no-trunc", *filters]).stdout.split()
    if not ids:
        return []
    try:
        inspected = json.loads(docker(["container", "inspect", *ids]).stdout)
        return [c for c in inspected
                if c["Config"]["Labels"].get("com.docker.compose.oneoff", "").lower() != "true"]
    except (KeyError, TypeError, ValueError) as exc:
        raise RigError(f"cannot inspect Compose project {project}: {exc}") from exc


def alias(root, image_id):
    if not IMAGE_ID.fullmatch(image_id):
        raise RigError(f"invalid Docker image ID {image_id!r}")
    identity = hashlib.sha256(os.fsencode(root.resolve())).hexdigest()[:24]
    return f"rig-field/{identity}:{image_id[7:]}"


def retain(root, image_id):
    name = alias(root, image_id)
    held = image(name, optional=True)
    if held is None:
        docker(["tag", image_id, name])
        held = image(name)
    if held["Id"] != image_id:
        raise RigError(f"reserved field tag {name} points to unexpected image {held['Id']}")
    return name


def platform(info):
    return "/".join(x for x in (info.get("Os"), info.get("Architecture"), info.get("Variant")) if x)


def check_platform(base, candidate, manifest):
    from .image_catalog import docker_arch
    expected = docker_arch()
    if manifest.arch and expected != manifest.arch:
        raise RigError(f"baked target {manifest.arch} conflicts with Docker engine {expected}")
    for info in (base, candidate):
        if (info.get("Os"), info.get("Architecture")) != ("linux", expected):
            raise RigError(f"image {info['Id']} is {platform(info)}; target requires linux/{expected}")
    if base.get("Variant") and candidate.get("Variant") and base["Variant"] != candidate["Variant"]:
        raise RigError(f"CPU variant differs: {platform(base)} vs {platform(candidate)}")
    labels = candidate.get("Config", {}).get("Labels") or {}
    baseline_labels = base.get("Config", {}).get("Labels") or {}
    for key in ("io.rig.platform", "io.rig.target.platform", "com.nvidia.jetpack.version",
                "com.nvidia.l4t.version"):
        expected_label = baseline_labels.get(key)
        if not expected_label and key.startswith("io.rig."):
            expected_label = getattr(manifest, "platform", None)
        if labels.get(key) and expected_label and labels[key] != expected_label:
            raise RigError(f"candidate {key}={labels[key]} conflicts with target {expected_label}")


def validate_owner(root, container):
    labels = container["Config"].get("Labels") or {}
    files = labels.get("com.docker.compose.project.config_files", "").split(",")
    if not files or any(not p or not Path(p).is_absolute() or
                        not Path(p).resolve().is_relative_to(root.resolve()) for p in files):
        raise RigError(f"container {container['Id'][:12]} belongs to another or unknown deployment")


def standalone(model, component, desc):
    service = model["services"][component]
    if desc.supports_states or getattr(desc, 'declared_state_verbs', ()):
        raise RigError("launcher manages device posture; stage the image and perform an orderly instance stop/start")
    if (service.get("deploy") or {}).get("replicas", service.get("scale", 1)) != 1:
        raise RigError("live apply requires one replica; stage the image for the next ordinary start")
    for key, other in model["services"].items():
        deps = other.get("depends_on") or {}
        dep = deps.get(component, {}) if isinstance(deps, dict) else {}
        if key != component and (any(other.get(k) == f"service:{component}"
                                     for k in ("network_mode", "ipc", "pid")) or
                                 any(v.split(":")[0] == component for v in other.get("volumes_from", [])) or
                                 any(v.split(":")[0] == component for v in other.get("links", [])) or
                                 (isinstance(dep, dict) and (dep.get("restart") or
                                  dep.get("condition") == "service_completed_successfully"))):
            raise RigError(f"{key} depends on {component}'s container or completion; stage for an instance restart")


def compose_cmd(project, path):
    return ["compose", "-p", project, "-f", str(path)]


def override_file(root, component, ref):
    """Give Compose a durable config path for later config_files ownership checks."""
    from .field_runtime import materialize_model
    model = {"services": {component: {"image": ref, "pull_policy": "never"}}}
    identity = hashlib.sha256(json.dumps(model).encode()).hexdigest()
    path = root / "var/image-overrides/compose" / f"{identity}.yaml"
    materialize_model(path, model)
    return path


def check_config(path, project, component, old):
    """Compare Docker's stored Compose service hash, allowing only the previous image override."""
    labels = old["Config"]["Labels"]
    expected = labels.get("com.docker.compose.config-hash")
    if not expected:
        raise RigError("container has no Compose config hash; stage for an ordinary instance restart")
    base = compose_cmd(project, path)

    def matches(argv):
        result = docker([*argv, "config", "--hash", component], required=False)
        return not result.returncode and any(line.split() == [component, expected] for line in result.stdout.splitlines())

    if matches(base):
        return
    # A field-enabled start may have used the verified field alias or the bare image ID.
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json") as handle:
        json.dump({"services": {component: {"image": old["Config"]["Image"], "pull_policy": "never"}}}, handle)
        handle.flush()
        if matches([*base, "-f", handle.name]):
            return
    raise RigError("running Compose configuration differs from this deployment; stage and use an orderly instance restart")


def recreate(root, base, project, component, ref):
    overlay = override_file(root, component, ref)
    docker([*compose_cmd(project, base), "-f", str(overlay), "up", "-d", "--no-deps",
            "--no-build", "--pull", "never", "--force-recreate", component], timeout=300)


def wait_ready(project, component, expected):
    start = time.monotonic()
    first_id = None
    while True:
        matches = containers(project, component)
        if len(matches) != 1:
            raise RigError(f"{project}/{component} has {len(matches)} containers; expected exactly one")
        current, = matches
        state = current["State"]
        if current["Image"] != expected or not state.get("Running") or state.get("Restarting"):
            raise RigError(f"{project}/{component} failed startup: image {current['Image']}, state {state.get('Status')}")
        if first_id is not None and (current["Id"] != first_id or current.get("RestartCount", 0)):
            raise RigError(f"{project}/{component} restarted during readiness verification")
        first_id = current["Id"]
        health = (state.get("Health") or {}).get("Status")
        elapsed = time.monotonic() - start
        if health == "healthy" or (not health and elapsed >= 5):
            return current
        if health == "unhealthy":
            raise RigError(f"{project}/{component} failed its healthcheck")
        hc = current["Config"].get("Healthcheck") or {}
        maximum = ((hc.get("StartPeriod") or 0) / 1e9 + (hc.get("Retries") or 3) *
                   ((hc.get("Interval") or 30e9) + (hc.get("Timeout") or 30e9)) / 1e9 + 5)
        if elapsed > maximum:
            raise RigError(f"{project}/{component} readiness timed out after {elapsed:.1f}s")
        time.sleep(0.5)
