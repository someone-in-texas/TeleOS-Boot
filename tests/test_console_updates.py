"""Disposable console publisher, player and recovery. No network or signing identity."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import console_update
import console
import console_release as release
import update_panel
import updates

EDIT = "resources/app/src/console/settings.cjs"
STORAGE = "resources/app/src/console/storage.cjs"
ORIGIN = "https://updates.example.org/boot/latest.tbu"
BASE = {"version": "3.0.2", "universalBuild": 99, "platform": "a" * 40, "universal": "b" * 40}
NEXT = {**BASE, "universalBuild": 100, "universal": "c" * 40}


def tree(base, upstream, edit=b"before"):
    name = upstream["version"]
    data = {release.PACKAGE: release.pretty(dict(version=name, teleosBuild=upstream["universalBuild"]), sort=False),
            release.LOCKFILE: release.pretty(dict(version=name, packages={"": dict(version=name)}), sort=False),
            EDIT: edit, STORAGE: b"unchanged", "resources/host/channel/helper.json": b"pinned"}
    manifest = dict(target={"id": "linux-x64"}, controller=dict(mode="devices"), contract=upstream["platform"],
                    services={"channel": "d" * 64}, files={k[10:]: release.digest(v) for k, v in data.items()})
    data[release.MANIFEST] = release.pretty(manifest)
    data[release.STAMP] = (release.digest(data[release.MANIFEST]) + "\n").encode()
    data["TeleOS-Universal"] = b"runtime"
    entries = {}
    for key, raw in data.items():
        file = base / key
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(raw)
        app = key == "TeleOS-Universal"
        file.chmod(0o755 if app else 0o644)
        entries[key] = dict(size=len(raw), sha256=release.digest(raw), kind="file", executable=app)
    for folder in base.rglob("*"):
        if folder.is_dir():
            entries[folder.relative_to(base).as_posix()] = {"kind": "directory"}
    index = release.pretty(dict(members=entries, target=manifest["target"]))
    (base / release.INDEX).write_bytes(index)
    return release.digest(index)


class Releases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.base, self.target = self.root / "original", self.root / "proposed"
        index = tree(self.base, BASE)
        self.record = dict(version=BASE["version"], variant="devices", upstream=BASE,
                           preview=dict(inventorySha256=index, channelHelper="d" * 64))
        self.channel = dict(format=1, publicKey=release.encode(release.SPKI + b"a" * 32), url=ORIGIN)
        self.record["consoleUpdates"] = self.channel
        self.transfers = self.root / "Library/Transfers"
        self.transfers.mkdir(parents=True, mode=0o700)
        self.store = updates.Store(self.record, self.base, self.transfers)
        self.body = self.make()
        self.fields = json.loads(self.body[len(release.DOMAIN):])

    def make(self, upstream=NEXT):
        tree(self.target, upstream, str(upstream["universalBuild"]).encode())
        body, review = console_update.delta(self.record, self.base, self.target, upstream, self.target / "resources/app")
        self.assertEqual(review["changes"], [EDIT])
        return body

    def test_reproduce_full_target_then_drop_private_copy(self):
        for name in ("3.0.2", "3.0.3", "3.1.0"):
            data = self.make(dict(NEXT, version=name))
            verified = release.reconstruct(data, self.record, self.base)
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                copy = release.materialize(self.base, verified, Path(tmp))
                for target in self.target.rglob("*"):
                    path = copy / target.relative_to(self.target)
                    if target.is_file():
                        self.assertEqual(target.read_bytes(), path.read_bytes())
                        self.assertEqual(path.stat().st_nlink, 1)
                        self.assertEqual(path.stat().st_mode, target.stat().st_mode)
                self.assertEqual((self.base / EDIT).read_bytes(), b"before")
            self.assertFalse(copy.exists())

    def test_policy_rejects_other_trust_sources(self):
        self.assertEqual(release.policy(self.channel), self.channel)
        self.assertIsNone(release.policy(dict(self.channel, url=None))["url"])
        cases = [dict(publicKey="not a key"), dict(publicKey=release.encode(b"secret")), dict(format=True),
                 dict(format=2), dict(redirect=ORIGIN)]
        for url in ["http://a.org/update", "https://a.org/x?q", ORIGIN + "#x", "https://key@a.org/a",
                    "https://a.org/../x", "https://a.org/one\n", "https://localhost/test", "https://a.org//a"]:
            cases.append(dict(url=url))
        for bad in cases:
            with self.subTest(bad), self.assertRaises(ValueError):
                release.policy(dict(self.channel, **bad))

    def test_only_exact_console_edits_on_the_original_iso(self):
        bad = [dict(version="2.0.0"), dict(version="3.01.0"), dict(version="3.1.0-pre"), dict(build=99),
               dict(build=True), dict(build=101), dict(format=True), dict(target="linux-arm64"), dict(base="f" * 64),
               dict(commit="0" * 40), dict(commit=BASE["universal"]), dict(commit="branch"), dict(library="other"),
               dict(variant="keyboard"), dict(unknown=True), dict(inventory="0" * 64), dict(changes={})]
        for path in ["/tmp/executable", "../bad", EDIT + "/../settings.cjs", STORAGE, release.INDEX,
                     release.PACKAGE, "resources/host/channel/teleos-channel", "resources/app/src/console/new.js"]:
            bad.append(dict(changes={path: release.encode(b"bad")}))
        for change in bad:
            with self.subTest(change), self.assertRaises(ValueError):
                release.reconstruct(release.payload(dict(self.fields, **change)), self.record, self.base)
        for other in (self.body.replace(b'"build":100', b'"build":0,"build":100'), self.body.strip(), b"bad"):
            with self.assertRaises(ValueError):
                release.reconstruct(other, self.record, self.base)

    def test_base_corruption_and_links_block_copy(self):
        verified = release.reconstruct(self.body, self.record, self.base)
        (self.base / STORAGE).write_bytes(b"not original")
        with self.assertRaises(ValueError):
            release.materialize(self.base, verified, self.root)
        (self.base / STORAGE).unlink()
        (self.base / STORAGE).symlink_to(self.target / STORAGE)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp, self.assertRaises(ValueError):
            release.materialize(self.base, verified, Path(tmp))
        (self.base / release.INDEX).write_bytes(b"{}")
        with self.assertRaises(ValueError):
            release.reconstruct(self.body, self.record, self.base)

    def test_real_sign_and_verify_and_wrong_key(self):
        openssl = console_update.openssl()
        if not openssl:
            self.skipTest("OpenSSL with Ed25519 is required for this host check")
        private, public = self.root / "ephemeral", self.root / "public"
        subprocess.run([openssl, "genpkey", "-algorithm", "ED25519", "-out", private], check=True)
        subprocess.run([openssl, "pkey", "-in", private, "-pubout", "-outform", "DER", "-out", public], check=True)
        file = self.root / "body"
        file.write_bytes(self.body)
        sig = subprocess.check_output([openssl, "pkeyutl", "-sign", "-rawin", "-inkey", private, "-in", file])
        private.unlink()
        signed = self.body + sig
        with self.assertRaises(ValueError):
            release.review(signed, self.record, self.base, openssl=openssl)
        self.channel["publicKey"] = release.encode(public.read_bytes())
        self.assertEqual(release.review(signed, self.record, self.base, openssl=openssl).build, 100)
        for other in (signed[1:], signed[:-1], signed[:-1] + bytes([sig[-1] ^ 1]),
                      signed.replace(b'"build":100', b'"build":200'), b"x" * (release.LIMIT + 1)):
            with self.assertRaises(ValueError):
                release.review(other, self.record, self.base, openssl=openssl)

    def test_manual_https_only_and_bounded_responses(self):
        with patch.object(updates, "HTTPSConnection") as https:
            connection = https.return_value
            response = connection.getresponse.return_value
            response.status = 200
            headers = {"Content-Length": "3"}
            response.getheader.side_effect = headers.get
            response.read1.side_effect = [b"a", b"bc"]
            self.assertEqual(updates.download(ORIGIN), b"abc")
            https.assert_called_once_with("updates.example.org", timeout=10)
            self.assertEqual(connection.request.call_args.args, ("GET", "/boot/latest.tbu"))
            response.status = 204
            self.assertIsNone(updates.download(ORIGIN))
            for code, extra in [(302, {}), (404, {}), (200, {"Transfer-Encoding": "chunked"}),
                                (200, {"Content-Encoding": "gzip"}), (200, {"Content-Length": ""}),
                                (200, {"Content-Length": str(release.LIMIT + 1)}), (200, {})]:
                response.status = code
                response.read1.side_effect = [b""]
                with patch.dict(headers, extra), self.assertRaises(ValueError):
                    updates.download(ORIGIN)
            self.assertEqual(connection.close.call_count, 9)

    def test_no_channel_means_no_remote_or_local_checks(self):
        self.record.pop("consoleUpdates")
        store = updates.Store(self.record, self.base, self.transfers)
        self.assertIsNone(store.current())
        with patch.object(updates, "download") as download:
            for local in (True, False):
                with self.assertRaises(ValueError):
                    store.check(local)
            download.assert_not_called()

    def offer(self, data=None):
        signatures = patch.object(release, "verify_signature")
        signatures.start()
        self.addCleanup(signatures.stop)
        self.store.inbox.write_bytes((data or self.body) + b"x" * 64)
        self.store.inbox.chmod(0o600)
        return self.store.check(local=True)

    def test_install_try_confirm_rollback_and_explicit_retry_preserve_library(self):
        save = self.transfers.parent / "save"
        save.write_bytes(b"progress")
        offer = self.offer()
        self.assertIsNone(self.store.current())
        selected = self.store.install(offer)
        self.assertEqual(self.store.current().choice, "pending")
        self.assertIsNone(self.store.check(local=True))
        with self.assertRaises(ValueError):
            self.store.install(offer)
        trial, copy = self.store.begin(selected, self.root)
        self.assertEqual((copy / EDIT).read_bytes(), b"100")
        self.assertEqual(self.store.current().choice, "starting")
        active = self.store.choose(trial, "active")
        rolled = self.store.choose(active, "iso")
        with self.assertRaises(ValueError):
            self.store.choose(active, "starting")
        self.assertEqual(self.store.choose(rolled, "pending"), selected)
        self.assertEqual(save.read_bytes(), b"progress")
        self.assertEqual((self.base / EDIT).read_bytes(), b"before")
        other = dict(self.record, preview=dict(self.record["preview"], inventorySha256="f" * 64))
        self.assertIsNone(updates.Store(other, self.base, self.transfers).current())

    def test_never_downgrade_or_overwrite_previous_on_torn_stage(self):
        one = self.offer()
        old = self.store.install(one)
        two = self.offer(self.make(dict(NEXT, universalBuild=101, version="3.0.3", universal="e" * 40)))
        replace_file = os.replace

        def stop(source, target):
            if target == self.store.state:
                raise OSError("power interrupted")
            replace_file(source, target)
        with patch("os.replace", side_effect=stop), self.assertRaises(OSError):
            self.store.install(two)
        self.assertEqual(self.store.current(), old)
        self.store.validated(old)
        latest = self.store.install(two)
        self.assertFalse(self.store.path(old).exists())
        self.store.choose(latest, "iso")
        with self.assertRaises(ValueError):
            self.store.offer(one[1])
        with self.assertRaises(ValueError):
            self.offer(self.make(dict(NEXT, universalBuild=102, universal="f" * 40)))

    def test_corruption_space_and_linked_files_do_not_select_anything(self):
        offer = self.offer()
        with patch("os.statvfs", return_value=Mock(f_bavail=1, f_frsize=8)), self.assertRaises(ValueError):
            self.store.install(offer)
        self.assertIsNone(self.store.current())
        target = self.store.path(offer[0])
        target.symlink_to(self.store.inbox)
        with self.assertRaises(ValueError):
            self.store.install(offer)
        target.unlink()
        selected = self.store.install(offer)
        target.write_bytes(b"wrong")
        with self.assertRaises(ValueError):
            self.store.begin(selected, self.root)
        self.assertEqual(self.store.current().choice, "starting")
        self.store.state.unlink()
        self.store.state.symlink_to(target)
        with self.assertRaises(ValueError):
            self.store.current()
        self.assertEqual(target.read_bytes(), b"wrong")

    def test_repair_requires_review_and_the_same_verified_file(self):
        offer = self.offer()
        selected = self.store.install(offer)
        path = self.store.path(selected)
        for damage in ("empty", "changed", "missing"):
            with self.subTest(damage=damage):
                if damage == "missing":
                    path.unlink()
                else:
                    path.write_bytes(b"" if damage == "empty" else b"a" * len(offer[1]))
                with self.assertRaises(FileNotFoundError if damage == "missing" else ValueError):
                    self.store.begin(selected, self.root)
                repair = self.store.check(local=True)
                self.assertEqual(repair, offer)
                self.assertEqual(self.store.current().choice, "starting")
                self.assertEqual(self.store.install(repair), selected)
                self.assertEqual(path.read_bytes(), offer[1])
                self.assertIsNone(self.store.check(local=True))
        path.unlink()
        path.symlink_to(self.store.inbox)
        with self.assertRaises(ValueError):
            self.store.check(local=True)
        self.assertTrue(path.is_symlink())

    def test_supervisor_fallback_is_once_and_preserves_device_choice(self):
        self.store.install(self.offer())
        with patch.object(console, "HOME", self.root), patch.object(console.Store, "session", return_value=self.store), \
                patch.object(console, "play", side_effect=[None, True, True]) as play:
            self.assertTrue(console.launch(True, None))
            self.assertEqual(self.store.current().choice, "starting")
            self.assertTrue(console.launch(True, None))
            calls = play.call_args_list
            self.assertEqual(len(calls), 3)
            self.assertNotEqual(calls[0].args[0], console.APP)
            self.assertFalse(calls[0].args[0].exists())
            self.assertEqual([call.args for call in calls[1:]], [(console.APP, True, None)] * 2)

    def test_no_scratch_space_runs_iso_without_consuming_pending_update(self):
        pending = self.store.install(self.offer())
        with patch.object(console.Store, "session", return_value=self.store), \
                patch.object(console.tempfile, "TemporaryDirectory", side_effect=OSError("no space")), \
                patch.object(console, "play", return_value=True) as play:
            self.assertTrue(console.launch(False, None))
            play.assert_called_once_with(console.APP, False, None, fallback=True)
            self.assertEqual(self.store.current(), pending)

    def test_user_choice_while_running_wins_even_after_failure(self):
        self.store.install(self.offer())

        def play(_app, _devices, _panel, *, trial, ready):
            ready()
            self.assertEqual(self.store.current().choice, "active")
            self.store.choose(self.store.current(), "iso")
            return False
        with patch.object(console, "HOME", self.root), patch.object(console.Store, "session", return_value=self.store), \
                patch.object(console, "play", side_effect=play) as launch:
            self.assertFalse(console.launch(False, None))
            self.assertEqual(self.store.current().choice, "iso")
            self.assertEqual(launch.call_count, 1)

    def test_temporary_update_menu_and_review_explain_when_the_download_clears(self):
        self.offer()
        panel = update_panel.UpdatePanel()
        panel.show, panel.later = Mock(), Mock()
        panel.cleanup, panel.settings = Mock(), Mock()
        panel.page, panel.temporary = "welcome", True
        with patch.object(update_panel.Store, "session", return_value=self.store):
            panel.console_updates()
        self.assertIn("shutdown or restart", panel.show.call_args.args[1])
        panel.lookup(self.store, local=True)
        panel.checking.join(timeout=5)
        panel.later.call_args.args[1]()
        self.assertIn("shutdown or restart", panel.show.call_args.args[1])
        self.assertIsNone(self.store.current())

    def test_check_and_switch_default_to_cancel(self):
        offer = self.offer()
        panel = update_panel.UpdatePanel()
        panel.show = Mock()
        panel.later = Mock()
        panel.temporary = False
        panel.page = "welcome"
        panel.lookup(self.store, local=True)
        panel.checking.join(timeout=5)
        panel.later.call_args.args[1]()
        self.assertIn("portable volume", panel.show.call_args.args[1])
        self.assertNotIn("shutdown or restart", panel.show.call_args.args[1])
        actions = panel.show.call_args.args[2]
        self.assertEqual(actions[0], ("Cancel", panel.console_updates))
        self.assertIsNone(self.store.current())
        actions[1][1]()
        self.assertEqual(self.store.current(), offer[0])
        panel.switch(self.store, offer[0], "iso")
        self.assertEqual(panel.show.call_args.args[2][0], ("Cancel", panel.console_updates))
        self.assertEqual(self.store.current(), offer[0])
        panel.show.call_args.args[2][1][1]()
        self.assertEqual(self.store.current().choice, "iso")
