"""Add the current field-image runtime to a sibling copy of a v0.2.89 bake."""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from . import RigError, __version__, bake
from .common import eprint, load_yaml, safe_component
from .manifest import project_name

# Fingerprint of the Python sources shipped by the release, independent of mtimes/pycache.
_RELEASE_PACKAGE = "ebd4e5fdf985f70a2a3734793e3f296cbe65e968ce454513a4c796d03c28fdec"
_PAYLOAD = ("metadata.yaml", "vehicle.yaml", "services.yaml", "config", "services", "compose",
            "images.tar", "rig.lock", "vehicle.local.yaml", "vehicle.local.example.yaml",
            "fleet.yaml", "sessions", "provision.sh")


def _package_hash(package):
    digest = hashlib.sha256()
    for file in sorted(package.rglob("*.py")):
        digest.update(file.relative_to(package).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def _scripts(root, output, meta, *, runtime_version):
    """Reproduce generated scripts from the release inputs without executing the old CLI."""
    vehicle = load_yaml(root / "vehicle.yaml")
    bundle = meta.get("bundle") or {}
    if not meta.get("fleet"):
        rows = [(tier, row) for tier, group in (("infra", "infra"), ("sensor", "sensors"),
                                                ("autonomy", "autonomy"))
                for row in vehicle.get(group, []) if row.get("enabled", True)]
        identity = vehicle.get("vehicle_id")
        by_name = {row["name"]: (tier, row) for tier, row in rows}
        entries = []
        for name in meta.get("compose_only", []):
            safe_component(name, what="frozen instance name")
            tier, row = by_name[name]
            path = Path("compose") / name / "docker-compose.yaml"
            model = load_yaml(root / path)
            for _, service in bake._services(model):
                for mount in service.get("volumes") or []:
                    if isinstance(mount, dict) and mount.get("type") == "bind":
                        source = Path(mount["source"])
                        if source.is_absolute() and source.resolve().is_relative_to(root):
                            raise RigError(f"{name} bind {source} still points into the old extraction")
            entries.append(dict(sensor=name, tier=tier, order=row["order"], project=project_name(name, identity),
                                compose=str(path), external_volumes=bake._external_volume_names(model)))
        ctx = None
        if meta.get("data_dir"):
            if Path(meta["data_dir"]).resolve().is_relative_to(root):
                raise RigError("the run registry is inside the old extraction; move it before upgrading")
            ctx = dict(data_dir=meta["data_dir"], vehicle=vehicle["vehicle"], vehicle_id=identity,
                       tag=meta["tag"], rig_version=runtime_version,
                       projects=[project_name(r["name"], identity) for _, r in rows])
            bake._write_run_scripts(output, ctx)
        if entries:
            images = meta["images"]
            digests = {ref: digest for ref, digest in images.items() if digest}
            ids = bundle.get("image_ids")
            bake._write_scripts(output, entries, bundle_ids=ids, bundle_accepted_ids=bundle.get("accepted_ids"),
                                run_ctx=ctx, aliases={} if ids else digests,
                                cleanup_refs=sorted(ids or (set(images) | set(digests.values()))),
                                target=meta["target"])
    if bundle:
        bake._write_bundle_guard(output, bundle)
    bake._write_bootstrap(output)


def upgrade_runtime(old_root: Path, into: Path) -> int:
    root = old_root.resolve()
    dest = into.absolute()
    if dest.parent.resolve() != root.parent or dest.exists() or dest.is_symlink():
        raise RigError("--into must name a new sibling directory of the existing extraction")
    meta = load_yaml(root / "metadata.yaml")
    if meta.get("rig_version") != "0.2.89" or meta.get("kind") or (root / "runtime-features.yaml").exists():
        raise RigError("runtime upgrade requires an original v0.2.89 deployment artifact")
    if (root / "var/sessions/current.json").exists() or (root / "var/image-overrides/state.json").exists():
        raise RigError("the source has an active session or image selection")
    try:
        original_cli = ((root / "rig").read_text() == bake._RIG_SHIM
                        and _package_hash(root / "rig_cli") == _RELEASE_PACKAGE)
    except (OSError, UnicodeError) as exc:
        raise RigError(f"cannot read the original v0.2.89 runtime: {exc}") from exc
    if not original_cli:
        raise RigError("the artifact's CLI differs from the v0.2.89 release; review it before upgrading")

    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".rig-upgrade-") as tmp:
        output = Path(tmp) / "deployment"
        output.mkdir()
        try:
            # The original run scripts embed the version of Rig that baked them.
            _scripts(root, output, meta, runtime_version=meta["rig_version"])
            generated = {p.name for p in output.glob("*.sh")}
            original = {p.name for p in root.glob("*.sh")} - {"provision.sh"}
            if original != generated:
                raise RigError(f"unexpected or missing generated scripts: {sorted(original ^ generated)}")
            for name in sorted(generated):
                actual = (root / name).read_text()
                updated = (output / name).read_text()
                hook = bake._field_shell_hook(name[:-3])
                release_script = updated.replace("\n".join(hook) + "\n", "", 1) if hook else updated
                if release_script != actual:
                    raise RigError(f"{name} differs from its v0.2.89 generated form; review it before upgrading")

            # The scripts we install must identify the upgraded runtime in future runs.
            _scripts(root, output, meta, runtime_version=__version__)
            for name in _PAYLOAD:
                src = root / name
                if src.is_symlink():
                    raise RigError(f"cannot relocate a linked deployment input: {src}")
                if src.is_dir():
                    shutil.copytree(src, output / name, symlinks=True,
                                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
                elif src.is_file():
                    shutil.copy2(src, output / name)
            for item in output.rglob("*"):
                if item.is_symlink() and not (item.resolve().is_relative_to(output) and item.exists()):
                    raise RigError(f"deployment link cannot be relocated: {item.relative_to(output)}")
            if meta.get("bundle"):
                from .image_archive import archive_identities
                bundle = meta["bundle"]
                verified = archive_identities(output / "images.tar", bundle["image_ids"], meta["target"]["arch"])
                if verified.get("accepted_ids") != bundle.get("accepted_ids"):
                    raise RigError("copied archive image identities differ from the baked bundle")
            bake._stage_rig(output)
            (output / "runtime-upgrade.yaml").write_text(
                f"artifact_version: 0.2.89\nruntime_version: {__version__}\nfield_images: 1\n")
            if dest.exists() or dest.is_symlink():
                raise RigError(f"destination appeared during upgrade: {dest}")
            os.rename(output, dest)
        except (OSError, KeyError, ValueError) as exc:
            raise RigError(f"could not upgrade the artifact: {exc}") from exc
    eprint(f"field-image runtime ready in {dest}. Stop the old project before switching directories.")
    return 0
