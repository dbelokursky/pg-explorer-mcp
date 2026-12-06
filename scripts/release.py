#!/usr/bin/env python3
"""What a release needs checked: the version, the release notes and the archive.

    python3 scripts/release.py version [--tag v0.7.0]   the version, once every file that holds it agrees
    python3 scripts/release.py bump X.Y.Z [--date YYYY-MM-DD]   write the version everywhere, open a new Unreleased
    python3 scripts/release.py notes                    the CHANGELOG.md section of that version
    python3 scripts/release.py check pg-explorer-mcp-0.7.0.zip   unpack the archive and start the server from it

.github/workflows/release.yml runs these when a tag is pushed. The version lives in pyproject.toml,
src/pg_explorer_mcp/__init__.py, both extension manifests, uv.lock and the first versioned heading of
CHANGELOG.md (tests/test_version.py keeps them in step), and the tag must be v<version>; `bump` writes them
all at once. The check does what a
user without git does: unpacks the archive on its own, away from the checkout, and runs
`install.py --check` from the folder against a port where nothing listens. The server must start
from the archive's copy of the code, name that folder as its home and report the database as
unavailable, the way tests/test_install.py expects of a checkout.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pg_explorer_mcp.protocol import SUPPORTED_PROTOCOL_VERSIONS

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = ("gigacode-extension.json", "qwen-extension.json")
READMES = ("README.md", "README.ru.md")  # the status example in each names the version
UNRELEASED = "## Не выпущено"
# The archive unpacks into this folder whatever the version: an update replaces the folder, and the
# path in the agent settings and the extension link stay valid. 0.8.0 renamed it once, from pg-mcp (ADR 0007).
FOLDER = "pg-explorer-mcp"
# Without these a user cannot install, run or link the extension; the rest of the tree is git's business.
REQUIRED = (
    "run.py",
    "install.py",
    "src/pg_explorer_mcp/__init__.py",
    "src/pg_explorer_mcp/_vendor/pg8000/__init__.py",
    "scripts/check_vendor.py",
    "gigacode-extension.json",
    "qwen-extension.json",
    "pg-explorer-mcp-context.md",
    "commands/pg/setup.md",
    "commands/pg/diagram.md",
    "commands/pg/import.md",
    "README.md",
    "README.ru.md",
    "docs/role.sql",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
)
NOT_FOR_USERS = (".git", ".github")  # git archive never adds the first; .gitattributes marks the second export-ignore
TIMEOUT_S = 120


def versions(root: Path = ROOT) -> dict[str, str]:
    """The version each file declares; for CHANGELOG.md, its first versioned heading.

    uv.lock is read when it is there: a tree made for the tests has none, a checkout always does.
    """
    found = {
        "pyproject.toml": _first(root / "pyproject.toml", r'^version = "([^"]+)"'),
        "src/pg_explorer_mcp/__init__.py": _first(
            root / "src" / "pg_explorer_mcp" / "__init__.py", r'^__version__ = "([^"]+)"'
        ),
        "CHANGELOG.md": _first(root / "CHANGELOG.md", r"^## (\d+\.\d+\.\d+)(?=\s)"),
    }
    for manifest in MANIFESTS:
        found[manifest] = str(json.loads((root / manifest).read_text(encoding="utf-8"))["version"])
    if (root / "uv.lock").exists():
        found["uv.lock"] = _first(root / "uv.lock", r'name = "pg-explorer-mcp"\nversion = "([^"]+)"')
    return found


def _first(path: Path, pattern: str) -> str:
    match = re.search(pattern, path.read_text(encoding="utf-8"), re.MULTILINE)
    if match is None:
        raise ValueError(f"no version in {path}")
    return match.group(1)


def bump(version: str, root: Path = ROOT, *, date: str | None = None, lock: bool = True) -> list[str]:
    """Write the version into every file that holds it and open a new Unreleased section; the files written.

    Nothing is written when the files do not agree on one version now, when the version is not X.Y.Z,
    or when CHANGELOG.md has no Unreleased section to become the release's: ValueError says why then.
    With lock, uv lock runs after, so that uv.lock is what uv itself would write.
    """
    found = versions(root)
    current = found["pyproject.toml"]
    problems = [] if re.fullmatch(r"\d+\.\d+\.\d+", version) else [f"the version must be X.Y.Z, not {version}"]
    problems += [
        f"{name} says {other}, pyproject.toml says {current}" for name, other in found.items() if other != current
    ]
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    if not re.search(rf"^{UNRELEASED}\s*$", changelog, re.MULTILINE):
        problems.append(f"CHANGELOG.md has no `{UNRELEASED}` section to become {version}")
    if problems:
        raise ValueError("\n".join(problems))
    day = date or datetime.date.today().isoformat()
    written = [
        _rewrite(root / "pyproject.toml", r'^version = "[^"]+"', f'version = "{version}"'),
        _rewrite(
            root / "src" / "pg_explorer_mcp" / "__init__.py", r'^__version__ = "[^"]+"', f'__version__ = "{version}"'
        ),
    ]
    written += [_rewrite(root / manifest, r'"version": "[^"]+"', f'"version": "{version}"') for manifest in MANIFESTS]
    if "uv.lock" in found:
        written.append(
            _rewrite(root / "uv.lock", r'(name = "pg-explorer-mcp"\nversion = ")[^"]+"', rf'\g<1>{version}"')
        )
    written += [
        name
        for name in READMES
        if (root / name).exists()
        and _rewrite(root / name, f"pg-explorer-mcp {current}", f"pg-explorer-mcp {version}", count=1) is not None
    ]
    # The Unreleased heading becomes the release's, and an empty Unreleased opens above it for what comes next.
    text = changelog.replace(UNRELEASED, f"{UNRELEASED}\n\n## {version} — {day}", 1)
    (root / "CHANGELOG.md").write_text(text, encoding="utf-8")
    written.append("CHANGELOG.md")
    if lock:
        proc = subprocess.run(["uv", "lock"], cwd=root, capture_output=True, text=True, timeout=TIMEOUT_S, check=False)  # noqa: S607
        if proc.returncode != 0:
            raise ValueError(f"uv lock failed after the bump, the files are written: {proc.stderr.strip()}")
    return [name for name in written if name is not None]


def _rewrite(path: Path, pattern: str, replacement: str, *, count: int = 0) -> str | None:
    """Replace pattern in the file; its name when something changed, None when there was nothing to change."""
    text = path.read_text(encoding="utf-8")
    found = re.sub(pattern, replacement, text, count=count, flags=re.MULTILINE)
    if found == text:
        return None
    path.write_text(found, encoding="utf-8")
    return path.name


def notes(version: str, changelog: Path = ROOT / "CHANGELOG.md") -> str | None:
    """The CHANGELOG.md section of the version without its heading, or None when there is none."""
    text = changelog.read_text(encoding="utf-8")
    section = re.search(rf"^## {re.escape(version)}(?=\s).*?\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    return None if section is None else section.group(1).strip() + "\n"


def check(archive: Path) -> list[str]:
    """What is wrong with the archive; empty when a user without git can install from it."""
    with zipfile.ZipFile(archive) as zipped:
        names = zipped.namelist()
        folders = sorted({name.partition("/")[0] for name in names})
        if folders != [FOLDER]:
            return [f"the archive must unpack into the folder {FOLDER}/ alone, not {', '.join(folders)}"]
        inside = [name.partition("/")[2] for name in names]
        problems = [f"{path} is missing from the archive" for path in REQUIRED if path not in inside]
        problems += [
            f"{name}/ is not for users and must stay out of the archive"
            for name in NOT_FOR_USERS
            if any(path.partition("/")[0] == name for path in inside)
        ]
        labelled = re.fullmatch(r"pg-explorer-mcp-(.+)\.zip", archive.name)
        if labelled and "qwen-extension.json" in inside:
            version = json.loads(zipped.read(f"{FOLDER}/qwen-extension.json"))["version"]
            if version != labelled.group(1):
                problems.append(f"{archive.name} holds version {version}")
        if problems:
            return problems
        with tempfile.TemporaryDirectory(prefix="pg-explorer-mcp-release-") as temporary:
            zipped.extractall(temporary)
            folder = Path(temporary, FOLDER).resolve()
            return starts(folder) + vendor_intact(folder)


def starts(folder: Path) -> list[str]:
    """Run install.py --check from the folder the way a user does, against a port where nothing listens."""
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    environment.update(
        PGHOST="127.0.0.1",
        PGPORT=str(_free_port()),
        PGUSER="nobody",
        PGDATABASE="nothing",
        PGSSLMODE="disable",
        PGPASSFILE=str(folder / "no-such-pgpass"),
        PYTHONIOENCODING="utf-8",  # the status names the folder, whose path may hold any characters
    )
    proc = _run([sys.executable, str(folder / "install.py"), "--check", "--lang", "en"], environment, folder.parent)
    # The server must run from the archive's copy of the code, call the folder its home and look for the database.
    expected = (f"protocol {SUPPORTED_PROTOCOL_VERSIONS[0]}", f"installed at {folder}", "database: unavailable")
    problems = [f"install.py --check did not say {text!r}" for text in expected if text not in proc.stdout]
    if proc.returncode != 1:
        problems.append(f"install.py --check exited with {proc.returncode}, not 1 for an unreachable database")
    if "Traceback" in proc.stdout + proc.stderr:
        problems.append("install.py --check printed a traceback")
    return problems


def vendor_intact(folder: Path) -> list[str]:
    """Git archive converts line endings where attributes ask; the vendored packages must come out untouched."""
    proc = _run([sys.executable, str(folder / "scripts" / "check_vendor.py")], dict(os.environ), folder.parent)
    return [] if proc.returncode == 0 else ["the vendored packages in the archive differ from their wheels"]


def _run(command: list[str], environment: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    print("$", " ".join(command))
    proc = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=TIMEOUT_S,
        env=environment,
        cwd=cwd,
        check=False,
    )
    output = (proc.stdout + proc.stderr).strip()
    if output:
        print(output)
    return proc


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _version(tag: str | None, root: Path) -> int:
    found = versions(root)
    version = found["pyproject.toml"]
    problems = [
        f"{name} says {other}, pyproject.toml says {version}" for name, other in found.items() if other != version
    ]
    if tag is not None and tag != f"v{version}":
        problems.append(f"the tag is {tag}, the files say v{version}")
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    print(version)
    return 0


def _notes(root: Path) -> int:
    version = versions(root)["pyproject.toml"]
    text = notes(version, root / "CHANGELOG.md")
    if text is None:
        print(f"CHANGELOG.md has no section for {version}", file=sys.stderr)
        return 1
    print(text, end="")
    return 0


def _bump(version: str, date: str | None, root: Path, *, lock: bool = True) -> int:
    try:
        written = bump(version, root, date=date, lock=lock)
    except ValueError as exc:
        for problem in str(exc).splitlines():
            print(f"FAIL: {problem}", file=sys.stderr)
        return 1
    for name in written:
        print(f"written {name}")
    return 0


def _check(archive: Path) -> int:
    problems = check(archive)
    for problem in problems:
        print(f"FAIL: {problem}")
    if not problems:
        print(f"OK: {archive.name} unpacks into {FOLDER}/ and the server starts from there")
    return 1 if problems else 0


def main(argv: Sequence[str] | None = None, root: Path = ROOT, *, lock: bool = True) -> int:
    """What a release needs: version, bump, notes, the archive — one command per argument."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # paths in the output may not fit a narrow console code page
    parser = argparse.ArgumentParser(description="Check what a release needs: the version, the notes and the archive.")
    commands = parser.add_subparsers(dest="command", required=True)
    version_command = commands.add_parser("version", help="print the version once every file that holds it agrees")
    version_command.add_argument("--tag", help="the release tag, which must be v<version>")
    bump_command = commands.add_parser("bump", help="write the version into every file that holds it")
    bump_command.add_argument("version", help="X.Y.Z")
    bump_command.add_argument("--date", help="the release date for the CHANGELOG heading, YYYY-MM-DD; today by default")
    commands.add_parser("notes", help="print the CHANGELOG.md section of the version")
    check_command = commands.add_parser("check", help="unpack the archive and start the server from it")
    check_command.add_argument("archive", type=Path)
    args = parser.parse_args(argv)
    if args.command == "version":
        return _version(args.tag, root)
    if args.command == "bump":
        return _bump(args.version, args.date, root, lock=lock)
    if args.command == "notes":
        return _notes(root)
    return _check(args.archive)


if __name__ == "__main__":
    sys.exit(main())
