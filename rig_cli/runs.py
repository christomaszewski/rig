"""Run directories — one session, one folder (ROADMAP §3c).

rig owns a tiny registry under ``data_dir``: ``runs/<UTCstamp>_<label|auto>/`` with a ``manifest.yaml``
each, and a ``current`` symlink marking the (at most one) OPEN run. Services write via
``<data_dir>/current/<kind>/<name>``, pinning the run at process start (a live symlink flip would ENOENT
a recorder's next segment — so rotation refuses while this manifest's stacks are running).

The two traps this design dodges (see ROADMAP §3c): rotation is NEVER a side effect of `up` (partial
re-ups would split-brain the data tree), and the run id lives in the FILESYSTEM, not the fleet env (an
env id would be frozen into baked composes and break certify's determinism).

Failure posture, deliberately asymmetric:
- the rotation/seal GUARD fails CLOSED: if ``docker compose ls`` can't answer (timeout, parse, non-zero),
  rig refuses to rotate/seal rather than risk sealing under a live recorder — ``--force`` is the human
  override. Only a missing docker binary reads as "nothing running" (our containers need docker).
- READ paths fail SOFT: a corrupt run manifest must never wedge `rig up`/`status`/`runs` — it's reported
  (state ``corrupt``) and worked around; sealing a corrupt-manifest run rewrites a minimal document.

The ``current`` symlink target is RELATIVE (``runs/<id>``) on purpose: containers bind-mount ``data_dir``
and resolve the link inside their own mount namespace. ``current_run`` enforces CONTAINMENT (the target
must be a direct child of ``runs/``) so a mis-pointed link is a loud error, never a basename collision
that seals the wrong run. ``manifest.yaml`` is the machine contract: ``ended:`` present ⇔ sealed.

Config snapshots: every non-dry-run `up` captures the EFFECTIVE config (vehicle.yaml + lock + resolved
vars + rendered per-instance configs) into ``runs/<id>/.rig/config/<digest12>/`` — content-addressed,
so an unchanged config writes nothing — and appends an ``ups:`` event to the manifest. The generated
``vars.yaml`` holds the resolved values and, under ``sources``, the tier that supplied each one; the
machine identity file (/etc/rig/vehicle.local.yaml), when there is one, is copied verbatim as
``machine.local.yaml`` — the provisioning this run was brought up under, which `rig provision --apply
<run>` can hand to another vehicle. Its ``env:`` values may be sensitive; they were already recorded,
resolved, in vars.yaml, so the copy exposes nothing new. The capture
point is `up`, not open/seal: every config that governed recorded data was live at some `up`, while the
tree at seal time may contain edits that never ran — so sealing only DIRTY-CHECKS (flags, never copies).
The check is gated on a per-deployment-INSTANCE id (``var/deployment-id``, minted lazily; var/ is never
staged by bake, so every untar/clone is a fresh instance): sealing run A from a different deployment
tree must not read as "A's config was edited". Snapshot writes fail SOFT — provenance must never wedge
`up`. Compose-only up.sh does not snapshot (resolved artifacts are tag-determined; fleet artifacts
route every verb through the bundled rig anyway). What a snapshot holds has grown over time, so each
``ups:`` entry is stamped with the capture set it was taken under (``capture_set``); the dirty-check
compares digests only when that matches the running rig's: an entry written by an older rig
describes a smaller set, and a different digest there means an upgrade, not an edit.

Docker log capture: ``down --end-run`` saves every container's ``docker logs`` into the sealing run
(``.rig/logs/<sensor>/<container>.log``) BEFORE the down verb dispatches — ``compose down`` REMOVES
the containers and their stdout/stderr goes with them, so seal time is too late. Fail-soft like
snapshots; compose-only down.sh doesn't capture (same rig-only boundary as the flagged forms).
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

import yaml

from . import RigError, __version__
from .common import atomic_write_text, eprint, load_yaml
from .lock import sha256_bytes
from .manifest import Manifest, machine_file, project_name

_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
# What _collect_config gathers, as a number: bump it whenever the set (or the content of a
# generated member) changes. 1 (unstamped entries, rig <= 0.2.85): the tree's files, vars.yaml
# with values only, rendered configs. 2: vars.yaml names each value's source tier, and the
# machine identity file joins as machine.local.yaml.
CAPTURE_SET = 2
MACHINE_COPY = "machine.local.yaml"  # never `vehicle.local.yaml`: that name is the tree's own file


def _remember(data: Path) -> None:
    """Best-effort: a registry rig writes into joins `rig catalog`'s roots. Never raises."""
    try:
        from . import runcatalog
        runcatalog.remember(data)
    except Exception:  # noqa: BLE001 — the catalog is a convenience, never a gate
        pass


def _root(manifest: Manifest) -> Path:
    if not manifest.data_dir:
        raise RigError("no run registry: `rig setup --data-dir <dir>` (this user), `sudo rig "
                       "provision --data-dir <dir>` (this machine), or `data_dir:` in vehicle.yaml")
    data = Path(manifest.data_dir)
    if not data.is_absolute():
        raise RigError(f"data_dir must be an ABSOLUTE host path, not '{manifest.data_dir}' — a relative "
                       f"path would fork the registry per working directory")
    return data


def host_root(manifest: Manifest) -> Path | None:
    """The HOST registry (the machine file's data_dir) when the deployment's own registry is
    another one: read-THROUGH for lookups, `rig runs` and TAB — never a write target (new runs,
    imports and removals stay in the deployment's own registry)."""
    raw = getattr(manifest, "host_data_dir", None)
    if not raw:
        return None
    host = Path(raw)
    if not host.is_absolute():
        return None
    if manifest.data_dir and Path(manifest.data_dir).resolve() == host.resolve():
        return None
    return host


def registries(manifest: Manifest) -> list[Path]:
    """Where run refs resolve, in order: the deployment's own registry, then the host's."""
    out: list[Path] = []
    if manifest.data_dir:
        out.append(_root(manifest))
    host = host_root(manifest)
    if host is not None:
        out.append(host)
    return out


def label_matches(run_id: str, label: str) -> bool:
    """Whether a run id `<UTC stamp>_<label>[-N]` (-N: a same-second collision) carries
    exactly ``label``. Labels may hold `_` and `-` themselves — replay's automatic
    `replay-<source id>` does — so never match by suffix or prefix: `flight1` must not resolve
    to `..._replay-20260101T000000Z_flight1`."""
    return re.fullmatch(r"\d{8}T\d{6}Z_" + re.escape(label) + r"(?:-\d+)?", run_id) is not None


def _label_in(data: Path, ref: str) -> str | None:
    runs = data / "runs"
    if not runs.is_dir():
        return None
    matches = sorted(d.name for d in runs.iterdir() if d.is_dir() and label_matches(d.name, ref))
    return matches[-1] if matches else None


def resolve_ref(manifest: Manifest, ref: str, *, verb: str) -> tuple[str, Path]:
    """The ONE run-ref grammar of every run verb: a PATH to a run dir anywhere (a slash in it,
    or an existing dir), else an ID under the deployment's registry then the HOST registry, else
    a LABEL -> its newest run (deployment's registry first, then the host's). Errors name every
    registry looked at."""
    as_path = Path(ref).expanduser()
    if "/" in ref or as_path.is_dir():
        if not as_path.is_dir():
            raise RigError(f"{verb}: no run dir at {as_path}")
        return as_path.name, as_path
    regs = registries(manifest)
    if not regs:
        raise RigError(f"{verb}: no run registry — `data_dir` in vehicle.yaml (or `sudo rig "
                       f"provision --data-dir`) names one")
    for data in regs:
        if (data / "runs" / ref).is_dir():
            return ref, data / "runs" / ref
    for data in regs:
        labeled = _label_in(data, ref)
        if labeled is not None:
            where = " in the host registry" if data != regs[0] or not manifest.data_dir else ""
            eprint(f"rig {verb}: '{ref}' -> {labeled} (newest run with that label{where})")
            return labeled, data / "runs" / labeled
    looked = " or ".join(str(d / "runs") for d in regs)
    raise RigError(f"{verb}: no run '{ref}' under {looked} — not an id, a label, or a path "
                   f"(see `rig runs`)")


def is_open(manifest: Manifest, run_dir: Path) -> bool:
    """Whether run_dir is the OPEN run of ANY registry this deployment sees (a recorder — this
    deployment's or another's on the same host — may still be writing it)."""
    for data in registries(manifest):
        try:
            cur = current_run(data)
        except RigError:
            continue  # a broken `current` must not hide the check — rotation reports it
        if cur is not None and cur[1].resolve() == run_dir.resolve():
            return True
    return False


def _current(data: Path) -> Path:
    return data / "current"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _iso_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def running_projects(manifest: Manifest, *, env=None, also=()) -> list[str]:
    """This manifest's compose projects that are currently up — the rotation/seal guard's evidence.
    EVERY declared row counts, enabled or not: `rig replay` starts the disabled player and any
    disabled source row by explicit name, and a guard that looked only at enabled rows sealed
    the run under a running player (review 2026-09-04, finding 4). Raises RigError when docker
    CAN'T ANSWER (the guard must fail closed, not open); a missing docker binary alone reads as
    [] (nothing of ours can run without it). `also` names further compose projects to look for:
    the guard passes what the open run launched that this manifest does not declare."""
    expected = {project_name(s.name, manifest.vehicle_id) for s in manifest.sensors} | set(also)
    try:
        proc = subprocess.run(["docker", "compose", "ls", "-a", "--format", "json"],
                              capture_output=True, text=True, timeout=15, **({"env": env} if env is not None else {}))
    except FileNotFoundError:
        return []
    except subprocess.TimeoutExpired:
        raise RigError("`docker compose ls` timed out — cannot tell whether stacks are running")
    if proc.returncode != 0:
        raise RigError(f"`docker compose ls` failed (exit {proc.returncode}): "
                       f"{(proc.stderr or '').strip()[:160]}")
    try:
        rows = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        rows = None
    if rows is None or not isinstance(rows, list):  # NDJSON fallback (compose has drifted before)
        try:
            rows = [json.loads(line) for line in (proc.stdout or "").splitlines() if line.strip()]
        except json.JSONDecodeError:
            raise RigError("`docker compose ls` output was not parseable JSON — cannot tell whether "
                           "stacks are running")
    live = []
    for row in rows:
        if isinstance(row, dict) and row.get("Name") in expected \
                and "running" in str(row.get("Status", "")).lower():
            live.append(row["Name"])
    return sorted(live)


def still_running_note(manifest: Manifest) -> str | None:
    """A sentence for an `up` that was refused while stacks of an EARLIER `up` are still
    running: they keep running on the configs they were started with — on a vehicle whose
    roster value has just been moved to another one, on that value — until `rig down`.
    None when nothing is running, or when docker cannot say (no claim without evidence)."""
    try:
        live = running_projects(manifest)
    except RigError:
        return None
    if not live:
        return None
    return (f"NOTE: {', '.join(live)} from an earlier `up` {'is' if len(live) == 1 else 'are'} "
            f"still running here, on the configs of that `up`. `rig down` stops "
            f"{'it' if len(live) == 1 else 'them'}; it does not need the missing value")


def launched_names(manifest: Manifest) -> list[str]:
    """The instance names the OPEN run's latest `up` launched (its manifest's last `ups:` entry) —
    a replay session's player and source rows are disabled rows started by explicit name, and a
    bare `rig down` must tear them down too. [] with no data_dir, no open run, no snapshot, or a
    corrupt manifest (fail-soft: the enabled rows still come down)."""
    if not manifest.data_dir:
        return []
    try:
        cur = current_run(_root(manifest))
    except RigError:
        return []
    if cur is None:
        return []
    ups = cur[2].get("ups")
    if not isinstance(ups, list) or not ups or not isinstance(ups[-1], dict):
        return []
    return [str(n) for n in (ups[-1].get("stacks") or []) if isinstance(n, str)]


def down_selection(manifest: Manifest, names: list[str]) -> tuple[list[str], list[str]]:
    """(names to tear down, names the session launched that this manifest no longer declares).
    Explicit names win untouched; a bare `down` is every enabled row PLUS whatever the open run's
    session launched (explicit names in `select` include disabled rows)."""
    if names:
        return list(names), []
    known = {s.name for s in manifest.sensors}
    enabled = [s.name for s in manifest.sensors if s.enabled]
    launched = launched_names(manifest)
    chosen = list(dict.fromkeys(enabled + [n for n in launched if n in known]))
    return chosen, [n for n in launched if n not in known]


def brought_up_from(doc: dict) -> str | None:
    """The deployment directory of a run's LATEST `up` (the last `ups:` entry) — where `rig down`
    reaches what that `up` started. None for a run that was never brought up."""
    entry = _last_up(doc)
    return _up_dir(entry) if entry else None


def _last_up(doc: dict) -> dict | None:
    ups = doc.get("ups") if isinstance(doc, dict) else None
    if not isinstance(ups, list) or not ups or not isinstance(ups[-1], dict):
        return None
    return ups[-1]


def _up_dir(entry: dict) -> str | None:
    root = entry.get("root")
    return root if isinstance(root, str) and root else None


def _from_here(entry: dict, root: Path) -> bool:
    """Was this `ups:` entry written from the deployment at `root`? The same directory, or the
    same deployment instance under a new path (a tree renamed since). Reads the instance id
    and never mints one: `status` must not write."""
    try:
        here = str(Path(root).resolve())
    except OSError:
        here = str(root)
    if _up_dir(entry) == here:
        return True
    try:
        mine = (Path(root) / "var" / "deployment-id").read_text().strip()
    except OSError:
        return False
    return bool(mine) and entry.get("deployment") == mine


def up_elsewhere(doc: dict, root: Path | None) -> str | None:
    """`brought_up_from` when that `up` came from a deployment other than the one at `root`.
    None in the run's own deployment, for a run never brought up, and with no `root` to
    compare (no claim then)."""
    entry = _last_up(doc)
    if entry is None or root is None or _from_here(entry, root):
        return None
    return _up_dir(entry)


def open_run_elsewhere(manifest: Manifest, root: Path | None) -> tuple[str, str] | None:
    """(run id, directory) when the OPEN run was last brought up from a directory other than
    `root`. None otherwise and on any registry problem: this feeds notes, never an error."""
    if not manifest.data_dir or root is None:
        return None
    try:
        cur = current_run(_root(manifest))
    except RigError:
        return None
    if cur is None:
        return None
    origin = up_elsewhere(cur[2], root)
    return (cur[0], origin) if origin else None


def _out_of_reach(manifest: Manifest, doc: dict) -> dict[str, dict]:
    """{compose project: the `ups:` entry that launched it} for everything the run launched
    that is not one of this manifest's own projects, so `rig down` here cannot stop it: an
    instance another deployment directory declares, or a row since removed from this one.
    The project carries the vehicle id the run was opened with."""
    own = {project_name(s.name, manifest.vehicle_id) for s in manifest.sensors}
    vehicle_id = doc.get("vehicle_id", manifest.vehicle_id)
    found: dict[str, dict] = {}
    ups = doc.get("ups")
    for entry in ups if isinstance(ups, list) else []:
        if not isinstance(entry, dict):
            continue
        for name in entry.get("stacks") or []:
            if isinstance(name, str) and (project := project_name(name, vehicle_id)) not in own:
                found[project] = entry
    return found


def _guard(manifest: Manifest, force: bool, action: str, *, root: Path | None = None,
           doc: dict | None = None) -> None:
    """Refuse rotation/seal while our stacks run — and refuse when we CANNOT TELL (fail closed).
    With the open run's manifest (`doc`), "ours" includes what the run launched that this
    manifest does not declare: sealing from here would leave it running with nothing pointing
    at the directory that can stop it."""
    if force:
        return
    beyond = _out_of_reach(manifest, doc) if doc else {}
    try:  # one docker call either way, through the one function the session tests stand in for
        up = running_projects(manifest, also=beyond) if beyond else running_projects(manifest)
    except RigError as exc:
        raise RigError(f"{action}: {exc} — retry, or --force to rotate anyway (late writes would land "
                       f"in the sealed run)")
    live = [p for p in up if p not in beyond]
    if live:
        origin = up_elsewhere(doc, root) if doc else None
        raise RigError(f"{action}: stacks are running ({', '.join(live)}) — a running recording belongs "
                       f"to the run it started in. `rig down` first, or --force to accept late writes "
                       f"landing in the sealed run"
                       + (f" (the open run was last brought up from {origin})" if origin else ""))
    left = [p for p in up if p in beyond]
    if not left:
        return
    one = len(left) == 1
    it, is_ = ("it", "is") if one else ("them", "are")
    there = sorted({d for p in left if (d := _up_dir(beyond[p]))
                    and not (root is not None and _from_here(beyond[p], root))})
    if there:
        raise RigError(f"{action}: {', '.join(left)} {is_} still running — this run launched {it} from "
                       f"{', '.join(there)}, and this vehicle.yaml does not declare {it}, so `rig down` "
                       f"here cannot stop {it}. `rig down --end-run` there stops {it} and ends the "
                       f"run, or --force to seal anyway (late writes would land in the sealed run)")
    raise RigError(f"{action}: {', '.join(left)} {is_} still running — this run launched {it}, and "
                   f"vehicle.yaml no longer declares {it}, so `rig down` cannot stop {it}. Restore the "
                   f"row{'' if one else 's'} and `rig down`, or `docker compose -p <project> down`, or "
                   f"--force to seal anyway (late writes would land in the sealed run)")


def current_run(data: Path) -> tuple[str, Path, dict] | None:
    """(run-id, run-dir, manifest dict) for the OPEN run, or None. Dangling `current` reads as None
    (self-heals on the next ensure). A `current` that is NOT a symlink, or points anywhere but a direct
    child of runs/, is a loud error — never a guess (a basename collision could seal the wrong run)."""
    cur = _current(data)
    if not cur.is_symlink():
        if cur.exists():
            raise RigError(f"{cur} exists but is not a symlink — remove it (the registry owns this path)")
        return None
    target = cur.resolve()
    if not target.is_dir():
        return None  # dangling
    if target.parent != (data / "runs").resolve():
        raise RigError(f"{cur} points outside the registry ({target}) — remove or fix it")
    mpath = target / "manifest.yaml"
    doc: dict = {"run": target.name}
    if mpath.exists():
        try:
            doc = load_yaml(mpath)
        except RigError:
            eprint(f"rig: warning: {mpath} is not parseable — treating the run as corrupt")
            doc = {"run": target.name, "corrupt": True}
    return target.name, target, doc


def _artifact_tag(root: Path) -> str | None:
    """The artifact tag when rig runs inside an extracted artifact (bake's provenance chain plugs in)."""
    meta = root / "metadata.yaml"
    if meta.exists():
        try:
            return load_yaml(meta).get("tag")
        except RigError:
            return None
    return None


def deployment_id(root: Path) -> str | None:
    """The per-deployment-INSTANCE id (var/deployment-id), minted lazily. Lives under var/ on purpose:
    bake never stages var/ and git ignores it, so every untar / fresh clone / re-extract is a NEW
    instance, while a dev tree keeps its id across config edits — exactly the boundary the seal
    dirty-check needs. Fail-soft: an unwritable tree costs the id, never the command."""
    path = root / "var" / "deployment-id"
    try:
        if path.is_file():
            if got := path.read_text().strip():
                return got
        path.parent.mkdir(parents=True, exist_ok=True)
        minted = uuid.uuid4().hex[:12]
        path.write_text(minted + "\n")
        return minted
    except OSError as exc:
        eprint(f"rig: warning: cannot read/mint {path}: {exc}")
        return None


def _collect_config(manifest: Manifest, root: Path) -> dict[str, bytes]:
    """The effective-config capture set, relpath -> bytes. vehicle.yaml is mandatory (no deployment
    tree ⇒ a snapshot is meaningless); the rest joins when present. vars.yaml is generated: the
    RESOLVED var/env context and, under `sources`, the tier each var came from — the trace of the
    contributions from outside the tree (machine-local identity in /etc/rig, RIG_VAR_* from the
    shell, a roster row). The machine file itself joins as machine.local.yaml when it exists
    (RIG_VEHICLE_LOCAL names it for a simulated machine). Rendered configs come off the
    MATERIALIZED manifest rows, never a var/rendered glob (stale files linger for removed
    instances). Changing what this returns changes every digest: bump CAPTURE_SET with it."""
    files = {"vehicle.yaml": (root / "vehicle.yaml").read_bytes()}
    for name in ("vehicle.local.yaml", "services.yaml", "rig.lock",
                 "fleet.yaml"):  # `fleet up` pushes the roster here — the run records its fleet
        if (path := root / name).is_file():
            files[name] = path.read_bytes()
    if (machine := machine_file()).is_file():  # verbatim: the record must be the file, not a re-dump
        files[MACHINE_COPY] = machine.read_bytes()
    files["vars.yaml"] = yaml.safe_dump(
        {"vars": dict(manifest.vars), "env": manifest.extra_env,
         "sources": manifest.var_sources}, sort_keys=True).encode()
    for sensor in manifest.sensors:
        if sensor.enabled:
            files[f"rendered/{sensor.name}.yaml"] = Path(sensor.config).read_bytes()
    return files


def _config_digest(files: dict[str, bytes]) -> str:
    """12-hex content address over the capture set (sorted `relpath sha256` lines)."""
    lines = "".join(f"{name} {sha256_bytes(files[name])}\n" for name in sorted(files))
    return sha256_bytes(lines.encode())[:12]


def _live_state(manifest: Manifest, root: Path) -> tuple[str | None, str | None]:
    """(config digest, deployment id) of the CURRENT tree, for the seal dirty-check. Fail-soft: a
    tree that can't be collected (not a deployment, unreadable) just skips the check."""
    try:
        digest = _config_digest(_collect_config(manifest, root))
    except Exception:  # noqa: BLE001 — the dirty-check is advisory, never load-bearing
        return None, None
    return digest, deployment_id(root)


def snapshot(manifest: Manifest, root: Path, *, stacks: list[str]) -> str | None:
    """Capture the effective config into the OPEN run (cmd_up calls this right after ensure/up_run).
    Content-addressed under runs/<id>/.rig/config/<digest12>/ — an unchanged config writes no files,
    but EVERY call appends an `ups:` event (the temporal log data analysis reads). Fail-soft
    throughout: provenance must never wedge `up`."""
    try:
        data = _root(manifest)
        cur = current_run(data)
        if cur is None:
            eprint("rig: warning: no open run to snapshot config into")
            return None
        run_id, run_dir, doc = cur
        files = _collect_config(manifest, root)
        digest = _config_digest(files)
        snap_dir = run_dir / ".rig" / "config" / digest
        if not snap_dir.is_dir():
            tmp = run_dir / ".rig" / f".config.{digest}.tmp"
            if tmp.exists():
                shutil.rmtree(tmp)
            for rel, blob in files.items():
                (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
                (tmp / rel).write_bytes(blob)
            snap_dir.parent.mkdir(parents=True, exist_ok=True)
            tmp.replace(snap_dir)
            eprint(f"rig: run {run_id}: captured config snapshot {digest}")
        entry: dict = {"at": _iso_now(), "stacks": list(stacks), "config": digest,
                       "capture_set": CAPTURE_SET}
        if (dep := deployment_id(root)) is not None:
            entry["deployment"] = dep
        entry["root"] = str(root.resolve())
        doc["config"] = digest
        ups = doc.get("ups")
        if not isinstance(ups, list):
            ups = doc["ups"] = []
        ups.append(entry)
        atomic_write_text(run_dir / "manifest.yaml", yaml.safe_dump(doc, sort_keys=False))
        return digest
    except Exception as exc:  # noqa: BLE001 — fail SOFT: never wedge `up` on provenance
        eprint(f"rig: warning: config snapshot failed ({exc}) — continuing without it")
        return None


def capture_docker_logs(manifest: Manifest, also: set[str] = frozenset(), *, env=None) -> int:
    """Save `docker logs` from every container of this manifest's compose projects into the OPEN run.
    cmd_down calls this BEFORE dispatching the down verb when --end-run was asked: `compose down`
    REMOVES the containers, and their stdout/stderr goes with them — seal time is too late.

    Layout: runs/<id>/.rig/logs/<sensor>/<container>.log — under .rig/ (rig's namespace in the run
    dir), so a data kind literally named `logs` under current/<kind>/ can never collide. stderr is
    merged into stdout with --timestamps, so one file reads like the terminal and stays ordered.
    A partial down retried later composes: each capture writes only the containers that still exist,
    and per-file overwrite keeps earlier captures intact. Stopped containers count too (`ps -a`) —
    a crashed stack's logs are exactly the ones worth keeping. Fail SOFT throughout: like config
    snapshots, provenance must never wedge `down`. Returns the number of containers captured."""
    captured = 0
    try:
        data = _root(manifest)
        cur = current_run(data)
        if cur is None:
            eprint("rig: warning: no open run to capture docker logs into")
            return 0
        run_id, run_dir, doc = cur
        for sensor in manifest.sensors:
            if not sensor.enabled and sensor.name not in also:  # `also`: the session's launched rows
                continue
            project = project_name(sensor.name, manifest.vehicle_id)
            try:
                proc = subprocess.run(
                    ["docker", "ps", "-a", "--filter",
                     f"label=com.docker.compose.project={project}", "--format", "{{.Names}}"],
                    capture_output=True, text=True, timeout=15, env=env)
            except (FileNotFoundError, subprocess.TimeoutExpired):
                return 0  # no docker / wedged daemon — nothing to save; down itself will surface it
            if proc.returncode != 0:
                eprint(f"rig: warning: `docker ps` failed for {project} — skipping its log capture")
                continue
            for name in (n.strip() for n in proc.stdout.splitlines() if n.strip()):
                dest = run_dir / ".rig" / "logs" / sensor.name / f"{name}.log"
                dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with open(dest, "wb") as fh:  # stream to disk — a chatty container won't OOM us
                        rc = subprocess.run(["docker", "logs", "--timestamps", name],
                                            stdout=fh, stderr=subprocess.STDOUT,
                                            timeout=120, env=env).returncode
                    if rc == 0:
                        captured += 1
                    else:  # the daemon's error lands IN the file — a record of why capture failed
                        eprint(f"rig: warning: `docker logs {name}` exited {rc}")
                except (OSError, subprocess.TimeoutExpired) as exc:
                    eprint(f"rig: warning: could not capture logs for {name}: {exc}")
        if captured:
            doc["docker_logs"] = {"at": _iso_now(), "containers": captured}
            atomic_write_text(run_dir / "manifest.yaml", yaml.safe_dump(doc, sort_keys=False))
            eprint(f"rig: run {run_id}: captured docker logs for {captured} container(s) "
                   f"-> runs/{run_id}/.rig/logs/")
    except Exception as exc:  # noqa: BLE001 — fail SOFT: never wedge `down` on provenance
        eprint(f"rig: warning: docker log capture failed ({exc}) — continuing")
    return captured


def parse_run_uuid(value: str) -> uuid.UUID:
    """Read the canonical, non-nil UUID used across recording hosts."""
    if not isinstance(value, str):
        raise ValueError("expected a UUID string")
    parsed = uuid.UUID(value)
    if not parsed.int or str(parsed) != value:
        raise ValueError("expected a canonical non-nil UUID")
    return parsed


def _join_run(current: tuple[str, Path, dict], root: Path, requested: uuid.UUID | None) -> str:
    run_id, _, doc = current
    if requested is not None:
        if "ended" in doc or failure(doc):
            raise RigError(f"run {run_id} cannot join UUID {requested}: it has already ended or failed")
        if doc.get("run_uuid") != str(requested):
            raise RigError(f"run {run_id} cannot join UUID {requested}: its manifest has "
                           f"run_uuid={doc.get('run_uuid')!r}. Check the open runs on the participating hosts.")
    _say_joined(current, root)
    return run_id


def _open_run(manifest: Manifest, root: Path, data: Path, label: str | None,
              replay: dict | None = None, simulation: dict | None = None,
              run_uuid: uuid.UUID | None = None) -> str:
    runs = data / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    run_id = f"{_now()}_{label or 'auto'}"
    run_dir = runs / run_id
    n = 2
    while run_dir.exists():  # same-second collision
        run_dir = runs / f"{run_id}-{n}"
        n += 1
    run_dir.mkdir()
    _remember(data)
    doc = {
        "run": run_dir.name,
        "run_uuid": str(run_uuid or uuid.uuid4()),
        "vehicle": manifest.vehicle,
        "vehicle_id": manifest.vehicle_id,
        "rig_version": __version__,
        "started": _iso_now(),
        "stacks": [s.name for s in manifest.sensors if s.enabled],
    }
    if label:
        doc["label"] = label
    if (tag := _artifact_tag(root)) is not None:
        doc["artifact"] = tag
    if (dep := deployment_id(root)) is not None:
        doc["deployment"] = dep  # the OPENING deployment instance; each ups: entry re-attributes
    if replay:  # a SIL replay session: {of: <source-run-id>, source: <abs path>, with: [names]}
        doc["replay"] = replay
    if simulation:
        doc["simulation"] = simulation
    if replay is None and simulation is None:
        from .field_evidence import record_open
        record_open(root, manifest, run_dir)
    if manifest.run_capture:  # every run dir carries the tree that ran (rig-reconstruct plan) —
        try:                  # fail-soft: capture must NEVER block a field session
            from . import bake as bake_mod
            doc["capture"] = bake_mod.capture_run(root, manifest, run_dir)
        except Exception as exc:  # noqa: BLE001
            eprint(f"rig: warning: run capture failed ({exc}) — opening without "
                   f".rig/artifact.tar.gz (config snapshots still cover the config layer; "
                   f"`rig run retrofit` can supply the tree later)")
    atomic_write_text(run_dir / "manifest.yaml", yaml.safe_dump(doc, sort_keys=False))
    cur = _current(data)
    if cur.exists() and not cur.is_symlink():
        raise RigError(f"{cur} exists but is not a symlink — remove it (the registry owns this path)")
    tmp = data / ".current.tmp"
    tmp.unlink(missing_ok=True)  # a crash between symlink+replace must not brick every later attempt
    tmp.symlink_to(Path("runs") / run_dir.name)  # RELATIVE — resolvable inside container mounts
    tmp.replace(cur)
    return run_dir.name


def _seal(run_dir: Path, status_text: str | None, *, live_digest: str | None = None,
          live_deployment: str | None = None) -> None:
    mpath = run_dir / "manifest.yaml"
    doc: dict = {"run": run_dir.name}
    if mpath.exists():
        try:
            doc = load_yaml(mpath)
        except RigError:  # seal must not be blocked by a corrupt manifest — rewrite minimally
            eprint(f"rig: warning: {mpath} was corrupt — rewriting a minimal manifest to seal")
            doc = {"run": run_dir.name, "corrupt": True}
    # Dirty-check, not a copy: seal-time edits never ran, so copying them would assert false
    # provenance. Gated on the deployment id — sealing from a DIFFERENT tree (stale run rotated
    # away by a freshly untarred artifact) must not read as "this run's config was edited".
    ups = doc.get("ups")
    last = ups[-1] if isinstance(ups, list) and ups and isinstance(ups[-1], dict) else None
    if (last is not None and live_digest and live_deployment
            and last.get("deployment") == live_deployment
            and last.get("capture_set", 1) == CAPTURE_SET  # like with like: see CAPTURE_SET
            and last.get("config") and last.get("config") != live_digest):
        doc["config_dirty_at_seal"] = True
        eprint("rig: warning: config changed after this run's last `up` — those edits never "
               "applied to the recorded data (snapshot reflects what ran)")
    if not doc.get("ended") and isinstance(doc.get("simulation"), dict):
        from .simulation_statement import capture
        capture(run_dir, doc["simulation"])
    doc["ended"] = _iso_now()
    try:
        du = subprocess.run(["du", "-sk", str(run_dir)], capture_output=True, text=True, timeout=120)
        doc["disk_kb"] = int(du.stdout.split()[0])
    except Exception:  # noqa: BLE001 — size is best-effort
        pass
    if status_text:
        doc["status_at_end"] = status_text
    atomic_write_text(mpath, yaml.safe_dump(doc, sort_keys=False))


def mark_failed(run_dir: Path, *, stage: str, error: str) -> None:
    """Record in the run's own manifest that its session never got going (`failed:` — the stage,
    the time and the error). The run still seals and removes like any other: `ended:` keeps its
    meaning. The listings read the mark, so a failed start is never shown as a plain sealed
    recording, wherever the run dir is copied."""
    mpath = run_dir / "manifest.yaml"
    doc = load_yaml(mpath)
    doc["failed"] = {"stage": stage, "at": _iso_now(), "error": error}
    atomic_write_text(mpath, yaml.safe_dump(doc, sort_keys=False))


def failure(doc: dict) -> tuple[str, str] | None:
    """(stage, first line of the error) when the run's manifest carries a `failed:` mark."""
    mark = doc.get("failed")
    if not isinstance(mark, dict):
        return None
    lines = str(mark.get("error") or "").strip().splitlines()
    return str(mark.get("stage") or "startup"), (lines[0][:300] if lines else "no reason recorded")


def _say_joined(cur: tuple[str, Path, dict], root: Path) -> None:
    """An `up` that joins a run last brought up from another deployment directory says so —
    once: this `up` becomes the run's latest, and the note is not repeated after it."""
    if (origin := up_elsewhere(cur[2], root)) is not None:
        eprint(f"rig: joining run {cur[0]}, last brought up from {origin}")


def ensure(manifest: Manifest, root: Path, *, run_uuid: uuid.UUID | None = None) -> str | None:
    """`up`'s guard: make sure an open run exists — create `_auto` if absent. NEVER rotates. Returns the
    open run id, or None when data_dir is unset (feature inert)."""
    if not manifest.data_dir:
        return None
    data = _root(manifest)
    if (cur := current_run(data)) is not None:
        return _join_run(cur, root, run_uuid)
    run_id = _open_run(manifest, root, data, None, run_uuid=run_uuid)
    eprint(f"rig: opened run {run_id} (no session was open — label one with `rig new-run <label>`)")
    return run_id


def new_run(manifest: Manifest, root: Path, label: str | None, *, force: bool = False,
            replay: dict | None = None, simulation: dict | None = None,
            run_uuid: uuid.UUID | None = None) -> str:
    """Rotate: seal the open run (if any) and open a new one. Guarded while our stacks run.
    `replay` stamps the new run as a SIL replay session (replay.py passes it; see the manifest's
    `replay:` key)."""
    if label and not _LABEL_RE.match(label):
        raise RigError(f"new-run: label '{label}' must match [A-Za-z0-9][A-Za-z0-9_-]* "
                       f"(it becomes a directory name)")
    data = _root(manifest)
    cur = current_run(data)
    _guard(manifest, force, "new-run", root=root, doc=cur[2] if cur else None)
    if cur is not None:
        digest, dep = _live_state(manifest, root)
        _seal(cur[1], None, live_digest=digest, live_deployment=dep)
        eprint(f"rig: sealed run {cur[0]}")
    run_id = _open_run(manifest, root, data, label, replay=replay, simulation=simulation, run_uuid=run_uuid)
    eprint(f"rig: opened run {run_id}")
    return run_id


def end_run(manifest: Manifest, root: Path, *, force: bool = False,
            status_text: str | None = None) -> str | None:
    """Seal the open run and remove `current`. Guarded while our stacks run; idempotent when none open.
    `root` (the deployment tree sealing from) feeds the config dirty-check — advisory, fail-soft."""
    data = _root(manifest)
    cur = current_run(data)
    if cur is None:
        eprint("rig: no active run")
        return None
    _guard(manifest, force, "end-run", root=root, doc=cur[2])
    digest, dep = _live_state(manifest, root)
    _seal(cur[1], status_text, live_digest=digest, live_deployment=dep)
    _current(data).unlink(missing_ok=True)
    failed = failure(cur[2])
    eprint(f"rig: sealed run {cur[0]}" +
           (f", recorded as failed at {failed[0]}: no session ran" if failed else ""))
    return cur[0]


def up_run(manifest: Manifest, root: Path, label: str, *, force: bool = False,
           run_uuid: uuid.UUID | None = None) -> str:
    """`up --run <label>`: join the open run when its label matches (idempotent — never mints X-2),
    else rotate to a fresh run with that label (same guard as new-run)."""
    data = _root(manifest)
    cur = current_run(data)
    # str() both sides: a label like `123` round-trips through YAML as an int in hand-written or
    # sh-generated manifests; a type mismatch must not cause a silent rotation.
    if cur is not None and str(cur[2].get("label", "")) == str(label):
        return _join_run(cur, root, run_uuid)
    return new_run(manifest, root, label, force=force, run_uuid=run_uuid)


@dataclass
class RunRow:
    run: str
    label: str
    state: str  # OPEN | sealed | failed | interrupted | corrupt
    started: str
    ended: str
    disk_kb: int | None
    replay_of: str | None = None  # SIL replay sessions name their source run
    linked: bool = False          # a symlinked registry entry (reconstruct's import) — a
    #                               reference to the archive, not a local copy
    tags: tuple[str, ...] = ()    # `rig run tag` — kept in the run's own manifest, travel with it
    failed: tuple[str, str] | None = None  # (stage, reason) of a session that never got going


def run_tags(doc: dict) -> tuple[str, ...]:
    raw = doc.get("tags")
    if not isinstance(raw, list):
        return ()
    return tuple(sorted({str(t).strip() for t in raw if str(t).strip()}))


def list_runs(manifest: Manifest, *, host: bool = False) -> list[RunRow]:
    """The deployment's registry (default) or the HOST registry seen through it (host=True: []
    when there is none — the caller decides whether to show the section)."""
    if host:
        data = host_root(manifest)
        if data is None:
            return []
    else:
        data = _root(manifest)
    return registry_rows(data)


def run_disk_kb(run_dir: Path, doc: dict) -> int | None:
    """Account for exports added after sealing without rewriting capture provenance.

    The seal-time value remains cheap for ordinary runs. A run with service exports needs
    a current measurement of the full tree: adding export bytes to the cached value would
    double-count exports already present when that value was captured or when re-imported.
    """
    saved = doc.get("disk_kb")
    saved = saved if isinstance(saved, int) and not isinstance(saved, bool) else None
    if (run_dir / "exports" / "services").is_dir():
        try:
            result = subprocess.run(["du", "-sk", str(run_dir.resolve())], capture_output=True,
                                    text=True, timeout=120)
            if result.returncode == 0:
                return int(result.stdout.split()[0])
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
            pass
    return saved


def registry_rows(data: Path) -> list[RunRow]:
    try:
        open_id = (current_run(data) or (None,))[0]
    except RigError:  # a broken `current` must not hide the registry listing
        open_id = None
    rows = []
    runs = data / "runs"
    for d in sorted(runs.iterdir()) if runs.is_dir() else []:
        if d.is_symlink() and not d.is_dir():  # dangling link: the archive moved — say so,
            rows.append(RunRow(run=d.name, label="—", state="dangling", started="?",
                               ended="—", disk_kb=None, linked=True))  # never silently vanish
            continue
        if not d.is_dir():
            continue
        try:
            doc = load_yaml(d / "manifest.yaml") if (d / "manifest.yaml").exists() else {}
        except RigError:  # open-ness outranks corruption: the operator must still see what's live
            rows.append(RunRow(run=d.name, label="?", state="OPEN" if d.name == open_id else "corrupt",
                               started="?", ended="?", disk_kb=None))
            continue
        ended = str(doc.get("ended") or "")
        failed = failure(doc)
        # A failed start is still OPEN until its session is ended, and unsealed if it never was.
        state = "OPEN" if d.name == open_id else (
            "interrupted" if not ended else "failed" if failed else "sealed")
        replay = doc.get("replay")
        rows.append(RunRow(run=d.name, label=str(doc.get("label") or "—"), state=state,
                           started=str(doc.get("started") or "?"), ended=ended or "—",
                           disk_kb=run_disk_kb(d, doc), linked=d.is_symlink(),
                           replay_of=str(replay["of"]) if isinstance(replay, dict)
                           and replay.get("of") else None, tags=run_tags(doc), failed=failed))
    return rows


def by_label(manifest: Manifest, ref: str) -> str | None:
    """The NEWEST run id whose label matches `ref` (ids are `<stamp>_<label>`, so this is a pure
    dirname check — no manifest reads at resolution time). Lets every run-ref verb accept the
    label a human remembers (`rig replay flight1 …`); an exact id always wins upstream. The
    deployment's registry first, then the host's (resolve_ref is the full grammar)."""
    for data in registries(manifest):
        labeled = _label_in(data, ref)
        if labeled is not None:
            return labeled
    return None


_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@+-]*$")


def tag_runs(manifest: Manifest, ref: str, tags: list[str], *, remove: bool = False) -> int:
    """`run tag` / `run untag`: tags live in the run's OWN manifest (`tags:` — a sorted list), so
    they travel with the run wherever it is copied, synced or exported, and every catalog reads
    them raw. Free-form; `key:value` (site:mojave, event:demo-day) is the convention the catalog
    filters by prefix. Works on a run in either registry (it is the run's metadata, not the
    registry's) and on the OPEN run (the seal rewrites the manifest with them kept)."""
    bad = [t for t in tags if not _TAG_RE.match(t)]
    if bad:
        raise RigError(f"run tag: {', '.join(bad)} — tags are [A-Za-z0-9][A-Za-z0-9_.:/@+-]* "
                       f"(e.g. site:mojave, event:demo-day, 2026-09)")
    run_id, run_dir = resolve_ref(manifest, ref, verb="run tag")
    mpath = run_dir / "manifest.yaml"
    if not mpath.exists():
        raise RigError(f"run tag: {run_dir} has no manifest.yaml — not a run dir")
    doc = load_yaml(mpath)
    have = set(run_tags(doc))
    want = (have - set(tags)) if remove else (have | set(tags))
    if remove:
        absent = sorted(set(tags) - have)
        if absent:
            eprint(f"rig run untag: {run_id}: not tagged {', '.join(absent)}")
    if want == have:
        eprint(f"rig run tag: {run_id}: unchanged [{', '.join(sorted(have))}]")
        return 0
    if want:
        doc["tags"] = sorted(want)
    else:
        doc.pop("tags", None)
    atomic_write_text(mpath, yaml.safe_dump(doc, sort_keys=False))
    eprint(f"rig run {'untag' if remove else 'tag'}: {run_id}: tags now "
           f"[{', '.join(sorted(want)) or '—'}]")
    return 0


def _not_removable(run_dir: Path) -> list[Path]:
    """Directories in the run (itself included) whose entries this user cannot remove. Removing
    an entry takes write permission on the directory that holds it, whoever owns the entry: a
    recorder that ran as root leaves directories only root can empty."""
    blocked: list[Path] = []

    def unreadable(error: OSError) -> None:
        blocked.append(Path(error.filename or run_dir))
    if not os.access(run_dir.parent, os.W_OK | os.X_OK):  # the run dir is an entry of runs/
        blocked.append(run_dir.parent)
    for folder, dirs, files in os.walk(run_dir, onerror=unreadable):  # never follows links
        if (dirs or files) and not os.access(folder, os.W_OK | os.X_OK):
            blocked.append(Path(folder))
    return sorted(set(blocked))


def _owner(path: Path) -> str:
    try:
        uid = path.stat().st_uid
    except OSError:
        return "another user"
    try:
        import pwd
        return pwd.getpwuid(uid).pw_name
    except (ImportError, KeyError):
        return f"uid {uid}"


def remove_runs(manifest: Manifest, run_ids: list[str], *, force: bool = False) -> int:
    """`run rm`: delete run dirs from THIS registry, by id (never by path — containment is the
    registry's own doctrine: a mis-typed path must not delete something outside runs/). Sealed
    runs remove freely; interrupted/corrupt need --force (their recording may be the only copy of
    a crashed session); the OPEN run NEVER removes — even --force (`current` would dangle under a
    possibly-live recorder) — `rig down --end-run` first."""
    data = _root(manifest)
    runs = (data / "runs").resolve()
    try:
        open_id = (current_run(data) or (None,))[0]
    except RigError:
        open_id = None  # a broken `current` must not block cleanup of OTHER runs
    rc = 0
    freed_kb = 0
    for rid in run_ids:
        run_dir = data / "runs" / rid
        if "/" not in rid and run_dir.is_symlink():
            # a LINKED run (reconstruct's registry import): the entry is a reference — remove
            # the link, NEVER the archive target, and no seal gate (unlinking loses nothing)
            run_dir.unlink()
            eprint(f"rig run rm: unlinked {rid} (the archived run itself is untouched)")
            continue
        if "/" in rid or not run_dir.is_dir() or run_dir.resolve().parent != runs:
            host = host_root(manifest)
            if host is not None and "/" not in rid and (host / "runs" / rid).is_dir():
                eprint(f"rig run rm: {rid} lives in the HOST registry ({host / 'runs'}) — seen "
                       f"read-through from here, removed only from a deployment that uses it")
            else:
                eprint(f"rig run rm: no run '{rid}' in this registry (ids only — see `rig runs`)")
            rc = 1
            continue
        if rid == open_id:
            eprint(f"rig run rm: {rid} is the OPEN run — never removed (a recorder may be "
                   f"writing it and `current` would dangle); `rig down --end-run` first")
            rc = 1
            continue
        doc: dict = {}
        if (run_dir / "manifest.yaml").exists():
            try:
                doc = load_yaml(run_dir / "manifest.yaml")
            except RigError:
                pass
        if not doc.get("ended") and not force:
            eprint(f"rig run rm: {rid} is not sealed (interrupted/corrupt) — its recording may "
                   f"be the only copy of that session; --force to remove anyway")
            rc = 1
            continue
        # All or nothing: a removal that stops part-way has already deleted the manifest, and
        # what is left lists as an interrupted run. Look before deleting anything.
        blocked = _not_removable(run_dir)
        if blocked:
            more = f" (and {len(blocked) - 1} more of its directories)" if len(blocked) > 1 else ""
            eprint(f"rig run rm: {rid}: nothing was removed — {blocked[0]}{more} is "
                   f"{_owner(blocked[0])}'s, and this user cannot remove what is in it (a service "
                   f"that runs as root, such as the stock bag logger, writes its files as root). "
                   f"Take the run over, then remove it:\n"
                   f"  sudo chown -R {os.getuid()}:{os.getgid()} {run_dir} && rig run rm {rid}")
            rc = 1
            continue
        kb = doc.get("disk_kb")
        if not isinstance(kb, int):
            try:
                kb = int(subprocess.run(["du", "-sk", str(run_dir)], capture_output=True,
                                        text=True, timeout=120).stdout.split()[0])
            except Exception:  # noqa: BLE001 — size is display-only
                kb = 0
        try:
            shutil.rmtree(run_dir)
        except OSError as exc:  # what the look above could not foresee (ACLs, a busy mount)
            eprint(f"rig run rm: {rid}: stopped part-way ({exc}); what is left of it is in "
                   f"{run_dir} and may list as interrupted — fix the cause, then "
                   f"`rig run rm --force {rid}`")
            rc = 1
            continue
        freed_kb += kb
        eprint(f"rig run rm: removed {rid}" + (f" ({kb // 1024} MB)" if kb else ""))
    if freed_kb:
        eprint(f"rig run rm: freed {freed_kb / 1024:.0f} MB")
    return rc


def import_runs(manifest: Manifest, paths: list[str], *, move: bool = False) -> int:
    """`run import`: adopt run dir(s) (scp'd off a vehicle, downloaded from the archive) into
    THIS registry so the id-based verbs (runs/graph/replay/reconstruct, TAB completion) cover
    them. COPY by default — the source stays the archive's; --move for same-disk adoption. Never
    touches `current` (an imported run is history, not the open session)."""
    data = _root(manifest)
    runs = data / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    _remember(data)
    host = host_root(manifest)
    rc = 0
    for raw in paths:
        src = Path(raw).expanduser()
        if not src.is_dir() or not (src / "manifest.yaml").exists():
            eprint(f"rig run import: {src} is not a run dir (no manifest.yaml)")
            rc = 1
            continue
        target = runs / src.name
        if target.exists():
            eprint(f"rig run import: {src.name} already in the registry — remove it first "
                   f"(`rig run rm`) or rename the source")
            rc = 1
            continue
        if host is not None and (host / "runs" / src.name).is_dir() \
                and src.resolve() == (host / "runs" / src.name).resolve():
            eprint(f"rig run import: {src.name} is already in the HOST registry ({host / 'runs'}) "
                   f"— visible from here read-through; nothing to import")
            continue
        try:
            doc = load_yaml(src / "manifest.yaml")
            if not doc.get("ended"):
                eprint(f"rig run import: warning: {src.name} is not sealed (`ended:` absent) — "
                       f"importing an incomplete session")
        except RigError:
            eprint(f"rig run import: warning: {src.name} has an unparseable manifest — "
                   f"importing as-is (it will list as corrupt)")
        if move:
            shutil.move(str(src), str(target))
        else:
            shutil.copytree(src, target, symlinks=True)
        eprint(f"rig run import: {src.name} {'moved' if move else 'copied'} into the registry")
    return rc


def status_info(manifest: Manifest, root: Path | None = None) -> tuple[str | None, dict | None, str | None]:
    """Describe the same registry observation for the human and JSON status outputs."""
    if not manifest.data_dir:
        return None, None, None
    try:
        cur = current_run(_root(manifest))
    except RigError as exc:
        return f"run: registry problem — {exc}", None, str(exc)
    if cur is None:
        return "run: none active", None, None
    run_id, _, doc = cur
    if "ended" in doc or failure(doc):  # a stale pointer must never lend its UUID to a new acquisition
        state = "failed" if failure(doc) else "sealed"
        return f"run: current points to {state} run {run_id}", None, None
    label = str(doc["label"]) if doc.get("label") is not None else None
    line = f"run: {label or run_id} (open since {doc.get('started', '?')}) -> runs/{run_id}"
    if (origin := up_elsewhere(doc, root)) is not None:
        line += f", last brought up from {origin}"
    return line, {"run": run_id, "label": label, "run_uuid": doc.get("run_uuid")}, None


def status_line(manifest: Manifest, root: Path | None = None) -> str | None:
    return status_info(manifest, root)[0]
