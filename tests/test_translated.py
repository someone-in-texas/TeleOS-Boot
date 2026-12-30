import json
from pathlib import Path
import plistlib
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import translated


class PackageSmoke(unittest.TestCase):
    upstream = {"starter": {"id": "example"}, "electron": "3"}
    fields = {"id": "example", "runtime": {"arch": "x64", "electron": "3"},
              "home": True, "liveFlight": True, "resume": True, "saveData": True, "isolated": True}

    def test_partial_checks_are_failures(self):
        data = "TELEOS_CONSOLE " + json.dumps(self.fields) + "\n"
        end = "console check passed\nTRANSLATED SMOKE PASSED"
        for output in [data, end, data + data + end, data.replace("true", "false", 1) + end,
                       data.replace("x64", "arm64") + end]:
            with self.assertRaises(ValueError):
                translated.parse(output, "devices", self.upstream)
        self.assertEqual(translated.parse(data + end, "devices", self.upstream), self.fields)
        with self.assertRaises(ValueError):
            translated.parse(data + end, "virtual", self.upstream)

    def test_optional_guest_has_no_shared_folders_or_network(self):
        swift = (translated.APPLE / "Guest.swift").read_text()
        for item in ("VZSharedDirectory", "VZVirtioNetworkDevice", "VZNATNetworkDevice",
                     "installRosetta", "VZBridgedNetworkDevice", "readOnly: false"):
            self.assertNotIn(item, swift)
        self.assertIn("VZLinuxRosettaDirectoryShare.availability == .installed", swift)
        self.assertEqual(plistlib.loads((translated.APPLE / "guest.plist").read_bytes()),
                         {"com.apple.security.virtualization": True})
        self.assertIn("runuser -u tester", (translated.APPLE / "check").read_text())
        self.assertNotIn("rosetta", (translated.ROOT / "builder/iso").read_text().lower())
