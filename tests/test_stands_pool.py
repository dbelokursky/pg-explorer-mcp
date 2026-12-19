"""The pool of stands: calls over several stands, the tools with every stand unreachable, late and silent hosts,
the server entry that speaks the registry. The registry itself: test_stands.py."""

from __future__ import annotations

import contextvars
import io
import json
import socket
import stat
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pg8000.exceptions
import pytest

from pg_explorer_mcp import __main__ as entry
from pg_explorer_mcp import compare, db, health, stand_tools
from pg_explorer_mcp.db import (
    Database,
    DatabaseUnavailableError,
    QueryFailedError,
    time_budget,
)
from pg_explorer_mcp.glossary import Glossary
from pg_explorer_mcp.queries import SavedQueries
from pg_explorer_mcp.querylog import QueryLog
from pg_explorer_mcp.stand_tools import STAND_ONLY_TOOLS, STAND_PROFILES, build_stand_tools
from pg_explorer_mcp.stands import (
    Call,
    Pool,
    Registry,
    StandError,
    Target,
)
from pg_explorer_mcp.tools import ALL_SCHEMAS_SQL, PROFILES, NothingLine, Tool, ToolError, build_tools
from tests.helpers import ROOT, STANDS_ON, by_name, loaded, rpc, sections, write


class TestCall:
    """The state of one call over stands, written by the call alone, and not at all once it has answered."""

    def test_a_note_that_comes_after_the_call_answered_is_taken_by_none(self) -> None:
        call = Call()
        assert call.note("dev1", "ok") is True
        with time_budget(-1):  # this thread's deadline is past: the call it worked for has answered
            assert call.note("dev2", "error") is False
        assert call.outcomes == {"dev1": "ok"}
        assert call.log_context() == {"stands": {"dev1": "ok"}}

    def test_the_login_names_the_stand_and_schema_until_the_call_answers(self, registry: Registry) -> None:
        target = registry.targets[0]
        call = Call(login=target)
        assert call.log_context() == {"stand": target.stand, "schema": target.schema}
        call.answered(["dev9"], "skipped")
        assert call.log_context() == {"stands": {"dev9": "skipped"}}  # the outcomes, not the login, which is no one's


class TestPool:
    def test_connections_open_on_demand_and_only_the_recent_ones_stay(self, registry: Registry, tmp_path: Path) -> None:
        pool = Pool(registry, {"PGPASSFILE": str(tmp_path / "absent")}, limit=2)
        first, second, third = registry.targets[:3]
        assert pool.open_count() == 0
        database = pool.database(first)
        assert pool.database(first) is database
        pool.database(second)
        pool.database(third)  # the first is the least recently used now
        assert pool.open_count() == 2
        assert pool.database(first) is not database
        pool.close()
        assert pool.open_count() == 0

    def test_at_least_one_connection_stays(self, registry: Registry) -> None:
        assert Pool(registry, {}, limit=0).limit == 1

    def test_the_query_log_sees_the_login_in_use(self, registry: Registry, tmp_path: Path) -> None:
        pool = Pool(registry, {"PGPASSFILE": str(tmp_path / "absent")})
        assert (pool.settings, pool.log_context(), pool.statements_run, pool.rows_read) == (None, {}, 0, 0)
        pool.database(registry.targets[1])
        assert pool.log_context() == {"stand": "dev1", "schema": "shipping"}
        assert pool.settings is not None
        assert (pool.settings.user, pool.settings.database) == ("shipping", "orders")

    def test_the_connect_timeout_is_the_sections_else_the_entrys(self, registry: Registry) -> None:
        target = registry.targets[0]
        assert Pool(registry, {}).connect_timeout(target) == 10
        assert Pool(registry, {"PG_EXPLORER_MCP_SOCKET_TIMEOUT_S": "20"}).connect_timeout(target) == 20
        assert Pool(registry, {"PG_EXPLORER_MCP_SOCKET_TIMEOUT_S": "ten"}).connect_timeout(target) == 10
        assert (
            Pool(registry, {"PG_EXPLORER_MCP_SOCKET_TIMEOUT_S": "²"}).connect_timeout(target) == 10
        )  # a digit to isdigit, no number to int
        slow = replace(target, options={**target.options, "connect_timeout": "3"})
        assert Pool(registry, {"PG_EXPLORER_MCP_SOCKET_TIMEOUT_S": "20"}).connect_timeout(slow) == 3

    def test_a_statement_timeout_of_zero_is_no_limit_not_the_default(self, registry: Registry) -> None:
        target = registry.targets[0]
        assert Pool(registry, {}).statement_timeout(target) == 5
        assert Pool(registry, {"PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS": "0"}).statement_timeout(target) == 0
        assert Pool(registry, {"PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS": "7000"}).statement_timeout(target) == 7

    def test_a_thread_of_a_call_over_several_stands_leaves_the_login_of_the_call_alone(
        self, registry: Registry, tmp_path: Path
    ) -> None:
        pool = Pool(registry, {"PGPASSFILE": str(tmp_path / "absent")})
        first, second = registry.targets[:2]
        pool.database(first)
        taken: list[object] = []

        def take(due: float) -> None:
            db.answer_by(due)
            try:
                taken.append(pool.database(second))
            except db.OverdueError:
                taken.append("overdue")

        for due in (time.monotonic() + 60, time.monotonic() - 1):
            thread = threading.Thread(target=contextvars.copy_context().run, args=(take, due))
            thread.start()
            thread.join()
        assert pool.current == first  # the query log names the login of the call, whatever its threads took
        assert isinstance(taken[0], Database)
        assert taken[1] == "overdue"  # a thread whose call has answered takes no connection
        assert pool.open_count() == 2
        assert db.worker() is False  # the marker is the thread's own: the call's thread is the call still

    def test_a_connection_stays_while_a_thread_that_took_it_runs_whoever_took_it_since(
        self, registry: Registry, tmp_path: Path
    ) -> None:
        """A late stand's thread took it, then the next call: closing it then would cut the late statement short."""
        pool = Pool(registry, {"PGPASSFILE": str(tmp_path / "absent")}, limit=1)
        first, second = registry.targets[:2]
        took, done = threading.Event(), threading.Event()

        def late() -> None:
            db.answer_by(time.monotonic() + 60)
            pool.database(first)
            took.set()
            done.wait(5)

        thread = threading.Thread(target=contextvars.copy_context().run, args=(late,))
        thread.start()
        took.wait(5)
        pool.database(first)  # the next call, on the same stand
        pool.database(second)  # then another stand: the first is the oldest connection beyond the limit
        assert pool.open_count() == 2
        done.set()
        thread.join()
        pool.trim()
        assert pool.open_count() == 1

    def test_the_calls_own_thread_under_a_time_budget_is_still_the_call(
        self, registry: Registry, tmp_path: Path
    ) -> None:
        """db_health bounds its queries with time_budget, which sets the same deadline a stand's thread of a call over
        several stands gets from answer_by. The calling thread used to be taken for such a thread: the query log
        named no login, the pool grew past its limit, and the thread became a user of every connection."""
        pool = Pool(registry, {"PGPASSFILE": str(tmp_path / "absent")}, limit=2)
        first, second, third = registry.targets[:3]
        assert db.worker() is False
        with time_budget(5):
            pool.database(first)
            pool.database(second)
            pool.database(third)
            assert pool.current == third
            assert pool.log_context() == {"stand": "dev1", "schema": "billing"}
            assert (pool.open_count(), pool.limit) == (2, 2)  # trimmed, as by any call of the calling thread
        assert db.worker() is False

    def test_a_connection_taken_under_a_time_budget_is_closed_when_its_section_changes(self, tmp_path: Path) -> None:
        """The calling thread under a budget used to stay a user of the connection for good: a section that changed
        then never got its old connection closed, since the thread is always alive."""
        file = write(tmp_path / "stands.conf", sections(port="5432"))
        pool = Pool(loaded(STANDS_ON, [file]), {})
        first = pool.registry.targets[0]
        with time_budget(5):
            pool.database(first)
        assert pool.open_count() == 1
        write(file, sections(port="65432"))
        assert pool.refresh()
        pool.database(first)  # the section as the registry holds it now: another connection
        assert pool.open_count() == 1


class Counted(Database):
    """A connection that counts how many times it was closed: one the pool put away is seen closed, not assumed."""

    def __init__(self, env: Mapping[str, str] | None = None, counters: db.Counters | None = None) -> None:
        super().__init__(env, counters)
        self.closes = 0

    def close(self) -> None:
        self.closes += 1
        super().close()


class TestSectionChangedWhileConnecting:
    """The section changes while a stand's thread is still making its connection, outside the lock: the calling
    thread, which meanwhile took a connection of the changed section, keeps it; and the calling thread is a user of
    what it takes, as a stand's thread is, so nothing closes under it. With nobody asking meanwhile, the connection
    the thread made from the section as it was is not installed under the name: the section is taken again."""

    @staticmethod
    def noted_when_closed(database: Database, monkeypatch: pytest.MonkeyPatch) -> list[int]:
        """Where every closing of the connection is put, the closing itself going on."""
        closed: list[int] = []
        close = database.close

        def closing() -> None:
            closed.append(1)
            close()

        monkeypatch.setattr(database, "close", closing)
        return closed

    def test_the_calling_threads_fresh_connection_is_not_closed_under_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A stand's thread took the section as its call began and was still making its Database (the password store
        was slow) when the section changed and the next call took a connection of the new one. Under its second lock
        the thread put away «the connection of the section as it was», which was the calling thread's fresh one, and
        closed it under it: the statement on it met a network error and ran once more on a new session."""
        file = write(tmp_path / "stands.conf", sections(port="5432"))
        pool = Pool(loaded(STANDS_ON, [file]), {})
        first = pool.registry.targets[0]
        making, made = threading.Event(), threading.Event()
        build = Database
        built: list[Database] = []

        def slowly(env: dict[str, str], counters: db.Counters | None = None) -> Database:
            database = build(env, counters=counters)
            built.append(database)
            if len(built) == 1:  # the stand's thread, whose password store takes a while to answer
                making.set()
                made.wait(5)
            return database

        monkeypatch.setattr("pg_explorer_mcp.stands.Database", slowly)

        def stand() -> None:
            db.answer_by(time.monotonic() + 60)
            try:
                pool.database(first)
            finally:
                pool.done()

        thread = threading.Thread(target=contextvars.copy_context().run, args=(stand,))
        thread.start()
        assert making.wait(5)
        try:
            write(file, sections(port="65432"))  # the section changes meanwhile
            assert pool.refresh()
            mine = pool.database(first)  # the calling thread: a connection of the section as it is now
            closed = self.noted_when_closed(mine, monkeypatch)
        finally:
            made.set()
        thread.join(5)
        assert closed == []  # not under the calling thread, which took it and is not over it
        assert pool.database(first) is mine  # still the section's connection: the old section was not brought back
        assert pool.settings is not None
        assert pool.settings.port == 65432
        assert pool.open_count() == 1

    def test_the_calling_threads_connection_is_retired_not_closed_while_it_holds_it(
        self, registry: Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """trim() closed the calling thread's own connection beyond the limit: it was no user of what it took. Now it
        is retired, as a stand's thread's is, and closes once the call is over (done)."""
        pool = Pool(registry, {"PGPASSFILE": str(tmp_path / "absent")}, limit=1)
        first, second = registry.targets[:2]
        mine = pool.database(first)
        closed = self.noted_when_closed(mine, monkeypatch)

        def stand() -> None:
            db.answer_by(time.monotonic() + 60)
            try:
                pool.database(second)
            finally:
                pool.done()

        thread = threading.Thread(target=contextvars.copy_context().run, args=(stand,))
        thread.start()
        thread.join(5)
        pool.trim()  # two connections, one allowed: the calling thread's is the oldest
        assert closed == []  # retired: closed when the calling thread is over it, not under it
        assert pool.open_count() == 2
        pool.done()
        assert closed == [1]
        assert pool.open_count() == 1

    def test_a_connection_made_from_the_section_as_it_was_is_not_installed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The same, with nobody asking meanwhile. Under its second lock the pool found nothing to put away, and the
        stand's thread installed its own connection, made from the section as it was, under the name, and took it: its
        statement ran where the section used to point, and the next call found the stale connection under the name."""
        file = write(tmp_path / "stands.conf", sections(port="5432"))
        pool = Pool(loaded(STANDS_ON, [file]), {})
        first = pool.registry.targets[0]
        making, made = threading.Event(), threading.Event()
        built: list[Counted] = []

        def slowly(env: dict[str, str], counters: db.Counters | None = None) -> Database:
            database = Counted(env, counters=counters)
            built.append(database)
            if len(built) == 1:  # the stand's thread, whose password store takes a while to answer
                making.set()
                made.wait(5)
            return database

        monkeypatch.setattr("pg_explorer_mcp.stands.Database", slowly)
        taken: list[Database] = []

        def stand() -> None:
            db.answer_by(time.monotonic() + 60)
            try:
                taken.append(pool.database(first))
            finally:
                pool.done()

        thread = threading.Thread(target=contextvars.copy_context().run, args=(stand,))
        thread.start()
        assert making.wait(5)
        try:
            # The section changes meanwhile, its login included, and nobody asks for a connection.
            write(
                file,
                sections(port="65432").replace("[dev1.orders.billing]\n", "[dev1.orders.billing]\nuser=auditor\n", 1),
            )
            assert pool.refresh()
        finally:
            made.set()
        thread.join(5)
        assert not thread.is_alive()
        changed = next(target for target in pool.registry.targets if target.name == first.name)
        assert taken[0].configured_with(changed.env({}))  # the thread's connection is the changed section's
        # The one made from the section as it was is closed, not installed; the thread made another.
        assert [database.closes for database in built] == [1, 0]
        assert pool.database(first) is taken[0]  # the connection under the name is the thread's
        assert pool.settings is not None
        assert (pool.settings.user, pool.settings.port) == ("auditor", 65432)
        assert pool.open_count() == 1

    def test_a_pooled_connection_retired_under_the_second_lock_is_not_installed_again(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The pool already held the stand's connection when the stand's thread asked, and the section changed
        between the thread's two locks: under the second the pool put that connection away (closed: nobody used it)
        and installed the same closed connection, made from the section as it was, under the name again."""
        file = write(tmp_path / "stands.conf", sections(port="5432"))
        pool = Pool(loaded(STANDS_ON, [file]), {})
        first = pool.registry.targets[0]
        monkeypatch.setattr("pg_explorer_mcp.stands.Database", Counted)
        stale = pool.database(first)  # the calling thread's, of the section as it was; it stays in the pool
        assert isinstance(stale, Counted)
        pool.done()
        section, asked = pool._section, []
        taken: list[Database] = []

        def changing(target: Target) -> tuple[Target, dict[str, str]]:
            asked.append(target.name)
            if len(asked) == 2:  # the stand's thread under its second lock: the section changed since its first
                write(file, sections(port="65432"))
                assert pool.refresh()
            return section(target)

        monkeypatch.setattr(pool, "_section", changing)

        def stand() -> None:
            db.answer_by(time.monotonic() + 60)
            try:
                taken.append(pool.database(first))
            finally:
                pool.done()

        thread = threading.Thread(target=contextvars.copy_context().run, args=(stand,))
        thread.start()
        thread.join(5)
        assert not thread.is_alive()
        assert stale.closes == 1  # put away once, under the second lock
        changed = next(target for target in pool.registry.targets if target.name == first.name)
        assert taken[0] is not stale  # the section was taken again
        assert taken[0].configured_with(changed.env({}))
        assert pool.database(first) is taken[0]
        assert pool.open_count() == 1


class TestBuiltTwice:
    """Two threads each make the connection of a stand, the password store being slow to answer: the pool keeps one,
    both take it, and the other is closed. It holds no socket yet, but it is not dropped without a word either."""

    def test_the_connection_the_pool_did_not_keep_is_closed_once(
        self, registry: Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pool = Pool(registry, {"PGPASSFILE": str(tmp_path / "absent")})
        first = registry.targets[0]
        built: list[Counted] = []
        both = threading.Barrier(2)

        def slowly(env: dict[str, str], counters: db.Counters | None = None) -> Database:
            database = Counted(env, counters=counters)
            built.append(database)
            both.wait(5)  # each thread has made its own before either is installed
            return database

        monkeypatch.setattr("pg_explorer_mcp.stands.Database", slowly)
        taken: list[Database] = []

        def stand() -> None:
            db.answer_by(time.monotonic() + 60)
            try:
                taken.append(pool.database(first))
            finally:
                pool.done()

        threads = [threading.Thread(target=contextvars.copy_context().run, args=(stand,)) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)
        assert len(built) == 2
        kept = next(database for database in built if database.closes == 0)
        assert [database.closes for database in built if database is not kept] == [1]  # the other one, once
        assert taken == [kept, kept]  # both threads took the connection the pool kept
        assert pool.open_count() == 1


class SlowSession:
    """What db.py asks of a pg8000 connection whose every statement takes a while: a stand slower than its budget."""

    def __init__(self, **_kwargs: object) -> None:
        self._usock = SimpleNamespace(settimeout=lambda _seconds: None)

    def run(self, _sql: str, **_params: object) -> list[object]:
        time.sleep(0.08)
        return []

    def execute_simple(self, _sql: str) -> SimpleNamespace:
        time.sleep(0.08)
        return SimpleNamespace(columns=[{"name": "n"}], rows=[])

    def execute_unnamed(self, _sql: str) -> SimpleNamespace:
        time.sleep(0.08)
        return SimpleNamespace(columns=[{"name": "n"}], rows=[])

    def close(self) -> None:
        pass


class TestOfflineTools:
    """The stand tools with every stand unreachable: routing and messages, no database needed."""

    def test_a_tool_keeps_its_name_and_its_description_in_both_modes(self, pool: Pool) -> None:
        """The two builders used to carry a copy each of every title and description: the texts are one table now."""
        one = by_name(build_tools(Database({"PGPORT": "not-a-number"}), str(ROOT), profile="analyst"))
        many = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        assert set(many) - set(one) == {"list_schemas", "compare_schema"}  # the tools only a server with stands has
        for name, tool in many.items():
            if name in one:
                assert tool.title == one[name].title, name
                assert tool.description.startswith(one[name].description), name  # status adds a note on stands

    @pytest.mark.parametrize("profile", list(PROFILES))
    def test_every_profile_has_the_stand_tools_right_after_the_tools_they_follow(
        self, pool: Pool, profile: str
    ) -> None:
        names = [tool.name for tool in build_stand_tools(pool, str(ROOT), profile=profile)]
        # run_saved_query appears only when the group saved queries: without a file it is not offered.
        assert names == [name for name in STAND_PROFILES[profile] if name != "run_saved_query"]
        assert [name for name in names if name not in STAND_ONLY_TOOLS] == [
            name for name in PROFILES[profile] if name != "run_saved_query"
        ]
        assert [names[names.index(after) + 1] for after in STAND_ONLY_TOOLS.values()] == list(STAND_ONLY_TOOLS)

    def test_a_saved_query_on_a_stand_uses_the_schemas_login(self, pool: Pool, tmp_path: Path) -> None:
        file = write(tmp_path / "queries.conf", "[one]\nquery = SELECT 1\n")
        saved = SavedQueries.from_env({"PG_EXPLORER_MCP_QUERIES_FILE": str(file)})
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst", saved=saved))
        lines = tools["run_saved_query"].call({"stand": "dev1", "schema": "shipping", "name": "one"}).splitlines()
        assert lines[0] == "dev1 / orders / shipping"
        assert lines[1].startswith("  ")  # why the stand did not answer, under its label

    def test_status_tells_of_a_query_refused_after_an_edit(self, pool: Pool, tmp_path: Path) -> None:
        """Status showed the warnings of start-up only: the query was gone, and nothing said why."""
        file = write(tmp_path / "queries.conf", "[one]\nquery = SELECT 1\n")
        found = SavedQueries.from_env({"PG_EXPLORER_MCP_QUERIES_FILE": str(file)})
        tools = by_name(build_stand_tools(pool, str(ROOT), saved=found))
        assert "left out" not in tools["status"].call({})
        write(file, "[one]\nquery = SELECT 1\n[oops]\nquery = DELETE FROM orders\n")
        assert "warning: Query oops was left out:" in tools["status"].call({})

    def test_the_stand_status_counts_the_entries_it_warns_about(self, pool: Pool, tmp_path: Path) -> None:
        """The same frame as the single database's status: the glossary is re-read before it is counted."""
        path = write(tmp_path / "glossary.conf", "[term orders]\nen = Orders of the shop\n")
        found = Glossary.from_env({"PG_EXPLORER_MCP_GLOSSARY_FILE": str(path)})
        status = by_name(build_stand_tools(pool, str(ROOT), glossary=found))["status"]
        assert f"glossary: 1 entry from {path}" in status.call({}).splitlines()
        write(path, "[term orders]\nen = Orders of the shop\n[term parcels]\nen = Parcels\njust words\n")
        lines = status.call({}).splitlines()
        assert f"glossary: 2 entries from {path}" in lines
        assert "warning: line 5 is neither [section] nor key=value" in lines
        assert lines.index("warning: line 5 is neither [section] nor key=value") > lines.index(
            f"glossary: 2 entries from {path}"
        )

    def test_the_schema_profile_in_full(self) -> None:
        assert STAND_PROFILES["schema"] == (
            "status",
            "list_schemas",
            "list_tables",
            "search_schema",
            "describe_table",
            "compare_schema",
            "schema_diagram",
        )

    def test_every_tool_but_status_needs_a_stand_and_data_needs_a_schema(self, pool: Pool) -> None:
        required = {
            tool.name: tool.describe()["inputSchema"].get("required", [])
            for tool in build_stand_tools(pool, str(ROOT), profile="analyst")
        }
        # search_schema and run_select take stand or stands; the handler insists on one of them.
        assert required == {
            "status": [],
            "list_schemas": ["stand"],
            "list_tables": ["stand"],
            "search_schema": ["text"],
            "describe_table": ["stand", "table"],
            "compare_schema": ["stand_a", "schema"],
            "schema_diagram": ["stand", "schema"],
            "db_health": ["stand"],
            "sample_rows": ["stand", "table"],
            "explain_query": ["stand", "schema", "query"],
            "run_select": ["schema", "query"],
        }

    def test_only_the_analyst_can_ask_explain_to_run_the_query(self, pool: Pool, tools: dict[str, Tool]) -> None:
        analyst = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        assert "analyze" in analyst["explain_query"].properties
        assert "analyze" not in tools["explain_query"].properties
        assert "stand" not in tools["describe_table"].description  # the rule is in the instructions, once

    def test_the_stand_arguments_are_listed_as_they_were(self, pool: Pool, tools: dict[str, Tool]) -> None:
        """Both builders build their arguments with argument() now: a stand's argument keeps its own text."""
        analyst = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        assert analyst["explain_query"].describe()["inputSchema"]["properties"]["analyze"] == {
            "type": "boolean",
            "description": "Run the query for real timings.",
        }
        assert tools["list_tables"].describe()["inputSchema"]["properties"] == {
            "stand": {"type": "string", "description": "One of the stands: dev1–dev2, ift1."},
            "schema": {"type": "string", "description": "One schema; omit for the whole stand."},
            "database": {"type": "string", "description": "Only when the schema is in several databases."},
        }
        assert analyst["run_select"].describe()["inputSchema"]["properties"]["schema"]["description"] == (
            "Schema whose login runs the query; names resolve in it."
        )

    def test_a_saved_query_on_a_stand_is_listed_with_its_schema(self, pool: Pool, tmp_path: Path) -> None:
        """One builder for both modes; on a stand the schema is required, since it is the one the data is read in."""
        file = write(tmp_path / "queries.conf", "[one]\nquery = SELECT 1\n")
        saved = SavedQueries.from_env({"PG_EXPLORER_MCP_QUERIES_FILE": str(file)})
        tool = by_name(build_stand_tools(pool, str(ROOT), profile="analyst", saved=saved))["run_saved_query"]
        schema = tool.describe()["inputSchema"]
        assert (schema["required"], list(schema["properties"])) == (
            ["schema", "name"],
            ["stand", "schema", "database", "name"],
        )

    def test_status_without_a_stand_lists_the_stands_and_connects_nowhere(
        self, pool: Pool, tools: dict[str, Tool]
    ) -> None:
        lines = tools["status"].call({}).splitlines()
        assert "stands: 3 (dev1–dev2, ift1), connections in the registry: 6" in lines
        assert any(line.startswith("access: read only. Nothing can be inserted") for line in lines)
        assert any(line.endswith("stands covers at most 100 stands per call") for line in lines)
        assert "pass stand to status to check that stand's connection" in lines
        assert pool.open_count() == 0

    def test_status_with_a_stand_lists_its_schemas_and_checks_one_login(self, tools: dict[str, Tool]) -> None:
        lines = tools["status"].call({"stand": "dev1"}).splitlines()
        # archive is read as a whole: its schemas come from the catalog, which is out of reach here
        assert lines[-5].startswith("dev1 / archive: Nothing accepts connections at 127.0.0.1:")
        assert lines[-4:-2] == ["dev1 / orders: billing, shipping", "checked with dev1 / archive / billing"]
        assert lines[-2] == "password: not set. Put it into the password store: python3 install.py password"
        assert lines[-1].startswith("database: unavailable. Nothing accepts connections at 127.0.0.1:")

    def test_a_login_the_server_turned_down_is_followed_by_the_next_one(
        self, tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        logins: list[str] = []

        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            assert self.settings is not None
            logins.append(self.settings.user)
            if self.settings.user == "billing":
                raise DatabaseUnavailableError("Login as 'billing' failed", host_down=False)
            return [("orders", "parcels", "r", 10, None)]

        monkeypatch.setattr(Database, "query", query)
        lines = tools["list_tables"].call({"stand": "dev1", "database": "orders"}).splitlines()
        assert logins == ["billing", "shipping"]
        assert lines == ["dev1 / orders", "orders.parcels | table | ~10 rows"]

    def test_a_host_that_did_not_answer_is_not_tried_again_in_the_call(
        self, tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        logins: list[str] = []

        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            assert self.settings is not None
            logins.append(f"{self.settings.database}.{self.settings.user}")
            raise DatabaseUnavailableError("Connecting to db:5432 timed out.", host_down=True)

        monkeypatch.setattr(Database, "query", query)
        lines = tools["search_schema"].call({"stand": "dev1", "text": "parcel"}).splitlines()
        assert logins == ["archive.billing"]  # orders.billing and orders.shipping share the host
        assert lines == [
            "dev1 / archive",
            "  Connecting to db:5432 timed out.",
            "dev1 / orders",
            "  Connecting to db:5432 timed out.",
        ]

    def test_a_timeout_the_driver_wrapped_as_a_network_error_is_not_paid_per_login(
        self, monkeypatch: pytest.MonkeyPatch, pool: Pool, tools: dict[str, Tool]
    ) -> None:
        """From its second read on, pg8000 reports a timeout as InterfaceError("network error") with the
        socket.timeout underneath. It was taken for a host that answered, so the next login on the silent host
        was tried: a timeout per login, against ADR 0006."""
        logins: list[str] = []

        def silence(**kwargs: object) -> None:
            logins.append(str(kwargs["user"]))
            error = pg8000.exceptions.InterfaceError("network error")
            error.__cause__ = socket.timeout("timed out")
            raise error

        monkeypatch.setattr("pg8000.native.Connection", silence)
        lines = tools["list_tables"].call({"stand": "dev1", "database": "orders"}).splitlines()
        assert logins == ["billing"]  # shipping was not tried: the host did not answer
        where = f"127.0.0.1:{pool.registry.targets[0].options['port']}"
        assert lines == [
            "dev1 / orders",
            f"  Connecting to {where} timed out. The host may be behind a firewall or a VPN.",
        ]

    def test_list_schemas_shows_the_databases_of_a_stand(self, tools: dict[str, Tool]) -> None:
        lines = tools["list_schemas"].call({"stand": "Dev1"}).splitlines()
        # a database with one login is listed from its catalog, and here its error stands in for the names
        assert lines[0].startswith("dev1 / archive: Nothing accepts connections at 127.0.0.1:")
        assert lines[1:] == ["dev1 / orders: billing, shipping"]  # a login per schema: the registry, no connection

    def test_list_schemas_reads_the_catalog_for_a_database_with_one_login(
        self, tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        names: list[tuple[str]] = [("hr",), ("shop",)]

        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            assert (self.settings is not None and self.settings.user, sql) == ("billing", ALL_SCHEMAS_SQL)
            return names

        monkeypatch.setattr(Database, "query", query)
        assert tools["list_schemas"].call({"stand": "ift1"}) == "ift1 / orders: hr, shop"
        names = [(f"s{number:03}",) for number in range(101)]
        assert tools["list_schemas"].call({"stand": "ift1"}).endswith("s098, s099 and more, 101 in all")
        names = []
        assert (
            tools["list_schemas"].call({"stand": "ift1"})
            == "ift1 / orders: no schema with tables that billing can read"
        )

    def test_a_database_with_one_login_is_listed_by_what_the_login_reads(
        self, tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        queries: list[tuple[str, dict[str, Any]]] = []

        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            queries.append((sql, params))
            return [("hr", "people", "r", 3, None)]

        monkeypatch.setattr(Database, "query", query)
        assert tools["list_tables"].call({"stand": "ift1"}).splitlines() == [
            "ift1 / orders",
            "hr.people | table | ~3 rows",
        ]
        ((sql, params),) = queries
        assert "has_table_privilege" in sql
        assert "schemas" not in params  # no registry schemas to keep to: the login's privileges decide

    def test_one_database_failing_does_not_hide_the_others(self, pool: Pool, tools: dict[str, Tool]) -> None:
        lines = tools["list_tables"].call({"stand": "dev1"}).splitlines()
        assert [line for line in lines if not line.startswith("  ")] == ["dev1 / archive", "dev1 / orders"]
        assert len(lines) == 4
        assert pool.open_count() == 1  # the refused port was tried once, not once per login

    def test_db_health_keeps_what_the_databases_before_the_budget_read(
        self, monkeypatch: pytest.MonkeyPatch, pool: Pool, tmp_path: Path
    ) -> None:
        """The budget of the stand ran out between two databases: the next one takes no connection (Pool.database
        raises OverdueError), which escaped the tool — FAILED in the query log, INTERNAL_ERROR for the agent — and
        the report of the first database was lost with it. ADR 0009: partial evidence is returned."""
        monkeypatch.setattr("pg8000.native.Connection", SlowSession)
        monkeypatch.setattr(health, "TIME_BUDGET_S", 0.1)
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), query_log=QueryLog(str(log), pool)))
        lines = tools["db_health"].call({"stand": "dev1"}).splitlines()
        budget = "  Query time budget exhausted; this and remaining checks were not completed."
        assert lines[0] == "dev1 / archive"
        assert lines[1].startswith("Checks (")
        assert "context=not_completed" in lines[1]
        assert "Collection context:" in lines  # the first database's report, as far as its budget went
        assert lines[-2:] == ["dev1 / orders", budget]  # the next one took no connection
        assert lines.count(budget) == 2
        assert json.loads(log.read_text(encoding="utf-8"))["outcome"] == "ok"

    def test_an_unknown_database_lists_the_known_ones(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(
            ToolError, match=r"Stand dev1 has no database 'hr' in the registry\. Databases: archive, orders\."
        ):
            tools["search_schema"].call({"stand": "dev1", "text": "order", "database": "hr"})

    @pytest.mark.parametrize(
        ("tool", "arguments", "message"),
        [
            ("explain_query", {"stand": "dev1", "schema": " ", "query": "SELECT 1"}, "Pass schema: on stand dev1"),
            ("explain_query", {"stand": "dev11", "schema": "billing", "query": "SELECT 1"}, "No stand 'dev11'"),
            ("search_schema", {"stand": "dev1", "text": " "}, "text must be a non-empty string"),
            ("list_schemas", {"stand": " "}, "Pass stand, one of: dev1–dev2, ift1."),
        ],
    )
    def test_wrong_arguments_are_explained(
        self, tools: dict[str, Tool], tool: str, arguments: dict[str, Any], message: str
    ) -> None:
        with pytest.raises(ToolError) as caught:
            tools[tool].call(arguments)
        assert str(caught.value).startswith(message)

    def test_a_table_search_that_cannot_connect_says_so(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError) as caught:
            tools["describe_table"].call({"stand": "dev2", "table": "invoices"})
        assert "No table or view" not in str(caught.value)

    @pytest.mark.parametrize(
        ("tool", "arguments"),
        [
            ("list_tables", {}),
            ("search_schema", {"text": "parcel"}),
            ("describe_table", {"table": "parcels"}),
            ("sample_rows", {"table": "parcels"}),
            ("schema_diagram", {}),
            ("explain_query", {"query": "SELECT 1"}),
            ("run_select", {"query": "SELECT 1"}),
        ],
    )
    def test_a_failure_on_one_stand_names_the_stand_the_database_and_the_schema(
        self, pool: Pool, tool: str, arguments: dict[str, Any]
    ) -> None:
        """Tool.call flattens the exception into its text: the answer said only why, not where the server had connected.

        db_health is not here: its report says a database is unavailable in its own lines, under the label.
        """
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        with pytest.raises(ToolError) as caught:
            tools[tool].call({"stand": "dev1", "schema": "shipping", "database": "orders", **arguments})
        assert str(caught.value).startswith("dev1 / orders / shipping: Nothing accepts connections at 127.0.0.1:")

    def test_a_table_no_database_could_be_looked_for_names_the_stand_and_the_database(
        self, tools: dict[str, Tool]
    ) -> None:
        """Without schema the server asks database after database: the failure names the stand and the last of them."""
        with pytest.raises(ToolError) as caught:
            tools["describe_table"].call({"stand": "dev1", "table": "parcels"})
        assert str(caught.value).startswith("dev1 / orders: Nothing accepts connections at 127.0.0.1:")

    LIST_ALL = "schema must be a string with the name of a schema; omit it to list all schemas"

    @pytest.mark.parametrize(
        ("tool", "arguments", "message"),
        [
            ("list_tables", {"stand": "dev1", "schema": 5}, LIST_ALL),
            ("describe_table", {"stand": "dev1", "table": "parcels", "schema": 5}, LIST_ALL),
            ("explain_query", {"stand": "dev1", "schema": 5, "query": "SELECT 1"}, LIST_ALL),
            ("run_select", {"stand": "dev1", "schema": 5, "query": "SELECT 1"}, LIST_ALL),
            ("run_select", {"stands": "dev*", "schema": 5, "query": "SELECT 1"}, LIST_ALL),
            ("compare_schema", {"stand_a": "dev1", "stand_b": "dev2", "schema": 5}, LIST_ALL),
        ],
    )
    def test_a_schema_that_is_not_a_string_is_refused_as_one_database_refuses_it(
        self, pool: Pool, tool: str, arguments: dict[str, Any], message: str
    ) -> None:
        """The registry took such a schema for one left out and asked for it, as if the model had passed nothing."""
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        with pytest.raises(ToolError) as caught:
            tools[tool].call(arguments)
        assert str(caught.value) == message
        assert (pool.open_count(), pool.outcomes) == (0, {})  # refused before any stand was asked

    @pytest.mark.parametrize(
        ("tool", "arguments"),
        [
            ("list_tables", {"stand": "dev1", "database": 5}),
            ("run_select", {"stand": "dev1", "schema": "billing", "database": 5, "query": "SELECT 1"}),
            ("run_select", {"stands": "dev*", "schema": "billing", "database": 5, "query": "SELECT 1"}),
        ],
    )
    def test_a_database_that_is_not_a_string_is_refused(self, pool: Pool, tool: str, arguments: dict[str, Any]) -> None:
        """list_tables silently listed every database, and run_select asked to pass database although it was passed."""
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        with pytest.raises(ToolError) as caught:
            tools[tool].call(arguments)
        assert str(caught.value) == (
            "database must be a string with the name of a database; omit it when the schema is in one"
        )
        assert (pool.open_count(), pool.outcomes) == (0, {})

    def test_a_named_failure_keeps_its_outcome_in_the_query_log(
        self, pool: Pool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst", query_log=QueryLog(str(log), pool)))
        arguments = {"stand": "dev1", "schema": "shipping", "database": "orders"}
        with pytest.raises(ToolError, match=r"^dev1 / orders / shipping: Nothing accepts connections"):
            tools["run_select"].call({**arguments, "query": "SELECT 1"})

        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            raise QueryFailedError("canceling statement due to statement timeout (SQLSTATE 57014)")

        monkeypatch.setattr(Database, "query", query)
        with pytest.raises(ToolError, match=r"^dev1 / orders / shipping: canceling statement due to statement timeout"):
            tools["describe_table"].call({**arguments, "table": "parcels"})
        unreachable, failed = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
        assert [
            (entry["outcome"], entry["stand"], entry["schema"], "stands" in entry) for entry in (unreachable, failed)
        ] == [
            ("unavailable", "dev1", "shipping", False),
            ("error", "dev1", "shipping", False),
        ]
        assert failed["message"].startswith("dev1 / orders / shipping: canceling statement")

    def test_a_failure_is_two_lines_and_an_outcome(self, pool: Pool) -> None:
        """One rule for every tool that asks several stands: the label and why under it, and how it counts."""
        assert stand_tools.failure(pool, "dev1", "dev1 / orders / billing", StandError("no schema")) == [
            "dev1 / orders / billing",
            "  no schema",
        ]
        assert stand_tools.failure(pool, "dev2", None, DatabaseUnavailableError("down", host_down=True)) == [
            "dev2",
            "  down",
        ]
        assert stand_tools.failure(pool, "ift1", "ift1 / orders / billing", RuntimeError("a bug")) == [
            "ift1 / orders / billing",
            "  a bug",
        ]
        assert pool.outcomes == {"dev1": "error", "dev2": "unavailable", "ift1": "error"}

    def test_a_database_whose_catalog_fails_is_a_line_under_its_label_and_an_error(
        self, pool: Pool, tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            raise QueryFailedError("canceling statement due to statement timeout (SQLSTATE 57014)")

        monkeypatch.setattr(Database, "query", query)
        assert tools["search_schema"].call({"stands": "dev2", "text": "order"}).splitlines() == [
            "dev2 / orders",
            "  canceling statement due to statement timeout (SQLSTATE 57014)",
        ]
        assert pool.outcomes == {"dev2": "error"}

    def test_a_schema_in_the_table_name_picks_the_login(self, pool: Pool, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError):
            tools["sample_rows"].call({"stand": "dev1", "table": "shipping.parcels", "schema": ""})
        assert pool.current is not None
        assert pool.current.name == "dev1.orders.shipping"

    def test_a_call_over_several_stands_logs_how_it_ended_on_each(self, pool: Pool, tmp_path: Path) -> None:
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), query_log=QueryLog(str(log), pool)))
        tools["search_schema"].call({"stands": "dev*", "text": "parcel"})
        entry = json.loads(log.read_text(encoding="utf-8"))
        assert entry["stands"] == {"dev1": "unavailable", "dev2": "unavailable"}
        assert "stand" not in entry  # the stands' outcomes replace the one login's name

    def test_the_query_log_names_the_stand_and_schema_of_each_call(self, pool: Pool, tmp_path: Path) -> None:
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), query_log=QueryLog(str(log), pool)))
        for stand in ("dev1", "dev11"):
            with pytest.raises(ToolError):
                tools["explain_query"].call({"stand": stand, "schema": "shipping", "query": "SELECT 1"})
        first, second = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
        assert (first["stand"], first["schema"], first["role"], first["database"]) == (
            "dev1",
            "shipping",
            "shipping",
            "orders",
        )
        assert first["outcome"] == "unavailable"
        assert ("stand" in second, second["role"]) == (False, None)  # not the previous call's login

    def test_the_query_log_of_db_health_names_the_stand_the_schema_and_the_login(
        self, pool: Pool, tmp_path: Path
    ) -> None:
        """db_health works under a time budget, and the calling thread was taken for a stand's thread of a call over
        several stands (Pool.database): its query-log line had no stand, schema, role or database (ADR 0005)."""
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), query_log=QueryLog(str(log), pool)))
        lines = tools["db_health"].call({"stand": "dev1", "schema": "shipping"}).splitlines()
        assert lines[0] == "dev1 / orders / shipping"
        entry = json.loads(log.read_text(encoding="utf-8"))
        assert (entry["stand"], entry["schema"], entry["role"], entry["database"]) == (
            "dev1",
            "shipping",
            "shipping",
            "orders",
        )
        assert entry["outcome"] == "ok"

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
    def test_the_stand_status_warns_of_a_query_log_other_users_can_read(self, pool: Pool, tmp_path: Path) -> None:
        """The same frame as the single database's status (status_frame): the warning of the query log is among the
        warnings, before the registry's own problems, which come last; the file is left as it is."""
        log = tmp_path / "queries.jsonl"
        log.write_text("", encoding="utf-8")
        log.chmod(0o644)
        status = by_name(build_stand_tools(pool, str(ROOT), query_log=QueryLog(str(log), pool)))["status"]
        warning = f"warning: the query log {log} is readable by other users: chmod 600 {log}"
        lines = status.call({}).splitlines()
        assert warning in lines
        assert lines.index(f"query log: {log}") < lines.index(warning)  # after the line of the log, among the warnings
        assert stat.S_IMODE(log.stat().st_mode) == 0o644


def test_the_stand_argument_names_the_stands_of_the_registry(registry: Registry, tmp_path: Path) -> None:
    """A model that knows the stands looks on each, not only on the one an example names."""
    tools = by_name(build_stand_tools(Pool(registry, {}), str(ROOT), profile="analyst"))
    assert tools["run_select"].describe()["inputSchema"]["properties"]["stand"]["description"] == (
        "One of the stands: dev1–dev2, ift1."
    )
    names = [f"box{letter}" for letter in "abcdefghijklmnopqrst"]  # no numbers to fold into a range
    many = loaded(STANDS_ON, [write(tmp_path / "many.conf", "".join(f"[{name}.db.s]\nhost=h\n\n" for name in names))])
    listing = by_name(build_stand_tools(Pool(many, {}), str(ROOT)))["list_tables"]
    assert listing.describe()["inputSchema"]["properties"]["stand"]["description"] == (
        f"One of the stands: {', '.join(names[:12])} and more, 20 in all: status lists them."
    )


def test_an_answer_without_rows_names_the_other_stands_that_have_the_schema(registry: Registry) -> None:
    pool = Pool(registry, {})
    empty, found = ["id", NothingLine("(0 rows)")], ["id", "1", "(1 row)"]
    billing = registry.target("dev2", "billing")
    assert stand_tools._elsewhere(pool, billing, empty) == [
        "Schema billing is on dev1, ift1 as well; pass stands to ask up to 100 stands in one call."
    ]
    assert stand_tools._elsewhere(pool, billing, ["id", "(0 rows)"]) == []  # wording alone is not the fact
    assert stand_tools._elsewhere(pool, billing, found) == []
    assert stand_tools._elsewhere(pool, registry.target("dev1", "shipping"), empty) == []  # on dev1 only


def test_the_folding_looks_at_the_last_line_whatever_stands_above_it() -> None:
    """run_select's empty answer carries the columns above the nothing line: the first cut of this fix
    demanded a label and the one line, and the stands stopped folding on any query with columns."""
    assert stand_tools._answered_nothing(["dev1 / orders", "id", NothingLine("(0 rows)")]) is True
    assert stand_tools._answered_nothing(["dev1 / orders", "id"]) is False
    assert stand_tools._answered_nothing([]) is False


@pytest.mark.parametrize("tool", ["run_select", "explain_query"])
def test_a_left_out_schema_is_answered_with_the_schemas_of_the_stand(pool: Pool, tool: str) -> None:
    """A model sends schema: ""; the answer names what to pass, not only that something is missing."""
    tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
    with pytest.raises(ToolError) as caught:
        tools[tool].call({"stand": "dev1", "schema": "", "query": "SELECT 1"})
    assert str(caught.value) == (
        "Pass schema: on stand dev1 data is read in the schema you name, with its login. "
        "Its schemas: billing, shipping; any schema of archive, passed with database."
    )
    with pytest.raises(ToolError, match=r"^No stand 'dev11' in the registry\. Similar: dev1, dev2\.$"):
        tools[tool].call({"stand": "dev11", "query": "SELECT 1"})
    with pytest.raises(ToolError, match=r"^Missing argument\(s\): schema\.$"):  # no stand whose schemas to name
        tools["run_select"].call({"stands": "dev*", "query": "SELECT 1"})


def test_an_unknown_kind_is_shown_as_the_catalog_spells_it() -> None:
    """A kind the catalog of a newer server spells and this one does not know is no internal error."""
    assert compare._relation_line("orders", compare.Relation(kind="X")) == "orders | X"


def serve(env: dict[str, str], *requests: dict[str, Any]) -> list[dict[str, Any]]:
    stdin = io.BytesIO(b"".join(json.dumps(request).encode() + b"\n" for request in requests))
    stdout = io.BytesIO()
    assert entry.main(stdin, stdout, env=env) == 0
    return [json.loads(line) for line in stdout.getvalue().splitlines()]


class TestEntry:
    """main(): stands only when PG_EXPLORER_MCP_STANDS asks and the registry has some, the PG* settings otherwise."""

    INITIALIZE = rpc(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
    TOOLS = rpc(2, "tools/list")
    STATUS = rpc(3, "tools/call", {"name": "status", "arguments": {}})

    @pytest.fixture
    def env(self, tmp_path: Path, unreachable_env: dict[str, str]) -> dict[str, str]:
        own = write(tmp_path / "stands.conf", sections(host="127.0.0.1", port=unreachable_env["PGPORT"]))
        return dict(
            unreachable_env,
            PG_EXPLORER_MCP_STANDS="*",
            PG_EXPLORER_MCP_STANDS_FILE=str(own),
            PGSERVICEFILE=str(tmp_path / "absent"),
        )

    def answers(self, env: dict[str, str]) -> tuple[str, list[str], str]:
        initialize, tools, status = serve(env, self.INITIALIZE, self.TOOLS, self.STATUS)
        names = [tool["name"] for tool in tools["result"]["tools"]]
        return initialize["result"]["instructions"], names, status["result"]["content"][0]["text"]

    def test_one_entry_serves_every_stand(self, env: dict[str, str]) -> None:
        instructions, names, status = self.answers(env)
        assert "This server reaches many stands." in instructions
        assert names == [name for name in STAND_PROFILES["explore"] if name != "run_saved_query"]  # no queries saved
        assert "stands: 3 (dev1–dev2, ift1), connections in the registry: 6" in status

    def test_without_pg_mcp_stands_the_entry_works_as_before(self, env: dict[str, str]) -> None:
        del env["PG_EXPLORER_MCP_STANDS"]
        instructions, names, status = self.answers(env)
        assert "many stands" not in instructions
        assert names == [name for name in PROFILES["explore"] if name != "run_saved_query"]  # no queries saved
        assert "database: unavailable" in status

    def test_no_stands_found_falls_back_to_the_pg_settings(self, env: dict[str, str], tmp_path: Path) -> None:
        write(tmp_path / "stands.conf", "")
        _, names, status = self.answers(env)
        assert names == [name for name in PROFILES["explore"] if name != "run_saved_query"]  # no queries saved
        assert "warning: PG_EXPLORER_MCP_STANDS is set, but no stands were found in" in status
        assert "database: unavailable" in status

    def test_registry_problems_past_ten_are_counted(self, env: dict[str, str], tmp_path: Path) -> None:
        write(tmp_path / "stands.conf", "".join(f"[dev{number}.orders.billing]\nport=1\n" for number in range(12)))
        status = self.answers(env)[2].splitlines()
        assert len([line for line in status if line.startswith("warning: stand connection")]) == 10
        assert "warning: ... and 3 more problems in the stands registry" in status

    @pytest.mark.parametrize(("raw", "connections"), [("3", 3), ("none", 8), ("0", 8)])
    def test_pg_mcp_max_connections_limits_open_connections(
        self, env: dict[str, str], raw: str, connections: int
    ) -> None:
        status = self.answers(dict(env, PG_EXPLORER_MCP_MAX_CONNECTIONS=raw))[2]
        assert f"at most {connections} connections stay open" in status


# Every request to the model carries tools/list, and local models run with small contexts.
# db_health adds one catalog tool, including stand/database/schema selectors.
