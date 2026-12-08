"""Put the wheels of requirements.txt into src/pg_explorer_mcp/_vendor, verified against PyPI, in one command.

    python3 scripts/update_vendor.py                               # the manifest as it is: fetch, verify, unpack, check
    python3 scripts/update_vendor.py pg8000==1.31.6 scramp==1.4.7   # new pins into the manifest, then the same
    python3 scripts/update_vendor.py --dry-run pg8000==1.31.6      # fetch and verify, write nothing

PyPI's JSON API names the wheel file of a version and its SHA-256; a file whose hash differs is not unpacked,
and a version without a pure-Python wheel is refused. The tree of each package is what its wheel holds: the
old files go, the new ones land, requirements.txt, the README table and its list of hashes follow, and
check_vendor.py has the last word. The dependencies of a bumped package are the caller's to pin: a package
that left the manifest is removed, a new one gets a TODO for the "why" column of the README.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import sys
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from email.parser import HeaderParser
from pathlib import Path
from urllib.request import Request, urlopen

import check_vendor

VENDOR = check_vendor.VENDOR
MANIFEST = check_vendor.MANIFEST
README = "README.md"
KEPT = {MANIFEST, README}
PIN = check_vendor.PIN
TABLE_ROW = re.compile(r"^\| (?P<name>[^|]+?) \| (?P<version>[^|]+?) \| (?P<license>[^|]+?) \| (?P<why>[^|]*?) \|$")
HASH_LINE = re.compile(r"[0-9a-f]{64}  \S+")
Fetch = Callable[[str], bytes]


@dataclass(frozen=True)
class Wheel:
    """One wheel as PyPI ships it: verified against its hash, ready to be unpacked."""

    name: str  # as PyPI spells it
    version: str
    filename: str
    sha256: str
    data: bytes

    @property
    def top(self) -> list[str]:
        """What the wheel writes at the top of the folder: the package, its dist-info, a lone module."""
        members = zipfile.ZipFile(io.BytesIO(self.data)).infolist()
        return sorted({member.filename.split("/")[0] for member in members})

    @property
    def license(self) -> str:
        """The license as the wheel's METADATA tells it: an SPDX expression, else the field, else a classifier."""
        metadata = HeaderParser().parsestr(self._metadata())
        classifiers = [c for c in metadata.get_all("Classifier", []) if c.startswith("License ::")]
        return str(
            metadata.get("License-Expression")
            or metadata.get("License")
            or (classifiers[-1].split(" :: ")[-1] if classifiers else "")
        )

    def _metadata(self) -> str:
        archive = zipfile.ZipFile(io.BytesIO(self.data))
        name = next(n for n in archive.namelist() if n.endswith(".dist-info/METADATA"))
        return archive.read(name).decode("utf-8")


def fetch(url: str) -> bytes:
    """What a URL holds, as a client naming itself gets it; PyPI and nothing else is asked."""
    request = Request(url, headers={"User-Agent": "pg-explorer-mcp update_vendor"})  # noqa: S310
    with urlopen(request, timeout=60) as answer:  # noqa: S310
        return bytes(answer.read())


def canonical(name: str) -> str:
    """A package's name as PyPI compares them: case, dashes and underscores mean the same."""
    return re.sub(r"[-_.]+", "-", name).lower()


def pins(path: Path) -> list[tuple[str, str]]:
    """The pins of the manifest in its order: (name as written, version)."""
    found = [PIN.search(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [(m["name"], m["version"]) for m in found if m]


def with_pins(current: list[tuple[str, str]], given: list[str]) -> list[tuple[str, str]]:
    """The manifest's pins with the given ones replacing theirs by name, the new ones at the end."""
    result = list(current)
    for pin in given:
        match = PIN.fullmatch(pin)
        if not match:
            raise ValueError(f"{pin!r} is not name==version")
        names = [canonical(name) for name, _ in result]
        if canonical(match["name"]) in names:
            result[names.index(canonical(match["name"]))] = (match["name"], match["version"])
        else:
            result.append((match["name"], match["version"]))
    return result


def release(name: str, version: str, get: Fetch = fetch) -> Wheel:
    """The pure-Python wheel of a version on PyPI, its hash checked; a version without one is refused."""
    info = json.loads(get(f"https://pypi.org/pypi/{name}/{version}/json").decode("utf-8"))
    pure = [f for f in info["urls"] if f["packagetype"] == "bdist_wheel" and f["filename"].endswith("-none-any.whl")]
    if not pure:
        shipped = ", ".join(f["filename"] for f in info["urls"]) or "nothing"
        raise ValueError(f"{name} {version} ships no pure-Python wheel: {shipped}")
    chosen = pure[0]
    data = get(chosen["url"])
    digest = hashlib.sha256(data).hexdigest()
    if digest != chosen["digests"]["sha256"]:
        raise ValueError(f"{chosen['filename']}: SHA-256 {digest} is not PyPI's {chosen['digests']['sha256']}")
    return Wheel(str(info["info"]["name"]), version, chosen["filename"], digest, data)


def unpack(vendor: Path, wheels: list[Wheel]) -> list[str]:
    """Replace the packages of the folder with the wheels' files; tells what it removed as no wheel's own."""
    tops = {name for wheel in wheels for name in wheel.top}
    removed = []
    for entry in sorted(vendor.iterdir()):
        if entry.name in KEPT or entry.name in tops or entry.name == "__pycache__":
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", entry.name):
            raise ValueError(f"{entry} is neither kept nor a package: move it away first")
        removed.append(entry.name)
        shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
    for wheel in wheels:
        archive = zipfile.ZipFile(io.BytesIO(wheel.data))
        for member in archive.infolist():
            if member.is_dir():
                continue
            target = vendor / member.filename
            if vendor.resolve() not in target.resolve().parents:
                raise ValueError(f"{wheel.filename} writes outside {vendor}: {member.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(member))
    return removed


def write_manifest(path: Path, current: list[tuple[str, str]]) -> None:
    """The manifest with its comments kept and its pins replaced."""
    comments = [line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("#")]
    pins_ = [f"{name}=={version}" for name, version in current]
    path.write_text("\n".join([*comments, *pins_]) + "\n", encoding="utf-8")


TODO = "TODO: зачем"


def _row(wheel: Wheel, why: str) -> str:
    return f"| {wheel.name} | {wheel.version} | {wheel.license} | {why} |"


def readme_whys(lines: list[str]) -> dict[str, str]:
    """The "why" column of the README's table by package: the one part a wheel cannot tell."""
    return {canonical(m["name"]): m["why"] for m in map(TABLE_ROW.match, lines) if m}


def rewrite_readme(text: str, wheels: list[Wheel]) -> str:
    """The README's table and its list of hashes from the wheels; a package new to the table gets a TODO."""
    lines = text.splitlines()
    whys = readme_whys(lines)
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if HASH_LINE.fullmatch(line):  # the old hashes go, the new ones land once
            out.extend(f"{wheel.sha256}  {wheel.filename}" for wheel in wheels)
            while index < len(lines) and HASH_LINE.fullmatch(lines[index]):
                index += 1
            continue
        if TABLE_ROW.match(line):
            index += 1  # the rows are written anew under the rule
            continue
        out.append(line)
        if re.fullmatch(r"\|[-| ]+\|", line):  # the rule under the header: the rows follow it
            out.extend(_row(wheel, whys.get(canonical(wheel.name), TODO)) for wheel in wheels)
        index += 1
    return "\n".join(out) + "\n"


def update(vendor: Path, given: list[str], get: Fetch = fetch) -> tuple[list[Wheel], list[str]]:
    """Fetch the manifest's wheels (with the given pins), unpack them, rewrite the manifest and the README."""
    manifest = vendor / MANIFEST
    current = with_pins(pins(manifest), given)
    wheels = [release(name, version, get) for name, version in current]
    removed = unpack(vendor, wheels)
    write_manifest(manifest, [(w.name, w.version) for w in wheels])
    readme = vendor / README
    if readme.exists():
        readme.write_text(rewrite_readme(readme.read_text(encoding="utf-8"), wheels), encoding="utf-8")
    return wheels, removed


def main(argv: list[str]) -> int:
    """What the command line asks for; 0 when the folder matches its wheels."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("pins", nargs="*", help="name==version to put into the manifest first; none: as it is")
    parser.add_argument("--dry-run", action="store_true", help="fetch and verify, write nothing")
    args = parser.parse_args(argv)
    try:
        if args.dry_run:
            old = {canonical(name): version for name, version in pins(VENDOR / MANIFEST)}
            for name, version in with_pins(pins(VENDOR / MANIFEST), args.pins):
                wheel = release(name, version)
                before = old.get(canonical(wheel.name))
                state = "unchanged" if before == version else f"replaces {before}" if before else "new"
                print(f"{wheel.filename}  {wheel.sha256[:12]}  {state}")
            return 0
        wheels, removed = update(VENDOR, args.pins)
    except (ValueError, OSError) as failure:
        print(failure, file=sys.stderr)
        return 1
    for wheel in wheels:
        print(f"{wheel.filename}  {wheel.sha256[:12]}")
    for name in removed:
        print(f"removed {name}: no wheel brings it")
    if "TODO" in (VENDOR / README).read_text(encoding="utf-8"):
        print("a package new to the README got a TODO for its why: finish the table")
    found = check_vendor.problems(VENDOR)
    for problem in found:
        print(problem)
    print(f"{len(found)} problem(s) in {VENDOR}" if found else f"{VENDOR} matches its wheels")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
