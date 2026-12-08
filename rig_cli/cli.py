"""The `rig` command line.

Taxonomy (registry plan, settled 2026-08-12): the DEPLOYMENT is the CLI's implicit noun — verbs whose
object is the deployment itself stay top-level (init/add/fetch/up/down/status/logs/pull/doctor/certify);
everything acting on a subordinate noun groups under it (config/run/registry/pkg/overlay/service/
artifact/image). The noun groups are a thin argv translation over the flat command engine below, so
every pre-registry spelling (`new-run`, `bake`, `build`, `rigify`, bare `config`, …) keeps working as a
permanent alias. The operator docs still teach the flat `build`/`bake`/`replay`/`runs`/`rigify`/
`vendor`/`unbake`, so completion offers those beside their grouped forms (completions._CANONICAL_FLAT)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import (
    RigError, __version__, bake as bake_mod, build as build_mod, certify as certify_mod,
    doctor as doctor_mod, dispatch, fleet as fleet_mod, init as init_mod, install as install_mod,
    overlay as overlay_mod, pkg as pkg_mod, promote as promote_mod, provision as provision_mod,
    registries as registries_mod,
    registry as registry_mod, registry_scaffold, resolve, rigify as rigify_mod,
    runs as runs_mod, status as status_mod,
    vendor as vendor_mod, workingcopy as workingcopy_mod,
)
from .catalog import ServiceEntry, load_catalog
from .common import eprint
from .descriptor import Descriptor, load_descriptor
from .manifest import Manifest, Sensor, load_manifest, stack_summary


def find_root() -> Path:
    """The deployment dir holds vehicle.yaml. Prefer one detected from the cwd (so `cd <deployment> && rig
    up` works with the tool installed separately); else fall back to the dir alongside this CLI (the classic
    single-repo layout where the tool and the deployment share a dir)."""
    cwd = Path.cwd()
    for d in (cwd, *cwd.parents):
        if (d / "vehicle.yaml").exists():
            return d
    return Path(__file__).resolve().parent.parent


# Verbs that act on what is ALREADY running. They must keep working when the tree no longer
# renders (a roster value this vehicle used has been moved to another one), or a running stack
# could not be stopped or even looked at through rig. They stand on the last rendered configs.
_RUNNING_VERBS = ("down", "status", "logs", "end-run")


def _load(root: Path, *, identity: bool = True,
          render: bool = True, context: str = "execution", target_overrides=None,
          last_rendered: bool = False
          ) -> tuple[Manifest, dict[str, ServiceEntry], dict[str, Descriptor]]:
    manifest = load_manifest(root, context=context, target_overrides=target_overrides,
                             tolerate_vars=last_rendered)
    for name, written in manifest.unresolved_vars:  # only ever set for the running verbs
        eprint(f"rig: warning: var '{name}' ({written}) no longer resolves — a config that uses "
               f"it stands on the render of its last `up`")
    # Most of what routes through _load CONSUMES identity (renders configs, names compose
    # projects, exports fleet env) — the mandatory-marker gate lives here, so management verbs
    # that load the manifest directly (pkg list/remove/…) keep working on an unprovisioned box.
    # `identity=False, render=False` is for commands that need only services + descriptors
    # (rig build: images have no vehicle identity).
    if identity:
        from .manifest import require_identity
        require_identity(manifest, what="this command needs a resolved vehicle identity",
                         tolerate_env=last_rendered)
        if last_rendered:  # said once, above: the fleet env's own gate must not refuse on it again
            import dataclasses
            manifest = dataclasses.replace(manifest, missing_identity=tuple(
                key for key in manifest.missing_identity if not key.startswith("env.")))
    if render:
        try:  # profiles/overlays/vars -> rendered
            manifest = resolve.materialize_manifest(manifest, root, last_rendered=last_rendered)
        except RigError as exc:
            note = runs_mod.still_running_note(manifest) if context == "execution" else None
            if note is None:
                raise
            raise RigError(f"{exc}\n  {note}") from None
        for name, why in manifest.stale_renders:
            eprint(f"rig: warning: {name} no longer renders ({why.split(' — ')[0]}) — using the "
                   f"config of its last `up` (var/rendered/{name}.yaml): what is running is what "
                   f"was last rendered")
    catalog = load_catalog(root)
    descriptors: dict[str, Descriptor] = {}
    for sensor in manifest.sensors:
        if sensor.service not in catalog:
            raise RigError(f"sensor '{sensor.name}': service '{sensor.service}' not in services.yaml")
        if sensor.service not in descriptors:
            descriptors[sensor.service] = load_descriptor(sensor.service, catalog[sensor.service].path)
    # Legacy platform-in-the-tag conflation: still honored EXACTLY as before (no composition, no
    # RIG_TARGET_PLATFORM), but deprecated — say so on every deployment-scoped command. Data-driven:
    # rig hardcodes no platform names; the in-use riggings' build matrices define them.
    if manifest.platform is None and manifest.image_tag:
        owners = sorted(s for s, d in descriptors.items() if manifest.image_tag in d.build_platforms)
        if owners:
            eprint(f"rig: DEPRECATED — images.tag '{manifest.image_tag}' is a platform name (declared "
                   f"by {', '.join(owners)}); declare `platform: {manifest.image_tag}` and let "
                   f"images.tag carry the version (pulls compose to <tag>-<platform>)")
    return manifest, catalog, descriptors


def _pairs(
    manifest: Manifest, descriptors: dict[str, Descriptor], names: list[str], *, reverse: bool = False
) -> list[tuple[Sensor, Descriptor]]:
    sensors = manifest.select(names, enabled_only=True)
    if reverse:
        sensors = list(reversed(sensors))
    return [(s, descriptors[s.service]) for s in sensors]


def _summarize(outcomes: list[dispatch.Outcome]) -> int:
    failed = [o for o in outcomes if o.returncode != 0]
    if failed:
        eprint(f"rig: {len(failed)}/{len(outcomes)} failed: {', '.join(o.sensor.name for o in failed)}")
        return 1
    return 0


# --- command handlers -------------------------------------------------------

def cmd_up(args, manifest, catalog, descriptors) -> int:
    from .artifact_runtime import check_target, run_bundle
    artifact_root = getattr(args, "rig_root", None)
    if artifact_root:
        check_target(artifact_root, manifest, check_arch=not args.dry_run)
    blocking = [i for i in doctor_mod.collect(manifest, catalog, descriptors) if i.level == doctor_mod.ERROR]
    if blocking and not args.force:
        eprint("rig: preflight failed (pass --force to override):")
        for issue in blocking:
            eprint(f"  [✗] {issue.message}")
        return 1
    if manifest.ros.domain_warning:  # a bench must not join the vehicle's domain unnoticed
        eprint(f"rig: warning: {manifest.ros.domain_warning}")
    for note in doctor_mod.shell_overrides(manifest):  # one invocation's choice: said, not blocked
        eprint(f"rig: note: {note}")
    env = dispatch.fleet_env(manifest, descriptors)
    if args.target_state:  # --standby/--active: the up-dispatch-only posture token (fleet_env pops
        env["RIG_TARGET_STATE"] = args.target_state  # it on every other verb; launchers honor it at
        #                                              `up` only, over the config's initial_state)
    run_uuid = getattr(args, "run_uuid", None)
    if run_uuid is not None and not manifest.data_dir:
        raise RigError("up --run-uuid requires a run registry (data_dir)")
    if args.run and not manifest.data_dir:  # an EXPLICIT --run must never be silently dropped
        raise RigError("up --run needs `data_dir` in vehicle.yaml (the run registry lives under it)")
    # Repeated explicit names must never launch the same Compose project twice
    # concurrently (also applies to the bundled-artifact path below).
    pairs = _pairs(manifest, descriptors, list(dict.fromkeys(args.names)))
    if not pairs:
        eprint("rig: no enabled stacks to bring up")
        return 0
    from . import field_runtime
    field_plan = field_runtime.prepare(artifact_root, manifest, descriptors, pairs, env,
                                       dry_run=args.dry_run)
    def open_run():
        if args.dry_run or not manifest.data_dir:
            return
        if args.run:
            runs_mod.up_run(manifest, args.rig_root, args.run, force=args.force, run_uuid=run_uuid)
        else:
            runs_mod.ensure(manifest, args.rig_root, run_uuid=run_uuid)
        # every up logs the effective config against the run (dedup'd; fail-soft — never blocks up)
        runs_mod.snapshot(manifest, args.rig_root, stacks=[s.name for s, _ in pairs])

    eprint(f"rig up: {manifest.vehicle} — {stack_summary([p[0] for p in pairs])}")
    if field_plan is not None:
        return field_runtime.start(artifact_root, manifest, descriptors, pairs, env, field_plan,
                                   dry_run=args.dry_run, open_run=open_run)
    open_run()
    from dataclasses import replace
    try:
        bundled = (run_bundle(artifact_root, replace(manifest, sensors=[replace(s, enabled=True) for s, _ in pairs]),
                              descriptors, env, dry_run=args.dry_run) if artifact_root else None)
        if bundled is not None:
            return bundled
        return _summarize(dispatch.run_lifecycle(pairs, env, "up", dry_run=args.dry_run))
    finally:
        # A named start of an unmodified sibling still belongs to the current field run.
        if not args.dry_run and field_runtime.has_state(artifact_root):
            from . import field_evidence
            field_evidence.record_start(artifact_root, manifest, [s.name for s, _ in pairs])


def cmd_down(args, manifest, catalog, descriptors) -> int:
    env = dispatch.fleet_env(manifest, descriptors)
    # A bare down covers what the open run's session LAUNCHED, not just the enabled rows: a replay
    # starts the disabled player and source rows by explicit name (review 2026-09-04, finding 4).
    names, stale = runs_mod.down_selection(manifest, args.names)
    extra = [n for n in names if not any(s.name == n and s.enabled for s in manifest.sensors)]
    if extra:
        eprint(f"rig down: also {', '.join(extra)} — launched by the open run's session")
    other = runs_mod.open_run_elsewhere(manifest, getattr(args, "rig_root", None)) if stale else None
    for n in stale:
        if other:  # launched from another deployment directory: say where `rig down` reaches it
            eprint(f"rig down: warning: the open run launched '{n}' from {other[1]}, and this "
                   f"vehicle.yaml does not declare it — its containers (if any) are not torn down "
                   f"here; `rig down` there stops them")
            continue
        eprint(f"rig down: warning: the open run launched '{n}', which this vehicle.yaml no longer "
               f"declares — its containers (if any) are not torn down here")
    pairs = _pairs(manifest, descriptors, list(dict.fromkeys(names)), reverse=True)
    if not pairs:
        eprint("rig: no enabled stacks to tear down")
        if args.end_run and not args.dry_run:
            runs_mod.end_run(manifest, args.rig_root, force=getattr(args, "force", False))
        return 0
    eprint(f"rig down: {manifest.vehicle} — {stack_summary([p[0] for p in pairs])}")
    if args.end_run and not args.dry_run and manifest.data_dir:
        # BEFORE the verb: `compose down` removes the containers — their docker logs go with them
        runs_mod.capture_docker_logs(manifest, also=set(extra))
    rc = _summarize(dispatch.run_lifecycle(pairs, env, "down", dry_run=args.dry_run))
    if args.purge:
        eprint("rig: purging external volumes (final teardown)")
        for sensor, desc in pairs:
            dispatch.purge_external_volumes(sensor, desc, dry_run=args.dry_run)
    if args.end_run and not args.dry_run:
        if rc != 0:
            eprint("rig: down failed — leaving the run open (cannot seal with stacks possibly live)")
            return rc
        # end_run's own guard re-checks: a PARTIAL down leaves other stacks running -> it refuses
        # (unless --force, the override `run end --force` already gives).
        runs_mod.end_run(manifest, args.rig_root, force=getattr(args, "force", False))
    return rc


def cmd_config(args, manifest, catalog, descriptors) -> int:
    env = dispatch.fleet_env(manifest, descriptors)
    pairs = _pairs(manifest, descriptors, args.names)
    from . import field_runtime
    root = getattr(args, "rig_root", None)
    if not args.dry_run and field_runtime.has_state(root):
        field_runtime.print_config(root, manifest, descriptors, pairs)
        return 0
    return _summarize(dispatch.run_verb(pairs, env, "config", dry_run=args.dry_run))


def _cmd_state_transition(args, manifest, descriptors, verb: str) -> int:
    """`rig standby` / `rig activate`: fan the operational-state verb out over the stacks that
    DECLARE the trio (rigging `verbs:` — the declaration is the support claim; `verb_args`'s
    bare-token fallback would otherwise hand `standby` to a compose-forwarding launcher as a
    compose subcommand). Undeclared = always active, skipped with a note — "everything that can
    park, parks" is the deployment semantics, so a skip is success, not an error. Ordering mirrors
    up/down: activate producers-first, standby consumers-first. rig adds NO timeouts — launchers
    own their transition budgets (activate can be O(minute+) per device: mode restore + spin-up)
    and exit nonzero on their own deadlines, exactly like `up`."""
    env = dispatch.fleet_env(manifest, descriptors)
    pairs = _pairs(manifest, descriptors, args.names, reverse=(verb == "standby"))
    if not pairs:
        eprint(f"rig: no enabled stacks to {verb}")
        return 0
    partial = sorted({d.service for _, d in pairs if d.declared_state_verbs and not d.supports_states})
    if partial:
        eprint(f"rig: partial operational-state declaration (all three or none — standby/activate/"
               f"state), skipping: {', '.join(partial)}")
    declared = [(s, d) for s, d in pairs if d.supports_states]
    skipped = [s.name for s, d in pairs if not d.declared_state_verbs]
    if skipped:
        eprint(f"rig: no state verbs (always active), skipping: {', '.join(skipped)}")
    if not declared:
        eprint(f"rig {verb}: nothing to do — no selected stack declares the operational-state verbs")
        return 0
    eprint(f"rig {verb}: {manifest.vehicle} — {stack_summary([p[0] for p in declared])}")
    return _summarize(dispatch.run_verb(declared, env, verb, dry_run=args.dry_run))


def cmd_standby(args, manifest, catalog, descriptors) -> int:
    return _cmd_state_transition(args, manifest, descriptors, "standby")


def cmd_activate(args, manifest, catalog, descriptors) -> int:
    return _cmd_state_transition(args, manifest, descriptors, "activate")


def cmd_pull(args, manifest, catalog, descriptors) -> int:
    """Pre-pull every stack's images — no containers created/restarted. The field-ops primer: pull while
    the registry is reachable, then `up` (now or later) starts from the local cache."""
    env = dispatch.fleet_env(manifest, descriptors)
    pairs = _pairs(manifest, descriptors, args.names)
    if not pairs:
        eprint("rig: no enabled stacks to pull for")
        return 0
    from . import field_runtime
    field_runtime.verify(getattr(args, "rig_root", None), manifest, descriptors, pairs)
    eprint(f"rig pull: {manifest.vehicle} — {stack_summary([p[0] for p in pairs])}")
    return _summarize(dispatch.run_verb(pairs, env, "pull", dry_run=args.dry_run))


def _status_exit(rows) -> int:
    """`rig status` exits 1 when a stack's state could not be read, and says why on stderr: an
    unreachable Docker daemon must never look like a stopped vehicle (to a person or to
    `rig fleet status`, which counts this exit as a problem)."""
    reasons = status_mod.explain(rows)
    if not reasons:
        return 0
    sys.stdout.flush()  # the table first, when both streams share a pipe
    for line in reasons:
        eprint(f"rig status: {line}")
    eprint(f"rig status: {len(reasons)} of {len(rows)} could not be read — this is not a report "
           f"that they are down")
    return 1


def cmd_status(args, manifest, catalog, descriptors) -> int:
    env = dispatch.fleet_env(manifest, descriptors)
    pairs = _pairs(manifest, descriptors, args.names)
    rows = status_mod.gather(pairs, env)
    run_line, open_run, registry_error = runs_mod.status_info(manifest, getattr(args, "rig_root", None))
    from .field_evidence import status_rows
    field_rows = status_rows(getattr(args, "rig_root", None), manifest, [sensor.name for sensor, _ in pairs])
    if getattr(args, "format", "table") == "json":  # the machine contract fleet tooling parses
        print(status_mod.as_json(manifest, rows, run_line, open_run=open_run, run_registry_error=registry_error,
                                 field_images=field_rows))
    else:
        if run_line is not None:
            print(run_line)
        print(status_mod.render(rows, verbose=args.verbose))  # stdout: the report
        for instance, components in field_rows.items():
            for component, row in components.items():
                observed = ", ".join(c["image_id"] for c in row["observed"]) or "none"
                print(f"field image {instance}/{component}: {row.get('effective_ref')} "
                      f"({row.get('phase')}); observed {observed}")
    return _status_exit(rows)


def cmd_new_run(args, manifest, catalog, descriptors) -> int:
    runs_mod.new_run(manifest, args.rig_root, args.label, force=args.force)
    return 0


def cmd_end_run(args, manifest, catalog, descriptors) -> int:
    # Snapshot the fleet state into the manifest as part of sealing (best-effort).
    env = dispatch.fleet_env(manifest, descriptors)
    rows = status_mod.gather(_pairs(manifest, descriptors, []), env)
    runs_mod.end_run(manifest, args.rig_root, force=args.force, status_text=status_mod.render(rows))
    return 0


def cmd_run_rm(args, manifest, catalog, descriptors) -> int:
    return runs_mod.remove_runs(manifest, args.runs, force=args.force)


def cmd_run_import(args, manifest, catalog, descriptors) -> int:
    return runs_mod.import_runs(manifest, args.paths, move=args.move)


def cmd_run_export(args, manifest, catalog, descriptors) -> int:
    from . import export as export_mod
    if getattr(args, "recipe", None):
        from .replay_exports import command
        return command(args, args.rig_root)
    if getattr(args, "inputs", None):
        raise RigError("run export: --input requires --recipe NAME")
    if not args.run:
        raise RigError("run export: supply RUN or --recipe NAME with a source")
    profile = args.profile
    if args.service:
        from . import service_exports
        if args.in_place or args.lossy:
            raise RigError("service export cannot use --in-place or --lossy; originals are preserved")
        return service_exports.cmd(manifest, catalog, descriptors, run_ref=args.run,
                                   service=args.service, profile=profile, instances=args.instance,
                                   force=args.force, dry_run=args.dry_run)
    if args.instance:
        raise RigError("run export: --instance requires --service")
    if args.in_place:  # no profile = the exporters' lossless defaults; a named one applies as-is
        return export_mod.cmd(manifest, catalog, descriptors, args.rig_root, run_ref=args.run,
                              profile=profile, force=args.force, dry_run=args.dry_run,
                              in_place_mode=True, lossy=args.lossy)
    if profile is None:  # exactly one declared profile needs no naming
        names = sorted(manifest.export_profiles or {})
        if len(names) != 1:
            raise RigError("run export: --profile <name> — vehicle.yaml declares "
                           + (f"{', '.join(names)}" if names else "no `export_profiles:`"))
        profile = names[0]
    return export_mod.cmd(manifest, catalog, descriptors, args.rig_root, run_ref=args.run,
                          profile=profile, force=args.force, dry_run=args.dry_run,
                          lossy=args.lossy)


def cmd_run_archive(args, manifest, catalog, descriptors) -> int:
    from . import datadir
    return datadir.archive_runs(manifest, args.runs, args.to, link=not args.no_link,
                                force=args.force)


def cmd_run_tag(args, manifest, catalog, descriptors) -> int:
    return runs_mod.tag_runs(manifest, args.run, args.tags, remove=False)


def cmd_run_untag(args, manifest, catalog, descriptors) -> int:
    return runs_mod.tag_runs(manifest, args.run, args.tags, remove=True)


def _print_runs(rows: list) -> None:
    def _size(kb):
        if kb is None:
            return "—"
        if kb < 1024:
            return f"{kb}K"
        return f"{kb / 1024:.0f}M" if kb < 1024 * 1024 else f"{kb / (1024 * 1024):.1f}G"

    replayed = any(r.replay_of for r in rows)  # the column appears only when a replay run exists
    tagged = any(r.tags for r in rows)         # …and TAGS only when a run carries any
    headers = ("RUN", "LABEL") + (("TAGS",) if tagged else ()) \
        + ("STATE", "STARTED", "ENDED", "SIZE") + (("REPLAY-OF",) if replayed else ())
    table = [headers] + [
        (r.run, r.label) + ((", ".join(r.tags) or "—",) if tagged else ())
        + (r.state + (" (link)" if r.linked and r.state != "dangling" else ""),
           r.started, r.ended, _size(r.disk_kb))
        + ((r.replay_of or "—",) if replayed else ())
        for r in rows
    ]
    widths = [max(len(row[i]) for row in table) for i in range(len(headers))]
    for row in table:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
    failed = [r for r in rows if r.failed]
    if failed:  # beside the table, not in it: why a run that looks recorded is not one
        sys.stdout.flush()  # so the notes follow the table when both streams go to one pipe
        for r in failed:
            eprint(f"rig runs: {r.run} failed at {r.failed[0]}, so no session ran: {r.failed[1]}")


def cmd_runs(args, manifest, catalog, descriptors) -> int:
    if args.names:  # `rig runs rm <id>` must not silently LIST — the verbs live under `run`
        verbs = _GROUP_VERBS["run"]
        hint = f" — did you mean `rig run {args.names[0]}`?" if args.names[0] in verbs \
            or args.names[0] == "ls" else ""
        raise RigError(f"runs takes no arguments (it lists the registry); the run verbs are "
                       f"`rig run {'|'.join(sorted(verbs))}`{hint}")
    rows = runs_mod.list_runs(manifest) if manifest.data_dir else []
    host = runs_mod.host_root(manifest)
    host_rows = runs_mod.list_runs(manifest, host=True)
    if not rows and not host_rows:
        print("no runs recorded" + (f" (host registry {host / 'runs'}: empty)" if host else ""))
        return 0
    if rows:
        _print_runs(rows)
        other = runs_mod.open_run_elsewhere(manifest, getattr(args, "rig_root", None))
        if other:  # the directory to go to for this run's stacks
            sys.stdout.flush()
            eprint(f"rig runs: {other[0]} is open and was last brought up from {other[1]}, "
                   f"not this directory")
    elif manifest.data_dir:
        print(f"no runs in this deployment's registry ({Path(manifest.data_dir) / 'runs'})")
    if host is not None:
        # the HOST registry, seen read-through: every run verb and TAB resolve these ids too;
        # `run rm`/`import` never touch it from here
        print(f"\nhost registry {host / 'runs'} (read-through):")
        if host_rows:
            _print_runs(host_rows)
        else:
            print("  empty")
    return 0


def cmd_replay(args, manifest, catalog, descriptors) -> int:
    from . import replay as replay_mod
    return replay_mod.cmd(manifest, catalog, descriptors, args.rig_root, run_ref=args.run,
                          names=args.names, label=args.label, wall_clock=args.wall_clock,
                          force=args.force, dry_run=args.dry_run, calls=args.calls,
                          export_calls=args.export_calls, auto_end_grace=args.auto_end,
                          window_from=args.window_from, window_to=args.window_to,
                          live=args.live, session=args.session,
                          start_delay=args.start_delay if args.start_delay is not None else 20.0,
                          skip_services=args.skip_services,
                          include_services=args.include_services, skip_instances=args.skip_instances)


def cmd_graph(args, manifest, catalog, descriptors) -> int:
    from . import graph as graph_mod
    return graph_mod.cmd(manifest, descriptors, run_ref=args.run, do_check=args.check,
                         contract_instance=args.contract, out=args.out)


def cmd_logs(args, manifest, catalog, descriptors) -> int:
    env = dispatch.fleet_env(manifest, descriptors)
    pairs = _pairs(manifest, descriptors, args.names)
    extra: list[str] = []
    if args.follow:
        if len(pairs) != 1:
            raise RigError("`logs -f` follows a single sensor; name exactly one")
        extra.append("-f")
    if args.tail is not None:
        extra += ["--tail", str(args.tail)]
    return _summarize(dispatch.run_verb(pairs, env, "logs", extra=extra))


def cmd_doctor(args, manifest, catalog, descriptors) -> int:
    return doctor_mod.run(manifest, catalog, descriptors, deep=args.deep)


def cmd_image_audit(args, manifest, catalog, descriptors) -> int:
    from . import audit as audit_mod
    env = dispatch.fleet_env(manifest, descriptors)
    return audit_mod.audit(manifest, descriptors, env, names=args.names, root=getattr(args, "rig_root", None))


def cmd_cleanup(args, manifest, catalog, descriptors) -> int:
    """Decommission sweep: this deployment's docker images (+ volumes) off the host. Containers
    must already be gone (`rig down`) — cleanup refuses otherwise, it never kills anything."""
    from . import cleanup as cleanup_mod
    env = dispatch.fleet_env(manifest, descriptors)
    return cleanup_mod.cleanup(args.rig_root, manifest, descriptors, env, names=args.names,
                               dry_run=args.dry_run, keep_volumes=args.keep_volumes)


def cmd_certify(args, root: Path) -> int:
    """Launcher-contract conformance. Three modes: --diff compares two --emit files; --repo certifies a
    service repo directly (its CI — no deployment tree needed); default certifies the manifest's entries."""
    import os

    if args.diff:
        return certify_mod.diff_emits(Path(args.diff[0]), Path(args.diff[1]))
    emit = Path(args.emit) if args.emit else None
    if args.repo:
        repo = Path(args.repo).resolve()
        from .descriptor import find_descriptor
        path = find_descriptor(repo)
        if path is None:
            raise RigError(f"certify: no rigging.yaml in {repo}")
        from .common import load_yaml
        service = load_yaml(path).get("service") or repo.name
        desc = load_descriptor(service, repo)
        if args.config:
            config = Path(args.config).resolve()
        elif desc.examples:  # the declared example is the natural default config to certify with
            config = (repo / desc.examples[0]).resolve()
            if not config.is_file():
                raise RigError(f"certify: rigging.yaml declares example '{desc.examples[0]}' but it "
                               f"doesn't exist — fix the declaration or pass --config")
            eprint(f"rig certify: using the declared example {desc.examples[0]}")
        else:
            raise RigError("certify --repo needs --config <file>, or an `examples:` list in rigging.yaml "
                           "(an example/instance config to drive the launcher with)")
        targets = [(service, desc, config)]
    else:
        manifest, catalog, descriptors = _load(root)
        sensors = manifest.select(args.names, enabled_only=True)
        if not sensors:
            eprint("rig certify: no enabled stacks to certify")
            return 0
        targets = [(f"{s.service}/{s.name}", descriptors[s.service], s.config) for s in sensors]
    return certify_mod.run_targets(targets, dict(os.environ), emit=emit,
                                   require_build_check=args.require_build_check)


def cmd_vendor(args, root: Path) -> int:
    """Standalone (no manifest load): copy a service's launch surface into services/<service>/."""
    if args.source:
        source = Path(args.source)
    else:
        entry = load_catalog(root).get(args.service)
        if entry is None:
            raise RigError(f"vendor {args.service}: pass --from <path>, or add it to services.yaml")
        source = entry.path
    vendor_mod.vendor(args.service, source, root)
    return 0


def cmd_init(args) -> int:
    discover = None
    if args.discover is not None:  # flag given; "" = no dir supplied -> scan the target's parent
        discover = Path(args.discover).resolve() if args.discover else Path(args.target).resolve().parent
    # --infra keeps wiring local services itself; its registry refs, and every --add, go through
    # `rig add` once the tree exists. Registry forms are resolved FIRST (offline, from the synced
    # caches): a typo must not cost a scaffold. Anything else that fails rolls the target back.
    local_infra = [t for t in args.infra or [] if not _registry_ref(t)]
    adds = [t for t in args.infra or [] if _registry_ref(t)] + list(args.add or [])
    for token in adds:
        _preflight_registry(token)
    init_mod.init(Path(args.target), vehicle_id=args.vehicle_id, infra=local_infra,
                  discover=discover, no_git=args.no_git,
                  then=(lambda root: [route_add(root, t) for t in adds]) if adds else None)
    return 0


def _registry_ref(token: str) -> bool:
    """Whether route_add reads ``token`` as a registry package: `<registry>/<name>[@ver]` with a
    configured registry — the same rule, ambiguity refusal included."""
    if "/" not in token:
        return False
    ns = token.split("/", 1)[0]
    if not any(e.name == ns for e in registries_mod.load_entries()):
        return False
    if Path(token).expanduser().exists():
        raise RigError(f"init: '{token}' is ambiguous — the directory exists AND '{ns}' is a "
                       f"configured registry; use ./{token} for the directory, or "
                       f"{token}@<version> for the registry package")
    return True


def _preflight_registry(token: str) -> None:
    """Resolve an init-time registry form (`<registry>/<name>`, `sensor:<id>`,
    `<service>:<profile>`) against the synced registry caches without installing it. Local
    paths and workspace names are left to route_add."""
    if token.startswith("sensor:"):
        install_mod.resolve_sensor(token[len("sensor:"):])
        return
    profile = ":" in token and "/" not in token and not Path(token).expanduser().exists()
    if not (_registry_ref(token) or profile):
        return
    _, _, pkg = install_mod.resolve_ref(token, history=True)
    if pkg.kind in ("overlay", "vehicle"):
        raise RigError(f"init: '{token}' is {'an overlay' if pkg.kind == 'overlay' else 'a vehicle plan'}"
                       f" — install a service, profile, sensor or suite")


def route_add(root: Path, token: str, *, as_name: str | None = None, tier: str | None = None,
              locked: bool = False) -> int:
    """ONE add grammar under both spellings (`rig add` = `rig pkg add`): local path | bare
    workspace name | registry ref (`public/zenoh-router`) | `sensor:<id>` | `<service>:<profile>`.
    An existing directory reads as a path; registry grammar reads as a ref; BOTH live at once is a
    hard error (the dependency-confusion posture) — `./` forces the directory, `@<version>` the
    package. `--locked` implies the registry reading (it reproduces registry pins)."""
    if token.startswith("sensor:"):
        return install_mod.install(root, token, as_name=as_name, locked=locked)
    if locked:  # registry semantics by definition — a path can't be --locked
        if Path(token).expanduser().exists():
            raise RigError(f"add: --locked applies to registry installs — '{token}' is a local "
                           f"path (paths are wired, not locked)")
        return install_mod.install(root, token, as_name=as_name, locked=True)
    if ":" in token and "/" not in token and not Path(token).expanduser().exists():
        return install_mod.install(root, token, as_name=as_name)  # <service>:<profile>
    if "/" in token:
        ns = token.split("/", 1)[0]
        ns_known = any(e.name == ns for e in registries_mod.load_entries())
        path_live = Path(token).expanduser().exists()
        if ns_known and path_live:
            raise RigError(f"add: '{token}' is ambiguous — the directory exists AND '{ns}' is a "
                           f"configured registry; use ./{token} for the directory, or "
                           f"{token}@<version> for the registry package")
        if ns_known:
            return install_mod.install(root, token, as_name=as_name)
    try:
        return init_mod.add_service(root, token, tier=tier, as_name=as_name)
    except RigError as exc:
        if "unknown service" not in str(exc) or "/" in token:
            raise
        try:  # bare name, not in the workspace — fall back to unqualified registry resolution
            return install_mod.install(root, token, as_name=as_name)
        except RigError as reg_exc:
            raise RigError(f"{exc}\n  (registry fallback: {reg_exc})")


def cmd_add(args, root: Path) -> int:
    return route_add(root, args.service, as_name=args.as_name, tier=args.tier,
                     locked=getattr(args, "locked", False))


def cmd_rigify(args) -> int:
    return rigify_mod.rigify(Path(args.directory), service=args.service, tier=args.tier)


def cmd_fetch(args, root: Path) -> int:
    return init_mod.fetch(root)


def cmd_config_render(args, manifest, catalog, descriptors) -> int:
    """`rig config render` — run the config pipeline (profile/overrides materialization happened at
    load) and print each instance's effective config path. Layer attribution (`config diff`) lands
    with the working-copy pipeline."""
    for sensor in manifest.select(args.names, enabled_only=False):
        print(f"{sensor.name}: {sensor.config}")
    return 0


def cmd_artifact_list(args, root: Path) -> int:
    from .artifacts import list_artifacts
    return list_artifacts(root)


def cmd_artifact_show(args, root: Path) -> int:
    from .artifacts import show
    return show(root, args.tag, format=args.format)


def cmd_artifact_rm(args, root: Path) -> int:
    from .artifacts import remove
    return remove(root, args.tags, dry_run=args.dry_run, yes=args.yes,
                  include_unbaked=args.include_unbaked)


def cmd_artifact_prune(args, root: Path) -> int:
    from .artifacts import prune
    return prune(root, keep=args.keep, dry_run=args.dry_run, yes=args.yes,
                 include_unbaked=args.include_unbaked)


def _optional_root(args) -> Path | None:
    """The cwd deployment when there is one — for verbs whose deployment half is optional
    (yank/discard fix-ups run only when a deployment is actually present)."""
    try:
        root = (args.root or find_root()).resolve()
        return root if (root / "vehicle.yaml").exists() else None
    except RigError:
        return None


def cmd_registry(args) -> int:
    """Registry verbs — authoring (init/validate/index, on a registry tree) and client management
    (add/remove/list/sync, on ~/.rig). All deployment-independent."""
    if args.registry_cmd == "init":
        return registry_scaffold.registry_init(Path(args.directory), namespace=args.namespace)
    if args.registry_cmd == "add":
        registries_mod.add_entry(args.name, url=args.url, path=args.path, front=args.front)
        return 0
    if args.registry_cmd == "remove":
        registries_mod.remove_entry(args.name)
        return 0
    if args.registry_cmd == "list":
        return registries_mod.list_registries()
    if args.registry_cmd == "sync":
        return registries_mod.sync(args.names or None)
    if args.registry_cmd in ("pending", "push", "discard"):
        from . import publish as publish_mod
        if args.registry_cmd == "pending":
            return publish_mod.pending(args.name)
        if args.registry_cmd == "push":
            return publish_mod.push(args.name, args.branches, all_pending=args.all_pending,
                                    pr=args.pr)
        return publish_mod.discard(args.name, args.branches, all_pending=args.all_pending,
                                   root=_optional_root(args))
    root = Path(args.directory).resolve()
    if args.registry_cmd == "validate":
        return registry_mod.cli_validate(root)
    return registry_mod.cli_index(root)


def cmd_pkg(args) -> int:
    if args.pkg_cmd == "search":
        return pkg_mod.search(args.query, kind=args.kind, registry=args.registry)
    try:  # inside a deployment, info also reports the local install state — outside, it's silent
        root = (args.root or find_root()).resolve()
        root = root if (root / "vehicle.yaml").exists() else None
    except RigError:
        root = None
    return pkg_mod.info(args.ref, root=root, versions=args.versions)


def cmd_build(args, root: Path) -> int:
    # Building images consumes NO vehicle identity (service list + descriptors + registry/tag +
    # ROS_DISTRO) and never renders configs — a fleet deployment builds on any box.
    manifest, catalog, descriptors = _load(root, identity=False, render=False, context="deployment",
                                         target_overrides={"platform": args.platform, "arch": args.arch})
    return build_mod.build(manifest, descriptors, registry=args.registry, tag=args.tag,
                           dry_run=args.dry_run, jobs=args.jobs, root=root,
                           platform=args.platform, arch=args.arch, no_cache=args.no_cache,
                           base_image=args.base_image, scopes=args.scope, verbose=args.verbose,
                           offline=args.offline, check=args.check, services=args.services)


def cmd_image_adopt(args, root: Path) -> int:
    """`rig image adopt REF`: a hand-built or hand-pushed image gets a build-catalog row from its
    registry manifest, marked adopted — never another row's provenance (image_catalog.adopt)."""
    from .image_catalog import adopt
    manifest, _, _ = _load(root, identity=False, render=False, context="deployment")
    return adopt(root, manifest, args.ref, like=args.like, registry=args.registry, dry_run=args.dry_run)


def cmd_src(args, root: Path) -> int:
    """`rig src sync`: fetch every git source this deployment's builds need into the local
    mirrors ($RIG_HOME/cache/git), so `rig build --offline` can build without the network."""
    from . import build_sources
    manifest, catalog, descriptors = _load(root, identity=False, render=False, context="deployment")
    reqs = build_sources.requirements(manifest, descriptors, root)
    if not reqs:
        eprint("rig src sync: no build of this deployment needs a git source")
        return 0
    done, problems = build_sources.sync(reqs)
    for line in done:
        eprint(f"  ✓ {line}")
    for line in problems:
        eprint(f"  ✗ {line}")
    eprint(f"rig src sync: {len(done)} of {len(reqs)} source(s) in the local mirrors"
           + (" — `rig build --offline` can build them" if not problems else ""))
    return 1 if problems else 0


def cmd_bake(args, root: Path) -> int:
    if (root / "var/image-overrides/state.json").is_file():
        eprint("rig bake: local field image selections apply only to this extraction. "
               "The new artifact uses its declared release images.")
    if args.replay_player and not args.include_replay:
        raise RigError("bake --replay-player requires --include-replay")
    tag = args.tag
    if tag is None:
        from .common import load_yaml
        from .interpolate import referenced_vars

        # Artifact naming comes from the deployment file, even for a fleet bake: do not
        # resolve vehicle-local identity or shell variables just to choose its filename.
        images = load_yaml(root / "vehicle.yaml").get("images") or {}
        value = images.get("tag") if isinstance(images, dict) else None
        if (isinstance(value, bool) or not isinstance(value, (str, int, float))
                or not str(value).strip()):
            raise RigError("bake: pass --tag or set images.tag in vehicle.yaml")
        tag = str(value)
        if referenced_vars(tag):
            raise RigError("bake: images.tag in vehicle.yaml is templated — pass --tag to name "
                           "the artifact without resolving per-vehicle values")
    from .common import safe_component
    safe_component(tag, what="bake --tag")
    if args.include_replay:
        from .bake_replay import deployment_inputs
        with deployment_inputs(root, player=args.replay_player,
                               target_overrides={"platform": args.platform, "arch": args.arch}) as inputs:
            return _bake_inputs(args, inputs, tag, output_root=root)
    return _bake_inputs(args, root, tag, output_root=root)


def _bake_inputs(args, root, tag, *, output_root):
    # Fleet-ness is a property of the deployment, not a flag: {{var}} references anywhere mean
    # bake stages the UNRESOLVED tree (a mandatory-marker deployment can't even load resolved
    # here — bake never reads vehicle.local.yaml/shell vars by design).
    if bake_mod.is_fleet(root):
        bake_mod.bake_fleet(root, tag, registry=args.registry,
                            bundle_images=args.bundle_images, platform=args.platform, arch=args.arch,
                            overwrite=args.overwrite, include_replay=args.include_replay,
                            output_root=output_root, allow_local=args.allow_local)
        return 0
    manifest, catalog, descriptors = _load(root, context="deployment", identity=False, render=False,
                                         target_overrides={"platform": args.platform, "arch": args.arch})
    from dataclasses import replace
    from .targets import deployment_target
    from .manifest import require_identity
    active = {s.service for s in manifest.sensors if s.enabled}
    if args.include_replay:
        from .bake_replay import selected_rows
        active.update(s.service for s in selected_rows(manifest, descriptors))
    target = deployment_target(manifest, {n: d for n, d in descriptors.items() if n in active},
                               platform=args.platform, arch=args.arch,
                               required=args.bundle_images or args.include_replay or bool(manifest.build_catalog))
    overrides = {k: v for k, v in (("platform", target.runtime), ("arch", target.arch)) if v}
    manifest = replace(manifest, platform=target.runtime, arch=target.arch,
                       vars={**manifest.vars, **overrides},
                       missing_identity=tuple(k for k in manifest.missing_identity if k not in overrides))
    require_identity(manifest, what="bake")
    manifest = resolve.materialize_manifest(manifest, root)
    env = dispatch.fleet_env(manifest, descriptors)
    bake_mod.bake(root, manifest, catalog, descriptors, env, tag, registry=args.registry,
                  bundle_images=args.bundle_images, platform=args.platform, arch=args.arch,
                  overwrite=args.overwrite, include_replay=args.include_replay,
                  output_root=output_root, allow_local=args.allow_local)
    return 0


def cmd_unbake(args, root: Path) -> int:
    artifact = Path(args.artifact)
    into = Path(args.into) if args.into else (root / "var" / "unbaked" / artifact.name.split(".tar")[0])
    bake_mod.unbake(artifact, into)
    return 0


_HANDLERS = {
    "up": cmd_up,
    "down": cmd_down,
    "standby": cmd_standby,
    "activate": cmd_activate,
    "cleanup": cmd_cleanup,
    "config": cmd_config,
    "pull": cmd_pull,
    "status": cmd_status,
    "logs": cmd_logs,
    "doctor": cmd_doctor,
    "image-audit": cmd_image_audit,
    "new-run": cmd_new_run,
    "end-run": cmd_end_run,
    "runs": cmd_runs,
    "run-rm": cmd_run_rm,
    "run-import": cmd_run_import,
    "run-export": cmd_run_export,
    "run-tag": cmd_run_tag,
    "run-archive": cmd_run_archive,
    "run-untag": cmd_run_untag,
    "graph": cmd_graph,
    "replay": cmd_replay,
    "config-render": cmd_config_render,
}


# --- noun-group translation over the flat engine ----------------------------
# (group, verb) -> the flat command it runs. Groups that are real subparsers (registry, and pkg
# when it lands) are NOT here — argparse owns them directly.
_GROUP_VERBS: dict[str, dict[str, str]] = {
    "config": {"show": "config", "render": "config-render", "diff": "config-diff"},
    "run": {"new": "new-run", "end": "end-run", "list": "runs", "retrofit": "run-retrofit",
            "rm": "run-rm", "import": "run-import", "export": "run-export",
            "tag": "run-tag", "untag": "run-untag", "archive": "run-archive", "replay": "replay",
            "diff": "run-diff"},
    "catalog": {"search": "catalog-search", "list": "catalog-search", "add": "catalog-add",
                "remove": "catalog-remove", "rm": "catalog-remove", "roots": "catalog-roots"},
    "artifact": {"bake": "bake", "unbake": "unbake", "list": "artifact-list",
                 "show": "artifact-show", "rm": "artifact-rm", "prune": "artifact-prune",
                 "upgrade-runtime": "artifact-upgrade-runtime"},
    "image": {"build": "build", "pull": "pull", "audit": "image-audit", "adopt": "image-adopt",
              "show": "image-show", "swap": "image-swap", "apply": "image-apply",
              "restore": "image-restore"},
    "service": {"rigify": "rigify", "vendor": "vendor", "certify": "certify"},
}
# Not-yet-implemented grouped verbs get a pointed error instead of an "unknown sensor" mystery.
_GROUP_PENDING: dict[tuple[str, str], str] = {}

# Every noun with a `list` subcommand — group-translated OR real subparser — accepts `ls`.
_LS_NOUNS = {"run", "artifact", "registry", "pkg", "overlay", "fleet", "catalog"}


def translate_argv(argv: list[str]) -> list[str] | None:
    """Rewrite a canonical grouped spelling (`rig run list`, `rig artifact bake`) onto the flat
    engine. Global flags before the command (--root X) are preserved. Returns None after printing a
    synthesized group help (`rig run`, `rig run --help`) — the caller exits 0. Bare `config` is NOT
    a group here: it stays the legacy alias for `config show`."""
    i = 0
    while i < len(argv):  # skip global flags to find the command token
        tok = argv[i]
        if tok in ("-h", "--help", "--version") or not tok.startswith("-"):
            break
        i += 2 if tok == "--root" else 1  # --root takes a value; --root=X is one token
    if i >= len(argv):
        return argv
    noun = argv[i]
    if noun == "run" and argv[i + 1:i + 2] == ["replay"]:
        return translate_argv(argv[:i] + argv[i + 1:])
    if noun == "replay" and argv[i + 1:i + 2] in (["check"], ["prepare"]):
        return argv[:i] + ["replay-" + argv[i + 1]] + argv[i + 2:]
    if noun == "sim" and argv[i + 1:i + 2] in (["check"], ["up"], ["down"]):
        return argv[:i] + ["sim-" + argv[i + 1]] + argv[i + 2:]
    # `ls` aliases `list` under every noun that has one — rewritten HERE so it covers both the
    # group-translated nouns and the real argparse subparsers (whose dispatch compares the
    # canonical string) without touching either. Alias doctrine: parses forever, menus never
    # advertise it.
    if noun in _LS_NOUNS and i + 1 < len(argv) and argv[i + 1] == "ls":
        argv = argv[:i + 1] + ["list"] + argv[i + 2:]
    verbs = _GROUP_VERBS.get(noun)
    if verbs is None:
        return argv
    rest = argv[i + 1:]
    if noun == "catalog" and (not rest or rest[0] not in verbs):
        return argv[:i] + ["catalog-search"] + rest  # `rig catalog site:mojave --since 2026-08`
    if noun != "config" and (not rest or rest[0] in ("-h", "--help")):
        from .help_text import group_help
        print(group_help(noun, verbs, build_parser()))
        return None
    if not rest:
        return argv  # bare `config` = legacy show-all
    if (noun, rest[0]) in _GROUP_PENDING:
        raise RigError(f"{noun} {rest[0]}: not yet — {_GROUP_PENDING[(noun, rest[0])]}")
    if rest[0] in verbs:
        return argv[:i] + [verbs[rest[0]]] + rest[1:]
    if noun == "config":
        return argv  # `rig config <sensor…>` — legacy positional names
    raise RigError(f"rig {noun}: unknown verb '{rest[0]}' (expected: {', '.join(sorted(verbs))})")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rig", description="vehicle-level stack orchestrator (infra · sensors · autonomy)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="noun groups (canonical forms; the flat spellings above stay as permanent aliases):\n"
               "  rig config   show | render | diff\n"
               "  rig run      new | end | list | rm | import | export | tag | untag |\n"
               "               archive | retrofit | replay\n"
               "  rig catalog  [query] [filters] | add | remove | roots\n"
               "  rig registry init | add | remove | list | sync | validate | index |\n"
               "               pending | push | discard\n"
               "  rig pkg      search | info | list | outdated | add | remove | upgrade |\n"
               "               lock | save | promote | repin | rebase | yank\n"
               "  rig overlay  apply | remove | reorder | list\n"
               "  rig setup    first-run host setup; --shell wires PATH and completion\n"
               "  rig completion bash|zsh (print TAB-completion script)\n"
               "  rig service  rigify | vendor | certify\n"
               "  rig artifact bake | unbake | list | show | rm | prune | upgrade-runtime\n"
               "  rig image    build | pull | audit | adopt | show | swap | apply | restore\n"
               "  rig fleet    list | status | sync | up | down    (GCS-side fan-out; fleet.yaml)\n"
               "  (`ls` aliases `list` under every noun above)\n\n"
               "replay and portable builds:\n"
               "  rig replay check RUN                inspect inputs and destination readiness\n"
               "  rig replay prepare RUN --recipe NAME [--player PATH|PINNED_REF]\n"
               "                                      adapt legacy inputs; optionally add a player\n"
               "  rig replay --recipe NAME            run with local recipe and source binding\n"
               "  rig image build --scope deployment,replay --dry-run\n"
               "                                      preview deployment + replay companion builds\n"
               "  --platform = runtime (jp6m/dev); --arch = Linux CPU (arm64/amd64).\n"
               "  Build defaults to the full matrix. Use each command's -h for scope rules,\n"
               "  replay.start policy, recipe locations, legacy support and examples.")
    parser.add_argument("--version", action="version", version=f"rig {__version__}")
    parser.add_argument("--root", type=Path, default=None,
                        help="deployment root holding vehicle.yaml (default: detected from the cwd, "
                             "else alongside the CLI)")
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<command>")

    def add(name, help_text):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("names", nargs="*", help="sensor name(s); default: all enabled")
        return p

    up = add("up", "bring sensors up (producers first; equal order within a tier starts together)")
    up.add_argument("--dry-run", action="store_true", help="print the exact launcher invocations only")
    up.add_argument("--force", action="store_true", help="bring up even if preflight reports errors")
    up.add_argument("--run", default=None, metavar="LABEL",
                    help="join the open run with this label, or rotate to a new one (bare up never rotates)")
    up.add_argument("--run-uuid", type=runs_mod.parse_run_uuid, metavar="UUID",
                    help="use this shared UUID when opening the run, or require it to match on join "
                         "(fleet up supplies it automatically)")
    up.add_argument("--roster", default=None, metavar="SHA256",
                    help="refuse unless this deployment's fleet.yaml has this sha256 — `rig fleet "
                         "up` passes it when roster rows carry values, so a vehicle never starts "
                         "on a roster the ground station did not check")
    posture = up.add_mutually_exclusive_group()
    posture.add_argument("--standby", action="store_const", const="standby", dest="target_state",
                         help="come up parked: export RIG_TARGET_STATE=standby (overrides each "
                              "config's initial_state; declared-state services only)")
    posture.add_argument("--active", action="store_const", const="active", dest="target_state",
                         help="come up running: export RIG_TARGET_STATE=active (overrides "
                              "initial_state: standby configs)")

    sb = add("standby", "park declared stacks (reverse order): ready but quiet — lifecycle idle, "
                        "devices in low-power mode; health is unaffected")
    sb.add_argument("--dry-run", action="store_true", help="print the exact launcher invocations only")

    ac = add("activate", "wake declared stacks (producers first): devices to normal, running")
    ac.add_argument("--dry-run", action="store_true", help="print the exact launcher invocations only")

    down = add("down", "tear sensors down (reverse groups; equal order within a tier stops together)")
    down.add_argument("--dry-run", action="store_true")
    down.add_argument("--purge", action="store_true", help="also remove declared external volumes (FINAL teardown)")
    down.add_argument("--end-run", action="store_true", dest="end_run",
                      help="capture every container's docker logs into the run (.rig/logs/), then "
                           "after a successful FULL down, seal it (stamps ended: + size)")
    down.add_argument("--force", action="store_true",
                      help="with --end-run: seal although stacks the run launched are still "
                           "running (a partial down, or stacks another deployment directory "
                           "started) — the same override `rig run end --force` gives; "
                           "`rig fleet down --force` forwards it")

    cl = sub.add_parser("cleanup", help="decommission: remove this deployment's docker images + "
                                        "volumes from the host (after the final `rig down`, "
                                        "before deleting the tree)")
    cl.add_argument("names", nargs="*",
                    help="instance name(s); default: ALL, disabled included — decommission "
                         "covers the whole tree")
    cl.add_argument("--dry-run", action="store_true",
                    help="print every ref/volume that would be removed; touches nothing")
    cl.add_argument("--keep-volumes", action="store_true", dest="keep_volumes",
                    help="images only — leave declared external volumes and project volume residue")

    nr = sub.add_parser("new-run", help="rotate: seal the open run (if any) and open a new one")
    nr.add_argument("label", nargs="?", default=None, help="session label (dir becomes <stamp>_<label>)")
    nr.add_argument("--force", action="store_true",
                    help="rotate even while stacks run (late writes land in the sealed run)")
    nr.add_argument("names", nargs="*", default=[], help=argparse.SUPPRESS)

    er = sub.add_parser("end-run", help="seal the open run: stamp ended + status table, remove `current`")
    er.add_argument("--force", action="store_true", help="seal even while stacks run")
    er.add_argument("names", nargs="*", default=[], help=argparse.SUPPRESS)

    rn = sub.add_parser("runs", help="list the run registry (OPEN / sealed / failed / interrupted)")
    rn.add_argument("names", nargs="*", default=[], help=argparse.SUPPRESS)

    sim = sub.add_parser("sim", help="attach a deployment to a running simulator's ROS graph "
                                      "(Isaac Sim, or an external simulator the recipe names)",
                         description="Use rig sim check/up --recipe NAME, or rig sim down --end-run. "
                                     "Version-2 recipes use sessions/NAME.yaml or an explicit YAML path.")
    sim.set_defaults(sim_help=True)
    for verb in ("check", "up"):
        sp = sub.add_parser("sim-" + verb, prog=f"{parser.prog} sim {verb}",
                            help=f"{verb} a simulator attach session")
        sp.add_argument("--recipe", required=True, metavar="NAME|YAML")
        sp.add_argument("--attach", action="store_true", help="attach to an already running scene (the default)")
        sp.add_argument("--dry-run", action="store_true", help="inspect without creating a run or starting services")
        sp.add_argument("--pull", choices=("missing", "always", "never"), default="missing")
        sp.add_argument("--json", action="store_true", help="print the plan as JSON")
        sp.add_argument("--format", choices=("text", "json"), default="text")
        sp.add_argument("--label", help="label for the simulation run")
    sd = sub.add_parser("sim-down", prog=f"{parser.prog} sim down",
                        help="stop the saved simulation session; leave the simulator running")
    sd.add_argument("--dry-run", action="store_true")
    sd.add_argument("--end-run", action="store_true", help="seal the simulation run after successful teardown")

    rp = sub.add_parser("replay", help="replay broad recorded inputs into this deployment; "
                                       "check/prepare inspect and adapt runs without starting services")
    rp.add_argument("run", nargs="?", metavar="RUN",
                    help="source run ID/label, run directory, ROS 2 bag directory or single bag file; "
                         "required unless --recipe provides a source")
    rp.add_argument("--recipe", metavar="NAME|YAML", help="sessions/NAME.yaml, then replay/NAME.yaml, or an explicit path; "
                    "reuses the prepared local source binding unless RUN overrides it")
    rp.add_argument("--use-proxies", action="store_true",
                    help="legacy broad service-proxy opt-in; prefer recipe inputs or --input per target; "
                         "missing/stale proxies are errors; never generates proxies")
    rp.add_argument("--input", action="append", default=[], dest="inputs", metavar="TARGET=CHOICE",
                    help="choose bags or instance:NAME as original, profile:NAME, or proxy:ID; "
                         "repeatable; overrides recipe.inputs without --use-proxies")
    rp.add_argument("--selection", choices=("broad", "recorded"), default="broad",
                    help="broad bag topics (default), or recorded-graph subscription selection; "
                         "both use automatic recorded-call selection unless the recipe overrides it")
    rp.add_argument("names", nargs="*", metavar="NAME",
                    help="additional destination instances to start despite replay.start policy; "
                         "recording-capable instances still use recordings unless --live. "
                         "Version 2 uses session.instances and cannot add unlisted names")
    rp.add_argument("--live", action="append", default=[], metavar="NAME",
                    help="force an instance LIVE although the run holds its recordings (HIL: "
                         "replay the rest, run the real device); repeatable")
    rp.add_argument("--skip-service", action="append", default=[], dest="skip_services", metavar="SERVICE",
                    help="omit every instance of a service, its source recordings and bag topics "
                         "with proven exclusive ownership; repeatable. "
                         "Use --skip-service camera-service to replay without cameras/video")
    rp.add_argument("--include-service", action="append", default=[], dest="include_services", metavar="SERVICE",
                    help="start every instance with this service: key (not name:); repeatable; "
                         "version 2 uses session.instances instead")
    rp.add_argument("--skip-instance", action="append", default=[], dest="skip_instances", metavar="NAME",
                    help="omit one instance, its source recordings and bag topics with proven "
                         "exclusive ownership; repeatable")
    rp.add_argument("--session", default=None, metavar="PREFIX",
                    help="select a camera/source recording session prefix; does not select the "
                         "bag sessions (use recipe bags selections or legacy bag.logger/session)")
    rp.add_argument("--startup", choices=("legacy", "coordinated"), default="legacy",
                    help="legacy timer (default), or held startup with verified consumer endpoints "
                         "and a common release; coordinated requires compatible packages and images")
    rp.add_argument("--startup-timeout", type=float, default=300.0, metavar="S",
                    help="overall coordinated startup deadline, including settling (default 300s)")
    rp.add_argument("--ready-timeout", type=float, default=120.0, metavar="S",
                    help="coordinated participant readiness timeout from launch (default 120s)")
    rp.add_argument("--start-delay", dest="start_delay", type=float, default=None, metavar="S",
                    help="legacy: timer from startup; coordinated: settling interval after readiness "
                         "(defaults: legacy 20s, coordinated 0s). Zero still uses a coordinated common release")
    rp.add_argument("--label", default=None,
                    help="label for the NEW replay run (default: replay-<source-run>)")
    rp.add_argument("--export-calls", action="store_true", dest="export_calls",
                    help="print the source run's recorded service calls as a schema-1 call "
                         "script on stdout (redirect to a file, edit, replay with --calls). "
                         "Opens no replay run; uses one player container; takes no instance names")
    rp.add_argument("--calls", default=None, metavar="FILE",
                    help="call-script YAML (schema 1): inject/retime service calls; overrides "
                         "recipe calls and recorded requests before event-content validation; "
                         "bootstrap one with --export-calls")
    rp.add_argument("--from", dest="window_from", default=None, metavar="S",
                    help="start S seconds from the selected bag timeline start (the "
                         "same zero as call-script t). The player seeks "
                         "there AND restores the latched topics (/tf_static…) the seek would skip")
    rp.add_argument("--to", dest="window_to", default=None, metavar="S",
                    help="stop the replay at S seconds from bag start (exclusive; past the bag "
                         "end clamps). The player exits there, so --auto-end composes: "
                         "sweeps are a shell loop over windows")
    rp.add_argument("--wall-clock", action="store_true", dest="wall_clock",
                    help="no /clock or use_sim_time; bag replay defaults to sim time, while "
                         "source-only replay without bags always uses wall time")
    rp.add_argument("--force", action="store_true",
                    help="override ordinary deployment preflight and the clean-host guard; "
                         "does not bypass recipe, input, image or player-capability errors")
    rp.add_argument("--fast", action="store_true",
                    help="reuse previous file hashes when path, identity, size and timestamps are unchanged; "
                         "hash changed/uncached files normally; keep plan, image and startup checks")
    rp.add_argument("--auto-end", nargs="?", type=int, const=10, default=None, metavar="GRACE_S",
                    dest="auto_end",
                    help="wait for the player to finish the bag, breathe GRACE_S seconds "
                         "(default 10 — consumers drain, the B-side bag finishes writing), then "
                         "run the full `down --end-run` — unattended/batch SIL. Never tears "
                         "down on uncertainty; Ctrl+C leaves the session up. Incompatible with "
                         "the player config's loop: true (the bag never ends)")
    rp.add_argument("--dry-run", action="store_true",
                    help="preview selection without writes or containers; playback also prints "
                         "launcher commands once required source preparation is available")
    rp.add_argument("--pull", choices=("missing", "always", "never"), default="missing",
                    help="runtime image policy: fetch missing native images (default), refresh "
                         "selected references, or require cached images. Replay and real prepare "
                         "acquire images; check and dry-run only report proposed pulls")
    for verb in ("check", "prepare"):
        check = sub.add_parser("replay-" + verb, parents=[rp], add_help=False,
                               prog=f"{parser.prog} replay {verb}",
                               help=f"{verb} a deployment for replay without starting its services")
        check.add_argument("--json", action="store_true", help="machine-readable plan and diagnostics")
        check.add_argument("--format", choices=("text", "json"), default="text", help="report format")
        if verb == "prepare":
            check.add_argument("--player", metavar="PATH|PINNED_REF",
                               help="add a missing bag_player row to vehicle.yaml (enabled: false, "
                                    "order: 999), route and config; use a player/rig-infra checkout "
                                    "or registry ref pinned with @VERSION. Existing rows are kept")

    gr = sub.add_parser("graph", help="inspect observed pub/sub/service topology from a run",
                        description="Inspect graph epochs recorded by the rig-infra observer "
                                    "or the legacy bag logger.")
    gr.add_argument("run", nargs="?", default=None,
                    help="run id or run-dir path (default: the open run, else the newest)")
    gr.add_argument("--check", action="store_true",
                    help="compare observed vs optional interface: declarations (WARN-only; "
                         "not required for broad replay)")
    gr.add_argument("--contract", metavar="INSTANCE", default=None,
                    help="print an interface: scaffold from the instance's observed edges "
                         "(paste into the service repo's rigging.yaml)")
    gr.add_argument("-o", "--out", metavar="FILE", default=None,
                    help="write the materialized union (epoch-shaped YAML) instead of the report")
    gr.add_argument("names", nargs="*", default=[], help=argparse.SUPPRESS)

    rec = sub.add_parser("reconstruct", help="a run dir back into a runnable tree — extract its "
                                             "captured artifact (verified), overlay a config "
                                             "snapshot, localize; works with no deployment handy")
    rec.add_argument("run", help="run dir path (an id resolves only inside a deployment)")
    rec.add_argument("--into", default=None, metavar="DIR",
                     help="destination tree (default: ./<run-id>-tree)")
    rec.add_argument("--platform", default=None,
                     help="replay runtime; default: destination provisioning or service replay default; "
                          "use recorded to retain the source runtime")
    rec.add_argument("--config", default=None, metavar="DIGEST12",
                     help="overlay this config snapshot from the run's .rig/config/ (default: "
                          "as-opened for native captures, the LAST ups snapshot for retrofits)")
    rec.add_argument("--copy-run", action="store_true", dest="copy_run",
                     help="COPY the source run into the tree's registry instead of the default "
                          "symlink (portable tree; duplicates the bags)")
    rec.add_argument("--no-import", action="store_true", dest="no_import",
                     help="don't put the source run in the tree's registry at all")
    rec.add_argument("--registry", default=None, metavar="HOST",
                     help="localize images.registry too (tree-local vehicle.local.yaml): the docker "
                          "registry HOST[:port][/ns] this bench pulls from — the run's tag/base pins "
                          "stay, only the host swaps (machine-wide instead: provision --registry)")
    rec.add_argument("--enable-replay", dest="enable_replay", default=None, metavar="PATH|REF",
                     help="wire a missing SIL player: the ros2-bag-player dir or a rig-infra "
                          "checkout, or a registry ref (public/ros2-bag-player@1.20.0) — adds the "
                          "route, config/autonomy/bag_player.yaml and the enabled: false, order: 999 "
                          "row; no-op when the tree already carries the player")

    rrm = sub.add_parser("run-rm", help="remove run(s) from the registry by id (canonical: "
                                        "run rm) — sealed freely, interrupted with --force, "
                                        "the OPEN run never")
    rrm.add_argument("runs", nargs="+", help="run id(s) — see `rig runs`")
    rrm.add_argument("--force", action="store_true",
                     help="also remove unsealed (interrupted/corrupt) runs")

    rim = sub.add_parser("run-import", help="adopt run dir(s) into this registry (canonical: "
                                            "run import) — copied by default, so id-based verbs "
                                            "and completion cover archived runs")
    rim.add_argument("paths", nargs="+", help="path(s) to run dirs (scp'd/downloaded)")
    rim.add_argument("--move", action="store_true",
                     help="move instead of copy (same-disk adoption)")

    rex = sub.add_parser("run-export", help="produce a SLIM copy of a sealed run under "
                                            "<run>/exports/<profile>/ ON the vehicle (canonical: "
                                            "run export): the profile's `omit` globs leave files "
                                            "out, services whose rigging declares `export:` "
                                            "re-write their own data smaller (the bag logger: "
                                            "zstd_small, topics dropped), the rest is hardlinked. "
                                            "`rig fleet sync --profile` pulls it")
    rex.add_argument("run", nargs="?", help="run id, label (newest), or run-dir path — sealed; never the OPEN run")
    rex.add_argument("--recipe", metavar="NAME|YAML",
                     help="build the bag and recording profiles selected by a replay recipe")
    rex.add_argument("--input", action="append", default=[], dest="inputs", metavar="TARGET=CHOICE",
                     help="with --recipe: override bags or instance:NAME using original, "
                          "profile:NAME, or proxy:ID (repeatable)")
    rex.add_argument("--profile", default=None, metavar="NAME",
                     help="with --service: a service-defined profile (default: service's default); "
                          "otherwise a vehicle.yaml export_profiles entry")
    rex.add_argument("--service", metavar="SERVICE",
                     help="create reusable service-only exports under RUN/exports/services/; "
                          "originals and existing generations are preserved")
    rex.add_argument("--instance", action="append", default=[], metavar="RECORDED_NAME",
                     help="with --service: limit to this original recorded name (repeatable)")
    rex.add_argument("--in-place", action="store_true", dest="in_place",
                     help="REWRITE the data inside the run instead of making a copy — reclaims "
                          "disk: the bag logger re-writes each session at the preset (default "
                          "zstd_small), verifies per-topic message counts against the original, "
                          "then swaps it in. No --profile = the lossless defaults; nothing is "
                          "ever omitted/deleted; works on any run that holds the data, old ones "
                          "and other deployments' included")
    rex.add_argument("--lossy", action="store_true",
                     help="with --in-place: allow profile options that DROP data for good "
                          "(excluded topics, an allow-list, a time window)")
    rex.add_argument("--force", action="store_true",
                     help="with --service: regenerate, retaining old generations; otherwise "
                          "replace an existing whole-run export; in place: "
                          "rewrite again although the run manifest records these options")
    rex.add_argument("--dry-run", action="store_true", dest="dry_run",
                     help="print what would be kept/omitted and which exporters would run")

    rar = sub.add_parser("run-archive", help="move sealed runs' BYTES off this registry to "
                                             "<to>/<vehicle>/<id> (a drive, a NAS) and keep a "
                                             "LINKED entry (canonical: run archive) — runs/replay/"
                                             "TAB still resolve them, `run rm` unlinks, an "
                                             "unmounted drive lists as dangling; the root joins "
                                             "`rig catalog`")
    rar.add_argument("runs", nargs="+", help="run id(s) in THIS registry — see `rig runs`")
    rar.add_argument("--to", required=True, metavar="DIR", help="archive root (absolute, mounted)")
    rar.add_argument("--no-link", action="store_true", dest="no_link",
                     help="drop the registry entry instead of linking (the catalog still finds it)")
    rar.add_argument("--force", action="store_true", help="also move unsealed (interrupted) runs")

    rtg = sub.add_parser("run-tag", help="tag a run (canonical: run tag) — tags live in the run's "
                                         "own manifest and travel with it; `key:value` "
                                         "(site:mojave, event:demo-day) is the catalog's convention")
    rtg.add_argument("run", help="run id, label (newest), or run-dir path — this registry or the host's")
    rtg.add_argument("tags", nargs="+", help="tag(s) to add")
    rut = sub.add_parser("run-untag", help="remove tag(s) from a run (canonical: run untag)")
    rut.add_argument("run", help="run id, label (newest), or run-dir path")
    rut.add_argument("tags", nargs="+", help="tag(s) to remove")
    rdf = sub.add_parser("run-diff", help="what differs between two runs' RECORDS (canonical: "
                                          "run diff) — packages, images by per-architecture "
                                          "digest, simulation, values and rendered configs; "
                                          "read-only; exits 0 same, 1 differs, 2 trouble")
    rdf.add_argument("a", help="run id, label (newest), or run-dir path")
    rdf.add_argument("b", help="the run to compare it with")
    rdf.add_argument("--json", action="store_true", dest="as_json", help="the report as JSON")

    cs = sub.add_parser("catalog-search", help="every run rig knows about (registries, harvest "
                                               "trees), searchable (canonical: `rig catalog "
                                               "[query] [filters]`) — NOT what `rig runs`/TAB "
                                               "show: those stay this deployment's registry + "
                                               "the host's")
    cs.add_argument("query", nargs="*", help="free text — all words must match the id, label, "
                                             "vehicle, tags or path")
    cs.add_argument("--tag", action="append", default=[], metavar="TAG",
                    help="require a tag (repeatable, all must hold); a bare key with colon "
                         "(`site:`) matches any tag with that key")
    cs.add_argument("--label", default=None, help="run label (plus its `-N` collision suffixes)")
    cs.add_argument("--vehicle", default=None, help="vehicle name or id")
    cs.add_argument("--since", default=None, metavar="DATE",
                    help="started at/after (YYYY, YYYY-MM, YYYY-MM-DD, YYYY-MM-DDTHH:MM)")
    cs.add_argument("--until", default=None, metavar="DATE", help="started at/before")
    cs.add_argument("--state", default=None, choices=["sealed", "failed", "open", "unsealed", "corrupt"])
    cs.add_argument("--json", action="store_true", dest="as_json", help="machine output")
    cs.add_argument("--paths", action="store_true",
                    help="print run-dir paths only (feeds any run verb: `rig replay $(...)`)")
    ca = sub.add_parser("catalog-add", help="remember a directory as a catalog root (canonical: "
                                            "catalog add): a registry (<dir>/runs), a harvest "
                                            "tree, or a run dir")
    ca.add_argument("dir")
    ca.add_argument("--kind", default="registry", choices=["registry", "harvest", "archive"],
                    help="label shown by `catalog roots` (default registry)")
    cr = sub.add_parser("catalog-remove", help="forget a catalog root (canonical: catalog remove)")
    cr.add_argument("dir")
    sub.add_parser("catalog-roots", help="list the catalog's roots (canonical: catalog roots)")

    rf = sub.add_parser("run-retrofit", help="stamp pre-capture runs with the deploy artifact "
                                             "their manifests name (canonical: run retrofit)")
    rf.add_argument("runs", nargs="+", help="run id(s) or run-dir path(s)")
    rf.add_argument("--artifact", default=None, metavar="TAR",
                    help="explicit tarball for ALL named runs (must match their `artifact:` tag; "
                         "required for dev-tree runs with no tag)")
    rf.add_argument("--from", dest="from_dir", default=None, metavar="DIR",
                    help="artifacts dir to resolve tags against (default: var/artifacts)")
    rf.add_argument("--recordings", action="append", default=None, metavar="NAME=DIR",
                    help="instead: adopt camera-service recordings made BEFORE the service recorded "
                         "into the run registry (a flat /data/recordings, an instance dir outside "
                         "any run) into <run>/recordings/NAME/, where `rig replay` finds them. "
                         "Sessions that began inside the run's started..ended window; repeatable")
    rf.add_argument("--all-sessions", action="store_true", dest="all_sessions",
                    help="with --recordings: adopt every session in DIR regardless of the window")
    rf.add_argument("--copy", action="store_true",
                    help="with --recordings: copy the files (default: move — the parts are large)")

    st = add("status", "fleet status table; exits 1 when a stack's state could not be read "
                       "(shown as `unknown`, never as `down`)")
    st.add_argument("-v", "--verbose", action="store_true", help="expand per-container detail")
    st.add_argument("--format", choices=["table", "json"], default="table",
                    help="json = one stable object (vehicle/run/stacks) — the machine contract "
                         "`rig fleet status` parses remotely")

    logs = add("logs", "stream/show a sensor's logs")
    logs.add_argument("-f", "--follow", action="store_true", help="follow (single sensor only)")
    logs.add_argument("--tail", type=int, default=None, help="show only the last N lines")

    add("config", "show each sensor's merged compose (canonical: config show)").add_argument(
        "--dry-run", action="store_true")

    add("config-render", "run the config pipeline; print each instance's effective config path "
                         "(canonical: config render)")

    add("config-diff", "which instances are dirty vs their pinned registry base, per key "
                       "(canonical: config diff)")

    add("pull", "pre-pull each stack's images (no container changes)").add_argument(
        "--dry-run", action="store_true", help="print pull commands without fetching images"
    )

    add("image-audit", "inspect every image the deployment runs for ROS distro/rmw/package-version "
                       "consistency (canonical: image audit; run after build/pull)")

    for verb, description in (
        ("show", "show baked, selected and observed images for a deployment instance"),
        ("swap", "stage a local image for one component of an instance"),
        ("apply", "activate the staged image on a running component"),
        ("restore", "return a component to its verified baked image"),
    ):
        field = sub.add_parser(f"image-{verb}", help=description)
        if verb == "show":
            field.add_argument("instance", nargs="?", help="deployment row name (defaults to all)")
            field.add_argument("--format", choices=("table", "json", "id"), default="table")
        else:
            field.add_argument("instance", help="deployment row name")
            field.add_argument("--dry-run", action="store_true", help="inspect without changing state")
        field.add_argument("--component", help="Compose service key within the instance")
        if verb == "swap":
            field.add_argument("image", help="vehicle-local image tag, digest reference or full ID")
        if verb in ("swap", "restore"):
            field.add_argument("--apply", action="store_true",
                               help="also recreate the selected component if it is running")
    upgrade = sub.add_parser("artifact-upgrade-runtime",
                             help="install field image support into a sibling v0.2.89 extraction")
    upgrade.add_argument("old_root", type=Path, help="extracted v0.2.89 deployment")
    upgrade.add_argument("--into", type=Path, required=True, help="new sibling directory")

    adp = sub.add_parser("image-adopt", help="record an image rig did not build in rig.lock's build "
                                             "catalog, marked adopted (canonical: image adopt)")
    adp.add_argument("ref", help="the registry tag to adopt (<registry>/<image>:<tag>)")
    adp.add_argument("--like", default=None, metavar="CATALOG_KEY",
                     help="take the service and runtime from this build-catalog row (default: the "
                          "image's own rows, when they agree)")
    adp.add_argument("--registry", default=None,
                     help="the deployment registry the tag must be in (default: rig build's registry)")
    adp.add_argument("--dry-run", action="store_true", help="show the row without writing rig.lock")

    add("doctor", "read-only preflight checks").add_argument(
        "--deep", action="store_true", help="also certify launchers and available isolated build "
                                             "contracts (requires local build context for build probes)"
    )

    crt = sub.add_parser("certify", help="launcher-contract conformance checks (poison-env)")
    crt.add_argument("names", nargs="*", help="sensor name(s); default: all enabled")
    crt.add_argument("--repo", default=None, help="certify a service repo directly (no deployment needed)")
    crt.add_argument("--require-build-check", action="store_true",
                     help="fail if the isolated build-contract check cannot complete (for service CI)")
    crt.add_argument("--config", default=None,
                     help="config to drive the launcher with (with --repo: defaults to the first "
                          "`examples:` entry in rigging.yaml)")
    crt.add_argument("--emit", default=None, metavar="FILE",
                     help="write the normalized resolved compose (run on two hosts, then certify --diff)")
    crt.add_argument("--diff", nargs=2, default=None, metavar=("A", "B"),
                     help="compare two --emit files; identical = host-independent config output")

    ini = sub.add_parser("init", help="scaffold a fresh deployment (vehicle.yaml/services.yaml/config)")
    ini.add_argument("target", help="directory to create the deployment in (its name seeds `vehicle:`)")
    ini.add_argument("--vehicle-id", type=int, default=None, metavar="N",
                     help="pin a LITERAL identity (ROS domain + VEHICLE_ID; the dir name seeds "
                          "`vehicle:`) — a single-vehicle tree. Default: per-host MARKERS, "
                          "supplied per machine by `rig provision` / RIG_VEHICLE_ID (nothing "
                          "comes up as vehicle 1 by accident)")
    ini.add_argument("--infra", action="append", default=[], metavar="NAME|PATH|REF",
                     help="fully wire a shared-infra service (repeatable): a service-dir path, a bare "
                          "name resolved from the workspace (e.g. --infra zenoh-router finds "
                          "../rig-infra/zenoh-router), or a registry ref (public/zenoh-router), "
                          "installed as `rig add` would")
    ini.add_argument("--add", action="append", default=[], metavar="NAME|PATH|REF",
                     help="add a service once the tree exists, exactly as `rig add` (repeatable): a "
                          "registry ref (public/sbg), sensor:<id>, <service>:<profile>, a suite, "
                          "or a local path / workspace name")
    ini.add_argument("--no-git", action="store_true", dest="no_git",
                     help="skip the default `git init` + scaffold commit (a deployment is born a "
                          "git repo so rollback is always git)")
    ini.add_argument("--discover", nargs="?", const="", default=None, metavar="DIR",
                     help="scan DIR (default: the target's parent) for service repos (rigging.yaml; one "
                          "level into collection repos like rig-infra): populate services.yaml + copy "
                          "examples + a commented vehicle.yaml menu")

    rgf = sub.add_parser("rigify", help="make an existing software dir rig-compatible "
                                        "(rigging.yaml + launcher + example config, analysis-seeded)")
    rgf.add_argument("directory", help="the service repo to rigify — files are only ADDED, never overwritten")
    rgf.add_argument("--service", default=None,
                     help="service name (default: the directory name, sanitized)")
    rgf.add_argument("--tier", choices=["infra", "sensor", "autonomy"], default=None,
                     help="declare the tier in the generated rigging.yaml (default: a commented hint, "
                          "meaning sensor)")

    ftc = sub.add_parser("fetch", help="materialize example configs for hand-authored manifest rows "
                                       "(`pull` fetches images; `fetch` fetches configs)")

    ad = sub.add_parser("add", help="add a service to THIS deployment — local path, workspace name, "
                                    "registry ref, sensor:<id>, or <service>:<profile>")
    ad.add_argument("service", metavar="NAME|PATH|REF|sensor:ID|SERVICE:PROFILE",
                    help="service dir path or bare workspace name (like init --infra; infra wired "
                         "ENABLED, sensor/autonomy a commented menu row) — or a registry ref "
                         "(public/zenoh-router) / sensor:<id>, which install from the registries")
    ad.add_argument("--tier", choices=["infra", "sensor", "autonomy"], default=None,
                    help="override the service's declared tier for THIS deployment (local forms only)")
    ad.add_argument("--as", dest="as_name", default=None, metavar="NAME",
                    help="instance name (ROS-safe; default: from the package/example config). "
                         "Honored by every add form — registry, sensor:, profile AND local "
                         "path/workspace name; it names the working config too")
    ad.add_argument("--locked", action="store_true",
                    help="registry installs only: reproduce rig.lock exactly (same pins/hashes)")

    sw = sub.add_parser("swap", help="re-point an INSTALLED service at different code — a local "
                                     "checkout or a registry ref — keeping the rows, the working "
                                     "configs and the overlays (the reconstructed-tree SIL swap)")
    sw.add_argument("service", metavar="SERVICE",
                    help="the service to re-source (services.yaml key); every instance of it moves")
    sw.add_argument("source", metavar="PATH|REF",
                    help="a service-dir path or workspace name (routed live — edit and re-`up`), "
                         "or a registry ref (public/ouster@0.2.0 — vendored + pinned in rig.lock)")
    sw.add_argument("--reset-config", action="store_true", dest="reset_config",
                    help="also re-materialize each instance's working config from the new "
                         "version's example — DISCARDS your edits (default: configs are kept, "
                         "which is the point; key drift vs the new example is reported either way)")
    sw.add_argument("--locked", action="store_true",
                    help="registry refs only: reproduce rig.lock exactly (same pin, same hashes)")

    ven = sub.add_parser("vendor", help="copy a service's launch surface into services/<service>/")
    ven.add_argument("service", help="service name (key in services.yaml / its rigging.yaml)")
    ven.add_argument("--from", dest="source", default=None,
                     help="source repo path (default: the service's services.yaml path)")

    bld = sub.add_parser("build", help="build/push or mirror each service's images into the registry")
    bld.add_argument("services", nargs="*", metavar="SERVICE",
                     help="build only these services (a service name, or an instance standing for "
                          "its service); default: every service. The others keep their images")
    bld.add_argument("--registry", default=None,
                     help="build registry (default: deployment-local, machine-local, then vehicle.yaml images.registry)")
    bld.add_argument("--tag", default=None, help="image version (default: images.tag); matrix outputs "
                     "append -<runtime>. Use a fresh tag for partial iterations")
    bld.add_argument("--platform", default=None,
                     help="runtime filter for all, or override for deployment scope; cannot "
                          "override host/replay (default: scope-derived)")
    bld.add_argument("--arch", choices=("arm64", "amd64"), default=None,
                     help="CPU filter for all, or override for deployment scope; cannot "
                          "override host/replay (default: scope-derived)")
    bld.add_argument("--scope", action="append", default=None, metavar="SCOPE[,SCOPE...]",
                     help="all (default), deployment, host, replay; combine narrower scopes with "
                          "commas or repeat (selection rules below)")
    bld.add_argument("-j", "--jobs", type=int, default=2, metavar="N",
                     help="build up to N independent service/runtime tasks concurrently (default: 2; 1 for serial)")
    bld.add_argument("-v", "--verbose", action="store_true",
                     help="stream full build output (default: progress with per-step log files)")
    bld.add_argument("--no-cache", action="store_true", dest="no_cache",
                     help="disable image-build instruction cache; requires declared service support "
                          "(verify with rig service certify --require-build-check)")
    bld.add_argument("--base-image", default=None, metavar="REF", dest="base_image",
                     help="deployment base image ref (overrides vehicle.yaml images.base and any "
                          "`provides: base` service) — exported to builds as RIG_BASE_IMAGE")
    bld.add_argument("--dry-run", action="store_true",
                     help="print selected targets, outputs and build order without building/publishing")
    bld.add_argument("--offline", action="store_true",
                     help="build without remote git or upstream registries: git sources come from "
                          "the local mirrors (`rig src sync`), mirrored images must already be in "
                          "the registry, and image layers come from the build cache")
    bld.add_argument("--check", action="store_true",
                     help="with --offline: report everything an offline build would miss, build nothing")

    srcp = sub.add_parser("src", help="local git mirrors of the sources builds need (offline builds)")
    srcsub = srcp.add_subparsers(dest="src_cmd", required=True)
    srcsub.add_parser("sync", help="fetch every git source this deployment's builds need into the "
                                   "local mirrors, submodules included; then `rig build --offline` "
                                   "works without the network")

    bk = sub.add_parser("bake", help="freeze the deployment into a tagged, content-addressed artifact")
    bk.add_argument("--tag", default=None,
                    help="artifact tag (names the .tar.gz; default: literal images.tag in vehicle.yaml)")
    bk.add_argument("--registry", default=None,
                    help="registry the vehicle pulls from (overrides vehicle.yaml images.registry); "
                         "images are digest-pinned against it")
    bk.add_argument("--platform", default=None, help="deployment runtime (overrides vehicle.yaml platform)")
    bk.add_argument("--arch", choices=("arm64", "amd64"), default=None,
                    help="deployment CPU architecture (otherwise declared or unambiguously inferred)")
    bk.add_argument("--bundle-images", action="store_true",
                    help="save only the deployment runtime/CPU images for offline startup; "
                         "content aliases and image IDs are verified on load")
    bk.add_argument("--include-replay", action="store_true",
                    help="add/configure a missing bag player in the artifact and validate onboard "
                         "replay images; with --bundle-images, include their bytes for offline replay. "
                         "Existing players and source deployment files are preserved")
    bk.add_argument("--replay-player", metavar="PATH|PINNED_REF",
                    help="source for an automatically added player (requires --include-replay); "
                         "default: existing route, locked package, nearby checkout, or configured registry")
    bk.add_argument("--overwrite", action="store_true",
                    help="replace an existing artifact without the interactive confirmation")
    bk.add_argument("--allow-local", action="store_true",
                    help="bake images built from local checkouts (labelled io.rig.build.local, "
                         "e.g. a FLEET_MSGS_LOCAL msgs overlay) or adopted with rig image adopt; "
                         "refused by default")

    ub = sub.add_parser("unbake", help="extract a baked artifact to an editable tree")
    ub.add_argument("artifact", help="path to the .tar.gz artifact")
    ub.add_argument("--into", default=None, help="destination dir (default: var/unbaked/<tag>)")

    sub.add_parser("artifact-list", help="list baked artifacts with provenance (canonical: artifact list)")
    ash = sub.add_parser("artifact-show", help="inspect artifact target, images and provenance")
    ash.add_argument("tag", help="artifact tag in this deployment")
    ash.add_argument("--format", choices=("yaml", "json"), default="yaml",
                     help="metadata report format (default: yaml)")
    arm = sub.add_parser("artifact-rm", help="remove named artifact archives and generated staging trees")
    arm.add_argument("tags", nargs="+", help="artifact tags to remove")
    apr = sub.add_parser("artifact-prune", help="remove older artifacts, keeping the newest archives")
    apr.add_argument("--keep", type=int, default=3, metavar="N",
                     help="keep N newest archives by file modification time (default: 3; 0 removes all)")
    for cleanup_parser in (arm, apr):
        cleanup_parser.add_argument("--dry-run", action="store_true", help="preview paths and sizes without deleting")
        cleanup_parser.add_argument("--yes", action="store_true", help="confirm removal without prompting")
        cleanup_parser.add_argument("--include-unbaked", action="store_true",
                                    help="also remove matching var/unbaked/<tag> trees, which may contain edits")

    reg = sub.add_parser("registry", help="package registries — client (add/remove/list/sync) and "
                                          "authoring (init/validate/index)")
    regsub = reg.add_subparsers(dest="registry_cmd", required=True)
    ri = regsub.add_parser("init", help="scaffold a new empty registry in DIR — usable as a local-dir "
                                        "registry at once; CI wrappers (GitHub + GitLab) included")
    ri.add_argument("directory", help="directory to create (must not exist, or be empty)")
    ri.add_argument("--namespace", default=None,
                    help="the namespace consumers see, [a-z][a-z0-9-]* (default: from the dir name)")
    ra = regsub.add_parser("add", help="subscribe this client to a registry (~/.rig/registries.yaml; "
                                       "order = resolution priority)")
    ra.add_argument("name", help="local alias AND the qualifier you type (public/…)")
    ra.add_argument("url", nargs="?", default=None, help="git URL (managed clone + sync)")
    ra.add_argument("--path", default=None, help="use an existing folder IN PLACE (local-dir type)")
    ra.add_argument("--front", action="store_true",
                    help="insert at HIGHEST priority (e.g. a dev checkout shadowing public)")
    rr = regsub.add_parser("remove", help="unsubscribe a registry (cache is kept)")
    rr.add_argument("name")
    regsub.add_parser("list", help="configured registries with sync state")
    rs = regsub.add_parser("sync", help="git: clone/ff-pull into the cache; local-dir: re-check. "
                                        "All resolution is offline afterwards")
    rs.add_argument("names", nargs="*", help="registry name(s); default: all")
    rpn = regsub.add_parser("pending", help="unpublished authoring branches (promote/*) across "
                                            "the git caches — state, carried packages, "
                                            "copy-paste commands")
    rpn.add_argument("name", nargs="?", default=None, help="one registry (default: all git-type)")
    rpu = regsub.add_parser("push", help="push promote/* branches via SYSTEM git (never the "
                                         "default branch — sync's ff-only contract owns it; "
                                         "rig holds no credentials)")
    rpu.add_argument("name", help="the registry whose cache holds the branch(es)")
    rpu.add_argument("branches", nargs="*", help="branch name(s); or --all")
    rpu.add_argument("--all", action="store_true", dest="all_pending",
                     help="every unmerged promote/* branch")
    rpu.add_argument("--pr", action="store_true",
                     help="also CREATE the PR via your own gh/glab when installed "
                          "(capability-detected; URL fallback otherwise — merge stays on "
                          "the forge)")
    rdc = regsub.add_parser("discard", help="delete unpushed promote/* branches — the pre-push "
                                            "undo; the cwd deployment is re-anchored first "
                                            "(save's inverse, render-identical)")
    rdc.add_argument("name", help="the registry whose cache holds the branch(es)")
    rdc.add_argument("branches", nargs="*", help="branch name(s); or --all")
    rdc.add_argument("--all", action="store_true", dest="all_pending",
                     help="every promote/* branch (pushed ones are skipped with a note)")
    rv = regsub.add_parser("validate", help="validate a registry tree (every CI rule + index freshness) "
                                            "— what tools/validate and the CI wrappers call")
    rv.add_argument("directory", nargs="?", default=".", help="registry root (default: cwd)")
    rx = regsub.add_parser("index", help="regenerate index.json (refuses an invalid registry)")
    rx.add_argument("directory", nargs="?", default=".", help="registry root (default: cwd)")

    pkgp = sub.add_parser("pkg", help="package operations across registries (search/info; "
                                      "install/upgrade/lock/promote land with the lockfile)")
    pkgsub = pkgp.add_subparsers(dest="pkg_cmd", required=True)
    ps = pkgsub.add_parser("search", help="search names, sensor:<id>, project:<tag>, or "
                                          "<service>:[glob] (profiles by required service) — "
                                          "no query = the full catalog; results are fully "
                                          "qualified, priority order")
    ps.add_argument("query", nargs="?", default="",
                    help="omit to list every package in every configured registry")
    ps.add_argument("--kind", choices=["service", "profile", "overlay", "suite", "vehicle"],
                    default=None,
                    help="only this package kind (composes with any query form)")
    ps.add_argument("--registry", default=None, metavar="NAME",
                    help="only this registry's packages")
    pi = pkgsub.add_parser("info", help="one package's manifest highlights + provenance")
    pi.add_argument("ref", help="[registry/]name")
    pi.add_argument("--versions", action="store_true",
                    help="list every published version from the registry's git history "
                         "(@old is installable: pkg add ref@version)")
    pkgsub.add_parser("list", help="THIS deployment's installed packages (from rig.lock): kind, "
                                   "which instances use each, upgrades available")
    prm = pkgsub.add_parser("remove", aliases=["rm"],
                            help="undo pkg add: remove instance(s) (row, bindings, clean "
                                 "config, anchors) and GC unused services — bring the "
                                 "instance DOWN first (`rm` is a permanent alias)")
    prm.add_argument("specs", nargs="+", metavar="INSTANCE|PACKAGE",
                     help="instance name(s); a package name works for instance-less dependencies")
    prm.add_argument("--purge-config", action="store_true", dest="purge_config",
                     help="delete the working config even when it carries local edits")
    pin = pkgsub.add_parser("add", aliases=["install"],
                            help="add to THIS deployment — registry ref, sensor:<id>, local path, "
                                 "or workspace name (ONE grammar with `rig add`; `install` is a "
                                 "permanent alias). Registry installs fetch @ pin, vendor, "
                                 "materialize the working config, lock")
    pin.add_argument("spec", metavar="REF|sensor:ID|PATH|NAME",
                     help="[registry/]name[@version] | sensor:<id> | a service-dir path | a bare "
                          "workspace name (local wins; dir + registry both live = hard error)")
    pin.add_argument("--tier", choices=["infra", "sensor", "autonomy"], default=None,
                     help="override the service's declared tier for THIS deployment "
                          "(local forms only)")
    pin.add_argument("--as", dest="as_name", default=None, metavar="NAME",
                     help="instance name (ROS-safe; default: from the package name)")
    pin.add_argument("--locked", action="store_true",
                     help="reproduce rig.lock exactly (same pins, same payload hashes)")
    pu = pkgsub.add_parser("upgrade", help="re-pin profile instances to the registries' current "
                                           "versions — three-way merge, local edits win, conflicts "
                                           "surfaced")
    pu.add_argument("names", nargs="*", help="instance name(s); default: every profile instance")
    pu.add_argument("--dry-run", action="store_true",
                    help="run the REAL sweep (three-ways, conflicts) then roll everything back "
                         "— a full-fidelity preview")
    pkgsub.add_parser("lock", help="re-verify every instance anchor and rewrite rig.lock "
                                   "deterministically")
    psv = pkgsub.add_parser("save", help="publish this deployment's local edits as the next "
                                         "version of the package they CAME FROM, then re-anchor "
                                         "clean (render identical): bound overlay first (top of "
                                         "the stack), else the pinned profile; a routed SERVICE "
                                         "saves its code pointer. No targeting flags — a "
                                         "different registry or kind is `pkg promote`")
    psv.add_argument("spec", metavar="INSTANCE|SERVICE",
                     help="an instance name, or a routed service name (services.yaml key)")
    psv.add_argument("--dry-run", action="store_true",
                     help="print what would be published/re-anchored; write nothing")
    pyk = pkgsub.add_parser("yank", help="retract a package's CURRENT version FROM a registry: "
                                         "restore the previous version from git history (no "
                                         "prior version = remove the package); this deployment "
                                         "re-anchors render-identically (save's inverse)")
    pyk.add_argument("ref", help="the package (profiles: <service>:<short>, or the short half)")
    pyk.add_argument("--from", dest="from_", required=True, metavar="REGISTRY",
                     help="the registry to retract from (retraction takes FROM; publication "
                          "verbs write --to)")
    pyk.add_argument("--dry-run", action="store_true",
                     help="print the retraction plan; write nothing")
    pp = pkgsub.add_parser("promote", help="lift local deltas into scaffolded packages in a "
                                           "registry checkout (write + validate; publishing stays "
                                           "plain git)")
    pp.add_argument("names", nargs="*", help="instance name(s) — or --all for every dirty instance")
    pp.add_argument("--to", required=True, metavar="REGISTRY", help="target registry (from "
                    "`rig registry list`; local-dir written in place, git on a promote/ branch)")
    pp.add_argument("--all", action="store_true", dest="all_dirty",
                    help="promote every dirty instance (one overlay each)")
    pp.add_argument("--name", default=None, help="package name (single instance only). Profiles: "
                    "the SHORT half only — identity is <service>:<short>, service derived from the "
                    "instance; default: the provenance profile's short name, else the instance "
                    "name. Overlays: default <instance>[-<project>]")
    pp.add_argument("--project", default=None, help="project tag (searchable axis; also the "
                    "default name suffix)")
    pp.add_argument("--vehicle", default=None, metavar="NAME",
                    help="(with --suite) also capture vehicle.yaml as a `vehicle` package — the "
                         "suite's instance PLAN: names/order/tiers/bindings reproduce on a fresh "
                         "deployment (identity stays per-host; row refs unversioned)")
    pp.add_argument("--kind", choices=["overlay", "profile", "service"], default=None,
                    help="overlay = the delta; profile = the full effective config; service = "
                         "the routed checkout's CODE POINTER (repo+rev from git — the dev-loop "
                         "counterpart of registry-release CI). Default: overlay for "
                         "registry-based instances, profile for hand-authored "
                         "(no pinned base — an overlay is impossible)")
    pp.add_argument("--suite", default=None, metavar="NAME",
                    help="also emit a suite referencing the deployment's profiles + the new "
                         "overlays in binding order")
    pp.add_argument("--bump", action="store_true",
                    help="the package exists in the target — publish the next patch version "
                         "(implied when updating the exact profile the instance is pinned to)")
    pp.add_argument("--version", default=None, metavar="X.Y.Z", dest="pkg_version",
                    help="(--kind service) explicit version to publish (default: 1.0.0 fresh, "
                         "--bump patch otherwise)")
    pp.add_argument("--target-instance", action="store_true", dest="target_instance",
                    help="scope the overlay to THIS instance name instead of its service")
    pp.add_argument("--match", action="append", default=[], metavar="ID",
                    help="(--kind profile) hardware match identifier (repeatable; REPLACES the "
                         "existing package's match set on a re-promote)")
    pp.add_argument("--requires", default=None, metavar="REF",
                    help="(--kind profile) service requirement override (ns/service@X.Y.Z)")
    pp.add_argument("--adopt", action="store_true",
                    help="after publishing, make THIS deployment consume it. Profiles (one "
                         "instance; implied kind): re-pin the instance onto the new profile — "
                         "working+pin reset, overrides dropped, overlays baked in, render "
                         "identical. Services: record the published pin in rig.lock (no more "
                         "local/unpublished; the dev route stays — `pkg upgrade` vendors at "
                         "the pin). With --all --suite: consent for the capture to profile+"
                         "adopt HAND-AUTHORED instances (without it they are skipped loudly "
                         "and the plan omits them)")
    po = pkgsub.add_parser("outdated", help="dependency-drift report across the registries: "
                                            "profile requires/based_on, overlay authored_against, "
                                            "suite members vs registry-current — report-only, "
                                            "exit 1 on drift (the FIX column names the repair)")
    po.add_argument("refs", nargs="*", help="narrow to specific package name(s); default: every "
                                            "package in the swept registries")
    po.add_argument("--registry", default=None, metavar="NAME|DIR",
                    help="sweep one registry — a configured alias, or a registry directory "
                         "(CI sweeping its own tree); default: all configured")
    po.add_argument("--quiet", action="store_true",
                    help="hide INFO rows (caret-still-covering, unresolvable namespaces)")
    prp = pkgsub.add_parser("repin", help="advance a package's DECLARED dependency pins to "
                                          "registry-current and publish the next patch version "
                                          "(profile requires / overlay authored_against / suite "
                                          "members) — pins only; payload reconciliation is "
                                          "`pkg rebase`")
    prp.add_argument("ref", help="the package in the target registry (profiles: the "
                                 "<service>:<short> key, or the short half when unambiguous)")
    prp.add_argument("--to", required=True, metavar="REGISTRY",
                     help="the registry carrying the package (local-dir in place, git on a "
                          "promote/ branch)")
    prp.add_argument("--dep", default=None, metavar="[ns/]name[@ver]",
                     help="advance the NAMED dependency to this exact version (an explicit "
                          "pin — a stale in-registry pin validates with a warning and installs "
                          "from git history; suite siblings still refresh to current)")
    prp.add_argument("--dry-run", action="store_true",
                     help="print the resulting manifest changes; write nothing")
    pr = pkgsub.add_parser("rebase", help="three-way a FORKED profile onto its parent's current "
                                          "version (based_on lineage; conflicts keep YOURS, "
                                          "loudly) — registry-side, write+validate only")
    pr.add_argument("name", help="the fork's package name in the target registry")
    pr.add_argument("--to", required=True, metavar="REGISTRY",
                    help="the registry carrying the fork (local-dir in place, git on a "
                         "promote/ branch)")
    pr.add_argument("--onto", default=None, metavar="PARENT[@VER]",
                    help="rebase onto this parent version (default: the parent's current)")

    flc = argparse.ArgumentParser(add_help=False)  # shared fleet flags — after the verb
    flc.add_argument("--fleet", default=None, metavar="PATH",
                     help="fleet.yaml (default: $RIG_FLEET, else upward search from the cwd)")
    flc.add_argument("-j", "--jobs", type=int, default=4, help="concurrent vehicles (default 4)")
    fl = sub.add_parser("fleet", help="GCS-side fan-out over the fleet roster (fleet.yaml): the "
                                      "ssh loop, automated — never a control plane")
    flsub = fl.add_subparsers(dest="fleet_cmd", required=True)
    flsub.add_parser("list", parents=[flc], help="roster + reachability table; when rows "
                                                 "carry vars, also each row's values and "
                                                 "whether the vehicle holds this roster")
    fls = flsub.add_parser("status", parents=[flc],
                           help="aggregate `status --format json` across the fleet")
    fls.add_argument("names", nargs="*", default=[], help="vehicle name(s); default: all")
    fls.add_argument("-v", "--verbose", action="store_true", help="per-stack detail per vehicle")
    flu = flsub.add_parser("up", parents=[flc], help="bring the fleet up with a CORRELATED run "
                                                     "label; SIL: ensures the docker network + "
                                                     "the shared run-dir view")
    flu.add_argument("names", nargs="*", default=[], help="vehicle name(s); default: all")
    flu.add_argument("--run", default=None, metavar="LABEL",
                     help="run label stamped on EVERY vehicle (post-test data groups itself)")
    flu.add_argument("--var", action="append", default=[], metavar="K=V",
                     help="forwarded as RIG_VAR_<k> to every selected vehicle, for this "
                          "invocation (the shell tier: it outranks a roster row's own value, "
                          "so a name under unique: is checked first; lands in each run's "
                          "snapshot; never a config push)")
    flu.add_argument("--force", action="store_true", help="forwarded to each vehicle's up")
    flu.add_argument("--dry-run", action="store_true", help="forwarded; no network/roster/view "
                                                            "side effects")
    fld = flsub.add_parser("down", parents=[flc], help="tear the fleet down (full-fleet success "
                                                       "also removes the SIL network)")
    fld.add_argument("names", nargs="*", default=[], help="vehicle name(s); default: all")
    fld.add_argument("--end-run", action="store_true", dest="end_run",
                     help="forwarded: capture docker logs into each vehicle's run, then seal it "
                          "after a successful down")
    fld.add_argument("--force", action="store_true",
                     help="forwarded to each vehicle's down: with --end-run, seal although "
                          "stacks are still running (a vehicle on rig 0.2.86 or older does not "
                          "take the flag and reports an argument error)")
    fld.add_argument("--dry-run", action="store_true")
    fly = flsub.add_parser("sync", parents=[flc], help="harvest SEALED runs (ended: present = "
                                                       "safe to sync) into <into>/<label>/<vehicle>/ "
                                                       "over rsync (resumable; a run already "
                                                       "there is UPDATED, so a slim pull can be "
                                                       "completed later by a full one)")
    fly.add_argument("names", nargs="*", default=[], help="vehicle name(s); default: all")
    fly.add_argument("--label", default=None, help="only runs with this label")
    fly.add_argument("--into", default="fleet-runs", metavar="DIR",
                     help="harvest root (default: fleet-runs/) — the same tree a SIL fleet "
                          "view produces live")
    fly.add_argument("--profile", default=None, metavar="NAME",
                     help="pull each run's SLIM export of this profile (<run>/exports/<NAME>/, "
                          "made by `rig run export` on the vehicle) instead of the whole run; "
                          "a run without one is skipped unless --export")
    fly.add_argument("--export", action="store_true",
                     help="with --profile: produce the export ON the vehicle first "
                          "(`rig run export`) where it is missing")
    fly.add_argument("--include-service-exports", action="store_true",
                     help="with normal run sync: also transfer verified exports/services artifacts; "
                          "cannot be combined with --profile")

    ov = sub.add_parser("overlay", help="overlay BINDINGS on instances (apply/remove/reorder/list) "
                                        "— authoring/publishing is `pkg promote`")
    ovsub = ov.add_subparsers(dest="overlay_cmd", required=True)
    oa = ovsub.add_parser("apply", help="bind an overlay to an instance (appends to the ordered "
                                        "list; last wins, local still beats every overlay)")
    oa.add_argument("instance")
    oa.add_argument("ref", help="[registry/]overlay-name")
    oa.add_argument("--clear-local", action="store_true", dest="clear_local",
                    help="reset the working config to its pristine pin and drop row overrides — "
                         "the promote round-trip's second half (identical render, tuning now "
                         "versioned)")
    orm = ovsub.add_parser("remove", help="unbind an overlay (payload copy dropped with the last "
                                          "binding)")
    orm.add_argument("instance")
    orm.add_argument("ref")
    oro = ovsub.add_parser("reorder", help="set the COMPLETE new binding order (order = merge order)")
    oro.add_argument("instance")
    oro.add_argument("refs", nargs="+")
    ol = ovsub.add_parser("list", help="bindings per instance, in order")
    ol.add_argument("instance", nargs="?", default=None)

    pv = sub.add_parser("provision", help="THIS machine's vehicle identity "
                                          "(/etc/rig/vehicle.local.yaml) — write with sudo; bare "
                                          "form shows + checks against the current deployment")
    pv.add_argument("--id", dest="vehicle_id", default=None, metavar="N",
                    help="vehicle id (numeric: ROS domain + compose-project suffix)")
    pv.add_argument("--name", default=None, help="vehicle name")
    pv.add_argument("--var", action="append", default=[], metavar="k=v",
                    help="per-vehicle var (repeatable; lowercase names)")
    pv.add_argument("--platform", default=None,
                    help="THIS machine's hardware/OS target (e.g. jp7) -> RIG_TARGET_PLATFORM; "
                         "matrix services pull <tag>-<platform>")
    pv.add_argument("--arch", choices=("arm64", "amd64"), default=None,
                    help="optional assertion of this machine's Docker execution architecture")
    pv.add_argument("--data-dir", dest="data_dir", default=None, metavar="PATH",
                    help="THIS machine's run-registry home (absolute; the registry itself is "
                         "minted lazily by the first up/new-run — nothing else to initialize)")
    pv.add_argument("--registry", default=None, metavar="HOST",
                    help="THIS machine's docker registry HOST[:port][/ns] — the images.registry "
                         "override (a bench pulling from its own mirror); tag/base keep coming "
                         "from each deployment's vehicle.yaml")
    pv.add_argument("--migrate", action="store_true",
                    help="with --data-dir: MOVE the machine's existing registry there first "
                         "(hardlinks kept, verified, a symlink left at the old path); refuses "
                         "with an OPEN run, and when the old path is a mount point or a symlink "
                         "(use --keep-old there)")
    pv.add_argument("--keep-old", action="store_true", dest="keep_old",
                    help="with --migrate: copy, leave the old tree in place (no symlink)")
    pv.add_argument("--force", action="store_true",
                    help="allow CHANGING an existing identity (renames compose projects — "
                         "bring the vehicle down first)")
    pv.add_argument("--export", nargs="?", const="-", default=None, metavar="FILE",
                    help="write this machine's file as a provisioning record (no sudo): "
                         "`values` a replacement vehicle may adopt, `machine` this computer; "
                         "standard output unless FILE is given")
    pv.add_argument("--apply", default=None, metavar="SOURCE",
                    help="merge a record's vars and env into this machine's file; SOURCE is a "
                         "record file or a run (directory, id or label) — a run stands for the "
                         "machine file its last up captured")
    pv.add_argument("--only", default=None, metavar="K,K",
                    help="with --apply: only these names")
    pv.add_argument("--except", dest="except_names", default=None, metavar="K,K",
                    help="with --apply: every name but these")
    pv.add_argument("--with-identity", action="store_true", dest="with_identity",
                    help="with --apply: also the record's machine block (vehicle, vehicle_id, "
                         "platform, data_dir, …) — a replaced computer, not a spare that runs "
                         "beside the original")
    pv.add_argument("--dry-run", action="store_true", dest="dry_run",
                    help="with --apply: print each key's old and new value, write nothing")

    cmp_ = sub.add_parser("completion", help="print the TAB-completion script for a shell — "
                                             "`rig setup --shell` wires it, or eval/install it "
                                             "yourself (brew/deb ship it)")
    cmp_.add_argument("shell", choices=["bash", "zsh"], help="target shell")

    st = sub.add_parser("setup", help="first-run host setup: ~/.rig + the default public registry; "
                                      "--shell wires a source checkout onto PATH + shell "
                                      "completion; --purge removes user state")
    st.add_argument("--shell", action="store_true",
                    help="append a delimited PATH block to your shell rc (skipped when `rig` is "
                         "already on PATH — deb/brew/pipx installs need no wiring)")
    st.add_argument("--no-default-registry", action="store_true", dest="no_default_registry",
                    help="don't seed registries.yaml with the public registry")
    st.add_argument("--purge", action="store_true",
                    help="remove ~/.rig and the shell block (run BEFORE uninstalling the package)")
    st.add_argument("--yes", action="store_true", help="confirm --purge non-interactively")
    st.add_argument("--show", action="store_true",
                    help="one screen of where everything is: rig, ~/.rig, the machine identity, "
                         "this deployment's effective data_dir and which file set it, the host "
                         "registry it reads through, the catalog roots")
    st.add_argument("--data-dir", dest="data_dir", default=None, metavar="PATH",
                    help="THIS USER's run registry (~/.rig/config.yaml; absolute; beats the "
                         "machine's, yields to a tree-local vehicle.local.yaml). A first "
                         "interactive `rig setup` asks when none is set anywhere")
    st.add_argument("--migrate", action="store_true",
                    help="with --data-dir: MOVE the current registry (this user's, else the "
                         "machine's) there first — hardlinks kept, verified, a symlink left at "
                         "the old path; refuses with an OPEN run, and when the old path is a "
                         "mount point or a symlink (use --keep-old there)")
    st.add_argument("--keep-old", action="store_true", dest="keep_old",
                    help="with --migrate: copy, leave the old tree in place (no symlink)")
    st.add_argument("--skip-data-dir", action="store_true", dest="skip_data_dir",
                    help="don't ask about a run registry (scripts; vehicles use provision)")
    from .help_text import configure
    configure(parser)
    return parser


def main(argv=None) -> int:
    argv = list(sys.argv[1:]) if argv is None else list(argv)
    if argv and argv[0] == "_complete":  # hidden, intercepted before ANY parsing: the TAB path
        from . import completions
        return completions.main(argv[1:])
    try:
        argv = translate_argv(argv)
    except RigError as exc:
        eprint(f"rig: {exc}")
        return 1
    if argv is None:  # a synthesized group help was printed
        return 0
    args = build_parser().parse_args(argv)
    # Defaults for flags not present on every subcommand.
    for attr, default in (("verbose", False), ("dry_run", False), ("force", False),
                          ("purge", False), ("follow", False), ("tail", None)):
        if not hasattr(args, attr):
            setattr(args, attr, default)
    try:
        if args.cmd == "artifact-upgrade-runtime":
            from .artifact_upgrade import upgrade_runtime
            return upgrade_runtime(args.old_root, args.into)
        if args.cmd == "init":  # creates a NEW deployment; doesn't read an existing one
            return cmd_init(args)
        if args.cmd == "rigify":  # operates on a service repo — needs no deployment at all
            return cmd_rigify(args)
        if args.cmd == "registry":  # operates on a registry tree / ~/.rig — needs no deployment
            return cmd_registry(args)
        if args.cmd == "fleet":  # GCS-side fan-out — needs fleet.yaml, never a deployment root
            fleet = fleet_mod.load_fleet(args.fleet)
            if args.fleet_cmd == "list":
                return fleet_mod.cmd_list(fleet, jobs=args.jobs)
            if args.fleet_cmd == "status":
                return fleet_mod.cmd_status(fleet, args.names, verbose=args.verbose,
                                            jobs=args.jobs)
            if args.fleet_cmd == "up":
                return fleet_mod.cmd_up(fleet, args.names, run_label=args.run,
                                        set_vars=args.var, force=args.force,
                                        dry_run=args.dry_run, jobs=args.jobs)
            if args.fleet_cmd == "down":
                return fleet_mod.cmd_down(fleet, args.names, end_run=args.end_run,
                                          force=args.force, dry_run=args.dry_run,
                                          jobs=args.jobs)
            if args.export and not args.profile:
                raise RigError("fleet sync: --export needs --profile <name> (it names what to "
                               "export)")
            return fleet_mod.cmd_sync(fleet, args.names, label=args.label, into=args.into,
                                      jobs=args.jobs, profile=args.profile,
                                      export=args.export,
                                      include_service_exports=args.include_service_exports)
        if args.cmd == "pkg":
            if args.pkg_cmd in ("add", "install", "remove", "rm", "upgrade", "lock", "promote",
                                "list", "save"):
                root = (args.root or find_root()).resolve()
                if not (root / "vehicle.yaml").exists():
                    raise RigError(f"pkg {args.pkg_cmd}: not in a rig deployment (no vehicle.yaml) — "
                                   f"`rig init` creates one")
                if args.pkg_cmd in ("add", "install"):  # install = permanent alias; ONE grammar
                    return route_add(root, args.spec, as_name=args.as_name,  # with `rig add`
                                     tier=args.tier, locked=args.locked)
                if args.pkg_cmd in ("remove", "rm"):  # rm = permanent alias
                    return install_mod.remove(root, args.specs, purge_config=args.purge_config)
                if args.pkg_cmd == "list":
                    return pkg_mod.list_installed(root)
                if args.pkg_cmd == "upgrade":
                    return workingcopy_mod.upgrade(root, args.names, dry_run=args.dry_run)
                if args.pkg_cmd == "save":
                    from . import save as save_mod
                    return save_mod.save(root, args.spec, dry_run=args.dry_run)
                if args.pkg_cmd == "promote":
                    return promote_mod.promote(
                        root, args.names, to=args.to, all_dirty=args.all_dirty, name=args.name,
                        project=args.project, kind=args.kind, suite=args.suite, bump=args.bump,
                        target_instance=args.target_instance, matches=args.match,
                        requires=args.requires, adopt=args.adopt, version=args.pkg_version,
                        vehicle=args.vehicle)
                return workingcopy_mod.relock(root)
            if args.pkg_cmd == "rebase":  # registry-side: no deployment involved
                return promote_mod.rebase(args.name, to=args.to, onto=args.onto)
            if args.pkg_cmd == "repin":  # registry-side pin advance
                from . import repin as repin_mod
                return repin_mod.repin(args.ref, to=args.to, dep=args.dep, dry_run=args.dry_run)
            if args.pkg_cmd == "outdated":  # registry-side, report-only
                from . import outdated as outdated_mod
                return outdated_mod.outdated(args.refs, registry=args.registry, quiet=args.quiet)
            if args.pkg_cmd == "yank":  # registry-side; the cwd deployment re-anchors if affected
                from . import yank as yank_mod
                return yank_mod.yank(args.ref, from_=args.from_, dry_run=args.dry_run,
                                     root=_optional_root(args))
            return cmd_pkg(args)  # search/info consult ~/.rig only
        if args.cmd == "completion":  # a pure emitter — no deployment, no user state
            from . import completions
            print(completions.script(args.shell), end="")
            return 0
        if args.cmd == "setup":  # host/user environment — the one command whose object is the HOST
            root = (args.root or find_root()).resolve()
            return registries_mod.setup(shell=args.shell, no_default_registry=args.no_default_registry,
                                        purge=args.purge, yes=args.yes, data_dir=args.data_dir,
                                        migrate=args.migrate, keep_old=args.keep_old,
                                        skip_data_dir=args.skip_data_dir, show=args.show,
                                        root=root if (root / "vehicle.yaml").exists() else None)
        if args.cmd == "provision":  # machine identity — works with or without a deployment nearby
            root = (args.root or find_root()).resolve()
            return provision_mod.provision(
                root if (root / "vehicle.yaml").exists() else None,
                vehicle_id=args.vehicle_id, name=args.name, set_vars=args.var,
                platform=args.platform, arch=args.arch, data_dir=args.data_dir, registry=args.registry,
                migrate=args.migrate, keep_old=args.keep_old,
                force=args.force, export=args.export, apply=args.apply, only=args.only,
                except_names=args.except_names, with_identity=args.with_identity,
                dry_run=args.dry_run)
        root = (args.root or find_root()).resolve()
        if args.cmd == "add":  # edits the deployment files themselves — routes its own manifest load
            return cmd_add(args, root)
        if args.cmd == "swap":  # ditto: rewrites the route/vendor/pin, never the rows or configs
            return install_mod.swap(root, args.service, args.source,
                                    reset_config=args.reset_config, locked=args.locked)
        if args.cmd == "fetch":  # runs BEFORE the manifest is loadable — reads vehicle.yaml raw
            return cmd_fetch(args, root)
        if args.cmd == "vendor":  # operates on a source repo, not the manifest
            return cmd_vendor(args, root)
        if args.cmd == "unbake":  # operates on an artifact, not the manifest
            return cmd_unbake(args, root)
        if args.cmd.startswith("catalog-"):  # user-level state (~/.rig) — no deployment needed
            from . import runcatalog
            if args.cmd == "catalog-search":
                return runcatalog.cmd_search(query=args.query, tags=args.tag, label=args.label,
                                             vehicle=args.vehicle, since=args.since,
                                             until=args.until, state=args.state,
                                             as_json=args.as_json, paths=args.paths)
            if args.cmd == "catalog-add":
                return runcatalog.cmd_add(args.dir, kind=args.kind)
            if args.cmd == "catalog-remove":
                return runcatalog.cmd_remove(args.dir)
            return runcatalog.cmd_roots()
        if args.cmd == "reconstruct":  # a run dir + nothing else — no deployment, no registry
            from . import reconstruct as reconstruct_mod
            return reconstruct_mod.cmd_reconstruct(
                root if (root / "vehicle.yaml").exists() else None,
                run_ref=args.run, into=args.into, config=args.config,
                copy_run=args.copy_run, no_import=args.no_import,
                registry=args.registry, enable_replay=args.enable_replay, platform=args.platform)
        if args.cmd == "run-diff":  # two run dirs, read only — a deployment only to look up ids
            from . import rundiff
            return rundiff.cmd(root if (root / "vehicle.yaml").exists() else None,
                               args.a, args.b, as_json=args.as_json)
        if args.cmd == "run-retrofit":  # reads run dirs + var/artifacts, not the manifest
            from . import reconstruct as reconstruct_mod
            return reconstruct_mod.cmd_retrofit(root, run_refs=args.runs,
                                                artifact=args.artifact, from_dir=args.from_dir,
                                                recordings=args.recordings,
                                                all_sessions=args.all_sessions, copy=args.copy)
        artifact_handlers = {"artifact-list": cmd_artifact_list, "artifact-show": cmd_artifact_show,
                             "artifact-rm": cmd_artifact_rm, "artifact-prune": cmd_artifact_prune}
        if args.cmd in artifact_handlers:  # generated files; no vehicle identity resolution
            return artifact_handlers[args.cmd](args, root)
        if args.cmd == "config-diff":  # needs the RAW rows (working files), not the rendered output
            return workingcopy_mod.cmd_diff(args, root)
        if args.cmd == "overlay":  # bindings edit vehicle.yaml rows + config/.overlays
            if args.overlay_cmd == "apply":
                return overlay_mod.apply(root, args.instance, args.ref, clear_local=args.clear_local)
            if args.overlay_cmd == "remove":
                return overlay_mod.remove(root, args.instance, args.ref)
            if args.overlay_cmd == "reorder":
                return overlay_mod.reorder(root, args.instance, args.refs)
            return overlay_mod.list_bindings(root, args.instance)
        if args.cmd == "build":
            return cmd_build(args, root)
        if args.cmd in ("image-show", "image-swap", "image-apply", "image-restore"):
            from contextlib import nullcontext
            from .field_images import command
            from .session_runtime import active_session, session_lock
            if not (root / "metadata.yaml").is_file():
                raise RigError("field images require an extracted baked deployment")
            from .common import load_yaml
            if load_yaml(root / "metadata.yaml").get("kind"):
                raise RigError("field images require a deployment artifact; this is a run capture")
            stamp = root / "runtime-features.yaml"
            if args.cmd != "image-show" and (not stamp.is_file() or load_yaml(stamp).get("field_images") != 1):
                raise RigError("this artifact's startup scripts do not support field images; "
                               "use rig artifact upgrade-runtime OLD_ROOT --into NEW_ROOT")
            mutate = args.cmd != "image-show" and not args.dry_run
            with session_lock(root) if mutate else nullcontext():
                if args.cmd != "image-show" and active_session(root):
                    raise RigError("a replay or simulation session owns this deployment; end it first")
                manifest, _, descriptors = _load(root, render=False)
                return command(args, root, manifest, descriptors)
        if args.cmd == "image-adopt":
            return cmd_image_adopt(args, root)
        if args.cmd == "src":
            return cmd_src(args, root)
        if args.cmd == "bake":
            return cmd_bake(args, root)
        if args.cmd == "certify":  # may run repo-standalone (--repo/--diff) — routes its own manifest load
            return cmd_certify(args, root)
        if args.cmd in ("replay", "replay-check", "replay-prepare", "sim-check", "sim-up"):
            if (root / "var/image-overrides/state.json").is_file():
                eprint("rig: this deployment has field image selections. Replay and simulation use "
                       "their own image plans. Use rig image show to inspect ordinary deployment images.")
        if args.cmd in ("replay", "replay-check", "replay-prepare"):
            if args.cmd == "replay" and not args.dry_run:
                from .session_runtime import active_session
                if active_session(root):
                    raise RigError("A saved session is active; run rig down --end-run before replay")
            from .replay_workflow import command
            return command(args, root)
        if args.cmd == "sim":
            print("Use rig sim check/up --recipe NAME, or rig sim down --end-run. "
                  "Recipes: sessions/NAME.yaml or an explicit YAML path (version 2).")
            return 0
        if args.cmd in ("sim-check", "sim-up", "sim-down"):
            from .sim_workflow import command
            return command(args, root)
        if args.cmd in ("status", "logs"):
            from .session_runtime import active_session, observe
            if active_session(root):
                return observe(args, root)
        if args.cmd in ("up", "down"):
            from .session_runtime import active_session, down
            if active_session(root):
                if args.cmd == "up":
                    raise RigError("A saved session is active; run rig down --end-run first")
                if args.names or args.purge:
                    raise RigError("Use rig down for this session's exact saved selection; "
                                   "partial teardown and --purge are not supported")
                return down(root, dry_run=args.dry_run, end_run=args.end_run)
        if args.cmd == "up" and args.roster is not None:  # fleet up's roster check, before any render
            fleet_mod.check_roster(root, args.roster)
        args.rig_root = root  # handlers that touch the run registry need the deployment root (provenance)
        if args.cmd in ("up", "down", "new-run", "end-run") and not getattr(args, "dry_run", False):
            # Shared startup can spend minutes capturing a run before publishing its
            # pointer. Ordinary lifecycle commands must serialize with that window too.
            from .session_runtime import session_lock, active_session
            with session_lock(root):
                if active_session(root):
                    raise RigError("A saved session is active; use rig down --end-run before changing its run")
                manifest, catalog, descriptors = _load(root, last_rendered=args.cmd in _RUNNING_VERBS)
                return _HANDLERS[args.cmd](args, manifest, catalog, descriptors)
        manifest, catalog, descriptors = _load(root, render=not (
            args.cmd == "run-export" and (args.service or args.recipe)),
            last_rendered=args.cmd in _RUNNING_VERBS)
        return _HANDLERS[args.cmd](args, manifest, catalog, descriptors)
    except RigError as exc:
        eprint(f"rig: {exc}")
        return 1
    except KeyboardInterrupt:
        eprint("rig: interrupted")
        return 130
