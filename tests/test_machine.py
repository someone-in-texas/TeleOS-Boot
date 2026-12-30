import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import candidate
import machine


class GuestInputs(unittest.TestCase):
    def test_handoff_removes_host_ownership_and_rejects_links(self):
        item = tarfile.TarInfo("example")
        item.uname, item.uid = "somebody", 501
        machine.public(item)
        self.assertEqual((item.uname, item.uid), ("root", 0))
        item.type = tarfile.SYMTYPE
        with self.assertRaises(ValueError):
            machine.public(item)

    def test_untrusted_preview_rejected_before_extraction(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "bad.tar.gz"
            archive.write_bytes(b"broken")
            with self.assertRaisesRegex(ValueError, "wrong preview archive"):
                candidate.verify_preview(None, archive, "keyboard", {"archiveSha256": "0" * 64})

    def test_preview_escapes_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "bad.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                tar.addfile(tarfile.TarInfo("TeleOS-Universal-linux-x64/../../escaped"), io.BytesIO())
            with self.assertRaisesRegex(ValueError, "unsafe preview"):
                candidate.verify_preview(None, archive, "keyboard", {"archiveSha256": candidate.sha(archive)})

    def test_duplicate_archive_members_are_rejected_before_use(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "duplicates.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                for name in ("File", "file"):
                    tar.addfile(tarfile.TarInfo("TeleOS-Universal-linux-x64/" + name), io.BytesIO())
            with self.assertRaisesRegex(ValueError, "unsafe preview"):
                candidate.verify_preview(None, archive, "keyboard", {"archiveSha256": candidate.sha(archive)})

    def test_variants_are_distinct_and_bound(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            lines = []
            for variant in ("keyboard", "devices", "virtual"):
                path = folder / (variant + ".tar.gz")
                path.write_text(variant)
                digest = candidate.sha(path)
                helper = digest if variant != "keyboard" else "none"
                lines.append(f"RESULT {variant} {digest} {digest} {helper} passed")
            (folder / "summary").write_text("\n".join(lines))
            self.assertEqual(len(candidate.index_packages(folder)), 3)
            (folder / "devices.tar.gz").write_text("virtual")
            with self.assertRaisesRegex(ValueError, "archive mismatch"):
                candidate.index_packages(folder)

    def test_no_shared_disks_or_network_in_builder(self):
        args = (Path(machine.__file__)).read_text()
        self.assertIn('"-nic", "none"', args)
        for arg in ("-virtfs", "-fsdev", "usb-host", "/dev/disk", "-netdev"):
            self.assertNotIn(arg, args)
