"""Supervise the console without injecting code, shortcuts or privileged IPC."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from devices import restore, topology
from updates import Store, ERRORS

APP = Path("/opt/teleos")
HOME = Path("/home/player")
STATUS = Path(os.environ.get("XDG_RUNTIME_DIR", "/run/user/1000")) / "teleos-window"
PLAYER, DEVICES, HALT, RESTART = 10, 11, 12, 13


def run(*args):
    try:
        return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=3)
    except (subprocess.SubprocessError, OSError):
        return ""


def find_window(pid):
    for row in run("wmctrl", "-lp").splitlines():
        parts = row.split(None, 4)
        if len(parts) == 5 and parts[2] == str(pid) and parts[4] == "TeleOS Universal":
            return parts[0]
    return None


def active(window):
    return run("xdotool", "getactivewindow").strip() == str(int(window, 16))


def dismiss(panel):
    if panel.poll() is None:
        panel.terminate()
        try:
            panel.wait(timeout=3)
        except subprocess.TimeoutExpired:
            panel.kill()
            panel.wait()


class Outcome:
    """Observe fixed failure categories without saving application messages."""

    def __init__(self):
        self.reason = ""
        self.failed = threading.Event()

    def observe(self, pipe):
        with pipe:
            for line in iter(lambda: pipe.readline(4096), b""):
                if b"Uncaught Exception:" in line or b"A JavaScript error occurred in the main process" in line:
                    self.reason = "startup"
                    self.failed.set()
                if line.startswith(b"Console failed:"):
                    self.reason = "suspend" if b"Suspend reply timed out" in line else "console"
                    self.failed.set()
                if self.failed.is_set() and b"EACCES" in line:
                    self.reason = "access"

    def save(self, state, result):
        # Store only a numeric return code and a known category in RAM.
        state["exit"] = result
        state["issue"] = self.reason
        STATUS.write_text(json.dumps(state))


def operator(page):
    # A one-byte, one-way choice. Keep the already drawn opening screen on
    # display until the real console appears. No IPC is inherited by the app.
    reader, writer = os.pipe()
    try:
        with os.fdopen(reader, "rb") as channel:
            panel = subprocess.Popen([sys.executable, "-I", "-B", HERE / "panel.py",
                                      page, str(writer)], pass_fds=(writer,))
            os.close(writer)
            writer = -1
            return panel, int.from_bytes(channel.read(1), "big")
    finally:
        if writer >= 0:
            os.close(writer)


def player_command(app, devices):
    command = [str(app / "TeleOS-Universal"), "--managed-installs"]
    if devices:
        command.append("--gamepads")
    return command


def play(app, devices, panel, *, trial=None, ready=None, fallback=False):
    library = HOME / "Library"
    temp = Path(os.environ["XDG_RUNTIME_DIR"]) / "teleos-tmp"
    temp.mkdir(mode=0o700, exist_ok=True)
    env = dict(os.environ, TELEOS_OFFLINE="1", TELEOS_BOOT_SESSION="1", XDG_CONFIG_HOME=str(library / "config"),
               XDG_DATA_HOME=str(library / "data"), TMPDIR=str(temp))
    command = player_command(app, devices)
    STATUS.unlink(missing_ok=True)
    try:
        proc = subprocess.Popen(command, cwd=app, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except OSError:
        return None
    outcome = Outcome()
    reader = threading.Thread(target=outcome.observe, args=(proc.stderr,), daemon=True)
    reader.start()
    state = dict(fullscreen=False, focused=False, devices=devices, opened=False, fallback=fallback)
    if trial:
        state.update(version=trial.version, build=trial.build)
    deadline = time.monotonic() + 150
    window = None
    # Let the console apply its own launch preference. Never synthesize
    # a display shortcut that could override a saved choice or race Home.
    while proc.poll() is None and time.monotonic() < deadline and not outcome.failed.is_set():
        window = find_window(proc.pid)
        if window:
            run("wmctrl", "-ia", window)
            if active(window):
                break
        time.sleep(.4)
    dismiss(panel)
    if not window or not active(window):
        if proc.poll() is None:
            if not outcome.reason:
                outcome.reason = "window"
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        reader.join(timeout=1)
        outcome.save(state, proc.returncode)
        return None
    for _ in range(20):
        time.sleep(.25)
        props = run("xprop", "-id", window, "_NET_WM_STATE")
        if "_NET_WM_STATE_FULLSCREEN" in props and active(window):
            break
    state.update(fullscreen="_NET_WM_STATE_FULLSCREEN" in props, focused=active(window), opened=True)
    STATUS.write_text(json.dumps(state))
    screens = topology()
    while proc.poll() is None:
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            if ready and not outcome.failed.is_set() and find_window(proc.pid) == window:
                ready()
                ready = None
            current = topology()
            if screens != current:
                screens = current
                restore()
            if "_NET_WM_STATE_HIDDEN" in run("xprop", "-id", window, "_NET_WM_STATE"):
                run("wmctrl", "-ia", window)
    reader.join(timeout=1)
    outcome.save(state, proc.wait())
    success = proc.returncode == 0 and not outcome.failed.is_set()
    # A deliberate early quit must never reopen the console behind the player.
    return None if ready and not success else success


def launch(devices, panel):
    fallback = False
    try:
        store = Store.session(APP, HOME)
        selected = store.current()
    except ERRORS:
        selected, fallback = None, True
    if selected and selected.choice in ("pending", "active"):
        fallback = True
        try:
            scratch = tempfile.TemporaryDirectory(prefix=".teleos-console-", dir=HOME)
        except OSError:
            # A RAM allocation failure must not strand the player in recovery.
            return play(APP, devices, panel, fallback=True)
        with scratch as tmp:
            try:
                trial, tree = store.begin(selected, Path(tmp))
            except ERRORS:
                pass
            else:
                confirmed = None

                def ready():
                    nonlocal confirmed
                    try:
                        confirmed = store.choose(trial, "active")
                    except ERRORS:
                        pass  # Keep a newer user choice or the ISO fallback.

                result = play(tree, devices, panel, trial=trial, ready=ready)
                if result is not None:
                    if not result and confirmed:
                        try:
                            store.choose(confirmed, "iso")
                        except ERRORS:
                            pass
                    return result
    # A failed trial gets one attempt at the known ISO, with unchanged consent.
    return play(APP, devices, panel, fallback=fallback or bool(selected and selected.choice == "starting"))


def main():
    if os.getuid() == 0:
        raise SystemExit("A player session is required")
    restore(initial=True)
    page = "welcome"
    while True:
        panel, choice = operator(page)
        if choice in (PLAYER, DEVICES):
            page = "recovery"
            try:
                if launch(choice == DEVICES, panel):
                    page = "return"
            except OSError:
                pass
            finally:
                dismiss(panel)
        elif choice in (HALT, RESTART):
            dismiss(panel)
            os.sync()
            action = "poweroff" if choice == HALT else "reboot"
            result = subprocess.run(["systemctl", "--no-ask-password", action])
            if result.returncode == 0:
                return
            page = "denied"
        else:
            # A failed panel must not cause a launch loop or grant admin access.
            dismiss(panel)
            raise SystemExit(1)


if __name__ == "__main__":
    main()
