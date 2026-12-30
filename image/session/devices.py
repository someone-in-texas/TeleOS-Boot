"""Local display and audio choices from the active player's X11 and PipeWire sessions."""
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import subprocess
import unicodedata

OUTPUT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,191}")
RESOLUTION = re.compile(r"([0-9]{3,5})x([0-9]{3,5})")


def caption(value, limit=35):
    # Names originate on the wire or in device descriptors. Never use markup.
    clean = "".join(c for c in str(value) if not unicodedata.category(c).startswith("C"))
    clean = " ".join(clean.split())
    return clean[:limit] + ("…" if len(clean) > limit else "") or "Unnamed"


def invoke(*args):
    try:
        return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL,
                                       stdin=subprocess.DEVNULL, timeout=3).strip()
    except (subprocess.SubprocessError, OSError, UnicodeError):
        return None


@dataclass
class Display:
    name: str
    primary: bool
    modes: list = field(default_factory=list)
    current: str = ""
    preferred: str = ""

    def initial(self):
        # Respect the requested size of a VM. Aim at 1080p on real TVs.
        if self.name.startswith(("Virtual", "VIRTUAL", "default")):
            return self.current or self.preferred
        return "1920x1080" if "1920x1080" in self.modes else self.preferred or self.current


def displays(text):
    outputs = []
    display = None
    for line in (text or "").splitlines():
        parts = line.split()
        if not line.startswith(" "):
            display = None
            if len(parts) >= 2 and parts[1] == "connected" and OUTPUT.fullmatch(parts[0]):
                display = Display(parts[0], "primary" in parts)
                outputs.append(display)
        elif display and len(parts) >= 2:
            mode = parts[0]
            match = RESOLUTION.fullmatch(mode)
            if not match:
                continue
            width, height = map(int, match.groups())
            if 800 <= width <= 4096 and 540 <= height <= 2160:
                if mode not in display.modes:
                    display.modes.append(mode)
            if "*" in line:
                display.current = mode
            if "+" in line and mode in display.modes:
                display.preferred = mode
    return outputs


def connected():
    return displays(invoke("xrandr", "--current"))


def apply(output, mode):
    if not any(d.name == output and (mode in d.modes or mode == d.current) for d in connected()):
        return False
    return invoke("xrandr", "--output", output, "--mode", mode) is not None


def topology():
    result = {}
    for path in Path("/sys/class/drm").glob("card*-*/status"):
        try:
            result[path.parent.name] = path.read_text().strip()
        except OSError:
            continue
    return result


def restore(initial=False):
    screens = connected()
    active = next((d for d in screens if d.current), None)
    for screen in screens:
        mode = screen.initial()
        if not mode or mode == screen.current:
            continue
        if not screen.current and active and screen != active:
            # Mirror a newly attached screen at a shared, advertised mode.
            if active.current in screen.modes:
                invoke("xrandr", "--output", screen.name, "--mode", active.current,
                       "--same-as", active.name)
        elif not active or initial:
            if apply(screen.name, mode):
                active = screen
    if screens and not any(d.current for d in connected()):
        invoke("xrandr", "--auto")


class Outputs:
    def __init__(self, call=invoke):
        self.call = call

    def rows(self, what):
        if what not in ("sinks", "sources", "cards"):
            raise ValueError("invalid audio query")
        try:
            rows = json.loads(self.call("pactl", "-f", "json", "list", what) or "null")
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)
                        and OUTPUT.fullmatch(str(row.get("name", "")))]
        except (TypeError, ValueError):
            pass
        return []

    def sinks(self):
        return [row for row in self.rows("sinks") if row["name"] != "auto_null"]

    def has_input(self):
        # Enumerate only. A monitor of output sound is not a microphone.
        return any(not row["name"].endswith(".monitor") and
                   row.get("monitor_of_sink") in (None, "", "n/a", 4294967295)
                   for row in self.rows("sources"))

    def current(self):
        active = self.call("pactl", "get-default-sink")
        return next((row for row in self.sinks() if row["name"] == active), None)

    @staticmethod
    def volume(row):
        values = [v.get("value", 0) for v in row.get("volume", {}).values()]
        return round(max(values, default=0) * 100 / 65536)

    def select(self, name):
        if any(row["name"] == name for row in self.sinks()):
            return self.call("pactl", "set-default-sink", name) is not None
        return False

    def adjust(self, change):
        sink = self.current()
        if not sink:
            return False
        if change == "mute":
            return self.call("pactl", "set-sink-mute", sink["name"], "toggle") is not None
        if change not in (-5, 5):
            return False
        volume = max(0, min(100, self.volume(sink) + change))
        return self.call("pactl", "set-sink-volume", sink["name"], f"{volume}%") is not None

    def hdmi_profiles(self):
        choices = []
        for row in self.rows("cards"):
            profiles = row.get("profiles", {})
            if not isinstance(profiles, dict):
                continue
            for name, info in profiles.items():
                if (name.startswith("output:hdmi-") and OUTPUT.fullmatch(name)
                        and info.get("available") not in ("no", False) and info.get("sinks")
                        and name != row.get("active_profile")):
                    choices.append((row["name"], name, caption(info.get("description", "HDMI"))))
        return choices

    def hdmi(self, card, profile):
        if any((card, profile) == item[:2] for item in self.hdmi_profiles()):
            return self.call("pactl", "set-card-profile", card, profile) is not None
        return False
