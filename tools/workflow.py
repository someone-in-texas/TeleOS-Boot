"""Run a recipe from clean inputs and compare independent products offline."""
import os
import platform
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import candidate
import debian
import inputs
import machine
import translated
import vm
from inputs import ROOT, LOCAL, LOCK, CACHE, check, git, private, read, sha, write

BUILD_SPACE_GIB = 12


def verify(quick=False, sources_only=False):
    if not sources_only:
        inputs.runtimes(inputs.resolve()[0])
        if not quick:
            for key in machine.SEED:
                machine.seed(key)
            debian.mirror()
    info = inputs.verify(not quick)
    subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"],
                   cwd=ROOT, check=True)
    return info


def doctor():
    """Read-only inspection. Print incomplete prerequisites together on fresh clones."""
    lock = read(LOCK)
    missing = []
    versions = {}
    for program in ("git", "python3", "node", "curl", "cpio", "tesseract"):
        if not shutil.which(program):
            missing.append(program)
        else:
            proc = subprocess.run([program, "--version"], text=True, capture_output=True, timeout=15)
            versions[program] = (proc.stdout or proc.stderr).splitlines()[0]
    acceleration = "unavailable"
    try:
        flags = machine.common(machine.BUILDER_MIB)
        acceleration = flags[flags.index("-accel") + 1]
        versions["qemu"] = subprocess.check_output([*machine.qemu(), "--version"],
                                                   timeout=15, text=True).splitlines()[0]
    except (OSError, ValueError, subprocess.SubprocessError):
        missing.append("qemu-system-x86_64")
    try:
        boot = git(ROOT, "rev-parse", "HEAD")
    except (OSError, subprocess.SubprocessError):
        boot = "unavailable"
    free = shutil.disk_usage(ROOT).free // 2**30
    if free < BUILD_SPACE_GIB:
        missing.append(f"allow {BUILD_SPACE_GIB} GiB free per clean build")
    upstream = dict(universal=lock["universal"], platform="from Universal contract.lock.json")
    try:
        app, _, upstream = inputs.resolve()
        inputs.runtimes(app)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        missing.append(str(exc))
    archive_count = sum(not (CACHE / Path(name).name).is_file() for name in
                        debian.PLAN.read_text().splitlines())
    seed = [key for key in machine.SEED if not (CACHE / key).is_file()]
    if archive_count or seed:
        missing.append("run python3 boot.py fetch")
    return {
        "host": platform.system() + " " + platform.machine(), "freeGiB": free,
        "builder": f"Debian 13.8 amd64, 4 vCPUs, {machine.BUILDER_MIB} MiB", "acceleration": acceleration,
        "player": "Debian trixie amd64, q35, 4 vCPUs, 6 GiB, x86-64 OVMF",
        "tools": versions, "bootRevision": boot, "version": lock["version"], "build": lock["build"],
        "upstream": upstream, "expectedDownloads": "About 1.2 GiB plus source checkouts",
        "missingSeed": seed, "missingDebs": archive_count, "missing": missing,
        "optionalTranslatedChecks": "Apple Silicon with Swift, Virtualization and installed Linux Rosetta",
    }


def select(folder, *, initial=False):
    digest = vm.verify_iso(folder)
    marker = LOCAL / "current.json"
    choice = {"folder": str(folder.relative_to(LOCAL)), "sha256": digest}
    if initial and (marker.exists() or marker.is_symlink()):
        return False
    check(not marker.is_symlink(), "linked selection file")
    # A failed write cannot invalidate the last selection.
    with tempfile.TemporaryDirectory(dir=private(LOCAL / "tmp")) as tmp:
        stage = Path(tmp) / "next"
        write(stage, choice)
        os.replace(stage, marker)
    return choice


def remove_run(name):
    """Remove a single, finished synthetic graphical run, never a build or a volume."""
    check(re.fullmatch(r"\d{8}T\d{6}Z-check-[a-z]+-[a-z0-9_]{8}", name), "use a check run basename")
    run = LOCAL / "runs" / name
    report = run / "test.json"
    check(run.resolve() == run and run.is_dir() and not (run / "qmp").exists()
          and report.is_file() and not report.is_symlink() and not (run / vm.ISO).exists(),
          "expected an inactive local check")
    data = read(report)
    check(data.get("result") in ("passed", "failed") and
          name.split("-")[2] == data.get("case") and candidate.DIGEST.fullmatch(data.get("image", "")),
          "expected a completed graphical test")
    check(not any(p.is_symlink() or not p.is_file() for p in run.iterdir()),
          "unexpected contents in test folder")
    for path in run.iterdir():
        path.unlink()
    run.rmdir()
    return {"removed": name}


def contents(file):
    rows = {}
    for row in file.read_text().splitlines():
        digest, name = row.lstrip("\\").split("  ", 1)
        check(candidate.DIGEST.fullmatch(digest) and name not in rows, "invalid file inventory")
        rows[name] = digest
    check(rows, "empty file inventory")
    return rows


def changes(left, right):
    return sorted(key for key in left.keys() | right.keys() if left.get(key) != right.get(key))


def compare(first, other):
    before, after = vm.verify_iso(first), vm.verify_iso(other)
    records = [read(p / "manifest.json") for p in (first, other)]
    for key in ("bootRevision", "variant", "upstream", "builder", "version", "build"):
        check(records[0][key] == records[1][key], "different rebuild inputs " + key)
    libraries = [read(p / "packages/previews.json")["variants"] for p in (first, other)]
    previews = {key: changes(libraries[0][key], libraries[1][key]) for key in libraries[0]}
    altered = changes(*(contents(p / "files.sha256") for p in (first, other)))
    components = changes(*(contents(p / "components.sha256") for p in (first, other)))
    sidecars = changes(records[0]["artifacts"], records[1]["artifacts"])
    result = {"original": before, "rebuilt": after, "identicalISO": before == after,
              "differentVariantFields": previews, "differentSidecars": sidecars,
              "differentComponents": components, "differentFiles": altered,
              "samePackages": "packages.tsv" not in sidecars,
              "sameNotices": "licenses.txt" not in sidecars,
              "sameInventories": all("inventorySha256" not in keys for keys in previews.values())}
    write(other / "comparison.json", result)
    return result


def run(variant, *, again=None, translate=False, policy=None):
    revision = candidate.source()
    if again:
        vm.verify_iso(again)
        reference = read(again / "manifest.json")
        check(reference["format"] == 2 and reference["bootRevision"] == revision,
              "rebuild from the exact original Boot revision")
        variant = reference["variant"]
        policy = reference.get("consoleUpdates")
    check(variant in ("devices", "keyboard"), "choose a player variant")
    check(shutil.disk_usage(ROOT).free >= BUILD_SPACE_GIB * 2**30, f"allow {BUILD_SPACE_GIB} GiB free")
    machine.qemu()
    if translate:
        translated.dependencies()
        check(platform.system() == "Darwin" and platform.machine() == "arm64",
              "optional translated smoke requires Apple Silicon")
    lock = read(LOCK)
    dest = candidate.stage(f"boot-{lock['version']}-b{lock['build']}-{variant}")
    print("Candidate", dest, flush=True)
    status = {"bootRevision": revision, "variant": variant, "completed": [], "result": "untested",
              "qemu": subprocess.check_output([*machine.qemu(), "--version"], text=True).splitlines()[0]}

    def step(name, fn, *args):
        status["step"] = name
        write(dest / "build.json", status)
        result = fn(*args)
        check(candidate.source() == revision, "Boot revision changed during " + name)
        status["completed"].append(name)
        return result

    base, packages = dest / "debian", dest / "packages"
    try:
        step("verify", verify)
        variants = step("package", candidate.package, packages)
        status["linuxSmoke"] = {k: v["smoke"] for k, v in variants.items()}
        status["virtualHelper"] = variants["virtual"]["helperTest"]
        step("debian", candidate.base, base)
        if translate:
            report = step("translated", translated.smoke, base, packages, dest / "translated")
            status["translatedSmoke"] = {k: v["result"] for k, v in report["variants"].items()}
        step("assemble", candidate.image, dest, base, packages, variant, policy)
        status["sha256"] = step("readback", vm.verify_iso, dest)
        if again:
            diff = step("compare", compare, again, dest)
            status["identicalISO"] = diff["identicalISO"]
            check(diff["samePackages"] and diff["sameNotices"] and diff["sameInventories"],
                  "package, license or inventory drift, inspect comparison.json")
        status["result"] = "assembled"
        status["selected"] = bool(select(dest, initial=True))
    except Exception as error:
        status.update(result="failed", failure=str(error))
        raise
    finally:
        write(dest / "build.json", status)
    if ("failed" in status["linuxSmoke"].values() or status["virtualHelper"] != "passed" or
            "failed" in status.get("translatedSmoke", {}).values()):
        print("Some package checks failed. See build.json and the private logs.", flush=True)
    return {**status, "directory": str(dest), "iso": str(dest / vm.ISO)}
