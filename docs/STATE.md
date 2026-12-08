# rig — project state & handoff (resume here)

Released checkpoint **v0.2.90 — onboard service image swaps**, prepared
**2026-12-08**. Use the
[documentation index](README.md) to choose an operator workflow. The dated entries below are
historical observations, not the current host state.

- **v0.2.90** lets an operator swap a local image for one component of a baked service
  instance. Run records include the field tag and the image ID observed on that component.
  [Release notes](releases/v0.2.90.md)

- **v0.2.89** adds exact topic exclusions before bag decoding, sensor timestamp checks and
  deduplication. The original bags remain unchanged. The selected exclusions identify the
  derived proxy. Use rig-infra v1.22.0 and re-bake to update both the bundled Rig CLI and
  bag-player launcher. [Release notes](releases/v0.2.89.md)

- **v0.2.88** gives loggers in the same fleet session a common publication scope. The example
  vehicle starts the standalone rig-infra observer after the recorder.
  [Release notes](releases/v0.2.88.md)

- **v0.2.87 review fixes.** A full review of v0.2.86 found the ten issues this release fixes:
  repository URLs read by git as options; registry payload paths, suite plan row names,
  reconstructed trees and run ids reported by a vehicle reaching outside their target
  directory; `rig status` reporting an unreadable stack as `down`; unknown keys and wrong types
  in `vehicle.yaml` and `rigging.yaml` accepted silently; `certify` passing and `bake` shipping
  a Compose service with no image; `rig fleet down --force` rejected by every vehicle;
  `--migrate` emptying a mount-point registry; state files truncated by an interrupted write;
  and two documentation errors (`./run.sh up` in HOST_SETUP, the example recipes without a
  router). rig is now Apache-2.0. Several fixes refuse what used to be accepted: see
  [v0.2.87](releases/v0.2.87.md#upgrade). Tested against stand-ins for Docker, ssh and scp
  only; no daemon, ROS graph or vehicle exercised it. The review's other findings remain open.

- **v0.2.83 preparation improvement:** real `replay prepare` acquires the recipe's runtime
  images using `--pull missing|always|never`, defaulting to `missing`, before image-dependent
  helpers. It starts no deployment services; check and all dry-run forms remain read-only.
  See [v0.2.83](releases/v0.2.83.md) and [runtime images](REPLAY.md#runtime-images).
- Replay selects all bag sessions by default, with explicit logger/session subsets available.
  One player merges original inputs by receive time and preserves overlaps. Offline bag proxies
  select arrival, send or sensor timing with an explicit deduplication policy; camera instances
  independently select original recordings or proxy profiles. Use one recipe's `inputs` and
  `playback.image_sources` to choose playback inputs and ROS image authority. See
  [v0.2.80](releases/v0.2.80.md) and [the replay workflow](REPLAY.md). These features require
  rig-infra v1.20.0 and compatible rebuilt runtime images, not only a new Rig CLI.
- **v0.2.81 with rig-infra v1.20.1:** sensor proxies schedule TF from nested
  transform timestamps with a configurable lead, preload constant static transforms, and
  restore all static frames during windowed replay. Existing proxies stay immutable and must
  be re-exported to adopt the change. See [v0.2.81](releases/v0.2.81.md) and the
  [current timing reference](REPLAY.md#bag-merge-and-timing-profiles).
- **v0.2.81 replay startup improvement:** `--fast` reuses previously verified hashes when
  the local file identity and timestamps still match. Full verification remains the default;
  all modes share hashes within one invocation to avoid repeated scans. Runtime/startup checks
  remain active. See [faster repeated replays](REPLAY.md#faster-repeated-replays).
- **v0.2.82 build reuse:** an image whose content a build did not change keeps its earlier
  published digest. The messages overlay and the service images above an unchanged base then
  stay cached, and `rig.lock` keeps its digests. Only the Rig CLI changes. See
  [v0.2.82](releases/v0.2.82.md) and
  [builder and publication](BUILD_AND_REPLAY.md#builder-and-publication).
- **v0.2.84 certify closes three blind spots:** a new `fixed-names`
  check fails a `container_name` that survives an instance rename and warns on a fixed `name:`
  on a non-external network or volume; a new `build-images` check reports declared
  `build.images` the rendered compose never pulls, and `tag` no longer passes without having
  seen a built image; a built image pulled from a hard-coded registry or namespace now fails
  `registry`; and a hard-coded `ROS_DOMAIN_ID` or `RMW_IMPLEMENTATION` fails `ros-env` with or
  without `ros_distro`. A service that passed only because of these gaps now fails. The
  requirements for a compliant service are now one document, the
  [service contract](SERVICE_CONTRACT.md), with a step-by-step
  [rigification guide](RIGIFICATION.md). Only the Rig CLI changes. See
  [v0.2.84](releases/v0.2.84.md).
- Ordinary `rig up` and `rig down` run equal `(tier, order)` groups concurrently by default;
  down reverses the group sequence. Newly baked artifacts carry the behavior in their bundled
  Rig and generated scripts. Unique orders remain serial, and saved replay/simulation sessions
  retain their existing lifecycle. See [v0.2.78](releases/v0.2.78.md).
- [Windows replay without WSL](windows-replay-plan.md) is tentative future work: a native
  launcher, Linux controller on Docker Desktop Hyper-V, and compatible baked bundles with
  replay images. No Windows implementation or acceptance is included in this release.
- Replay supports prepared recipes, native runtime-image acquisition/pinning, recorded calls,
  offline bundles and opt-in coordinated startup. Legacy startup remains the default.
  The [v0.2.72 readiness report](releases/coordinated-replay-readiness-2026-10-27.md) records its
  completed native AMD64/ARM64, baked/offline and companion release validation.
- Version-2 session recipes share an exact process selection, overrides and clock
  policy between replay and Isaac attachment. Version-1 replay behavior remains supported.
- Experimental `rig sim check/up/down` attaches to an existing Isaac ROS graph, checks ROS
  settings/endpoints/QoS and progressing time, pins selected images, captures a normal run,
  and uses frozen session state for status/logs/teardown. It does not launch or reset Isaac.
- Experimental `simulation.provider: external` (v0.2.85) lets `rig sim`
  attach to a simulator other than Isaac and record it as the recipe states it:
  `provider: external`, `simulator: {name, version}` and `clock: external` in the plan, the run
  metadata and the saved session. Scene, seed, name and version are recorded as stated and not
  verified. Isaac recipes and saved Isaac sessions are unchanged. Unit tests cover it
  (`tests/test_sim_external.py`, `tests/test_sim_external_replace.py`). **Exercised live on
  2026-11-12**, all of it with v0.2.85 unchanged, Lyrical and `rmw_zenoh_cpp`, the probe run in
  a container through `simulation.probe`:
  - One private, mission-level simulator on one amd64 host (`/clock` and two
    `std_msgs/msg/String` topics out, one in): `rig sim check`, `rig sim up` with a bag logger
    and one autonomy service, `rig sim down --end-run`, over several sessions, and
    `rig replay --recipe` of a recorded run under the shared recipe.
  - The same stack on another host: an arm64 Jetson Orin attached to that simulator on the
    x86-64 server, across two subnets, and a recording made on the server replayed on the
    Orin. The images were built on the Orin for arm64. The probe had to join the simulator's
    router as a Zenoh client.
  - A second simulator with standard message types: Gazebo (`gz sim` 10.5.0, headless) on the
    amd64 host, `nav_msgs/msg/Odometry` out and `geometry_msgs/msg/Twist` in, a 500 Hz clock,
    attach and replay. This was a second deployment on the host, on its own router port.
  - A failed startup and its rollback, against Gazebo: two of 59 attaches failed with a probe
    whose output Rig could not read. Where that was the check after startup, Rig stopped the
    three services it had started, in reverse order, and kept the run and the session, as
    designed. The cause was in the probe and is described in the next entry.

  **Not exercised:** another ROS distribution, a DDS middleware, sensor replacement, and a
  clock that stops during a session. Live Isaac acceptance is still pending and is not
  changed by this. See the
  [reference](SIMULATION.md#an-external-simulator),
  [example](../examples/external-attach/README.md) and [v0.2.85](releases/v0.2.85.md).
- **v0.2.86 simulation attach fixes:** fixes for what the
  second simulator and the second host showed, each with a test that fails on v0.2.85. The
  Rig CLI only.
  - *The probe's result survives the middleware.* The failed startups above had two causes,
    both in the probe and both reproduced against Gazebo with the probe's streams kept.
    `rmw_zenoh`'s Zenoh writes its own log to standard output, so a line of it ahead of the
    probe's JSON made Rig report `Expecting value: line 1 column 1 (char 0)` and drop both.
    And the probe left the graph before it printed: when closing its Zenoh session timed out
    (ten seconds, seen when peers that had just joined were still connecting to it), rclpy's
    error replaced an observation that had found the graph ready. The probe now keeps
    standard output for its result, reports before it leaves, and treats a failed departure
    as a note. Why Zenoh's close times out is not known and is not Rig's to fix.
  - A probe that returns no result reports how it ended, how long it ran and the end of its
    error stream; a probe that is not ready is followed by what the middleware logged.
  - A run whose startup failed carries `failed:` in its manifest and is listed as `failed`.
  - `rig graph` lists the simulator's nodes under the simulator the run names, as stated and
    inferred, and rosbag2's player node with the player instance.
  - Image messages name `rig image adopt` and say that `rig sim up` pulls; a paused external
    simulator is worded as paused.
  - `rig run rm` refuses, before deleting anything, a run that holds files the user cannot
    remove.
  - The managed Buildx builder carries a digest of its settings, so Rig homes that share a
    Docker engine no longer re-create it on each other.

  These apply to Isaac sessions as well; a healthy Isaac session prints and writes what it
  did. Verified live against Gazebo on 2026-11-12, beside v0.2.85 on the same deployment; not
  on the Orin and not on Isaac. See the [reference](SIMULATION.md#check-start-and-stop) and
  [v0.2.86](releases/v0.2.86.md).
- A session's run is sealed against the deployment's own var context (v0.2.85). Until then
  `rig sim down --end-run`, and `rig down --end-run` on a recipe
  session, marked every run `config_dirty_at_seal` and warned that the config had changed
  after the last `up`, whether or not anything had: the teardown compared the run's snapshot
  with a manifest rebuilt from the saved session, which holds no vars. Found on the first
  live use of `rig sim`; covered by `tests/test_session_seal.py`, and confirmed live on
  2026-11-12 (an untouched session now seals without the flag).
- **v0.2.86 run comparison:** `rig run diff A B` says what
  differs between two runs' records: packages, images by per-architecture digest, the
  simulation block, values and their sources, the machine file and rendered configs. It is
  read-only and exits 0, 1 or 2 as `diff` does. An index digest that differs over the same
  per-architecture image is reported and not counted; run identity is listed apart. Tried by
  hand on three v0.2.85 runs of one deployment; the suite uses written runs. It does not
  compare recorded data, logs or probes, and does not verify a snapshot against its name.
  Two different image digests count as one image only when each run's lock records the
  digest its daemon held and the two locks list the same per-architecture digests. A build
  that keeps an unchanged image's earlier index (v0.2.82) can leave the daemon holding the
  fresh one, and such a run then differs from a rebuild of the same source: on the three
  hand-checked runs the rebuild pair now reports the planner image as a difference, where it
  read "no difference of substance" before. From this version a run also records what was
  behind the index its daemon held (`held:` in `.rig/images.yaml`: image id, platform and,
  with the containerd image store, the platform's manifest digest), and `rig run diff`
  compares by that first, so a kept digest no longer separates a run from a rebuild. That
  holds for runs opened from this version on; the capture was tried against a real daemon,
  and no real pair of such runs has been compared yet.
  See [v0.2.86](releases/v0.2.86.md).
- **v0.2.86 an open run names its deployment directory:** deployment directories on one
  machine share the run registry, and a run left open with its stacks up had to be traced back
  to its directory by hand before the next deploy. `rig status`, `rig runs`, an `up` that
  joins the run and the `rig down` warning now name the directory the open run was last
  brought up from when it is not this one; `rig catalog --state open` says it from anywhere
  and `--json` carries `up_from` for every run. Sealing from the wrong directory used to
  succeed and leave the other directory's stacks running: `run end`, `run new` and `up --run`
  now refuse while a stack the run launched, which this `vehicle.yaml` does not declare, is
  still running, and name the directory (`--force` seals anyway). Read from the `ups:` entries
  runs have carried since v0.1.60; nothing new is written. Covered by `tests/test_runs.py`
  and `tests/test_runcatalog.py`, and tried by hand on 2026-11-12 through the CLI with two
  directories and a stand-in for docker. Not exercised with real containers or a real
  restart. After an `up` from this directory joins the run, `rig status` no longer names the
  other one; the refusal still does. See [v0.2.86](releases/v0.2.86.md).
- **v0.2.86 per-vehicle roster values and provisioning records.**
  Roster rows take `vars:`; a vehicle reads its own row from the pushed fleet.yaml, above the
  fleet-level `vars:` and below its machine file. `unique:` lists names no two vehicles may
  share a value for, checked across the whole roster with `--var` applied; duplicate ids are
  now refused, which may break a roster that loaded by accident. A row value the machine file
  sets differently is a preflight error. Every resolved value records the tier it came from
  (`sources:` in a snapshot's `vars.yaml`, `rig doctor`, bare `rig provision`), and the
  snapshot keeps the machine file as `machine.local.yaml`. `rig provision --export` writes a
  record and `--apply` merges its vars and env into another machine, from the record or from a
  run. Written on 2026-11-12 and, beyond the suite, run by hand that day over real ssh, scp
  and rsync against one Linux host holding five vehicles as directories (baked artifacts, a
  stand-in launcher, one of them on v0.2.85). That trial found two faults, fixed before the
  release: a vehicle whose value had been moved away while it was up could not be brought
  down, and a v0.2.85 vehicle that had received a roster with `unique:` refused every verb.
  `down`, `status`, `logs` and `run end` now stand on the last rendered configs when a tree no
  longer renders, and `fleet up` asks each vehicle's rig version before it pushes a roster
  with per-vehicle values. An independent review of the prepared release then reproduced six
  more faults on stand-in deployments, fixed the same day: a vehicle that could not be asked
  its version was still sent the roster (it is now held); `unique:` compared values as
  written (it now compares what each vehicle would render, refuses a value the roster
  cannot resolve, and the vehicle refuses a local file that changes what a unique value is
  built from); a variable built from a moved value blocked teardown; a local row whose
  directory holds the roster could not start; `rig run diff` called an image the same on
  the word of a lock that did not describe it; `rig provision --apply` skipped a change of
  YAML type. `unique:` is a statement about the values the roster hands out. No second host, no running containers, no `/etc/rig` under sudo
  and no swap between physical vehicles has exercised it. `rig fleet
  up` hands each vehicle the sha256 of the roster it checked (`up --roster`) and the vehicle
  refuses any other. Known limits: move a value only after bringing its vehicle down, since a
  vehicle that is still up keeps running on it; a vehicle on an older rig, booting on its
  own, ignores row values unless the roster has `unique:`; a vehicle keeps the last roster that
  reached it, so after a value moves the vehicle it moved from renders the old one until a
  push reaches it (`rig fleet list` shows `STALE`); `rig reconstruct` does not use the
  captured machine file. See
  [v0.2.86](releases/v0.2.86.md),
  [the cheat sheet](CHEATSHEET.md#16--fleet-vehicles-one-artifact-n-vehicles-rig--v0148) and
  [the design note](DESIGN.md#vehicle-local-vars--fleet-artifacts-v014748).
- The [offline Isaac walkthrough](ISAAC_OFFLINE.md) and [example](../examples/isaac-attach/README.md)
  cover preparation and capture→replay. The repository's Lyrical default requires a compatibility
  decision: NVIDIA 6.0.0 documents tested Humble/Jazzy, including Linux Jazzy/Zenoh. Since
  v0.2.76 a simulator may run another distro than the deployment when every bound topic's
  REP-2016 type hash matches.
- Current limitations, documentation audit and new test evidence belong in the
  [preparation report](ISAAC_PREP_REPORT.md). Live Isaac/GPU and disconnected asset acceptance
  remain pending. Do not substitute historical replay tests for simulator acceptance.
- v0.2.73 shipped with collection-profile and fresh real-run acceptance deferred until an actual
  collected run is examined; those checks remain necessary before claiming collection
  completeness. See [its release notes](releases/v0.2.73.md).
- v0.2.74 adds `rig src sync`, `rig build --offline/--check` from per-repo git mirrors,
  `build.sources` → `RIG_BUILD_SOURCES`, `rig build SERVICE...` with a retry command,
  `rig init --infra <registry ref>/--add`, and the `io.rig.build.local` guard (audit warns, bake
  refuses without `--allow-local`). A pre-release review fixed security, data-loss and breakage
  findings, including five high-severity package/fleet issues (per-row lock commits for
  `--locked`, upgrade constraints and no downgrades, save lost-update refusal, suite overlay and
  plan hash checks, SIL data dirs), and records the medium/low ones it defers in
  [the review](releases/v0.2.74-review.md). Open: sbg_driver's `build.sources` adoption,
  phase 2 of the [offline builds plan](offline-builds-plan.md), and tying camera replay speed to
  the bag player's rate.
- v0.2.75 fixes three items from the Isaac-in-the-loop feedback: targeted builds read a
  single-platform tag's architecture and name both sides when refusing; a vehicle-local
  `ros: {domain_id}` sets the ROS domain, doctor names its source, and a bench still on the
  deployment's explicit domain is warned; managed Buildx builders get the host's real DNS behind
  a systemd-resolved stub (`RIG_BUILDKITD_CONFIG` adds settings) without losing their cache, and a
  build step that fails on name resolution says so.
- v0.2.76 adds two more: `rig sim` accepts a simulator on another ROS distro than the
  deployment when every bound topic's REP-2016 type hash matches (and flags mismatched hashes
  on one distro too), and `rig image adopt` records a hand-built tag in the build catalog from
  its registry manifest, marked adopted (audit warns, bake refuses without `--allow-local`).
  Still open from that feedback: hybrid replay + simulation sessions and infra build context in
  reconstructed trees (bake does not record a checkout-routed service's git origin). Current
  camera replay uses explicit read-only input bindings, including linked original recordings
  and selected proxies; use a compatible camera-service launcher and image.
- v0.2.77 makes local GitHub/GitLab checkouts used as registries honest about reproducibility:
  lock rows record the last commit that touched each package, installs warn about uncommitted
  or unpushed package bytes, a positional local clone source is stored absolutely, and sync/list
  show a local-dir checkout's git state. Open: lock refs carry the registry alias, so a checkout
  shadowing `public` under another name pins `dev/...` refs (a stand-in-for-an-alias design is
  undecided).

## Historical release notes and handoff observations

The following record starts at v0.2.60 and retains earlier milestones and machine details.
Test totals, pending items, paths and live-host statements apply to their recorded dates;
consult the current checkpoint above and linked operator guides before acting on them.

> **v0.2.60 (2026-10-16) — bake tag defaults and the end-to-end replay workflow.** `rig bake`
> (also `rig artifact bake`) accepts an omitted `--tag` when `vehicle.yaml` supplies a literal
> `images.tag`; an explicit flag wins. Missing/templated defaults require an explicit artifact
> name, host-local values do not choose it, and existing path validation still applies. Both
> ordinary and fleet bakes are covered. The runbook follows sealed-run transfer (full, compressed
> copy, or in-place rewrite), reconstruction, image restoration, code swaps, bag-session selection,
> and replay into target instances. It covers camera files and `--copy-run`, recorded-image limits,
> service-call replay, and the distinction between service keys and instance names. The camera
> replay diagnostic now recommends `swap` with the service key. Four new regression tests.
> **v0.2.53 (2026-09-07) — the replay session's teardown, and old runs for replay.** Review
> finding 4: `runs.running_projects` now counts EVERY declared row (a replay starts the disabled
> player and source rows by explicit name; the seal/rotation guard sealed the run under a running
> player), and a bare `rig down` tears down what the open run's session LAUNCHED (`launched_names`
> from the manifest's last `ups:` entry, `down_selection`; a launched row the manifest no longer
> declares is reported, not guessed) with docker logs captured for those rows too. Finding 18:
> `RIG_TARGET_STATE` is rig-owned (a manifest `env:` can no longer smuggle a standby past every
> verb). `rig reconstruct` warns when a LINKED run holds instance recordings (invisible inside the
> containers — `--copy-run`). `rig replay` warns when the up outlasts the release gate, naming the
> `--start-delay` to use; `--live` completes instance names. `rig run retrofit <run> --recordings
> NAME=DIR` adopts camera-service recordings made before the service recorded into the registry
> (a flat /data/recordings): sessions that began inside the run's window are moved (`--copy`,
> `--all-sessions`) under `<run>/recordings/NAME/`, provenance in `retrofit.recordings`, the
> instance added to `stacks`; runs whose recordings already sit under the run need nothing.
> +8 tests (runs 2, manifest 1, reconstruct 3, replay 1, completions 1).
> **main after v0.2.52 (unreleased) — bake's registry digest lookup is bounded.** `_resolve_digest`
> ran `docker buildx imagetools inspect <ref>` with no timeout; on a host whose resolver hangs on
> an unknown registry (a bench off the vehicle network — the bake suite's fake `reg.test` ref hung
> test_bake for minutes here, while CI's NXDOMAIN failed fast) the whole bake hung. Both docker
> calls now carry `DIGEST_TIMEOUT_S` (20 s, `RIG_DIGEST_TIMEOUT_S` overrides); a timeout leaves the
> ref a tag with one warning. +1 test.
> **v0.2.52 (2026-09-07) — per-sensor replay sources (ROADMAP §2's open axis; plan
> `rig-sensor-replay-plan.md`).** A service's rigging may declare `replay.source: {data, overrides}`
> (`descriptor.ReplaySource`; strict keys, `data` run-relative with `{name}`): `rig replay` FINDS
> every instance whose recordings the source run holds (`discover_sources` — data presence is the
> evidence, the run manifest's `stacks` only informs the notices) and feeds it from them, rendering
> its config with the patch on top through `resolve.materialize(..., extra_overrides,
> out_subdir="replay")` — a verb-time fifth layer, interpolated BEFORE the merge so a variable
> rig has no value for deletes its key (`deep_merge` now drops nulls in a mapping the patch
> introduces, too), and written to `var/rendered/replay/<name>.yaml` because every verb
> re-materializes `var/rendered/<name>.yaml` at load (a mid-session `rig status` clobbered the
> replay render on the bench; the container would have restarted into the LIVE config). Two
> modes: no names = REPRODUCE (infra + sources + the player for what the bag holds — the reproduce
> selector is the bag index minus the live instances' observed publishes; the old "name the
> instance" refusal is gone), names = under test as before with sources riding along; `--live`
> forces an instance live, `--session` pins a recorded session, `--start-delay` (default 20 s) is
> the release gate. The player row is optional now (`_player_row(required=False)`): a run of
> instance recordings with no bags replays without it, wall clock (no /clock without a player),
> `--calls`/`--auto-end` refused. `timeline_variables` gives every source one zero (the bag's
> `starting_time`; the run's `started` only for a bag with no readable index; NO zero without a
> bag — each source starts on its own first frame, a run that sat open for days must not replay
> its idle days), one release instant, the window, the clock decision
> (`replay_retime`: original/wall); `RIG_REPLAY_START_AT_UNIX_S` is exported for the player's
> adoption (rig-owned, popped elsewhere). Provenance: `replay.sources`, `clock`, `epoch_unix_ns`,
> `start_at_unix_s`, `live`; the alignment report marks sources `[≈]` (rendered for replay, not
> drift); `doctor.replay_issues` never WARNs a source about sim time (its stamps ARE the recorded
> timeline). Bench-proven on the viewer deployment against camera-service `playback-sources`
> (its `playback:` block: paused boot with the first frame let out, the held frame re-published
> to the plugin transport, the release gate, the epoch anchor, sessions in order, hold at the
> end). 9 new tests in test_replay + 1 in test_overrides.
> **v0.2.51 (2026-09-06) — path hygiene + bake correctness** (the first of the review-2026-09-04
> releases: findings 1, 2, 3, 5, 6, 8, 11, 12, 13, 14 — all reproduced against v0.2.50 first, and
> each reviewer probe now trips its bug-assertion). Two groups, one release, because both are
> "the artifact or the tree is silently not what you think".
> **Path hygiene — data loss on documented commands.** `common.safe_component` / `contained` are
> the two new primitives. (1) `bake --tag` names `var/bake/<tag>`, which bake rmtree's first, and
> pathlib joins an absolute tag to ITSELF: `--tag ../../config` deleted the deployment's config/,
> `--tag /etc/rig` would have deleted that — refused before any write, both `bake` and
> `bake_fleet`. (2) `rig vendor <svc>` with no `--from` reads the services.yaml route, which
> after a registry install IS `services/<svc>`; `vendor()` rmtree'd the target and then read the
> surface from it. Now: a source that resolves to the target is refused up front, and every
> refresh builds the copy BESIDE the target and swaps it in last — a source missing one declared
> file can no longer leave the working copy deleted with the error still to come. (3)
> `reconstruct._overlay` joined each snapshot row's `config:` onto the tree; a source row may be
> absolute or `../shared/…`, both of which land OUTSIDE the tree — on the original deployment,
> overwriting the operator's current config with a historical one. Escapes now land in the
> tree's tier layout and `_repoint_rows` follows (line edit in the generated form, YAML round-
> trip otherwise); a contained row keeps its own path — reconstruct still reads the row, never a
> convention. (14) `--into <existing empty dir>` was moved INTO, nesting the tree one level under
> everything that addressed it; the validated-empty shell is removed first, and a file is refused.
> **Bake correctness — every multi-tier artifact was wrong.** (5) `_stage_tree` lays configs out by
> tier (since v0.2.48) but `_compose_only` read `config/sensors/` for every row, so EVERY infra and
> autonomy stack failed its render and dropped out of up.sh — a 2-infra + 1-sensor vehicle
> shipped an artifact that started the sensor alone; (6) rows were iterated with no enabled
> filter, so a disabled stack was started; (11) in YAML order, so `order` within a tier was
> ignored and down.sh inherited the reverse of the wrong order. One change: `_compose_only`
> iterates `manifest.select([], enabled_only=True)` — the selection `rig up` dispatches — and
> reads `config/<TIER_SUB>/<name>.yaml` (`TIER_SUB` now lives beside `TIER_RANK` in manifest.py;
> bake and reconstruct share it). And the compose-only form is ALL or nothing: run.sh prefers
> up.sh whenever it exists and never falls back to rig for the stacks it lacks, so a partial
> up.sh silently started a subset — one enabled stack that can't render now withholds the
> scripts (run.sh drives the bundled rig, which starts everything), names it in
> `metadata.compose_only_skipped`, and makes `--bundle-images` refuse. (12) capture rendered with
> `service_env` alone; a launcher that interpolates COMPOSE_PROJECT_NAME into a VALUE froze the
> wrong one where `-p` can't reach — `instance_env` now, which also retracts v0.2.50's note that
> bake was fine (it was fine for the top-level `name:` only). (13) `env:` and `run_capture:` are
> staged; both were dropped, so a field re-run exported nothing and captured into every run on a
> vehicle that had opted out. (8) `fleet_refs` read raw text: rig init's own scaffold documents
> the fleet vocabulary in COMMENTS, so a literal `rig init --vehicle-id 7` tree was a fleet and
> refused `--bundle-images`/`--registry`. It reads parsed VALUES now (`interpolate.referenced_vars`,
> whose docstring already named fleet detection as a consumer): vehicle.yaml, each row's config,
> config/.pins and .overlays — an unreferenced file doesn't vote, and a file YAML can't parse
> falls back to the text scan for that file alone. NOTE a marker-identity deployment (the
> `rig init` default without --vehicle-id) is STILL fleet-shaped, by the settled doctrine: its
> identity can't resolve from the committed tree. 15 new tests — the tier-order fixture's
> launcher now checks `-f "$1"` (it passed by never reading its config), and the CLI round trip
> the review named as the top coverage gap (literal init → add → fetch → bake → up.sh) is in.
> Total 699. Remaining from the review — C (4, 17, 18), D (7, 15, 16), E (9, 10), F (test
> isolation) — are unchanged and their probes still reproduce.
> **v0.2.50 (2026-09-04) — `rig status` probed the wrong compose project** (field report: a bench
> deployment with every container up and serving reported `down`, `0/0`, on all three rows). `up`
> and `down` build their launcher env as `service_env(...)` PLUS the `COMPOSE_PROJECT_NAME` rig
> owns; `status.gather` used `service_env` alone, for both the `ps` probe and the `state` probe. So
> the launcher fell back to its OWN default project — `cam_playback`, `dashboard`,
> `zenoh-router_zenoh-router` — and `docker compose ps` faithfully reported those empty projects
> while `playback-vehicle-1` & co ran alongside. Any deployment with a vehicle id was affected,
> which is every provisioned one; a bare-name deployment happened to agree and hid it. Fixed by
> giving the pairing ONE home: `dispatch.instance_env(env, sensor, desc)` is now the only way to
> build a launcher env, and `run()` and both status probes call it — a future caller can't
> reassemble the halves wrongly. `bake` and `cleanup` also call `service_env` alone and are
> deliberately left: bake records `project_name(...)` in the artifact manifest and passes it as
> `-p` on every generated verb, and cleanup reads only image refs out of the render. 2 new tests —
> total 684.
> **v0.2.49 (2026-09-04) — services.yaml routes: rig edits BOTH shapes** (field report: `rig swap`
> in a reconstructed tree refused with "the route is not in the generated single-line form"). The
> capture wrote services.yaml with `yaml.safe_dump` — valid YAML that parses identically, but the
> BLOCK shape (`svc:` + an indented `path:`), while every line-oriented editor matched only rig's
> generated FLOW line. The v0.2.45 `_append_tier_row` situation, one file over. Both halves fixed:
> (1) `init._route_span` finds a route in EITHER shape, scoped to the `services:` block (a
> same-named key elsewhere, or a commented menu route, never matches) — `_route_set` rewrites just
> the `path:` line of a block entry, leaving its other keys and its neighbours alone, and
> `_drop_route` deletes the key line plus its indented body, which fixes `rig pkg remove` in a
> reconstructed tree too (same latent bug, never reported); (2) `bake._routes_text` writes the
> GENERATED form from `_stage_tree`, so new captures/bakes are shaped like rig-authored trees
> (safe_dump fallback kept for any path that isn't a bare token). Trees reconstructed BEFORE this
> need no re-reconstruction — the editors read them as they are. 3 new tests — total 682.
> **v0.2.48 (2026-09-04) — `rig swap`, `--as` on the local add forms, tier-laid-out captures**
> (three field reports from the reconstructed-tree SIL loop): **`rig swap <service> <path|ref>`**
> re-points an INSTALLED service at different code, reusing `rig add`'s dual grammar — a path or
> workspace name routes LIVE (edit, rebuild, re-up; the vendored twin is dropped and any registry
> pin with it), a registry ref vendors + re-pins (`allow_repin`, the upgrade path). Exactly three
> things move: the services.yaml route, the vendored surface, the rig.lock pin. vehicle.yaml rows,
> working configs, `config/.pins/` and overlay bindings are NOT touched — keeping the run's config
> IS the experiment — and config-KEY drift vs the new version's example is reported per instance,
> never gated (the replay config-drift doctrine). `--reset-config` opts the config half out
> (profile-backed instances skipped: `pkg upgrade` owns those). Services are SHARED, so the
> affected instance names are printed. Refusals: an uninstalled service (that's `rig add`), a
> profile key (instance config, not code), and a source declaring a DIFFERENT service, path or ref
> alike. Belt-and-braces throughout: `_snapshot`/`_rollback` + a `load_manifest` gate, and
> `_route_set` refuses a hand-authored route with a paste-ready line. Bug the tests caught:
> `_route_service` RESPECTS an existing route (a foreign one is not install's to move), so the
> registry form vendored + pinned while still running from the checkout — swap now re-points
> explicitly. **`rig add --as`** parsed on every form but reached only the registry installer:
> `route_add` called `add_service(root, token, tier=tier)`, which had no such parameter, so
> `rig add ../svc --as foo` silently took the example's name instead. Now honored on the path and
> workspace-name forms too (it names the working config as well; the example's own `name:` is
> neutralized the way `pkg add` does), ROS-safety CHECKED rather than coerced, and a collision
> refused on every form — an explicit name is a claim, a derived menu stub stays a suggestion.
> **Captures lay configs out by TIER** (`_stage_tree`, so deploy bakes, run-open captures and
> every reconstructed tree): through v0.2.47 all rows were flattened into `config/sensors/`, so a
> reconstructed tree met a second convention the moment anyone ran `rig add`. Old artifacts stay
> valid — their rows point where their files are, and reconstruct reads the row, never the
> convention (the retrofit test covers exactly that mixed case). 7 new tests — total 679.
> **v0.2.47 (2026-09-02) — replay says WHY service replay isn't armed**: a reconstructed flight
> run replayed with no service calls and nothing said why (field report; the proposed fix was a
> `services: all` config default). Two independent facts now surface as notices before `up`:
> (1) whether the SOURCE RUN recorded any service events at all — rig reads the bags'
> `metadata.yaml` (rosbag2's plain-YAML index, the same file the player reads host-side; bag
> CONTENTS stay opaque) and counts `_service_event` topics with messages: none → WARN
> "record-time-or-never: `record.services` on at record time AND the servers running
> CONTENTS-level introspection" (the deployment's record flip rides the next bake; no service
> has adopted introspection yet — so every flight to date holds no calls, whatever the
> selection); some → the count. (2) why the selector armed nothing — `select_services` names
> "no observed servers beyond parameter plumbing" vs "every server self-echoed", and the
> namespace fallback (no epochs / unobserved instance; lyrical's exclude regex would drop
> services anyway) is named at the cmd level. Script mode says nothing (the injector calls live
> servers itself); a run with no readable metadata makes no claim. Design deliberately NOT
> changed: no `services: all` default (double-calls a with-set that calls itself; fires recorded
> calls at live infra servers such as the logger's snapshot trigger; the fallback regex drops the
> with-set's own services on lyrical) and no services heuristic for pre-epoch runs (those runs
> predate service recording too). 2 new tests — total 672.
> **v0.2.46 (2026-09-02) — replay windows, rig side** (`rig-window-plan.md`; contract FROZEN
> in `~/ws/infra/rig-replay-window-handoff.md` — it AMENDS the player handoff §1.1 env and the
> calls handoff §1.2 time base; rig-infra v1.12.0 in flight from
> `rig-bag-player-window-prompt.md`). rig-infra **v1.12.0** (`4541169`) landed with its report
> (handoff §R1–R8: end flag `--playback-duration`, RECORDED seconds independent of -r; latch
> pre-pass ~50 ms even on a 954 MB mcap; the one-zero injector round-trips under `--from 30`
> within ~15 ms of the recorded offsets, pre-window calls named in the `# window:` line).
> Integration smoke here (sibling ../rig-infra fast-forwarded to v1.12.0 — the stale-clone trap
> again): dry-run envlines carry FROM/TO on every launcher; the real renderer under rig's exact
> exports produced the latch pre-pass + `--start-offset 30 --playback-duration 60`, clamped
> `--to 500` to the bag end with NO duration flag, refused `--from 300`, rendered the unwindowed
> play.sh at `--from 0`, and handed the injector the bag start + window via the launcher. NOT run
> on this Mac (no ROS host): a real windowed `rig replay --auto-end` — first field use is the
> remaining check. `rig replay <run> <names…> --from S --to S`:
> seconds from BAG START — the ONE zero shared with call-script `t`, results.yaml and
> export-calls. The motivating BUG (live today): the injector pinned t=0 at its first /clock
> sample (≈ bag_start + start_offset) while export-calls writes t from bag start, so an exported
> script replayed with any offset fired late by exactly the offset — the player fixes its side
> under the amended contract, and rosbag2's --start-offset latch gap (/tf_static skipped) gets
> the player's latch pre-pass. rig: `validate_window` (finite, `0 <= from < to`, before any
> docker preflight), refused under `--export-calls` (it exports the WHOLE recording), exported
> as RIG_REPLAY_FROM_S / RIG_REPLAY_TO_S (joined RIG_OWNED_ENV + the pop loop + the dry-run
> envline), recorded as `replay.window: {from, to}` (only the given keys — selection provenance
> beside `with`), named in the summary line. Bag-opaque notices (`window_notices`): a bound
> beyond the source run's WALL duration (`started`/`ended`) WARNs — the player refuses a from
> past the bag end and clamps to; the call-script overlap is reported up front (none inside →
> "the injector will fire nothing"; some outside → "N of M skipped"; `t == from` fires,
> `t == to` does not). `--auto-end` composes unchanged (the player exits at the window end).
> R5 fold-back: lyrical's `ros2 bag play` cannot be namespaced, so `/rosbag2_player` stays
> unassigned in `rig graph` (rig-infra v1.12.1 then moved the injector node under the player as
> `/<name>/call_injector`, beside the latch node — symmetry, no contract change) while the new
> latch node groups under the player
> — which made `graph --check` nudge "no interface: declared for bag_player". The player is
> harness (it publishes whatever the source recorded) and can never declare, so `check` now
> exempts the player row by service (`PLAYER_SERVICE` moved to manifest.py; replay re-exports
> it). Chaining/self-echo unaffected (none of those nodes sits under a live instance). 5 new
> tests — total 670.
> **v0.2.45 (2026-09-01) — reconstruct/provision bench QoL** (the two offers queued since
> v0.2.39): **`rig provision --registry HOST`** + **`rig reconstruct --registry HOST`** write the
> `images.registry` override (the machine file / the tree-local vehicle.local.yaml) — a bench
> pulling from its own mirror. Per SUBKEY: the run's tag/base pins stay, only the host swaps;
> HOST[:port][/ns] validated, URLs refused (one `registry_host` in provision.py).
> **`rig reconstruct --enable-replay <path|ref>`**: a tree that FLEW without the ros2-bag-player
> row now SAYS so (detect-and-tell — never a silent injection: the output is the tree that ran)
> and wires it on request — the player dir or a rig-infra checkout (route + example config +
> row, add's belt-and-braces: parse before write, load-gate, restore on failure), or a registry
> ref (`install()` grew `enabled`/`order` passthrough for the two row values the installer can't
> know: enabled: false, order: 999 — LAST forever). No-op when the tree carries it (every capture
> since v0.2.36). Both flags validate BEFORE extraction (a refused retry would hit the non-empty
> --into guard). Latent bug fixed underneath: `_append_tier_row` now understands PyYAML's
> INDENTLESS sequence shape (`- name:` at column 0 — what safe_dump writes, i.e. every captured/
> baked vehicle.yaml), so `rig add`/`pkg add` into a reconstructed tree whose section already has
> rows no longer produces an unparseable file. Replay's missing-row hint corrected
> (config/autonomy/ + the reconstruct pointer). 6 new tests — total 665.
> **v0.2.44 (2026-09-01) — `runs` with arguments refuses**: `rig runs rm <id>` used to silently
> LIST (the flat `runs` verb swallowed extra tokens into its uniformity-suppressed positional) —
> one keystroke from the `run` group, doing the wrong thing quietly, straight from a field
> stumble. Now a pointed error naming the group's verbs, with a did-you-mean when the stray
> token IS one of them (`ls` included).
> **v0.2.43 (2026-09-01) — the self-echo subtraction covers the whole LIVE set**: the topic
> selector's publish-subtraction widened from with-set-only to every instance that comes up in
> the session (enabled infra + with-set) — a live infra service regenerates its own topics too,
> so the bag must not double-publish them. The PLAYER row is NEVER in the subtraction, and
> that's load-bearing for replay-of-a-replay: a B-side run's epochs attribute the recorded
> inputs to the player's node — subtracting those would empty the selection and break chaining
> (which otherwise works by construction: the logger records inputs + outputs, so every replay
> run is itself a valid source). Also affirmed in-session, no code: the player replays at
> ORIGINAL topic names (selection, not namespacing, is the collision mechanism) and stays IN
> the graph snapshots (writer-dumb; its node is what makes chained selection correct and a SIL
> session's topology honest).
> **v0.2.42 (2026-09-01) — `rig replay --auto-end [GRACE_S]`**: unattended/batch SIL — after up,
> rig polls the PLAYER's compose project directly (`running_projects` covers enabled rows only;
> the player row is disabled by doctrine) until the bag finishes, breathes GRACE_S (default 10 —
> the last message merely PUBLISHED; consumers drain, the B-side bag finishes writing), then
> runs cmd_down's exact end-run sequence over the session's own up-set: capture docker logs
> BEFORE down, down REVERSED (player first), seal only on a clean full down. FAIL-SAFE posture
> throughout: repeated docker cannot-tell gives up leaving the session UP with the manual
> command named; Ctrl+C likewise — an unattended teardown never fires on uncertainty.
> Incompatible with player `loop: true` (schema-opaque — documented, the wait just runs).
> Sweeps are now a shell loop of `rig replay <label> <svc> --auto-end`.
> **v0.2.41 (2026-09-01) — `ls` aliases `list` everywhere**: one rewrite in `translate_argv`
> (before both the group translation and the real subparsers, so neither's dispatch changes)
> maps `<noun> ls` → `<noun> list` for every noun with a listing (run/artifact/registry/pkg/
> overlay/fleet — `_LS_NOUNS`). Alias doctrine holds: parses forever, completion menus stay
> canonical and never advertise it; epilog carries one discoverability line. Nouns without a
> `list` are untouched (`rig up ls` still means an instance named ls).
> **v0.2.40 (2026-09-01) — reconstruct auto-import + run refs by LABEL**: `rig reconstruct` now
> puts the source run into the tree's own registry — as a SYMLINK by default (a reference: the
> archive stays canonical, multi-GB bags never silently duplicate; `--copy-run` for a portable
> tree, `--no-import` to opt out), so id/label UX and TAB work inside the experiment workspace.
> `run rm` on a linked entry UNLINKS the link, never the archive target (no seal gate — a
> reference loses nothing); dangling links list as `dangling`, never silently vanish; `rig runs`
> marks links `(link)`. Run REFS accept LABELS everywhere (replay/graph/reconstruct sources:
> `rig replay flight1 …` → newest run ending `_flight1`; exact id always wins; `run rm` stays
> ids-only — deleting by label is a footgun). Completion: `_run_ids` now offers labels too, and
> two fixes — the data_dir raw-read had INVERTED precedence (machine file before tree-local,
> opposite of the manifest — wrong registry completed in reconstructed trees on provisioned
> benches) and now honors RIG_VEHICLE_LOCAL. 2 new tests — total 655.
> **v0.2.39 (2026-09-01) — `rig replay <run> --export-calls`**: the call-script bootstrap as a
> rig flag instead of a hand-invoked launcher verb. NOT a session: rig resolves the source run +
> player row/launcher (everything replay resolves anyway) and dispatches the player's
> `export-calls` verb in a one-shot container with `RIG_REPLAY_SOURCE` set — no run opened, no
> stacks, no session env (TOPICS/SERVICES/CALLS/SIM_TIME all absent by test). Clean YAML rides
> the child's stdout (`> calls.yaml`); rig chatter stays on stderr. Refuses instance names and
> `--calls` (export vs play — one direction per invocation). ROS stays launcher-side per the
> calls-handoff doctrine — rig added dispatch, not deserialization. QoL still queued from
> discussion: `reconstruct --enable-replay`, `reconstruct`/`provision --registry` (landed v0.2.45).
> **v0.2.38 (2026-09-01) — run-registry lifecycle QoL**: the registry belongs to `data_dir`
> (per-deployment, machine-local overridable), is minted LAZILY on first up/new-run, and brew/deb
> installs carry no state — so no `init` verb exists ON PURPOSE. What was missing was ergonomics:
> **`rig provision --data-dir <path>`** (absolute-only — the registry-fork trap) writes the
> machine file alongside identity/platform; **`rig run rm <id…>`** reclaims disk (ids only,
> containment-checked; sealed freely, interrupted needs --force, the OPEN run NEVER — even
> forced, `current` would dangle under a possibly-live recorder; prints freed MB from manifest
> disk_kb or du); **`rig run import <path…> [--move]`** adopts archived/scp'd runs into the
> registry (copy by default — the archive keeps its copy; never touches `current`; unsealed
> imports WARN). Completions: run-rm completes run ids. 5 new tests (test_run_admin.py).
> **v0.2.37 (2026-08-31) — service-call replay, rig side** (plan `rig-svc-replay-plan.md`;
> contract FROZEN in `~/ws/infra/rig-replay-calls-handoff.md` — supersedes the player handoff's
> §6 sketch; rig-infra v1.10.0 implements the player half in parallel, kickoff prompt
> `~/ws/infra/rig-bag-player-calls-prompt.md`. RELEASED after rig-infra **v1.10.0** (`3940e83`)
> landed with the full §4 checklist live-verified on lyrical — round-trip fidelity ~20 ms, slow
> servers do NOT stall the topic timeline (fire-and-forget requests), lyrical play spellings
> pinned (`--publish-service-requests`, `--services … [greedy]`,
> `--service-requests-source {service_introspection,client_introspection}`), registry at 1.10.0
> (also covering v1.9.0, which had been tagged but never released) — and the integration smoke
> here: the real launcher renders `--publish-service-requests --services …` under
> RIG_REPLAY_SERVICES, and under RIG_REPLAY_CALLS suppresses them + arms the injector profile.
> One finding folded back BEFORE release: lyrical's exclude regex removes topics AND SERVICES
> alike, so `select_services` now arms ONLY in topics mode — beside the namespace-fallback
> EXCLUDE, the regex would silently kill the very calls rig selected (the injector is immune:
> it issues calls itself, outside bag playback). Verbatim selection: `select_services` = with-set observed
> `provides` − `requires` (the topic rule's twin; EPOCHS-ONLY — no namespace fallback for
> ACTIONS), exported as `RIG_REPLAY_SERVICES` alongside the topic mode. `--calls <file>` = the
> injector script (schema 1, shallow-validated — request bodies are the srv types' schemas, the
> injector validates those), exported as `RIG_REPLAY_CALLS`, SUPPRESSES verbatim (script XOR
> verbatim), copied + sha'd into the replay run (`.rig/replay-calls.yaml`, `replay.calls_sha`).
> Both env vars join RIG_OWNED_ENV + the pop loop. graph.py newly treats `…/_service_event`
> topics as plumbing (the service CHANNEL — replays as calls, never as topics; snapshotter
> unchanged, schema 1 already carries provides/requires). Rigging `replay:` grows
> `service_introspection` (strict); doctor WARNs per with-set service lacking it when calls are
> in play. NEW alignment layer (independent of services): WARN when a with-set name is absent
> from the source run's `stacks:`, and a per-instance CONFIG-DRIFT report vs the source's last
> sealed snapshot — drifted names recorded as `replay.config_drift` (the diff IS the
> experiment). Deployment logger config flips `record.services: all` + `record.actions: all`
> (record-time-or-never — rides the next bake). Per-service introspection adoption prompt:
> `~/ws/infra/service-introspection-adoption-prompt.md`.
> **v0.2.36 (2026-08-31) — run capture + reconstruct** (ROADMAP §17; plan
> `rig-reconstruct-plan.md` — the design settled across five discussion rounds, final shape the
> operator's): every opened run now carries the tree that ran. `_open_run` invokes a LEAN bake
> (`bake.capture_run` — the deploy bake's staging steps 1–3 factored into `_stage_tree`: vendored
> surfaces for ALL rows incl. disabled, all configs, resolved vehicle.yaml, bundled rig; SKIPS
> compose-only render/registry pinning/image bundling — fast, network-free) into
> `<run>/.rig/artifact.tar.gz`, stamps `capture: {sha256, rig_version}` (sha = INTEGRITY, dedup
> explicitly rejected — self-containment is the point), and best-effort pins image IDENTITY via
> local-daemon digests into `.rig/images.yaml` (bytes stay in the registry; arm64 runs still need
> an arm64 host or a platform rebuild). Fail-soft — capture never blocks a session; opt-out
> `run_capture: false` (vehicle.yaml or vehicle.local, LOCAL_KEYS). **`rig reconstruct <run-dir>
> [--into] [--config <digest12>]`** works with NO deployment handy: extract + sha verify +
> config-snapshot overlay (snapshots re-verified against their own content-address) + LOCALIZE
> (tree-local vehicle.local.yaml re-points data_dir) + prints the `rig replay` next step.
> **`rig run retrofit <run…>`** stamps pre-capture runs with the deploy artifact their manifests
> name (tag→var/artifacts resolution; mismatches refused; `retrofitted:` marker is LOAD-BEARING —
> retrofit tarballs are as-shipped, so reconstruct overlays the run's LAST ups: snapshot by
> default; native captures default to as-opened). Capture inside an extracted artifact keeps the
> bake parent-lineage chain. NEXT: the service-call replay arc (`rig-svc-replay-plan.md`) — its
> Phase 1 record-time flip (`record.services: all`) should ride the next bake.
> **v0.2.34 (2026-08-28) — replay doctor + sim-time adoption** (the replay arc's fast-follow,
> closing it): rigging grows `replay: {sim_time: true}` (strict parse; block-shaped for future
> replay capabilities like a per-sensor SOURCE declaration) — the launcher's PROMISE to wire
> `use_sim_time` from RIG_SIM_TIME. `doctor.replay_issues()` (called by replay preflight, dry-run
> included — never by plain doctor, which has no with-set): WARN per service under test lacking
> the declaration when sim time is on (the silent wall-clock-vs-bag-time failure class), OK when
> all declare, INFO on --wall-clock. Replay's clean-host guard DEMOTES to a WARN under --dry-run
> (a preview must not require a quiet host). rig-infra **v1.9.0**: the bag-logger adopted
> (bag_cmd `sim_time_env` fills `control.use_sim_time`'s default, explicit config wins both
> ways) + declares the promise — replay-run bags record on BAG time, the A/B pair aligns by
> timestamp; the player needs no declaration (it is the clock source). Service repos adopt via
> `~/ws/infra/service-sim-time-adoption-prompt.md` (novatel/sbg/camera pending, WARN-visible).
> **v0.2.33 (2026-08-28) — the replay verb (core)** (ROADMAP §2's replay half; plan
> `rig-replay-plan.md`, player contract `~/ws/infra/rig-replay-player-handoff.md` §1):
> `rig replay <run> <names…> [--label] [--wall-clock] [--force] [--dry-run]` opens a NEW
> provenance-linked run (`replay: {of, source, with}`; `rig runs` grows a REPLAY-OF column when
> one exists) and dispatches `up` over enabled-infra + the with-set + the deployment's
> `ros2-bag-player` row (service-name detected; declared `autonomy:`/`enabled: false`/order 999 —
> explicit names win in select; missing row = pointed error carrying the row to paste). Topic
> selection: PRIMARY from the source run's graph epochs — with-set observed subscribes minus
> observed publishes (the self-echo guard, eprinted) with plumbing filtered; FALLBACK namespace
> exclude regex + loud WARN (no epochs, or ANY named instance unobserved). Exports
> `RIG_REPLAY_SOURCE` (fleet-general by design — future per-sensor replay sources consume it),
> `RIG_REPLAY_TOPICS` XOR `RIG_REPLAY_EXCLUDE`, and `RIG_SIM_TIME=1` unless `--wall-clock` — all
> four joined RIG_OWNED_ENV + the fleet_env pop loop (leak-proof on every other verb). Guards:
> source ≠ the OPEN run; unsealed WARN; no bags = refuse; CLEAN-HOST (refuses while ANY manifest
> stack runs — recorders pin their run dir at start, survivors would write into the OLD run;
> fail-closed, --force overrides; this subsumes the planned sensor-overlap guard and is why
> new_run is then called force=True — one guard, not two docker calls). RELEASED after rig-infra
> **v1.8.0** landed (`d0553b3` — every handoff §5 unknown answered live: three selector modes
> exact, absent-topics tolerated, splits play as one, transient-local restores with a
> start_offset caveat, /clock 40 Hz scaling with -r, loop wrap README'd, ro mount enforced) and
> the integration smoke passed: dry-run through the real CLI (selector exact, player LAST,
> replay env on every launcher) + the real player launcher's `config` verb driven under rig's
> exact exports (play.sh renders `--clock --topics …`, compose shows restart:'no' + /replay ro).
> This deployment now carries the wiring: services.yaml routes ros2-bag-player, vehicle.yaml
> grew the `autonomy:` list with the bag_player row (enabled: false, order 999),
> config/autonomy/bag_player.yaml is the shipped example. NEXT: v0.2.34 — doctor layer +
> `replay: {sim_time: true}` rigging adoption by the autonomy/service launchers.
> **v0.2.32 (2026-08-27) — graph topology as a run artifact** (ROADMAP §15; plan
> `rig-graph-plan.md`, contract `~/ws/infra/rig-graph-capture-handoff.md`): rig-infra v1.7.0's
> graph-snapshotter sidecar (in ros2-bag-logger, profile-gated by the logger config's `graph:`
> block) records append-only change-deduped EPOCH files — per-node pubs/subs/service
> servers/clients with validity windows — into `<run>/graph/<name>/`; rig v0.2.32 ships the READER
> (`rig_cli/graph.py`, pure YAML — rig stays ROS-free): `rig graph [run] [--check]
> [--contract INSTANCE] [-o FILE]` derives union/instance-grouping at read time (no union at
> seal — one path for sealed/unsealed/crashed runs), plus the rigging `interface:` block
> (publishes/subscribes/provides/requires; relative = instance-ns, absolute = shared-bus) with
> WARN-only declared-vs-observed checks both directions; `--contract` prints the scaffold from
> observation, never auto-edits a rigging. Plumbing (rosout, parameter/type-description services)
> recorded raw, hidden from derived views. NEXT: the replay arc (`rig-replay-plan.md`, renumbered
> v0.2.33/34 + rig-infra v1.8.0) consumes these epochs as its topic selector.
> **v0.2.31 (2026-08-27) — docker log capture at seal** (ROADMAP §3c): `down --end-run` now saves
> `docker logs --timestamps` (stderr merged — one file reads like the terminal) from every container
> of the deployment's compose projects into the sealing run, `runs/<id>/.rig/logs/<sensor>/
> <container>.log` (under `.rig/` so a data kind named `logs` under `current/<kind>/` can't collide).
> Capture happens in cmd_down BEFORE the down verb dispatches — `compose down` REMOVES the
> containers, their stdout/stderr goes with them, so seal time is too late (standalone `end-run`,
> guarded to run only after teardown, therefore cannot capture). `docker ps -a` per compose project,
> so crashed containers' logs are kept too; a partial down retried later composes (per-file
> overwrite, each capture writes only what still exists). Manifest gains `docker_logs:`
> (`at`/`containers`) when anything was captured. Fail-SOFT like config snapshots — capture never
> wedges `down`; rig-only like the flagged forms (`run.sh down --end-run` routes through the bundled
> rig, so baked artifacts and `fleet down --end-run` get it with no extra plumbing).
> **v0.2.30 (2026-08-27) — the provenance pin-skew tiers**: `rig image audit` consumes the
> rig-infra ≥ v1.6.0 provenance convention (`/opt/fleet-msgs/provenance.yaml` schema v1:
> repo/ref/rev per built interface repo; frozen in `~/ws/infra/rig-msgs-provenance-handoff.md`
> §ADDENDUM) — each `msgs.source` pin is checked against what the declaring service's OWN
> image(s) recorded building. Tiers per contract §A4: file absent → WARN unadopted (names
> `provenance-record.sh`); declared repo missing from a present file → ERROR; ref mismatch →
> ERROR naming both sides; refs equal but service and overlay `rev` SHAs differ → ERROR ("same
> ref, different tree — rebuild the older side": a moved tag or a branch built twice, the drift
> only SHAs can see); `rev: unknown` (vendored) or malformed file (bad YAML/wrong
> version/duplicate normalized repos) → WARN, never ERROR. Repo join per §A3 normalization
> (scheme dropped, scp form rewritten, one `.git` dropped, host lowercased) so https/ssh
> spellings of one repo match. Overlay absent provenance = pre-provenance build WARN (§A2:
> v1.6.0+ overlays always write it, `source: []` when apt-only). This completes the msgs arc:
> prevention (v0.2.28 refusals) → stale detection (v0.2.29) → pin-skew detection (v0.2.30).
> **v0.2.29 (2026-08-27) — the stale-overlay audit** (`rig-msgs-plan.md` §Fast-follow): the overlay
> in the registry is whatever the LAST `rig build` baked — a `msgs:` declaration added or a pin
> bumped since then leaves `up` pulling the OLD fleet-ros-msgs under the SAME tag, and the new
> types silently vanish from bags. `rig image audit` now probes the resolved RIG_MSGS_IMAGE (even
> when no rendered compose pulls it — a BAG_LOGGER_IMAGE override still leaves it the deployment's
> overlay): baked `/opt/fleet-msgs/manifest.yaml` vs the CURRENT union — drift = ERROR naming what
> changed (comparison normalizes repo spellings per the provenance contract §A3 and sorts lists,
> so hand-authored manifests compare by content); each declared `apt` package installed via the
> shared `ros-<distro>-<'_'→'-'>` mapping — missing = ERROR. Absent/unparseable baked manifest or
> unpullable overlay = WARN, never ERROR. The file probe reads manifest + provenance in one docker
> run — the provenance half feeds v0.2.30's pin-skew tiers (contract frozen in
> `~/ws/infra/rig-msgs-provenance-handoff.md` ADDENDUM; rig-infra v1.6.0/`b1b5bea` ships the
> provider side: overlay always writes provenance, `provenance-record.sh` for services).
> **v0.2.28 (2026-08-27) — the msgs overlay** (`rig-msgs-plan.md`; ROADMAP §14; contract:
> `~/ws/infra/rig-msgs-image-handoff.md`, rig-infra `ed94cbc`): rosbag2 can't record a topic whose
> message package isn't in the recorder's image (logs "unknown type", keeps going — bags silently
> missing the fleet's custom types). Riggings now declare `msgs: {apt, source[repo/ref/packages]}`
> (top-level, strict, independent of build:/mirror:) and base providers declare
> `build.msgs_overlay: {command, image}` (trigger option (b) from the handoff). `rig build` unions
> the declarations (same repo at two refs = refusal naming the services, BEFORE anything builds),
> renders the union to a temp file → `RIG_MSGS_MANIFEST`, and runs the overlay right after stage 0
> (FROM `RIG_BASE_IMAGE`; an external images.base gets an overlay too; tag platform-composes
> through the provider's matrix). `fleet_env` exports `RIG_MSGS_IMAGE` exactly like
> `RIG_BASE_IMAGE` (rig-owned/set-or-popped/certify-unset) — rig-infra's logger compose already
> prefers it, so the logger upgraded the moment this shipped. Doctor: OK ref line, conflict
> ERRORs, and WARN on `msgs:` declarations with no overlay mechanism. Empty union = no overlay =
> bare base, by design. Rig-infra follow-ups landed the same day (**rig-infra v1.5.0**, `a64c7c5`:
> `msgs_overlay` declared on the router+logger riggings, the "rig does not export this var yet"
> caveats dropped, registry release auto-pinned zenoh-router/ros2-bag-logger/ros1-bag-logger at
> 1.5.0). Queued as the **v0.2.29 fast-follow** (specced in `rig-msgs-plan.md`): audit's
> stale-overlay check (baked manifest vs current union + declared apt vs dpkg); the
> source-pin-vs-service-image check first needs a provider-side provenance convention.
> **v0.2.27 (2026-08-26) — zsh eval route self-initializes compsys**: macOS ships no default
> ~/.zshrc, so a stock zsh has never run compinit — compdef doesn't exist, the eval'd completion
> script errored at startup and bound nothing. The emitted zsh script now runs
> `autoload -Uz compinit && compinit -i` iff compdef is absent; brew/deb's fpath file route still
> needs the user's own fpath+compinit (HOST_SETUP documents the caveat). Found live on the dev
> Mac minutes after v0.2.26.
> **v0.2.26 (2026-08-26) — TAB completion** (`rig-completion-plan.md`): a hidden `rig _complete`
> engine (intercepted before argparse; introspects the parser ⊕ `_GROUP_VERBS`, so grouped and
> flat spellings complete equally) + `rig completion bash|zsh` emitters. Menu teaches the
> CANONICAL grammar only (legacy flat spellings/aliases parse forever, never suggested); dynamic
> values raw-read vehicle.yaml/services.yaml/fleet.yaml/`~/.rig` index.jsons — instance names,
> pkg refs (kind-filtered for `overlay apply`; `overlay remove` completes the row's BOUND refs),
> registry names, `sensor:<id>`, artifacts, fleet rosters. Fail-soft absolutely (broken state
> completes to nothing, never stderr). bash protocol = COMP_LINE/COMP_POINT parsed in Python
> (colon/equals wordbreak trimming tested, not shell-scripted); zsh gets verb descriptions via
> `--describe`. deb ships both scripts; `setup --shell` writes an `eval "$(rig completion …)"`
> line even when rig is already on PATH. **Release tail: the brew formula needs
> `generate_completions_from_executable(bin/"rig", "completion", shells: [:bash, :zsh])` in the
> tap when bumping.** Deferred by plan: fish, `--platform` values, `@version` completion.
> **v0.2.25 (2026-08-24) — the phantom base race**: registry installs fetched a per-SERVICE clone of
> the collection repo, so zenoh-router + ros2-bag-logger — both declaring rig-infra's
> `../base/build.sh` — resolved it to two paths and every fresh install refused `rig build` as a
> "race" between identical builds. Three fixes: the src cache is keyed by (repo, rev) — services
> from one repo SHARE a checkout (legacy per-service dirs renamed in place, so offline machines
> never reclone); provider dedupe is by CONTENT — script name + git tree hash of the script's dir
> in clean checkouts (the contract: a base script's directory IS its whole build context;
> unprovable = path identity, toward refusing), so even rev-divergent pins dedupe while `base/` is
> untouched; and the refusal names the resolved scripts + revs ("align their source pins") instead
> of printing one command string twice and calling it "different".
> **v0.2.24 (2026-08-24) — rebasing alone doesn't stop skew** (camera-service consumer finding):
> a consumer that plain-`apt-get install`s a package the base already carries silently upgrades it
> (base built earlier, ROS apt repo moved) — docs now mandate `--no-upgrade` for consumer extras;
> audit's skew ERROR is base-aware (diagnoses the reinstall + names the fix when a skewed ref IS
> the resolved base) and the cross-image check widened past ros-*: non-ROS divergence across ROS
> images is ONE summarized WARN (the libtiff6 case — real ABI hazards were being certified as
> "versions agree"), never an error, exit code untouched.
> **v0.2.23 (2026-08-22) — the zenoh guardrail goes both ways**: doctor warns on an ENABLED zenoh
> router under a non-zenoh `ros.rmw`. Load-bearing since v0.2.22 — the router runs `rmw_zenohd` out
> of a base built for the DECLARED rmw, so on a DDS fleet that image carries no zenoh at all: it
> builds clean and dies on `up`. Now said at preflight.
> **v0.2.22 (2026-08-22) — base-provider agreement + RIG_ROS_RMW** (ROADMAP §13): rig-infra's
> adoption of the v0.2.21 contract surfaced two order-dependence holes — providers of one base
> disagreeing on `build.platforms` (composed tag followed descriptor order) or on the build script
> (two `[base]` builds racing for one tag) — both now refused rather than guessed. `ros.rmw` reaches
> build commands as rig-owned `RIG_ROS_RMW`, giving audit's rmw check a prevention counterpart.
> **v0.2.21 (2026-08-21) — one base image per deployment** (ROADMAP §13): `RIG_BASE_IMAGE` from
> vehicle.yaml `images.base` or a `provides: base` rigging staged FIRST (conflicting providers =
> ERROR), `rig image audit` (one ROS distro, the declared rmw installed, shared ros-* versions
> agree), `rig build --no-cache`. Plus a full test-suite audit (6 tranches): 384 → 469 tests, each
> new test mutation-checked, the suite hermetic under a poisoned host environment, and two real
> bugs fixed on the way (same-basename bind collapse in bake; `RIG_TARGET_PLATFORM` leaking into
> builds from a stale shell export).
> **v0.2.14–0.2.20 (2026-08-20/21) — platform targeting, decommission, suite closure, the vehicle
> kind, stale pins as snapshots, marker identity by default** (ROADMAP §7–§12; plan docs
> `rig-platform-plan.md` + `rig-vehicle-kind-plan.md`, untracked):
> - **v0.2.14 platform**: vehicle.yaml `platform:` (a HOST fact; `/etc/rig` may carry it,
>   `rig provision --platform`) → `RIG_TARGET_PLATFORM` + each service's declared
>   `platform.override_env`; services with a `build.platforms` matrix pull `<image>:<tag>-<platform>`
>   (`images.tag` = VERSION only; the platform-valued tag is deprecated-but-working); build passes the
>   composed tag; certify gains the `platform` check; doctor validates platform-vs-matrix.
> - **v0.2.15 `rig cleanup`**: decommission (images + volumes off the host, never containers/data;
>   `cleanup.sh` in artifacts). **v0.2.16 suite closure**: bare service instances → `services:`
>   members; validate enforces overlay coverage.
> - **v0.2.17 kind `vehicle`**: a suite's instance PLAN (template vehicle.yaml; rows drive the install
>   — custom names/order/enabled/tiers, per-row bindings, N instances per profile; identity markers
>   enforced, fleet defaults literal, row refs unversioned; captured only with its suite via
>   `promote --all --suite S --vehicle V`, installed only through it into an EMPTY tree).
>   **v0.2.18**: hand-authored instances captured as adopted PROFILES, gated on `--adopt` (consent is
>   a flag, never a prompt; without it loud skip). **v0.2.19**: stale exact pins are SNAPSHOTS —
>   validate warns, install serves the pin from git history, a service release never blocks
>   suites/profiles that pin it; `pkg outdated` owns currency. **v0.2.20**: `rig init` scaffolds
>   identity MARKERS by default (`--vehicle-id N` pins a single-vehicle literal).
> **The QoL & registry-currency layer SHIPPED** (v0.2.5–0.2.9, plan doc `rig-qol-plan.md`,
> untracked by request; CHEATSHEET §1.5 "the daily loop", RUNBOOK "registry maintainer loop"):
> - **v0.2.5 discovery & inventory**: no-arg `pkg search` = the catalog (+`--kind`/`--registry`);
>   ONE add grammar under both spellings (`pkg add` takes paths/workspace names; dir-AND-registry
>   ambiguity = hard error, `./`/`@ver` escape); `pkg list` = the FULL inventory (path-added +
>   vendored services as local/unpublished rows — the promotion worklist).
> - **v0.2.6 currency**: `pkg outdated` (drift report across all four kinds, FIX column names
>   repin/rebase, exit 1 on drift, `--quiet`, `--registry NAME|DIR`); `registry sync` prints a
>   package-level delta digest on ff-pulls; ONE namespace resolver
>   (`registries.resolve_namespace/current_version_of`).
> - **v0.2.7 `pkg repin`**: advance declared dependency PINS registry-side (profile requires —
>   caret keeps its caret; overlay authored_against re-stamp, fresh-stamps pre-v0.1.59 packages,
>   warn-only vanished-key check via history; suites refresh EVERY member — (v0.2.19: stale pins are legal snapshots; validate warns, install serves them from git history; pre-0.2.19 the registry law pinned
>   in-registry members at head); payloads stay rebase's job; `--dry-run`.
> - **v0.2.8 `pkg save` + the publish tail**: save = update-in-place porcelain (top-of-stack:
>   bound overlay first — delta recomputed against the pre-overlay base, never patch-composed —
>   else pinned profile via the adopt flow; routed services save their code pointer with a
>   "code only" note); `registry pending|push|discard` (promote/* only, system git, `--pr` =
>   PR creation via gh/glab, discard re-anchors the cwd deployment) and `pkg yank <ref> --from`
>   (previous restored from git history / first publish removed) — both run save's inverse:
>   the delta comes back as LOCAL edits, render byte-identical either direction.
> - **v0.2.9 polish**: `pkg info --versions` (git-history enumeration — @old was installable,
>   now discoverable), `pkg upgrade --dry-run` (the REAL sweep, rolled back — full-fidelity
>   preview), docs sweep.
> **`promote --kind service` SHIPPED** (v0.2.4): publish a routed dev checkout's CODE POINTER
> (origin URL + HEAD; `source.path` derived for collection repos) — the dev-loop counterpart of
> the repo-side registry-release CI job. Guards: clean tree, HEAD on a remote-tracking ref,
> vendored routes refused; `--version X.Y.Z` (service-kind only) or `--bump`; carry-forward of
> hand-added manifest fields (platforms etc.). Scaffold CONTRIBUTING template caught up to
> schema 2 (tuple identity, placement law, reserved names, submodule note).
> **Submodule-carrying services** (v0.2.3): `_fetch_source` now runs `git submodule update
> --init --recursive` on pinned checkouts when `.gitmodules` exists (build-time source only —
> launch surfaces stay submodule-free by design); the superproject commit pins submodule revs,
> so exact-pin holds transitively. Runs on cache reuse too (heals pre-fix caches); loud error
> when submodule URLs are unreachable.
> **Pins-only suite capture** (v0.2.2): `promote --all --suite X` on an all-clean deployment
> emits the suite alone (pinned profiles + existing bindings) instead of exiting "nothing
> dirty"; a deployment with nothing pinned/bound still refuses (EMPTY suite guard).
> **`--adopt` implies `--kind profile`** (v0.2.1): bare `promote <instance> --adopt` no longer
> errors on instances with a pinned base (service-example anchored or profile-pinned) — the flag
> is profile-only, so it IS the kind choice; a dirty pinned instance fork-adopts with the short
> name defaulted from provenance. Explicit `--kind overlay --adopt` still refuses.
> **Profile identity = (service, short) tuple — registry schema 2 SHIPPED** (v0.2.0, CLEAN BREAK,
> no back-compat by user decision — all deployments recreated): a profile's key is
> `service:short` everywhere (refs `[registry/]camera-service:siyi-zr30[@ver]`, index keys, lock
> rows, suite members, based_on), projecting to `profiles/<service>/<short>/` on disk — the
> filesystem enforces tuple uniqueness, so same-short profiles for different services coexist
> (`ouster:generic` + `sbg:generic`). The path is a PROJECTION of the manifest: `name:` holds the
> short half, `requires.service` names the parent dir (placement validated; foreign-service
> profiles use the unqualified name in the path with the qualified pin in requires — validated
> format-only cross-registry, hard at install, lock records the peer registry commit as before).
> Promote takes `--name <short>` (validated: no `/ : @` — also fixes an unguarded nested-dir
> write bug), derives the service half from the instance; rebase takes the compound key. The
> v0.1.69 `<service>:<profile>` porcelain became the ref grammar itself (versioned + qualified
> colon refs now legal); `sensor:`/`project:` prefixes stay safe via the reserved-service-name
> rule. Schema-1 registries are REFUSED with a migration pointer (degrade-not-brick at client:
> skipped with a warning). Pre-move git history of migrated profiles is unreachable by design
> (clean break). rig-registry-public migrated locally in the same session (schema: 2, profiles
> nested, schemas/ regenerated) — PUSH ORDER: rig v0.2.0 release first, then the registry.
> **`<service>:<profile>` porcelain SHIPPED** (v0.1.69, CHEATSHEET §1.5): profiles addressable by
> the service they drive — `rig add ouster:generic` installs the profile NAMED generic whose
> `requires.service` is ouster (unqualified match; exact name ⇒ at most one hit per registry,
> priority order decides across them), `rig pkg search ouster:` lists every profile for a service
> (`ouster:gen*` globs), and free-text search gained the symmetric requires axis (profiles used to
> be invisible to `pkg search ouster` unless the name or a match id contained it — overlays already
> had their by-target axis). Derived entirely from `requires.service`, so nothing new is authored
> and pre-existing profiles are discoverable retroactively; versions/qualifiers are refused with a
> pointer at the explicit ref form. `sensor:` stays the hardware-id porcelain; service names
> `sensor`/`project` are now validation-reserved (they are porcelain prefixes).
> **fleet.yaml = the fleet-vars tier SHIPPED** (v0.1.68, CHEATSHEET §1.6): the deployment-root
> fleet.yaml (pushed by `fleet up`) is now a vars SOURCE — precedence shell > vehicle.local >
> /etc/rig > **fleet.yaml** > vehicle.yaml. `{{fleet_ids}}` is DERIVED from the roster (no more
> dual maintenance), `{{gcs_ip}}`/`{{fleet_mode}}` come from its keys, and its `vars:` section
> carries fleet policy (peer_endpoint: field IPs vs SIL ports = one file). The pushed file
> persists, so mid-test reboots render CURRENT fleet values standalone (latent DDIL gap
> closed); run snapshots already capture it, so per-run fleet provenance is complete.
> **Profile lineage SHIPPED** (v0.1.67, the three-tier workflow: public base → internal org
> profile → project overlays): fork promotes stamp `based_on: parent@ver`; `rig pkg rebase
> <fork> --to <reg>` three-ways the fork onto the parent's current version (old parent payload
> from registry git history, conflicts keep yours loudly, requires adopted + re-qualified);
> `promote --kind profile --adopt` closes the profile round-trip (instance re-pins to the fork,
> working+pin reset, overlays unbound — render identical; hand-authored instances GAIN
> provenance); `pkg list` gained a ROLE column (active vs dependency-of); `pkg info` shows
> lineage + a rebase hint; consumers follow rebases with plain `pkg upgrade`.
> **`rig fleet` verb group SHIPPED** (v0.1.66, CHEATSHEET §1.6 + ROADMAP §4):
> list/status/sync/up/down — the GCS-side ssh loop automated, never a control plane. New
> `rig status --format json` machine contract; correlated run labels (`fleet up --run X`);
> sealed-run harvest into `fleet-runs/<label>/<vehicle>/<run-id>`; roster pushed at up and
> captured by every run snapshot. SIL: local rows = simulated machines
> (`<data_root>/.identity/` via RIG_VEHICLE_LOCAL), shared-run-dir VIEW (symlinks; sync
> materializes the same tree from real vehicles), docker network create/rm +
> RIG_NETWORK/RIG_VEHICLE_IP env contract. First ssh/scp test shims.
> **`{{map}}` + fleet peers SHIPPED** (v0.1.65, CHEATSHEET §1.6): `{{map <list_var>
> <template_var>}}` (whole-scalar, renders a LIST; the template being a VAR makes field vs SIL a
> tiering swap — `tcp/10.160.1.{}:7447` vs `RIG_VAR_peer_endpoint=tcp/127.0.0.1:744{}`) + the
> derived built-in `fleet_peer_ids` (`fleet_ids` minus THIS vehicle_id, string-normalized) —
> zenoh peer endpoints from one fleet artifact, each vehicle excluding itself. MAP-aware fleet
> detection (a map-only deployment still bakes FLEET); map forms hard-error outside configs.
> `rig init` now scaffolds the vars/env convention (gcs_ip worked example) and gitignores
> vehicle.local.yaml + fleet.yaml; the GCS-side fleet.yaml roster is documented (the `rig fleet`
> verb group is a ROADMAP §4 item with settled invariants).
> **pkg UX batch SHIPPED** (v0.1.64): `pkg info` parses `@version`, prints `authored_against`
> and the local install state; `pkg list` marks dirty instances (`*`) next to the upgrade
> column; `config diff` shows the pin + "X.Y.Z available" on both dirty and clean lines;
> free-text `pkg search` covers project tags and overlay targets, prints a header, exits 1 on
> no matches; `overlay list` is a status view (newer-version / masked-keys / missing-payload);
> `pkg lock` reports to stdout and verifies bound overlay payload copies; one `parse_ref`
> helper (rig_cli/refs.py) replaced ~15 hand-rolled ref splits.
> **Git history = the registry version archive SHIPPED** (v0.1.63, ROADMAP §5): git-backed
> registries serve PAST versions read-only from the full-clone cache (`pkg add ns/name@old`,
> `git log`/`git show`, no checkout/tags), and `--locked` re-resolves packages at the locked
> registry commit — reproduction actually reproduces after the registry moves, while the lock's
> hashes still gate (rewritten history fails loudly). Capability-detected: non-git local-dir
> registries keep the exact old behavior.
> **pkg correctness batch SHIPPED** (v0.1.62): `pkg upgrade` now covers bound overlays (rebound in
> place, order kept) and keeps the lock's binding record; upgrade + single-package install are
> all-or-nothing (content-level snapshot/rollback); installing over a different service pin is an
> ERROR pointing at `pkg upgrade` (no more silent shared-service moves / duplicate lock rows);
> overlay hygiene — pin-less instances get no lock anchor (and `pkg lock` self-heals legacy ones),
> re-applying a bound overlay at a new version REBINDS in place, ambiguous remove/reorder refuse,
> pin-less `--clear-local` refuses before mutating, and apply warns on `authored_against` drift
> (the v0.1.59 stamp's first consumer); `--locked` verifies `source.rev` (a rewritten rev under
> the same version now fails); `registry sync` warns on a stale committed index.json; `pkg remove`
> unlinks the instance's stale `var/rendered/` file.
> **Promote update-flow SHIPPED** (v0.1.61): re-promotes carry the existing manifest forward
> (provides/match/overrides_schema survive a bump; authored_against always re-stamped), the profile
> name defaults from the row's provenance, bare promote infers `--kind profile` for hand-authored
> instances (overlay impossible), `--bump` is implied when provenance proves the target IS the
> pinned package (name collisions still refuse), registry-side refs are requalified
> alias→namespace, rollback restores (never deletes) pre-existing packages.
> **Run config snapshots SHIPPED** (v0.1.60, ROADMAP §3c "Config snapshots"): every `rig up` captures
> the effective config (vehicle.yaml + lock + resolved vars + rendered instance configs) into the open
> run at `runs/<id>/.rig/config/<digest12>/` (content-addressed, dedup'd) + an `ups:` event log in the
> run manifest; sealing dirty-checks (flags `config_dirty_at_seal:`, never copies) gated on a
> per-deployment-instance id (`var/deployment-id`) so a stale run rotated away by a freshly untarred
> artifact seals clean. Fail-soft; rig-path only (compose-only up.sh doesn't snapshot — resolved
> artifacts are tag-determined, fleet artifacts already route through bundled rig).
> **The package-registry layer is IMPLEMENTED** (v0.1.35–v0.1.45; plan doc `rig-registry-plan.md`,
> untracked by request; design summary in DESIGN.md): registry model + `registry
> init|validate|index`, live seed registry
> **https://github.com/christomaszewski/rig-registry-public**, `~/.rig` client
> (`setup`/`add`/`sync`, ordered priority, degrade-not-fail), CLI noun taxonomy with permanent
> aliases, one extended `rig.lock`, `pkg add` (install = alias; + `rig add` porcelain: path | name | registry
> ref | `sensor:<id>`) with vendored-at-pin self-contained deployments, the working-copy pipeline
> (`config/.pins/` anchors, `config diff` attribution, `pkg upgrade` three-way), ordered overlay
> bindings (local beats overlays), `pkg promote` (overlay/profile/suite; write+validate, git
> publish stays manual) and atomic suite install with rollback. E2E-verified live: fresh
> `RIG_HOME` → setup → sync → `add public/zenoh-router` + `add sensor:zr30` → doctor 0 errors.
> **M7 distribution SHIPPED** (v0.1.46): release automation on tag (tests → wheel/sdist → arch=all
> deb → GitHub Release; release v0.1.46 live with all three assets), Homebrew tap
> **christomaszewski/homebrew-rig** (verified: `brew install christomaszewski/rig/rig-cli`; formula renamed rig-cli — core's `rig` shadows bare names), tap
> auto-bump wired behind a `TAP_PUSH_TOKEN` secret (unset = bump by hand).
> **Vehicle-local vars + fleet artifacts SHIPPED** (v0.1.47–48, CHEATSHEET §1.6): `{{var}}`
> interpolation (render-time configs + load-time manifest markers, self-marker = mandatory
> per-vehicle), sources shell > vehicle.local.yaml > /etc/rig/vehicle.local.yaml > vehicle.yaml,
> `env:` passthrough on fleet_env, flagless fleet bake (templates in ⇒ templates out, bake blind
> to local sources), `rig provision` (+ artifact provision.sh shim, --force re-identification
> gate). Deferred: `Sensor`→`Instance` dataclass rename (cosmetic, large mechanical diff). Tool at `/Users/ckt/ws/bringup`; run-from-source
> `./rig <verb>`.
> **Remote: https://github.com/christomaszewski/rig (public)** — Actions runs the test suite on push/PR.
> camera-service has a `rig certify` CI gate (launcher-contract) via PR #36 (+ the cam-up verbatim-pull-tag
> fix); the walkthrough's camera-service checkout sits on that PR branch until it merges. dashboard has NO
> GitHub remote (origin = local /Users/ckt/ws/dashboard) — no CI gate possible there yet.

## Historical deployment observation — 2026-06-09

**The full 4-stack deployment was UP on the Orin** (2026-06-09): all 9 containers healthy, dashboard serving,
USB camera streaming + recording, zenoh mesh connected. The cross-repo work that was open here is **done and
landed** (camera-service #25–#33, dashboard image/tag/caddy fixes). What's left: physical-world verification
(RTSP source was powered off; webrtc video in a real browser) and the small follow-ups listed below.

**The live test:**
- **Dev box:** this Mac. Local registry at **`192.168.8.149:5000`** (compose-managed container
  `docker-registry-registry-1`; Docker Desktop trusts it via `insecure-registries`). Workspace
  `/Users/ckt/ws/rig-walkthrough/` (siblings: `rig/`, `camera-service/`, `dashboard/`, `test-vehicle/` = the
  deployment).
- **Vehicle (Orin):** ssh host `orin` (10.160.1.21, user `uxv`). `vehicle: orin-test-vehicle`,
  `vehicle_id: 1`, `rmw_zenoh_cpp`, `images.tag: jp7`, `images.registry: 192.168.8.149:5000`,
  `data_dir: /home/uxv/logs`. Artifact `test1` extracted + **running** at `~/ws/test1` (brought up via
  `./run.sh up`, compose-only form).
- **Stacks (4):** infra `zenoh-router` (order 0) + `dashboard` (order 5); sensors `cam_usb` + `cam_rtsp`
  (camera-service). Configs enable **both bridges** per camera (ros2-bridge + webrtc-bridge w/ NVENC H.264,
  signalling ports 8446/8445), recording on (`/data/recordings` → RIG_DATA_DIR), USB at 1080p MJPEG
  (stable `/dev/v4l/by-id/...NexiGo...` path), RTSP at 4K (ZR30 at `rtsp://10.160.1.80:8554/main.264`).
- **Verified up (2026-06-09):** all 4 stacks / 9 containers, compose projects `<name>-vehicle-1`; dashboard
  HTTP 200 on :8080, ws :10000, webrtc signalling :8445/:8446 listening; cam_usb 30fps no drops, recordings
  growing on the host; router + dashboard-zenoh sidecar connected. cam_rtsp healthy in its designed
  reconnect loop — the physical camera was **powered off** during the deploy; it self-recovers when on.

## What rig is (one paragraph)

A vehicle-level orchestrator — "a loop + a manifest" that delegates bring-up to each service's own
`<service>-up` launcher. One-way dependency (a service never imports rig; rig learns it via `rigging.yaml` +
the launcher CLI). rig owns the cross-cutting concerns: name-uniqueness, ordering, fleet env, status,
deployment artifacts. See `DESIGN.md`.

## The fleet env rig injects into every launcher (the contract)

The complete, current variable list is in the [service contract](SERVICE_CONTRACT.md#7-environment);
the summary below predates the session, pin and state variables.

`ROS_DOMAIN_ID`, `RMW_IMPLEMENTATION`, `VEHICLE_ID`, `RIG_IMAGE_REGISTRY`, `RIG_IMAGE_TAG` (a VERSION,
e.g. `v1.3.0` — composed per-service to `<tag>-<platform>` for build-matrix services, v0.2.14),
`RIG_BASE_IMAGE` (the deployment's ONE base image, v0.2.21 — vehicle.yaml `images.base`, or composed
from a `provides: base` service like fleet-ros; a compose may RUN it directly),
`RIG_TARGET_PLATFORM` (the host's declared hw/OS target from vehicle.yaml `platform:`, e.g. `jp7`;
also mirrored into each service's declared `platform.override_env`, e.g. `CAM_PLATFORM`),
`RIG_DATA_DIR` (recordings/logs host dir), and per-call `COMPOSE_PROJECT_NAME=<name>-vehicle-<vehicle_id>`.
A launcher's compose opts into each (`${RIG_IMAGE_REGISTRY:+…}`, `:${RIG_IMAGE_TAG:-latest}`,
`${RIG_DATA_DIR}/…`), and a launcher honors `COMPOSE_PROJECT_NAME` by **not** passing `-p`.

## rig capabilities (all built/tested — bullets carry their own version tags)

- Lifecycle `up/down(--purge)/cleanup/status/logs/config/doctor` (`cleanup` = decommission: images +
  volumes off the host, v0.2.15); tiered ordering (infra → sensors → autonomy;
  down reversed, so autonomy stops FIRST); tier-aware output ("2 sensors + 2 infra + 1 autonomy").
- `vehicle.yaml`: `vehicle`/`vehicle_id` (→ ROS domain + `VEHICLE_ID`; per-host MARKERS by default
  since v0.2.20 — `rig init --vehicle-id N` pins literals), `ros{rmw,distro}`, `images{registry,tag}`,
  `platform` (→ `RIG_TARGET_PLATFORM`, v0.2.14), `data_dir`, `infra:`, `sensors:`, `autonomy:`.
  Config overrides + nameless profiles (deep-merge).
- `doctor`: one-distro check, launcher-present, host-port clash (enabled-aware `plugins[name=x,enabled=true].params.port`
  selector), **non-ROS-safe name warning** (hyphens → invalid ROS namespace; sensor + autonomy tiers),
  zenoh-router guardrail (SYMMETRIC since v0.2.23 — zenoh rmw with no router, and an enabled
  router under a non-zenoh rmw), autonomy-with-no-enabled-sensors warning ("a brain with no eyes").
- `rig build [-j N] [--registry] [--tag]`: per-unique-service **build** (`rigging.yaml build:`) + **mirror**
  (`mirror:`, via `docker pull/tag/push` so a plain-HTTP registry works). Concurrent with `-j`.
  v0.2.21: **base staging** — a `provides: base` rigging (fleet-ros) builds FIRST (dedup'd across
  riggings sharing one script) and rides into every other build as `RIG_BASE_IMAGE` (`images.base` /
  `--base-image` overrides; conflicting providers = ERROR); **`--no-cache`** exports
  `RIG_BUILD_NO_CACHE=1` (scripts opt in: `docker build ${RIG_BUILD_NO_CACHE:+--no-cache}`), and
  **`RIG_ROS_RMW`** (v0.2.22 — vehicle.yaml `ros.rmw`, so a base build installs the rmw the audit
  then checks for). Providers of one base must agree on image name, build.platforms, and build
  script; disagreement is an error, never an order-dependent guess (v0.2.22). Script agreement is
  judged by CONTENT since v0.2.25 (name + git tree of the script's dir in clean checkouts): two
  pinned checkouts of identical base context are ONE build, and the src cache is (repo, rev)-keyed
  so one collection repo is one clone.
- `rig image audit` (v0.2.21): inspect every image the enabled stacks resolve to (rendered composes →
  `docker run --entrypoint /bin/sh` + dpkg): one ROS distro (= `ros.distro`), the declared rmw package
  installed, and shared ros-* package versions AGREE across images — catches the
  two-images-two-rmw_zenoh_cpp-builds failure before the vehicle does. Run after `rig build`/`pull`.
- `rig vendor` (copy launch surface, files **and dirs**), `rig bake [--registry] --tag` / `rig unbake`:
  tagged artifact = resolved configs + complete vehicle.yaml + vendored surfaces + rig + a **compose-only**
  form (build-stripped, registry-pinned, runs on just Docker). Built images digest-pinned; **mirrored
  images kept as registry tags** (multi-arch digests are fragile). `run.sh` prefers the compose-only form.
- `rig init` + cwd deployment detection (tool and deployment can be separate dirs).
- Shared infra services: moved to **rig-infra** (https://github.com/christomaszewski/rig-infra) —
  zenoh-router / ros2-bag-logger / ros1-bag-logger + the `fleet-ros` base image; rig's `templates/` is a
  deprecation stub for one version (v0.1.28).
- `rig pull` + baked `pull.sh` (v0.1.19): pre-pull every stack's images with NO container changes — prime
  the vehicle's cache while the registry is reachable, then run offline; safe against a live deployment.
- v0.1.34: **`--tier infra|sensor|autonomy` on `add` and `rigify`** — `add --tier` overrides the
  service's DECLARED tier for one deployment (section placement + the enabled-vs-menu behavior follow;
  a note nudges toward declaring it in the repo's rigging.yaml when it's yours — the vehicle.yaml
  SECTION is the runtime authority, the descriptor tier only routes the automation); `rigify --tier`
  emits an uncommented `tier:` declaration in the generated rigging.yaml instead of the commented hint.
- v0.1.33: **`rig fetch`** — unblocks the HAND-AUTHORED workflow (init → write vehicle.yaml +
  services.yaml yourself → fetch). Reads vehicle.yaml RAW (the deployment is unloadable until configs
  exist — that's the point): every row whose `config:` is missing gets the routed service's first
  example copied TO THAT PATH as a nameless profile (row stamps the name; a surviving example name that
  differs WARNs with both names); routed-but-unreferenced services get material into
  config/{infra,sensors,autonomy}/ with a suggested row ECHOED, never written. Never edits manifests,
  never overwrites, per-route failures reported not fatal, ends by saying whether the manifest now
  loads. (`pull` fetches images; `fetch` fetches configs.) Verb taxonomy complete: rigify makes a repo
  compatible → certify grades it → init/add/fetch wire deployments → doctor grades the vehicle.
- v0.1.32: **`rig rigify <dir> [--service NAME]`** — retrofit rig-compatibility onto EXISTING software
  (`rig_cli/rigify.py`; deployment-independent like `certify --repo`). Generates only-if-absent, never
  overwrites: rigging.yaml (tier/ros_distro/build/mirror/host_ports/external_volumes as COMMENTED
  hints), a contract-correct `<svc>-up` launcher (COMPOSE_PROJECT_NAME honored, name-from-config,
  stderr discipline), `config/<svc>.example.yaml`, and a compose skeleton only when none exists. A
  bounded read-only analysis seeds real values: found composes are `-f`-pre-wired into the launcher +
  launch_surface, their host ports / external volumes / literal images / build sections become the
  hints, ROS launch files seed the command suggestion, entry scripts are called out. Acceptance
  (tested, incl. against real `docker compose config`): a rigified bare dir passes `rig certify` with
  ZERO hand edits. The onboarding arc is now rigify → certify --repo → add.
- v0.1.31: **`rig add <name|path>`** — wire one more service into an EXISTING deployment (init's
  accelerators are init-time only). Same resolution as `--infra` (path, or bare-name one-level
  workspace scan), same asymmetry (infra = ENABLED row, zenoh-router pinned order 0; sensor/autonomy =
  commented menu row + nameless-profile config copy). The ONE place rig edits operator-owned files —
  guarded: parse-first duplicate refusal, line-append only into generated block shapes, re-parse +
  manifest reload after writing with restore-on-failure, and a paste-ready snippet fallback for
  hand-authored flow-style files (never a mangled manifest).
- v0.1.30: `--infra` + `--discover` over one workspace no longer prints "duplicate service" for the dirs
  --infra just wired (same-path rediscovery = the designed overlap, quiet skip); the warning is reserved
  for two DIFFERENT dirs claiming one service key, and now names both paths.
- v0.1.29: **`ros.distro` → `ROS_DISTRO` at build time** — `rig build` exports vehicle.yaml's
  `ros.distro` into every `build:` command's env (shown in the build/dry-run lines), so rig-infra's
  fleet-ros bakes the fleet's distro without the operator remembering an env var. The
  vehicle-vs-services distro disagreement in doctor is upgraded WARN → **ERROR** (ros.distro is now
  load-bearing: a mismatch means the next build bakes images the services don't target), and
  `rig build` prints an inline WARNING per mismatched service at the moment it bakes.
- v0.1.28: **infra spin-out** (ROADMAP §3e) — the bundled templates moved to the sibling **rig-infra**
  repo with an added `base/` **fleet-ros image** (`ros:<distro>-ros-base` + rmw-zenoh-cpp +
  rosbag2+mcap; `base/build.sh` follows the rig build contract). Opinionated defaults: router =
  `fleet-ros:${RIG_IMAGE_TAG}` running `rmw_zenohd` (rmw-family version-match by construction), ros2
  bag logger = `fleet-ros` (decoupled from ros2-bridge; ~1 GB on camera-less vehicles); both declare
  `build: {command: ../base/build.sh, images: [fleet-ros]}` so certify enforces build/pull agreement.
  rig side: `init --infra` takes a path or a bare name resolved by a one-level workspace scan
  (ambiguity errors; bundled fallback warns DEPRECATED); `--discover` descends one level into
  collection repos (skips `var/`/hidden); `templates/` is a stub for THIS version only (README pointer;
  after deletion, old services.yaml paths fail with a rig-infra pointer via load_descriptor); rig CI
  dropped the live-template certify steps (rig-infra CI certifies 3/3 + the router_config path).
- v0.1.27: **`autonomy:` tier** (ROADMAP §3d) — third manifest tier for graph CONSUMERS (planners, SLAM,
  perception). Hard ordering partition infra=0 → sensors=1 → autonomy=2 regardless of per-entry `order`;
  `down` reverses, so the decider dies before its eyes. `rigging.yaml` accepts `tier: autonomy`;
  `init` scaffolds `config/autonomy/` and `--discover` routes autonomy repos to an `autonomy:` menu
  section (MENU only, never auto-enabled — no `--autonomy` wiring flag by design: autonomy arrives from
  real repos). Baked vehicle.yaml preserves all three tiers; compose-only up.sh/down.sh hold the
  partition. Ordering stays a courtesy — consumers must retry; tier gating (`up --wait-healthy`) is the
  future health-verb payoff this structure attaches to.
- v0.1.26: baked `pull.sh`/`up.sh` **alias digest-pinned images back to their tags** (`docker tag <@sha>
  <:tag>`, best-effort) — a digest pull doesn't create the tag name, so the launcher path (tag refs:
  `up --run`, field `./rig up`) used to re-pull online and FAIL offline on a digest-primed cache.
  Registry mode only (bundle mode keeps tags throughout).
- v0.1.25: **run directories** (ROADMAP §3c) — one session, one folder under `data_dir/runs/`, `current`
  symlink (RELATIVE target, resolvable in-container), provenance manifest (`ended:` ⇔ sealed ⇔ safe to
  sync). Verbs: `new-run [label]` / `end-run [--force]` / `runs` / `up --run L` / `down --end-run`; run
  header in `status`. `up` ensures (`_auto` safety net), never rotates; rotation/seal refuse while this
  manifest's stacks run (writers pin their run at process start). bake emits sh parity
  (new-run/end-run/runs.sh, up.sh ensure-guard, status header); bag-logger templates adopted
  (`current/bags/<name>`, flat fallback). camera-service adoption = pending cross-repo PR (recordings →
  `current/recordings/<name>`). Validated live end-to-end incl. the running-stack guard refusal.
- v0.1.24: **`rig init` accelerators** — the target dirname seeds `vehicle:`; `--vehicle-id N`;
  `--infra <template>` (repeatable) fully wires a bundled template (config + catalog + ENABLED entry,
  router pinned order 0); `--discover [DIR]` scans a workspace for repos with a `rigging.yaml` and
  populates services.yaml (routing name from the DESCRIPTOR — catches `sbg_driver`→`sbg`) + copies
  examples as **nameless profiles** (top-level `name:` commented; the manifest entry stamps it) + writes
  a commented-out vehicle.yaml MENU (never auto-enabled: repo presence ≠ hardware presence). New optional
  rigging.yaml fields: `tier: infra|sensor`, `examples: [...]` (also the default `--config` for
  `certify --repo`). Acceptance (tested): `init --infra ...` → `rig doctor` green with zero edits;
  uncomment a menu line → still green.
- v0.1.22: **bag-logger templates** (`templates/ros2-bag-logger/`, `templates/ros1-bag-logger/`) — shared
  infra services that record the ROS telemetry graph to `${RIG_DATA_DIR}/bags/<name>`. Config schema:
  `record.mode: all|allow|exclude` (+ `exclude_images`, default true — the cameras' raw `image_raw` is huge
  over ROS and already recorded compressed at source), `output` storage/compression/split. A testable
  `tools/bag_cmd.py` maps config → `ros2 bag record`/`rosbag record` argv, rendered to `var/run/<name>/
  record.sh` (bake-captured, restart-safe via runtime stamp). Default image reuses a driver image (has
  rmw_zenoh + rosbag2). Both certified in CI. ROS1 is for ROS-1 fleets (needs a roscore; rig's fleet env is
  ROS2-shaped) — **structurally complete but unrun against a live ROS1 master.** `services:` (service-call
  recording) is a documented FUTURE knob, ignored for now. Place in `infra:` at order ~1 (just after the
  router) so it records from startup. NOT YET run live on the Orin (would add a 5th stack; gated on the
  registry re-point).
- v0.1.21: `rig bake --bundle-images` — docker-saves the image set INTO the artifact (tag refs + artifact
  sha256 as integrity; digests recorded as audit metadata; `up.sh` self-loads when refs are missing,
  `run.sh load` forces it). Plus **parent provenance**: a re-bake inside an extracted artifact stamps
  `parent:` (tag/created/rig_version/sources) into metadata — field-day chains (`test2` → `day3-final`).
  Validated live: a bundled bake of the running deployment succeeded with the registry UNREACHABLE.
- v0.1.20: `rig init` scaffolds `config/infra/` alongside sensors; the zenoh-router template takes an
  **inline `router_config:` mapping** (instance YAML → rendered `var/run/<name>/zenohd.json5` → `-c` +
  `ZENOH_ROUTER_CONFIG_URI`; bake captures it like any rendered file — inline only, paths don't bake);
  rig's CI certifies the template (reference launcher) on both config paths. Also validated: **re-bake
  inside an extracted artifact works** (field-state capture) — provenance stamping landed in v0.1.21.
- `rig certify [name…|--repo R --config C] [--emit F|--diff A B]` + `rig doctor --deep` (v0.1.18): the
  launcher contract as executable checks (poison env; project-name/registry/tag/ros-env/determinism/
  identity/discipline/status). `--emit` on two hosts + `--diff` proves `config` output host-independence.
  On its first live run it caught cam-up + dash-up overriding `COMPOSE_PROJECT_NAME` (masked until then by
  the baked scripts' explicit `-p`) — both fixed + re-certified, 0 errors.

## Historical deploy recipe

```
# Dev box (Mac): trust the registry in Docker Desktop (insecure-registries: ["192.168.8.149:5000"])
rig build -j 3                       # build + push + mirror images
curl -s http://192.168.8.149:5000/v2/_catalog
rig bake --tag testN                 # compose-only, pinned, complete vehicle.yaml
scp var/artifacts/testN.tar.gz orin:/tmp/
# Orin: MERGE insecure-registries (KEEP nvidia runtime) into /etc/docker/daemon.json, with the :5000 PORT;
#       restart docker; tar xzf; ./run.sh up   (uses the compose-only scripts; pulls by digest/tag)
```

## Historical open items (not the current backlog)

The big cross-repo batch from the previous handoff is **all landed** (verified live 2026-06-09). The
recurring principle held: **a launcher's `config` output must be host-independent** so a dev-box bake is
correct for the target. For the record — camera-service: `RIG_IMAGE_TAG` as platform (#26), v4l2 device
mapping (#25) + host-independent config (#29), `RIG_DATA_DIR` recordings (#27), numeric-coerce + fail-fast
(#28), webrtc H.264 level/profile + NVENC rank (#30–#32), 1080p example (#33). dashboard: built
`dashboard-web` image (Caddy + bundle baked in), `RIG_IMAGE_TAG`-tagged pulls, `vehicleHost` signalling fix,
reworked `rigging.yaml` (infra, no "BUILD phase" framing). `COMPOSE_PROJECT_NAME`: genuinely honored as of
2026-06-09 — `rig certify` caught cam-up (`tools/sensor_env.py`) and dash-up overriding it (the baked
scripts' explicit `-p` had masked this; an un-baked `rig up` would have made orphan projects); one-line
fallback fixes in both repos, re-certified clean.

Still open:
1. **Live-deploy verification (physical world):** power the RTSP camera (ZR30 at `10.160.1.80`) and watch
   cam_rtsp self-recover; open `http://10.160.1.21:8080` in Chrome and confirm both webrtc streams render
   (NVENC H.264). One startup-time `listConsumers` parse warning in the webrtc signalling log is a known
   benign dialect probe.
2. **boilerplate `<device>-up` (novatel/sbg launchers):** honor `COMPOSE_PROJECT_NAME` (drop `-p`, standalone
   fallback) — same one-liner the other launchers got. Find + prove it with
   `rig certify --repo ../novatel --config <example.yaml>` (the project-name check fails until fixed).
3. **§3e infra spin-out — repo + rig side DONE (v0.1.28); migration steps 3–4 remain:** update the
   live deployments' services.yaml (test-vehicle + walkthrough clones: `../rig-infra/<svc>`), rebuild
   the registry with `fleet-ros` (`rig build`) before the next bake, **batch the standing chore: put
   dashboard on GitHub** while doing repo work, and NEXT version delete the `templates/` stub (its
   pointer error in `load_descriptor` is already in place; move `tests/test_bag_logger.py`'s
   `templates/` import to a rig-infra checkout or drop it then). (§3d `autonomy:` tier shipped in
   v0.1.27.)
4. **rig follow-ups (`ROADMAP.md`):** health verb + reconciler/systemd (top open items), OCI artifact
   format, fleet mode (one artifact, N vehicles). (`bake --bundle-images` shipped in v0.1.21.)

## Gotchas learned the hard way (deployment debugging — historical)

> Recorded during the 2026-06 deployments. Some mechanisms have changed since (for example,
> bake now reads registries through `docker buildx imagetools` with rig's managed builder).

- **Registry trust is needed on BOTH machines, with the port.** Mac (Docker Desktop `insecure-registries`)
  for push; Orin (`/etc/docker/daemon.json`, **MERGE** — keep the `nvidia` runtime!) for pull. A bare IP
  (`192.168.8.149`) does NOT match a registry on `:5000` — use `192.168.8.149:5000`.
- **`buildx imagetools` ignores `insecure-registries`;** rig mirrors via `docker pull/tag/push` instead.
- **The baked artifact runs the compose-only form, not rig+vendored-launchers** (those have `build:` sections
  and would try to build from absent source). `run.sh` prefers `up.sh`/`down.sh`/`status.sh`.
- **Mirrored multi-arch image digests are fragile** (index vs per-arch manifest, re-push churn) → rig keeps
  them as registry **tags**; only built single-arch images are digest-pinned.
- **`rig build` and `rig bake` must see one consistent registry state**, and the registry must **persist**
  (`-v registry-data:/var/lib/registry`) so digests survive until the vehicle pulls.
- **ROS 2 names allow no hyphens** — `cam_usb`, not `cam-usb` (the camera namespaces a node by the name).
- **`images.tag: jp7` is the deployment tag** — platform-specific services (camera) use it; platform-agnostic
  ones (dashboard) must still pull the *same* tag or they won't find their image.

## Resume checklist (historical — the 2026-06 test vehicle)

1. The vehicle is **already up** — check it first: `ssh orin 'cd ~/ws/test1 && ./run.sh status'` (or
   `docker ps`). Dashboard: `http://10.160.1.21:8080`.
2. Finish the physical verification (open item 1): RTSP camera power, webrtc streams in a browser.
3. To iterate: edit configs/repos in `/Users/ckt/ws/rig-walkthrough/` → `rig build -j 3` (if images changed)
   → `rig bake --tag testN` → `scp` to the Orin → `tar xzf` → `./run.sh up`. Verify
   `curl -s http://192.168.8.149:5000/v2/_catalog` between build and bake.
4. Teardown when done testing: `ssh orin 'cd ~/ws/test1 && ./run.sh down'`; stop the dev-box registry.
