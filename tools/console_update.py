"""Prepare a reviewable, unsigned, ISO-specific console payload. No signing keys."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import candidate
from inputs import ROOT, LOCAL, check, read, resolve, sha, write
import vm

sys.path.insert(0, str(ROOT / "image/session"))
import console_release as release


def local_file(name, limit):
    path = Path(name).absolute()
    check(path.resolve() == path and LOCAL in path.parents and path.is_file() and path.stat().st_nlink == 1
          and 0 < path.stat().st_size <= limit, "expected a small, direct file inside Boot .local")
    return path


def load_policy(name):
    return release.policy(read(local_file(name, 2048)))


def openssl():
    # A macOS host may have LibreSSL first and OpenSSL later on PATH.
    for directory in os.get_exec_path():
        executable = shutil.which("openssl", path=directory) if Path(directory).is_absolute() else None
        if executable:
            version = subprocess.check_output([executable, "version"], timeout=5)
            if re.match(rb"OpenSSL [3-9]\.", version):
                return executable


def verify_file(image, name):
    file = local_file(name, release.LIMIT)
    check(file.name == "TeleOS-Boot.tbu", "expected a TeleOS-Boot.tbu file")
    program = openssl()
    check(program, "the offline update check needs OpenSSL 3 or later on PATH")
    record = read(image / "record.json")
    check(record.get("consoleUpdates"), "this image has no Boot console update key")
    variant = record["variant"]
    original, _, _ = resolve(proposed=record["upstream"]["universal"])
    archive = image / "packages" / (variant + ".tar.gz")
    with candidate.checked_preview(original, archive, variant, record["preview"]) as base:
        data = file.read_bytes()
        reviewed = release.review(data, record, base, openssl=program)
    return {"iso": record["upstream"]["universalBuild"], "update": reviewed.build,
            "sha256": release.digest(data), "console": reviewed.commit,
            "online": bool(record["consoleUpdates"]["url"])}


def delta(record, base, target, upstream, source):
    """Prove all new archive bytes can be reproduced from the permitted edits."""
    before = read(base / release.INDEX)["members"]
    after = read(target / release.INDEX)["members"]
    check(set(before) == set(after), "the console file list changed, build a new ISO")
    changes = {}
    for name, old in before.items():
        if old == after[name] or name in release.GENERATED:
            continue
        check(release.eligible(name), f"{name} changed, build a new ISO")
        data = (target / name).read_bytes()
        check(data == (source / name.removeprefix("resources/app/")).read_bytes(),
              "the packaged edit differs from the reviewed source")
        changes[name] = release.encode(data)
    fields = dict(release.identity(record), version=upstream["version"], build=upstream["universalBuild"],
                  commit=upstream["universal"], inventory=sha(target / release.INDEX), changes=changes)
    body = release.payload(fields)
    release.reconstruct(body, record, base)
    return body, {**fields, "changes": sorted(changes), "bytes": len(body), "payloadSha256": release.digest(body)}


def prepare(image, packages):
    vm.verify_iso(image)
    record = read(image / "record.json")
    check(record.get("consoleUpdates"), "the ISO needs an update policy")
    release.policy(record["consoleUpdates"])
    variant = record["variant"]
    index = read(local_file(packages / "previews.json", 65536))
    original, _, initial = resolve(proposed=record["upstream"]["universal"])
    source, _, upstream = resolve(proposed=index["upstream"]["universal"])
    check(record["upstream"] == initial and index["upstream"] == upstream, "wrong source for reviewed package")
    new = index["variants"][variant]
    name = variant + ".tar.gz"
    with candidate.checked_preview(original, image / "packages" / name, variant, record["preview"]) as base, \
            candidate.checked_preview(original, packages / name, variant, new) as target:
        body, summary = delta(record, base, target, upstream, source)
    dest = candidate.stage("console-update")
    (dest / "console.payload").write_bytes(body)
    write(dest / "review.json", summary)
    return {"directory": str(dest), "signed": False, **summary}
