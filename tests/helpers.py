"""Helpers shared by the tests; fixtures live in conftest.py."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NoReturn

from pg_explorer_mcp.protocol import PARSE_ERROR, UNENCODABLE_REPLY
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
    lines = [json.dumps(message, ensure_ascii=False).encode("utf-8") for message in messages]
    return run_stdio_lines(lines, env, timeout)


def run_stdio_lines(
    lines: list[bytes], env: Mapping[str, str], timeout: float = 30
) -> tuple[list[bytes], subprocess.CompletedProcess[bytes]]:
    """Send these very lines, as they are, to a fresh `python -I run.py`; its stdout lines and the process."""
    payload = b"".join(line + b"\n" for line in lines)
    proc = subprocess.run(
        [sys.executable, "-I", str(RUN_PY)],
        input=payload,
        capture_output=True,
        timeout=timeout,
        env=dict(env),
        check=False,
    )
    return [line for line in proc.stdout.split(b"\n") if line.strip()], proc


def nested_json(depth: int, kind: str = "list") -> bytes:
    """A JSON value nested this deep: [[…]], or {"a": {"a": …}} with "dict".

    What tells where json's own limits are: the decoder goes deeper than the encoder — by one level on 3.9; on
    3.14 by one level for lists and by tens of thousands for dicts, as wide as the platform's stack allows.
    """
    if kind == "list":
        return b"[" * depth + b"]" * depth
    return b'{"a":' * depth + b"0" + b"}" * depth


def request_with_id(nested: bytes) -> bytes:
    """A ping whose id is this JSON value: the reply has to carry the id back."""
    return b'{"jsonrpc":"2.0","id":' + nested + b',"method":"ping"}'


def sized_ping(size: int) -> bytes:
    """A ping of exactly size bytes, padded in its params: the server answers it whatever its size."""
    head, tail = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":"', b'"}}'
    return head + b"a" * (size - len(head) - len(tail)) + tail


def echoed(nested: bytes) -> bytes:
    """The reply that carries this id back, as the server writes it."""
    return b'{"jsonrpc":"2.0","id":' + nested + b',"result":{}}'


BACK, ONE_LINE, REFUSED = 0, 1, 2  # how a deep id was answered: echoed, the line that always encodes, a parse error


def how_answered(reply: bytes, echo: bytes) -> int:
    """One of BACK, ONE_LINE and REFUSED, read from the bytes.

    A reply nested a thousand levels deep is over the decoder's limit of the test's own frames as easily as
    over the server's, so it is never parsed here; only the short parse-error line is."""
    if reply == echo:
        return BACK
    if reply == UNENCODABLE_REPLY:
        return ONE_LINE
    assert strict_json(reply)["error"]["code"] == PARSE_ERROR
    return REFUSED


def least_depth_that(still_holds: Callable[[int], bool]) -> int:
    """The least nesting depth from which still_holds(depth) is false: found by doubling, then by halving.

    json's limits move with the Python (about a thousand on 3.9, from 58 000 upwards on 3.14), with the
    platform's stack and, on 3.9, with the frames already on it: a test asks through the very call chain it is
    about to exercise.
    """
    low, high = 1, 64
    while still_holds(high):
        low, high = high, high * 2
    while high - low > 1:
        middle = (low + high) // 2
        if still_holds(middle):
            low = middle
        else:
            high = middle
    return high


def _not_json(name: str) -> NoReturn:
    raise ValueError(f"{name} is not JSON")


def strict_json(line: bytes) -> Any:
    """json.loads the way a strict client reads an answer: NaN and Infinity are refused, they are not JSON."""
    return json.loads(line, parse_constant=_not_json)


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
