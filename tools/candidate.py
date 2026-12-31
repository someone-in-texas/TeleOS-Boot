"""Orchestrate disposable stages and bind records to the exact player image."""
import datetime as dt
from contextlib import contextmanager
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

from inputs import ROOT, LOCK, LOCAL, check, git, private, read, resolve, runtimes, sha, write
from machine import builder, seed, SEED, BUILDER_MIB, common
from debian import mirror, PLAN

ISO = "TeleOS-Boot-DP1-amd64.iso"
DIGEST = re.compile("[0-9a-f]{64}")
LEGACY = ("record.json", "components.sha256", "packages.tsv", "builder.tsv")
SIDECARS = (*LEGACY, "licenses.txt", "files.sha256")


def source():
    check(git(ROOT, "rev-parse", "--show-toplevel") == str(ROOT), "unexpected Boot root")
    check(not git(ROOT, "status", "--porcelain", "--untracked-files=all"),
          "commit or preserve your Boot changes separately before building")
    # Compare actual bytes too. Git status alone can skip tracked inputs.
    for line in git(ROOT, "ls-files", "-s", "-z").split("\0"):
        if not line:
            continue
        meta, name = line.split("\t", 1)
        mode, oid, index = meta.split()
        path = ROOT / name
        check(index == "0" and mode in ("100755", "100644") and path.is_file() and
              path.resolve() == path and path.stat().st_nlink == 1, "unsafe Boot input " + name)
        raw = path.read_bytes()
        check(hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest() == oid and
              bool(path.stat().st_mode & 0o111) == (mode == "100755"), "Boot input drift " + name)
    check(not git(ROOT, "ls-files", "--others", "--ignored", "--exclude-standard", "--",
                  "image", "builder", "tools", "apple", "tests/controller"), "unexpected ignored files in the recipe")
    return git(ROOT, "rev-parse", "HEAD")


def stage(name):
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return Path(tempfile.mkdtemp(prefix=f"{stamp}-{name}-", dir=private(LOCAL / "runs")))


def archive(app, dest):
    file = dest / "universal.tar"
    subprocess.run(["git", "-C", app, "archive", "-o", file, "HEAD"], check=True)
    return file


def index_packages(directory):
    variants = {}
    for line in (directory / "summary").read_text().splitlines():
        tag, name, digest, inventory, helper, channel, result = line.split()
        check(tag == "RESULT" and name in ("keyboard", "devices", "virtual") and name not in variants,
              "unexpected preview selection")
        check(DIGEST.fullmatch(digest) and DIGEST.fullmatch(inventory) and DIGEST.fullmatch(channel) and
              ((name == "keyboard" and helper == "none") or
               (name != "keyboard" and DIGEST.fullmatch(helper))) and result in ("passed", "failed"),
              "invalid preview result")
        path = directory / (name + ".tar.gz")
        check(path.resolve() == path and path.is_file() and sha(path) == digest, "archive mismatch")
        variants[name] = dict(archiveSha256=digest, inventorySha256=inventory, helper=helper,
                              channelHelper=channel, smoke=result, execution="Linux amd64, Xvfb")
    check(set(variants) == {"keyboard", "devices", "virtual"}, "incomplete variant checks")
    check(len({item["channelHelper"] for item in variants.values()}) == 1, "different channel builds")
    return variants


def verify_channel(app, folder, manifest, digest):
    service = folder / "resources/host/channel"
    metadata = service / "helper.json"
    binary = service / "teleos-channel"
    check(DIGEST.fullmatch(digest) and manifest.get("services") == {"channel": digest} and
          sha(metadata) == digest and read(metadata) == {
              "format": 1, "target": "linux-x64", "source": sha(app / "native/channels.c"),
              "binary": sha(binary)}, "channel helper drift")
    with binary.open("rb") as stream:
        header = stream.read(20)
    check(header.startswith(b"\x7fELF\x02\x01") and header[18:20] == b"\x3e\x00",
          "expected an amd64 channel helper")


@contextmanager
def checked_preview(app, path, variant, record):
    check(not path.is_symlink() and path.is_file() and sha(path) == record["archiveSha256"],
          "wrong preview archive")
    with tempfile.TemporaryDirectory(dir=private(LOCAL / "tmp")) as temp:
        names = set()
        with tarfile.open(path, "r|gz") as tar:
            for item in tar:
                target = Path(temp) / item.name
                check(target.is_relative_to(temp) and ".." not in target.parts and
                      item.name.split("/")[0] == "TeleOS-Universal-linux-x64" and
                      (item.isdir() or item.isreg()) and not item.mode & 0o7022 and
                      item.name.casefold() not in names,
                      "unsafe preview archive member")
                names.add(item.name.casefold())
                tar.extract(item, temp, set_attrs=True)
        folder = Path(temp) / "TeleOS-Universal-linux-x64"
        subprocess.run([sys.executable, "-I", "-B", "tools/check_preview.py", folder,
                        record["inventorySha256"]], cwd=app, check=True)
        manifest = read(folder / "resources/build.json")
        check(manifest["contract"] == read(app / "contract.lock.json")["revision"] and
              manifest["target"]["id"] == "linux-x64" and
              (folder / "Settings/Contributor.conf").read_bytes() == b"0\n",
              "package metadata mismatch")
        check(manifest.get("controller", {}).get("mode", "keyboard") == variant,
              "wrong controller variant")
        verify_channel(app, folder, manifest, record["channelHelper"])
        for name in ("LICENSE", "LICENSES.chromium.html", "resources/app/NOTICE",
                     "resources/presentation/NOTICE", "resources/presentation/LICENSE",
                     "resources/resources/Starter/CometRun/NOTICE", "resources/NOTICES.txt"):
            check((folder / name).stat().st_size > 0, "missing package notice")
        if variant != "keyboard":
            check(sha(folder / "resources/host/pads/helper.json") == record["helper"] and
                  sha(folder / "resources/host/pads/LICENSE.txt") ==
                  read(app / "reference/sdl.json")["licenseSha256"], "helper drift")
        yield folder


def verify_preview(app, path, variant, record):
    with checked_preview(app, path, variant, record):
        pass


def package(dest, proposed=None):
    commit = source()
    app, _, info = resolve(proposed=proposed)
    with tempfile.TemporaryDirectory(dir=private(LOCAL / "tmp")) as tmp:
        files = mirror()
        files.update({p.name: p for p in runtimes(app)})
        files["universal.tar"] = archive(app, Path(tmp))
        files["node.tar.xz"] = seed(next(name for name in SEED if name.startswith("node-v")))
        # Three emulated desktop runs, native helpers and source-change tests.
        builder("package", files, dest, timeout=9000)
    variants = index_packages(dest)
    for name, record in variants.items():
        verify_preview(app, dest / (name + ".tar.gz"), name, record)
    check(commit == source(), "Boot revision changed during packaging")
    result = (dest / "virtual-test").read_text().strip()
    check(result in ("passed", "failed"), "missing virtual helper result")
    variants["virtual"]["helperTest"] = result
    write(dest / "previews.json", dict(bootRevision=commit, upstream=info, variants=variants))
    return variants


def base(dest):
    commit = source()
    builder("base", mirror(), dest)
    check(commit == source(), "Boot revision changed during Debian build")
    write(dest / "base.json", {"bootRevision": commit, "archives": sha(PLAN),
                               "base": sha(dest / "base.tar"), "packages": sha(dest / "packages.tsv")})


def table(path):
    return dict(row.split("\t") for row in path.read_text().splitlines())


def builder_info():
    flags = common(BUILDER_MIB)
    return {
        "distribution": "Debian 13.8 trixie", "architecture": "amd64",
        "machine": "q35", "cpu": flags[flags.index("-cpu") + 1],
        "memoryMiB": BUILDER_MIB, "vCPUs": int(flags[flags.index("-smp") + 1]),
        "acceleration": flags[flags.index("-accel") + 1],
        "cloudImage": SEED["builder.qcow2"][0].split("/")[-1],
        "cloudSha512": SEED["builder.qcow2"][1],
        "kernelPackage": next(key for key in SEED if key.startswith("linux-image-")),
        "node": next(key for key in SEED if key.startswith("node-v")),
        "ovmfSha256": SEED["ovmf.deb"][1],
    }


def image(dest, base_dir, previews, variant, policy=None):
    commit = source()
    check(variant in ("keyboard", "devices"), "virtual pads are test-only")
    app, _, upstream = resolve()
    inputs = read(previews / "previews.json")
    check(inputs["upstream"] == upstream, "preview inputs differ from current lock")
    selected = inputs["variants"][variant]
    package_path = previews / (variant + ".tar.gz")
    verify_preview(app, package_path, variant, selected)
    base_record = read(base_dir / "base.json")
    check(base_record["archives"] == sha(PLAN) and base_record["base"] == sha(base_dir / "base.tar")
          and base_record["packages"] == sha(base_dir / "packages.tsv"), "Debian root changed")
    packages = table(base_dir / "packages.tsv")
    kernel, = (name for name in packages if name.startswith("linux-image-6."))
    lock = read(LOCK)
    record = {
        "format": 2, "product": "TeleOS Boot", "version": lock["version"],
        "developerPreview": lock["preview"], "build": lock["build"], "bootRevision": commit,
        "upstream": upstream, "architecture": "amd64", "firmware": "x86-64 UEFI",
        "variant": variant, "preview": selected, "packageRevision": inputs["bootRevision"],
        "builder": builder_info(), "notices": "licenses.txt",
        "debian": {"codename": "trixie", "kernel": kernel, "packages": packages,
                   "indexes": {name: pair[1] for name, pair in SEED.items() if name in ("main.xz", "security.xz", "non-free-firmware.xz")},
                   "packageListSha256": base_record["packages"], "archiveListSha256": sha(PLAN),
                   "baseRevision": base_record["bootRevision"], "seedSha256": sha(ROOT / "builder/seed.json")},
    }
    record["libraryBaseline"] = lock["libraryBaseline"]
    if policy is not None:
        import console_update
        record["consoleUpdates"] = console_update.release.policy(policy)
    with tempfile.TemporaryDirectory(dir=private(LOCAL / "tmp")) as tmp:
        temp = Path(tmp)
        write(temp / "record.json", record)
        (temp / "archive.sha256").write_text(selected["archiveSha256"])
        (temp / "inventory.sha256").write_text(selected["inventorySha256"])
        files = mirror()
        files.update({"image": ROOT / "image", "NOTICE": ROOT / "NOTICE", "LICENSE": ROOT / "LICENSE",
                      "preview.tar.gz": package_path, "universal.tar": archive(app, temp),
                      "base.tar": base_dir / "base.tar", "packages.tsv": base_dir / "packages.tsv",
                      **{name: temp / name for name in ("record.json", "archive.sha256", "inventory.sha256")}})
        builder("iso", files, dest)
    check(record == read(dest / "record.json") and source() == commit, "build input drift")
    check((dest / (ISO + ".sha256")).read_text() == sha(dest / ISO) + "  " + ISO + "\n",
          "ISO changed in transit")
    manifest = {**record, "artifacts": {path: sha(dest / path) for path in SIDECARS},
                "iso": ISO, "bytes": (dest / ISO).stat().st_size}
    write(dest / "manifest.json", manifest)
    print(dest / ISO, sha(dest / ISO), flush=True)
    return manifest
