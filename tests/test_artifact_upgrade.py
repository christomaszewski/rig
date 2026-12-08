"""Runtime upgrade refusal preserves the original extraction and its neighboring directories."""
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from rig_cli import RigError, artifact_upgrade, bake


class LegacyRuntime(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = pathlib.Path(work.name) / "original"
        self.root.mkdir()
        self.into = self.root.parent / "new"
        (self.root / "rig").write_text(bake._RIG_SHIM)
        (self.root / "metadata.yaml").write_text(yaml.safe_dump({"rig_version": "0.2.89", "fleet": True}))
        (self.root / "vehicle.yaml").write_text("vehicle: template\n")
        bake._write_bootstrap(self.root)
        # The legacy fleet fixture has no frozen scripts. Only the release package
        # fingerprint is stubbed; the Docker trial separately bakes with the released CLI.
        patcher = mock.patch.object(artifact_upgrade, "_package_hash", return_value=artifact_upgrade._RELEASE_PACKAGE)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_frozen_registry_scripts_verify_old_version_and_record_new_version(self):
        data_dir = str(self.root.parent / "data")
        ctx = dict(data_dir=data_dir, vehicle="test", vehicle_id=1, tag="base",
                   projects=["worker-vehicle-1"])
        row = dict(name="worker", order=10)
        vehicle = dict(vehicle="test", vehicle_id=1, sensors=[row])
        target = dict(os="linux", arch="amd64")
        meta = dict(rig_version="0.2.89", tag="base", data_dir=data_dir,
                    compose_only=["worker"], images={}, target=target)
        (self.root / "vehicle.yaml").write_text(yaml.safe_dump(vehicle))
        (self.root / "metadata.yaml").write_text(yaml.safe_dump(meta))
        compose = self.root / "compose/worker/docker-compose.yaml"
        compose.parent.mkdir(parents=True)
        compose.write_text("services: {worker: {image: 'test/worker:base'}}\n")
        entry = dict(sensor="worker", tier="sensor", order=10, project="worker-vehicle-1",
                     compose="compose/worker/docker-compose.yaml", external_volumes=[])
        with mock.patch.object(bake, "__version__", "0.2.89"), \
                mock.patch.object(bake, "_field_shell_hook", return_value=[]):
            bake._write_run_scripts(self.root, ctx)
            bake._write_scripts(self.root, [entry], run_ctx=ctx, cleanup_refs=[], target=target)

        with mock.patch.object(bake, "__version__", "0.2.90"), \
                mock.patch.object(artifact_upgrade, "__version__", "0.2.90"):
            self.assertEqual(artifact_upgrade.upgrade_runtime(self.root, self.into), 0)
        for name in ("up.sh", "new-run.sh"):
            self.assertIn("echo 'rig_version: 0.2.89'", (self.root / name).read_text())
            self.assertIn("echo 'rig_version: 0.2.90'", (self.into / name).read_text())

    def test_existing_destination_is_preserved(self):
        self.into.mkdir()
        marker = self.into / "keep"
        marker.write_text("original")
        with self.assertRaisesRegex(RigError, "new sibling"):
            artifact_upgrade.upgrade_runtime(self.root, self.into)
        self.assertEqual(marker.read_text(), "original")

    def test_custom_bootstrap_survives_rejection(self):
        original = (self.root / "run.sh").read_text() + "# local change\n"
        (self.root / "run.sh").write_text(original)
        with self.assertRaisesRegex(RigError, "generated form"):
            artifact_upgrade.upgrade_runtime(self.root, self.into)
        self.assertFalse(self.into.exists())
        self.assertEqual((self.root / "run.sh").read_text(), original)

    def test_upgrade_preserves_inputs_and_omits_transient_state(self):
        (self.root / "var").mkdir()
        (self.root / "var" / "old-state").write_text("old runtime")
        self.assertEqual(artifact_upgrade.upgrade_runtime(self.root, self.into), 0)
        self.assertEqual((self.root / "vehicle.yaml").read_bytes(), (self.into / "vehicle.yaml").read_bytes())
        self.assertFalse((self.root / "runtime-features.yaml").exists())
        self.assertTrue((self.into / "runtime-features.yaml").exists())
        self.assertFalse((self.into / "var" / "old-state").exists())


if __name__ == "__main__":
    unittest.main()
