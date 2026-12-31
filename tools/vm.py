"""Isolated UEFI boot with emulated input only. QMP controls the emulator."""
import json
import platform
from pathlib import Path
import socket
import subprocess
import time

from inputs import LOCAL, check, read, sha
from machine import common, firmware, socket_path
from candidate import ISO, LEGACY, SIDECARS, stage
import media


def verify_iso(folder):
    path = folder / ISO
    check(folder.resolve() == folder and LOCAL in folder.parents and path.is_file()
          and not path.is_symlink() and "," not in str(path), "expected a local Boot ISO")
    digest = sha(path)
    for side in (ISO + ".sha256", "manifest.json"):
        check((folder / side).is_file() and not (folder / side).is_symlink(), "missing manifest or checksum")
    check((folder / (ISO + ".sha256")).read_text() == f"{digest}  {ISO}\n", "ISO checksum mismatch")
    manifest = read(folder / "manifest.json")
    check(manifest["iso"] == ISO and manifest["bytes"] == path.stat().st_size, "wrong artifact")
    files = LEGACY if manifest.get("format", 1) == 1 else SIDECARS
    check(manifest.get("format", 1) in (1, 2) and set(manifest["artifacts"]) == set(files),
          "unexpected ISO sidecars")
    for name in files:
        item = folder / name
        check(item.is_file() and not item.is_symlink() and item.stat().st_size > 0 and
              sha(item) == manifest["artifacts"][name], "artifact drift " + name)
    record = read(folder / "record.json")
    check(record == {k: v for k, v in manifest.items() if k not in ("artifacts", "iso", "bytes")}
          and record["architecture"] == "amd64" and record["product"] == "TeleOS Boot"
          and record["variant"] in ("keyboard", "devices"), "wrong ISO manifest")
    return digest


def args(folder, work, usb=False, visible=False, audio=False, network=False):
    check(visible or not network, "only an interactive session can request network access")
    image = folder / ISO
    flags = [*common(6144), *firmware(work), "-name", "TeleOS Boot", "-serial", "file:serial.log",
             "-device", "virtio-vga,xres=1280,yres=720", "-device", "qemu-xhci,id=xhci",
             "-device", "usb-kbd,bus=xhci.0", "-device", "usb-tablet,bus=xhci.0",
             "-boot", "strict=on,menu=off", "-rtc", "base=utc"]
    if visible:
        flags.remove("-no-reboot")
    if network:
        flags[flags.index("-nic") + 1] = "user,model=virtio-net-pci,ipv6=off"
    if visible and platform.system() == "Darwin":
        flags.extend(["-display", "cocoa"])
    if visible and audio:
        # Output only. Do not expose a recording device from the host.
        if platform.system() == "Darwin":
            flags.extend(["-audiodev", "coreaudio,id=sound"])
        else:
            flags.extend(["-audiodev", "pa,id=sound"])
        flags.extend(["-device", "ich9-intel-hda", "-device", "hda-output,audiodev=sound"])
    elif audio:
        flags.extend(["-audiodev", "none,id=sound", "-device", "ich9-intel-hda",
                      "-device", "hda-output,audiodev=sound"])
    if not visible:
        flags.extend(["-display", "none", "-qmp", "unix:qmp,server=on,wait=off", "-no-shutdown"])
    if usb:
        flags.extend(["-drive", f"if=none,id=stick,file={image},readonly=on,format=raw",
                      "-device", "usb-storage,bus=xhci.0,drive=stick,removable=on,bootindex=1"])
    else:
        flags.extend(["-drive", f"if=none,id=disc,file={image},readonly=on,media=cdrom,format=raw",
                      "-device", "ide-cd,bus=ide.0,drive=disc,bootindex=1"])
    return flags


class Monitor:
    def __init__(self, work, timeout=10):
        self.work = work
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(timeout)
        self.sock.connect(socket_path(work / "qmp"))
        self.stream = self.sock.makefile("rb")
        self.events = []
        check("QMP" in self.read(), "missing QEMU greeting")
        self.call("qmp_capabilities")

    def read(self):
        return json.loads(self.stream.readline())

    def close(self):
        self.stream.close()
        self.sock.close()

    def call(self, action, **params):
        self.sock.sendall(json.dumps(dict(execute=action, arguments=params)).encode() + b"\n")
        while True:
            reply = self.read()
            if "event" in reply:
                self.events.append(reply)
            elif "error" in reply:
                raise ValueError(reply["error"]["desc"])
            else:
                return reply["return"]

    def screen(self, name):
        path = self.work / (name + ".png")
        self.call("screendump", filename=str(path), format="png")
        return path

    def keys(self, *names):
        self.call("send-key", keys=[dict(type="qcode", data=x) for x in names], **{"hold-time": 100})
        time.sleep(.25)


def directory(name):
    folder = Path(name).absolute()
    check(folder.resolve() == folder and LOCAL in folder.parents and folder.is_dir(),
          "choose a build directory under Boot .local")
    return folder


def select(name):
    if name:
        return directory(name)
    last = LOCAL / "current.json"
    check(last.is_file() and not last.is_symlink(), "run python3 boot.py build or specify --image FOLDER")
    entry = read(last)
    folder = directory(LOCAL / entry["folder"])
    check(sha(folder / ISO) == entry["sha256"], "selected ISO changed")
    return folder


def interactive(folder, usb=False, audio=True, portable=None, network=False):
    digest = verify_iso(folder)
    work = stage("interactive")
    print("Booting", folder / ISO, digest, flush=True)
    print("Ctrl + Q in TeleOS, then Power and Shut down.", flush=True)
    if network:
        print("Network enabled. This guest can reach the Internet and local network.", flush=True)
    flags = args(folder, work, usb, visible=True, audio=audio, network=network)
    if portable:
        with media.locked(portable) as (volume, info):
            print("Experimental VM data. Keep this window open until guest shutdown.", flush=True)
            drives, protected = media.attach(volume, info, work, portable=True)
            subprocess.run(flags + drives, cwd=work, check=True)
            for name, path in protected.items():
                check(sha(path) == info["sentinels"][name], "changed test disk")
    else:
        print("Try TeleOS. Temporary progress ends on shutdown.", flush=True)
        subprocess.run(flags, cwd=work, check=True)
    return {"image": digest, "firmware": "disposable OVMF", "media": "usb" if usb else "cd"}
