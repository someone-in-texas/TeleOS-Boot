from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import workflow
from inputs import read, write


class Workflow(unittest.TestCase):
    def test_rebuild_compares_content_separately_from_iso(self):
        with tempfile.TemporaryDirectory() as root, patch("vm.verify_iso", side_effect=["a", "b"]):
            before, after = Path(root) / "first", Path(root) / "second"
            for folder, letter in [(before, "a"), (after, "b")]:
                (folder / "packages").mkdir(parents=True)
                write(folder / "manifest.json", dict(bootRevision="base", upstream={}, variant="devices",
                      version="3.0.2", build=2, builder={}, artifacts={"components.sha256": letter}))
                write(folder / "packages/previews.json", {"variants":
                      {"devices": {"inventorySha256": "same", "archiveSha256": letter}}})
                (folder / "files.sha256").write_text(letter * 64 + "  ./a file\n")
                (folder / "components.sha256").write_text(letter * 64 + "  esp.img\n")
            report = workflow.compare(before, after)
            self.assertNotEqual(report["original"], report["rebuilt"])
            self.assertFalse(report["identicalISO"])
            self.assertTrue(report["sameInventories"])
            self.assertEqual(report["differentFiles"], ["./a file"])
            self.assertEqual(report["differentComponents"], ["esp.img"])
            self.assertEqual(report["differentVariantFields"], {"devices": ["archiveSha256"]})

    def test_default_selection_preserves_previous_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            with patch.object(workflow, "LOCAL", root), patch("inputs.LOCAL", root), \
                    patch("vm.verify_iso", return_value="hash"):
                workflow.select(root / "older")
                self.assertFalse(workflow.select(root / "latest", initial=True))
                self.assertEqual(read(root / "current.json")["folder"], "older")
                workflow.select(root / "latest")
                self.assertEqual(read(root / "current.json")["folder"], "latest")

    def test_cleanup_keeps_builds_and_volumes_out_of_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            with patch.object(workflow, "LOCAL", root):
                for name in ["..", "/dev/sda", "volumes", "20261230T112233Z-boot-devices-abc12345",
                             "20261230T112233Z-check-flight-abc12345/../../other"]:
                    with self.assertRaises(ValueError):
                        workflow.remove_run(name)
                folder = root / "runs/20261230T112233Z-check-flight-abc12345"
                folder.mkdir(parents=True)
                write(folder / "test.json", dict(case="flight", image="a" * 64, result="passed"))
                foreign = root / "important"
                foreign.write_text("preserve")
                for path in ("qmp", workflow.vm.ISO, "some-link"):
                    (folder / path).symlink_to(foreign)
                    with self.assertRaises(ValueError):
                        workflow.remove_run(folder.name)
                    (folder / path).unlink()
                workflow.remove_run(folder.name)
                self.assertFalse(folder.exists())
                self.assertEqual(foreign.read_text(), "preserve")
