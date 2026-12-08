"""Stands that answer late or not at all: the deadline of a call over several hosts, threads and the silence
of a VPN that is down. The pool itself: test_stands_pool.py."""

from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pg8000.exceptions
import pytest

from pg_explorer_mcp import db, i18n, stand_tools
from pg_explorer_mcp.budget import DEFAULT_BUDGET, fit_to_budget
from pg_explorer_mcp.db import (
    Database,
)
from pg_explorer_mcp.querylog import QueryLog
from pg_explorer_mcp.stand_tools import build_stand_tools
from pg_explorer_mcp.stands import (
    Pool,
    Registry,
    StandError,
    Target,
)
from pg_explorer_mcp.tools import Tool, ToolError
from tests.helpers import ROOT, STANDS_ON, by_name, loaded, sections, write


@pytest.fixture
def silent_port() -> Iterator[str]:
    """A port that accepts TCP connections and never answers: a host behind a dropped VPN."""
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(8)  # room for the stands of one call to wait on it together
        yield str(server.getsockname()[1])


class TestParallelStands:
    """A call over several stands asks them all at once: it takes as long as the slowest stand, not the sum."""

    @pytest.fixture
    def pool(self, tmp_path: Path, unreachable_env: dict[str, str], silent_port: str) -> Pool:
        text = "".join(
            f"[{name}]\nhost=127.0.0.1\nport={silent_port}\nconnect_timeout=1\n\n"
            for name in ("dev1.orders.billing", "dev2.orders.billing", "ift1.orders.billing")
        )
        return Pool(loaded(STANDS_ON, [write(tmp_path / "stands.conf", text)]), unreachable_env, limit=1)

    @pytest.fixture
    def tools(self, pool: Pool) -> dict[str, Tool]:
        return by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))

    def test_three_silent_stands_cost_one_timeout_not_three(self, pool: Pool, tools: dict[str, Tool]) -> None:
        started = time.monotonic()
        lines = tools["run_select"].call({"stands": "*", "schema": "billing", "query": "SELECT 1"}).splitlines()
        assert time.monotonic() - started < 2.5  # one second of connect timeout each, at the same time
        assert lines[::2] == [
            "dev1 / orders / billing",
            "dev2 / orders / billing",
            "ift1 / orders / billing",
        ]  # in the order of the registry, however the stands finished
        assert all(line.startswith("  ") for line in lines[1::2])  # what stopped each, under its label
        assert pool.outcomes == {"dev1": "unavailable", "dev2": "unavailable", "ift1": "unavailable"}
        assert pool.open_count() == 1  # the call opened three, the surplus is closed once it is over

    def test_stands_that_have_not_answered_in_time_are_named(
        self, monkeypatch: pytest.MonkeyPatch, pool: Pool, tools: dict[str, Tool]
    ) -> None:
        monkeypatch.setattr(stand_tools, "CALL_TIME_BUDGET_S", 0.5)  # the hosts keep silent for the second after
        arguments = {"stands": "*", "schema": "billing", "query": "SELECT 1"}
        assert tools["run_select"].call(arguments).splitlines() == [
            "dev1–dev2, ift1: no answer within the 0.5 seconds of the call; ask about them in another call."
        ]
        skipped = {"dev1": "skipped", "dev2": "skipped", "ift1": "skipped"}
        assert pool.outcomes == skipped
        pool.trim()
        assert pool.open_count() == 3  # their threads are still waiting on the host: nothing is closed under them
        deadline = time.monotonic() + 5
        while pool.open_count() > 1 and time.monotonic() < deadline:
            time.sleep(0.1)
            pool.trim()
        assert pool.open_count() == 1  # once the threads gave up, the next call's trim closed the surplus
        assert pool.outcomes == skipped  # what the threads met after the call had answered is noted nowhere

    def test_a_failing_thread_is_the_line_of_its_stand(self, pool: Pool) -> None:
        def run(stand: str) -> list[str]:
            if stand == "dev2":
                raise RuntimeError("a bug in the worker")
            return [stand, "  fine"]

        assert stand_tools._each_stand(pool, ["dev1", "dev2", "ift1"], run) == [
            "dev1",
            "  fine",
            "dev2",
            "  a bug in the worker",
            "ift1",
            "  fine",
        ]
        assert pool.outcomes == {"dev2": "error"}

    def test_the_stands_that_did_not_answer_survive_the_cut(self) -> None:
        """Their line comes last and the budget keeps the start: silent stands used to read as empty ones."""
        late = stand_tools._not_in_time(["dev1", "dev2", "ift1"])
        answered = ["dev4 / orders / billing", *(f"  order_id={number}" for number in range(2000))]
        fitted = fit_to_budget([*answered, *late], DEFAULT_BUDGET)
        assert len("\n".join(fitted)) <= DEFAULT_BUDGET
        assert fitted[-1].startswith("…")  # something was cut
        assert fitted[-2:-1] == late

    @pytest.mark.usefixtures("russian")
    def test_the_threads_speak_the_language_of_the_call(self, pool: Pool, tools: dict[str, Tool]) -> None:
        """A thread of its own starts in English, so a Russian server answered stand by stand in English."""
        no_rows = i18n.plural("rows.count", 0)
        answers, late = stand_tools._ask_stands(
            pool, ["dev1", "dev2"], lambda _stand: [i18n.current(), i18n.plural("rows.count", 0)]
        )
        assert late == []
        assert answers == {"dev1": ["ru", no_rows], "dev2": ["ru", no_rows]}  # what _folded compares with
        lines = tools["run_select"].call({"stands": "*", "schema": "billing", "query": "SELECT 1"}).splitlines()
        assert lines[::2] == ["dev1 / orders / billing", "dev2 / orders / billing", "ift1 / orders / billing"]
        assert all(re.search("[а-я]", line) for line in lines[1::2]), lines  # what stopped each stand, in Russian


@dataclass
class Sessions:
    """The sessions the server opens in a test, and every message they are sent, with the thread that sent it."""

    going: threading.Event  # lets the slow statements end
    opened: int = 0
    sent: list[tuple[str, str]] = field(default_factory=list)  # the thread's name and the message's first word

    def open(self, **_kwargs: object) -> Session:
        self.opened += 1
        return Session(self)


class Session:
    """What db.py asks of a pg8000 connection, on a table whose name says how to behave.

    A statement on "slow" waits until the test lets it go, as one still running when its call answers;
    one on "bad" then fails as a guessed column does. The others return 42.
    """

    def __init__(self, sessions: Sessions) -> None:
        self._sessions = sessions
        self._usock = SimpleNamespace(settimeout=lambda _seconds: None)
        self._rows: list[list[int]] = []

    def _send(self, sql: str) -> None:
        self._sessions.sent.append((threading.current_thread().name, sql.split(maxsplit=1)[0]))

    def run(self, sql: str, **_params: object) -> list[object]:
        self._send(sql)
        return []

    def execute_simple(self, sql: str) -> SimpleNamespace:
        self._send(sql)
        rows = self._rows
        if sql.startswith("FETCH"):  # as a cursor: each fetch takes what it asked for of what is left, then nothing
            asked = int(sql.split()[2])
            rows, self._rows = self._rows[:asked], self._rows[asked:]
        return SimpleNamespace(columns=[{"name": "n"}], rows=rows)

    def execute_unnamed(self, sql: str) -> SimpleNamespace:
        self._send(sql)
        if "slow" in sql:
            self._sessions.going.wait(10)
        if "bad" in sql:
            raise pg8000.exceptions.DatabaseError({"C": "42703", "M": 'column "x" does not exist'})
        self._rows = [[1], [2], [3]] if "slow" in sql else [[42]]
        return SimpleNamespace(columns=[{"name": "n"}], rows=self._rows)

    def close(self) -> None:
        pass


def early(timeout: float) -> float:
    """A timed wait as Windows may end it: on a tick of a timer that steps by 15.6 ms, while time.monotonic() has
    not yet reached the end of the wait. Here a wait longer than 50 ms ends 50 ms early."""
    return timeout - 0.05 if timeout > 0.05 else timeout


class EarlyLock:
    """The lock of a session, whose waits end early."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def acquire(self, *, timeout: float) -> bool:
        return self._lock.acquire(timeout=early(timeout))

    def release(self) -> None:
        self._lock.release()


class EarlyThread(threading.Thread):
    """The thread of a stand, whose join() ends early."""

    def join(self, timeout: float | None = None) -> None:
        super().join(None if timeout is None else early(timeout))


class TestLateStand:
    """A stand still at work when its call answers: its thread finishes the statement on the stand's session,
    the next call waits for that, and nothing the thread does afterwards reaches the next call."""

    LATE = "pg-explorer-mcp dev1"  # the name of the stand's thread

    @pytest.fixture(autouse=True, params=["precise", "early"])
    def timers(self, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
        """Every case runs with waits that end early too, as on Windows. There a thread's wait for the busy session
        ended before the end of its call, and the stand answered the call that the session was busy; and the call's
        wait for its threads ended early, so that a late thread went on to start a statement for the answered call."""
        if request.param == "early":
            monkeypatch.setattr(db, "threading", SimpleNamespace(Lock=EarlyLock))
            monkeypatch.setattr(stand_tools, "threading", SimpleNamespace(Lock=threading.Lock, Thread=EarlyThread))

    @pytest.fixture
    def sessions(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[Sessions]:
        opened = Sessions(threading.Event())
        monkeypatch.setattr("pg8000.native.Connection", opened.open)
        yield opened
        opened.going.set()  # whatever a test left waiting ends with it
        for thread in self.stand_threads():
            thread.join(5)

    def stand_threads(self) -> set[threading.Thread]:
        return {thread for thread in threading.enumerate() if thread.name == self.LATE}

    @pytest.fixture
    def pool(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Pool:
        monkeypatch.setattr(stand_tools, "CALL_TIME_BUDGET_S", 0.2)
        stands = write(tmp_path / "stands.conf", "[dev1.orders.billing]\nhost=db.example.com\nconnect_timeout=1\n")
        env = {"PGPASSFILE": str(tmp_path / "absent"), "PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS": "100"}
        return Pool(loaded(STANDS_ON, [stands]), env)

    def late_call(self, tools: dict[str, Tool], query: str) -> None:
        """A call over several stands that answers without dev1, still running the query."""
        lines = tools["run_select"].call({"stands": "dev1", "schema": "billing", "query": query}).splitlines()
        assert lines == ["dev1: no answer within the 0.2 seconds of the call; ask about them in another call."]

    def test_the_next_call_waits_for_the_late_statement_and_logs_only_itself(
        self, pool: Pool, sessions: Sessions, tmp_path: Path
    ) -> None:
        """The agent asks about a late stand right away, as the answer says. The call used to share the session
        with the late thread, whose ROLLBACK ended its transaction (25P01), and the late rows and outcome went into
        its query log line."""
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst", query_log=QueryLog(str(log), pool)))
        self.late_call(tools, "SELECT n FROM slow")
        threading.Timer(0.3, sessions.going.set).start()  # the late statement ends while the next call waits
        answer = tools["run_select"].call({"stand": "dev1", "schema": "billing", "query": "SELECT 42"})
        assert answer.splitlines()[:3] == ["dev1 / orders / billing", "n", "42"]
        call = threading.current_thread().name
        assert [message for message in sessions.sent if message[1] != "SET"] == [
            (self.LATE, "BEGIN"),
            (self.LATE, "DECLARE"),
            (self.LATE, "FETCH"),
            (self.LATE, "FETCH"),
            (self.LATE, "ROLLBACK"),
            (call, "BEGIN"),
            (call, "DECLARE"),
            (call, "FETCH"),
            (call, "FETCH"),
            (call, "ROLLBACK"),
        ]
        assert sessions.opened == 1
        first, second = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
        assert first["stands"] == {"dev1": "skipped"}
        assert (second["stand"], second["rows"], "stands" in second) == ("dev1", 1, False)

    def test_a_session_busy_for_longer_than_a_statement_may_run_is_named(
        self, monkeypatch: pytest.MonkeyPatch, pool: Pool, sessions: Sessions
    ) -> None:
        monkeypatch.setattr(db, "STATEMENT_GRACE_S", 0)  # the wait is then the section's connect timeout, a second
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        self.late_call(tools, "SELECT n FROM slow")
        started = time.monotonic()
        with pytest.raises(ToolError, match="still running a statement of an earlier call that ran out of time"):
            tools["run_select"].call({"stand": "dev1", "schema": "billing", "query": "SELECT 42"})
        assert 0.9 < time.monotonic() - started < 3
        assert not sessions.going.is_set()  # the late statement was still running

    def test_a_thread_whose_call_has_answered_starts_nothing_more(self, pool: Pool, sessions: Sessions) -> None:
        """The late statement fails on a guessed column: the columns of the table, a courtesy, are not asked for."""
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        self.late_call(tools, "SELECT x FROM slow_bad")
        (late,) = self.stand_threads()
        sessions.going.set()
        late.join(5)
        assert [word for thread, word in sessions.sent if thread == self.LATE and word != "SET"] == [
            "BEGIN",
            "DECLARE",
            "ROLLBACK",
        ]
        assert pool.outcomes == {"dev1": "skipped"}  # not the error the thread met afterwards

    def test_a_thread_that_waits_for_the_session_gives_up_when_its_call_answers(
        self, pool: Pool, sessions: Sessions
    ) -> None:
        """The stand is asked over several stands again while its session is busy: that call's thread waits no
        longer than the call, then runs nothing, so stale statements do not queue up on a slow stand."""
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        self.late_call(tools, "SELECT n FROM slow")
        (first,) = self.stand_threads()
        self.late_call(tools, "SELECT 42")
        for thread in self.stand_threads() - {first}:
            thread.join(1)
            assert not thread.is_alive()  # its wait for the session ended with its call, not seconds later
        sessions.going.set()
        first.join(5)
        # A reading is two fetches: one row, then as many as the data left allows (db._fetch)
        assert [word for _thread, word in sessions.sent if word != "SET"] == [
            "BEGIN",
            "DECLARE",
            "FETCH",
            "FETCH",
            "ROLLBACK",
        ]

    def test_two_threads_that_find_no_session_open_one(
        self, monkeypatch: pytest.MonkeyPatch, sessions: Sessions
    ) -> None:
        """The session opens in the turn too: two threads that found none used to open one each, and lose one."""

        def slowly(**kwargs: object) -> Session:
            time.sleep(0.2)  # long enough for the other thread to find no session either
            return sessions.open(**kwargs)

        monkeypatch.setattr("pg8000.native.Connection", slowly)
        database = Database({"PGUSER": "app", "PGPASSFILE": os.devnull})
        threads = [threading.Thread(target=database.query, args=("SELECT 1",)) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sessions.opened == 1


class TestSilentHost:
    """One timeout per call, not one per login and database, and the short connect timeout applies."""

    @pytest.fixture
    def pool(self, tmp_path: Path, unreachable_env: dict[str, str], silent_port: str) -> Pool:
        text = "".join(
            f"[{name}]\nhost=127.0.0.1\nport={silent_port}\nconnect_timeout=1\n\n"
            for name in ("dev1.orders.billing", "dev1.orders.shipping", "dev1.archive.billing")
        )
        return Pool(loaded(STANDS_ON, [write(tmp_path / "stands.conf", text)]), unreachable_env)

    @pytest.fixture
    def tools(self, pool: Pool) -> dict[str, Tool]:
        return by_name(build_stand_tools(pool, str(ROOT)))

    def test_the_whole_stand_costs_one_timeout(self, pool: Pool, tools: dict[str, Tool]) -> None:
        started = time.monotonic()
        lines = tools["list_tables"].call({"stand": "dev1"}).splitlines()
        assert time.monotonic() - started < 5  # one second of connect timeout, not ten of the query one
        assert pool.open_count() == 1
        assert [line.split(" timed out")[0] for line in lines] == [
            "dev1 / archive",
            f"  Connecting to 127.0.0.1:{pool.registry.targets[0].options['port']}",
            "dev1 / orders",
            f"  Connecting to 127.0.0.1:{pool.registry.targets[0].options['port']}",
        ]

    def test_status_stops_at_the_first_silent_login(self, tools: dict[str, Tool]) -> None:
        lines = tools["status"].call({"stand": "dev1"}).splitlines()
        assert len([line for line in lines if line.startswith("checked with")]) == 1
        assert "timed out" in lines[-1]

    def test_finding_a_table_gives_up_after_one_timeout(self, pool: Pool, tools: dict[str, Tool]) -> None:
        started = time.monotonic()
        with pytest.raises(ToolError, match="timed out"):
            tools["describe_table"].call({"stand": "dev1", "table": "parcels"})
        assert time.monotonic() - started < 5
        assert pool.open_count() == 1


class TestManyStands:
    """stands: the same request on several stands at once, each answering under its own label."""

    @pytest.fixture
    def pool(self, tmp_path: Path, unreachable_env: dict[str, str]) -> Pool:
        own = write(tmp_path / "stands.conf", sections(host="127.0.0.1", port=unreachable_env["PGPORT"]))
        return Pool(loaded(STANDS_ON, [own]), unreachable_env)

    @pytest.fixture
    def tools(self, pool: Pool) -> dict[str, Tool]:
        return by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))

    @pytest.mark.parametrize(
        ("raw", "stands"),
        [
            ("dev1,dev2", ["dev1", "dev2"]),
            (" DEV2 , dev1 ,", ["dev1", "dev2"]),
            ("dev*", ["dev1", "dev2"]),
            ("*", ["dev1", "dev2", "ift1"]),
            ("ift1,dev?,dev1", ["dev1", "dev2", "ift1"]),
            (["ift1", "Dev1"], ["dev1", "ift1"]),
        ],
    )
    def test_names_and_patterns_mean_stands_in_the_registry_order(
        self, registry: Registry, raw: Any, stands: list[str]
    ) -> None:
        assert registry.matching(raw) == stands

    @pytest.mark.parametrize(
        ("raw", "message"),
        [
            (None, 'stands must be stand names separated by commas or a pattern, e.g. "dev1,dev2" or "dev*". Stands'),
            (" , ", "stands must be stand names separated by commas or a pattern"),
            (7, "stands must be stand names separated by commas or a pattern"),
            ("prod*", "No stand matches 'prod*'. Stands: dev1–dev2, ift1."),
            ("dev1,dev11", "No stand 'dev11' in the registry. Similar: dev1, dev2."),
        ],
    )
    def test_wrong_stands_are_explained(self, registry: Registry, raw: Any, message: str) -> None:
        with pytest.raises(StandError) as caught:
            registry.matching(raw)
        assert str(caught.value).startswith(message)

    def test_at_most_a_hundred_stands_fit_in_one_call(self) -> None:
        registry = Registry([Target(f"dev{n}", "orders", "billing", {"host": "db"}, "x") for n in range(1, 102)])
        hundred = ",".join(f"dev{n}" for n in range(1, 101))
        assert registry.matching(hundred) == [f"dev{n}" for n in range(1, 101)]
        with pytest.raises(StandError) as caught:
            registry.matching("dev*")
        assert str(caught.value) == (
            "'dev*' means 101 stands (dev1–dev101), and one call covers at most 100. "
            "Narrow the pattern or name up to 100 stands separated by commas."
        )

    @pytest.mark.parametrize(
        ("limit", "stands", "share"), [(200, 1, 200), (200, 3, 66), (200, 10, 20), (100, 7, 14), (100, 10, 10)]
    )
    def test_the_rows_are_shared_among_the_stands_with_a_floor(self, limit: int, stands: int, share: int) -> None:
        assert stand_tools._share(limit, stands) == share

    def test_stand_or_stands_not_both_and_not_neither(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match=r"Pass either stand or stands, not both\."):
            tools["run_select"].call({"stand": "dev1", "stands": "dev*", "schema": "shipping", "query": "SELECT 1"})
        with pytest.raises(ToolError) as caught:
            tools["search_schema"].call({"text": "order"})
        assert str(caught.value) == (
            'Pass stand, one of: dev1–dev2, ift1; or stands for several at once, e.g. "dev1,dev2" or "dev*".'
        )

    def test_each_stand_answers_under_its_label_and_a_failure_is_one_line(
        self, pool: Pool, tools: dict[str, Tool]
    ) -> None:
        lines = tools["run_select"].call({"stands": "dev*", "schema": "billing", "query": "SELECT 1"}).splitlines()
        assert lines[:3] == [
            "dev1",
            "  Schema 'billing' exists in several databases of dev1: archive, orders. Pass database to pick one.",
            "dev2 / orders / billing",
        ]
        assert lines[3].startswith("  ")
        assert len(lines) == 4
        assert pool.outcomes == {"dev1": "error", "dev2": "unavailable"}
        assert pool.current is None

    def test_a_schema_no_stand_has_fails_as_one_stand_would(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match="Stand dev1 has no schema 'hr' that the server has a login for"):
            tools["run_select"].call({"stands": "dev1,dev2", "schema": "hr", "query": "SELECT 1"})
        # ift1 is read as a whole through its one login, so hr is read there, whatever the registry knows
        lines = tools["run_select"].call({"stands": "dev2,ift1", "schema": "hr", "query": "SELECT 1"}).splitlines()
        assert lines[:3] == [
            "dev2",
            "  Stand dev2 has no schema 'hr' that the server has a login for. Its schemas: billing, returns.",
            "ift1 / orders / hr",
        ]
        assert len(lines) == 4

    def test_a_refused_statement_asks_no_stand(self, pool: Pool, tools: dict[str, Tool]) -> None:
        arguments = {"stands": "dev*", "schema": "billing", "database": "orders", "query": "DELETE FROM invoices"}
        with pytest.raises(ToolError, match="DELETE is not allowed"):
            tools["run_select"].call(arguments)
        assert (pool.open_count(), pool.outcomes) == (0, {})

    @pytest.mark.parametrize(
        ("tool", "arguments"),
        [("run_select", {"schema": "billing", "query": "SELECT 1"}), ("search_schema", {"text": "order"})],
    )
    def test_an_unknown_stand_says_how_to_look_on_every_stand(
        self, tools: dict[str, Tool], tool: str, arguments: dict[str, str]
    ) -> None:
        """Told only that there is no stand 'pg', a model asked the user which stand to take."""
        with pytest.raises(ToolError) as caught:
            tools[tool].call({"stand": "pg", **arguments})
        assert str(caught.value) == (
            "No stand 'pg' in the registry. Stands: dev1–dev2, ift1. "
            'To look on every stand, call again with stands: "*" in place of stand.'
        )
        with pytest.raises(ToolError, match=r"^No stand 'pg' in the registry\. Stands: dev1–dev2, ift1\.$"):
            tools["list_tables"].call({"stand": "pg"})  # it takes one stand only

    def test_more_stands_than_one_call_asks_are_named_as_a_list_or_a_pattern(self, tmp_path: Path) -> None:
        names = [f"dev{number}" for number in range(1, 102)]
        many = loaded(
            STANDS_ON, [write(tmp_path / "many.conf", "".join(f"[{name}.db.s]\nhost=h\n\n" for name in names))]
        )
        tools = by_name(build_stand_tools(Pool(many, {}), str(ROOT), profile="analyst"))
        with pytest.raises(
            ToolError, match=r"pass stands in place of stand: a list or a pattern, at most 100 stands\.$"
        ):
            tools["run_select"].call({"stand": "pg", "schema": "s", "query": "SELECT 1"})

    @pytest.mark.parametrize("one", ["dev*", "dev2,dev1"])
    def test_a_pattern_or_a_list_in_stand_goes_as_stands(self, tools: dict[str, Tool], one: str) -> None:
        """Asked which stand has something, a model sends stand: "*"; no stand is named so."""
        for name, arguments in (
            ("run_select", {"schema": "billing", "database": "orders", "query": "SELECT 1"}),
            ("search_schema", {"text": "order"}),
        ):
            assert tools[name].call({"stand": one, **arguments}) == tools[name].call({"stands": one, **arguments})
        with pytest.raises(ToolError, match=r"^No stand '\*' in the registry\. Stands: dev1–dev2, ift1\.$"):
            tools["list_tables"].call({"stand": "*"})  # one stand or none: no stands to take it as

    def test_search_without_schema_goes_database_by_database_on_each_stand(
        self, pool: Pool, tools: dict[str, Tool]
    ) -> None:
        lines = tools["search_schema"].call({"stands": "dev2,dev1", "text": "order"}).splitlines()
        assert [line for line in lines if not line.startswith("  ")] == [
            "dev1 / archive",
            "dev1 / orders",
            "dev2 / orders",
        ]
        assert len(lines) == 6
        assert pool.outcomes == {"dev1": "unavailable", "dev2": "unavailable"}

    def test_search_in_a_schema_uses_the_login_of_each_stand(self, pool: Pool, tools: dict[str, Tool]) -> None:
        arguments = {"stands": "ift1,dev2,dev1", "text": "order", "schema": "shipping"}
        lines = tools["search_schema"].call(arguments).splitlines()
        assert (lines[0], lines[2], lines[4]) == ("dev1 / orders / shipping", "dev2", "ift1 / orders / shipping")
        assert lines[3].startswith("  Stand dev2 has no schema 'shipping' that the server has a login for.")
        assert len(lines) == 6
        assert pool.outcomes == {"dev1": "unavailable", "dev2": "error", "ift1": "unavailable"}

    def test_an_unknown_database_on_one_stand_is_a_line_there(self, pool: Pool, tools: dict[str, Tool]) -> None:
        arguments = {"stands": "dev1,dev2", "text": "order", "database": "archive"}
        lines = tools["search_schema"].call(arguments).splitlines()
        assert lines[0] == "dev1 / archive"
        assert lines[2:] == ["dev2", "  Stand dev2 has no database 'archive' in the registry. Databases: orders."]
        assert pool.outcomes == {"dev1": "unavailable", "dev2": "error"}

    def test_the_query_log_has_one_line_with_the_outcome_of_each_stand(self, pool: Pool, tmp_path: Path) -> None:
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst", query_log=QueryLog(str(log), pool)))
        tools["run_select"].call({"stands": "dev*", "schema": "billing", "database": "orders", "query": "SELECT 1"})
        with pytest.raises(ToolError):
            tools["run_select"].call({"stand": "dev1", "schema": "billing", "database": "orders", "query": "SELECT 1"})
        many, one = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
        assert (many["outcome"], many["stands"]) == ("ok", {"dev1": "unavailable", "dev2": "unavailable"})
        assert (many["role"], many["database"], "stand" in many, "schema" in many) == (None, None, False, False)
        assert (one["stand"], one["schema"], "stands" in one) == ("dev1", "billing", False)
