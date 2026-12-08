"""Instance-local desired state, content identity, targeting and rollback."""
import contextlib
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rig_cli import RigError, field_docker as engine, field_images as field

BASE = "sha256:" + "a" * 64
PATCH = "sha256:" + "b" * 64
NEW = "sha256:" + "c" * 64


class FieldImages(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        (self.root / "metadata.yaml").write_text("tag: lab\n")
        self.compose = self.root / "compose.yaml"
        self.compose.touch()
        self.project = "cam-a"
        self.sensor = SimpleNamespace(name="cam-a", enabled=True, service="camera")
        self.manifest = SimpleNamespace(vehicle="lab", vehicle_id=4, data_dir=None, arch="arm64",
                                        select=lambda *_a, **_kw: [self.sensor])
        self.desc = {"camera": SimpleNamespace(supports_states=False)}
        self.model = {"services": {"camera": {"image": "lab/base:v1"}, "bridge": {"image": "lab/base:v1"}}}
        self.refs = {BASE: BASE, PATCH: PATCH, NEW: NEW, "lab/base:v1": BASE, "lab/field:test": PATCH}
        self.observed = []
        self.actions = []
        self.mock("rig_cli.field_runtime.base_model", return_value=(self.compose, self.model))
        self.mock("rig_cli.field_images.engine_id", return_value="local")
        self.mock("rig_cli.field_images.project_locks", side_effect=lambda *_: contextlib.nullcontext())
        self.mock("rig_cli.field_images._record",
                  side_effect=lambda *a, **kw: self.actions.append((a[4], a[5])))
        self.mock("rig_cli.field_docker.containers", side_effect=lambda *a: self.observed)
        self.mock("rig_cli.field_docker.check_config")
        self.mock("rig_cli.image_catalog.docker_arch", return_value="arm64")
        self.mock("rig_cli.field_docker.image", side_effect=self.image)
        self.mock("rig_cli.field_docker.retain", side_effect=self.retain)
        self.mock("rig_cli.field_docker.docker")

    def mock(self, name, **kw):
        return self.stack.enter_context(patch(name, **kw))

    def image(self, ref, *, optional=False):
        if ref in self.refs:
            return {"Id": self.refs[ref], "Os": "linux", "Architecture": "arm64", "Config": {},
                    "RepoDigests": ["registry/node@" + self.refs[ref]]}
        if not optional:
            raise RigError(f"missing {ref}")

    def retain(self, root, image_id):
        name = engine.alias(root, image_id)
        self.refs[name] = image_id
        return name

    def command(self, action, component="camera", **kwargs):
        args = dict(cmd="image-" + action, instance=self.sensor.name, image="lab/field:test",
                    component=component, apply=False, dry_run=False, format="table")
        args.update(kwargs)
        return field.command(SimpleNamespace(**args), self.root, self.manifest, self.desc)

    def row(self):
        return field.read_state(self.root)["selections"].get("cam-a", {}).get("camera")

    def start(self, image_id=BASE):
        self.observed = [{"Id": "d" * 64, "Image": image_id, "State": {"Running": True},
                          "Config": {"Labels": {"com.docker.compose.project.config_files": str(self.compose)}}}]

    def test_different_instances_and_components_keep_independent_selections(self):
        self.command("swap")
        self.assertEqual(self.row()["requested_ref"], "lab/field:test")
        self.refs["lab/field:test"] = NEW
        selected = field.effective_rows(self.root, self.manifest, "cam-a", self.model)
        self.assertEqual(set(selected), {"camera"})
        self.assertEqual(selected["camera"]["effective_id"], PATCH)
        self.assertEqual(field.effective_rows(self.root, self.manifest, "cam-b", self.model), {})
        self.assertEqual(self.actions[0][0], "stage")

    def test_ambiguous_component_and_dry_run_have_no_state(self):
        with self.assertRaisesRegex(RigError, "camera .*bridge"):
            self.command("swap", component=None)
        self.command("swap", dry_run=True)
        self.assertFalse((self.root / "var").exists())

    def test_combined_apply_on_stopped_container_only_stages(self):
        create = self.mock("rig_cli.field_docker.recreate")
        self.command("swap", apply=True)
        create.assert_not_called()
        self.assertEqual(self.row()["phase"], "staged")

    def test_staged_apply_consumes_saved_id_after_requested_tag_moves(self):
        self.command("swap")
        self.refs["lab/field:test"] = NEW
        self.start()
        create = self.mock("rig_cli.field_docker.recreate")
        wait = self.mock("rig_cli.field_docker.wait_ready", return_value={})
        self.command("apply")
        self.assertEqual(self.row()["phase"], "active")
        self.assertEqual(wait.call_args.args[-1], PATCH)
        self.assertEqual(create.call_args.args[-2:], ("camera", engine.alias(self.root, PATCH)))

    def test_restage_from_active_field_and_restore(self):
        self.command("swap")
        field.converged(self.root, self.manifest, "cam-a", "camera", PATCH)
        self.start(PATCH)
        self.command("swap", image=NEW)
        self.assertIn(PATCH, field._image_ids(field.read_state(self.root)))
        self.mock("rig_cli.field_docker.recreate")
        wait = self.mock("rig_cli.field_docker.wait_ready", return_value={})
        self.command("apply")
        self.assertEqual(wait.call_args.args[-1], NEW)
        self.start(NEW)
        self.command("restore")
        self.assertEqual(self.row()["last_verified_id"], NEW)
        self.command("apply")
        self.assertEqual(wait.call_args.args[-1], BASE)
        self.assertIsNone(self.row())

    def test_failed_apply_holds_bad_candidate_after_rollback(self):
        self.command("swap")
        self.start()
        self.mock("rig_cli.field_docker.recreate")
        self.mock("rig_cli.field_docker.wait_ready", side_effect=[RigError("unhealthy"), {}])
        with self.assertRaisesRegex(RigError, "verified rollback"):
            self.command("apply")
        self.assertEqual(self.row()["image_id"], PATCH)
        self.assertEqual(self.row()["effective_id"], BASE)
        self.assertEqual(self.row()["phase"], "held")
        self.assertEqual(self.row()["requested_repo_digests"], ["registry/node@" + PATCH])
        self.assertEqual(self.row()["repo_digests"], ["registry/node@" + BASE])
        self.assertEqual([x[0] for x in self.actions], ["stage", "apply-begin", "failed", "rollback"])
        self.assertNotIn("pending", field.read_state(self.root))

    def test_stale_replaced_tag_blocks_and_stopped_restore_works_without_candidate(self):
        self.command("swap")
        self.refs[engine.alias(self.root, PATCH)] = NEW
        with self.assertRaisesRegex(RigError, "needs exact local image"):
            field.effective_rows(self.root, self.manifest, "cam-a", self.model)
        del self.refs[PATCH]
        self.command("restore", apply=True)
        self.assertEqual(self.row()["phase"], "restoring")
        self.assertEqual(self.row()["requested_repo_digests"], ["registry/node@" + BASE])
        self.assertEqual(self.row()["repo_digests"], ["registry/node@" + BASE])
        field.converged(self.root, self.manifest, "cam-a", "camera", BASE)
        self.assertIsNone(self.row())

    def test_foreign_project_and_stateful_preflight_leave_state_untouched(self):
        self.start()
        self.observed[0]["Config"]["Labels"]["com.docker.compose.project.config_files"] = "/other/compose.yaml"
        with self.assertRaisesRegex(RigError, "another or unknown deployment"):
            self.command("swap", apply=True)
        self.start()
        self.desc["camera"].supports_states = True
        with self.assertRaisesRegex(RigError, "posture"):
            self.command("swap", apply=True)
        self.assertIsNone(self.row())

    def test_rollback_failure_persists_recovery_and_blocks_target_only(self):
        self.command("swap")
        self.start()
        self.mock("rig_cli.field_docker.recreate")
        self.mock("rig_cli.field_docker.wait_ready", side_effect=RigError("unhealthy"))
        with self.assertRaisesRegex(RigError, "rollback failed"):
            self.command("apply")
        with self.assertRaisesRegex(RigError, "interrupted"):
            field.effective_rows(self.root, self.manifest, "cam-a", self.model)
        self.assertEqual(field.effective_rows(self.root, self.manifest, "cam-b", self.model), {})
        self.observed = []
        self.command("restore")
        self.assertNotIn("pending", field.read_state(self.root))
        self.assertEqual(self.row()["effective_id"], BASE)

    def test_preserve_complete_ordered_logs_and_leave_prior_file_on_failure(self):
        self.manifest.data_dir = str(self.root)
        run_dir = self.root / "runs/field"
        self.mock("rig_cli.runs.current_run", return_value=("field", run_dir, {}))
        dest = run_dir / ".rig/logs/field-123.log"
        logs = (b"sensor message\n" * 12000) + b"sensor shutting down\n"

        def stream(argv, *, stdout, stderr):
            self.assertEqual(argv, ["docker", "logs", "--timestamps", "123"])
            self.assertEqual(stderr, subprocess.STDOUT)
            self.assertNotEqual(stdout.fileno(), -1)
            stdout.write(logs)
            return subprocess.CompletedProcess(argv, 0)

        call = self.mock("rig_cli.field_images.subprocess.run", side_effect=stream)
        field._log_before_removal(self.manifest, "123")
        self.assertEqual(dest.read_bytes(), logs)
        call.side_effect = None
        call.return_value = subprocess.CompletedProcess([], 1)
        with self.assertRaisesRegex(RigError, "docker logs failed"):
            field._log_before_removal(self.manifest, "123")
        self.assertEqual(dest.read_bytes(), logs)
        self.assertEqual(list(dest.parent.iterdir()), [dest])

    def test_corrupt_state_is_not_treated_as_empty(self):
        p = self.root / "var/image-overrides/state.json"
        p.parent.mkdir(parents=True)
        p.write_text("{")
        with self.assertRaisesRegex(RigError, "cannot read field image state"):
            field.read_state(self.root)


if __name__ == "__main__":
    unittest.main()
