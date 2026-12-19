"""The query log: what a tool call leaves in the file, and that the file never gets in the way."""

from __future__ import annotations

import contextvars
import errno
import io
import json
import os
import platform
import stat
import sys
from pathlib import Path
from typing import Any

import pytest

from pg_explorer_mcp import __main__ as entry
from pg_explorer_mcp.db import Counters, Database, rows_of_call
from pg_explorer_mcp.protocol import PARSE_ERROR
from pg_explorer_mcp.querylog import Mark, QueryLog
from pg_explorer_mcp.tools import Tool, ToolError, build_tools
from tests.helpers import ROOT, least_depth_that, nested_json, request_with_id, rpc, strict_json


def entries(path: Path) -> list[dict[str, Any]]:
    """The lines of the log, each loaded the way a strict reader loads it: Infinity is not JSON."""
    return [strict_json(line) for line in path.read_bytes().splitlines()]


def tools_with(query_log: QueryLog, db: Database) -> dict[str, Tool]:
    return {tool.name: tool for tool in build_tools(db, str(ROOT), profile="analyst", query_log=query_log)}


@pytest.fixture
def log_file(tmp_path: Path) -> Path:
    return tmp_path / "queries.jsonl"


def logged(env: dict[str, str], log_file: Path) -> dict[str, str]:
    """The environment with the query log on and the tools of an analyst, run_select among them."""
    return dict(env, PG_EXPLORER_MCP_QUERY_LOG=str(log_file), PG_EXPLORER_MCP_PROFILE="analyst")


def answers(env: dict[str, str], lines: list[bytes]) -> list[dict[str, Any]]:
    """What the server answers to these very lines, in-process."""
    stdout = io.BytesIO()
    assert entry.main(io.BytesIO(b"".join(line + b"\n" for line in lines)), stdout, env=env) == 0
    return [strict_json(line) for line in stdout.getvalue().splitlines()]


def status_line() -> bytes:
    return json.dumps(rpc(2, "tools/call", {"name": "status", "arguments": {}})).encode()


def text_of(reply: dict[str, Any]) -> str:
    return str(reply["result"]["content"][0]["text"])


def test_a_late_threads_rows_stay_with_the_call_they_belong_to() -> None:
    """A stand's thread may finish its statement after its call answered, before its own deadline: the
    pool's totals then grow inside the next call's window, but that call's line does not count them."""
    database = Database({"PGPORT": "not-a-number"})  # its counters stand for the pool's running totals
    first, second = Counters(), Counters()
    with rows_of_call(first):
        context = contextvars.copy_context()  # what a stand's thread of the first call starts with
    with rows_of_call(second):  # the next call, in whose window the late thread lands
        context.run(database._counted, 7)  # the late statement of the first call
        database._counted(2)  # a statement of this one
    assert (database.statements_run, database.rows_read) == (2, 9)  # the pool's totals hold both
    assert (first.rows, second.rows) == (7, 2)  # each call's own counters hold its own


def test_the_line_counts_the_rows_of_the_call(tmp_path: Path) -> None:
    """The line says the rows this call read — from the call's own counters, not the pool's window."""
    database = Database({"PGPORT": "not-a-number"})
    log = QueryLog(str(tmp_path / "queries.jsonl"), db=database)
    mark = log.start()
    with rows_of_call(mark.call if mark.call is not None else Counters()):
        database._counted(3)
    log.write(mark, "run_select", {"query": "SELECT 3"}, "ok")
    [entry_line] = entries(tmp_path / "queries.jsonl")
    assert entry_line["rows"] == 3


def test_the_log_is_off_unless_a_file_is_named(
    unreachable_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    db = Database(unreachable_env)
    assert "query log: off" in tools_with(QueryLog.from_env({}, db), db)["status"].call({})
    assert list(tmp_path.iterdir()) == []


def test_a_home_relative_path_is_expanded() -> None:
    assert QueryLog.from_env({"PG_EXPLORER_MCP_QUERY_LOG": "~/queries.jsonl"}).path == str(
        Path.home() / "queries.jsonl"
    )


def test_every_call_leaves_one_line_whatever_its_outcome(unreachable_env: dict[str, str], log_file: Path) -> None:
    db = Database(unreachable_env)
    tools = tools_with(QueryLog.from_env({"PG_EXPLORER_MCP_QUERY_LOG": str(log_file)}, db), db)
    assert f"query log: {log_file}" in tools["status"].call({})
    with pytest.raises(ToolError):
        tools["run_select"].call({"query": "DELETE FROM orders"})
    with pytest.raises(ToolError):
        tools["sample_rows"].call({"table": "orders", "rows": 5})
    with pytest.raises(ToolError):
        tools["list_tables"].call({})

    logged = entries(log_file)
    assert [(entry["tool"], entry["outcome"]) for entry in logged] == [
        ("status", "ok"),
        ("run_select", "refused"),
        ("sample_rows", "error"),
        ("list_tables", "unavailable"),
    ]
    refused = logged[1]
    assert refused["arguments"] == {"query": "DELETE FROM orders"}
    assert refused["message"].startswith("DELETE is not allowed: this server only reads")
    assert (refused["role"], refused["database"]) == ("pg_mcp_test", "pg_mcp_test")
    assert refused["pid"] == os.getpid()
    assert refused["python"] == platform.python_version()
    assert refused["time"].endswith("Z")
    assert all("rows" not in entry for entry in logged)  # no statement reached the database
    assert all(entry["duration_ms"] >= 0 for entry in logged)


def test_lines_are_appended_to_what_is_already_there(unreachable_env: dict[str, str], log_file: Path) -> None:
    log_file.write_text('{"earlier": true}\n', encoding="utf-8")
    db = Database(unreachable_env)
    tools_with(QueryLog(str(log_file), db), db)["status"].call({})
    assert [entry.get("tool", "earlier") for entry in entries(log_file)] == ["earlier", "status"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_a_new_file_is_readable_by_its_owner_only(unreachable_env: dict[str, str], log_file: Path) -> None:
    db = Database(unreachable_env)
    status = tools_with(QueryLog(str(log_file), db), db)["status"]
    assert "readable by other users" not in status.call({})  # no file yet: nothing to warn about
    assert stat.S_IMODE(log_file.stat().st_mode) == 0o600
    assert "readable by other users" not in status.call({})


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
@pytest.mark.parametrize(
    ("mode", "open_to"), [(0o600, ""), (0o640, "the group"), (0o604, "others"), (0o644, "the group and others")]
)
def test_a_file_that_existed_before_keeps_its_mode_and_status_warns_when_others_can_read_it(
    unreachable_env: dict[str, str], log_file: Path, mode: int, open_to: str
) -> None:
    """Only a new file is made readable by its owner alone (ADR 0005). One that existed before keeps its permissions
    and receives SQL literals all the same, and status said nothing. The file is the user's: the server changes nothing
    on it and says so in a warning; the user's chmod 600, and the warning is gone without a restart."""
    log_file.write_text("", encoding="utf-8")
    log_file.chmod(mode)
    db = Database(unreachable_env)
    status = tools_with(QueryLog(str(log_file), db), db)["status"]
    warning = f"warning: the query log {log_file} is readable by other users: chmod 600 {log_file}"
    assert (warning in status.call({}).splitlines()) is (open_to != "")  # the first status says it already
    assert stat.S_IMODE(log_file.stat().st_mode) == mode  # nothing was changed on the file
    assert [line["tool"] for line in entries(log_file)] == ["status"]  # and the line went in as before
    log_file.chmod(0o600)
    assert warning not in status.call({}).splitlines()


def test_a_file_that_is_not_there_has_nothing_to_warn_about(unreachable_env: dict[str, str], tmp_path: Path) -> None:
    """No line is written yet, or logrotate moved the file away: the next file is created readable by its owner
    alone. Here the folder is missing altogether: the log's problem is said, and nothing of a mode."""
    target = tmp_path / "missing" / "queries.jsonl"
    db = Database(unreachable_env)
    status = tools_with(QueryLog(str(target), db), db)["status"]
    status.call({})  # this call's own line is the first that cannot be written
    text = status.call({})
    assert f"query log: {target}, not written: " in text
    assert "readable by other users" not in text


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
@pytest.mark.usefixtures("russian")
def test_status_warns_in_russian_of_a_log_other_users_can_read(unreachable_env: dict[str, str], tmp_path: Path) -> None:
    log_file = tmp_path / "queries.jsonl"
    log_file.write_text("", encoding="utf-8")
    log_file.chmod(0o644)
    db = Database(unreachable_env)
    status = tools_with(QueryLog(str(log_file), db), db)["status"]
    warned = f"предупреждение: журнал запросов {log_file} могут читать и другие пользователи: chmod 600 {log_file}"
    assert warned in status.call({}).splitlines()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlinks and O_NOFOLLOW")
def test_a_symlink_in_place_of_the_file_is_refused(unreachable_env: dict[str, str], tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("untouched\n", encoding="utf-8")
    link = tmp_path / "queries.jsonl"
    link.symlink_to(victim)
    db = Database(unreachable_env)
    status = tools_with(QueryLog(str(link), db), db)["status"]
    status.call({})
    assert f"query log: {link}, not written: " in status.call({})
    assert "readable by other users" not in status.call({})  # a link in its place is a problem already
    assert victim.read_text(encoding="utf-8") == "untouched\n"


def test_a_relative_path_is_refused_and_nothing_is_written(
    unreachable_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    db = Database(unreachable_env)
    status = tools_with(QueryLog.from_env({"PG_EXPLORER_MCP_QUERY_LOG": "queries.jsonl"}, db), db)["status"].call({})
    assert "query log: queries.jsonl, not written: the path must be absolute" in status
    assert list(tmp_path.iterdir()) == []


def test_a_file_that_cannot_be_written_never_breaks_a_call(unreachable_env: dict[str, str], tmp_path: Path) -> None:
    target = tmp_path / "missing" / "queries.jsonl"
    db = Database(unreachable_env)
    status = tools_with(QueryLog(str(target), db), db)["status"]
    status.call({})  # the line about this call cannot be written: its folder does not exist
    assert f"query log: {target}, not written: " in status.call({})
    target.parent.mkdir()
    status.call({})  # this one is written, and the problem is gone
    assert "not written" not in status.call({})
    assert len(entries(target)) == 2


def test_a_bug_is_logged_as_failed_and_still_raised(log_file: Path) -> None:
    def broken(_arguments: dict[str, Any]) -> str:
        raise RuntimeError("boom")

    tool = Tool("broken", "Broken", "Always fails.", {}, broken, query_log=QueryLog(str(log_file)))
    with pytest.raises(RuntimeError, match="boom"):
        tool.call({})
    [entry] = entries(log_file)
    assert (entry["outcome"], entry["message"], entry["role"]) == ("failed", "RuntimeError: boom", None)


@pytest.mark.usefixtures("russian")
def test_status_speaks_russian_about_the_log(unreachable_env: dict[str, str], tmp_path: Path) -> None:
    db = Database(unreachable_env)
    assert "журнал запросов: выключен" in tools_with(QueryLog(None, db), db)["status"].call({})
    relative = tools_with(QueryLog("queries.jsonl", db), db)["status"].call({})
    assert "журнал запросов: queries.jsonl, запись не удалась: путь должен быть абсолютным" in relative
    assert not (tmp_path / "queries.jsonl").exists()


class TestWhatTheLogCannotHold:
    """The log never raises on a tool's behalf (ADR 0005): not over an argument it cannot encode, not over a write
    the file took in part. Each of these ended the call in -32603 Internal error with a traceback, or left the
    file holding a line no reader can load while status said all was well."""

    def test_a_lone_surrogate_in_an_argument_is_written_as_its_escape_and_the_call_keeps_its_answer(
        self, unreachable_env: dict[str, str], log_file: Path
    ) -> None:
        """One half of a surrogate pair, the way a client that splits it sends it: no text UTF-8 can carry. With
        the log on the tool answered -32603 for it; with the log off, its own isError result."""
        query = "SELECT '" + "\ud800" + "'"
        call = json.dumps(rpc(1, "tools/call", {"name": "run_select", "arguments": {"query": query}})).encode()
        with_log = answers(logged(unreachable_env, log_file), [call, status_line()])
        [without] = answers(dict(unreachable_env, PG_EXPLORER_MCP_PROFILE="analyst"), [call])
        assert with_log[0] == without
        assert with_log[0]["result"]["isError"] is True
        logged_lines = entries(log_file)
        assert [(line["tool"], line["outcome"]) for line in logged_lines] == [
            ("run_select", "refused"),  # by the SQL check, which refuses a lone surrogate before anything runs
            ("status", "ok"),
        ]
        assert logged_lines[0]["arguments"] == {"query": query}
        assert b"\\ud800'" in log_file.read_bytes()  # the escape in the file: the line is still JSON
        assert f"query log: {log_file}" in text_of(with_log[1])
        assert "not written" not in text_of(with_log[1])

    def test_a_short_write_is_finished_and_status_never_notices(
        self, unreachable_env: dict[str, str], log_file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """os.write may write a part of what it was asked to and say so by the number it returns: on a RAM disk of
        2 MB it wrote 3 595 of 7 000 208 bytes and raised nothing. Unnoticed, the file kept half a line with the
        next one glued to it."""
        real_write = os.write

        def half(descriptor: int, data: Any) -> int:
            return real_write(descriptor, bytes(data)[: max(1, len(data) // 2)])

        monkeypatch.setattr(os, "write", half)
        db = Database(unreachable_env)
        tools = tools_with(QueryLog(str(log_file), db), db)
        for _ in range(3):
            tools["status"].call({})
        assert "not written" not in tools["status"].call({})  # the fourth, and every line whole
        assert [line["tool"] for line in entries(log_file)] == ["status"] * 4

    def test_a_write_that_puts_out_nothing_is_a_problem_the_call_survives(
        self, unreachable_env: dict[str, str], log_file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def nothing(_descriptor: int, _data: Any) -> int:
            return 0

        monkeypatch.setattr(os, "write", nothing)
        db = Database(unreachable_env)
        tools = tools_with(QueryLog(str(log_file), db), db)
        assert "database: unavailable" in tools["status"].call({})
        # Said as the system says an OSError: "[Errno 5] …" here, "[WinError 5] …" on Windows.
        problem = str(OSError(errno.EIO, "nothing written of the line", str(log_file)))
        assert f"query log: {log_file}, not written: {problem}" in tools["status"].call({})
        assert log_file.read_bytes() == b""

    def test_a_number_past_every_number_is_written_as_its_text(self, log_file: Path) -> None:
        """1e400 on the wire is a float that is infinite: written as Infinity it made the line one no strict
        reader loads."""
        query_log = QueryLog(str(log_file))
        query_log.write(
            query_log.start(), "run_select", {"rows": 1e400, "deep": [float("nan"), {"limit": (-1e400,)}]}, "ok"
        )
        [line] = entries(log_file)
        assert line["arguments"] == {"rows": "inf", "deep": ["nan", {"limit": ["-inf"]}]}
        assert query_log.problem is None

    def test_a_number_past_every_number_on_the_wire_leaves_a_line_that_is_json(
        self, unreachable_env: dict[str, str], log_file: Path
    ) -> None:
        call = (
            b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"run_select",'
            b'"arguments":{"query":"SELECT 1","rows":1e400}}}'
        )
        [reply] = answers(logged(unreachable_env, log_file), [call])
        assert reply["result"]["isError"] is True  # rows is no argument of run_select: as without the log
        [line] = entries(log_file)
        assert (line["arguments"]["query"], line["arguments"]["rows"], line["outcome"]) == ("SELECT 1", "inf", "error")

    def test_arguments_nested_past_the_logs_own_encoder_are_left_out_and_the_call_keeps_its_answer(
        self, unreachable_env: dict[str, str], log_file: Path
    ) -> None:
        """json's decoder in the protocol takes the arguments; its encoder in the log sits five frames deeper and
        does not. The depth is asked of the server itself: the limits move with the Python and, on 3.9, with
        every frame on the stack."""

        def decodes(depth: int) -> bool:
            [reply] = answers(unreachable_env, [request_with_id(nested_json(depth, "dict"))])
            return "result" in reply or reply["error"]["code"] != PARSE_ERROR

        near = least_depth_that(decodes)
        # params and arguments are the two levels around the value: one short of the decoder's limit.
        call = (
            b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"run_select","arguments":'
            + nested_json(near - 3, "dict")
            + b"}}"
        )
        with_log = answers(logged(unreachable_env, log_file), [call, status_line()])
        [without] = answers(dict(unreachable_env, PG_EXPLORER_MCP_PROFILE="analyst"), [call])
        assert with_log[0] == without
        assert with_log[0]["result"]["isError"] is True
        assert f"query log: {log_file}, not written: " in text_of(with_log[1])
        assert [line["tool"] for line in entries(log_file)] == ["status"]  # not the call whose line could not be made

    def test_a_bug_in_the_log_never_substitutes_its_failure_for_the_tools_answer(
        self, unreachable_env: dict[str, str], log_file: Path
    ) -> None:
        """Whatever the log's own bug is: the tool has run, and its answer is the call's."""

        class Broken(QueryLog):
            def write(
                self, _mark: Mark, _tool: str, _arguments: Any, _outcome: str, _message: str | None = None
            ) -> None:
                raise RuntimeError("the log is broken")

        db = Database(unreachable_env)
        tools = tools_with(Broken(str(log_file), db), db)
        assert "database: unavailable" in tools["status"].call({})
        assert f"query log: {log_file}, not written: RuntimeError: the log is broken" in tools["status"].call({})
        assert not log_file.exists()
