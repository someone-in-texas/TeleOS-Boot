from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import vm
from inputs import write, sha


class Offline(unittest.TestCase):
    def test_network_only_on_explicit_interactive_launch(self):
        with patch.object(vm, "firmware", return_value=[]), patch("machine.qemu", return_value=["qemu"]):
            with self.assertRaisesRegex(ValueError, "interactive"):
                vm.args(Path("/iso"), None, network=True)
            for network in (False, True):
                flags = vm.args(Path("/iso"), None, visible=True, network=network)
                self.assertEqual(flags.count("-nic"), 1)
                self.assertEqual(flags[flags.index("-nic") + 1],
                                 "user,model=virtio-net-pci,ipv6=off" if network else "none")
                for option in ("hostfwd", "guestfwd", "usb-host", "smb=", "-virtfs"):
                    self.assertNotIn(option, " ".join(flags))

    def test_player_drives(self):
        with patch.object(vm, "firmware", return_value=[]), patch("machine.qemu", return_value=["qemu"]):
            for usb in (False, True):
                flags = vm.args(Path("/iso"), None, usb, audio=True)
                drives = [flags[i + 1] for i, name in enumerate(flags) if name == "-drive"]
                self.assertEqual(len(drives), 1)
                self.assertIn("readonly=on", drives[0])
                self.assertIn("format=raw", drives[0])
                self.assertEqual(flags[flags.index("-nic") + 1], "none")
                self.assertEqual(flags[flags.index("-audiodev") + 1], "none,id=sound")
                self.assertIn("usb-storage" if usb else "ide-cd", " ".join(flags))
                self.assertNotIn("usb-host", " ".join(flags))

    def test_artifact_drift(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            folder = base / "build"
            folder.mkdir()
            record = dict(product="TeleOS Boot", architecture="amd64", variant="devices")
            write(folder / "record.json", record)
            files = ["packages.tsv", "components.sha256", "builder.tsv"]
            for name in files:
                (folder / name).write_text(name)
            image = folder / vm.ISO
            image.write_bytes(b"BOOT")
            (folder / (vm.ISO + ".sha256")).write_text(f"{sha(image)}  {vm.ISO}\n")
            artifacts = {name: sha(folder / name) for name in [*files, "record.json"]}
            write(folder / "manifest.json", dict(record, iso=vm.ISO, bytes=4, artifacts=artifacts))
            with patch.object(vm, "LOCAL", base):
                self.assertEqual(vm.verify_iso(folder), sha(image))
                record["format"] = 2
                write(folder / "record.json", record)
                artifacts["record.json"] = sha(folder / "record.json")
                write(folder / "manifest.json", dict(record, iso=vm.ISO, bytes=4, artifacts=artifacts))
                with self.assertRaisesRegex(ValueError, "unexpected ISO sidecars"):
                    vm.verify_iso(folder)
                for key in ("licenses.txt", "files.sha256"):
                    (folder / key).write_text("included")
                    artifacts[key] = sha(folder / key)
                write(folder / "manifest.json", dict(record, iso=vm.ISO, bytes=4, artifacts=artifacts))
                self.assertEqual(vm.verify_iso(folder), sha(image))
                (folder / "licenses.txt").unlink()
                (folder / "licenses.txt").symlink_to(folder / "files.sha256")
                with self.assertRaisesRegex(ValueError, "artifact drift"):
                    vm.verify_iso(folder)
                (folder / "licenses.txt").unlink()
                (folder / "licenses.txt").write_text("included")
                (folder / "packages.tsv").write_text("drift")
                with self.assertRaisesRegex(ValueError, "artifact drift"):
                    vm.verify_iso(folder)
                image.write_bytes(b"BOOT!")
                with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    vm.verify_iso(folder)
                with self.assertRaisesRegex(ValueError, "build directory"):
                    vm.directory(str(base.parent))
