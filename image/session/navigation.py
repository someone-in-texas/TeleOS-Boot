"""Panel-only controls. No keyboard monitor and no raw input during play."""
import os
from pathlib import Path
import stat
import time

# Linux input-event codes. Ignore axes other than the D-pad, all repeats,
# and platform-specific Home and Menu buttons.
KEYS = {544: "Up", 545: "Down", 546: "Left", 547: "Right"}
HAT = {(16, -1): "Left", (16, 1): "Right", (17, -1): "Up", (17, 1): "Down"}


class Edges:
    def __init__(self, vendor, held=()):
        self.held = dict(held)
        self.armed = not self.held
        select, back = (305, 304) if vendor == 0x057E else (304, 305)
        self.buttons = {**KEYS, select: "Return", back: "Escape"}

    def change(self, kind, code, value):
        if value == 2 or (kind == 1 and code not in self.buttons):
            return None
        if kind not in (1, 3) or (kind == 3 and code not in (16, 17)):
            return None
        before = set(self.held.values())
        self.held.pop((kind, code), None)
        action = self.buttons.get(code) if kind == 1 and value else HAT.get((code, value))
        if action:
            self.held[(kind, code)] = action
        if not self.armed:
            self.armed = not self.held
            return None
        return action if action not in before else None


def eligible(tags):
    entries = set(tags.splitlines())
    return "E:ID_INPUT_JOYSTICK=1" in entries and entries.isdisjoint(
        {"E:ID_INPUT_KEYBOARD=1", "E:ID_INPUT_MOUSE=1", "E:ID_INPUT_TOUCHSCREEN=1"})


class Pads:
    def __init__(self, dispatch, lost):
        self.dispatch = dispatch
        self.lost = lost
        self.devices = {}
        self.rescan = 0
        self.last = 0
        self.closed = False

    def attach(self, path):
        from evdev import InputDevice
        meta = path.lstat()
        if not stat.S_ISCHR(meta.st_mode):
            return
        tags = Path("/run/udev/data") / f"c{os.major(meta.st_rdev)}:{os.minor(meta.st_rdev)}"
        if not eligible(tags.read_text()):
            return
        device = InputDevice(str(path))
        try:
            if os.fstat(device.fd).st_rdev != meta.st_rdev:
                return
            edges = Edges(device.info.vendor)
            for code in device.active_keys():
                edges.change(1, code, 1)
            for code, info in device.capabilities().get(3, []):
                edges.change(3, code, info.value)
            edges.armed = not edges.held
            self.devices[path] = (device, edges)
        finally:
            if path not in self.devices:
                device.close()

    def poll(self):
        if self.closed:
            return False
        previous = bool(self.devices)
        now = time.monotonic()
        if now >= self.rescan:
            self.rescan = now + 1
            for path in Path("/dev/input").glob("event[0-9]*"):
                if path not in self.devices:
                    try:
                        self.attach(path)
                    except (OSError, ValueError, UnicodeError):
                        continue
        for path, (device, edges) in tuple(self.devices.items()):
            try:
                for event in device.read():
                    if (event.type, event.code) == (0, 3):  # SYN_DROPPED
                        raise OSError("input synchronization lost")
                    action = edges.change(event.type, event.code, event.value)
                    if action and now - self.last > .11:
                        self.last = now
                        self.dispatch(action)
                        if self.closed:
                            return False
            except BlockingIOError:
                pass
            except OSError:
                device.close()
                self.devices.pop(path, None)
        if previous and not self.devices:
            self.lost()
        return True

    def close(self):
        self.closed = True
        for device, _ in self.devices.values():
            device.close()
        self.devices.clear()
