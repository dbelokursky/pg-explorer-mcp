"""main() in-process, with byte streams instead of stdin and stdout."""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path
from typing import Any, BinaryIO, cast

import pytest

from pg_explorer_mcp import __main__ as entry
from pg_explorer_mcp import i18n
from pg_explorer_mcp.db import Database
from pg_explorer_mcp.glossary import Glossary
from pg_explorer_mcp.protocol import MAX_MESSAGE_BYTES, PARSE_ERROR, Server
from pg_explorer_mcp.queries import SavedQueries
from pg_explorer_mcp.stand_tools import STAND_ONLY_TOOLS
from pg_explorer_mcp.stands import Pool, Registry
from tests.helpers import ROOT, STANDS_ON, loaded, rpc, sections, write


def test_main_answers_every_request_until_input_ends(unreachable_env: dict[str, str]) -> None:
    requests = [
        rpc(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}}),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        rpc(2, "tools/call", {"name": "status", "arguments": {}}),
    ]
    stdin = io.BytesIO(b"\n".join(json.dumps(request).encode() for request in requests) + b"\n\n")
    stdout = io.BytesIO()
    assert entry.main(stdin, stdout, env=unreachable_env) == 0
    replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert [reply["id"] for reply in replies] == [1, 2]
    assert "database: unavailable" in replies[1]["result"]["content"][0]["text"]


def test_a_line_nested_deeper_than_the_json_scanner_goes_kills_nothing_and_the_next_line_is_answered(
    unreachable_env: dict[str, str],
) -> None:
    """json.loads of a deeply nested line raises RecursionError, which handle_line did not catch: main() died, and
    the agent lost its server over one line. It is one parse-error line now; the next request is answered."""
    deep = b"[" * 1_000_000 + b"]" * 1_000_000  # past the C recursion limit of the scanner on every Python here
    stdin = io.BytesIO(deep + b"\n" + json.dumps(rpc(1, "tools/list")).encode() + b"\n")
    stdout = io.BytesIO()
    assert entry.main(stdin, stdout, env=unreachable_env) == 0
    parse_error, listed = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert parse_error["error"]["code"] == PARSE_ERROR
    assert (listed["id"], "tools" in listed["result"]) == (1, True)


def test_checkout_is_reported_as_the_install_dir() -> None:
    assert str(ROOT) == entry.INSTALL_DIR


def composed(env: dict[str, str], registry: Registry | None) -> tuple[Database | Pool, Server]:
    """The server composed as main() composes it, with nothing of its surroundings."""
    return entry.compose(
        env,
        registry=registry,
        profile="explore",
        name="pg",
        warnings=[],
        glossary=Glossary.from_env(env),
        saved=SavedQueries.from_env(env),
    )


def answer(server: Server, msg_id: int, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """The result of one request handled in-process, without byte streams."""
    reply = server.handle(rpc(msg_id, method, params))
    assert reply is not None
    assert "result" in reply
    result: dict[str, Any] = reply["result"]
    return result


STAND_ONLY = set(STAND_ONLY_TOOLS)  # list_schemas and compare_schema: tools of a server with stands only


def offered(server: Server) -> set[str]:
    return {tool["name"] for tool in answer(server, 1, "tools/list")["tools"]}


def test_compose_offers_the_stand_tools_over_a_pool_when_the_registry_has_stands(
    tmp_path: Path, unreachable_env: dict[str, str]
) -> None:
    own = write(tmp_path / "stands.conf", sections(host="127.0.0.1", port=unreachable_env["PGPORT"]))
    connections, server = composed(unreachable_env, loaded(STANDS_ON, [own]))
    try:
        assert isinstance(connections, Pool)
        assert offered(server) >= STAND_ONLY
        instructions = answer(server, 2, "initialize", {"protocolVersion": "2025-11-25"})["instructions"]
        assert i18n.t("stands.instructions") in instructions  # the model learns how a call names its stand
    finally:
        connections.close()


def test_compose_offers_the_single_database_tools_without_a_registry(unreachable_env: dict[str, str]) -> None:
    connections, server = composed(unreachable_env, None)
    try:
        assert isinstance(connections, Database)
        names = offered(server)
        assert "status" in names
        assert not STAND_ONLY & names
        instructions = answer(server, 2, "initialize", {"protocolVersion": "2025-11-25"})["instructions"]
        assert i18n.t("stands.instructions") not in instructions
    finally:
        connections.close()


def test_compose_falls_back_to_one_database_when_the_registry_has_no_stands(
    tmp_path: Path, unreachable_env: dict[str, str]
) -> None:
    """Stands asked for and none found: one Database and its tools, with the warning that says why."""
    registry = loaded(STANDS_ON, [write(tmp_path / "stands.conf", "[psql-service]\nhost=db.example\n")])
    assert not registry.targets
    connections, server = composed(unreachable_env, registry)
    try:
        assert isinstance(connections, Database)
        assert not STAND_ONLY & offered(server)
    finally:
        connections.close()


def status_from_main(env: dict[str, str]) -> str:
    stdin = io.BytesIO(json.dumps(rpc(1, "tools/call", {"name": "status", "arguments": {}})).encode() + b"\n")
    stdout = io.BytesIO()
    assert entry.main(stdin, stdout, env=env) == 0
    return str(json.loads(stdout.getvalue())["result"]["content"][0]["text"])


def test_main_speaks_the_language_pg_explorer_mcp_lang_names(unreachable_env: dict[str, str]) -> None:
    text = status_from_main(dict(unreachable_env, PG_EXPLORER_MCP_LANG="ru"))
    assert "язык: ru" in text
    assert "база: недоступна" in text


def test_unknown_language_falls_back_to_english_with_a_warning(unreachable_env: dict[str, str]) -> None:
    text = status_from_main(dict(unreachable_env, PG_EXPLORER_MCP_LANG="de", PG_EXPLORER_MCP_PROFILE="admin"))
    assert "language: en" in text
    assert "warning: PG_EXPLORER_MCP_LANG='de' is not one of en, ru; using 'en'" in text
    assert "warning: PG_EXPLORER_MCP_PROFILE='admin'" in text


def test_status_names_the_server_entry(unreachable_env: dict[str, str]) -> None:
    assert "server name: pg" in status_from_main(unreachable_env).splitlines()
    assert (
        "server name: pg-sales" in status_from_main(dict(unreachable_env, PG_EXPLORER_MCP_NAME="pg-sales")).splitlines()
    )


def test_settings_written_by_pg_mcp_0_7_still_work_and_the_log_says_so(
    unreachable_env: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    env = {key: value for key, value in unreachable_env.items() if key != "PG_EXPLORER_MCP_LANG"}
    with caplog.at_level(logging.INFO):
        text = status_from_main(dict(env, PG_MCP_NAME="pg-sales", PG_MCP_LANG="ru"))
    assert "имя сервера: pg-sales" in text.splitlines()
    assert "язык: ru" in text
    assert "old setting names PG_MCP_LANG, PG_MCP_NAME; install.py writes the new ones" in caplog.text


def test_a_new_setting_name_wins_over_its_old_twin(unreachable_env: dict[str, str]) -> None:
    text = status_from_main(dict(unreachable_env, PG_MCP_NAME="pg-old", PG_EXPLORER_MCP_NAME="pg-new"))
    assert "server name: pg-new" in text.splitlines()


class Flood:
    """What a client sends, counting the longest line read back: one far past the limit, then a request."""

    def __init__(self, request: bytes) -> None:
        self.sent = io.BytesIO(b"x" * (MAX_MESSAGE_BYTES + 50_000) + b"\n" + request + b"\n")
        self.longest = 0

    def readline(self, size: int = -1) -> bytes:
        line = self.sent.readline(size)
        self.longest = max(self.longest, len(line))
        return line


def test_a_line_past_the_limit_is_never_read_whole(unreachable_env: dict[str, str]) -> None:
    """The limit was checked after the line was read in: it bounded the answer, not the memory."""
    flood = Flood(json.dumps(rpc(1, "tools/call", {"name": "status", "arguments": {}})).encode())
    stdout = io.BytesIO()
    assert entry.main(cast(BinaryIO, flood), stdout, env=unreachable_env) == 0
    assert flood.longest == MAX_MESSAGE_BYTES + 1
    too_long, status = (json.loads(line) for line in stdout.getvalue().splitlines())
    assert "exceeds" in too_long["error"]["message"]
    assert "database: unavailable" in status["result"]["content"][0]["text"]
