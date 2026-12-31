"""Small signed console updates for one exact Boot ISO. No archive extraction."""
import base64
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
from urllib.parse import urlsplit


DOMAIN = b"TeleOS Boot console v1\0"
LIMIT = 8 * 2**20
INDEX = "teleos-preview.json"
MANIFEST = "resources/build.json"
STAMP = "resources/teleos.sha256"
PACKAGE = "resources/app/package.json"
LOCKFILE = "resources/app/package-lock.json"
GENERATED = {INDEX, MANIFEST, STAMP, PACKAGE, LOCKFILE}
OPENSSL = "/usr/bin/openssl"
SPKI = bytes.fromhex("302a300506032b6570032100")
HEX = re.compile("[0-9a-f]{64}")


class Incompatible(ValueError):
    """The package or policy did not match the immutable base."""


def require(ok):
    if not ok:
        raise Incompatible("Expected a compatible, verified TeleOS Boot console update")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(raw):
    return base64.b64encode(raw).decode("ascii")


def decode(value):
    require(isinstance(value, str))
    raw = base64.b64decode(value, validate=True)
    require(encode(raw) == value)
    return raw


def policy(value):
    # A single origin, path and public key are installed at ISO build time.
    # Null URL permits a signed local rehearsal without an online service.
    require(isinstance(value, dict) and set(value) == {"format", "publicKey", "url"}
            and type(value["format"]) is int and value["format"] == 1)
    key = decode(value["publicKey"])
    require(len(key) == len(SPKI) + 32 and key.startswith(SPKI) and any(key[len(SPKI):]))
    url = value["url"]
    if url is not None:
        require(isinstance(url, str) and len(url) <= 512 and re.fullmatch(
            r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}/[A-Za-z0-9._/-]+", url))
        require(not set(urlsplit(url).path[1:].split("/")) & {"", ".", ".."})
    return value


def verify_signature(data, key, openssl):
    # Verify the exact bytes before decoding any payload, including paths.
    require(64 + len(DOMAIN) < len(data) <= LIMIT and data.startswith(DOMAIN))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / "key").write_bytes(key)
        (path / "body").write_bytes(data[:-64])
        (path / "signature").write_bytes(data[-64:])
        result = subprocess.run([openssl, "pkeyutl", "-verify", "-pubin", "-keyform", "DER",
                                 "-inkey", "key", "-rawin", "-in", "body", "-sigfile", "signature"],
                                cwd=path, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin"}, timeout=12)
        require(result.returncode == 0)


def version(text):
    require(isinstance(text, str) and re.fullmatch(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}", text))
    return tuple(map(int, text.split(".")))


def pretty(value, *, sort=True):
    return (json.dumps(value, indent=2, sort_keys=sort) + "\n").encode()


def payload(fields):
    return DOMAIN + (json.dumps(fields, sort_keys=True, separators=(",", ":")) + "\n").encode()


def identity(record):
    return dict(format=1, application="TeleOS Boot", target="linux-x64", variant=record["variant"],
                library="console-v1", base=record["preview"]["inventorySha256"])


def eligible(name):
    # The first format can replace existing console logic and UI only.
    return (re.fullmatch(r"resources/app/src/console/(?:[a-z0-9_-]+/)*[a-zA-Z0-9_-]+\.(?:c?js|css|html)", name)
            and name != "resources/app/src/console/storage.cjs")


@dataclass(frozen=True)
class Release:
    version: str
    build: int
    commit: str
    files: dict

    @property
    def label(self):
        return f"{self.version} · build {self.build}"


def reconstruct(body, record, base):
    """Reproduce the publisher's inventory from the ISO and selected source bytes."""
    require(len(DOMAIN) < len(body) <= LIMIT - 64)
    fields = json.loads(body[len(DOMAIN):])
    expected = identity(record)
    require(isinstance(fields, dict) and payload(fields) == body and type(fields.get("format")) is int
            and set(fields) == set(expected) | {"build", "version", "commit", "inventory", "changes"}
            and all(fields[k] == v for k, v in expected.items()) and record["variant"] in ("devices", "keyboard"))
    build, name, commit = fields["build"], fields["version"], fields["commit"]
    upstream = record["upstream"]
    require(type(build) is int and upstream["universalBuild"] < build < 2**31
            and version(name) >= version(upstream["version"])
            and isinstance(commit, str) and re.fullmatch("[a-f0-9]{40}", commit)
            and commit not in (upstream["universal"], "0" * 40))
    inventory = (base / INDEX).read_bytes()
    require(digest(inventory) == expected["base"])
    index = json.loads(inventory)
    members = index["members"]

    def metadata(path):
        raw = (base / path).read_bytes()
        require(members[path]["sha256"] == digest(raw))
        return json.loads(raw)

    manifest = metadata(MANIFEST)
    package = metadata(PACKAGE)
    require(index["target"]["id"] == manifest["target"]["id"] == expected["target"]
            and manifest["contract"] == upstream["platform"]
            and manifest.get("controller", {}).get("mode", "keyboard") == record["variant"]
            and manifest["services"] == {"channel": record["preview"]["channelHelper"]}
            and package["version"] == upstream["version"] and package["teleosBuild"] == upstream["universalBuild"])
    changes = fields["changes"]
    require(isinstance(changes, dict) and 0 < len(changes) <= 256)
    files = {}
    for path, content in changes.items():
        require(eligible(path) and path in members and members[path].get("executable") is False)
        data = decode(content)
        require(0 < len(data) <= 2**21 and digest(data) != members[path]["sha256"])
        files[path] = data
    package.update(version=name, teleosBuild=build)
    files[PACKAGE] = pretty(package, sort=False)
    if name != upstream["version"]:
        lock = metadata(LOCKFILE)
        lock["version"] = lock["packages"][""]["version"] = name
        files[LOCKFILE] = pretty(lock, sort=False)
    for path, data in files.items():
        key = path.removeprefix("resources/")
        require(manifest["files"][key] == members[path]["sha256"])
        manifest["files"][key] = digest(data)
    files[MANIFEST] = pretty(manifest)
    files[STAMP] = (digest(files[MANIFEST]) + "\n").encode()
    for path, data in files.items():
        require(members[path]["kind"] == "file" and members[path]["executable"] is False)
        members[path].update(size=len(data), sha256=digest(data))
    files[INDEX] = pretty(index)
    require(digest(files[INDEX]) == fields["inventory"])
    return Release(name, build, commit, files)


def review(data, record, base, *, openssl=OPENSSL):
    key = policy(record["consoleUpdates"])["publicKey"]
    verify_signature(data, decode(key), openssl)
    return reconstruct(data[:-64], record, base)


def materialize(base, release, directory):
    """Create a private, disposable tree. Only the original ISO names and modes are used."""
    members = json.loads(release.files[INDEX])["members"]
    needed = sum(item.get("size", 0) for item in members.values())
    require(shutil.disk_usage(directory).free > needed + 128 * 2**20)
    root = directory / "TeleOS-Universal-linux-x64"
    root.mkdir(mode=0o700)
    for name, item in members.items():
        source = base / name
        dest = root / name
        require(source.resolve() == source and base in source.parents)
        info = source.lstat()
        if item["kind"] == "directory":
            require(stat.S_ISDIR(info.st_mode))
            dest.mkdir(mode=0o700)
            continue
        require(item["kind"] == "file" and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and bool(info.st_mode & 0o100) == item["executable"])
        # Stream unchanged runtime files once to keep peak RAM low.
        hasher = hashlib.sha256()
        with dest.open("xb") as target:
            if name in release.files:
                data = release.files[name]
                hasher.update(data)
                target.write(data)
            else:
                with source.open("rb") as original:
                    for chunk in iter(lambda: original.read(2**20), b""):
                        hasher.update(chunk)
                        target.write(chunk)
            require(hasher.hexdigest() == item["sha256"] and target.tell() == item["size"])
        dest.chmod(0o755 if item["executable"] else 0o644)
    (root / INDEX).write_bytes(release.files[INDEX])
    return root
