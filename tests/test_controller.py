"""Keep the fake pad off the host and out of the player image."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import controller
import evidence
from inputs import read, write


class ControllerGuest(unittest.TestCase):
    def test_only_one_readonly_file_in_direct_guest(self):
        with patch("machine.qemu", return_value=["qemu"]):
            args = controller.args(Path("/scratch"))
        self.assertEqual(args.count("-drive"), 1)
        self.assertEqual(args[args.index("-nic") + 1], "none")
        self.assertEqual(args[args.index("-kernel") + 1], "/scratch/linux")
        self.assertIn("file=/scratch/in.tar,format=raw,readonly=on", args[args.index("-drive") + 1])
        for flag in ("usb-host", "-virtfs", "-fsdev", "/dev/", ".iso"):
            self.assertNotIn(flag, " ".join(args))

    def test_isolation_from_normal_player(self):
        assembled = (ROOT / "builder/iso").read_text() + (ROOT / "tools/candidate.py").read_text().split("def image(")[1]
        for term in ("tests/controller", "joystick.py", "pad-simulation", "ttyS1"):
            self.assertNotIn(term, assembled)
        image = "\n".join(path.read_text() for path in (ROOT / "image").rglob("*") if path.is_file())
        self.assertNotIn("uinput", image.lower())
        self.assertNotIn("ttyS1", image)
        for name in ("init", "prepare", "joystick.py"):
            self.assertIn("teleos-pad-test", (controller.FIXTURES / name).read_text())

    def test_controller_is_never_counted_as_a_live_boot(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write(folder / "manifest.json", {"bootRevision": "sim"})
            with patch("vm.verify_iso", return_value="hash"), patch("evidence.qemu", return_value=[]), \
                    patch("subprocess.check_output", return_value="qemu"), patch("shutil.which", return_value="ocr"), \
                    patch("controller.simulate") as start, patch("vm.args") as boot:
                evidence.test(folder, "controller", work=folder)
                start.assert_called_once()
                boot.assert_not_called()
                data = read(folder / "test.json")
                self.assertFalse(data["usesISO"])
                self.assertEqual(data["simulated"], "Linux uinput")
                with self.assertRaisesRegex(ValueError, "does not use test disks"):
                    evidence.test(folder, "controller", volume="private", work=folder)
                start.assert_called_once()

    def test_consent_reconnection_and_keyboard_editing(self):
        with patch("controller.time.sleep"):
            run, presses = Mock(), []
            run.expect.return_value = "Comet Run Add Game Power Details"
            controller.play(run, lambda *keys: presses.extend(keys))
            self.assertEqual("".join(presses[:6]), "+da-+b")
            self.assertIn("SHAA", "".join(presses))
            run.keys.assert_any_call("i", "v", "x", "backspace", "y")
            run.wait_poweroff.assert_called_once()

    def test_pad_visits_system_panel_and_cancels_trusted_review_without_keyboard(self):
        for title, action, move in (("Comet Run", "Details", ""), ("Add Game", "Discover", "l")):
            with self.subTest(title=title), patch("controller.time.sleep"):
                run, presses = Mock(), []
                run.expect.return_value = f"{title} Add Game Power {action}"
                controller.settings_and_shop(run, lambda *keys: presses.extend(keys))
                run.keys.assert_not_called()
                steps = [call.args[0] for call in run.expect.call_args_list]
                self.assertIn("pad-version", steps)
                self.assertIn("aurabrrrra", "".join(presses))
                self.assertLess(steps.index("pad-shelf"), steps.index("pad-refresh-options"))
                self.assertLess(steps.index("pad-refresh-return"), steps.index("pad-listing"))
                self.assertLess(steps.index("pad-review"), steps.index("pad-cancel"))
                self.assertEqual(steps[-2:], ["pad-shelf-return", "pad-back"])
                self.assertTrue("".join(presses).endswith("abbbbb" + move))
