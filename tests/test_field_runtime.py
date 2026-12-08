"""Validate the ordinary launch routes for field selections without a Docker daemon."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rig_cli import RigError, bake, field_runtime as runtime
from rig_cli.descriptor import load_descriptor
from rig_cli.dispatch import Outcome
from rig_cli.manifest import Manifest, RosSettings, Sensor
from rig_cli.session_runtime import session_lock


class FieldRuntime(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "services" / "example"
        self.repo.mkdir(parents=True)
        (self.repo / "rigging.yaml").write_text("service: example\nlauncher: launch\n")
        launcher = self.repo / "launch"
        launcher.write_text("#!/bin/sh\ncat compose.yaml\n")
        launcher.chmod(0o755)
        self.base = {"services": {"node": {"image": "base:v1"}, "peer": {"image": "base:v1"}}}
        (self.repo / "compose.yaml").write_text(yaml.safe_dump(self.base))
        self.desc = load_descriptor("example", self.repo)
        self.descs = {"example": self.desc}
        self.pairs = []
        for name in ("front", "rear"):
            path = self.root / "compose" / name / "docker-compose.yaml"
            path.parent.mkdir(parents=True)
            path.write_text(yaml.safe_dump(self.base))
            cfg = self.root / f"{name}.yaml"
            cfg.write_text(f"name: {name}\nservice: example\n")
            self.pairs.append((Sensor(name, "example", cfg, True, 10), self.desc))
        self.manifest = Manifest(vehicle="test", ros=RosSettings(0, "rmw_zenoh_cpp", None),
                                 sensors=[s for s, _ in self.pairs])
        meta = {"tag": "test", "compose_only": ["front", "rear"]}
        (self.root / "metadata.yaml").write_text(yaml.safe_dump(meta))
        target = self.root / "var/image-overrides/state.json"
        target.parent.mkdir(parents=True)
        self.row = dict(baseline_ref="base:v1", baseline_id="sha256:" + "b"*64,
                        requested_ref="field:fix", image_id="sha256:" + "a"*64,
                        effective_ref="field:fix", effective_id="sha256:" + "a"*64,
                        effective_alias="rig-field/demo:fix", phase="staged", platform="linux/arm64")
        self.state = {"version": 1, "identity": {}, "selections": {"front": {"node": self.row}}}
        target.write_text(json.dumps(self.state))
        self.containers = self.patch("rig_cli.field_docker.containers", return_value=[])
        self.patch("rig_cli.field_images._validate")
        self.patch("rig_cli.field_images._verify_alias")

    def patch(self, target, **kwargs):
        mock = patch(target, **kwargs)
        self.addCleanup(mock.stop)
        return mock.start()

    def plan(self, **kwargs):
        return runtime.prepare(self.root, self.manifest, self.descs, self.pairs, {}, **kwargs)

    def test_frozen_overlay_is_only_one_key_in_one_project(self):
        plan = self.plan(frozen=True)
        front, _ = plan.commands["front"]
        rear, _ = plan.commands["rear"]
        self.assertEqual(front.count("-f"), 2)
        overlay = Path(front[front.index("-f", front.index("-f") + 1) + 1])
        self.assertEqual(yaml.safe_load(overlay.read_text()), {
            "services": {"node": {"image": self.row["effective_alias"], "pull_policy": "never"}}})
        self.assertEqual(rear.count("-f"), 1)
        self.assertIn(str(self.root / "compose/rear/docker-compose.yaml"), rear)
        self.assertEqual(yaml.safe_load((self.root / "compose/front/docker-compose.yaml").read_text()), self.base)

    def test_registry_direct_routes_only_modified_instance_through_compose(self):
        plan = self.plan(dry_run=True)
        self.assertEqual(set(plan.commands), {"front"})
        self.assertFalse((self.root / "var/image-overrides/compose").exists())
        self.assertIn("--no-build", plan.commands["front"][0])
        output = io.StringIO()
        with redirect_stdout(output):
            runtime.print_config(self.root, self.manifest, self.descs, self.pairs)
        front, rear = yaml.safe_load_all(output.getvalue())
        self.assertEqual(front["services"]["peer"]["image"], rear["services"]["node"]["image"])
        self.assertEqual(front["services"]["node"]["image"], self.row["effective_alias"])

    def test_templated_bundle_membership_checked_before_overlay(self):
        (self.root / "metadata.yaml").write_text("fleet: true\nbundle: {refs: {'else:v1': alias:v1}}\n")
        with self.assertRaisesRegex(RigError, "does not contain base:v1"):
            self.plan(dry_run=True)

    def test_interrupted_first_live_apply_blocks_only_its_target(self):
        self.state.update(selections={}, pending={
            "step": "applying", "component": "node", "instance": "front", "candidate": self.row,
            "previous_image": self.row["baseline_id"], "model_digest": "fingerprint",
            "previous_ref": "base:v1", "operation": "operation"})
        (self.root / "var/image-overrides/state.json").write_text(json.dumps(self.state))
        with self.assertRaisesRegex(RigError, "interrupted"):
            self.plan()
        self.assertIsNone(runtime.prepare(self.root, self.manifest, self.descs, self.pairs[1:], {}))

    def test_failed_start_keeps_selection_staged_even_when_old_process_still_runs(self):
        plan = self.plan(frozen=True)
        self.patch("rig_cli.dispatch.run_lifecycle",
                   return_value=[Outcome(self.pairs[0][0], 1), Outcome(self.pairs[1][0], 0)])
        recorded = self.patch("rig_cli.field_evidence.record_start",
                              return_value={"front": {"node": self.row["effective_id"]}})
        converged = self.patch("rig_cli.field_images.converged")
        self.assertEqual(runtime.start(self.root, self.manifest, self.descs, self.pairs, {}, plan), 1)
        recorded.assert_called_once()
        converged.assert_not_called()

    def test_missing_observed_image_fails_ordinary_start(self):
        plan = self.plan(frozen=True)
        self.patch("rig_cli.dispatch.run_lifecycle", return_value=[Outcome(self.pairs[0][0], 0)])
        self.patch("rig_cli.field_evidence.record_start", return_value={})
        self.assertEqual(runtime.start(self.root, self.manifest, self.descs, self.pairs, {}, plan), 1)

    def test_project_owned_by_another_root_cannot_be_recreated(self):
        plan = self.plan(frozen=True)
        self.containers.return_value = [{"Id": "foreign", "Config": {"Labels": {
            "com.docker.compose.project.config_files": "/another/extraction/compose.yaml"}}}]
        launch = self.patch("rig_cli.dispatch.run_lifecycle")
        with self.assertRaisesRegex(RigError, "another or unknown deployment"):
            runtime.start(self.root, self.manifest, self.descs, self.pairs, {}, plan)
        launch.assert_not_called()

    def test_missing_feature_stamp_does_not_hide_selections_or_block_down(self):
        bake._write_scripts(self.root, [])
        (self.root / "var/image-overrides/state.json").write_text("{")
        start = subprocess.run([str(self.root / "up.sh")], text=True, capture_output=True)
        self.assertNotEqual(start.returncode, 0)
        self.assertIn("feature stamp is missing", start.stderr)
        (self.root / "runtime-features.yaml").write_text("field_images: 1\n")
        stop = subprocess.run([str(self.root / "down.sh")], text=True, capture_output=True)
        self.assertEqual(stop.returncode, 0, stop.stderr)

    def test_frozen_entry_point_locks_before_testing_for_field_state(self):
        (self.root / "runtime-features.yaml").write_text("field_images: 1\n")
        (self.root / "var/image-overrides/state.json").unlink()
        bake._write_scripts(self.root, [])
        with session_lock(self.root):
            result = subprocess.run([str(self.root / "up.sh")], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("transition is in progress", result.stderr)


if __name__ == "__main__":
    unittest.main()
