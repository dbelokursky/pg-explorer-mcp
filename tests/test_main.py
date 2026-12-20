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
from pg_explorer_mcp.protocol import (
    MAX_MESSAGE_BYTES,
    PARSE_ERROR,
    Server,
)
from pg_explorer_mcp.queries import SavedQueries
from pg_explorer_mcp.stand_tools import STAND_ONLY_TOOLS
from pg_explorer_mcp.stands import Pool, Registry
from tests.helpers import (
    ONE_LINE,
    REFUSED,
    ROOT,
    STANDS_ON,
    echoed,
    how_answered,
    least_depth_that,
    loaded,
    nested_json,
    request_with_id,
    rpc,
    run_stdio_lines,
    sections,
    sized_ping,
    write,
)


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


def main_answers(env: dict[str, str], lines: list[bytes]) -> list[bytes]:
    """What main() writes back to these very lines, in-process."""
    stdout = io.BytesIO()
    assert entry.main(io.BytesIO(b"".join(line + b"\n" for line in lines)), stdout, env=env) == 0
    return [line for line in stdout.getvalue().splitlines() if line.strip()]


INVALID_FINITE_ID = (
    b'{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Invalid request: id must be a finite number"}}'
)


def test_main_answers_every_depth_around_the_json_limits(unreachable_env: dict[str, str]) -> None:
    """The other side of the scanner's limit: a line it takes, short of that, whose echo the encoder refuses.
    The depth is asked through main() itself, as its frames are the ones the limit counts with; the sweep goes
    over both kinds of nesting, list and dict, and nothing comes back that is not JSON."""

    def decodes(depth: int) -> bool:
        [reply] = main_answers(unreachable_env, [request_with_id(nested_json(depth, "dict"))])
        return b'"code":-32700' not in reply

    near = least_depth_that(decodes)
    depths = range(near - 8, near + 4)
    nested = [(kind, depth) for kind in ("list", "dict") for depth in depths]
    lines = [request_with_id(nested_json(depth, kind)) for kind, depth in nested]
    lines.append(b'{"jsonrpc":"2.0","id":1e400,"method":"ping"}')
    lines.append(json.dumps(rpc(1, "tools/list")).encode())
    replies = main_answers(unreachable_env, lines)
    assert len(replies) == len(lines)
    how = [
        how_answered(reply, echoed(nested_json(depth, kind)))
        for reply, (kind, depth) in zip(replies[: len(nested)], nested, strict=True)  # the rest answers the extra lines
    ]
    for kind in ("list", "dict"):
        of_kind = [answer for answer, (nested_kind, _) in zip(how, nested, strict=True) if nested_kind == kind]
        assert of_kind == sorted(of_kind)  # echoed, then the one line, then the parse error
    assert ONE_LINE in how[len(depths) :]  # with dicts the window is on every Python
    assert replies[-2] == INVALID_FINITE_ID
    listed = json.loads(replies[-1])
    assert (listed["id"], "tools" in listed["result"]) == (1, True)


def fresh_server_answer(env: dict[str, str], line: bytes) -> bytes:
    """What a fresh `python -I run.py` answers to this one line."""
    replies, proc = run_stdio_lines([line], env, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert len(replies) == 1, replies
    return replies[0]


def server_decoder_limit(env: dict[str, str]) -> int:
    """The least depth of a nested id the server's own process refuses: asked of fresh `python -I run.py` processes,
    by doubling and then by halving.

    json's limits move with the Python, with the platform's stack and with the frames already on it, and what a
    frame costs is the platform's too, so another process cannot tell them for the server."""

    def decodes(depth: int) -> bool:
        nested = nested_json(depth, "dict")
        reply = fresh_server_answer(env, request_with_id(nested))
        return how_answered(reply, echoed(nested)) != REFUSED

    return least_depth_that(decodes)


def test_an_id_from_between_the_json_limits_does_not_kill_the_process(unreachable_env: dict[str, str]) -> None:
    """What killed the server for good. The line passes json.loads, its echo does not pass json.dumps, and the
    RecursionError was raised outside the try of handle_line: the process ended with a traceback, and every
    request after it — here tools/list — went unanswered.

    The limit is the server process's own, asked of fresh processes, and the lines go from the shallow end of a
    band below it to past it. The band is wide, and no line is told what to answer: on 3.14 the limit of a
    process with a large stack drifts between processes by more than a dozen levels, and a session that has
    overflowed once is not the one that has not. What must hold is that every line is answered with JSON, that
    the window between the limits is among the answers, and that the server goes on."""
    limit = server_decoder_limit(unreachable_env)
    band = (limit - 400, limit - 333, limit - 266, limit - 199, limit - 132, limit - 65, limit - 12, limit - 1)
    lines = [request_with_id(nested_json(depth, "dict")) for depth in band]
    lines.append(request_with_id(nested_json(50)))  # shallow: the server is alive after them
    lines += [request_with_id(nested_json(limit + step, "dict")) for step in (0, 2, 200)]
    lines.append(request_with_id(nested_json(50)))  # and after the lines past the limit
    lines.append(json.dumps(rpc(1, "tools/list")).encode())
    replies, proc = run_stdio_lines(lines, unreachable_env, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert b"Traceback" not in proc.stderr
    assert len(replies) == len(lines)
    of_band = [
        how_answered(reply, echoed(nested_json(depth, "dict")))
        for reply, depth in zip(replies[: len(band)], band, strict=True)  # the rest answers the lines after the band
    ]
    assert ONE_LINE in of_band  # the line that used to kill the process was among those sent
    assert replies[8] == echoed(nested_json(50))
    for reply, depth in zip(replies[9:12], (limit, limit + 2, limit + 200), strict=True):
        assert how_answered(reply, echoed(nested_json(depth, "dict"))) in (ONE_LINE, REFUSED)
    assert replies[12] == echoed(nested_json(50))
    listed = json.loads(replies[13])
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
    """What a client sends, counting the longest line read back.

    One long line (far past the limit unless one is given), then a request.
    """

    def __init__(self, request: bytes, first: bytes | None = None) -> None:
        opening = first if first is not None else b"x" * (MAX_MESSAGE_BYTES + 50_000)
        self.sent = io.BytesIO(opening + b"\n" + request + b"\n")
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


def test_a_message_of_exactly_the_limit_is_answered_through_the_transport(unreachable_env: dict[str, str]) -> None:
    """The transport reads a line up to MAX_MESSAGE_BYTES and one byte more, and hands it over with its newline: a
    message of exactly the limit arrived as one byte more than the limit, and handle_line refused it as exceeding it.
    The limit is on the message: through main() the limit is answered, one byte more is the parse error, and the
    request after it is answered as usual."""
    lines = [
        sized_ping(MAX_MESSAGE_BYTES - 1),
        sized_ping(MAX_MESSAGE_BYTES),
        sized_ping(MAX_MESSAGE_BYTES + 1),
        json.dumps(rpc(1, "tools/list")).encode(),
    ]
    replies = main_answers(unreachable_env, lines)
    assert replies[:2] == [b'{"jsonrpc":"2.0","id":1,"result":{}}'] * 2
    assert "exceeds" in json.loads(replies[2])["error"]["message"]
    assert "tools" in json.loads(replies[3])["result"]


def test_a_message_of_exactly_the_limit_costs_no_byte_more_of_memory(unreachable_env: dict[str, str]) -> None:
    """Taking the message of exactly the limit costs nothing in memory: its line and its newline are read by the same
    readline of MAX_MESSAGE_BYTES and one byte more, and nothing is read past the newline."""
    flood = Flood(json.dumps(rpc(1, "tools/list")).encode(), first=sized_ping(MAX_MESSAGE_BYTES))
    stdout = io.BytesIO()
    assert entry.main(cast(BinaryIO, flood), stdout, env=unreachable_env) == 0
    assert flood.longest == MAX_MESSAGE_BYTES + 1
    answered, listed = (json.loads(line) for line in stdout.getvalue().splitlines())
    assert answered == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert "tools" in listed["result"]


def test_a_carriage_return_before_the_newline_is_a_byte_of_the_message(unreachable_env: dict[str, str]) -> None:
    """A line ended by CRLF: the newline is not counted, the carriage return before it is — it is not what ends the
    line. Through the transport a CRLF client has one byte less than one ending lines with LF, and a message of
    exactly the limit is still refused, as it was."""
    lines = [sized_ping(MAX_MESSAGE_BYTES - 1) + b"\r", sized_ping(MAX_MESSAGE_BYTES) + b"\r"]
    answered, refused = main_answers(unreachable_env, lines)
    assert answered == b'{"jsonrpc":"2.0","id":1,"result":{}}'
    assert "exceeds" in json.loads(refused)["error"]["message"]
