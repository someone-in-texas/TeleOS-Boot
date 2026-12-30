"""Offline policy checks in addition to actionlint's workflow validation."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/manual.yml"


class ManualChecks(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text()
        self.steps = self.text.split("\n      - ")[1:]

    def test_manual_default_branch_only(self):
        self.assertEqual(re.findall(r"^  (\w+):", self.text.split("on:\n", 1)[1].split("\n\n")[0],
                                    re.M), ["workflow_dispatch"])
        self.assertIn("default: verify\n", self.text)
        self.assertIn("github.ref == format('refs/heads/{0}', github.event.repository.default_branch)", self.text)
        self.assertIn("cancel-in-progress: true", self.text)
        self.assertIn("timeout-minutes:", self.text)
        self.assertIn("runs-on: ubuntu-24.04", self.text)
        self.assertNotIn("matrix:", self.text)
        self.assertNotIn("self-hosted", self.text)

    def test_no_credentials_or_privileged_project_steps(self):
        self.assertEqual(re.findall(r"^permissions:\n((?:  .+\n)+)", self.text, re.M),
                         ["  contents: read\n"])
        self.assertIn("persist-credentials: false", self.text)
        self.assertNotIn("secrets", self.text.lower())
        self.assertNotIn("privileged", self.text.lower())
        self.assertIn("sudo apt-get", self.steps[0])
        self.assertNotIn("sudo", "".join(self.steps[1:]))
        actions = re.findall(r"uses: (\S+)", self.text)
        self.assertEqual([item.split("@")[0] for item in actions],
                         ["actions/checkout", "actions/setup-node", "actions/upload-artifact"])
        for item in actions:
            self.assertRegex(item, r"@[0-9a-f]{40}$")

    def test_opt_in_one_day_artifact_only(self):
        self.assertIn("python3 boot.py verify --sources-only", self.text)
        self.assertIn("python3 boot.py boot --check", self.text)
        self.assertIn('report["virtualHelper"]', self.text)
        for step in self.steps[-2:]:
            self.assertIn("if: inputs.mode == 'build-and-keep-iso'", step)
        self.assertIn("sha256sum -c", self.steps[-2])
        self.assertIn("retention-days: 1", self.steps[-1])
        self.assertIn("path: out/preview/", self.steps[-1])
        self.assertNotIn(".log", "".join(self.steps[-2:]))
