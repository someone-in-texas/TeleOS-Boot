"""Sanitized local diagnostics. Never export player or device details."""
import json
import os
from pathlib import Path


def audit(mountinfo, swaps, portable=False):
    others = 0
    library = 0
    for line in mountinfo.splitlines():
        if " - " not in line:
            continue
        record, extra = line.split(" - ", 1)
        fields = record.split()
        fs, source, *_ = extra.split()
        if not source.startswith("/dev/"):
            continue
        options = fields[5].split(",")
        if fs in ("squashfs", "iso9660") and "ro" in options:
            continue
        if (portable and fs == "ext4" and fields[4] == "/home/player/Library"
                and {"rw", "nosuid", "nodev", "noexec"} <= set(options)):
            library += 1
        else:
            others += 1
    return others, len(swaps.splitlines()[1:]), library


def summary(mode, status):
    count, swap, library = audit(Path("/proc/self/mountinfo").read_text(),
                                 Path("/proc/swaps").read_text(), mode == "portable")
    record = json.loads(Path("/usr/share/doc/teleos-boot/record.json").read_text())
    version = f"Boot {record['version']}  •  Build {record['build']}  •  Debian amd64"
    choice = "Portable" if library == 1 else "Temporary"
    info = "Console has not opened in this session."
    if status.is_file():
        try:
            state = json.loads(status.read_text())
            info = " • ".join(("Fullscreen" if state["fullscreen"] else "Windowed",
                               "Focused" if state["focused"] else "No focus",
                               "Gamepads" if state["devices"] else "Keyboard"))
            if not state.get("opened", True):
                info = "The console could not start."
            issue = {"access": "Library access denied", "suspend": "Pause timed out",
                     "window": "Window unavailable", "startup": "Startup failed",
                     "console": "Console error"}.get(state.get("issue"))
            if issue or state.get("exit"):
                code = int(state.get("exit", 1))
                info += f"\n{issue or 'Console stopped'} • Exit {code}"
        except (ValueError, TypeError, KeyError, OSError):
            info = "Window details unavailable."
    return "\n".join((version, f"Player {os.getuid()}  •  {choice}  •  {record['variant']} build",
                      f"Other disk mounts {count}  •  Swap devices {swap}", info,
                      "Ctrl + Enter   Home      Ctrl + Q   Quit"))
