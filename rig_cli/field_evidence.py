"""Record field image choices and the Docker containers actually seen in an ordinary run."""
from __future__ import annotations

import copy
import datetime
import hashlib
import json
from pathlib import Path
import uuid

import yaml

from . import RigError
from .common import atomic_write_text, eprint, load_yaml
from .manifest import project_name
from .runs import current_run

FILE = "field-images.yaml"
_SELECTION = ("baseline_ref", "baseline_id", "requested_ref", "image_id", "effective_ref",
              "effective_id", "phase", "platform", "repo_digests", "baseline_repo_digests",
              "requested_repo_digests")


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


def _open_run(manifest):
    if not manifest.data_dir:
        return None
    current = current_run(Path(manifest.data_dir))
    if current is None:
        return None
    _, path, doc = current
    if any(key in doc for key in ("ended", "failed", "corrupt", "simulation", "replay")):
        return None
    if doc.get("vehicle_id", manifest.vehicle_id) != manifest.vehicle_id:
        return None
    return path


def _row(selection, ref, observed, error):
    row = {key: selection[key] for key in _SELECTION if selection.get(key) is not None}
    if ref is not None:
        row.setdefault("baseline_ref", ref)
        row.setdefault("effective_ref", ref)
    if error:
        row["observation_error"] = error
    row["observed"] = sorted(observed, key=lambda item: item["container_id"])
    return row


def _observations(project, supplied=None):
    from .field_docker import containers
    try:
        docs = containers(project) if supplied is None else supplied
        if isinstance(docs, dict):
            docs = [docs]
        by_component = {}
        for doc in docs:
            config = doc["Config"]
            labels = config["Labels"]
            if (labels.get("com.docker.compose.project") != project or
                    str(labels.get("com.docker.compose.oneoff", "")).lower() == "true"):
                continue
            service = labels["com.docker.compose.service"]
            item = {"container_id": doc["Id"], "image_id": doc["Image"],
                    "configured_ref": config.get("Image"), "state": doc["State"]["Status"]}
            descriptor = doc.get("ImageManifestDescriptor") or {}
            if descriptor.get("digest"):
                item["manifest_digest"] = descriptor["digest"]
            by_component.setdefault(service, []).append(item)
        return by_component, None
    except (KeyError, TypeError, ValueError, RigError, OSError) as exc:
        return {}, str(exc)


def _snapshot(manifest, names, selections, baselines):
    rows, verified = {}, {}
    for instance in names:
        observed, error = _observations(project_name(instance, manifest.vehicle_id))
        if error:
            eprint(f"rig: field images: cannot inspect {instance}: {error}")
        pins = selections.get(instance, {})
        refs = baselines.get(instance, {})
        for component in sorted(set(observed) | set(pins) | set(refs)):
            actual = observed.get(component, [])
            row = _row(pins.get(component, {}), refs.get(component), actual, error)
            rows.setdefault(instance, {})[component] = row
            ids = {c["image_id"] for c in actual}
            if len(ids) == 1 and all(c["state"] == "running" for c in actual):
                verified.setdefault(instance, {})[component] = ids.pop()
    return rows, verified


def _store_run(run_dir, event):
    """Merge a partial start or a single-component change under a registry-local writer lock."""
    import fcntl
    path = run_dir / ".rig" / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        doc = (load_yaml(path) if path.exists() else
               {"schema": 1, "instances": {}, "events": []})
        if doc.get("schema") != 1 or not isinstance(doc.get("events"), list) or not isinstance(
                doc.get("instances"), dict):
            raise RigError(f"invalid run image evidence at {path}")
        if any(item["id"] == event["id"] for item in doc["events"]):
            return
        doc["events"].append(event)
        for instance, components in event["instances"].items():
            doc["instances"].setdefault(instance, {}).update(copy.deepcopy(components))
        atomic_write_text(path, yaml.safe_dump(doc, sort_keys=False))


def _event(action, root, rows):
    return {"id": uuid.uuid4().hex, "at": _now(), "action": action,
            "deployment_root": str(root.resolve()), "instances": rows}


def _frozen_refs(root, names):
    refs = {}
    for name in names:
        path = root / "compose" / name / "docker-compose.yaml"
        if path.is_file():
            services = load_yaml(path).get("services") or {}
            refs[name] = {key: svc["image"] for key, svc in services.items() if svc.get("image")}
    return refs


def status_rows(root, manifest, instances):
    """Read current field selections and their containers without changing run or deployment state."""
    if root is None or not (Path(root) / "var" / "image-overrides" / "state.json").is_file():
        return {}
    from .field_images import read_state
    selections = read_state(root)["selections"]
    names = [name for name in instances if name in selections]
    rows, _ = _snapshot(manifest, names, selections, {})
    return {name: {key: rows[name][key] for key in selections[name]} for name in names}


def record_open(root, manifest, run_dir):
    """Capture selections already in force when opening a run, even with run_capture disabled."""
    if not (root / "var" / "image-overrides" / "state.json").is_file():
        return
    try:
        from .field_images import read_state
        selections = read_state(root)["selections"]
        if selections:
            names = [s.name for s in manifest.sensors if s.enabled]
            rows, _ = _snapshot(manifest, names, selections, _frozen_refs(root, names))
            _store_run(run_dir, _event("run-open", root, rows))
    except Exception as exc:  # config and image provenance are best-effort when opening a run
        eprint(f"rig: warning: could not record field images at run open: {exc}")


def record_start(root, manifest, instances, *, baselines=None):
    """Observe selected Compose projects after startup. Return their unambiguous running IDs."""
    from .field_images import read_state
    try:
        names = list(instances)
        selections = read_state(root)["selections"]
        refs = _frozen_refs(root, names) if baselines is None else baselines
        rows, verified = _snapshot(manifest, names, selections, refs)
    except Exception as exc:
        eprint(f"rig: warning: could not observe field image startup: {exc}")
        return {}
    try:
        run_dir = _open_run(manifest)
        if run_dir is not None:
            _store_run(run_dir, _event("start", root, rows))
    except Exception as exc:
        eprint(f"rig: warning: could not record field image startup: {exc}")
    return verified


def record_change(root, manifest, instance, component, action, selection, *,
                  operation_id, observed=None, detail=None):
    """Write one event per operation/outcome. Recovery can retry without duplicating an event."""
    try:
        by_component, error = _observations(project_name(instance, manifest.vehicle_id), observed)
        row = _row(selection, None, by_component.get(component, []), error)
        event = _event(action, root, {instance: {component: row}})
        event.update(id=f"{operation_id}/{action}", operation_id=operation_id)
        if detail:
            event["detail"] = detail
        try:
            run_dir = _open_run(manifest)
        except (OSError, RigError) as exc:
            eprint(f"rig: warning: cannot locate a run for field image {action}: {exc}")
            run_dir = None
        if run_dir:
            event["run"] = run_dir.name
        # The operation ID is data. Hash it for an unambiguous filename usable on every host.
        name = hashlib.sha256(event["id"].encode()).hexdigest()
        path = root / "var" / "image-overrides" / "history" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            event = json.loads(path.read_text())
        else:
            atomic_write_text(path, json.dumps(event, indent=2) + "\n")
        if run_dir and event.get("run") == run_dir.name:
            # The run may have been opened by a Docker-only baked start, before the
            # first field selection existed. Preserve its siblings from the first change.
            if not (run_dir / ".rig" / FILE).exists():
                from .field_images import read_state
                names = [s.name for s in manifest.sensors if s.enabled]
                rows, _ = _snapshot(manifest, names, read_state(root)["selections"],
                                    _frozen_refs(root, names))
                _store_run(run_dir, _event("observation", root, rows))
            _store_run(run_dir, event)
    except Exception as exc:  # an evidence error must not masquerade as a failed swap
        eprint(f"rig: warning: could not record field image {action}: {exc}")
