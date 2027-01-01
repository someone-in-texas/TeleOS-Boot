import ast
from pathlib import Path
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree

from builder import notices

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "image"


class ImageBoundary(unittest.TestCase):
    def test_boot_license_is_present_in_the_live_system(self):
        license_text = (ROOT / "LICENSE").read_text()
        self.assertTrue(license_text.startswith("MIT License\n"))
        self.assertIn("sell", license_text)
        entries = notices.documents()
        self.assertEqual([next(entries).name, next(entries).name], ["LICENSE", "NOTICE"])

    def test_iso_includes_licenses_and_metadata_with_fixed_public_modes(self):
        sources = ["LICENSE", "NOTICE", "record.json", "packages.tsv", "output/licenses.txt"]
        command = ["install", "-m", "0644", *sources, "cd/"]
        self.assertIn(" ".join(command), (ROOT / "builder/iso").read_text().splitlines())
        for mask in (0o022, 0o077):
            with self.subTest(mask=mask), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "cd").mkdir()
                (root / "output").mkdir()
                for name in sources:
                    (root / name).write_text(name)
                    (root / name).chmod(0o666 & ~mask)
                subprocess.run(command, cwd=root, umask=mask, check=True)
                for name in sources:
                    file = root / "cd" / Path(name).name
                    self.assertEqual(file.read_text(), name)
                    self.assertEqual(file.stat().st_mode & 0o777, 0o644)
                    self.assertEqual((root / name).stat().st_mode & 0o777, 0o666 & ~mask)

    def test_player_font_coverage(self):
        packages = (ROOT / "builder/packages").read_text().split()
        archives = (ROOT / "builder/archives.lock").read_text().splitlines()
        for name in ("fonts-noto-core", "fonts-droid-fallback", "fontconfig"):
            self.assertIn(name, packages)
            self.assertTrue(any(Path(p).name.startswith(name + "_") for p in archives))
        configure = (IMAGE / "configure").read_text()
        self.assertIn('fc-list ":charset=$codepoint" family', configure)
        checked = configure.split("for codepoint in ")[1].split(";")[0].split()
        for symbol in "→★＋－":
            self.assertIn(f"{ord(symbol):04x}", checked)

    def test_license_bundle_excludes_notification_ui_code(self):
        for name in ("NOTICE", "NOTICES.txt", "LICENSE", "LICENSE.txt", "LICENSES.chromium.html",
                     "COPYING", "copyright"):
            self.assertTrue(notices.terms(name))
        for name in ("notice-preload.cjs", "notice.html", "notice.css", "notice.cjs", "licenses.zip"):
            self.assertFalse(notices.terms(name))

    def test_syntax(self):
        for item in [*IMAGE.rglob("*.py"), *ROOT.glob("tools/*.py"), *ROOT.glob("builder/*.py"),
                     *ROOT.glob("tests/controller/*.py")]:
            ast.parse(item.read_bytes())
        ElementTree.parse(IMAGE / "system/rc.xml")
        for item in [*ROOT.glob("builder/*"), *IMAGE.rglob("*"), *ROOT.glob("apple/*"),
                     *ROOT.glob("tests/controller/*")]:
            if item.is_file() and item.read_bytes().startswith(b"#!") and item.suffix != ".py":
                subprocess.run(["bash" if "bash" in item.read_text().splitlines()[0] else "sh",
                                "-n", item], check=True)

    def test_early_mount_points(self):
        assembly = (ROOT / "builder/iso").read_text()
        directories = assembly.split("mkdir -p initrd/{")[1].split("}")[0].split(",")
        for name in ("state", "dev", "proc", "sys", "newroot", "bin", "lib"):
            self.assertIn(name, directories)

    def test_volatile_boot(self):
        init = (IMAGE / "init").read_text()
        for word in ("iso9660 -o ro,nodev,nosuid,noexec", "sha256sum -c", "squashfs -o loop,ro",
                     "tmpfs", "remount,bind,ro", "switch_root"):
            self.assertIn(word, init)
        for word in ("swapon", "fsck", "mount -a", "efibootmgr", "live-config"):
            self.assertNotIn(word, "\n".join(s for s in init.splitlines() if not s.startswith("#")))
        for opt in ("noresume", "nohibernate", "efi=noruntime", "systemd.gpt_auto=0",
                    "rd.systemd.gpt_auto=0", "systemd.swap=0", "fsck.mode=skip"):
            self.assertIn(opt, (IMAGE / "grub.cfg").read_text().split())

    def test_unprivileged_session(self):
        service = (IMAGE / "system/teleos.service").read_text()
        for entry in ("User=player", "PAMName=login", "-nolisten tcp", "UMask=0077"):
            self.assertIn(entry, service)
        text = "\n".join(path.read_text() for path in IMAGE.rglob("*") if path.is_file())
        for option in ("--no-sandbox", "--remote-debugging", "ELECTRON_DISABLE_SANDBOX",
                       "--virtual-pads", "xhost +", "NOPASSWD", "shell=True"):
            self.assertNotIn(option, text)
        self.assertIn('TELEOS_OFFLINE="1"', text)
