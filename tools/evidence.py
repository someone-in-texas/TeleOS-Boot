"""Bounded black-box tests on the visible guest display using QEMU and OCR."""
from contextlib import nullcontext
import platform
import re
import shutil
import subprocess
import time
import uuid

import controller
import console_update
import media
import vm
from inputs import LOCK, check, read, sha, write
from candidate import stage
from machine import qemu


SUITES = ("console", "direct", "panel", "operator", "restart", "devices", "controller",
          "storage", "faults", "upgrade", "library-copy", "updates", "full")
UPDATE_CASES = ("stage-console", "updated-console", "iso-console")


def ocr(path, *options, psm=11):
    # Only use this on fresh, synthetic test sessions. Never retain OCR text.
    return " ".join(subprocess.check_output(
        ["tesseract", path, "stdout", "-l", "eng", "--psm", str(psm), *options], text=True,
        stderr=subprocess.DEVNULL, timeout=30).split())


def screen_match(path, text, label):
    # A colorful background can split a pilot name or highlighted action.
    # Require a complete match in one reading of the same captured frame.
    return bool(re.search(label, text, re.I) or re.search(label, ocr(path, psm=6), re.I))


def resumable(path, text):
    return screen_match(path, text, r"\bcontinue flight\b")


def restored_pilot(path, text):
    return screen_match(path, text, r"\bivy\b.*\bresume\b")


def next_launch_pattern(running, download=None):
    # The switch button offers the opposite choice. Check both status rows
    # together so its label cannot stand in for the selected version.
    target = r"\s+iso version\b" if download is None else rf".{{0,28}}?\bbuild\s*{download}\b"
    return rf"\brunning.{{0,35}}?\bbuild\s*{running}\b.{{0,12}}\bnext start" + target


def music_level(path, text):
    row = re.search(r"\bhome music\b(.*?)\bmenu sounds\b", text, re.I)
    if not row:
        return None
    # The small slash can look like a vertical stroke. A focused slider
    # sometimes loses the denominator entirely under global thresholding.
    level = r"(?<!\d)([0-5])\s*[/1Il]\s*5(?!\d)"
    values = set(re.findall(level, row.group(1)))
    if not values:
        digits = ocr(path, "-c", "thresholding_method=1", "-c", "tessedit_char_whitelist=0123456789/")
        values = set(re.findall(level, digits))
    return int(values.pop()) if len(values) == 1 else None


class Run:
    def __init__(self, work, report, limit):
        self.work = work
        self.report = report
        self.begin = time.monotonic()
        self.until = self.begin + limit
        self.mon = None
        self.proc = None
        self.protected = {}
        self.before = {}

    def record(self, step, picture=None, **extra):
        elapsed = round(time.monotonic() - self.begin, 2)
        entry = dict(step=step, seconds=elapsed, **extra)
        if picture:
            entry["screen"] = picture.name
        self.report["observations"].append(entry)
        self.report["lastCompleted"] = step
        print(f"  {elapsed:6.1f}s  {step}", flush=True)
        write(self.work / "test.json", self.report)

    def start(self, flags, protected):
        self.protected = protected
        self.before = {key: sha(path) for key, path in protected.items()}
        self.report["before"] = self.before
        self.report["acceleration"] = flags[flags.index("-accel") + 1]
        self.report["execution"] = "virtualized" if self.report["acceleration"] == "kvm" else "emulated"
        with (self.work / "qemu.log").open("xb") as stream:
            self.proc = subprocess.Popen(flags, cwd=self.work, stdout=stream, stderr=stream)
        until = time.monotonic() + 15
        while self.proc.poll() is None and time.monotonic() < until:
            if (self.work / "qmp").exists():
                try:
                    self.mon = vm.Monitor(self.work, timeout=10)
                    break
                except (ConnectionRefusedError, FileNotFoundError):
                    pass
            time.sleep(.15)
        check(self.mon is not None, "QEMU did not start, see qemu.log")
        self.record("firmware", counters=media.counters(self.mon.call("query-blockstats"), protected))

    def keys(self, *sequence):
        for name in sequence:
            check(time.monotonic() < self.until, "overall deadline reached")
            self.mon.keys(*name.split("+"))
            time.sleep(.17)

    def expect(self, step, pattern, timeout=55, *, music=None, alternate=False):
        until = min(self.until, time.monotonic() + timeout)
        previous = None
        # Recovery deliberately leaves "Console stopped" on screen. A slow
        # guest may paint Power after the first capture. Still require the
        # actual power menu, confirmation and guest-requested shutdown.
        leaving_recovery = (step == "power" and self.report.get("case") == "recovery"
                            and self.report.get("lastCompleted") == "still-stopped")
        while time.monotonic() < until:
            check(self.proc.poll() is None, "VM exited during " + step)
            path = self.mon.screen("latest")
            identity = sha(path)
            if identity != previous:
                previous = identity
                text = ocr(path)
                observed = music_level(path, text) if music is not None else None
                if alternate and not re.search(pattern, text, re.I):
                    text = ocr(path, psm=6)
                if alternate and not re.search(pattern, text, re.I):
                    # Layered confirmation sheets have different foreground
                    # and background contrasts. Retry the same captured frame
                    # with Tesseract 5's local adaptive Otsu threshold.
                    text = ocr(path, "-c", "thresholding_method=1", psm=6)
                if re.search(pattern, text, re.I) and observed == music:
                    saved = path.rename(self.work / (step + ".png"))
                    extra = {"musicLevel": observed} if observed is not None else {}
                    if re.search(r"\bsave not confirmed\b|\bcheck save data before continuing\b", text, re.I):
                        self.report.setdefault("saveWarnings", []).append(step)
                        print("  Save not confirmed on", step, flush=True)
                    self.record(step, saved, **extra)
                    return text
                if (not leaving_recovery and not step.startswith("opening-") and step != "diagnosis"
                        and re.search("Console stopped", text, re.I)):
                    raise ValueError("unexpected console failure during " + step)
            time.sleep(.65)
        raise ValueError("no visible response for " + step)

    def power(self, *, immediate=False, cancel=False):
        if not immediate:
            self.keys("up")
        self.keys("ret")
        self.expect("power", r"turning off or restarting|keep the test volume connected")
        self.keys("down", "ret")
        self.expect("confirm-shutdown", r"shut down now|this session will end|finish writing")
        if cancel:
            self.keys("esc")
            self.expect("shutdown-canceled", r"turning off or restarting|keep the test volume connected")
            self.keys("down", "ret")
            self.expect("confirm-again", r"shut down now|this session will end|finish writing")
        self.keys("down", "ret")
        self.wait_poweroff()

    def wait_poweroff(self):
        until = min(self.until, time.monotonic() + 75)
        while time.monotonic() < until and self.mon.call("query-status")["running"]:
            time.sleep(.5)
        shutdown = any(event["event"] == "SHUTDOWN" and event.get("data", {}).get("guest") and
                       event["data"].get("reason") == "guest-shutdown" for event in self.mon.events)
        check(shutdown, "no guest-requested shutdown")
        self.record("poweroff", guest=True)

    def failure_details(self):
        # Keep the failing screen intact. Only navigate from Boot recovery.
        last = self.work / "latest.png"
        if not self.mon or not last.exists() or self.proc.poll() is not None:
            return
        if re.search("console stopped", ocr(last), re.I):
            self.keys("up", "up", "ret")
            # A diagnostic is advisory. Keep the failure and its original
            # frame even if the details panel never arrives.
            for _ in range(5):
                time.sleep(1)
                diagnostic = self.mon.screen("failure-details")
                self.report["diagnostic"] = diagnostic.name
                text = ocr(diagnostic).lower()
                for label in ("Pause timed out", "Library access denied", "Console error",
                              "Startup failed", "Window unavailable"):
                    if label.lower() in text:
                        self.report["issue"] = label
                        return
                if "console stopped" not in text:
                    break

    def restart(self):
        self.expect("welcome", "ready to play|play offline with", 280)
        self.keys("up", "ret")
        self.expect("power-before-restart", "turning off or restarting")
        self.keys("up", "ret")
        self.expect("confirm-restart", "restart now")
        after = len(self.mon.events)
        self.keys("down", "ret")
        self.expect("welcome-again", "ready to play|play offline with", 300)
        self.keys("esc")
        check(any(e["event"] == "RESET" and e.get("data", {}).get("guest")
                  for e in self.mon.events[after:]), "no guest-requested restart")
        self.record("restarted", guest=True)
        self.power()

    def details(self, mode, devices=False):
        self.keys("up", "up", "ret")
        text = self.expect("session-details", r"session details|other disk mounts")
        for pattern in (r"player\s+1000", mode, r"other disk mounts\s+[0o]", r"swap devices\s+[0o]",
                        r"full\s*screen", "focused", "Gamepads" if devices else "Keyboard"):
            check(re.search(pattern, text, re.I), "unconfirmed session detail " + pattern)
        self.record("storage-and-focus", otherMounts=0, swapDevices=0,
                    fullscreen=True, focused=True, input="gamepads" if devices else "keyboard")
        self.keys("esc")
        self.expect("back-after-details", "back at boot")

    def home(self, *, allow=False, portable=False):
        if portable or allow:
            self.expect("choice", "portable teleos|selected test volume" if portable else
                        "ready to play|play offline with", 300)
            if allow:
                self.keys("down", "ret")
                self.expect("permission", "allow gamepads|request rumble")
                self.keys("down", "ret")
            else:
                self.keys("ret")
        self.expect("home", r"comet\s*r[auo]n.*add game.*windowed", 300)
        self.keys("right")
        self.expect("focus-moved", r"add game.*add game")
        self.keys("left")
        self.expect("focus-returned", r"comet\s*r[auo]n.*add game.*windowed")

    def close_game(self):
        # Allow the resume transition to finish before closing through the
        # ordinary confirmation on Home.
        time.sleep(4)
        self.keys("ctrl+shift+w")
        self.expect("closing-game", "close comet run|unsaved progress")
        self.keys("down", "ret")
        self.expect("game-closed", r"comet r[auo]n.*add game.*windowed.*\bplay\b", 65)

    def quit_app(self, suspended):
        if suspended:
            self.close_game()
        self.keys("ctrl+q")
        self.expect("console-closed", "back at boot", 90)

    def pilot(self, *, existing=False, empty=False):
        self.keys("ret")
        self.expect("starter", "campaign.*(endless|quick race)|daily run.*quick race", 90)
        self.keys("ret")
        text = self.expect("slots", r"pilot files|new pilot|manage files")
        if existing:
            check(restored_pilot(self.work / "slots.png", text),
                  "could not confirm the pilot name and Resume on the saved slot screen")
        self.keys("ret")
        if not existing:
            self.expect("new-pilot", r"enter your name|pilot name")
            if empty:
                self.keys("esc")
                self.expect("still-empty", r"pilot files|new pilot")
                self.keys("ctrl+ret")
                self.expect("cold-home", "resume|close game")
                return
            self.keys("i", "v", "x", "backspace", "y")
            self.expect("edited", r"\bivy\b")
            self.keys("ret")
        text = self.expect("course", r"course 0[1Il]|hangar.*guide|follow the gold line|rings to clear")
        if existing:
            check(resumable(self.work / "course.png", text), "no resumable flight")

    def flight(self, *, direct=False):
        self.keys("ret")
        # The course instructions also mention Boost. Require the flight HUD.
        hud = r"boost\s*(?:[rm]eady|[0-3][:.]\d)|[0-9o]\s*chain.{0,16}boost"
        self.expect("render", hud, 90)
        self.keys("right", "spc")
        self.expect("boost", r"boost\s*[0-3][:.]?\s*[0-9]", 45)
        paused = r"save & leave|rings to clear.*audio"
        if direct:
            # Wait for a complete visible boost cycle before using Home on
            # a live flight. The scene can take a long time under TCG.
            self.expect("boost-recharged", r"boost\s*[rm]eady", 160)
        else:
            time.sleep(3)
            self.keys("esc")
            self.expect("paused-before-home", paused, 60)
            time.sleep(2)
        self.keys("ctrl+ret")
        self.expect("suspended", "comet r[auo]n.*(resume|close game)", 50)
        time.sleep(4)
        self.keys("ret")
        if not direct:
            self.expect("resumed-pause", paused, 60)
            self.keys("ret")
        self.expect("resumed", hud, 60)
        self.save_and_leave()

    def save_and_leave(self):
        time.sleep(4)
        self.keys("esc")
        self.expect("paused", "save & leave|rings to clear.*audio", 60)
        self.keys("down", "ret")
        text = self.expect("saved", "continue flight.*hangar|follow the gold line", 60)
        check(resumable(self.work / "saved.png", text), "no resumable flight after save")
        # Give the game time to settle after the save screen transition.
        time.sleep(5)
        self.keys("ctrl+ret")
        self.expect("returned", "comet r[auo]n.*(resume|close game)", 50)

    def finish(self):
        stats = None
        try:
            if self.mon:
                if self.mon.call("query-status")["running"]:
                    self.mon.call("stop")
                stats = media.counters(self.mon.call("query-blockstats"), self.protected)
                self.mon.call("quit")
        finally:
            if self.mon:
                self.mon.close()
            if self.proc and self.proc.poll() is None:
                try:
                    self.proc.wait(12)
                except subprocess.TimeoutExpired:
                    self.proc.terminate()
                    self.proc.wait(12)
            if stats is not None:
                result = media.comparison(self.protected, self.before, stats)
                self.report["disks"] = result
                check(all(entry["passed"] for entry in result.values()), "write to a protected test disk")

    def storage(self, restored=False, interrupt=False):
        self.keys("ctrl+comma")
        sound = r"Home music.*menu sounds"
        self.expect("sound-setting", sound)
        if self.report.get("legacyDisplay"):
            # The older supervisor forced fullscreen even if its stored
            # preference was Off. Save On explicitly for the upgrade fixture.
            self.keys("down", "right", "down")
            self.expect("legacy-display", "start in full screen", alternate=True)
            self.keys("ret", "esc", "up")
            self.expect("legacy-sound", sound)
        self.keys("ret")
        if interrupt:
            before = self.written()
            self.keys("right")
            stop = time.monotonic() + 15
            while self.written() <= before and time.monotonic() < stop:
                time.sleep(.02)
            self.mon.call("stop")
            delta = self.written() - before
            check(delta > 0, "no activity before interruption")
            self.record("power-loss", self.mon.screen("power-loss"), newWriteBytes=delta)
            return
        if not restored:
            self.expect("music-before", sound, music=2)
            self.keys("right")
        self.expect("music-restored" if restored else "music-changed", sound, music=3)
        self.keys("esc", "esc")
        self.expect("out-of-settings", r"comet run.*add game.*windowed", 60)

    def written(self):
        stats = self.mon.call("query-blockstats")
        return next(row["stats"]["wr_bytes"] for row in stats if row["device"] == "portable0")

    def refuse(self, case):
        self.expect("refused", REASONS[case], 300)
        if case != "interrupted":
            self.power(immediate=True)
            return
        self.keys("down", "ret")
        self.expect("temporary-choice", "progress clears when you turn off")
        self.keys("ret")
        self.home()
        self.pilot(empty=True)
        self.quit_app(True)
        self.details("Temporary")
        self.power()

    def recovery(self):
        self.expect("selected", "portable teleos|selected test volume", 280)
        for index in ("denied", "retry"):
            self.keys("ret")
            self.expect("opening-" + index, "opening teleos|starting with keyboard")
            self.expect(index, "console stopped", 200)
        self.keys("up", "up", "ret")
        self.expect("diagnosis", r"library access denied|startup failed.*exit", 30)
        self.keys("esc")
        self.expect("still-stopped", "console stopped")
        self.power()

    def flow(self, case):
        if case == "operator":
            self.operator()
            return
        if case in UPDATE_CASES:
            self.console_update(case)
            return
        if case in REASONS:
            self.refuse(case)
            return
        if case == "recovery":
            self.recovery()
            return
        if case == "panel":
            self.panel()
            return
        if case == "restart":
            self.restart()
            return
        pads = case == "devices"
        mounted = case in ("portable", "restore", "interrupt")
        self.home(allow=pads, portable=mounted)
        if mounted:
            self.storage(case == "restore", case == "interrupt")
            if case == "interrupt":
                return
        if case in ("flight", "direct", "try", "devices", "portable", "restore"):
            self.pilot(existing=case == "restore")
            self.flight(direct=case == "direct")
        if case == "empty":
            self.pilot(empty=True)
        self.quit_app(case != "boot")
        self.details("Portable" if mounted else "Temporary", devices=pads)
        self.power(cancel=case in ("flight", "try"))

    def system(self):
        self.keys("ctrl+comma")
        self.expect("sound-page", "home music.*menu sounds")
        self.keys(*(["down"] * 8), "right")
        self.expect("system-page", "system settings.*(wi.fi|bluetooth|about teleos)", alternate=True)
        self.keys("ret")
        self.expect("boot-panel", controller.DEVICE_MENU, 90, alternate=True)

    def back_to_home(self):
        self.keys("esc")
        self.expect("system-return", r"game runtime|about teleos universal", alternate=True)
        time.sleep(1)
        self.keys("esc", "esc")
        self.expect("settings-closed", r"comet r[auo]n.*add game.*windowed")

    def operator(self):
        self.home()
        self.system()
        self.keys("ret")
        self.expect("network-in-console", "no wi.fi adapter|no wired connection")
        self.keys("esc", "down", "ret")
        self.expect("bluetooth-in-console", "bluetooth.*(unavailable|off|adapter)")
        self.keys("esc", *["down"] * 4, "ret")
        self.expect("updates-in-console", r"iso console.*running.*(update|session)", alternate=True)
        self.keys("esc")
        self.back_to_home()
        self.keys("ctrl+comma", *["up"] * 7, "right", "down")
        self.expect("fullscreen-default", "start in full screen", alternate=True)
        self.keys("ret", "esc", "esc", "ctrl+q")
        self.expect("closed-window-choice", "back at boot", 90)
        self.keys("ret")
        self.expect("windowed-choice", r"comet r[auo]n.*add game.*full\s*screen", 240)
        # The window manager can draw Home before it accepts shortcuts.
        # Observe both Settings pages before changing the saved choice.
        self.keys("ctrl+comma")
        self.expect("windowed-sound", "home music.*menu sounds", alternate=True)
        self.keys("down", "right", "down")
        self.expect("windowed-display", "start in full screen", alternate=True)
        self.keys("ret", "esc", "esc")
        self.expect("windowed-home", r"comet r[auo]n.*add game.*full\s*screen", alternate=True)
        self.keys("ctrl+q")
        self.expect("closed-after-restore", "back at boot", 90)
        self.keys("ret")
        self.expect("fullscreen-restored", r"comet r[auo]n.*add game.*windowed", 240)
        self.quit_app(False)
        self.details("Temporary")
        self.power()

    def console_update(self, case):
        builds = self.report["consoleUpdate"]
        self.home(portable=True)
        self.storage(restored=case != "stage-console")
        self.pilot(existing=case != "stage-console")
        self.flight()
        self.close_game()
        # Sound was the last selected settings category.
        self.system()
        self.keys(*["down"] * 4, "ret")
        running = builds["update"] if case == "updated-console" else builds["iso"]
        self.expect("running-build", rf"running.{{0,35}}?build\s*{running}\b", alternate=True)
        if case != "iso-console":
            if case == "stage-console":
                action = (["down"] if builds["online"] else []) + ["ret"]
                prompt = rf"install teleos.*build\s*{builds['update']}\b.*verified"
            else:
                action, prompt = ["ret"], rf"use iso version.*build\s*{builds['iso']}\b"
            self.keys(*action)
            self.expect("review-version", prompt, alternate=True)
            self.keys("ret")
            self.expect("cancel-by-default", "iso console.*running", alternate=True)
            self.keys(*action)
            self.expect("recheck-version", prompt, alternate=True)
            self.keys("down", "ret")
            self.expect("next-launch", "ready for next launch", alternate=True)
            self.keys("ret")
            download = builds["update"] if case == "stage-console" else None
            self.expect("next-choice", next_launch_pattern(running, download), alternate=True)
        self.keys("esc")
        self.back_to_home()
        self.quit_app(False)
        self.details("Portable")
        self.power()

    def panel(self):
        self.expect("welcome", "ready to play|play offline with", 280)
        self.keys("esc", "down", "ret")
        self.expect("consent", "allow gamepads|request rumble")
        self.keys("esc")
        self.expect("permission-canceled", "ready to play")
        self.keys("down", "down", "ret")
        self.expect("settings", "system settings")
        self.keys("ret")
        self.expect("adapter-absent", "no wired connection.*adapter found")
        self.keys("esc", "down", "ret")
        self.expect("bluetooth-absent", "bluetooth is unavailable")
        self.keys("esc", "down", "down", "ret")
        self.expect("display", "choose a display")
        self.keys("ret")
        self.expect("original", "1280x720")
        self.keys("ret")
        self.expect("preview", r"1920x1080.*returning to 1280x720")
        self.expect("reverted", "choose a display", 45)
        self.keys("ret")
        self.expect("original-restored", "1280x720")
        self.keys("esc", "esc")
        self.sound("input-present", r"hd audio.*input available")
        self.keys("ret")
        self.expect("muted", r"muted.*input available")
        self.keys("ret", "down", "ret")
        self.expect("audible", r"\d+\s*%.*sound on")
        self.keys("esc")
        self.mon.call("device_add", driver="usb-audio", id="external", bus="xhci.0", audiodev="silent")
        # Explicitly select the new output. Respect an existing default.
        time.sleep(5)
        self.sound("card-attached", "input available")
        self.keys("down", "down", "down", "ret")
        self.expect("output-list", "choose an output for this session")
        self.keys("down", "ret")
        self.expect("usb-headset", "usb audio.*input available")
        self.keys("esc")
        self.mon.call("device_del", id="external")
        self.sound("output-fallback", r"hd audio.*input available", retry=True)
        self.keys("esc")
        self.mon.call("device_del", id="sim")
        self.sound("input-absent", "no audio input", retry=True)
        self.keys("esc", "esc")
        self.expect("return-to-launch", "ready to play")
        # Returning from radios closes the session's private bus. Exercise
        # launch as well as power after using those setup pages.
        self.keys("ret")
        self.expect("opening-after-setup", r"opening teleos|starting with keyboard|comet\s*r[auo]n.*add game", 8)
        self.home()
        self.quit_app(False)
        self.details("Temporary")
        self.power(cancel=True)

    def sound(self, step, pattern, retry=False):
        # Re-enter the panel to refresh the view after simulated hotplug.
        for attempt in range(6 if retry else 1):
            if retry:
                time.sleep(1.5)
            self.keys("down", "down", "down", "ret")
            time.sleep(.65)
            path = self.mon.screen("latest")
            if re.search(pattern, ocr(path), re.I):
                self.record(step, path.rename(self.work / (step + ".png")))
                return
            if not retry or attempt == 5:
                self.expect(step, pattern)
                return
            self.keys("esc")
            self.expect(f"{step}-refresh-{attempt}", "system settings")


REASONS = {"missing": "selected volume is missing", "duplicate": "identity is ambiguous",
           "damage": "could not be verified|identity does not match", "readonly": "volume is read.only",
           "full": "too little free space", "newer": "needs a different preview",
           "unsafe": "layout is not recognized", "foreign": "identity does not match",
           "interrupted": "session did not close cleanly", "downgrade": "needs a different preview",
           "uncopied": "use build 6 or upgrade a copy"}
SCENARIOS = {"boot", "flight", "direct", "devices", "panel", "operator", "restart", "controller", *UPDATE_CASES,
             "portable", "restore", "try", "empty", "recovery", "interrupt", *REASONS}


def test(folder, case="boot", volume=None, usb=False, timeout=900, *, work=None, update=None):
    check(case in SCENARIOS, "unknown test")
    check(shutil.which("tesseract"), "install Tesseract with English data to read the guest screen")
    digest = vm.verify_iso(folder)
    work = work or stage("check-" + case)
    report = {"case": case, "result": "untested", "observations": [],
              "host": platform.system() + " " + platform.machine(), "guest": "Debian amd64 UEFI",
              "image": digest, "bootRevision": read(folder / "manifest.json")["bootRevision"],
              "media": "usb" if usb else "optical", "network": "none",
              "qemu": subprocess.check_output([*qemu(), "--version"], text=True).splitlines()[0]}
    print("Checking", case, digest, work, flush=True)
    if case in UPDATE_CASES:
        check(update, "expected two reviewed console builds")
        report["consoleUpdate"] = update
    if case == "portable":
        # Earlier previews started windowed. Keep this fixture independent of the disk format.
        report["legacyDisplay"] = read(folder / "manifest.json")["upstream"]["universalBuild"] < 99
    runner = Run(work, report, timeout)
    try:
        if case == "controller":
            report.update(guest="separate Debian amd64 controller simulation", media="test-only RAM",
                          simulated="Linux uinput", usesISO=False)
            check(not volume and not usb, "controller fixture does not use test disks")
            controller.simulate(runner, folder)
            check(vm.verify_iso(folder) == digest, "reference image changed during simulation")
            report["result"] = "passed"
            return {"case": case, "result": "passed", "sha256": digest, "evidence": str(work)}
        with media.locked(volume) if volume else nullcontext(None) as disks:
            flags = vm.args(folder, work, usb=usb)
            if case == "restart":
                flags.remove("-no-reboot")
            if case == "panel":
                flags += ["-audiodev", "none,id=silent", "-device", "pcie-root-port,id=hotpcie,chassis=1,slot=1",
                          "-device", "ich9-intel-hda,id=sim,bus=hotpcie", "-device", "hda-micro,id=mic,bus=sim.0,audiodev=silent"]
            protected = {}
            fault = case if case in media.FAULTS else None
            portable = case in REASONS or case in ("portable", "restore", "interrupt", "recovery", *UPDATE_CASES)
            if disks:
                drives, protected = media.attach(*disks, work, portable, fault, recovery=case == "recovery")
                if case in ("interrupted", "downgrade", "uncopied"):
                    protected["portable0"] = media.disk(disks[0], "data")
                if case in ("portable", "restore", "interrupt", *UPDATE_CASES):
                    report["dataBefore"] = sha(media.disk(disks[0], "data"))
                flags.extend(drives)
            check(disks or not portable, "select a synthetic volume")
            try:
                runner.start(flags, protected)
                runner.flow(case)
            except Exception:
                try:
                    runner.failure_details()
                except (ValueError, OSError, subprocess.SubprocessError):
                    pass
                raise
            finally:
                runner.finish()
                if "dataBefore" in report:
                    report["dataAfter"] = sha(media.disk(disks[0], "data"))
                    check(report["dataAfter"] != report["dataBefore"], "portable disk unchanged")
        check(sha(folder / vm.ISO) == digest, "image changed during check")
        report["result"] = "passed"
    except Exception as error:
        report["result"] = "failed"
        report["failure"] = str(error)
        raise
    finally:
        write(work / "test.json", report)
    return {"case": case, "result": report["result"], "sha256": digest, "evidence": str(work),
            "saveWarnings": report.get("saveWarnings", [])}


def baseline(folder, previous):
    current = read(folder / "manifest.json")
    vm.verify_iso(previous)
    old = read(previous / "manifest.json")
    compatible = [current["upstream"]]
    library = current.get("libraryBaseline")
    if library:
        compatible.append(dict(current["upstream"], universal=library["universal"],
                               universalBuild=library["universalBuild"]))
        # Older images stored the library version directly in the upstream pin.
        legacy = old.get("libraryBaseline", old["upstream"])
        check(all(legacy.get(key) == library[key] for key in ("universal", "universalBuild")),
              "previous image uses a different library baseline")
    check(0 < old["build"] < current["build"] and
          old["upstream"] in compatible and old["version"] == current["version"],
          "upgrade test requires an earlier Boot build with matching library and Platform pins")
    return old["build"]


def copy_baseline(current, previous, lock):
    # This one-way compatibility test is separate from same-format upgrades.
    vm.verify_iso(previous)
    old = read(previous / "manifest.json")
    check(old["bootRevision"] == "53ed46262516e5343692666df0d6fea61b645753" and
          old["version"] == "3.0.2" and old["build"] == 6 and
          old["upstream"]["universal"] == "d821cb12b5f4bb13f0a7a587eaf3234e30bbde24" and
          old["upstream"]["universalBuild"] == 99 and
          old["libraryBaseline"] == {"universalBuild": 98,
                                     "universal": "e75cb0478c695eb25700dbf858decf135e8e0505"},
          "use the released 3.0.2 build 6 image")
    check(current["version"] == "3.0.3" and current["build"] == 7 and
          current["upstream"]["universal"] == lock["universal"] and
          current["upstream"]["universalBuild"] == 101 and
          current["libraryBaseline"] == lock["libraryBaseline"] and
          current["libraryBaseline"]["universalBuild"] == 100,
          "use the reviewed 3.0.3 build 7 image")
    return old["build"]


def suite(folder, name, previous=None, *, update=None):
    """Create all media here. Never accept an operator's volume for destructive tests."""
    check(name in SUITES, "unknown suite")
    copying = name == "library-copy"
    check(name not in ("upgrade", "library-copy") or previous, "give --previous FOLDER for this test")
    check(not previous or name in ("upgrade", "full", "library-copy"),
          "--previous is for upgrade, library-copy or full")
    check(name != "updates" or update, "give --update FILE to test a signed console update")
    check(not update or name in ("updates", "full"), "--update is for updates or full")
    digest = vm.verify_iso(folder)
    selected = read(folder / "manifest.json")
    storage = name in ("full", "storage", "faults", "upgrade", "updates", "library-copy")
    if storage:
        lock = read(LOCK)
        check((selected["build"], selected["upstream"]["universalBuild"]) ==
              (lock["build"], lock["universalBuild"]), "use the current build for storage checks")
    if name in ("panel", "devices", "controller", "full"):
        check(selected["variant"] == "devices", "this suite needs the device-enabled image")
    first = None
    if previous:
        first = copy_baseline(selected, previous, lock) if copying else baseline(folder, previous)
    check(shutil.which("tesseract"), "install Tesseract with English data")
    group = stage("suite-" + name)
    report = group / "suite.json"
    summary = dict(suite=name, image=digest, results=[], result="untested")
    if update:
        summary["consoleUpdate"] = console_update.verify_file(folder, update)
    print("Suite report", report, flush=True)
    write(report, summary)

    def run(case, disk=None, usb=False, source=folder):
        work = stage("check-" + case)
        item = dict(case=case, result="untested", run=work.name)
        if case == "controller":
            item.update(usesISO=False, simulated="Linux uinput in a separate RAM guest")
        summary["results"].append(item)
        write(report, summary)
        try:
            result = test(source, case, disk, usb, work=work, update=summary.get("consoleUpdate"))
            item.update(result="passed", image=result["sha256"])
            if result.get("saveWarnings"):
                item["saveWarnings"] = result["saveWarnings"]
            return True
        except Exception as error:
            item.update(result="failed", failure=str(error))
            print("Failed", case, error, flush=True)
            return False
        finally:
            write(report, summary)

    def blocked(case, prerequisite):
        summary["results"].append(dict(case=case, result="blocked", prerequisite=prerequisite))

    try:
        if name in ("console", "full"):
            run("flight")
            run("boot", usb=True)
        if name in ("direct", "full"):
            run("direct")
        if name in ("restart", "full"):
            run("restart")
        if name in ("devices", "full"):
            run("devices", usb=True)
        if name in ("controller", "full"):
            run("controller")
        if name in ("panel", "full"):
            run("panel")
        if name in ("operator", "full"):
            run("operator")
        if storage:
            disk = "test-" + uuid.uuid4().hex[:12]
            faults = name in ("faults", "full")
            if name not in ("upgrade", "updates", "library-copy"):
                media.create(disk, fixtures=faults)
                summary["volume"] = disk
            if update:
                volume = disk + "-console"
                media.create(volume, update=update)
                summary["updateVolume"] = volume
                success = True
                for index, case in enumerate(UPDATE_CASES):
                    if success:
                        success = run(case, volume, usb=index == 1)
                    else:
                        blocked(case, UPDATE_CASES[index - 1])
            elif name == "full":
                summary["consoleUpdates"] = "untested without --update"
            if name in ("storage", "full"):
                run("try", disk)
                run("empty", disk, usb=True)
                if run("portable", disk):
                    media.snapshot(disk, disk + "-good")
                    run("restore", disk, usb=True)
                    media.snapshot(disk + "-good", disk + "-loss")
                    if run("interrupt", disk + "-loss"):
                        run("interrupted", disk + "-loss")
                    else:
                        blocked("interrupted", "interrupt")
                else:
                    for case in ("restore", "interrupt", "interrupted"):
                        blocked(case, "portable")
            if faults:
                run("recovery", disk)
                for case in media.FAULTS:
                    run(case, disk)
            if previous:
                old, new = disk + "-old", disk + "-upgrade"
                summary["upgradeBaseline"] = old
                media.create(old, baseline=first, build_six_fixture=copying)
                if run("portable", old, source=previous) and (not copying or run("uncopied", old)):
                    if copying:
                        with media.locked(old) as (path, _):
                            summary["beforeCopy"] = sha(media.disk(path, "data"))
                        media.snapshot(old, new, from_six=True)
                    else:
                        media.snapshot(old, new)
                    if run("restore", new, usb=True):
                        if copying:
                            run("restore", new)
                        run("downgrade", new, source=previous)
                        if copying:
                            with media.locked(old) as (path, _):
                                summary["afterCopy"] = sha(media.disk(path, "data"))
                            check(summary["beforeCopy"] == summary["afterCopy"], "original disk changed")
                    else:
                        blocked("downgrade", "restore")
                else:
                    blocked("upgrade", "portable")
            elif name == "full":
                summary["upgrade"] = "untested without --previous"
        summary["result"] = ("passed" if all(r["result"] == "passed" for r in summary["results"])
                             else "failed")
    except Exception as error:
        summary.update(result="failed", failure=str(error))
        raise
    finally:
        write(report, summary)
    check(summary["result"] == "passed", "see " + str(report))
    return {"result": "passed", "report": str(report), "image": digest}
