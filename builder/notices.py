"""Collect exact installed notices inside the newly built, offline Debian root."""
import hashlib
from pathlib import Path
import re
import sys


def terms(name):
    return re.fullmatch(r"(?:COPYING|COPYRIGHT|LICEN[CS]ES?|NOTICES?)(?:\.(?:TXT|MD|CHROMIUM\.HTML))?",
                        name.upper()) is not None


def documents():
    boot = Path("/usr/share/doc/teleos-boot")
    yield boot / "LICENSE"
    yield boot / "NOTICE"
    for line in (boot / "packages.tsv").read_text().splitlines():
        package = line.split("\t")[0]
        yield Path("/usr/share/doc") / package / "copyright"
    yield from sorted(Path("/usr/share/common-licenses").glob("*"))
    for item in sorted(Path("/opt/teleos").rglob("*")):
        if item.is_file() and terms(item.name):
            yield item


def main():
    output = sys.stdout.buffer
    seen = set()
    for path in documents():
        content = path.read_bytes()
        if not content:
            raise ValueError("empty notice " + str(path))
        identity = hashlib.sha256(content).hexdigest()
        output.write(f"\n--- {path}  SHA256 {identity} ---\n".encode())
        if identity in seen:
            output.write(b"Identical terms above, identified by SHA256.\n")
        else:
            output.write(content)
            output.write(b"\n")
            seen.add(identity)


if __name__ == "__main__":
    main()
