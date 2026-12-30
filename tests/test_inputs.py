import hashlib
import json
from pathlib import Path
import tempfile
import unittest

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
