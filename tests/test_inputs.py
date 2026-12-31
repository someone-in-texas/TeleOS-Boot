import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import inputs


class SourceChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = Path(temp.name) / "app"
        self.ref = Path(temp.name) / "ref"
        self.commit = "1" * 40
        for root in [self.app / "vendor", self.ref]:
            (root / "contract").mkdir(parents=True)
            (root / "contract/a").write_bytes(b"ok")
        lock = dict(format=1, upstream=inputs.PLATFORM, revision=self.commit,
                    files={"contract/a": hashlib.sha256(b"ok").hexdigest()})
        (self.app / "contract.lock.json").write_text(json.dumps(lock))

    def test_exact(self):
        self.assertEqual(inputs.contract(self.app, self.ref, self.commit), self.commit)

    def test_check_previous_library_even_when_the_console_build_changes(self):
        lock = dict(version="3.0.2", universalBuild=99, libraryBaseline=dict(universalBuild=98))
        (self.ref / "package.json").write_text(json.dumps(dict(version="3.0.2", teleosBuild=98)))
        def inventory(path, command, rev, separator, *paths):
            self.assertEqual((command, rev, separator), ("ls-tree", "HEAD", "--"))
            self.assertIn("src/saves", paths)
            self.assertIn("src/console/storage.cjs", paths)
            self.assertIn("src/packages", paths)
            return "\n".join(paths)
        with patch.object(inputs, "git", side_effect=inventory):
            inputs.verify_library(self.app, self.ref, lock)
        with patch.object(inputs, "git", side_effect=["file\n" * 10, "changed"]):
            with self.assertRaisesRegex(ValueError, "Portable compatibility"):
                inputs.verify_library(self.app, self.ref, lock)
        for build in (0, True, 97, 99, 100):
            with self.subTest(build=build), self.assertRaisesRegex(ValueError, "library baseline"):
                inputs.verify_library(self.app, self.ref, dict(lock, libraryBaseline=dict(universalBuild=build)))

    def test_wrong_revision_even_for_equal_bytes(self):
        with self.assertRaisesRegex(ValueError, "revision mismatch"):
            inputs.contract(self.app, self.ref, "2" * 40)

    def test_altered_vendor(self):
        (self.app / "vendor/contract/a").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "inventory mismatch"):
            inputs.contract(self.app, self.ref, self.commit)

    def test_extra_platform_file(self):
        (self.ref / "contract/extra").touch()
        with self.assertRaisesRegex(ValueError, "inventory mismatch"):
            inputs.contract(self.app, self.ref, self.commit)

    def test_branch_is_not_a_pin(self):
        for arg in ("HEAD", "main", "../bad", "1" * 39, "--help", "0" * 40 + "\n"):
            with self.assertRaises(ValueError):
                inputs.revision(arg)
