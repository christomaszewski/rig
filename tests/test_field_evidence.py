"""The run directory distinguishes each field tag from the images actually observed on Docker."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rig_cli import RigError, field_evidence, rundiff, runs
from rig_cli.common import load_yaml
from rig_cli.manifest import project_name

BASE_REF = "vehicle/camera:release"
PATCH_REF = "field/camera:fix-1"
BASE = "sha256:" + "1" * 64
PATCH = "sha256:" + "2" * 64
PIN = {"baseline_ref": BASE_REF, "baseline_id": BASE, "requested_ref": PATCH_REF,
       "image_id": PATCH, "effective_ref": PATCH_REF, "effective_id": PATCH, "phase": "selected"}


def container(instance, tag, image, cid, *, state="running", oneoff=False):
    labels = {"com.docker.compose.project": project_name(instance, 1),
              "com.docker.compose.service": "camera", "com.docker.compose.oneoff": str(oneoff)}
    return {"Id": cid, "Image": image, "Config": {"Image": tag, "Labels": labels},
            "State": {"Status": state}}


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / "deployment"
        self.data = Path(work.name) / "data"
        self.manifest = SimpleNamespace(data_dir=str(self.data), sensors=[
            SimpleNamespace(name=x, enabled=True) for x in ("front", "rear")],
            vehicle="vehicle", vehicle_id=1, run_capture=False)
        self.state = {"selections": {"front": {"camera": PIN}}}
        directory = self.root / "var" / "image-overrides"
        directory.mkdir(parents=True)
        (directory / "state.json").write_text("{}")
        self.refs = {x: {"camera": BASE_REF} for x in ("front", "rear")}
        self.docker = {
            "front-vehicle-1": [container("front", BASE_REF, BASE, "front-old")],
            "rear-vehicle-1": [container("rear", BASE_REF, BASE, "rear-unchanged"),
                               container("rear", PATCH_REF, PATCH, "scratch", oneoff=True)]}
        for instance in self.refs:
            dest = self.root / "compose" / instance / "docker-compose.yaml"
            dest.parent.mkdir(parents=True)
            dest.write_text(json.dumps({"services": {"camera": {"image": BASE_REF}}}))
        for target, kwargs in (("rig_cli.field_images.read_state", {"return_value": self.state}),
                               ("rig_cli.field_docker.containers", {"side_effect": self.docker.__getitem__}),
                               ("rig_cli.runs._remember", {})):
            mock = patch(target, **kwargs)
            mock.start()
            self.addCleanup(mock.stop)

    def open(self, **opts):
        name = runs._open_run(self.manifest, self.root, self.data, "capture", **opts)
        return self.data / "runs" / name

    def read(self, run):
        return load_yaml(run / ".rig" / field_evidence.FILE)

    def test_new_run_and_post_start_preserve_requested_tag_and_observe_both_instances(self):
        run = self.open()
        first = self.read(run)
        staged = first["instances"]["front"]["camera"]
        self.assertEqual((staged["requested_ref"], staged["image_id"]), (PATCH_REF, PATCH))
        self.assertEqual(staged["observed"][0]["image_id"], BASE)
        self.docker["front-vehicle-1"] = [container("front", PATCH, PATCH, "front-recreated")]
        verified = field_evidence.record_start(self.root, self.manifest, self.refs, baselines=self.refs)
        self.assertEqual(verified, {"front": {"camera": PATCH}, "rear": {"camera": BASE}})
        active = self.read(run)
        self.assertEqual([e["action"] for e in active["events"]], ["run-open", "start"])
        front = active["instances"]["front"]["camera"]
        rear = active["instances"]["rear"]["camera"]
        self.assertEqual((front["requested_ref"], front["observed"][0]["image_id"]), (PATCH_REF, PATCH))
        self.assertEqual((rear["baseline_ref"], rear["observed"][0]["container_id"]),
                         (BASE_REF, "rear-unchanged"))
        self.assertNotIn("requested_ref", rear)
        self.assertEqual(len(rear["observed"]), 1)
        # A partial later start must not remove the other instance's last observation.
        field_evidence.record_start(self.root, self.manifest, ["front"], baselines=self.refs)
        self.assertEqual(self.read(run)["instances"]["rear"], active["instances"]["rear"])

    def test_stage_and_rollback_are_idempotent_and_visible_even_after_restoring(self):
        before = self.open()
        after = self.open()
        for action, row in (("stage", PIN), ("stage", PIN), ("rollback", PIN)):
            field_evidence.record_change(self.root, self.manifest, "front", "camera", action,
                                         row, operation_id="test/op")
        self.assertEqual([x["action"] for x in self.read(after)["events"]],
                         ["run-open", "stage", "rollback"])
        self.assertEqual(len(list((self.root / "var/image-overrides/history").glob("*.json"))), 2)
        report = rundiff.compare(before, after)
        changes = {entry["key"]: entry for entry in report["differs"]
                   if entry["section"] == "field image history"}
        self.assertEqual(set(changes), {"front/camera"})
        self.assertEqual(changes["front/camera"]["b"][-1]["action"], "rollback")
        self.assertEqual(changes["front/camera"]["b"][-1]["observed_ids"], [BASE])
        # Recovery replay of an old operation after run rotation belongs to the original run.
        later = self.open()
        field_evidence.record_change(self.root, self.manifest, "front", "camera", "stage",
                                     PIN, operation_id="test/op")
        self.assertEqual([x["action"] for x in self.read(later)["events"]], ["run-open"])

    def test_first_swap_after_a_baseline_only_start_observes_the_unchanged_sibling(self):
        (self.root / "var/image-overrides/state.json").unlink()
        run = self.open()
        self.assertFalse((run / ".rig" / field_evidence.FILE).exists())
        field_evidence.record_change(self.root, self.manifest, "front", "camera", "stage",
                                     PIN, operation_id="field")
        doc = self.read(run)
        self.assertEqual([e["action"] for e in doc["events"]], ["observation", "stage"])
        self.assertEqual(doc["instances"]["front"]["camera"]["requested_ref"], PATCH_REF)
        self.assertEqual(doc["instances"]["rear"]["camera"]["observed"][0]["image_id"], BASE)

    def test_inspection_failure_is_unknown_and_does_not_verify_a_restore(self):
        run = self.open()
        with patch("rig_cli.field_docker.containers", side_effect=RigError("daemon unavailable")):
            self.assertEqual(field_evidence.record_start(self.root, self.manifest, self.refs,
                                                        baselines=self.refs), {})
        row = self.read(run)["instances"]["front"]["camera"]
        self.assertEqual(row["requested_ref"], PATCH_REF)
        self.assertIn("daemon unavailable", row["observation_error"])
        self.assertEqual(row["observed"], [])

    def test_status_reads_field_targets_without_writing_or_misattributing_the_sibling(self):
        view = field_evidence.status_rows(self.root, self.manifest, ["front", "rear"])
        self.assertEqual(set(view), {"front"})
        self.assertEqual(view["front"]["camera"]["requested_ref"], PATCH_REF)
        self.assertEqual(view["front"]["camera"]["observed"][0]["image_id"], BASE)
        self.assertFalse(self.data.exists())
        (self.root / "var/image-overrides/state.json").unlink()
        with patch("rig_cli.field_docker.containers") as inspect:
            self.assertEqual(field_evidence.status_rows(self.root, self.manifest, ["front"]), {})
            inspect.assert_not_called()

    def test_malformed_evidence_returns_a_readable_run_diff_error(self):
        a, b = self.open(), self.open()
        (b / ".rig" / field_evidence.FILE).write_text("schema: 1\nevents: [null]\n")
        with self.assertRaisesRegex(RigError, "field-images.yaml"):
            rundiff.compare(a, b)

    def test_ordinary_overrides_do_not_annotate_simulation_or_replay(self):
        for name in ("replay", "simulation"):
            run = self.open(**{name: {"provider": "saved-session"}})
            self.assertFalse((run / ".rig" / field_evidence.FILE).exists())
            field_evidence.record_change(self.root, self.manifest, "front", "camera", "stage",
                                         PIN, operation_id=name)
            self.assertFalse((run / ".rig" / field_evidence.FILE).exists())


if __name__ == "__main__":
    unittest.main()
