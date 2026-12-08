# rig — deployment cheat sheet

> A command reference for the current checkout; see the [index](README.md) for release requirements.
> Long-form: [Runbook](RUNBOOK.md) (worked Orin example),
> [Project README](../README.md) (concepts + install), [State](STATE.md) (development status).
> **Services own their bring-up** (launcher + `rigging.yaml`); **rig owns the vehicle**
> (manifest, env, ordering, artifacts).
> The vehicle runs the baked artifact without source checkouts. Offline operation requires the
> selected runtime/export images to be bundled or cached; fleet artifacts render on-vehicle (§1.6).
> Install rig itself via deb/brew/pipx (README "Install"); `rig setup` once per user.

For the full documentation map see the [index](README.md). Isaac attachment and offline
capture→replay are covered in the [simulation reference](SIMULATION.md) and
[offline walkthrough](ISAAC_OFFLINE.md); those commands are experimental (since v0.2.73).

```
author configs ──▶ validate ──▶ build images ──▶ bake ──▶ ship ──▶ run ──▶ iterate
                doctor/certify   rig build        rig bake   scp     run.sh
```

## 0 — one-time host setup

```bash
# DEV BOX: a persistent local registry (MUST keep its volume until the vehicle has pulled)
docker run -d --restart always -p 5000:5000 -v registry-data:/var/lib/registry --name registry registry:2
# Docker Desktop → Settings → Docker Engine → "insecure-registries": ["<dev-box-LAN-IP>:5000"] → Restart
# Use the dev-box LAN IP the VEHICLE can reach, always WITH the :5000 port.
#
# Keep the vehicle-reachable registry in vehicle.yaml `images.registry` (step 1). Build defaults can
# use images.registry in deployment/machine vehicle.local.yaml; `rig build/bake --registry` overrides
# that command's destination. Bake ignores local files. There is NO $REGISTRY env var.
# (`VEHICLE=<user@orin-ip>` below is just an ssh
# alias for the scp/ssh lines, your convenience — also not read by rig.)

# VEHICLE (Jetson): trust the registry — MERGE into /etc/docker/daemon.json (NEVER overwrite: it carries
# the `nvidia` runtime). See RUNBOOK §7 for the python3 merge one-liner. Then: sudo systemctl restart docker
# (skip this entirely if you deploy with `rig bake --bundle-images` — no registry needed on the vehicle.)
# Optional but recommended: sudo apt install python3-yaml   (enables rig verbs + per-host overlays on-vehicle)
```

## 1 — workspace + deployment scaffold

```bash
# with rig INSTALLED (deb/brew/pipx — README "Install") the registry flow in §1.5 needs no
# workspace at all. The clone-and-wire flow below remains for local service development:
mkdir -p ~/ws && cd ~/ws                      # service repos + rig + rig-infra as siblings
git clone <camera-service> <dashboard> <rig> https://github.com/christomaszewski/rig-infra ...
alias rig="$PWD/rig/rig"                      # only when running rig from this checkout

# --infra: shared services from the workspace (rig-infra) or a registry ref (public/zenoh-router),
#   wired + ENABLED (router pinned to order 0); --add: anything `rig add` takes (see §2)
# --discover: scan sibling repos (rigging.yaml) -> services.yaml populated + examples copied + commented MENU
rig init my-vehicle --vehicle-id 7 --infra zenoh-router --infra ros2-bag-logger --discover
cd my-vehicle
# --discover never enables anything: a repo in the workspace ≠ hardware on this vehicle. Uncomment the
# vehicle.yaml menu entries this vehicle actually runs (copied examples are nameless profiles — the entry
# supplies the instance name), then `rig doctor`. Or author everything by hand:
# services.yaml — route each service name to its repo:
#   services: { zenoh-router: {path: ../rig-infra/zenoh-router}, camera-service: {path: ../camera-service}, ... }
# vehicle.yaml — identity + fleet env + the stacks:
#   vehicle: my-vehicle        vehicle_id: 7            # -> ROS domain 7, VEHICLE_ID=7
#   ros:    { rmw: rmw_zenoh_cpp, distro: lyrical }     # zenoh rmw ⇒ declare a zenoh-router in infra:
#   images: { registry: "<IP>:5000", tag: "v1.3.0" }    # tag = VERSION -> RIG_IMAGE_TAG (legacy: a bare
#                                                        #   platform tag still works, deprecated)
#   platform: jp7                                        # THIS host's hw/OS target -> RIG_TARGET_PLATFORM;
#                                                        #   matrix services pull <image>:<tag>-<platform>
#                                                        #   (per-host: /etc/rig may carry it — `rig
#                                                        #   provision --platform jp7`)
#   data_dir: /home/<user>/logs                          # recordings/logs land here (RIG_DATA_DIR)
#   infra:   [ {name: zenoh-router, ...order: 0}, {name: dashboard, ...order: 5} ]     # up FIRST
#   sensors: [ {name: cam_usb, ...order: 10}, {name: cam_rtsp, ...order: 20} ]
#   autonomy: [ {name: planner, ...order: 10} ]      # graph consumers: up after ALL sensors, down FIRST
# config/{infra,sensors,autonomy}/<name>.yaml — one per instance. Hand-authored the rows? `rig fetch`
#   materializes each missing row config from the routed service's example (nameless profile — the row
#   stamps the name). Never edits manifests, never overwrites. (`pull` = images; `fetch` = configs.)
```

Grow the deployment later with `rig add <name|path>` (routes + config + manifest row: infra ENABLED,
sensor/autonomy a commented menu row; `--tier` overrides the service's declared tier for THIS vehicle —
placement + enabled-vs-menu follow); make NON-rig software compatible first with `rig rigify <dir>`
(descriptor + launcher skeleton + example, analysis-seeded; `--tier` declares it in the generated
rigging.yaml) → `rig certify --repo` until green. The [rigification guide](RIGIFICATION.md) walks
through the whole conversion; the [service contract](SERVICE_CONTRACT.md) is the reference.

## 1.5 — the package registry (rig ≥ v0.1.44): install, tune, promote

No workspace checkouts needed — services/profiles install from registries, pinned + vendored:

```bash
rig setup                          # once per machine: ~/.rig + the default `public` registry
rig setup --shell                  # + TAB completion in your rc (deb/brew installs ship it already)
rig setup --data-dir ~/rig-data    # THIS USER's run registry (no sudo; a first interactive `rig setup`
                                   #   asks) — a LOCAL disk: recording needs symlinks/hardlinks/speed
rig setup --show                   # where everything is: ~/.rig, machine identity, this deployment's
                                   #   effective data_dir + which file set it, host registry, catalog
rig setup --data-dir /Volumes/ssd/rig-data --migrate   # outgrew the disk: move the registry (hardlinks
                                   #   kept, verified, a symlink left at the old path); `provision
                                   #   --data-dir NEW --migrate` for a machine-level registry. An old
                                   #   path that is a mount point or a symlink is refused before any
                                   #   copy: add --keep-old (copy + repoint; the old tree stays)
rig registry sync                  # clone/ff-pull the caches; everything below is offline after this,
                                   #   except a service's first install at a new pin (fetched into the
                                   #   local git mirror, $RIG_HOME/cache/git)
rig init my-vehicle --vehicle-id 7 && cd my-vehicle    # born a git repo (--no-git opts out);
                                   #   without --vehicle-id the tree carries per-host identity
                                   #   MARKERS (v0.2.20) — `rig provision`/RIG_VEHICLE_ID supply them
rig add public/zenoh-router        # infra from the registry: repo cloned AT THE PIN, launch surface
                                   #   VENDORED into services/, config from its example, rig.lock written
rig init my-vehicle --infra public/zenoh-router --add public/sbg
                                   # the same in ONE step: --infra takes a path, workspace name or
                                   #   registry ref; --add takes anything `rig add` does (registry refs,
                                   #   sensor:<id>, <service>:<profile>, suites, paths). Registry forms
                                   #   are checked before any write; a failed install removes what init
                                   #   created; both land in the scaffold commit
rig add sensor:zr30                # match a profile (exact → glob → fallback), install its service
                                   #   transitively, materialize the payload as the EDITABLE config
rig pkg search ouster:             # profiles for a service, across registries ("what drives
                                   #   ouster?"); `ouster:gen*` globs the short half
rig add ouster:generic             # profile identity IS the tuple <service>:<short> (schema 2) —
                                   #   this is a plain ref: unqualified = priority order, or pin
                                   #   with <registry>/ouster:generic@1.0.0. On disk the profile
                                   #   lives at profiles/ouster/generic/ in its registry.

```

The working config (`config/sensors/<name>.yaml`) is yours to edit — the pristine base is pinned at
`config/.pins/` (committed, hash-locked). The git-style loop:

```bash
vim config/sensors/siyi_zr30.yaml  # tune for your project — edit the file directly
rig config diff                    # like `git status`: which instances are dirty, per key, attributed
rig pkg promote siyi_zr30 --name zr30-gideon --project gideon --to internal
                                   # delta -> a versioned overlay in your internal registry checkout
                                   #   (write+validate; publish = plain git push/PR, printed for you)
rig registry sync && rig overlay apply siyi_zr30 internal/zr30-gideon --clear-local
                                   # same render, tuning now VERSIONED (local always beats overlays)
rig pkg promote --all --project gideon --suite gideon-boat --vehicle gideon --to internal --adopt
                                   # whole-deployment capture: dirty instances -> overlays, plus a
                                   #   suite, plus (--vehicle, v0.2.17) the instance PLAN — a template
                                   #   vehicle.yaml whose rows carry YOUR names/order/enabled/tiers/
                                   #   bindings (N instances per profile). --adopt (v0.2.18) consents
                                   #   to capturing HAND-AUTHORED instances (no registry anchor — e.g.
                                   #   a service with no examples) as adopted PROFILES; without it
                                   #   they are skipped loudly. Re-running the same command re-captures
                                   #   the plan by name. Identity stays per-host (markers); fleet
                                   #   defaults (platform, images, data_dir, ros, vars) travel literal
rig init veh2 && rig --root veh2 pkg add internal/gideon-boat
                                   # a fresh (EMPTY) tree reproduces the vehicle: rows, bindings,
                                   #   platform… — identity arrives per host (`rig provision` /
                                   #   RIG_VEHICLE_ID; `rig init --vehicle-id 7` pins a literal)
rig pkg save siyi_zr30             # CANONICAL update-in-place (v0.2.8): publish the edits into the
                                   #   package the instance is pinned to + re-anchor clean, render
                                   #   identical — bound overlay first (top of stack), else profile.
rig pkg promote siyi_zr30 --kind profile --to internal
                                   # the explicit spelling of the same profile update (name from
                                   #   provenance, --bump implied, provides/match CARRIED FORWARD);
                                   #   hand-authored instance (no pin)? bare promote infers profile
                                   #   — promote is the verb for NEW packages, forks, and suites.
rig pkg promote siyi_zr30 --kind profile --name org-zr30 --to internal --adopt
                                   # FORK the public base into an org profile (records based_on
                                   #   lineage) and ADOPT it: instance re-pins to the fork, render
                                   #   identical — the three-tier shape: public base -> internal org
                                   #   profile -> project overlays bound per deployment
rig pkg promote my_driver --kind service --to internal --version 0.1.0
                                   # publish the routed DEV CHECKOUT's code pointer (origin URL +
                                   #   pushed HEAD; clean tree enforced) — registry-release sans CI
rig registry sync && rig pkg rebase camera-service:org-zr30 --to internal
                                   # public base moved? three-way the fork onto it (D vs old parent
                                   #   replayed on the new one; conflicts keep YOURS, loudly; old
                                   #   parent payload served from the registry's git history).
                                   #   Deployments then follow with plain `rig pkg upgrade`.
rig pkg upgrade                    # registry moved? three-way merge: new base ⊕ your edits, conflicts
                                   #   loud; bound overlays rebind IN PLACE (order kept). All-or-nothing:
                                   #   a mid-sweep failure rolls the whole tree + lock back. A shared
                                   #   service moves only as far as every profile's requires.service
                                   #   allows; no pin ever moves to an OLDER version (v0.2.74)
rig pkg add internal/zr30-gideon@1.0.0
                                   # a PAST version: git-backed registries serve history read-only
                                   #   (git log/show on the full clone — no checkout, no tags).
                                   #   --locked re-resolves each package at the commit its rig.lock
                                   #   row records (v0.2.74), so reproduction reproduces even after
                                   #   the registry moves; hashes still refuse rewritten content
```

**The daily loop (rig ≥ v0.2.9): discover, save, stay current, publish, undo.**

```bash
rig pkg search                     # no query = the WHOLE catalog (--kind overlay, --registry public)
rig pkg list                       # the FULL inventory: registry packages + upgrade state, PLUS
                                   #   path-added/vendored services as local/unpublished rows —
                                   #   the promotion worklist
rig pkg add ../my-driver           # local paths work here too — ONE grammar with `rig add`
                                   #   (dir AND registry ref both live = hard error; ./ or @ver escapes)
rig pkg info internal/ouster:generic --versions
                                   # every published version from git history (@old is installable)
rig pkg save siyi_zr30             # publish local edits into the package they CAME FROM + re-anchor
                                   #   clean, render identical: bound overlay first (top of the
                                   #   stack), else the pinned profile. save = update in place;
                                   #   promote = something NEW (fork/kind/suite). Never pushes.
                                   #   Refuses when a newer registry version changed keys this
                                   #   save would undo — `pkg upgrade` first
rig pkg save camera-service        # a routed dev checkout's CODE pointer (next version @ HEAD);
                                   #   prints which instance configs still carry unsaved edits
rig pkg outdated                   # registry-authoring currency: profile requires/based_on, overlay
                                   #   authored_against, suite members vs current — FIX column names
                                   #   the repair; exit 1 on drift (--quiet for cron)
rig pkg repin ouster:generic --to internal
                                   # advance declared PINS to current + next patch version (payloads
                                   #   untouched — that's rebase); suites refresh every member incl.
                                   #   the vehicle plan. Repin inside-out: profiles first, then the
                                   #   suites that reference them (outdated's FIX column = the order).
                                   #   NOT an emergency (v0.2.19): stale exact pins are snapshots —
                                   #   validate warns, installs serve the pinned version from the
                                   #   registry's git history (keep internal registries git-backed)
rig pkg upgrade --dry-run          # the REAL sweep (three-ways, conflicts) then rolled back — a
                                   #   full-fidelity preview
rig registry sync                  # now prints the package-level delta digest (what moved upstream)
rig registry pending               # unpublished promote/* branches across the caches, with commands
rig registry push internal --all --pr
                                   # push via YOUR git (promote/* only, never the default branch);
                                   #   --pr creates the PR via your gh/glab when installed
rig registry discard internal promote/save-zr30-gideon
                                   # pre-push undo: branch deleted AND this deployment re-anchored —
                                   #   your changes come back as LOCAL edits, render identical
rig pkg yank ouster:generic --from internal
                                   # retract the CURRENT version (previous restored from history; a
                                   #   first publish is removed) — same render-preserving un-save
```

Registries: `rig registry init <dir>` scaffolds a new one (usable immediately via
`rig registry add internal --path <dir>`; push it to GitHub/GitLab later — CI wrappers included).
`--front` makes a dev checkout shadow `public` for unqualified names. `rig.lock` records every pin +
hash; `rig pkg add <ref> --locked` reproduces byte-identical configs on a second machine.

A local GitHub/GitLab checkout as a registry (v0.2.77) — two ways:
- `rig registry add NAME --path <checkout>` uses it in place: no pull (update it with git), writes
  from `pkg save/promote` land in your working tree. Sync and `registry list` show its branch,
  unpushed commits and uncommitted changes (as of its last fetch). Lock rows record the last commit
  that touched each package; installing a package with uncommitted changes, or from a commit on no
  remote branch, warns that `--locked` (elsewhere) cannot reproduce it until you commit and push.
- `rig registry add NAME <checkout>` clones it into rig's cache like any git registry (stored as an
  absolute path; it must be the repository root). Sync pulls its committed default branch.
Lock refs carry the registry NAME (`dev/...` vs `public/...`): a checkout added under another name
shadows `public` for unqualified names, but its pins stay `dev/...`.

Canonical grouped commands (old flat spellings stay as permanent aliases): `config show|render|diff` ·
`run new|end|list|rm|import|export|tag|untag|archive|retrofit|replay` · `registry init|add|remove|list|sync|pending|push|discard|validate|index` · `pkg
search|info|list|outdated|add|remove|upgrade|lock|save|promote|repin|rebase|yank` · `overlay
apply|remove|reorder|list` · `service rigify|vendor|certify` · `artifact bake|unbake|list|show|rm|prune` ·
`image build|pull|audit` · `catalog [query]|add|remove|roots` · `fleet list|status|sync|up|down` ·
`src sync`.

Airgap: `rig registry sync` → `rig add …` → `rig pull` → `rig bake --bundle-images` — the
deployment is self-contained after install (vendored surfaces + materialized configs); the registry
cache is only needed to install/upgrade. A disconnected BUILD box: `rig src sync` and one online
`rig build`, then `rig build --offline`.

## 1.6 — fleet vehicles: one artifact, N vehicles (rig ≥ v0.1.48)

Reference per-vehicle values with `{{var}}` anywhere in configs (never `${VAR}` — that's compose's):

```yaml
# vehicle.yaml (fleet-shared)
vehicle: "{{vehicle}}"            # self-marker = supplied PER VEHICLE, mandatory (never vehicle 0)
                                  # QUOTE markers that START a value (bare {{ is YAML mapping syntax);
                                  #   mid-string markers (rtsp://10.{{vehicle_id}}.80) are fine unquoted
vehicle_id: "{{vehicle_id}}"
vars:
  rtsp_port: 8554                 # per-DEPLOYMENT defaults; vars may chain: ip: 10.160.{{vehicle_id}}.25
  gcs_ip: 10.160.1.10             # a fallback default — the FLEET value comes from fleet.yaml (below)
env:
  SIYI_IP: "10.160.{{vehicle_id}}.25"   # exported to every launcher via the fleet env
  GCS_IP: "{{gcs_ip}}"
# config/sensors/zr30.yaml:   url: rtsp://10.160.{{vehicle_id}}.80:{{rtsp_port}}/main
# config/infra/zenoh.yaml:    connect: "{{map fleet_peer_ids peer_endpoint}}"
#   {{map <list_var> <template_var>}} (whole-scalar only) renders a LIST — one template expansion
#   per element, {} as the placeholder.
```

**Fleet-level vars live in fleet.yaml, not vehicle.yaml** (v0.1.68): the deployment-root
fleet.yaml (pushed by `rig fleet up`, persisting across reboots) is a vars source —
`{{fleet_ids}}` is DERIVED from the roster (`vehicles[].id`; never hand-maintained),
`{{gcs_ip}}` and `{{fleet_mode}}` come from its top-level keys, and its `vars:` section carries
fleet policy like `peer_endpoint` (field IPs vs SIL ports = editing ONE file, or a
`RIG_VAR_peer_endpoint='tcp/127.0.0.1:744{}'` override). rig derives `{{fleet_peer_ids}}` =
fleet_ids minus THIS vehicle's id.

**Per-vehicle values live in the roster rows** (rig ≥ v0.2.86): a row's own `vars:` reach that
vehicle only. The vehicle finds its row in the pushed fleet.yaml by `id` and reads it above the
fleet-level `vars:`. Both are the fleet tier, so the machine file still outranks them and a reboot
renders them with no ground station. `unique:` lists names no two vehicles may hold one value for:
`rig fleet` checks the WHOLE roster before it pushes or starts anything, also when a verb names a
subset, and applies `--var` to the selected vehicles first. Two rows with one `id` are refused. A
row with no value for a variable the deployment references does not come up: there is no default.
rig does not know what the value means, only that it must differ. It compares what each vehicle
would RENDER (fleet-level `vars:`, then the row, then `--var`, with the vehicle's name and id):
`"{{band}}"` with `band: 30` clashes with a plain `30`, a fleet-level `"{{vehicle_id}}0"` is a
value per vehicle, and `30`, `30.0` and `"30"` are one number. A `unique:` value built from
something the roster does not set (or only the vehicle knows, like `ros_domain_id`) is refused.
This is a check of the ROSTER; the vehicle refuses, at preflight, a file of its own that sets a
`unique:` name or anything such a value is built from.

- A value the row sets and the vehicle's own machine file (or tree-local file) sets differently
  is a preflight ERROR on that vehicle (`--force` passes): an old `rig provision --var` would
  otherwise beat the roster unseen. Delete the stale entry from the file, or make the two agree.
  A `RIG_VAR_` override is never blocked: `rig up` says it, `rig doctor` warns, and the
  snapshot records it as `shell`.
- `rig fleet up` does not start a vehicle the roster did not reach when rows carry values: it
  would come up on the roster it already holds. It also hands each vehicle the sha256 of the
  roster it checked (`rig up --roster <sha256>`), and the vehicle refuses to start on any
  other. `--dry-run` pushes nothing, so it previews with the roster each vehicle already holds.
- A vehicle keeps the LAST roster that reached it, and `fleet up` pushes only to the vehicles it
  names. After a value moves from one row to another, the vehicle it moved FROM still holds the
  old row until a push reaches it, and a reboot there renders the old value. `rig fleet list`
  shows it: the `ROSTER` column reads `current`, `STALE` or `none` per vehicle. Check it before
  a run, and `rig fleet up` the stale ones.
- MOVING a value (a spare swap): bring the vehicle it leaves DOWN first, then edit the roster,
  then `rig fleet up`. A vehicle that is still up when its value moves keeps running on it:
  the refused `up` stops nothing, and `rig up` there says what is still running. `rig down`,
  `status` and `logs` keep working on such a vehicle: when its configs no longer render they
  use the ones its last `up` rendered (`var/rendered/`), and say so.
- The VEHICLE's rig reads the row, and a baked artifact bundles its own rig: re-bake before using
  row values. `rig fleet up` asks each vehicle for its rig version first: one older than v0.2.86
  is neither sent the roster nor started, and the ground station says to re-bake it. That
  matters because an older rig refuses EVERY verb, `down` included, once its deployment holds
  a roster with `unique:`; delete that `fleet.yaml` there if it ever arrives another way.
  Booting on its own with a roster that has row values and no `unique:`, an older rig ignores
  them and comes up on whatever its other tiers say. So list every per-vehicle name there.

Sources, most-specific wins: shell (`RIG_VEHICLE_ID`, `RIG_VAR_<name>`) > `vehicle.local.yaml`
beside vehicle.yaml (bench trees) > **`/etc/rig/vehicle.local.yaml`** (THE machine's identity) >
**`fleet.yaml`** (the fleet tempo tier: this vehicle's row, then the fleet-level `vars:`) >
vehicle.yaml. Unknown var = hard error listing what's available. `rig doctor` lists every
resolved value under the tier that supplied it, and bare `rig provision` does so for the values
the deployment references (v0.2.86).

ROS domain: a vehicle-local `ros: {domain_id: N}` (tree or machine file; nothing else under `ros`)
> vehicle.yaml `ros.domain_id` > a numeric `vehicle_id` > 0. `rig doctor` names the source. A bench
tree whose own `vehicle.local.yaml` sets a numeric `vehicle_id` other than vehicle.yaml's explicit
domain is warned by `rig doctor` and `rig up`; its own `ros.domain_id` (even the same number)
silences the warning (v0.2.75). Everything lands in every run's config snapshot — per-run fleet composition is
recorded per vehicle automatically, and a mid-test REBOOT re-renders from the pushed fleet.yaml,
not stale defaults. Since v0.2.86 the snapshot's `vars.yaml` names the tier behind each value
under `sources:` (`fleet.yaml row uav-03`, the machine file's path, `shell`, …), and the machine
file itself is kept verbatim as `machine.local.yaml`. Its `env:` values may be sensitive; they
were already recorded, resolved, in `vars.yaml`.

**Fleet roster + `rig fleet` (v0.1.66):** `fleet.yaml` on the GCS box is OPERATIONAL state
(gitignored by init; commit only by choice) and drives the fan-out verbs — the ssh loop,
automated, never a control plane (system ssh/scp, BatchMode, fail-soft per vehicle):

```yaml
fleet: gideon
mode: sil                    # sil | field (EXPLICIT) -> {{fleet_mode}} in every render/snapshot
gcs_ip: 10.160.1.10          # -> {{gcs_ip}} on every vehicle (the ONE home for it)
sil:                         # SIL block (mode: sil required)
  data_root: /sil/data       # local rows: data_dir=<data_root>/<name> via a SIMULATED machine
  network: {name: rig-sil, subnet: 10.160.1.0/24}   #   identity file (<data_root>/.identity/)
vars:                        # FLEET-level {{var}} values, pushed to every vehicle at `fleet up`
  peer_endpoint: tcp/10.160.1.{}:7447   # SIL? tcp/127.0.0.1:744{} — one file, whole fleet
unique: [altitude_band]      # names no two vehicles may hold one value for (whole roster)
vehicles:                    # THE roster -> {{fleet_ids}} derived ([3, 7]); never hand-listed
  - {id: 3, name: veh3, host: localhost, path: ~/sil/veh3, ip: 10.160.1.3,   # local = no ssh
     vars: {altitude_band: 3}}          # THIS vehicle's own values (a row beats `vars:` above)
  - {id: 7, name: skiff-07, host: orin, path: ~/ws/v3, data_dir: /home/uxv/logs,
     vars: {altitude_band: 4}}
  - {id: 9, name: spare-1, host: orin2, path: ~/ws/v3}   # no band yet: it will not come up
```

```bash
rig fleet list                        # roster + reachability; with row vars also each row's
                                      #   values and ROSTER: current | STALE | none on the vehicle
rig fleet status [-v]                 # aggregates `status --format json` per vehicle
rig fleet up --run tuesday-swarm --var gcs_ip=192.168.44.10
                                      # CORRELATED run label on every vehicle; --var rides the
                                      #   RIG_VAR_* tier into each run's snapshot (it outranks a
                                      #   row's own value, so a `unique:` name is checked first).
                                      #   SIL: ensures the docker network + the shared run-dir
                                      #   VIEW (<data_root>/runs/<label>-<date>/<vehicle> symlinks)
                                      # spare swap: `rig fleet down uav-03` FIRST, then move
                                      #   `vars: {altitude_band: 3}` to the spare's row and
                                      #   `rig fleet up` — the spare renders band 3 and uav-03
                                      #   will not start without one
rig fleet down --end-run              # tear down + seal everywhere (full success rms the network)
rig fleet sync --into fleet-runs      # harvest SEALED runs (ended: = safe) into
                                      #   fleet-runs/<label>/<vehicle>/<run-id> — the SAME tree
                                      #   the SIL view shows live. rsync: a dropped link resumes,
                                      #   a run already there is UPDATED (late files ride along)
rig fleet sync --into fleet-runs --include-service-exports
                                      # include verified sparse generations at exports/services/;
                                      # default sync excludes them; incompatible with --profile
                                      # bag proxies under exports/inputs/bags are not included:
                                      # copy the complete run or regenerate them at the destination
rig fleet sync --profile review --export   # the SLIM version instead: each run's exports/review/
                                      #   (vehicle.yaml export_profiles — video omitted, bags
                                      #   re-written small by the logger), made ON the vehicle
                                      #   first where missing (--export). Same dest: a plain
                                      #   `fleet sync` later completes the slim copy to a full one
```

`rig fleet up --run tuesday-swarm` gives participating run registries a shared `run_uuid`.
A retry or a late-joining host can reuse it while a peer with that label is still open and
reachable. Once those runs are sealed, using the label again starts a fresh UUID. Each host
keeps its own run directory. Inspect `open_run.run_uuid` with `rig status --format json`.
When starting a host separately, `rig up --run LABEL --run-uuid UUID` uses that same
identity. An already-open run with that label must have the requested UUID.

```yaml
# vehicle.yaml — export profiles: what `rig run export` / `fleet sync --profile` leave out
export_profiles:
  review:
    omit: ["recordings/**/*.mkv"]      # rig: run-relative globs left out entirely (sidecars stay)
    ros2-bag-logger:                   # per SERVICE (or instance name — wins): handed to its
      preset: zstd_small               #   launcher's `export` verb verbatim; the bag logger
      exclude: ['.*/points$', '.*/image_raw$']   #   (rig-infra ≥ v1.14.0) re-writes each session
  notes:                               #   at the preset, minus these topic regexes (`topics:`
    omit: ["recordings/**", "bags/**"] #   allow-lists instead; `from_s`/`to_s` cut a window)
```

The SIL network is create/teardown + env only: `RIG_NETWORK`/`RIG_VEHICLE_IP` are exported to
every stack; services JOIN it in their own composes (external network + ipv4_address) — rig
never writes compose config. `fleet up` pushes fleet.yaml beside each deployment, where Rig
uses it to render fleet variables and include the launch roster in the run snapshot.

`rig bake` detects markers automatically (no flag): a templated deployment bakes a **fleet
artifact** — unresolved configs, no compose-only form, rendered on-vehicle by the bundled rig
(python3 + pyyaml required). Bake never reads vehicle.local.yaml/shell vars, so bench identity
can't leak into artifacts. Vehicle lifecycle:

```bash
# once per vehicle (imaging time):
sudo ./provision.sh --id 7 --name skiff-07     # or: sudo rig provision …  (writes /etc/rig/…)
# forever after, ANY artifact:
tar xzf v3.tar.gz && cd v3 && ./run.sh up
rig provision                                   # no sudo: show identity + check the deployment's vars
                                                #   and name the tier each one came from
# handing a vehicle's values to its replacement (no roster, or values the vehicle owns):
rig provision --export uav-03.yaml              # no sudo: this machine's file as a RECORD —
                                                #   `values` (vars, env) + `machine` (the rest)
sudo rig provision --apply uav-03.yaml --only altitude_band --dry-run
                                                # merges vars/env only, prints old -> new per key;
                                                #   --only/--except pick by name, --dry-run writes
                                                #   nothing. --with-identity also applies `machine`:
                                                #   a REPLACED computer, never a spare beside the
                                                #   original (a changed id/name still needs --force)
sudo rig provision --apply fleet-runs/survey/uav-03/<run-id> --only altitude_band
                                                # the vehicle is unreachable: a run (dir, id or
                                                #   label) stands for the machine file its last up
                                                #   captured. Runs from rig < v0.2.86 hold none
```

Re-identifying a machine needs `--force` (compose projects rename → running containers orphan —
bring the vehicle down first). `certify --emit/--diff` output legitimately differs across vehicles
for templated configs — that's the feature, not a bug.

Naming rules: instance `name` is unique vehicle-wide and keys compose projects, volumes, and the default
ROS namespace. Services using another namespace can declare `ros_namespace` in rigging.yaml for
graph/replay ownership. **Underscores, never hyphens** (`cam_usb`, not `cam-usb`). Two instances of one service:
unique names + unique host-facing ports (declare `host_ports` in the service's rigging.yaml → doctor checks).

## 2 — validate (before any docker work)

```bash
rig doctor                 # vehicle composition: names, one distro, port clashes, zenoh guardrail
rig certify                # launcher contract per service (poison env): project-name, registry/tag,
                           #   build-images, ros-env, determinism, identity, fixed-names, discipline
                           #   [= doctor --deep for both]
rig up --dry-run           # the exact launcher invocations + fleet env, runs nothing
```

`certify` in a service repo's CI (no deployment needed): `rig certify --repo . --config examples/usb.yaml`
Suspect a launcher probes the host? Prove it: `rig certify <name> --emit /tmp/dev.yaml` here, same on the
vehicle, then `rig certify --diff /tmp/dev.yaml /tmp/orin.yaml` — identical = dev-box bake is correct.

## 3 — build + push images

```bash
rig image build -h                            # runtime/CPU scope rules, publication and examples
rig build -j 3                                # full declared runtime/CPU matrix, including disabled rows
                                              #   registry: --registry, tree-local, machine-local, vehicle.yaml
                                              #   exports ROS_DISTRO from ros.distro (fleet-ros bakes YOUR distro)
rig build sbg novatel                         # only these services (service or instance names); the rest
                                              #   keep their registry images. A failed build prints the
                                              #   command that retries only the services that failed
                                              #   or never ran
rig build --scope host --tag iteration-1       # this machine's runtime and Docker CPU
rig build --scope deployment,host             # vehicle target plus this host's native runtime
rig build --scope deployment,replay --dry-run  # vehicle target plus replay companion build plan
rig build --no-cache                          # FULL rebuild: RIG_BUILD_NO_CACHE=1 to every build command;
                                              #   every building service must declare
                                              #   build.capabilities.no_cache (rig service certify
                                              #   --require-build-check); not with --offline. The way to
                                              #   re-converge apt-level drift across images
rig src sync                                  # online: mirror every git source the builds need
                                              #   (service pins, msgs sources, build.sources) in ~/.rig
rig build --offline --check                   # what an offline build would miss; builds nothing
rig build --offline                           # no git fetch, no --pull: sources from the mirrors,
                                              #   layers from the build cache of an online build;
                                              #   `mirror:` images must already be in the registry
rig image audit                               # inspect what the stacks will RUN (docker + images local/pullable):
                                              #   every ROS image carries ros.distro, the declared rmw package
                                              #   is installed, and shared ros-* package VERSIONS agree across
                                              #   images (a skewed rmw_zenoh_cpp = sessions that can't talk);
                                              #   warns on images built from local checkouts (FLEET_MSGS_LOCAL)
                                              #   and on adopted catalog rows
rig image adopt <reg>/<image>:<tag>           # record a hand-built/pushed tag in rig.lock's build catalog so
                                              #   replay accepts it (v0.2.76): digest + arch children from the
                                              #   registry, marked adopted, no source revision; --like <key>
                                              #   takes service/runtime from a row; bake refuses it without
                                              #   --allow-local until rig build replaces it
curl -s http://<dev-box-ip>:5000/v2/_catalog  # expect every repo the composes will pull
```

Tags: `rig build` uses `images.tag` (or `--tag`), composing `<tag>-<runtime>` for matrix services
and `<tag>` for generic services. Without an image version, tags are the runtime name or `latest`.
The default build covers all declared runtimes/CPUs; vehicle `platform`/`arch` select a deployment
target, not release-build filters. `--platform`/`--arch` filter the full matrix, or override only
the deployment part of narrower scopes. Use a fresh iteration tag for partial builds, and set
`images.tag` to that version before running/baking it; a refusal names the architectures the tag
serves and the ones the build would write. See [Portable builds](BUILD_AND_REPLAY.md).
Managed Buildx builders get the host's real DNS servers when `/etc/resolv.conf` is a loopback stub
(v0.2.75); `RIG_BUILDKITD_CONFIG=<buildkitd.toml snippet>` adds settings, and its `[dns]` wins.

Base image: a service whose rigging declares `build: {…, provides: base}` (rig-infra's fleet-ros)
builds FIRST, and its verified published digest is supplied to subsequent builds as **RIG_BASE_IMAGE**.
Catalog-backed execution also uses pinned images. Build `FROM ${RIG_BASE_IMAGE}` and the fleet's distro+rmw
packages come from ONE image by construction. `vehicle.yaml images.base` (or `--base-image REF`)
overrides with an external ref. Providers of one base must AGREE on everything that decides the ref —
a different image name, a different `build.platforms`, or a genuinely different build script is an
ERROR, never a manifest-order guess (the last one would have two builds racing for one tag). "The same
script" is judged by CONTENT, not path (v0.2.25): two pinned checkouts of one collection repo — the
registry-install case, where each service used to fetch its own clone — dedupe to ONE base build when
the script's directory has the same git tree, even at different revs. The contract that makes this
sound: **a base build script's directory is its whole build context** (rig-infra's `base/` —
Dockerfile + build.sh, self-contained); anything unprovable (dirty checkout, not git) falls back to
path identity, i.e. toward refusing. `ros.rmw` rides along as
**RIG_ROS_RMW** so a base build installs the rmw the vehicle declares — the prevention counterpart to
audit's rmw check.

Consumer rule: rebasing alone is NOT enough. A plain `apt-get install` of a package the base already
carries silently UPGRADES it (the base was built earlier; the ROS apt repo moved in between) —
re-creating the skew under a new package name with no pin and no operator error anywhere. Install your
own extras with `apt-get install --no-upgrade`: base-pinned packages stay pinned, new packages install
normally, and a rig-less build on a stock base still completes. Base packages then update only through
a base rebuild — that single point of update is the point. Audit reports any residual non-ROS drift
(transitive pulls) as one summarized WARN.

## 4 — bake a deployable artifact

```bash
rig bake --tag v1                             # -> var/artifacts/v1.tar.gz  (sha256 printed)
# rig bake                                   # same if vehicle.yaml has literal images.tag: v1
rig bake --tag v1 --bundle-images             # + docker-saves the image set INTO the artifact (multi-GB):
                                              #   zero registry at deploy time; up.sh loads missing/different images
rig bake --tag laptop-test --platform dev --arch amd64 --bundle-images
rig bake --tag v1 --include-replay            # add a missing disabled player in the artifact;
                                              # validate replay support, leaving the author's rows unchanged
rig bake --tag v1 --include-replay --bundle-images  # bundle deployment AND selected replay images
```

`--include-replay` does not require a player row in the authoring `vehicle.yaml`. Use
`--replay-player PATH|PINNED_REF` only to choose the source for an automatically added player;
an existing player row keeps its source. Build scopes choose image targets; this bake flag
packages replay support. [Onboard replay](ONBOARD_REPLAY.md) covers the complete workflow.

An explicit `--tag` wins; otherwise the artifact name comes from literal `images.tag` in
`vehicle.yaml`, not host-local overrides. Missing or templated tags require `--tag`.
An existing artifact requires confirmation before replacement. `--overwrite` confirms intentional
replacement for automation; a failed archive write leaves the old archive intact.
Bake refuses an image labelled `io.rig.build.local`, such as a msgs overlay built with
rig-infra's `FLEET_MSGS_LOCAL` from unpushed working trees. Rebuild it without the variable, or
pass `--allow-local` to ship it knowingly.

```bash
rig artifact ls                              # archive + staging + extracted-tree sizes, target and provenance
rig artifact show v1 --format json            # detailed metadata, bundle IDs and companion catalog
rig artifact rm v1 --dry-run                  # exact paths and file sizes; no deletion
rig artifact rm v1                           # asks first; --yes for non-interactive removal
rig artifact prune --keep 3 --dry-run          # keep newest archives by modification time (default: 3)
rig artifact prune --keep 3 --yes              # remove older archives and matching var/bake trees
```

`rm` also accepts multiple tags or a tag with only an orphaned staging tree. Extracted
`var/unbaked/<tag>` trees are preserved unless `--include-unbaked` is supplied. Arbitrary `unbake
--into` directories, configs, Docker images and recorded runs are outside artifact cleanup.

The artifact = resolved configs + complete vehicle.yaml + vendored launch surfaces + rig + a **compose-only**
form (build-stripped; built images digest-pinned, mirrored images by tag). It runs on bare Docker.
Bundled artifacts contain the deployment runtime/CPU images, plus selected replay images when
`--include-replay` is supplied, and use content-specific aliases
with recorded image IDs; the full companion catalog stays in `rig.lock`. Target selection comes from
explicit bake flags, then `vehicle.yaml`, then unambiguous service declarations. No local overrides
enter the bake. Bundling requires Docker API 1.48+; templated fleet bundles also require a declared
`verbs.images` planner on each enabled service (see [build and replay](BUILD_AND_REPLAY.md)).
`up.sh` compares each local image ID against the bundle, reloads if any image is missing or different,
and verifies all IDs before starting Compose with pulls disabled. `./run.sh load` forces a reload
and verifies it too. If loading is needed, an unreadable or incorrect bundle stops startup. Existing
artifacts need to be re-baked to get this identity check.

## 5 — ship + run on the vehicle

```bash
scp var/artifacts/v1.tar.gz $VEHICLE:~/ws/
ssh $VEHICLE 'cd ~/ws && tar xzf v1.tar.gz'
ssh $VEHICLE 'cd ~/ws/v1 && ./run.sh pull'    # optional: pre-warm the image cache — touches NO containers
ssh $VEHICLE 'cd ~/ws/v1 && ./run.sh up'      # pulls from the registry in vehicle.yaml; infra → sensors → autonomy
ssh $VEHICLE 'cd ~/ws/v1 && ./run.sh status'  # or: ./run.sh logs <name> · ./run.sh down
```

Quick verification: containers up (`docker ps`), dashboard at `http://<vehicle>:8080`, recordings growing
under `data_dir`, camera log shows `health: frames=N, no drops`. After the first pull the vehicle runs
**offline** once every image needed by the selected workflow is cached. Plain `./rig pull`
selects enabled instances; explicitly pull disabled replay instances such as `./rig pull bag_player`
and acquire any native export helpers before disconnecting.

**Operational states** (rig ≥ v0.2.35; services declaring `standby`/`activate`/`state` in rigging
`verbs:` — e.g. ouster ≥ v0.2.0. Others are always-active and skipped):
```bash
rig standby [name…]        # park: ready but quiet (lifecycle idle, device low-power) — HEALTH unaffected
rig activate [name…]       # wake (producers first; launchers own the budgets — device spin-up ≈ a minute)
rig up --standby           # come up parked: RIG_TARGET_STATE=standby beats each config's initial_state
rig status                 # OP column, next to HEALTH — read as a PAIR: transitioning+healthy = wait
                           #   (post-activate self-reset), transitioning+unhealthy = stuck; '-' = undeclared
```
Trigger-style stacks (SLAM, planning) idle in standby until a mission layer activates them — direct
lifecycle transitions are expected, not drift. After a vehicle POWER event, re-run `rig standby` if
parked: device modes are applied, not persisted (a power-cycled sensor boots back NORMAL while
`state` still reads standby); the repeat converges the full standby definition.

**Run directories** (needs `data_dir`; ROADMAP §3c): one session = one folder under
`data_dir/runs/<stamp>_<label>/`, with a provenance manifest (`ended:` present = sealed = safe to sync).
`data_dir` is a host fact — `rig setup --data-dir` (this user) or `sudo rig provision --data-dir`
(this machine; the user's beats it): every deployment on the box shares that registry. A tree that
names its own in `vehicle.local.yaml` (a reconstruct workspace, a bench
experiment) writes there and sees the host registry READ-THROUGH — `rig runs` lists both, run
refs and TAB resolve both, `run rm`/`import` touch only its own — and no tree ever sees another
tree's registry (rig ≥ v0.2.55).
`up` auto-opens an `_auto` run if none is open — it NEVER rotates; rotation/sealing are explicit and
refuse while stacks run. Each `up` also snapshots the effective config into the run
(`.rig/config/<digest>/`, deduplicated) — the manifest's `config:`/`ups:` say exactly which config each
stretch of data was recorded under, and sealing warns if config changed after the last `up`.
Deployment directories on one machine share that registry, so a run left open from one is met
from another. rig names the directory the open run was last brought up from: `rig status` and
`rig runs` when it is not this one, an `up` that joins the run, and `rig catalog --state open`
from anywhere (`up_from` in `--json`, for every run). Sealing also refuses while a stack the run
launched is still running and this `vehicle.yaml` does not declare it — `rig down` here cannot
stop it — and names the directory whose `rig down --end-run` does (`--force` seals anyway).
`down --end-run` additionally captures every container's `docker logs` into the run
(`.rig/logs/<sensor>/<container>.log`) before tearing down — compose down removes the containers, so
that is the last moment their logs exist. With graph capture and recording enabled on the
rig-infra observer, the run also records the live graph topology as epoch files
(`graph/<name>/epoch_*.yaml` — who published/subscribed/served what, when); `rig graph [run]`
derives the union view at read time, `--check` WARNs on drift vs the riggings' `interface:` blocks,
`--contract <instance>` scaffolds that block from observation:
```bash
ssh $VEHICLE 'cd ~/ws/v1 && ./run.sh up --run dock-test'   # open a labeled session + up (idempotent)
ssh $VEHICLE 'cd ~/ws/v1 && ./run.sh runs'                 # registry: OPEN / sealed / interrupted
rig run export <run> --in-place [--dry-run]                # reclaim disk: bags RE-WRITTEN inside the
                                                           #   run at zstd_small, verified, swapped
                                                           #   (lossless; `--profile p --lossy` to
                                                           #   drop topics for good). Old runs too
rig run export RUN --service camera-service               # service-defined default h264 proxies,
                                                           #   only transformed recordings under
                                                           #   RUN/exports/services/camera-service/
rig run export RUN --service camera-service --instance cam_front --dry-run
                                                           # original recorded name; repeat --instance
                                                           # --force regenerates, retains old exports
rig run archive <id…> --to /Volumes/nas/runs               # bytes to a drive/NAS, a LINKED entry
                                                           #   stays (replay/TAB resolve it; rm unlinks)
rig run tag <run> site:mojave event:demo-day               # tags ride in the run's manifest (untag
                                                           #   removes); `rig runs` shows a TAGS column
rig run diff <run> <run> [--json]                          # what differs between two runs' RECORDS:
                                                           #   packages, images (per-architecture
                                                           #   digest; an index-only change is said,
                                                           #   not counted), simulation, values,
                                                           #   rendered configs. Read-only; ids,
                                                           #   labels or paths; exit 0 same, 1 differs
rig catalog --tag site: --since 2026-08                     # FIND a run anywhere rig has seen one
                                                           #   (machine registry, imports, fleet-sync
                                                           #   trees, workspaces); --paths feeds verbs
rig catalog --state open                                    # what is OPEN on this machine, and the
                                                           #   deployment directory it was last
                                                           #   brought up from; needs no deployment
ssh $VEHICLE 'cd ~/ws/v1 && ./run.sh down --end-run'       # stop everything, then seal the session
scp -r $VEHICLE:<data_dir>/runs/<stamp>_dock-test .        # the whole session, data + manifest
rig graph <stamp>_dock-test --check                        # topology + declared-vs-observed WARNs
rig reconstruct <path-to-run> --into tree/                 # the run dir back into a runnable tree
                                                           #   (its .rig/artifact.tar.gz capture;
                                                           #   old runs: `rig run retrofit` first;
                                                           #   hand-built tree + legacy inputs:
                                                           #   use `replay prepare` without retrofit)
                                                           #   --registry HOST (bench mirror) ·
                                                           #   --enable-replay <path|ref> (old trees)
rig replay <stamp>_dock-test                               # startup policy: enabled infra, detected
                                                           #   sources + player; replay.start overrides
                                                           #   camera sources use their recordings;
                                                           #   --session PREFIX selects camera sessions
rig replay <stamp>_dock-test planner                       # SIL: feed broad recorded inputs to
                                                           #   the CURRENT planner build/config —
                                                           #   new run links back via replay-of
rig run replay <stamp>_dock-test --skip-service camera-service --auto-end
                                                           # omit all camera instances + proven
                                                           # exclusive bag outputs; repeat as needed
                                                           # --dry-run previews; source run unchanged
rig replay <stamp>_dock-test planner --from 120 --to 300   # a SECTION of the run (seconds from
                                                           #   bag start; --auto-end for sweeps)
rig replay check RUN --format json                         # read-only readiness and resolved selection
rig replay prepare RUN --recipe demo                       # source-preserving local preparation
rig replay prepare RUN --recipe demo --player /path/to/rig-infra/ros2-bag-player
                                                           # add a missing player row, route and config
rig replay --recipe demo                                   # replay using that recipe and local binding
rig replay check RUN --startup coordinated                 # opt-in held producers + consumer readiness
rig replay RUN --startup coordinated --auto-end            # supported producer packages/images required
rig run export RUN --recipe replay/analysis.yaml --dry-run  # author the recipe below first
rig run export RUN --recipe replay/analysis.yaml             # build only its selected proxies
rig replay prepare RUN --recipe replay/analysis.yaml         # bind exact inputs; never transcode
rig replay --recipe replay/analysis.yaml                     # repeatable service/input selection
rig replay --recipe replay/analysis.yaml --fast              # v0.2.81: reuse unchanged-file hashes
rig replay RUN planner --selection recorded                # previous recorded-subscription selector
rig swap planner ../planner                                # in a reconstructed tree: same rows +
rig swap planner public/planner@2.1.0                      #   configs, DIFFERENT code (drift named)
```
(bare-Docker hosts: `./new-run.sh dock-test && ./up.sh` — the flagged forms need the bundled rig.)

Use one version-2 recipe to choose exact destination instances and source inputs. This example
assumes the named instances exist in `vehicle.yaml`; list required infrastructure and any output
logger explicitly. Rig adds the bag player automatically.

```yaml
# replay/analysis.yaml
version: 2
session:
  instances: [zenoh_router, dashboard, bag_logger, cam_front, planner]
replay:
  bags: all
  inputs:
    bags: {profile: arrival-conservative}
    instance:cam_front: {profile: h264}
  playback:
    image_sources: {cam_front: bag}
    exclude: [/planner/result]
```

`image_sources: bag` requires image topics from that camera in the selected bags; it disables the
camera's ROS image bridge while keeping its proxy video available for preview. Omit that entry
to use the ordinary ownership policy. Replace `bags: all` with logger/session rows to select
a subset; `logger` is the recorded instance directory under `RUN/bags/`, not a service key.
`arrival-conservative` preserves ambiguous duplicate sensor messages; use an aggressive profile
only when deliberately collapsing likely matches. See [Replay](REPLAY.md) for the full schema.

Each recipe keeps its own prepared run binding. An explicit `RUN` overrides it for that command;
re-running `prepare` updates that recipe's binding. After editing a recipe, prepare it again.
Both recipe versions can live under `replay/`; no second file in `sessions/` is needed. An explicit
path avoids a same-named `sessions/` recipe taking precedence.

Real `replay prepare` now pulls missing recipe-selected runtime images by default, including
disabled players and replay camera variants. Use `--pull always` to refresh selected references
or `--pull never` for cached images only. It starts no deployment services; check and all dry-run
forms remain read-only. Preparation pulls require Rig v0.2.83 or later. See
[runtime images](REPLAY.md#runtime-images).

`--fast` reuses the local hash cache populated by normal prepare/replay, with fresh file identity
checks; changed or uncached files are hashed normally. It does not skip runtime or startup checks,
and it does not remove the legacy 20-second delay (`--start-delay 0` controls that separately).
Omit `--fast` for fresh byte verification. See [repeat replay](REPLAY.md#faster-repeated-replays).

Recipe `inputs` and repeatable `--input bags=profile:NAME` / `--input instance:NAME=original`
select proxies directly. The older `--use-proxies` / `proxies` mechanism is still supported for
service exports; it is not required by the unified selectors above.

`rig run replay` also accepts every `rig replay` option. `--skip-service` matches the service
key in `vehicle.yaml`, across enabled and disabled instances, for ordinary/version-1 replay.
Version-2 shared recipes use an exact `session.instances` list instead and reject service
inclusion/exclusion flags. Ordinary skip selection uses recorded graph epochs to
exclude topics published exclusively by those instances. Shared topics such as `/tf` stay
eligible; without graph evidence, use exact recipe `playback.exclude` entries for known outputs.
The new run records `replay.skipped` for provenance. A skipped
instance cannot also be named under test or requested with `--live`. With no data topics, an
available bag can still drive a clock-only timeline. See [Replay preparation](REPLAY.md).

For ordinary/version-1 replay, positional names select `name:` instances; repeat
`--include-service SERVICE` to start every instance with that `service:` key. For example,
`name: x, service: x-pipeline-ros2` means `rig replay RUN x` or
`rig replay RUN --include-service x-pipeline-ros2`. When supplying positional names with a
recipe, include `RUN` first; otherwise the first name is parsed as the run.

Recorded ROS calls default to unambiguous servers in the started set, excluding targets with a
known selected client. Prepare/run inspect request contents in the chosen bag window; check
only reuses cached evidence. Recipe `playback.services: []` disables recorded calls; a nonempty
list manually selects targets, and a call script replaces recorded requests.

## 6 — iterate

| change                  | loop                                                              |
|-------------------------|-------------------------------------------------------------------|
| sensor config only      | edit → `rig bake --tag v2` → scp/extract → `./run.sh up`          |
| on-vehicle image edit  | `./rig image swap INSTANCE TAG [--component KEY]` stages a local image. Add `--apply` for a targeted restart. [Field workflow](field-image-swaps-plan.md#operator-workflow) |
| service code/images     | `rig build` → `rig bake --tag v2` → ship → `./run.sh up`          |
| field tweak on-vehicle  | edit the extracted tree's config → `./rig up` (re-renders live)   |
| save a field state      | on the vehicle: `./rig bake --tag day3-final [--bundle-images]` — re-bakes the extracted tree (local edits included) and stamps its parent artifact (lineage) |
| new service             | `rig rigify <dir>` (descriptor + launcher skeleton + example config, analysis-seeded; never overwrites) → finish TODOs → `rig certify --repo` until green → `rig add <name\|path>` (routes services.yaml + copies the example config + adds the vehicle.yaml row: infra ENABLED, sensor/autonomy a commented menu row) |

Teardown: `./run.sh down` (volumes survive); final removal `rig down --purge`. Leaving the machine
entirely: `rig cleanup` (or `./run.sh cleanup` in an artifact) — removes the deployment's images +
volumes (never containers, never RIG_DATA_DIR); `--dry-run` shows the sweep, `--keep-volumes` limits
it to images. Then the tree is safe to delete. Dev registry off:
`docker rm -f registry` (keep the `registry-data` volume unless you're truly done).

## Gotchas (each learned the hard way)

- Build registry precedence: `--registry`, deployment `vehicle.local.yaml`, machine
  `/etc/rig/vehicle.local.yaml`, then `vehicle.yaml` (`images.registry` in each file). Build prints the
  selected source. Bake uses `vehicle.yaml` or `--registry` and excludes local overrides. **There is no
  `$REGISTRY` env var.** Keep the vehicle-reachable address in `vehicle.yaml` before baking.
- Registry trust is needed on **both** machines, **with the port** — a bare IP doesn't match `IP:5000`.
- **MERGE** the Jetson's `daemon.json` — overwriting drops the `nvidia` runtime the camera needs.
- One `images.tag` (version) + one `platform:` per host: platform-agnostic services pull `:<tag>`,
  matrix services pull `:<tag>-<platform>` (certify enforces both). A platform-valued tag with no
  `platform:` is the deprecated legacy spelling.
- The registry must keep its volume between `rig build` and the vehicle's first pull (digests die with it).
- The baked tree runs the compose-only scripts, not the vendored launchers — those may carry `build:`.
- ROS 2 names: no hyphens, no leading digits — the instance name normally becomes a ROS namespace.
- Two cameras = two shm/NVENC budgets and two unique webrtc signalling ports (doctor flags clashes).
