"""Separate direct-kernel input test. Never change, start or instrument a player ISO."""
import lzma
from pathlib import Path
import shutil
import socket
import subprocess
import tarfile
import tempfile
import time

import candidate
from inputs import ROOT, LOCAL, check, read, sha, resolve, private
from machine import SEED, common, seed, extract_deb, public

FIXTURES = ROOT / "tests/controller"


def prepare(folder, scratch):
    revision = candidate.source()
    record = read(folder / "record.json")
    check(record["variant"] == "devices" and record["bootRevision"] == revision,
          "controller simulation needs a complete devices build from this revision")
    app, _, upstream = resolve()
    check(record["upstream"] == upstream, "wrong simulation pins")
    archive = folder / "packages/devices.tar.gz"
    candidate.verify_preview(app, archive, "devices", record["preview"])
    base = folder / "debian/base.tar"
    base_record = read(folder / "debian/base.json")
    check(base_record["bootRevision"] == revision and base.resolve() == base and base.is_file()
          and sha(base) == base_record["base"], "missing or changed Debian test root")
    kernel = record["debian"]["kernel"].removeprefix("linux-image-")
    extract_deb(seed(next(key for key in SEED if key.startswith("busybox"))),
                {"./usr/bin/busybox": scratch / "busybox"})
    with tarfile.open(base, "r:") as tar:
        (scratch / "linux").write_bytes(tar.extractfile("./boot/vmlinuz-" + kernel).read())
        module = f"./usr/lib/modules/{kernel}/kernel/drivers/block/virtio_blk.ko.xz"
        (scratch / "disk.ko").write_bytes(lzma.decompress(tar.extractfile(module).read()))
    shutil.copyfile(FIXTURES / "init", scratch / "init")
    for name in ("init", "busybox"):
        (scratch / name).chmod(0o755)
    with (scratch / "initrd").open("xb") as out:
        subprocess.run(["cpio", "-o", "-H", "newc"], input=b"init\nbusybox\ndisk.ko\n",
                       stdout=out, cwd=scratch, check=True)
    digest = record["preview"]["archiveSha256"]
    (scratch / "archive.sha256").write_text(digest)
    with tarfile.open(scratch / "in.tar", "w", format=tarfile.GNU_FORMAT) as tar:
        for item in (base, folder / "record.json", FIXTURES / "joystick.py", FIXTURES / "prepare",
                     scratch / "archive.sha256", archive, ROOT / "image"):
            tar.add(item, item.name, filter=public)
    check(revision == candidate.source(), "Boot changed during fixture creation")
    return digest


def args(scratch):
    check("," not in str(scratch), "unexpected VM path")
    return [*common(6144), "-display", "none", "-qmp", "unix:qmp,server=on,wait=off", "-no-shutdown",
            "-serial", "file:serial.log", "-serial", "unix:pad,server=on,wait=off",
            "-device", "virtio-vga,xres=1280,yres=720", "-device", "qemu-xhci,id=xhci",
            "-device", "usb-kbd,bus=xhci.0", "-device", "usb-tablet,bus=xhci.0",
            "-kernel", str(scratch / "linux"), "-initrd", str(scratch / "initrd"),
            "-append", "console=tty0 console=ttyS0 quiet panic=1 noresume nohibernate loglevel=4 "
                       "rd.systemd.gpt_auto=0 systemd.gpt_auto=0",
            "-drive", f"if=none,id=input,file={scratch / 'in.tar'},format=raw,readonly=on",
            "-device", "virtio-blk-pci,drive=input,serial=teleos-pad-test"]


def simulate(runner, folder):
    with tempfile.TemporaryDirectory(dir=private(LOCAL / "tmp")) as tmp:
        scratch = Path(tmp)
        runner.report["archive"] = prepare(folder, scratch)
        try:
            runner.start(args(scratch), {})
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(240)
                client.connect(str(runner.work / "pad"))
                with client.makefile("rb") as replies:
                    check(replies.readline(8) == b"ready\n", "controller fixture failed to start")
                    client.settimeout(15)

                    def press(*keys):
                        for key in keys:
                            data = key.encode("ascii")
                            client.sendall(data)
                            check(replies.read(1) == data, "missing synthetic button acknowledgement")
                            time.sleep(.65)

                    play(runner, press)
        finally:
            runner.finish()


def play(run, press):
    # Short taps in the panel. Hold A, Start and Home while the game is active.
    press("+")
    run.expect("welcome", "ready to play|play offline with", 200)
    time.sleep(.8)
    press("d", "a")
    run.expect("permission", "allow gamepads|request rumble")
    press("-")
    run.expect("lost", "controller lost|reconnect it")
    press("+")
    time.sleep(2)
    press("b")
    run.expect("canceled", "ready to play")
    press("d", "a")
    run.expect("permission-again", "allow gamepads|request rumble")
    press("d", "a")
    run.expect("launch", "starting with gamepads")
    run.expect("home", r"comet\s*(?:run|ran).*add game.*windowed", 200)
    time.sleep(3)
    press("r")
    run.expect("moved", "add game.*add game")
    press("l")
    run.expect("returned", r"comet\s*(?:run|ran).*add game.*(windowed|power.*details)")
    press("a")
    run.expect("campaign", "campaign.*(endless|quick race)|daily run.*quick race", 90)
    time.sleep(5.5)
    press("A")
    run.expect("files", r"pilot files|new pilot|manage files")
    time.sleep(1.5)
    press("A")
    run.expect("enter-name", r"enter your name|pilot name")
    run.keys("i", "v", "x", "backspace", "y")
    run.expect("edited", r"\bivy\b")
    run.keys("ret")
    run.expect("course", r"course 0[1Il]|hangar.*guide|follow the gold line|rings to clear")
    time.sleep(3.5)
    press("A")
    hud = r"boost\s*(?:[rm]eady|[0-3][:.]\d)|[0-9o]\s*chain.{0,16}boost"
    run.expect("flight", hud, 90)
    press("r", "A")
    run.expect("boost", r"boost\s*[0-3][:.]?\s*[0-9]")
    time.sleep(3)
    press("S")
    run.expect("paused-before-home", "save & leave|rings to clear.*audio")
    time.sleep(3)
    press("H")
    run.expect("home-from-pad", "comet run.*(resume|close game)")
    time.sleep(5.5)
    press("A")
    run.expect("resumed-pause", "save & leave|rings to clear.*audio")
    time.sleep(1.5)
    press("A")
    run.expect("resumed", hud, 60)
    run.save_and_leave()
    run.quit_app(True)
    time.sleep(2)
    press("u", "a")
    run.expect("power", "turning off or restarting")
    press("d", "a")
    run.expect("confirmed", "shut down now|this session will end")
    press("d", "a")
    run.wait_poweroff()
