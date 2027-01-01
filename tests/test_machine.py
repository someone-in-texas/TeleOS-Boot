import io
import json
import os
from pathlib import Path
import socket
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import candidate
import machine


class GuestInputs(unittest.TestCase):
    def test_monitor_and_pad_sockets_work_inside_a_deep_checkout(self):
        original = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp) / ("guest-" * 20)
            run = checkout / ".local/runs/console"
            run.mkdir(parents=True)
            try:
                os.chdir(checkout)
                for name in ("qmp", "pad"):
                    path = run.resolve() / name
                    self.assertGreater(len(os.fsencode(path)), 108)
                    short = machine.socket_path(path)
                    self.assertEqual(Path(short).resolve(), path)
                    with socket.socket(socket.AF_UNIX) as server, socket.socket(socket.AF_UNIX) as client:
                        server.bind(short)
                        server.listen(1)
                        client.connect(short)
                        server.accept()[0].close()
                self.assertEqual(machine.socket_path("/short/qmp"), "/short/qmp")
            finally:
                os.chdir(original)

    def test_handoff_removes_host_ownership_and_rejects_links(self):
        item = tarfile.TarInfo("example")
        item.uname, item.uid = "somebody", 501
        machine.public(item)
        self.assertEqual((item.uname, item.uid), ("root", 0))
        item.type = tarfile.SYMTYPE
        with self.assertRaises(ValueError):
            machine.public(item)
        with self.assertRaises(ValueError):
            machine.recipe(item)

    def test_private_checkout_still_supplies_readable_guest_build_inputs(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(machine, "ROOT", Path(tmp)):
            root = Path(tmp)
            (root / "builder").mkdir()
            (root / "image").mkdir()
            stages = {"base": (), "package": ("SDL3.tar.gz", "electron.zip"), "iso": ("image",),
                      "media": ("identity", "compatibility", "TeleOS-Boot.tbu")}
            index = "dists/trixie/main/binary-amd64/Packages.xz"
            package = "mirror/pool/example.deb"
            mirror = {"mirror/" + index: "main.xz", package: "example.deb"}
            names = ("builder/package", "image/grub.cfg", "image/command",
                     *mirror.values(), *stages["package"], *stages["media"])
            for name in names:
                (root / name).write_bytes(name.encode())

            for mask in (0o022, 0o077):
                for name in (*names, "image"):
                    (root / name).chmod((0o755 if name in ("image", "image/command") else 0o644) & ~mask)
                original = {name: (root / name).stat().st_mode for name in (*names, "image")}
                for stage, inputs in stages.items():
                    with self.subTest(stage=stage, mask=oct(mask)):
                        data = io.BytesIO()
                        files = {k: root / k for k in inputs}
                        files[package] = root / mirror[package]
                        with patch.object(machine, "INDEXES", {"main.xz": index}), \
                                patch.object(machine, "seed", side_effect=lambda name: root / name), \
                                tarfile.open(fileobj=data, mode="w") as tar:
                            machine.add_build_inputs(tar, stage, files)
                        data.seek(0)
                        with tarfile.open(fileobj=data) as tar:
                            expected = set(inputs) | set(mirror) | {"builder/package"}
                            if stage == "iso":
                                expected.update({"image/grub.cfg", "image/command"})
                            self.assertCountEqual(tar.getnames(), expected)
                            self.assertEqual(tar.getmember("builder/package").mode, 0o644)
                            for item in tar:
                                self.assertEqual((item.uid, item.gid), (0, 0))
                                if stage == "media" and item.name in inputs:
                                    self.assertEqual(item.mode, original[item.name] & 0o777)
                                else:
                                    executable = item.isdir() or item.name == "image/command"
                                    self.assertEqual(item.mode, 0o755 if executable else 0o644)
                                if item.isfile():
                                    payload = mirror.get(item.name, item.name).encode()
                                    self.assertEqual(tar.extractfile(item).read(), payload)
                self.assertEqual(original, {name: (root / name).stat().st_mode for name in original})

    def test_untrusted_preview_rejected_before_extraction(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "bad.tar.gz"
            archive.write_bytes(b"broken")
            with self.assertRaisesRegex(ValueError, "wrong preview archive"):
                candidate.verify_preview(None, archive, "keyboard", {"archiveSha256": "0" * 64})

    def test_preview_escapes_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "bad.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                tar.addfile(tarfile.TarInfo("TeleOS-Universal-linux-x64/../../escaped"), io.BytesIO())
            with self.assertRaisesRegex(ValueError, "unsafe preview"):
                candidate.verify_preview(None, archive, "keyboard", {"archiveSha256": candidate.sha(archive)})

    def test_duplicate_archive_members_are_rejected_before_use(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "duplicates.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                for name in ("File", "file"):
                    tar.addfile(tarfile.TarInfo("TeleOS-Universal-linux-x64/" + name), io.BytesIO())
            with self.assertRaisesRegex(ValueError, "unsafe preview"):
                candidate.verify_preview(None, archive, "keyboard", {"archiveSha256": candidate.sha(archive)})

    def test_variants_are_distinct_and_bound(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            lines = []
            for variant in ("keyboard", "devices", "virtual"):
                path = folder / (variant + ".tar.gz")
                path.write_text(variant)
                digest = candidate.sha(path)
                helper = digest if variant != "keyboard" else "none"
                lines.append(f"RESULT {variant} {digest} {digest} {helper} {'a' * 64} passed")
            (folder / "summary").write_text("\n".join(lines))
            self.assertEqual(len(candidate.index_packages(folder)), 3)
            for channel in ("none", "b" * 64, "-"):
                (folder / "summary").write_text("\n".join([lines[0].replace("a" * 64, channel), *lines[1:]]))
                with self.assertRaises(ValueError):
                    candidate.index_packages(folder)
            (folder / "summary").write_text("\n".join(lines))
            (folder / "devices.tar.gz").write_text("virtual")
            with self.assertRaisesRegex(ValueError, "archive mismatch"):
                candidate.index_packages(folder)

    def test_channel_is_the_reviewed_amd64_build_for_this_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "native/channels.c"
            source.parent.mkdir()
            source.write_bytes(b"source")
            binary = root / "resources/host/channel/teleos-channel"
            binary.parent.mkdir(parents=True)
            meta = binary.with_name("helper.json")
            for arch in (b"\xb7\x00", b"\x3e\x00"):
                binary.write_bytes(b"\x7fELF\x02\x01" + b"\0" * 12 + arch)
                meta.write_text(json.dumps(dict(format=1, target="linux-x64", source=candidate.sha(source),
                                                binary=candidate.sha(binary))))
                digest = candidate.sha(meta)
                record = {"services": {"channel": digest}}
                if arch != b"\x3e\x00":
                    with self.assertRaisesRegex(ValueError, "amd64"):
                        candidate.verify_channel(root, root, record, digest)
            candidate.verify_channel(root, root, record, digest)
            with self.assertRaisesRegex(ValueError, "helper drift"):
                candidate.verify_channel(root, root, {}, digest)
            source.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "helper drift"):
                candidate.verify_channel(root, root, record, digest)
            source.write_bytes(b"source")
            binary.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "helper drift"):
                candidate.verify_channel(root, root, record, digest)

    def test_no_shared_disks_or_network_in_builder(self):
        args = (Path(machine.__file__)).read_text()
        self.assertIn('"-nic", "none"', args)
        for arg in ("-virtfs", "-fsdev", "usb-host", "/dev/disk", "-netdev"):
            self.assertNotIn(arg, args)
