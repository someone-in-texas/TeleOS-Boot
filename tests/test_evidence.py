"""Tests for the test harness. Never launch a guest or touch operator disks here."""
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import evidence
from inputs import read, write


class Evidence(unittest.TestCase):
    def test_next_launch_requires_the_running_and_selected_versions(self):
        staged = re.compile(evidence.next_launch_pattern(99, 100), re.I)
        reset = re.compile(evidence.next_launch_pattern(100), re.I)
        base = "Running 3.0.2 · build 99 Next start "
        updated = "Running 3.0.2 · build 100 Next start "
        self.assertRegex(base + "3.0.2 · build 100", staged)
        self.assertRegex(updated + "ISO version", reset)
        self.assertNotRegex(base + "3.0.2 · build 1000 Use ISO version", staged)
        self.assertNotRegex(updated + "3.0.2 · build 100", staged)
        self.assertNotRegex(base + "ISO version Use downloaded version", reset)
        self.assertNotRegex(updated + "3.0.2 · build 100 Use ISO version", reset)

    def test_confirmation_text_must_match_on_one_capture(self):
        with tempfile.TemporaryDirectory() as tmp, patch("evidence.time.sleep"):
            path = Path(tmp)
            run = evidence.Run(path, {"observations": []}, 10)
            run.proc, run.mon = Mock(), Mock()
            run.proc.poll.return_value = None
            frame = path / "latest.png"
            frame.write_bytes(b"one")
            run.mon.screen.return_value = frame
            prompt = "Check this preview? One check only."
            with patch("evidence.ocr", side_effect=["Check this preview?", "One check only.", prompt]) as ocr:
                result = run.expect("review", "check this preview.*one check only", alternate=True)
            self.assertEqual(result, prompt)
            ocr.assert_called_with(frame, "-c", "thresholding_method=1", psm=6)
            run.mon.screen.assert_called_once()
            self.assertEqual((path / "review.png").read_bytes(), b"one")

    def test_console_update_suite_reuses_only_its_new_synthetic_volume(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            lock = read(evidence.LOCK)
            write(path / "manifest.json", dict(build=lock["build"], variant="devices",
                  upstream={"universalBuild": lock["universalBuild"]}))
            reviewed = {"iso": 99, "update": 100}
            with patch("evidence.stage", return_value=path), patch("vm.verify_iso", return_value="hash"), \
                    patch("evidence.test", return_value={"sha256": "hash"}) as run, \
                    patch("shutil.which", return_value="ok"), patch("media.create") as create, \
                    patch("console_update.verify_file", return_value=reviewed) as verify:
                with self.assertRaises(ValueError):
                    evidence.suite(path, "updates")
                with self.assertRaises(ValueError):
                    evidence.suite(path, "console", update="signed")
                evidence.suite(path, "updates", update="signed")
                verify.assert_called_once_with(path, "signed")
                disk = create.call_args.args[0]
                self.assertRegex(disk, "^test-[a-f0-9]{12}-console$")
                self.assertEqual([item.args[1] for item in run.call_args_list], list(evidence.UPDATE_CASES))
                for item in run.call_args_list:
                    self.assertEqual(item.args[2], disk)
                    self.assertEqual(item.kwargs["update"], reviewed)

    def test_home_can_resume_with_an_unconfirmed_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            run = evidence.Run(path, {"observations": []}, 10)
            run.proc, run.mon = Mock(), Mock()
            run.proc.poll.return_value = None
            frame = path / "latest.png"
            frame.write_bytes(b"test")
            run.mon.screen.return_value = frame
            text = "Save not confirmed. Check Save Data before continuing. Private text. Comet Run Resume"
            with patch("evidence.ocr", return_value=text):
                run.expect("suspended", "Comet Run.*Resume")
            report = read(path / "test.json")
            self.assertEqual(report["lastCompleted"], "suspended")
            self.assertEqual(report["saveWarnings"], ["suspended"])
            self.assertNotIn("Private text", str(report))

    def test_resume_needs_the_complete_action_on_the_same_course_screen(self):
        frame = Path("course.png")
        with patch("evidence.ocr", side_effect=["Continue flight", "Start flight", "continue fli"]) as retry:
            self.assertTrue(evidence.resumable(frame, "Continue flight 0:01 flown"))
            retry.assert_not_called()
            partial = "continue fli Follow the gold line"
            self.assertTrue(evidence.resumable(frame, partial))
            retry.assert_called_once_with(frame, psm=6)
            self.assertFalse(evidence.resumable(frame, partial))
            self.assertFalse(evidence.resumable(frame, partial))

    def test_pilot_and_resume_must_be_visible_in_one_reading(self):
        frame = Path("slots.png")
        sparse = "Pilot files File 02 File 03 aul Resume 0:01 New pilot"
        with patch("evidence.ocr", return_value="File 01 ivy Resume 0:01") as retry:
            self.assertTrue(evidence.restored_pilot(frame, "Pilot files Ivy Resume 0:04"))
            retry.assert_not_called()
            self.assertTrue(evidence.restored_pilot(frame, sparse))
            retry.assert_called_once_with(frame, psm=6)
        for block in ("Ivy", "Ivy Resumed", "Ivy2 Resume", "Resume Ivy", "New pilot"):
            with self.subTest(block=block), patch("evidence.ocr", return_value=block):
                self.assertFalse(evidence.restored_pilot(frame, sparse))

    def test_music_reads_only_the_sound_page_and_rejects_ambiguity(self):
        with patch("evidence.ocr") as retry:
            for row, result in [("2 / 5", 2), ("3/5", 3), ("215", 2), ("2/5 3/5", None)]:
                text = f"Home music {row} Menu sounds"
                self.assertEqual(evidence.music_level(None, text), result)
            self.assertIsNone(evidence.music_level(None, "Other settings 3/5"))
            retry.assert_not_called()

    def test_music_rescans_same_image_if_focused_slider_loses_denominator(self):
        text = "Home music O== 2 @ | Keyboard & Mouse Menu sounds"
        screen = Path("focused.png")
        with patch("evidence.ocr", side_effect=["7 0 215", "3/5 2/5", "7 0 2", "3215"]) as retry:
            self.assertEqual(evidence.music_level(screen, text), 2)
            self.assertEqual(retry.call_args.args[0], screen)
            for _ in range(3):
                self.assertIsNone(evidence.music_level(screen, text))

    def test_restored_setting_requires_a_visible_three(self):
        with tempfile.TemporaryDirectory() as tmp, patch("evidence.time.sleep"):
            path = Path(tmp)
            run = evidence.Run(path, {"observations": []}, 10)
            run.proc, run.mon = Mock(), Mock()
            run.proc.poll.return_value = None
            frames = [path / "old.png", path / "new.png"]
            for frame in frames:
                frame.write_text(frame.name)
            run.mon.screen.side_effect = frames
            readings = ["Home music 2/5 Menu sounds", "Home music 3/5 Menu sounds"]
            with patch("evidence.ocr", side_effect=readings):
                run.expect("music-restored", "Home music", music=3)
            self.assertEqual((path / "music-restored.png").read_text(), "new.png")
            self.assertEqual(run.report["observations"][-1]["musicLevel"], 3)

    def test_copy_test_is_limited_to_the_reviewed_pair(self):
        lock = read(evidence.LOCK)
        current = dict(version="3.0.3", build=7, upstream=dict(universalBuild=101, universal=lock["universal"]),
                       libraryBaseline=lock["libraryBaseline"])
        previous = dict(version="3.0.2", build=6, bootRevision="53ed46262516e5343692666df0d6fea61b645753",
                        upstream=dict(universalBuild=99, universal="d821cb12b5f4bb13f0a7a587eaf3234e30bbde24"),
                        libraryBaseline=dict(universalBuild=98, universal="e75cb0478c695eb25700dbf858decf135e8e0505"))
        with patch("vm.verify_iso"), patch("evidence.read", return_value=previous) as read_old:
            self.assertEqual(evidence.copy_baseline(current, Path("old"), lock), 6)
            with self.assertRaises(ValueError):
                evidence.copy_baseline(dict(current, build=8), Path("old"), lock)
            for change in (dict(bootRevision="altered"), dict(build=5), dict(libraryBaseline={}),
                           dict(version="3.0.1"), dict(upstream=dict(universalBuild=99, universal="other"))):
                read_old.return_value = dict(previous, **change)
                with self.assertRaises(ValueError):
                    evidence.copy_baseline(current, Path("old"), lock)
        with self.assertRaises(ValueError):
            evidence.suite(Path("new"), "library-copy")

    def test_upgrade_requires_same_upstream_and_strictly_older_build(self):
        current = dict(build=2, upstream={"universal": "commit"}, version="3.0.2")
        with patch("vm.verify_iso"), patch("evidence.read") as get:
            for changes in [dict(build=2), dict(build=3), dict(build=0),
                            dict(upstream={"universal": "other"}), dict(version="other")]:
                previous = dict(current, build=1)
                previous.update(changes)
                get.side_effect = [current, previous]
                with self.assertRaises(ValueError):
                    evidence.baseline(Path("now"), Path("old"))
            get.side_effect = [current, dict(current, build=1)]
            self.assertEqual(evidence.baseline(Path("now"), Path("old")), 1)
            reviewed = dict(current, libraryBaseline=dict(universal="public", universalBuild=98))
            public = dict(current, build=1, upstream=dict(universal="public", universalBuild=98))
            get.side_effect = [reviewed, public]
            self.assertEqual(evidence.baseline(Path("now"), Path("old")), 1)
            get.side_effect = [reviewed, dict(reviewed, build=1)]
            self.assertEqual(evidence.baseline(Path("now"), Path("old")), 1)
            wrong = dict(reviewed["libraryBaseline"], universalBuild=97)
            get.side_effect = [reviewed, dict(reviewed, build=1, libraryBaseline=wrong)]
            with self.assertRaisesRegex(ValueError, "library baseline"):
                evidence.baseline(Path("now"), Path("old"))
            get.side_effect = [reviewed, dict(public, upstream=dict(public["upstream"], platform="different"))]
            with self.assertRaises(ValueError):
                evidence.baseline(Path("now"), Path("old"))

    def test_library_copy_suite_writes_only_synthetic_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            lock = read(evidence.LOCK)
            write(path / "manifest.json", dict(build=lock["build"], upstream=dict(universalBuild=lock["universalBuild"])))
            source = Path("build-six")
            with patch("evidence.stage", return_value=path), patch("vm.verify_iso", return_value="hash"), \
                    patch("evidence.test", return_value={"sha256": "hash"}) as run, \
                    patch("shutil.which", return_value="ok"), patch("evidence.copy_baseline", return_value=6), \
                    patch("media.create") as create, patch("media.snapshot") as copy, \
                    patch("media.locked") as locked, patch("media.disk", return_value=path / "manifest.json"):
                locked.return_value.__enter__.return_value = path, {}
                evidence.suite(path, "library-copy", source)
                original = create.call_args.args[0]
                self.assertRegex(original, "^test-[a-f0-9]{12}-old$")
                create.assert_called_once_with(original, baseline=6, build_six_fixture=True)
                new = original[:-3] + "upgrade"
                copy.assert_called_once_with(original, new, from_six=True)
                self.assertEqual([call.args[:3] for call in run.call_args_list], [
                    (source, "portable", original), (path, "uncopied", original), (path, "restore", new),
                    (path, "restore", new), (source, "downgrade", new)])
                result = read(path / "suite.json")
                self.assertEqual(result["beforeCopy"], result["afterCopy"])

    def test_upgrade_and_damage_only_on_new_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            lock = read(evidence.LOCK)
            record = dict(build=lock["build"], upstream={"universalBuild": lock["universalBuild"]},
                          version=lock["version"], variant="devices")
            write(path / "manifest.json", record)
            with patch("evidence.stage", return_value=path), patch("vm.verify_iso", return_value="hash"), \
                    patch("evidence.test", return_value={"sha256": "hash", "saveWarnings": ["suspended"]}) as run, \
                    patch("shutil.which", return_value="ok"), patch("evidence.baseline", return_value=1), \
                    patch("media.create") as create, patch("media.snapshot") as copy:
                evidence.suite(path, "full", Path("older"))
                disk = create.call_args_list[0].args[0]
                self.assertRegex(disk, "^test-[a-f0-9]{12}$")
                copy.assert_any_call(disk, disk + "-good")
                copy.assert_any_call(disk + "-good", disk + "-loss")
                copy.assert_any_call(disk + "-old", disk + "-upgrade")
                cases = {item.args[1]: item.args[2] for item in run.call_args_list}
                self.assertEqual(cases["interrupt"], disk + "-loss")
                self.assertEqual(cases["interrupted"], disk + "-loss")
                self.assertEqual(cases["downgrade"], disk + "-upgrade")
                self.assertEqual(cases["restore"], disk + "-upgrade")
                self.assertTrue(set(evidence.media.FAULTS) <= cases.keys())
                self.assertEqual(read(path / "suite.json")["result"], "passed")
                self.assertEqual(read(path / "suite.json")["results"][0]["saveWarnings"], ["suspended"])

    def test_failure_preserves_last_step_and_stops_guest(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            write(path / "manifest.json", {"bootRevision": "test"})
            with patch("evidence.stage", return_value=path), patch("vm.verify_iso", return_value="hash"), \
                    patch("shutil.which", return_value="ok"), patch("vm.args", return_value=[]), \
                    patch("evidence.qemu", return_value=[]), patch("subprocess.check_output", return_value="qemu"), \
                    patch.object(evidence.Run, "start", lambda self, *_: self.record("firmware")), \
                    patch.object(evidence.Run, "flow", side_effect=ValueError("timed out")), \
                    patch.object(evidence.Run, "finish") as finish:
                with self.assertRaisesRegex(ValueError, "timed out"):
                    evidence.test(path)
                finish.assert_called_once()
                report = read(path / "test.json")
                self.assertEqual(report["lastCompleted"], "firmware")
                self.assertEqual(report["result"], "failed")
                self.assertEqual(report["image"], "hash")

    def test_host_exit_cannot_count_as_poweroff(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = evidence.Run(Path(tmp), {"observations": []}, 20)
            run.keys = run.expect = Mock()
            run.mon = Mock()
            run.mon.call.return_value = {"running": False}
            run.mon.events = [{"event": "SHUTDOWN", "data": {"guest": False, "reason": "host-qmp-quit"}}]
            with self.assertRaisesRegex(ValueError, "guest-requested"):
                run.power()
            run.mon.events = [{"event": "SHUTDOWN", "data": {"guest": True, "reason": "guest-shutdown"}}]
            run.power()
            self.assertEqual(run.report["lastCompleted"], "poweroff")

    def test_restart_needs_a_guest_reset_after_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = evidence.Run(Path(tmp), {"observations": []}, 20)
            run.keys = run.expect = run.power = Mock()
            run.mon = Mock()
            reset = {"event": "RESET", "data": {"guest": True}}
            run.mon.events = [reset]
            with self.assertRaisesRegex(ValueError, "guest-requested restart"):
                run.restart()
            run.expect = lambda step, *_: run.mon.events.append(reset) if step == "welcome-again" else None
            run.restart()
            self.assertEqual(run.report["lastCompleted"], "restarted")

    def test_live_and_paused_home_are_distinct_observations(self):
        with tempfile.TemporaryDirectory() as tmp, patch("evidence.time.sleep"):
            run = evidence.Run(Path(tmp), {}, 20)
            for direct in (True, False):
                events = []
                run.keys = lambda *keys: events.extend(keys)
                def record(step, *_):
                    events.append(step)
                    return "Continue flight" if step == "saved" else ""
                run.expect = record
                run.flight(direct=direct)
                before = events[events.index("boost") + 1:events.index("suspended")]
                self.assertEqual(before, ["boost-recharged", "ctrl+ret"] if direct else
                                 ["esc", "paused-before-home", "ctrl+ret"])
                self.assertEqual("resumed-pause" in events, not direct)
                self.assertLess(events.index("resumed"), events.index("saved"))

    def test_windowed_restore_observes_each_page_before_exit(self):
        run = Mock(spec=evidence.Run)
        steps = []
        run.keys.side_effect = lambda *keys: steps.extend(keys)
        run.expect.side_effect = lambda step, *_, **kw: steps.append(step)
        evidence.Run.operator(run)
        self.assertEqual(steps[steps.index("windowed-choice"):], [
            "windowed-choice", "ctrl+comma", "windowed-sound", "down", "right", "down",
            "windowed-display", "ret", "esc", "esc", "windowed-home", "ctrl+q",
            "closed-after-restore", "ret", "fullscreen-restored",
        ])

    def test_recovery_requires_the_power_menu_after_a_stale_stopped_frame(self):
        with tempfile.TemporaryDirectory() as tmp, patch("evidence.time.sleep"):
            path = Path(tmp)
            report = {"case": "recovery", "lastCompleted": "still-stopped", "observations": []}
            run = evidence.Run(path, report, 10)
            run.proc, run.mon = Mock(), Mock()
            run.proc.poll.return_value = None
            frames = [path / name for name in ("stale.png", "power-menu.png", "confirm.png")]
            for frame in frames:
                frame.write_text(frame.name)
            run.mon.screen.side_effect = frames
            run.wait_poweroff = Mock()
            with patch("evidence.ocr", side_effect=["Console stopped", "Turning off or restarting", "Shut down now?"]):
                run.power()
            self.assertEqual([x["step"] for x in report["observations"]], ["power", "confirm-shutdown"])
            self.assertEqual((path / "power.png").read_text(), "power-menu.png")
            run.wait_poweroff.assert_called_once_with()

    def test_stopped_screen_alone_cannot_prove_recovery_shutdown(self):
        with tempfile.TemporaryDirectory() as tmp, patch("evidence.time.sleep"):
            path = Path(tmp)
            frame = path / "latest.png"
            frame.write_bytes(b"stopped")
            report = {"case": "recovery", "lastCompleted": "still-stopped", "observations": []}
            run = evidence.Run(path, report, 10)
            run.proc, run.mon = Mock(), Mock()
            run.proc.poll.return_value = None
            run.mon.screen.return_value = frame
            with patch("evidence.ocr", return_value="Console stopped"), \
                    patch("evidence.time.monotonic", side_effect=[run.begin, run.begin, run.until]):
                with self.assertRaisesRegex(ValueError, "no visible response for power"):
                    run.expect("power", "turning off or restarting")
            self.assertEqual(report["observations"], [])

    def test_unexpected_stop_still_fails_before_power_or_during_startup(self):
        with tempfile.TemporaryDirectory() as tmp, patch("evidence.time.sleep"):
            path = Path(tmp)
            frame = path / "latest.png"
            frame.write_bytes(b"stopped")
            cases = [("portable", "choice", "home"),
                     ("operator", "closed-after-restore", "fullscreen-restored"),
                     ("boot", "session-details", "power"),
                     ("recovery", "diagnosis", "power")]
            for case, previous, step in cases:
                with self.subTest(case=case, step=step), patch("evidence.ocr", return_value="Console stopped"):
                    run = evidence.Run(path, {"case": case, "lastCompleted": previous}, 10)
                    run.proc, run.mon = Mock(), Mock()
                    run.proc.poll.return_value = None
                    run.mon.screen.return_value = frame
                    with self.assertRaisesRegex(ValueError, "unexpected console failure"):
                        run.expect(step, "never reached")

    def test_only_fixed_diagnostic_categories_in_summaries(self):
        with tempfile.TemporaryDirectory() as tmp, patch("evidence.time.sleep"):
            work = Path(tmp)
            run = evidence.Run(work, {}, 20)
            (work / "latest.png").touch()
            run.mon, run.proc = Mock(), Mock()
            run.mon.screen.return_value = work / "failure-details.png"
            run.proc.poll.return_value = None
            with patch("evidence.ocr", side_effect=["Console stopped", "Console stopped", "Pause timed out details"]):
                run.failure_details()
            self.assertEqual(run.mon.screen.call_count, 2)
            self.assertEqual(run.report, {"diagnostic": "failure-details.png", "issue": "Pause timed out"})
