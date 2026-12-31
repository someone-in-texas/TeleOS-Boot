"""Purpose-created VM disks only. These commands never open host devices."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import uuid

from candidate import archive, source
from inputs import LOCAL, LOCK, read, write, check, resolve, private, sha
from machine import builder, seed

VOLUMES = LOCAL / "volumes"
SENTINELS = ("system", "misleading", "swap")
SIZES = {"data": 384, "system": 64, "misleading": 24, "swap": 16,
         "full": 40, "newer": 96, "unsafe": 96, "foreign": 96, "recovery": 96}
FAULTS = ("missing", "duplicate", "damage", "readonly", "full", "newer", "unsafe", "foreign")
COUNTERS = ("wr_bytes", "wr_operations", "failed_wr_operations", "invalid_wr_operations",
            "unmap_bytes", "unmap_operations", "failed_unmap_operations", "invalid_unmap_operations")


def location(name):
    check(isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,31}", name),
          "use a short volume name, starting with a lower-case letter")
    path = VOLUMES / name
    check(path.resolve() == path and "," not in str(path), "expected a direct local volume")
    return path


def create(name, fixtures=False, *, baseline=None, update=None):
    commit = source()
    private(VOLUMES)
    dest = location(name)
    identity = str(uuid.uuid4())
    lock = read(LOCK)
    build = lock["build"] if baseline is None else baseline
    check(type(build) is int and 0 < build <= lock["build"], "unsupported test baseline")
    if update:
        check(not fixtures and baseline is None, "use a fresh data volume for an update")
        import console_update
        payload = console_update.local_file(update, console_update.release.LIMIT)
        check(payload.name == "TeleOS-Boot.tbu" and payload.read_bytes().startswith(console_update.release.DOMAIN),
              "expected a local TeleOS-Boot.tbu")
    dest.mkdir(mode=0o700)
    app, _, _ = resolve()
    with tempfile.TemporaryDirectory(dir=private(LOCAL / "tmp")) as tmp:
        path = Path(tmp)
        files = {"universal.tar": archive(app, path),
                 "node.tar.xz": seed("node-v24.24.0-linux-x64.tar.xz")}
        if update:
            files["TeleOS-Boot.tbu"] = payload
        (path / "identity").write_text(identity)
        library = lock["libraryBaseline"]["universalBuild"]
        (path / "compatibility").write_text(f"{build} {library}\n")
        (path / "fixtures").write_text("yes")
        for key in ["identity", "compatibility"] + (["fixtures"] if fixtures else []):
            files[key] = path / key
        # Only the builder dependencies needed for this operation.
        from debian import mirror
        files.update({k: p for k, p in mirror().items() if p.name.startswith(
            ("mtools_", "dosfstools_", "xz-utils_", "e2fsprogs_"))})
        builder("media", files, dest)
    check(commit == source(), "inputs changed while making disks")
    return index(dest, identity, commit, fixtures)


def index(folder, identity, revision, fixtures):
    info = {"format": 1, "id": identity, "revision": revision, "fixtures": fixtures,
            "sentinels": {name: sha(disk(folder, name)) for name in SENTINELS}}
    for key in SIZES if fixtures else (*SENTINELS, "data"):
        disk(folder, key).chmod(0o600)
    write(folder / "volume.json", info)
    return {"volume": folder.name, "fixtures": fixtures, "dataMiB": SIZES["data"]}


def disk(folder, key):
    check(key in SIZES, "unknown test disk")
    file = folder / (key + ".raw")
    metadata = file.lstat()
    check(file.resolve() == file and stat.S_ISREG(metadata.st_mode) and metadata.st_nlink == 1 and
          metadata.st_uid == os.getuid() and metadata.st_size == SIZES[key] * 2**20,
          "expected a single purpose-created file for " + key)
    return file


@contextmanager
def locked(name):
    folder = location(name)
    check(folder.is_dir() and folder.stat().st_uid == os.getuid()
          and not folder.stat().st_mode & 0o077, "unknown or non-private volume")
    meta = folder / "volume.json"
    check(meta.resolve() == meta and meta.is_file() and meta.stat().st_size < 4096,
          "missing test volume manifest")
    with meta.open("r") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = read(meta)
        check(info["format"] == 1 and str(uuid.UUID(info["id"], version=4)) == info["id"],
              "bad volume identity")
        for key in SENTINELS:
            check(info["sentinels"][key] == sha(disk(folder, key)), "changed sentinel " + key)
        disk(folder, "data")
        yield folder, info


def snapshot(name, copy):
    with locked(name) as (folder, info):
        dest = location(copy)
        dest.mkdir(mode=0o700)
        for key in (*SENTINELS, "data"):
            original = disk(folder, key)
            target = dest / original.name
            shutil.copyfile(original, target)
            check(sha(original) == sha(target), "snapshot copy mismatch")
        return index(dest, info["id"], info["revision"], False)


def attach(folder, info, work, portable=False, fault=None, *, recovery=False):
    check(not fault or (fault in FAULTS and portable), "invalid test scenario")
    check(not recovery or (portable and not fault and info.get("fixtures")), "missing recovery fixture")
    flags = []
    protected = {}
    for i, key in enumerate(SENTINELS, start=1):
        file = disk(folder, key)
        protected[key] = file
        flags.extend(["-drive", f"if=none,id={key},file={file},format=raw",
                      "-device", f"ide-hd,bus=ide.{i},drive={key},id=probe{i}"])
    if not portable:
        return flags, protected

    identity = info["id"]
    serial = "boot" + identity.replace("-", "")[:16]
    flags.extend(["-smbios", "type=1,product=TeleOS Portable Test", "-fw_cfg", f"name=opt/teleos/volume,string={identity}"])
    if fault == "missing":
        return flags, protected
    original = disk(folder, "recovery" if recovery else fault if fault in SIZES else "data")
    if recovery:
        # A successful filesystem mount may update an ext4 journal. Always
        # start with a fresh copy of the intentionally unwritable library.
        target = work / "no-write.raw"
        with original.open("rb") as inp, target.open("xb") as out:
            shutil.copyfileobj(inp, out)
        original = target
    if fault == "damage":
        target = work / "damaged.raw"
        with original.open("rb") as inp, target.open("xb") as out:
            shutil.copyfileobj(inp, out)
        with target.open("r+b") as out:
            out.seek(1024 + 56)  # Corrupt the superblock of a throwaway copy.
            out.write(b"\0\0")
        original = target
    for i in range(2 if fault == "duplicate" else 1):
        key = f"portable{i}"
        file = original
        if i:
            file = work / "duplicate.raw"
            with original.open("rb") as inp, file.open("xb") as out:
                shutil.copyfileobj(inp, out)
        if fault:
            protected[key] = file
        readonly = ",readonly=on" if fault == "readonly" else ""
        flags.extend(["-drive", f"if=none,id={key},file={file},format=raw{readonly}",
                      "-device", f"virtio-blk-pci,id=volume{i},drive={key},serial={serial}"])
    return flags, protected


def counters(rows, protected):
    values = {}
    for row in rows:
        name = row.get("device")
        if name in protected:
            stats = row["stats"]
            values[name] = {key: stats[key] for key in COUNTERS}
    check(values.keys() == protected.keys(), "missing block device counters")
    return values


def comparison(protected, original, stats):
    evidence = {}
    for key, file in protected.items():
        after = sha(file)
        evidence[key] = {"before": original[key], "after": after, "activity": stats[key],
                         "passed": original[key] == after and not any(stats[key].values())}
    return evidence
