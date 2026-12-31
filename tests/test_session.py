"""Synthetic peripheral and denial tests. These do not go in the image."""
from pathlib import Path
import io
import json
import runpy
import string
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "image/session"))
import bluetooth
import console
from devices import Outputs, caption, displays
from diagnostics import audit
from keypad import rows, move, edit
from navigation import Edges, eligible
import network


class Supervision(unittest.TestCase):
    def test_managed_installs_always_and_gamepads_only_after_consent(self):
        command = ["/opt/teleos/TeleOS-Universal", "--managed-installs"]
        self.assertEqual(console.player_command(console.APP, False), command)
        self.assertEqual(console.player_command(console.APP, True), command + ["--gamepads"])
        self.assertNotIn('"key", "F11"', Path(console.__file__).read_text())

    def test_only_known_messages_classified_and_never_copied(self):
        for content, category in [
            (b"ordinary diagnostic\n", ""),
            (b"Console failed: Suspend reply timed out\n", "suspend"),
            (b"Console failed: unknown\n", "console"),
            (b"Uncaught Exception:\nError: EACCES\n", "access"),
            (b"A JavaScript error occurred in the main process\n", "startup"),
        ]:
            with self.subTest(category=category), patch.object(console, "STATUS") as status:
                outcome = console.Outcome()
                outcome.observe(io.BytesIO(content + b"private text" * 1000))
                outcome.save({}, 1)
                self.assertEqual(outcome.failed.is_set(), bool(category))
                self.assertEqual(json.loads(status.write_text.call_args.args[0]),
                                 {"issue": category, "exit": 1})

    def test_launch_tracks_its_own_window_only(self):
        listing = ("0x01 0 78 host TeleOS Universal\n"
                   "0x02 0 91 host Other app\n"
                   "0x03 0 91 host TeleOS Universal\n")
        with patch.object(console, "run", return_value=listing):
            self.assertEqual(console.find_window(91), "0x03")
            self.assertIsNone(console.find_window(92))


class HostInput(unittest.TestCase):
    def test_no_reading_keyboards(self):
        joystick = "E:ID_INPUT_JOYSTICK=1"
        self.assertTrue(eligible(joystick))
        for input_type in ("KEYBOARD", "MOUSE", "TOUCHSCREEN"):
            self.assertFalse(eligible(f"{joystick}\nE:ID_INPUT_{input_type}=1"))
        self.assertFalse(eligible("E:ID_INPUT_KEYBOARD=1"))

    def test_reconnect_release_repeat_and_aliases(self):
        pad = Edges(0, [((1, 304), "Return")])
        self.assertIsNone(pad.change(1, 304, 1))
        self.assertIsNone(pad.change(1, 304, 0))
        self.assertEqual(pad.change(1, 304, 1), "Return")
        self.assertIsNone(pad.change(1, 304, 2))
        self.assertIsNone(pad.change(1, 304, 1))
        self.assertEqual(pad.change(3, 17, -1), "Up")
        self.assertIsNone(pad.change(1, 544, 1))
        self.assertIsNone(pad.change(1, 316, 1))  # Home
        self.assertEqual(Edges(0x057E).change(1, 305, 1), "Return")
        self.assertEqual(Edges(0x057E).change(1, 304, 1), "Escape")

    def test_entry(self):
        text, pos = "", 0
        for key in ("t", "v", "x", "Left", "Delete", "!", "9", "BackSpace"):
            text, pos = edit(text, pos, key)
        self.assertEqual((text, pos), ("tv!", 3))
        self.assertEqual(len(edit("o" * 64, 64, "x")[0]), 64)
        available = set("".join("".join(rows(n)) for n in range(3)))
        self.assertEqual(available, set(string.ascii_letters + string.digits + string.punctuation))
        fields = [10, 10, 9, 7, 4, 2]
        self.assertEqual(move(fields, 0, 9, "Up"), (5, 1))
        self.assertEqual(move(fields, 5, 1, "Right"), (5, 0))
        self.assertEqual(move(fields, 0, 0, "Left"), (0, 9))


class DisplayAudio(unittest.TestCase):
    def test_mode_selection(self):
        output = """Screen 0: minimum 320 x 200
HDMI-1 connected primary 1280x720+0+0
   1920x1080 60.00 +
   1280x720 60.00*
   640x480 30
   --auto 30
DP-1 disconnected
   800x600 60
Virtual-1 connected 1280x720+0+0
   1920x1080 60.00
   1280x720 60.00*+
"""
        tv, vm = displays(output)
        self.assertEqual(tv.modes, ["1920x1080", "1280x720"])
        self.assertEqual((tv.initial(), vm.initial()), ("1920x1080", "1280x720"))
        self.assertEqual(displays(None), [])
        self.assertEqual(displays("--invalid connected primary\n   1024x768 60*"), [])

    def test_empty_output_and_no_microphone(self):
        audio = Outputs(lambda *args: None)
        self.assertFalse(audio.has_input())
        self.assertFalse(audio.adjust("mute"))
        self.assertIsNone(audio.current())
        self.assertFalse(Outputs(lambda *a: '[{"name":"HDMI.monitor"}]').has_input())

    def test_hotplug_and_selection_are_bounded(self):
        devices = {"sources": [], "sinks": [{"name": "HDMI", "volume": {"left": {"value": 65536}}}],
                   "cards": [{"name": "gpu", "profiles": {"output:hdmi-stereo": {"sinks": 1}}}]}
        history = []

        def pactl(*args):
            history.append(args)
            if "list" in args:
                return json.dumps(devices[args[-1]])
            return "HDMI"

        audio = Outputs(pactl)
        self.assertTrue(audio.adjust(5))
        self.assertEqual(history[-1][-1], "100%")
        self.assertTrue(audio.hdmi("gpu", "output:hdmi-stereo"))
        self.assertFalse(audio.select("--help"))
        devices["sources"].append({"name": "usb.headset", "monitor_of_sink": None})
        devices["sinks"].append({"name": "usb.output"})
        self.assertTrue(audio.has_input())
        self.assertTrue(audio.select("usb.output"))
        devices["sources"].clear()
        devices["sinks"].pop()
        self.assertFalse(audio.has_input())
        self.assertFalse(audio.select("usb.output"))
        self.assertEqual(audio.current()["name"], "HDMI")
        self.assertFalse(any("record" in arg for cmd in history for arg in cmd))

    def test_diagnostics_counts_only_intended_mounts(self):
        lines = ["41 3 7:0 / /run/boot/lower ro - squashfs /dev/loop0 ro",
                 "42 3 8:0 / /run/boot/medium ro - iso9660 /dev/sr0 ro",
                 "43 3 8:1 / /private rw - ext4 /dev/sdb1 rw",
                 "44 3 9:0 / /home/player/Library rw,nosuid,nodev,noexec - ext4 /dev/vda rw"]
        self.assertEqual(audit("\n".join(lines), "head\n/dev/sdc", True), (1, 1, 1))
        self.assertEqual(audit("\n".join(lines), "head\n", False), (2, 0, 0))


class Radios(unittest.TestCase):
    def test_closing_setup_bus_keeps_opening_screen_alive(self):
        dbus = Mock()
        script = Path(__file__).resolve().parents[1] / "image/session/connections.py"
        with patch.dict(sys.modules, {"dbus": dbus}):
            panel = runpy.run_path(str(script))["Connections"]()
            panel.bus = None
            bus = panel.system_bus()
            self.assertIs(panel.system_bus(), bus)
            dbus.SystemBus.assert_called_once_with(private=True)
            bus.set_exit_on_disconnect.assert_called_once_with(False)

    def test_no_radio_or_authority(self):
        wifi = object.__new__(network.Wifi)
        with patch.object(wifi, "_proxy") as proxy:
            proxy.return_value.GetDevices.return_value = []
            self.assertEqual(wifi.status(), (False, "absent"))
            proxy.return_value.GetDevices.side_effect = PermissionError()
            with self.assertRaises(PermissionError):
                wifi.status()
        blue = object.__new__(bluetooth.Bluetooth)
        with patch.object(blue, "objects", return_value={}):
            self.assertEqual(blue.status(), "absent")

    def test_inactive_services_do_not_trigger_activation(self):
        bus = Mock()
        bus.name_has_owner.return_value = False
        blue = object.__new__(bluetooth.Bluetooth)
        wifi = object.__new__(network.Wifi)
        blue.bus = wifi.bus = bus
        self.assertEqual(blue.status(), "absent")
        with self.assertRaises(OSError):
            wifi.status()
        bus.get_object.assert_not_called()

    def test_security_and_network_change(self):
        self.assertIsNone(network.network("ap", {"Ssid": b""}))
        self.assertFalse(network.password_ok("wpa-psk", "too few"))
        self.assertTrue(network.password_ok("sae", "example"))
        self.assertTrue(network.password_ok("wpa-psk", "0" * 64))
        self.assertFalse(network.password_ok("wpa-psk", "G" * 64))
        for flags, expected in ((0, "open"), (256, "wpa-psk"), (512, "unsupported"), (1024, "sae")):
            net = network.network("ap", {"Ssid": b"demo", "RsnFlags": flags})
            self.assertEqual(net.method, expected)
        wifi = object.__new__(network.Wifi)
        wifi.pending = None
        with patch.object(wifi, "access", return_value=network.network("ap", {"Ssid": b"demo"})):
            with self.assertRaisesRegex(ValueError, "changed"):
                wifi.connect(net, "example")

    def test_scope_and_cancel(self):
        config = {"connection": {"type": network.WIRELESS, "id": "TeleOS Boot abc", "uuid": "abc",
                                 "permissions": ["user:player:"]}}
        self.assertTrue(network.owned(config))
        config["connection"]["permissions"] = []
        self.assertFalse(network.owned(config))
        wifi = object.__new__(network.Wifi)
        wifi.pending = ("profile", "active", True)
        with patch.object(wifi, "_proxy") as proxy, patch.object(wifi, "forget") as forget:
            wifi.cancel()
            proxy.return_value.DeactivateConnection.assert_called_once()
            forget.assert_called_once_with("profile")
            self.assertIsNone(wifi.pending)
            wifi.cancel()
            forget.assert_called_once()

    def test_only_session_profiles_and_no_argv(self):
        wifi = object.__new__(network.Wifi)
        wifi.pending = None
        wifi.dbus = Mock(Boolean=bool, ByteArray=bytes, Array=lambda values, signature: values)
        wifi.radio = "wlan"
        net = network.network("/ap", {"Ssid": b"example", "RsnFlags": 256})
        with patch.object(wifi, "access", return_value=net), patch.object(wifi, "_proxy") as proxy:
            add = proxy.return_value.AddAndActivateConnection2
            add.return_value = ("profile", "active", {})
            wifi.connect(net, "example-1")
            options, _, _, flags = add.call_args.args
            self.assertEqual(flags, {"persist": "memory"})
            self.assertTrue(network.owned(options))
            self.assertFalse(options["connection"]["autoconnect"])
            self.assertNotIn("example-1", str(options["connection"]))

    def test_discovery_has_its_own_scope(self):
        objects = {"/x": {bluetooth.DEVICE: {"Adapter": "a", "Alias": "00:00:00:00:00:00"}},
                   "/y": {bluetooth.DEVICE: {"Adapter": "b", "Name": "unrelated"}},
                   "/z": {bluetooth.DEVICE: {"Adapter": "a", "Blocked": True}}}
        self.assertEqual([d.title for d in bluetooth.accessories(objects, "a")], ["Bluetooth device"])
        self.assertEqual(caption("TV\u202e\n headset"), "TV headset")
        blue = object.__new__(bluetooth.Bluetooth)
        blue.adapter, blue.scanning = "a", None
        with patch.object(blue, "_proxy") as proxy:
            blue.scan()
            blue.scan()
            blue.stop()
            blue.stop()
            proxy.return_value.StartDiscovery.assert_called_once()
            proxy.return_value.StopDiscovery.assert_called_once()
            self.assertIsNone(blue.scanning)
