"""Resolve only clean, dedicated public checkouts. Never inspect a player's installation."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
CACHE = LOCAL / "cache"
OWNER = "https://github.com/someone-in-texas/"
UNIVERSAL = OWNER + "TeleOS-Universal"
PLATFORM = OWNER + "TeleOS-Platform"
LOCK = ROOT / "sources.lock.json"


def check(value, message):
    if not value:
        raise ValueError(message)


def sha(path, algorithm="sha256"):
    result = hashlib.new(algorithm)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def private(path):
    check(path.is_absolute() and path.resolve() == path and LOCAL in path.parents,
          "expected a private Boot directory without symlinks")
    path.mkdir(exist_ok=True, parents=True, mode=0o700)
    return path


def git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return subprocess.check_output(["git", "--no-optional-locks", "-C", root,
                                    "-c", "core.hooksPath=/dev/null", *args],
                                   env=env, text=True).rstrip("\n")


def revision(value):
    check(isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value),
          "expected a full lower-case commit ID")
    return value


def tree(root, commit):
    """Compare every file, including ignored extras, with the pinned Git tree."""
    entries = {}
    for line in git(root, "ls-tree", "-rz", commit).split("\0"):
        if not line:
            continue
        details, path = line.split("\t", 1)
        mode, kind, oid = details.split()
        check(kind == "blob" and mode in ("100644", "100755"), "unsafe Git entry " + path)
        entries[path] = mode, oid
    for directory, dirs, files in os.walk(root):
        if Path(directory) == root:
            dirs.remove(".git")
        for name in dirs:
            check(not (Path(directory) / name).is_symlink(), "linked source directory")
        for name in files:
            path = Path(directory) / name
            rel = path.relative_to(root).as_posix()
            check(rel in entries and path.is_file() and not path.is_symlink() and
                  path.stat().st_nlink == 1, "unexpected source file " + rel)
            mode, oid = entries.pop(rel)
            data = path.read_bytes()
            actual = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
            check(oid == actual and bool(path.stat().st_mode & 0o111) == (mode == "100755"),
                  "changed source file " + rel)
    check(not entries, "missing committed source files")


def checkout(url, commit, fetch=False):
    name = url.split("/")[-1] + "-" + revision(commit)
    path = LOCAL / "sources" / name
    check(path.resolve() == path, "linked source checkout")
    if fetch and not path.exists():
        private(path.parent)
        with tempfile.TemporaryDirectory(dir=path.parent) as temp:
            dest = Path(temp) / "source"
            git(path.parent, "init", "-q", str(dest))
            git(dest, "remote", "add", "origin", url + ".git")
            git(dest, "fetch", "-q", "--no-tags", "--depth=1", "origin", commit)
            git(dest, "checkout", "-q", "--detach", commit)
            dest.rename(path)
    check((path / ".git").is_dir() and not (path / ".git").is_symlink(),
          f"missing isolated {name}, run python3 boot.py fetch")
    check(git(path, "rev-parse", "--show-toplevel") == str(path) and
          git(path, "rev-parse", "HEAD") == commit, "wrong root or commit in " + name)
    for flag in ([], ["--push"]):
        check(git(path, "remote", "get-url", *flag, "--all", "origin") == url + ".git",
              "unexpected upstream identity in " + name)
    check(not git(path, "status", "--porcelain", "--ignored", "--untracked-files=all"),
          "modified, staged or ignored inputs in " + name)
    tree(path, commit)
    return path


def contract(universal, platform, actual):
    lock = read(universal / "contract.lock.json")
    check(lock["format"] == 1 and lock["upstream"] == PLATFORM and
          revision(lock["revision"]) == actual, "Platform contract revision mismatch")
    for root in (universal / "vendor", platform):
        found = {f.relative_to(root).as_posix(): sha(f) for f in (root / "contract").rglob("*")
                 if f.is_file() and not f.is_symlink()}
        check(found and found == lock["files"], "Platform contract inventory mismatch")
    return lock["revision"]


def verify_library(app, baseline, lock):
    """A newer console must not silently change the Portable volume format."""
    library = lock["libraryBaseline"]
    package = read(baseline / "package.json")
    check(type(library["universalBuild"]) is int and
          0 < library["universalBuild"] <= lock["universalBuild"] and
          (package["version"], package["teleosBuild"]) == (lock["version"], library["universalBuild"]),
          "wrong library baseline version or build")
    protected = ("contract.lock.json", "vendor", "native", "Settings", "reference", "src/saves",
                 "src/runtime", "src/console/storage.cjs", "src/updates", "src/packages")
    # Compare tree IDs, modes and paths across the two verified shallow clones.
    expected = git(baseline, "ls-tree", "HEAD", "--", *protected)
    check(len(expected.splitlines()) == len(protected) and
          git(app, "ls-tree", "HEAD", "--", *protected) == expected,
          "library or package contracts changed, review Portable compatibility")


def resolve(fetch=False, proposed=None):
    lock = read(LOCK)
    check(lock["format"] == 1 and type(lock["build"]) is int and lock["build"] > 0,
          "invalid Boot lock")
    commit = revision(proposed if proposed is not None else lock["universal"])
    app = checkout(UNIVERSAL, commit, fetch)
    if commit == lock["universal"]:
        baseline = checkout(UNIVERSAL, revision(lock["libraryBaseline"]["universal"]), fetch)
        verify_library(app, baseline, lock)
    ref = read(app / "contract.lock.json")
    check(ref["upstream"] == PLATFORM, "unexpected Platform source")
    platform = checkout(PLATFORM, ref["revision"], fetch)
    contract(app, platform, git(platform, "rev-parse", "HEAD"))
    package = read(app / "package.json")
    if proposed is None:
        check((package["version"], package["teleosBuild"]) ==
              (lock["version"], lock["universalBuild"]), "Universal version/build drift")
    check((app / "Settings/Contributor.conf").read_bytes() == b"0\n" and
          not (app / "Settings/Contributor.local.conf").exists(), "unsafe contributor settings")
    starter = read(app / "reference/comet-starter.json")
    check(sha(app / "reference/CometRun.tar") == starter["release"]["sha256"], "starter drift")
    for path in ["NOTICE", "LICENSE", "reference/mac/home/NOTICE", "reference/mac/home/LICENSE"]:
        check((app / path).stat().st_size, "missing upstream notice")
    info = {"universal": commit, "version": package["version"], "universalBuild": package["teleosBuild"],
            "platform": ref["revision"], "contractSha256": sha(app / "contract.lock.json"),
            "electron": read(app / "targets.json")["electron"],
            "sdl": read(app / "reference/sdl.json")["version"],
            "starter": {"id": starter["id"], **starter["release"]}}
    return app, platform, info


def verify(full=True):
    app, platform, info = resolve()
    subprocess.run([sys.executable, "-I", "-B", "tools/resources.py", "validate",
                    "--verify-source", platform], cwd=app, check=True)
    if full:
        for action in ("verify", "release"):
            subprocess.run([sys.executable, "-B", "teleos.py", action], cwd=platform,
                           env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), check=True)
    return info


def download(name, url, digest, algorithm="sha256"):
    check(Path(name).name == name and url.startswith("https://"), "invalid dependency")
    target = private(CACHE) / name
    check(not target.is_symlink(), "linked cache input")
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=CACHE) as temp:
            part = Path(temp) / name
            curl = ["curl", "-q", "-fsSL", "--proto", "=https", "--retry", "3",
                    "--max-time", "600", "-o", part]
            try:
                subprocess.run([*curl, url], check=True)
            except subprocess.CalledProcessError:
                # Older packages expire from mirrors. Never retry a digest
                # mismatch and never silently change the selected timestamp.
                prefix = "https://deb.debian.org/"
                if not url.startswith(prefix) or "/pool/" not in url:
                    raise
                repo, path = url[len(prefix):].split("/", 1)
                check(repo in ("debian", "debian-security"), "unknown Debian archive")
                fallback = f"https://snapshot.debian.org/archive/{repo}/20261230T050000Z/{path}"
                subprocess.run([*curl, fallback], check=True)
            check(sha(part, algorithm) == digest, "download digest mismatch for " + name)
            part.rename(target)
    check(target.is_file() and sha(target, algorithm) == digest, "cache digest mismatch for " + name)
    return target


def runtimes(app, fetch=False):
    matrix = read(app / "targets.json")
    version = matrix["electron"]
    target = next(x for x in matrix["targets"] if x["id"] == "linux-x64")
    runtime = f"electron-v{version}-linux-x64.zip"
    sdl = read(app / "reference/sdl.json")
    files = [(runtime, f"https://github.com/electron/electron/releases/download/v{version}/{runtime}",
              target["sha256"]), (sdl["url"].split("/")[-1], sdl["url"], sdl["sha256"])]
    for name, url, digest in files:
        if fetch:
            download(name, url, digest)
        path = CACHE / name
        check(path.resolve() == path and path.is_file() and sha(path) == digest,
              "missing or changed " + name + ", run python3 boot.py fetch")
    return [CACHE / name for name, _, _ in files]
