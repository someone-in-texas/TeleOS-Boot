"""Opt-in Linux package checks on Apple Silicon. Never a player boot."""
import gzip
import json
import lzma
import platform
import subprocess
import tarfile
import tempfile
from pathlib import Path

from inputs import LOCAL, ROOT, CACHE, check, download, private, read, resolve, sha, write
from machine import extract_deb, public, seed
from debian import mirror
import candidate

APPLE = ROOT / "apple"
FILES = read(APPLE / "inputs.json")
KERNEL = "6.12.117+deb13-cloud-arm64"


def dependencies(fetch=False):
    packages = {}
    for name, (url, digest) in FILES.items():
        path = download(name, url, digest) if fetch else CACHE / name
        check(path.resolve() == path and path.is_file() and sha(path) == digest,
              "check optional ARM inputs with python3 boot.py fetch --translated")
        if name.endswith(".deb"):
            packages[name.split("_")[0]] = path
    check(FILES["arm64.xz"][1] in seed("InRelease").read_text(), "ARM index mismatch")
    expected = {url.split("/debian/")[-1]: digest for name, (url, digest) in FILES.items()
                if name.endswith(".deb")}
    with lzma.open(CACHE / "arm64.xz") as archive:
        for block in archive.read().split(b"\n\n"):
            if b"\nFilename: " in block:
                name = block.split(b"\nFilename: ", 1)[1].split(b"\n", 1)[0].decode("ascii")
                if name in expected:
                    digest = block.split(b"\nSHA256: ", 1)[1].split(b"\n", 1)[0].decode("ascii")
                    check(digest == expected.pop(name), "ARM package mismatch")
    check(not expected, "ARM packages missing from release")
    return packages


def prepare(work):
    check(platform.system() == "Darwin" and platform.machine() == "arm64",
          "--translated requires an Apple Silicon developer Mac")
    packages = dependencies()
    subprocess.run(["/usr/bin/swiftc", "-module-cache-path", private(LOCAL / "swift-cache"),
                    APPLE / "Guest.swift", "-o", "guest"], cwd=work, check=True, timeout=240)
    subprocess.run(["/usr/bin/codesign", "--force", "-s", "-", "--entitlements",
                    APPLE / "guest.plist", "guest"], cwd=work, check=True, timeout=30)
    subprocess.run(["./guest", "--check"], cwd=work, check=True, timeout=30)
    extract_deb(packages["busybox-static"], {"./usr/bin/busybox": work / "busybox"})
    modules = f"./usr/lib/modules/{KERNEL}/kernel/"
    extract_deb(packages["linux-image-" + KERNEL], {
        "./boot/vmlinuz-" + KERNEL: work / "Image",
        modules + "drivers/block/virtio_blk.ko.xz": work / "disk.ko",
        modules + "fs/binfmt_misc.ko.xz": work / "binfmt.ko"})
    image = work / "Image"
    if image.read_bytes()[:2] == b"\x1f\x8b":
        image.write_bytes(gzip.decompress(image.read_bytes()))
    (work / "init").write_bytes((APPLE / "init").read_bytes())
    for name in ("busybox", "init"):
        (work / name).chmod(0o755)
    with (work / "initrd").open("xb") as out:
        subprocess.run(["cpio", "-o", "-H", "newc"], cwd=work, input=b"init\nbusybox\ndisk.ko\nbinfmt.ko\n",
                       stdout=out, check=True)


def parse(output, variant, upstream):
    # Require both upstream success and the wrapper's post-run inventory check.
    check("TRANSLATED SMOKE PASSED" in output and "console check passed" in output,
          "translated preview failed")
    prefix = "TELEOS_CONSOLE "
    line, = [line for line in output.splitlines() if line.startswith(prefix)]
    fields = json.loads(line[len(prefix):])
    check(fields["id"] == upstream["starter"]["id"] and fields["runtime"]["arch"] == "x64"
          and fields["runtime"]["electron"] == upstream["electron"]
          and all(fields.get(key) is True for key in ("home", "liveFlight", "resume", "isolated", "saveData",
                                                       "channelMarkers", "pinnedGame", "pinnedUpdates",
                                                       "sourceReview")),
          "unexpected smoke result")
    if variant == "virtual":
        check("VIRTUAL HELPER PASSED" in output and fields["virtualControllers"] is True and
              fields.get("padInstalls") is True,
              "missing virtual helper result")
    return fields


def smoke(base, package, dest):
    revision = candidate.source()
    app, _, upstream = resolve()
    check(read(base / "base.json")["base"] == sha(base / "base.tar"), "Debian root changed")
    record = read(package / "previews.json")
    check(record["upstream"] == upstream, "preview input drift")
    manifest = {"execution": "virtualized ARM Linux, Rosetta x86-64, Xvfb",
                "bootRevision": revision, "kernel": KERNEL, "variants": {}}
    private(dest)
    with tempfile.TemporaryDirectory(dir=private(LOCAL / "tmp")) as tmp:
        work = Path(tmp)
        prepare(work)
        xvfb, = [p for p in mirror().values() if p.name.startswith("xvfb_")]
        common = {"base.tar": base / "base.tar", "check": APPLE / "check",
                  "universal.tar": candidate.archive(app, work), "xvfb.deb": xvfb}
        for variant in ("keyboard", "devices", "virtual"):
            print("Testing translated Linux package", variant, dest, flush=True)
            info = record["variants"][variant]
            archive = package / (variant + ".tar.gz")
            candidate.verify_preview(app, archive, variant, info)
            (work / "archive").write_text(info["archiveSha256"])
            (work / "inventory").write_text(info["inventorySha256"])
            files = {**common, "preview.tar.gz": archive, "archive": work / "archive",
                     "inventory": work / "inventory"}
            if variant == "virtual":
                files["node.tar.xz"] = seed("node-v24.24.0-linux-x64.tar.xz")
            with tarfile.open(work / "input.tar", "w", format=tarfile.GNU_FORMAT) as tar:
                for key, source in files.items():
                    tar.add(source, key, filter=public)
            log = dest / (variant + ".log")
            result = dict(archiveSha256=info["archiveSha256"], inventorySha256=info["inventorySha256"],
                          result="failed")
            manifest["variants"][variant] = result
            try:
                with log.open("xb") as out:
                    subprocess.run(["./guest"], cwd=work, timeout=500, check=True,
                                   stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
                fields = parse(log.read_text(errors="replace"), variant, upstream)
                write(dest / (variant + ".json"), fields)
                result.update(result="passed", evidenceSha256=sha(dest / (variant + ".json")))
            except (ValueError, subprocess.SubprocessError, KeyError):
                print("Check failed, inspect", log, flush=True)
            write(dest / "translated.json", manifest)
    check(candidate.source() == revision, "Boot revision changed during translated checks")
    return manifest
