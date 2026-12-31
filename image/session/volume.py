"""One explicitly requested, synthetic virtio disk. No discovery by label."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import uuid

LIBRARY = Path("/home/player/Library")
MODE = Path("/run/teleos-mode")
RECORD = Path("/usr/share/doc/teleos-boot/record.json")
PRODUCT = Path("/sys/class/dmi/id/product_name")
REQUEST = Path("/sys/firmware/qemu_fw_cfg/by_name/opt/teleos/volume/raw")
COPY = Path("/sys/firmware/qemu_fw_cfg/by_name/opt/teleos/copy-6-to-7/raw")
ID = "TeleOS Portable Test"
BLOCK = Path("/sys/block")
DRIVE = Path("/dev/vda")
PREVIEW = "TeleOS Universal Preview"
CATALOG = "TeleOS Universal"
OPTIONS = "nodev,nosuid,noexec,noatime"


class Refused(Exception):
    pass


def require(condition, code="layout"):
    if not condition:
        raise Refused(code)


def command(*args, limit=12):
    try:
        return subprocess.check_output(args, stderr=subprocess.DEVNULL, text=True,
                                       stdin=subprocess.DEVNULL, timeout=limit, env={
                                           "PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise Refused("inspection") from None


def request():
    command("modprobe", "qemu_fw_cfg")
    command("modprobe", "virtio_blk")
    command("udevadm", "settle", "--timeout=10")
    require(REQUEST.is_file(), "missing")
    identity = REQUEST.read_bytes().rstrip(b"\0").decode("ascii")
    require(str(uuid.UUID(identity, version=4)) == identity, "identity")
    return identity


def select(identity):
    example = "boot" + identity.replace("-", "")[:16]
    matches = [path for path in BLOCK.glob("vd*") if (path / "serial").is_file()
               and (path / "serial").read_text().strip() == example]
    require(matches, "missing")
    require(matches == [BLOCK / DRIVE.name], "ambiguous")
    require((matches[0] / "ro").read_text().strip() == "0", "readonly")
    require(DRIVE.is_block_device(), "missing")
    props = dict(row.split("=", 1) for row in command("blkid", "-p", "-o", "export", DRIVE).splitlines())
    require(props.get("UUID") == identity and props.get("TYPE") == "ext4" and
            "PTTYPE" not in props, "identity")
    return DRIVE.stat().st_rdev


def health(header):
    fields = dict((key.strip(), value.strip()) for key, value in
                  (row.split(":", 1) for row in header.splitlines() if ":" in row))
    require(fields.get("Filesystem state") == "clean" and
            "needs_recovery" not in fields.get("Filesystem features", "").split(), "unclean")
    require(int(fields.get("Free blocks", 0)) * int(fields.get("Block size", 0)) >= 32 * 2**20,
            "space")


def directory(path, uid, mode):
    data = path.lstat()
    require(stat.S_ISDIR(data.st_mode) and (data.st_uid, data.st_gid) == (uid, uid)
            and stat.S_IMODE(data.st_mode) == mode)


def small(path, uid):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size < 256 and
            (info.st_uid, info.st_gid) == (uid, uid) and stat.S_IMODE(info.st_mode) == 0o600)
    return path.read_bytes()


def compatibility(record):
    baseline = record.get("libraryBaseline")
    require(isinstance(baseline, dict) and type(baseline.get("universalBuild")) is int and
            0 < baseline["universalBuild"] <= record["upstream"]["universalBuild"], "version")
    return record["build"], baseline["universalBuild"]


def requires_copy(floor, record):
    return (floor == (6, 98) and compatibility(record) == (7, 100) and
            record.get("version") == "3.0.3" and record["upstream"]["universalBuild"] == 101)


def compatible(floor, record, identity):
    target = compatibility(record)
    if floor[1] == target[1]:
        return floor[0] <= target[0]
    # One explicitly requested VM copy. Older images reject its new floor.
    # Never infer compatibility from a higher number or a shared game ID.
    return (requires_copy(floor, record) and COPY.is_file() and
            COPY.read_bytes().rstrip(b"\0") == identity.encode("ascii"))


def layout(root, identity, record):
    directory(root, 0, 0o755)
    require(set(os.listdir(root)) == {"config", "data", "Transfers", "lost+found",
                                      ".teleos", ".compatibility"})
    directory(root / "lost+found", 0, 0o700)
    require(not os.listdir(root / "lost+found"))
    for parent, name in (("config", PREVIEW), ("data", CATALOG)):
        directory(root / parent, 0, 0o755)
        require(os.listdir(root / parent) == [name])
        directory(root / parent / name, 1000, 0o700)
    directory(root / "Transfers", 1000, 0o700)
    profile = root / "config" / PREVIEW
    owner = hashlib.sha256(small(profile / "owner", 1000)).hexdigest()
    require(small(root / ".teleos", 0) ==
            f"TeleOS Boot virtual volume 1\n{identity}\n{owner}\n".encode(), "identity")
    previous = small(root / ".compatibility", 0)
    require(re.fullmatch(rb"[1-9][0-9]* [1-9][0-9]*\n", previous), "version")
    floor = tuple(map(int, previous.split()))
    require(compatible(floor, record, identity), "copy" if requires_copy(floor, record) else "version")
    for folder in (profile, root / "data" / CATALOG, root / "Transfers"):
        entries = 0
        for base, directories, files in os.walk(folder, onerror=reject):
            for name in directories + files:
                info = (Path(base) / name).lstat()
                entries += 1
                require(entries < 100000 and name != ".git" and info.st_uid == 1000 and
                        (stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)))
    check_catalog(profile / "console-v1", root / "data" / CATALOG / "Progress-v1")
    return floor != compatibility(record)


def reject(error):
    raise Refused("layout")


def check_catalog(library, catalog):
    # A different inode or Linux device number would silently select a new
    # catalog. Mirror the pinned read-only binding check before exposing data.
    if not catalog.exists():
        return
    require(library.is_dir() and catalog.is_dir(), "binding")
    info = library.stat()
    raw = json.dumps([str(library), str(info.st_dev), str(info.st_ino)], separators=(",", ":"))
    expected = hashlib.sha256(raw.encode()).hexdigest()
    require(set(os.listdir(catalog)) <= {expected}, "binding")


def inspect(identity, record):
    device = select(identity)
    health(command("dumpe2fs", "-h", DRIVE))
    # -n prevents repairs. Do not mount a filesystem requiring journal replay.
    command("e2fsck", "-fn", DRIVE, limit=30)
    command("mount", "-i", "-t", "ext4", "-o", "ro,noload," + OPTIONS, DRIVE, LIBRARY)
    try:
        upgrade = layout(LIBRARY, identity, record)
    finally:
        command("umount", LIBRARY)
    require(select(identity) == device, "changed")
    command("mount", "-i", "-t", "ext4", "-o", "rw," + OPTIONS, DRIVE, LIBRARY)
    if upgrade:
        with (LIBRARY / ".next").open("x") as stream:
            print(*compatibility(record), file=stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(LIBRARY / ".next", LIBRARY / ".compatibility")
        os.sync()


def prepare():
    os.umask(0o077)
    LIBRARY.mkdir(mode=0o700)
    mode = "try"
    if PRODUCT.is_file() and PRODUCT.read_text().strip() == ID:
        try:
            inspect(request(), json.loads(RECORD.read_text()))
            mode = "portable"
        except Refused as error:
            mode = "refused-" + str(error)
        except (OSError, KeyError, ValueError):
            mode = "refused-layout"
    if mode != "portable":
        # A failed detach must never turn a mounted disk into temporary space.
        if os.path.ismount(LIBRARY):
            command("umount", LIBRARY)
        require(not os.path.ismount(LIBRARY))
        for folder in (LIBRARY / "config", LIBRARY / "data", LIBRARY / "Transfers"):
            folder.mkdir(mode=0o700)
            os.chown(folder, 1000, 1000)
        os.chown(LIBRARY, 1000, 1000)
    MODE.write_text(mode + "\n")
    MODE.chmod(0o644)


def release():
    if os.path.ismount(LIBRARY):
        os.sync()
        command("umount", LIBRARY)


if __name__ == "__main__":
    if os.geteuid() != 0:
        raise SystemExit(1)
    if sys.argv[1:] == ["stop"]:
        release()
    elif not sys.argv[1:]:
        prepare()
    else:
        raise SystemExit(1)
