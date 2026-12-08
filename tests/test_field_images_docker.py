"""Exercise a baked two-instance deployment on a real daemon, using a cached shell image.

RIG_TEST_FIELD_BASE=ubuntu:24.04 python3 tests/test_field_images_docker.py -v
Set RIG_FIELD_TEST_OUTPUT to an empty/new directory to keep the sealed run.
RIG_FIELD_TEST_LEGACY_RIG points to the v0.2.89 executable to also test a runtime upgrade.
RIG_FIELD_TEST_REGISTRY=1 exercises tag-based artifacts with both images already cached.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get("RIG_TEST_FIELD_BASE"), "set RIG_TEST_FIELD_BASE to a cached Linux image with sh and sleep")
class FieldImageDeployment(unittest.TestCase):
    def test_record_and_replace_only_the_selected_instance(self):
        token = uuid.uuid4().hex[:10]
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = Path(tmp.name).resolve()
        data = Path(os.environ.get("RIG_FIELD_TEST_OUTPUT", work / "data")).resolve()
        data.mkdir(exist_ok=True)
        self.assertEqual(list(data.iterdir()), [], "use an empty output directory")
        env = dict(os.environ, RIG_HOME=str(work / "home"),
                   RIG_VEHICLE_LOCAL=str(work / "unprovisioned"), PYTHONDONTWRITEBYTECODE="1")
        env.pop("PYTHONPATH", None)
        # The baked entry points start their packaged Python via /usr/bin/env.
        env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]

        def run(*args, cwd=work):
            proc = subprocess.run(args, env=env, cwd=cwd, capture_output=True, text=True, timeout=180)
            self.assertEqual(proc.returncode, 0, f"{args}\n{proc.stdout}\n{proc.stderr}")
            return proc.stdout.strip()

        def docker(*args):
            return run("docker", *args)

        def discard(*args):
            subprocess.run(["docker", *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=45, check=False)

        def prepared_image(base, ref, marker):
            script = work / "probe.sh"
            script.write_text(f'#!/bin/sh\nmkdir -p /capture/current/recordings\n'
                              f'echo {marker} > "/capture/current/recordings/$INSTANCE.txt"\n'
                              'exec sleep infinity\n')
            scratch = docker("create", "--pull", "never", base, "/bin/sh")
            try:
                docker("cp", str(script), scratch + ":/rig-field-probe.sh")
                docker("commit", scratch, ref)
            finally:
                discard("rm", "-v", scratch)
            self.addCleanup(discard, "image", "rm", ref)
            return docker("image", "inspect", "--format", "{{.Id}}", ref)

        front, rear = "front" + token, "rear" + token
        instances = (front, rear)
        original, patch = "rig-field-check:" + token, "rig-field-check:" + token + "-field"
        original_id = prepared_image(os.environ["RIG_TEST_FIELD_BASE"], original, "original")
        patch_id = prepared_image(original, patch, "updated")
        self.assertNotEqual(original_id, patch_id)
        arch = docker("image", "inspect", "--format", "{{.Architecture}}", original)
        source, service = work / "source", work / "probe"
        source.mkdir()
        service.mkdir()
        (source / "config").mkdir()
        rows = []
        for name in instances:
            rel = f"config/{name}.yaml"
            (source / rel).write_text(yaml.safe_dump(dict(service="probe", name=name)))
            rows.append(dict(name=name, service="probe", config=rel, order=10))
        fleet = bool(os.environ.get("RIG_FIELD_TEST_FLEET"))
        vehicle = dict(vehicle="{{vehicle}}" if fleet else "field-check", vehicle_id=1,
                       arch=arch, data_dir=str(data), sensors=rows)
        if fleet:
            Path(env["RIG_VEHICLE_LOCAL"]).write_text("vehicle: field-check\n")
        (source / "vehicle.yaml").write_text(yaml.safe_dump(vehicle))
        (source / "services.yaml").write_text(yaml.safe_dump({"services": {"probe": {"path": str(service)}}}))
        (service / "rigging.yaml").write_text(yaml.safe_dump(dict(
            service="probe", launcher="probe-up", launch_surface=["probe-up", "compose.yaml"],
            verbs={"images": "images"}, mirror=[original])))
        launcher = service / "probe-up"
        launcher.write_text('#!/bin/sh\nset -eu\n'
                            f'if [ "$2" = images ]; then echo "- {original}"; exit 0; fi\n'
                            'INSTANCE=$(basename "$1" .yaml)\nexport INSTANCE\n'
                            'shift\nexec docker compose -p "$COMPOSE_PROJECT_NAME" '
                            '-f "$(dirname "$0")/compose.yaml" "$@"\n')
        launcher.chmod(0o755)
        (service / "compose.yaml").write_text(yaml.safe_dump({"services": {"node": {
            "image": original, "command": ["/bin/sh", "/rig-field-probe.sh"],
            "environment": {"INSTANCE": "${INSTANCE}"}, "volumes": [str(data) + ":/capture"]}}}))
        legacy = os.environ.get("RIG_FIELD_TEST_LEGACY_RIG")
        bundle_args = [] if os.environ.get("RIG_FIELD_TEST_REGISTRY") else ["--bundle-images"]
        run(legacy or str(ROOT / "rig"), "bake", *bundle_args, "--tag", "field-test", cwd=source)
        tar = source / "var/artifacts/field-test.tar.gz"
        with tarfile.open(tar) as artifact:
            artifact.extractall(work, filter="data")
        deploy = work / "field-test"
        meta = yaml.safe_load((deploy / "metadata.yaml").read_text())
        if fleet:
            self.assertTrue(meta["fleet"])
            self.assertFalse((deploy / "up.sh").exists())
        if legacy:
            upgraded = work / "upgraded"
            run(str(ROOT / "rig"), "artifact", "upgrade-runtime", str(deploy), "--into", str(upgraded))
            self.assertEqual((deploy / "metadata.yaml").read_bytes(), (upgraded / "metadata.yaml").read_bytes())
            self.assertFalse((deploy / "runtime-features.yaml").exists())
            deploy = upgraded
        for alias in meta.get("bundle", {}).get("image_ids", {}):
            self.addCleanup(discard, "image", "rm", alias)

        def baked(*args):
            return run("./rig", *args, cwd=deploy)

        def observe(instance):
            cid = docker("ps", "-q", "--filter", f"label=com.docker.compose.project={instance}-vehicle-1",
                         "--filter", "label=com.docker.compose.service=node")
            self.assertTrue(cid, instance)
            doc, = json.loads(docker("container", "inspect", cid))
            return doc["Id"], doc["Image"]

        def teardown():
            subprocess.run(["./run.sh", "down"], cwd=deploy, env=env, timeout=60, capture_output=True)
            # Only retention aliases for this test's two unique, locally committed IDs.
            for image_id in (original_id, patch_id):
                names = docker("image", "inspect", "--format", "{{json .RepoTags}}", image_id)
                for ref in json.loads(names) or []:
                    if ref.startswith("rig-field/"):
                        discard("image", "rm", ref)
        self.addCleanup(teardown)

        run("./run.sh", "up", cwd=deploy)
        before = {name: observe(name) for name in instances}
        self.assertEqual(before[front][1], before[rear][1])
        baked("image", "swap", front, patch, "--component", "node", "--dry-run")
        self.assertFalse((deploy / "var/image-overrides/state.json").exists())
        baked("image", "swap", front, patch, "--component", "node")
        self.assertEqual({name: observe(name) for name in instances}, before)
        docker("tag", original, patch)  # a moved user tag cannot change a staged selection
        baked("image", "apply", front, "--component", "node")
        docker("tag", patch_id, patch)
        sibling = observe(rear)
        self.assertEqual(sibling, before[rear], "sibling container or image changed")
        active = observe(front)
        self.assertNotEqual(active[0], before[front][0])
        self.assertEqual(active[1], patch_id)
        self.assertEqual((data / f"current/recordings/{front}.txt").read_text().strip(), "updated")

        baked("down", "--end-run")
        # The field bytes travel separately from the release bundle.
        aliases = json.loads(docker("image", "inspect", "--format", "{{json .RepoTags}}", patch_id))
        field_alias, = [ref for ref in aliases if ref.startswith("rig-field/")]
        archive = work / "field-image.tar"
        docker("save", "-o", str(archive), patch, field_alias)
        docker("image", "rm", patch, field_alias)
        docker("load", "-i", str(archive))
        baked("up", "--run", "patched")
        recorded = (data / "current").resolve()
        running = {name: observe(name) for name in instances}
        for name, marker in ((front, "updated"), (rear, "original")):
            self.assertEqual((recorded / f"recordings/{name}.txt").read_text().strip(), marker)
        manifest = yaml.safe_load((recorded / "manifest.yaml").read_text())
        self.assertEqual(manifest["label"], "patched")
        evidence_path = recorded / ".rig/field-images.yaml"
        evidence = yaml.safe_load(evidence_path.read_text())["instances"]
        for name in instances:
            row = evidence[name]["node"]
            self.assertEqual(row["observed"][0]["image_id"], running[name][1])
            self.assertEqual(row["observed"][0]["container_id"], running[name][0])
        self.assertEqual(evidence[front]["node"]["requested_ref"], patch)
        self.assertEqual(evidence[front]["node"]["image_id"], patch_id)
        self.assertNotEqual(evidence[rear]["node"].get("requested_ref"), patch)
        self.assertEqual(running[rear][1], before[rear][1])
        status = json.loads(baked("status", "--format", "json"))
        self.assertEqual(status["field_images"][front]["node"]["effective_ref"], patch)
        baked("down", "--end-run")
        self.assertIn("ended", yaml.safe_load((recorded / "manifest.yaml").read_text()))
        run(*(["./run.sh", "up"] if fleet else ["./up.sh"]), cwd=deploy)
        self.assertEqual(observe(front)[1], patch_id, "frozen start lost staged selection")
        unchanged = observe(rear)
        baked("image", "restore", front, "--apply")
        self.assertEqual(observe(front)[1], before[front][1])
        self.assertEqual(observe(rear), unchanged)
        proof = {"run": recorded.name, "field_tag": patch, "before": before, "after_apply": {
            front: active, rear: sibling}, "recorded": running}
        if "RIG_FIELD_TEST_OUTPUT" in os.environ:
            (data / "verification.json").write_text(json.dumps(proof, indent=2) + "\n")
        print(json.dumps(proof, indent=2), flush=True)


if __name__ == "__main__":
    unittest.main()
