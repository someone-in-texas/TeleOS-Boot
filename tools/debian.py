"""Validate an offline APT solution against the frozen, signed Debian indexes."""
from concurrent.futures import ThreadPoolExecutor
import lzma
from pathlib import Path
import re
from urllib.parse import unquote

from inputs import CACHE, ROOT, check, download, sha
from machine import seed

PLAN = ROOT / "builder/archives.lock"


def solve(folder):
    paths = set()
    for name in ("image.plan", "tools.plan"):
        text = (folder / name).read_text()
        selected = re.findall(r"^'file:/run/work/mirror/([^']+)' ", text, re.M)
        check(selected, "empty dependency plan")
        paths.update(map(unquote, selected))
    return sorted(paths)


def packages(paths):
    wanted = set(paths)
    found = {}
    for name in ["main.xz", "non-free-firmware.xz", "security.xz"]:
        repo = "debian-security" if name == "security.xz" else "debian"
        index = seed(name)
        release = seed("security.inrelease" if name == "security.xz" else "InRelease")
        check(sha(index) in release.read_text(), "index does not match release")
        with lzma.open(index) as stream:
            for record in stream.read().split(b"\n\n"):
                key = b"\nFilename: "
                if key not in record:
                    continue
                file = record.split(key, 1)[1].split(b"\n", 1)[0].decode("ascii")
                if file not in wanted:
                    continue
                check(file.startswith("pool/") and ".." not in Path(file).parts, "unsafe package")
                digest = record.split(b"\nSHA256: ", 1)[1].split(b"\n", 1)[0].decode("ascii")
                check(file not in found or found[file][1] == digest, "ambiguous package")
                found[file] = (repo, digest)
    check(set(found) == wanted, f"packages missing from signed indexes: {wanted-set(found)}")
    return found


def mirror(fetch=False):
    records = packages(PLAN.read_text().splitlines())

    def one(path):
        repo, digest = records[path]
        name = Path(path).name
        if fetch:
            download(name, f"https://deb.debian.org/{repo}/{path}", digest)
        file = CACHE / name
        check(file.is_file() and file.resolve() == file and sha(file) == digest,
              "missing or corrupt " + name)
        return "mirror/" + path, file

    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(pool.map(one, sorted(records)))
