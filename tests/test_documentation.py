"""Check public documentation without contacting the website."""
from pathlib import Path
import re
import struct
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "docs/screenshots"
IMAGES = {"home.png", "boot.png", "comet-run.png"}


class Documentation(unittest.TestCase):
    def test_readme_uses_reviewed_local_images_and_project_links(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("](https://teleos.games/)", readme)
        self.assertIn("](https://teleos.games/install/)", readme)
        images = re.findall(r"!\[([^\]]*)\]\(([^)]+)\)", readme)
        self.assertEqual({src for _, src in images}, {"docs/screenshots/" + n for n in IMAGES})
        self.assertTrue(all(alt.strip() for alt, _ in images))
        self.assertIn("docs/screenshots/NOTICE", readme)
        self.assertIn("TeleOS media", (SHOTS / "NOTICE").read_text(encoding="utf-8"))
        for target in re.findall(r"\]\(([^)]+)\)", readme):
            if not target.startswith(("https://", "#")):
                self.assertTrue((ROOT / target.split("#")[0]).is_file(), target)

    def test_guest_pngs_have_no_metadata_or_trailing_content(self):
        # Human review is also required for the visible contents.
        for name in IMAGES:
            with self.subTest(name=name):
                data = (SHOTS / name).read_bytes()
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                offset, kinds = 8, []
                while offset < len(data):
                    length, kind = struct.unpack_from(">I4s", data, offset)
                    end = offset + 8 + length
                    self.assertLessEqual(end + 4, len(data))
                    self.assertEqual(zlib.crc32(data[offset + 4:end]),
                                     struct.unpack_from(">I", data, end)[0])
                    kinds.append(kind)
                    offset = end + 4
                self.assertRegex(b"".join(kinds), rb"\AIHDR(?:IDAT)+IEND\Z")
