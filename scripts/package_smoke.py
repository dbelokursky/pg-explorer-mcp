#!/usr/bin/env python3
"""Check an installed copy of pg-explorer-mcp: both ways of starting it answer the MCP handshake.

    python3 scripts/package_smoke.py <folder of the virtual environment the wheel is installed in>

run.py promises that an installed copy starts with `pg-explorer-mcp` or `python -m pg_explorer_mcp`.
Every other check starts the server from a checkout (python -I run.py) or from the release archive,
so the wheel, which has to carry the vendored driver and the texts, was built and installed nowhere.
The script sends initialize and tools/list to both ways: the reply has to name the server with the
version the package declares, and status has to be among the tools. No database is needed: nothing
is called but the protocol. Exit code 1 names what was wrong.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import _path  # noqa: F401  (the package and its driver on sys.path: the scripts run by a plain python3)

from pg_explorer_mcp import passwords
from pg_explorer_mcp.protocol import SUPPORTED_PROTOCOL_VERSIONS

SERVER = "pg-explorer-mcp"  # the command of the entry point and the name the server gives of itself
TIMEOUT_S = 120
VERSION_OF_METADATA = "import importlib.metadata; print(importlib.metadata.version('pg-explorer-mcp'))"
VERSION_OF_PACKAGE = "import pg_explorer_mcp; print(pg_explorer_mcp.__version__)"


def ways(venv: Path) -> list[list[str]]:
    """The entry point and the module, started by the environment's own interpreter.

    The paths are absolute: the server runs from an empty home of its own, so a relative one would not be found.
    """
    venv = venv.resolve()
    windows = sys.platform == "win32"
    scripts = venv / ("Scripts" if windows else "bin")
    python = scripts / ("python.exe" if windows else "python")
    command = scripts / (f"{SERVER}.exe" if windows else SERVER)
    return [[str(command)], [str(python), "-m", "pg_explorer_mcp"]]


def messages(client: str) -> list[dict[str, Any]]:
    """The handshake as a client of the newest revision the server speaks sends it, then the tool list."""
    initialize: dict[str, Any] = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": SUPPORTED_PROTOCOL_VERSIONS[0],
            "capabilities": {},
            "clientInfo": {"name": client, "version": "0"},
        },
    }
    initialized: dict[str, Any] = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    return [initialize, initialized, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]


def talk(
    command: Sequence[str], requests: Sequence[dict[str, Any]], home: Path
) -> tuple[dict[Any, dict[str, Any]], str]:
    """Start the server once, send the messages and close its input: its replies by id, and its stderr.

    The server gets an empty home and no PG* setting: nothing of the machine's is read, and the
    password store of the system stays off, as for every server the checks start as a process.
    """
    payload = "".join(json.dumps(message) + "\n" for message in requests).encode("utf-8")
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    env.update(HOME=str(home), USERPROFILE=str(home), PG_EXPLORER_MCP_LANG="en")
    env[passwords.STORE_VARIABLE] = "off"
    proc = subprocess.run(
        list(command), input=payload, capture_output=True, timeout=TIMEOUT_S, env=env, cwd=home, check=False
    )
    replies: dict[Any, dict[str, Any]] = {}
    for line in proc.stdout.splitlines():
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict):
            replies[message.get("id")] = message
    return replies, proc.stderr.decode("utf-8", "replace")


def versions(venv: Path) -> tuple[str | None, str | None]:
    """What the installed package declares in its metadata (pyproject.toml at build time) and in its module."""
    python = ways(venv)[1][0]
    found: list[str | None] = []
    for code in (VERSION_OF_METADATA, VERSION_OF_PACKAGE):
        proc = subprocess.run([python, "-c", code], capture_output=True, text=True, timeout=TIMEOUT_S, check=False)
        found.append(proc.stdout.strip() if proc.returncode == 0 else None)
    return found[0], found[1]


def check(command: Sequence[str], version: str, home: Path) -> list[str]:
    """What is wrong with this way of starting the server; empty when the handshake is answered as it must be."""
    name = " ".join(command)
    if not Path(command[0]).exists():
        return [f"{name} is not there"]
    try:
        replies, errors = talk(command, messages("package_smoke"), home)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f"{name} did not run: {exc}"]
    problems = [f"{name} printed a traceback"] if "Traceback" in errors else []
    result = replies.get(1, {}).get("result")
    if not isinstance(result, dict):
        return [*problems, f"{name} did not answer initialize: {errors.strip()[-500:]}"]
    if result.get("serverInfo") != {"name": SERVER, "version": version}:
        problems.append(f"{name} says it is {result.get('serverInfo')}, not {SERVER} {version}")
    if result.get("protocolVersion") != SUPPORTED_PROTOCOL_VERSIONS[0]:
        problems.append(
            f"{name} answered protocol {result.get('protocolVersion')}, not {SUPPORTED_PROTOCOL_VERSIONS[0]}"
        )
    tools = replies.get(2, {}).get("result", {}).get("tools")
    names = [tool.get("name") for tool in tools] if isinstance(tools, list) else []
    if "status" not in names or len(names) < 2:
        problems.append(f"{name} offers {names}, not the tools of the server")
    return problems


def problems(venv: Path) -> list[str]:
    """What is wrong with the installed copy of pg-explorer-mcp in this environment; empty when it works."""
    python = Path(ways(venv)[1][0])
    if not python.exists():
        return [f"{python} is not there: {venv} is not a virtual environment"]
    metadata, module = versions(venv)
    found: list[str] = []
    if metadata is None or metadata != module:
        found.append(f"the metadata says {metadata!r} and the package {module!r}: not one build of the tree")
    with tempfile.TemporaryDirectory(prefix="pg-explorer-mcp-package-") as home:
        for command in ways(venv):
            found += check(command, metadata or module or "", Path(home))
    return found


def main(argv: Sequence[str]) -> int:
    """Check the environment named on the command line; 0 when the installed copy works, 1 with what does not."""
    parser = argparse.ArgumentParser(description="Check the installed copy of pg-explorer-mcp in a venv.")
    parser.add_argument("venv", type=Path, help="the folder of the virtual environment the wheel is installed in")
    args = parser.parse_args(argv)
    found = problems(args.venv)
    for problem in found:
        print(f"FAIL: {problem}")
    if not found:
        for command in ways(args.venv):
            print(f"OK: {' '.join(command)} answers initialize and lists the tools")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
