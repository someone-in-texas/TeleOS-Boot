#!/usr/bin/env python3
"""Build and test an isolated TeleOS Boot candidate."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
import inputs
import machine
import debian
import candidate
import vm
import media
import evidence
import translated
import workflow
import console_update


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("doctor")
    fetch = actions.add_parser("fetch")
    fetch.add_argument("--sources-only", action="store_true")
    fetch.add_argument("--translated", action="store_true", help="also download optional Apple Silicon test inputs")
    package = actions.add_parser("package")
    package.add_argument("--for-update", metavar="COMMIT", help="package a reviewed cached Universal revision")
    delta = actions.add_parser("prepare-update", help="make an unsigned console update for independent signing")
    delta.add_argument("--image", metavar="FOLDER", required=True)
    delta.add_argument("--packages", metavar="FOLDER", required=True)
    actions.add_parser("base")
    actions.add_parser("compare-pin").add_argument("commit")
    verify = actions.add_parser("verify")
    verify.add_argument("--quick", action="store_true")
    verify.add_argument("--sources-only", action="store_true", help="check the public source contract without archives")
    build = actions.add_parser("build", help="make a new verified ISO from cached inputs")
    build.add_argument("--variant", choices=("devices", "keyboard"), default="devices")
    build.add_argument("--update-policy", metavar="FILE", help="pin a Boot console public key and optional HTTPS URL")
    build.add_argument("--translated", action="store_true", help="also run the separate Apple Silicon smoke guest")
    rebuild = actions.add_parser("rebuild", help="build again and compare against the same revision")
    rebuild.add_argument("--image", metavar="FOLDER")
    rebuild.add_argument("--translated", action="store_true")
    actions.add_parser("use", help="choose an existing verified ISO").add_argument("folder")
    clean = actions.add_parser("clean", help="remove a single completed synthetic VM test directory")
    clean.add_argument("--run", required=True, metavar="BASENAME")
    disks = actions.add_parser("media", help="create new disposable test disks under Boot .local")
    disks.add_argument("name")
    disks.add_argument("--fixtures", action="store_true")
    disks.add_argument("--update", metavar="FILE", help="include a local signed update on a new VM test volume")
    copy = actions.add_parser("snapshot", help="copy a powered-off local test volume and its sentinels")
    copy.add_argument("name")
    copy.add_argument("destination")
    copy.add_argument("--upgrade-from-6", action="store_true",
                      help="allow the 3.0.3 image to open this new copy of a build 6 volume")
    player = actions.add_parser("boot", help="open a visible UEFI session, offline by default")
    player.add_argument("--image", metavar="FOLDER", help="use a specific local candidate")
    player.add_argument("--portable", metavar="NAME", help="use a purpose-created experimental VM volume")
    player.add_argument("--usb", action="store_true", help="present the ISO as read-only USB storage")
    player.add_argument("--mute", action="store_true", help="omit the virtual sound card")
    player.add_argument("--network", action="store_true", help="attach an emulated wired adapter with outbound NAT")
    player.add_argument("--check", action="store_true", help="verify visible Home, focus, exit and guest shutdown")
    tests = actions.add_parser("test", help="run offline graphical checks in fresh UEFI guests")
    tests.add_argument("--suite", choices=evidence.SUITES, default="console")
    tests.add_argument("--image", metavar="FOLDER")
    tests.add_argument("--previous", metavar="FOLDER", help="earlier Boot build for an upgrade test on a copy")
    tests.add_argument("--update", metavar="FILE", help="signed console update for an offline three-boot check")
    smoke = actions.add_parser("smoke", help="additional package checks using installed Rosetta for Linux")
    smoke.add_argument("--translated", required=True, action="store_true")
    smoke.add_argument("--image", metavar="FOLDER")
    args = parser.parse_args()
    if args.action == "doctor":
        info = workflow.doctor()
    elif args.action == "build":
        policy = console_update.load_policy(args.update_policy) if args.update_policy else None
        info = workflow.run(args.variant, translate=args.translated, policy=policy)
    elif args.action == "prepare-update":
        info = console_update.prepare(vm.directory(args.image), vm.directory(args.packages))
    elif args.action == "rebuild":
        info = workflow.run(None, again=vm.select(args.image), translate=args.translated)
    elif args.action == "use":
        info = workflow.select(vm.directory(args.folder))
    elif args.action == "clean":
        info = workflow.remove_run(args.run)
    elif args.action == "media":
        info = media.create(args.name, args.fixtures, update=args.update)
    elif args.action == "snapshot":
        info = media.snapshot(args.name, args.destination, from_six=args.upgrade_from_6)
    elif args.action == "boot":
        if args.check:
            inputs.check(not args.portable, "automated checks never use an existing player volume")
            inputs.check(not args.network, "automated checks stay offline")
            info = evidence.test(vm.select(args.image), usb=args.usb)
        else:
            info = vm.interactive(vm.select(args.image), args.usb, not args.mute, args.portable, args.network)
    elif args.action == "test":
        previous = vm.select(args.previous) if args.previous else None
        info = evidence.suite(vm.select(args.image), args.suite, previous, update=args.update)
    elif args.action == "smoke":
        folder = vm.select(args.image)
        vm.verify_iso(folder)
        dest = candidate.stage("translated")
        info = translated.smoke(folder / "debian", folder / "packages", dest)
        inputs.check(all(row["result"] == "passed" for row in info["variants"].values()), "inspect " + str(dest))
    elif args.action == "fetch":
        inputs.check(not (args.sources_only and args.translated), "choose full fetch with --translated")
        app, _, info = inputs.resolve(fetch=True)
        if not args.sources_only:
            inputs.runtimes(app, fetch=True)
            for key in machine.SEED:
                machine.seed(key, fetch=True)
            debian.mirror(fetch=True)
            if args.translated:
                translated.dependencies(fetch=True)
    elif args.action in ("base", "package"):
        dest = candidate.stage(args.action)
        if args.action == "base":
            candidate.base(dest)
        else:
            candidate.package(dest, args.for_update)
        info = {"output": str(dest)}
    elif args.action == "compare-pin":
        _, _, old = inputs.resolve()
        _, _, new = inputs.resolve(fetch=True, proposed=args.commit)
        info = {k: {"current": old[k], "proposed": new[k]} for k in old if old[k] != new[k]}
    else:
        info = workflow.verify(args.quick, args.sources_only)
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Boot stopped — {exc}")
