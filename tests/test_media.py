import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "image/session"))
import media
import volume


class TestDisks(unittest.TestCase):
    def test_portable_marker_uses_the_reviewed_library_not_the_console(self):
        record = dict(build=6, upstream=dict(universalBuild=99), libraryBaseline=dict(universalBuild=98))
        self.assertEqual(volume.compatibility(record), (6, 98))
        for invalid in (None, {}, dict(universalBuild=0), dict(universalBuild=100), dict(universalBuild=True)):
            with self.subTest(invalid=invalid), self.assertRaises(volume.Refused):
                volume.compatibility(dict(record, libraryBaseline=invalid))

    def test_build_six_needs_the_requested_copy_and_exact_markers(self):
        old = dict(version="3.0.2", build=6, upstream=dict(universalBuild=99), libraryBaseline=dict(universalBuild=98))
        new = dict(version="3.0.3", build=7, upstream=dict(universalBuild=101), libraryBaseline=dict(universalBuild=100))
        with tempfile.TemporaryDirectory() as tmp, patch.object(volume, "COPY", Path(tmp) / "request"):
            self.assertTrue(volume.compatible((6, 98), old, "A"))
            self.assertTrue(volume.compatible((7, 100), new, "A"))
            self.assertFalse(volume.compatible((6, 98), new, "A"))
            volume.COPY.write_bytes(b"A\0")
            self.assertTrue(volume.compatible((6, 98), new, "A"))
            self.assertFalse(volume.compatible((6, 98), new, "B"))
            for floor in ((5, 98), (6, 99), (8, 100), (7, 98), (0, 1), (999, 999)):
                self.assertFalse(volume.compatible(floor, new, "A"))
            for change in (dict(version="3.0.4"), dict(build=8), dict(libraryBaseline=dict(universalBuild=101)),
                           dict(upstream=dict(universalBuild=102))):
                self.assertFalse(volume.compatible((6, 98), dict(new, **change), "A"))
            self.assertFalse(volume.compatible((7, 100), old, "A"))

    def test_only_the_unchanged_explicit_snapshot_has_a_copy_request(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(media, "VOLUMES", Path(tmp).resolve()), \
                patch.dict(media.SIZES, {k: 1 for k in media.SIZES}):
            base = media.location("old")
            base.mkdir(mode=0o700)
            for key in (*media.SENTINELS, "data"):
                with (base / (key + ".raw")).open("xb") as stream:
                    stream.truncate(2**20)
            media.index(base, "10000000-0000-4000-8000-000000000000", "prior", False)
            before = {item.name: media.sha(item) for item in base.iterdir()}

            def requested(name):
                with media.locked(name) as (folder, info):
                    args, _ = media.attach(folder, info, folder, True)
                    return any("copy-6-to-7" in arg for arg in args)

            media.snapshot("old", "plain")
            media.snapshot("old", "upgraded", from_six=True)
            self.assertFalse(requested("old"))
            self.assertFalse(requested("plain"))
            self.assertTrue(requested("upgraded"))
            with self.assertRaises(FileExistsError):
                media.snapshot("old", "upgraded", from_six=True)
            media.snapshot("upgraded", "nested")
            self.assertFalse(requested("nested"))
            meta = media.location("upgraded") / "volume.json"
            (media.location("nested") / "volume.json").write_bytes(meta.read_bytes())
            self.assertFalse(requested("nested"))
            with (media.location("upgraded") / "data.raw").open("r+b") as stream:
                stream.write(b"opened")
            self.assertFalse(requested("upgraded"))
            self.assertEqual(before, {item.name: media.sha(item) for item in base.iterdir()})

    def test_never_take_a_device_path(self):
        for name in ("../disk", "/dev/sda", "", "two,flags", ".local", "a/b", "device.raw", "foo\n"):
            with self.assertRaises(ValueError):
                media.location(name)
        self.assertEqual(media.location("new-game-2").name, "new-game-2")

    def test_link_and_size_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            path = folder / "data.raw"
            path.symlink_to(folder / "other")
            with self.assertRaises(ValueError):
                media.disk(folder, "data")
            path.unlink()
            path.write_bytes(b"small")
            with self.assertRaises(ValueError):
                media.disk(folder, "data")
            with path.open("wb") as stream:
                stream.truncate(media.SIZES["data"] * 2**20)
            os.link(path, folder / "alias")
            with self.assertRaises(ValueError):
                media.disk(folder, "data")

    def test_plain_writable_sentinels_and_explicit_portable_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            for key, size in media.SIZES.items():
                with (folder / (key + ".raw")).open("wb") as stream:
                    stream.truncate(size * 2**20)
            info = {"id": "10000000-0000-4000-8000-000000000000"}
            flags, disks = media.attach(folder, info, folder)
            self.assertEqual(set(disks), set(media.SENTINELS))
            self.assertNotIn("-fw_cfg", flags)
            self.assertNotIn("readonly", " ".join(flags))
            flags, disks = media.attach(folder, info, folder, True)
            self.assertIn("-fw_cfg", flags)
            self.assertIn(volume.ID, " ".join(flags))
            self.assertNotIn("portable0", disks)
            flags, disks = media.attach(folder, info, folder, True, "duplicate")
            self.assertIn("portable1", disks)
            self.assertEqual(" ".join(flags).count("serial=boot"), 2)
            with self.assertRaises(ValueError):
                media.attach(folder, info, folder, True, recovery=True)
            info["fixtures"] = True
            flags, disks = media.attach(folder, info, folder, True, recovery=True)
            self.assertIn("no-write.raw", " ".join(flags))
            self.assertNotIn("recovery.raw", " ".join(flags))
            self.assertEqual(set(disks), set(media.SENTINELS))

    def test_an_attempt_counts_even_if_nothing_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "example.raw"
            path.write_bytes(b"unchanged")
            protected = {"disk": path}
            baseline = {"disk": media.sha(path)}
            stats = dict.fromkeys(media.COUNTERS, 0)
            self.assertTrue(media.comparison(protected, baseline, {"disk": stats})["disk"]["passed"])
            for name in media.COUNTERS:
                current = {"disk": dict(stats, **{name: 1})}
                self.assertFalse(media.comparison(protected, baseline, current)["disk"]["passed"])
            with self.assertRaises(ValueError):
                media.counters([], protected)
            path.write_bytes(b"different")
            self.assertFalse(media.comparison(protected, baseline, {"disk": stats})["disk"]["passed"])


class Inspection(unittest.TestCase):
    def test_journal_or_full_does_not_mount(self):
        details = ("Filesystem state: clean\nFree blocks: 123456\nBlock size: 4096\n"
                   "Filesystem features: ext_attr has_journal")
        volume.health(details)
        for header in (details + " needs_recovery", details.replace("clean", "not clean"),
                       details.replace("123456", "1024")):
            with patch.object(volume, "select", return_value=1), patch.object(
                    volume, "command", return_value=header) as call:
                with self.assertRaises(volume.Refused):
                    volume.inspect("test", {})
                self.assertEqual(call.call_count, 1)
                self.assertEqual(call.call_args.args[0], "dumpe2fs")

    def test_changed_library_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            lib = folder / "library"
            lib.mkdir()
            catalog = folder / "catalog"
            catalog.mkdir()
            data = [str(lib), str(lib.stat().st_dev), str(lib.stat().st_ino)]
            identity = hashlib.sha256(json.dumps(data, separators=(",", ":")).encode()).hexdigest()
            (catalog / identity).mkdir()
            volume.check_catalog(lib, catalog)
            lib.rename(folder / "other")
            lib.mkdir()
            with self.assertRaisesRegex(volume.Refused, "binding"):
                volume.check_catalog(lib, catalog)
            self.assertEqual(os.listdir(catalog), [identity])

    def test_ro_inspection_failure_detaches_without_rw(self):
        with patch.object(volume, "select", return_value=1), patch.object(
                volume, "health"), patch.object(volume, "layout", side_effect=volume.Refused(
                "version")), patch.object(volume, "command", return_value="") as call:
            with self.assertRaisesRegex(volume.Refused, "version"):
                volume.inspect("test", {})
            calls = [args.args for args in call.call_args_list]
            self.assertIn(("e2fsck", "-fn", volume.DRIVE), calls)
            self.assertIn("ro,noload,nodev,nosuid,noexec,noatime", calls[-2])
            self.assertEqual(calls[-1], ("umount", volume.LIBRARY))
            self.assertEqual(sum(args[0] == "mount" for args in calls), 1)
