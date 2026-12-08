"""Helpers shared by the tests; fixtures live in conftest.py."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from pg_explorer_mcp.stands import Registry, load_registry
from pg_explorer_mcp.tools import Tool

ROOT = Path(__file__).resolve().parents[1]
RUN_PY = ROOT / "run.py"

MODERN_META: dict[str, Any] = {
    "_meta": {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "tests", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
}


def rpc(msg_id: int, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}


def run_stdio_session(
    messages: list[dict[str, Any]], env: Mapping[str, str], timeout: float = 30
) -> tuple[list[bytes], subprocess.CompletedProcess[bytes]]:
    """Send every message to a fresh `python -I run.py`, close stdin and return its stdout lines."""
    payload = b"".join(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n" for message in messages)
    proc = subprocess.run(
        [sys.executable, "-I", str(RUN_PY)],
        input=payload,
        capture_output=True,
        timeout=timeout,
        env=dict(env),
        check=False,
    )
    return [line for line in proc.stdout.split(b"\n") if line.strip()], proc


def unreachable_database_env() -> dict[str, str]:
    """Environment that points the server at a local port where nothing listens."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    env.update(
        PGHOST="127.0.0.1",
        PGPORT=str(port),
        PGUSER="pg_mcp_test",
        PGDATABASE="pg_mcp_test",
        PGSSLMODE="disable",
        PGPASSFILE=str(ROOT / "no-such-pgpass"),
        PG_EXPLORER_MCP_LANG="en",  # not the locale of whoever runs the tests
    )
    return env


class Memory:
    """A password store for the tests: the record in a string, no system storage anywhere near (ADR 0012)."""

    def __init__(self) -> None:
        self.text = ""
        self.readings = 0  # how many times the record was asked for

    @property
    def label(self) -> str:
        return "the memory of the tests"

    def read(self) -> str:
        self.readings += 1
        return self.text

    def write(self, text: str) -> None:
        self.text = text


PsqlFile = Callable[[Path, Mapping[str, str]], None]  # run a SQL file the way a DBA would


def it_suffix() -> str:
    """What separates this run's schemas and roles from another's, so parallel runs do not clash.

    Empty in an ordinary run, so the names stay readable and stable; under pytest-xdist each
    worker adds itself, and under an explicit PG_EXPLORER_MCP_IT_SUFFIX that tag is used.
    """
    return os.environ.get("PG_EXPLORER_MCP_IT_SUFFIX") or (
        f"_{os.environ['PYTEST_XDIST_WORKER']}" if os.environ.get("PYTEST_XDIST_WORKER") else ""
    )


# ---- The registry of stands the offline tests share: six stands on two hosts, read from a file in tmp_path ----

STANDS_ON = {"PG_EXPLORER_MCP_STANDS": "*"}  # the switch that turns the registry on (ADR 0006)
NAMES = (
    "dev1.orders.billing",
    "dev1.orders.shipping",
    "dev1.archive.billing",
    "dev2.orders.billing",
    "dev2.orders.returns",
    "ift1.orders.billing",
)


def sections(host: str = "db.example.com", port: str = "5432") -> str:
    """stands.conf with every stand of NAMES on one host and port."""
    return "".join(f"[{name}]\nhost={host}\nport={port}\n\n" for name in NAMES)


def write(path: Path, text: str) -> Path:
    """A file with the text in it, UTF-8; the path back, to be passed on."""
    path.write_text(text, encoding="utf-8")
    return path


def loaded(env: dict[str, str], files: list[Path]) -> Registry:
    """The registry the env and the files describe; a test that gets None here meant something else."""
    registry = load_registry(env, files)
    assert registry is not None
    return registry


def by_name(tools: list[Tool]) -> dict[str, Tool]:
    """The tools by name, as the model sees them."""
    return {tool.name: tool for tool in tools}
