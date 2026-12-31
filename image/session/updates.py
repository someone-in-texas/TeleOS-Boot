"""Console selection, separate from cartridges, user settings and saves."""
from dataclasses import asdict, dataclass, replace
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time
from urllib.parse import urlsplit

import console_release as release
from console_release import digest, require, version

RECORD = Path("/usr/share/doc/teleos-boot/record.json")
LOCAL_PACKAGE = "TeleOS-Boot.tbu"
ERRORS = (OSError, HTTPException, subprocess.SubprocessError, ValueError, KeyError, TypeError, RecursionError)


def download(url):
    """A bounded manual check. Never follow a remote URL or inherit proxy credentials."""
    parsed = urlsplit(url)
    connection = HTTPSConnection(parsed.hostname, timeout=10)
    try:
        deadline = time.monotonic() + 40
        connection.request("GET", parsed.path, headers={"Connection": "close", "Accept-Encoding": "identity"})
        response = connection.getresponse()
        require(response.status in (200, 204) and response.getheader("Transfer-Encoding") is None
                and response.getheader("Content-Encoding", "identity") == "identity")
        if response.status == 204:
            return None
        length = response.getheader("Content-Length", "")
        require(length.isascii() and length.isdigit() and 0 < int(length) <= release.LIMIT)
        remaining, chunks = int(length), []
        while remaining:
            data = response.read1(min(remaining, 65536))
            require(data and time.monotonic() < deadline)
            chunks.append(data)
            remaining -= len(data)
        return b"".join(chunks)
    finally:
        connection.close()


def owned(path, *, directory=False):
    info = path.lstat()
    require(path.resolve() == path and info.st_uid == os.getuid()
            and not stat.S_IMODE(info.st_mode) & 0o7022)
    if directory:
        require(stat.S_ISDIR(info.st_mode))
    else:
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    return info


def read(path, limit):
    info = owned(path)
    require(0 < info.st_size <= limit)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        require(os.path.samestat(info, os.fstat(stream.fileno())))
        data = stream.read(limit + 1)
        require(len(data) == info.st_size)
        return data


def sync(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temp, path)
            sync(path.parent)
        finally:
            temp.unlink(missing_ok=True)


@dataclass(frozen=True)
class Selection:
    version: str
    build: int
    sha256: str
    choice: str = "pending"

    @property
    def label(self):
        return f"{self.version} · build {self.build}"

    def encode(self):
        return (json.dumps(dict(format=1, **asdict(self)), sort_keys=True) + "\n").encode()


class Store:
    def __init__(self, record, base, transfers):
        self.record, self.base, self.transfers = record, base, transfers
        self.channel = record.get("consoleUpdates")
        if self.channel is not None:
            release.policy(self.channel)
        identifier = record["preview"]["inventorySha256"]
        require(release.HEX.fullmatch(identifier))
        self.directory = transfers / (".teleos-console-" + identifier)
        self.state = self.directory / "selection.json"
        self.inbox = transfers / LOCAL_PACKAGE
        self.iso = f"{record['version']} · build {record['upstream']['universalBuild']}"

    @classmethod
    def session(cls, base, home):
        return cls(json.loads(RECORD.read_bytes()), base, home / "Library" / "Transfers")

    def current(self):
        if not self.channel:
            return None
        try:
            owned(self.transfers, directory=True)
            owned(self.directory, directory=True)
            data = read(self.state, 512)
        except FileNotFoundError:
            return None
        values = json.loads(data)
        require(isinstance(values, dict))
        values.pop("format")
        selected = Selection(**values)
        require(data == selected.encode() and selected.choice in ("pending", "starting", "active", "iso")
                and release.HEX.fullmatch(selected.sha256)
                and type(selected.build) is int and self.record["upstream"]["universalBuild"] < selected.build < 2**31
                and version(selected.version) >= version(self.record["version"]))
        return selected

    def verify(self, data):
        return release.review(data, self.record, self.base)

    def check(self, local=False):
        require(self.channel and (local or self.channel["url"]))
        if local:
            owned(self.transfers, directory=True)
            raw = read(self.inbox, release.LIMIT)
        else:
            raw = download(self.channel["url"])
            if raw is None:
                return None
        return self.offer(raw)

    def offer(self, raw):
        verified = self.verify(raw)
        previous = self.current()
        if previous:
            if digest(raw) == previous.sha256:
                # A verified copy of the exact same release can repair a lost
                # download. Never replace a different build at the same number.
                require((verified.version, verified.build) == (previous.version, previous.build))
                if self.intact(previous, raw):
                    return None
            else:
                require(verified.build > previous.build and version(verified.version) >= version(previous.version))
        return Selection(verified.version, verified.build, digest(raw)), raw

    def path(self, selected):
        return self.directory / (selected.sha256 + ".tbu")

    def intact(self, selected, raw):
        path = self.path(selected)
        try:
            info = owned(path)
        except FileNotFoundError:
            return False
        return info.st_size == len(raw) and read(path, release.LIMIT) == raw

    def validated(self, selected):
        raw = read(self.path(selected), release.LIMIT)
        require(digest(raw) == selected.sha256)
        verified = self.verify(raw)
        require((verified.version, verified.build) == (selected.version, selected.build))
        return verified

    def install(self, offered):
        selected, raw = offered
        previous = self.current()
        require(self.offer(raw) == offered)
        owned(self.transfers, directory=True)
        self.directory.mkdir(mode=0o700, exist_ok=True)
        owned(self.directory, directory=True)
        sync(self.transfers)
        path = self.path(selected)
        if not self.intact(selected, raw):
            # Repair only a verified selection's own regular file. An
            # unrelated file at a new destination blocks installation.
            require(not os.path.lexists(path) or previous and previous.sha256 == selected.sha256)
            # Keep room for library writes and the next volume health check.
            space = os.statvfs(self.directory)
            require(space.f_bavail * space.f_frsize > len(raw) + 48 * 2**20)
            atomic(path, raw)
        require(self.current() == previous)
        self.validated(selected)
        atomic(self.state, selected.encode())
        # Only discard our own previous verified file, after durable selection.
        if previous and previous.sha256 != selected.sha256:
            try:
                self.validated(previous)
                self.path(previous).unlink()
                sync(self.directory)
            except ERRORS:
                pass
        return selected

    def choose(self, expected, choice):
        require(expected and self.current() == expected and choice in ("iso", "pending", "starting", "active"))
        if choice == "pending":
            self.validated(expected)
        selected = replace(expected, choice=choice)
        atomic(self.state, selected.encode())
        return selected

    def begin(self, selected, directory):
        # An interrupted trial or failed restart must leave ISO as the default.
        require(selected.choice in ("pending", "active"))
        trial = self.choose(selected, "starting")
        tree = release.materialize(self.base, self.validated(trial), directory)
        return trial, tree
