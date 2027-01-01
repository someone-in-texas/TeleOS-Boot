"""Offline x86-64 guest runner. Only fixed regular files are exposed as disks."""
import io
import lzma
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import tempfile

from inputs import ROOT, LOCAL, CACHE, read, check, sha, private, download

SEED = read(ROOT / "builder/seed.json")
BUILDER_MIB = 6144
INDEXES = {
    "InRelease": "dists/trixie/InRelease",
    "main.xz": "dists/trixie/main/binary-amd64/Packages.xz",
    "non-free-firmware.xz": "dists/trixie/non-free-firmware/binary-amd64/Packages.xz",
    "security.inrelease": "dists/trixie-security/InRelease",
    "security.xz": "dists/trixie-security/main/binary-amd64/Packages.xz",
}


def seed(name, fetch=False):
    url, digest = SEED[name]
    algo = "sha512" if len(digest) == 128 else "sha256"
    if fetch:
        return download(name, url, digest, algo)
    file = CACHE / name
    check(file.resolve() == file and file.is_file() and sha(file, algo) == digest,
          "missing or modified " + name + ", run python3 boot.py fetch")
    return file


def extract_deb(file, entries):
    """Read explicitly selected files from the pinned Debian ar archives."""
    with file.open("rb") as stream:
        check(stream.read(8) == b"!<arch>\n", "invalid Debian package")
        while True:
            header = stream.read(60)
            check(len(header) == 60, "missing Debian data archive")
            size = int(header[48:58])
            if header[:16].rstrip(b" /") == b"data.tar.xz":
                break
            stream.seek(size + size % 2, 1)
        found = {}
        with tarfile.open(fileobj=stream, mode="r|xz") as archive:
            for item in archive:
                if item.name in entries and item.isfile():
                    found[item.name] = archive.extractfile(item).read()
        check(found.keys() == entries.keys(), "missing Debian file")
        for name, path in entries.items():
            path.write_bytes(lzma.decompress(found[name]) if name.endswith(".xz") else found[name])


def qemu():
    config = ROOT / "boot.local.json"
    settings = read(config) if config.exists() else {}
    check(set(settings) <= {"qemu", "firmwareDir"}, "unexpected local configuration")
    exe = settings.get("qemu") or shutil.which("qemu-system-x86_64")
    check(exe and Path(exe).is_absolute() and Path(exe).is_file(),
          "install QEMU x86-64 or set qemu in boot.local.json")
    return [exe] + (["-L", settings["firmwareDir"]] if "firmwareDir" in settings else [])


def socket_path(path):
    # QEMU binds short names relative to its guest work directory. Avoid
    # exceeding the host's Unix socket limit just because a checkout is deep.
    absolute = os.path.abspath(path)
    return min(absolute, os.path.relpath(absolute), key=lambda p: len(os.fsencode(p)))


def common(memory):
    accel = "tcg,thread=multi"
    if platform.system() == "Linux" and platform.machine() == "x86_64" and os.access("/dev/kvm", os.R_OK | os.W_OK):
        accel = "kvm"
    return [*qemu(), "-machine", "q35", "-accel", accel, "-cpu", "host" if accel == "kvm" else "max",
            "-smp", "4", "-m", str(memory), "-nodefaults", "-no-reboot", "-nic", "none"]


def firmware(folder):
    code, variables = folder / "code.fd", folder / "vars.fd"
    extract_deb(seed("ovmf.deb"), {"./usr/share/OVMF/OVMF_CODE_4M.fd": code,
                                   "./usr/share/OVMF/OVMF_VARS_4M.fd": variables})
    return ["-drive", "if=pflash,unit=0,file=code.fd,format=raw,readonly=on",
            "-drive", "if=pflash,unit=1,file=vars.fd,format=raw"]


def bootstrap(folder):
    extract_deb(seed(next(n for n in SEED if n.startswith("busybox"))),
                {"./usr/bin/busybox": folder / "busybox"})
    kernel = "6.12.117+deb13-cloud-amd64"
    extract_deb(seed(next(n for n in SEED if n.startswith("linux-image"))), {
        "./boot/vmlinuz-" + kernel: folder / "linux",
        f"./usr/lib/modules/{kernel}/kernel/drivers/block/virtio_blk.ko.xz": folder / "disk.ko"})
    shutil.copyfile(ROOT / "builder/init", folder / "init")
    for name in ["busybox", "init"]:
        (folder / name).chmod(0o755)
    with (folder / "initrd").open("wb") as out:
        subprocess.run(["cpio", "-o", "-H", "newc"], cwd=folder, input=b"busybox\ndisk.ko\ninit\n",
                       stdout=out, check=True)


def public(item):
    check(item.isreg() or item.isdir(), "unsupported input in guest handoff")
    item.uid = item.gid = 0
    item.uname = item.gname = "root"
    item.mtime = 1798588800
    return item


def recipe(item):
    """Normalize verified build inputs inside the guest archive only."""
    public(item)
    item.mode = 0o755 if item.isdir() or item.mode & 0o111 else 0o644
    return item


def add_build_inputs(tar, stage, files):
    for name, destname in INDEXES.items():
        tar.add(seed(name), "mirror/" + destname, filter=recipe)
    for item in sorted((ROOT / "builder").glob("*")):
        if item.is_file():
            tar.add(item, "builder/" + item.name, filter=recipe)
    for name, source in files.items():
        # APT and the packager read the mirror and runtimes without root.
        # Volume and update inputs retain their modes.
        shared = (name.startswith("mirror/") or stage == "package" or
                  (stage == "iso" and name == "image"))
        tar.add(source, name, filter=recipe if shared else public)


def builder(stage, files, dest, timeout=5400):
    """Hand off a closed tar, read back flat regular outputs, throw away the OS."""
    private(dest)
    log = dest / "builder.log"
    check(not log.exists(), "use a new output directory")
    with tempfile.TemporaryDirectory(dir=private(LOCAL / "tmp")) as tmp:
        work = Path(tmp)
        bootstrap(work)
        base = seed("builder.qcow2")
        check("," not in str(base), "comma in QEMU disk path")
        with tarfile.open(work / "in.tar", "w", format=tarfile.GNU_FORMAT) as tar:
            add_build_inputs(tar, stage, files)
            data = stage.encode("ascii")
            entry = tarfile.TarInfo("step")
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
        with (work / "out.tar").open("xb") as out:
            out.truncate(5 * 2**30)
        args = [*common(BUILDER_MIB), "-display", "none", "-serial", "stdio",
                "-rtc", "base=2026-12-30T00:00:00,clock=vm", "-kernel", "linux", "-initrd", "initrd",
                "-append", "console=ttyS0 loglevel=5 panic=1",
                "-drive", f"if=none,id=builder,file={base},format=qcow2,snapshot=on",
                "-device", "virtio-blk-pci,drive=builder,serial=boot-builder",
                "-drive", "if=none,id=input,file=in.tar,format=raw,readonly=on",
                "-device", "virtio-blk-pci,drive=input,serial=boot-input",
                "-drive", "if=none,id=output,file=out.tar,format=raw",
                "-device", "virtio-blk-pci,drive=output,serial=boot-output"]
        print("Running offline amd64 builder", stage, log, flush=True)
        with log.open("xb") as out:
            subprocess.run(args, cwd=work, env=dict(os.environ, TMPDIR=tmp), timeout=timeout,
                           stdout=out, stderr=subprocess.STDOUT, check=True)
        check(b"BUILDER COMPLETE" in log.read_bytes(), "builder failed, inspect " + str(log))
        with tarfile.open(work / "out.tar", "r|") as tar:
            for item in tar:
                check(item.isfile() and Path(item.name).name == item.name and not item.name.startswith("."),
                      "invalid output from builder")
                with (dest / item.name).open("xb") as stream:
                    shutil.copyfileobj(tar.extractfile(item), stream, 1024 * 1024)
