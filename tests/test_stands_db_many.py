"""The same request on several stands, against a real PostgreSQL.

Each answers under its own label, a failure on one stand is one line there, stands without rows fold
into one line; twenty stands are asked at once, not one after another.

The pool, its registry and its tools are in tests/stands_db_fixtures.py."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from pg_explorer_mcp import sqlguard, stand_tools
from pg_explorer_mcp.querylog import QueryLog
from pg_explorer_mcp.stand_tools import build_stand_tools
from pg_explorer_mcp.stands import Pool
from pg_explorer_mcp.tools import Tool
from tests import stands_db_fixtures
from tests.helpers import ROOT, by_name
from tests.stands_db_fixtures import BILLING, ORDERS, billing_stands, lines_of, names_of

pool = stands_db_fixtures.pool
tools = stands_db_fixtures.tools

pytestmark = pytest.mark.integration


class TestManyStands:
    """stands: the same request on several stands, each answering under its own label."""

    def test_the_same_query_answers_stand_by_stand(self, tools: dict[str, Tool]) -> None:
        query = "SELECT count(*) FROM invoices"
        assert lines_of(tools["run_select"], stands="dev4,dev1", schema=BILLING, query=query) == [
            f"dev1 / shop / {BILLING}",
            "count",
            "2",
            "(1 row)",
            f"dev4 / shop / {BILLING}",
            "count",
            "3",
            "(1 row)",
        ]

    def test_a_pattern_asks_every_stand_and_a_failure_is_one_line(self, tools: dict[str, Tool]) -> None:
        query = "SELECT count(*) FROM invoices"
        lines = lines_of(tools["run_select"], stands="dev*", schema=BILLING, query=query)
        first, second = lines[:4], lines[4:8]
        assert first == [f"dev1 / shop / {BILLING}", "count", "2", "(1 row)"]
        assert second == [f"dev2 / shop / {BILLING}", "count", "2", "(1 row)"]
        assert lines[8] == "dev3"
        assert lines[9].startswith(f"  Stand dev3 has no schema '{BILLING}' that the server has a login for.")
        assert lines[10:15] == [f"dev4 / shop / {BILLING}", "count", "3", "(1 row)", f"dev9 / shop / {BILLING}"]
        assert lines[15].startswith("  ")
        assert len(lines) == 16

    def test_the_rows_are_shared_among_the_stands(self, tools: dict[str, Tool]) -> None:
        query = "SELECT n FROM generate_series(1, 100) AS n"
        lines = lines_of(tools["run_select"], stands="dev1,dev2,dev4", schema=BILLING, query=query)
        more = "(66 rows shown, there are more: narrow the query with WHERE, ORDER BY or LIMIT)"
        assert lines.count(more) == 3
        assert len(lines) == 3 * (2 + 66 + 1)

    def test_a_query_that_fails_on_a_stand_is_one_line_there(self, pool: Pool, tools: dict[str, Tool]) -> None:
        query = f"SELECT count(*) FROM {ORDERS}.orders"  # billing may not read orders on either stand
        lines = lines_of(tools["run_select"], stands="dev1,dev4", schema=BILLING, query=query)
        assert (lines[0], lines[2], len(lines)) == (f"dev1 / shop / {BILLING}", f"dev4 / shop / {BILLING}", 4)
        assert all(f"permission denied for schema {ORDERS}" in line for line in (lines[1], lines[3]))
        assert pool.outcomes == {"dev1": "error", "dev4": "error"}

    def test_search_covers_each_stand_database_by_database(self, tools: dict[str, Tool]) -> None:
        found = names_of(lines_of(tools["search_schema"], stands="dev1,dev4", text="invoice"))
        split = found.index("dev4 / shop")
        assert found[0] == "dev1 / shop"
        assert {f"{BILLING}.invoices", f"{ORDERS}.invoices"} <= set(found[1:split])
        assert found[split + 1 :] == [f"{BILLING}.invoices"]

    def test_search_in_one_schema_uses_the_login_of_each_stand(self, tools: dict[str, Tool]) -> None:
        found = names_of(lines_of(tools["search_schema"], stands="dev1,dev4", text="invoice", schema=BILLING))
        assert found == [
            f"dev1 / shop / {BILLING}",
            f"{BILLING}.invoices",
            f"dev4 / shop / {BILLING}",
            f"{BILLING}.invoices",
        ]

    def test_stands_without_rows_are_folded_into_one_line(self, tools: dict[str, Tool]) -> None:
        """Asked which stand has a row, the model reads the stand that has it and one line naming the rest."""
        arguments = {"stands": "dev1,dev4", "schema": BILLING}
        assert lines_of(tools["run_select"], query="SELECT id FROM invoices WHERE id = 3", **arguments) == [
            f"dev4 / shop / {BILLING}",
            "id",
            "3",
            "(1 row)",
            "no rows on dev1",
        ]
        assert lines_of(tools["run_select"], query="SELECT id FROM invoices WHERE id = 99", **arguments) == [
            "no rows on dev1, dev4"
        ]
        assert lines_of(tools["search_schema"], text="zzz", **arguments) == ["nothing matches on dev1, dev4"]
        assert lines_of(tools["search_schema"], text="invoice", **arguments)[0] == f"dev1 / shop / {BILLING}"
        assert lines_of(tools["run_select"], stands="dev1", schema=BILLING, query="SELECT 1 WHERE false")[-1] == (
            "(0 rows)"  # one stand keeps its header: there is nothing to fold it into
        )

    @pytest.mark.usefixtures("russian")
    def test_stands_without_rows_are_folded_in_russian_too(self, tools: dict[str, Tool]) -> None:
        """The stands answer from threads: they must speak the call's language for their lines to fold."""
        arguments = {"stands": "dev1,dev4", "schema": BILLING}
        assert lines_of(tools["run_select"], query="SELECT id FROM invoices WHERE id = 99", **arguments) == [
            "нет строк на dev1, dev4"
        ]
        assert lines_of(tools["search_schema"], text="zzz", **arguments) == ["ничего не нашлось на dev1, dev4"]

    def test_twenty_stands_are_asked_at_once(self, pool: Pool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Twenty stands that each take a second answer in about a second, not twenty."""
        monkeypatch.delitem(sqlguard.FORBIDDEN_FUNCTIONS, "pg_sleep")  # here it stands in for a slow stand
        many = billing_stands(tmp_path, 20)
        try:
            tools = by_name(build_stand_tools(many, str(ROOT), profile="analyst"))
            started = time.monotonic()
            lines = lines_of(tools["run_select"], stands="dev*", schema=BILLING, query="SELECT pg_sleep(1), 1")
            elapsed = time.monotonic() - started
            assert elapsed < 8, elapsed  # twenty seconds one after another; here all twenty wait together
            assert [line for line in lines if line.startswith("dev")] == [
                f"dev{n} / shop / {BILLING}" for n in range(1, 21)
            ]
            assert set(many.outcomes.values()) == {"ok"}
            assert many.open_count() == 2  # the twenty connections of the call, trimmed to the limit after it
        finally:
            many.close()
        assert pool.open_count() <= pool.limit

    @pytest.mark.usefixtures("pool")  # the login and the schema
    def test_the_next_call_on_a_stand_that_answered_late_waits_for_its_statement(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The agent asks about a late stand right away, as the answer says. That call used to share the stand's
        session with the thread still running the statement: one thread's ROLLBACK ended the other's transaction
        (DECLARE CURSOR ... 25P01), and the late rows and outcome went into the call's query log line."""
        monkeypatch.delitem(sqlguard.FORBIDDEN_FUNCTIONS, "pg_sleep")  # here it stands in for a slow stand
        monkeypatch.setattr(stand_tools, "CALL_TIME_BUDGET_S", 0.5)
        late = billing_stands(tmp_path, 1)
        log = tmp_path / "queries.jsonl"
        try:
            tools = by_name(build_stand_tools(late, str(ROOT), profile="analyst", query_log=QueryLog(str(log), late)))
            slow = "SELECT n, pg_sleep(0.5) FROM generate_series(1, 3) AS n"  # three rows in a second and a half
            assert lines_of(tools["run_select"], stands="dev1", schema=BILLING, query=slow) == [
                "dev1: no answer within the 0.5 seconds of the call; ask about them in another call."
            ]
            started = time.monotonic()
            assert lines_of(tools["run_select"], stand="dev1", schema=BILLING, query="SELECT 42 AS answer") == [
                f"dev1 / shop / {BILLING}",
                "answer",
                "42",
                "(1 row)",
            ]
            assert time.monotonic() - started > 0.5  # the statement of the first call ended first
            first, second = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
            assert first["stands"] == {"dev1": "skipped"}
            assert (second["stand"], second["rows"], "stands" in second) == ("dev1", 1, False)
        finally:
            late.close()

    def test_a_list_in_stand_asks_those_stands(self, tools: dict[str, Tool]) -> None:
        arguments = {"schema": BILLING, "query": "SELECT count(*) FROM invoices"}
        lines = lines_of(tools["run_select"], stand="dev1,dev4", **arguments)
        assert lines == lines_of(tools["run_select"], stands="dev1,dev4", **arguments)
        assert lines == [
            f"dev1 / shop / {BILLING}",
            "count",
            "2",
            "(1 row)",
            f"dev4 / shop / {BILLING}",
            "count",
            "3",
            "(1 row)",
        ]

    def test_an_unreachable_stand_does_not_hide_the_others(self, tools: dict[str, Tool]) -> None:
        found = names_of(lines_of(tools["search_schema"], stands="dev9,dev4", text="invoice", schema=BILLING))
        assert found[:3] == [f"dev4 / shop / {BILLING}", f"{BILLING}.invoices", f"dev9 / shop / {BILLING}"]
        assert found[3].startswith("  ")
        assert len(found) == 4

    def test_the_query_log_has_one_line_with_the_outcome_of_each_stand(self, pool: Pool, tmp_path: Path) -> None:
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst", query_log=QueryLog(str(log), pool)))
        tools["run_select"].call({"stands": "dev1,dev4,dev9", "schema": BILLING, "query": "SELECT * FROM invoices"})
        (entry,) = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
        assert entry["stands"] == {"dev1": "ok", "dev4": "ok", "dev9": "unavailable"}
        assert (entry["outcome"], entry["rows"], entry["role"], entry["database"]) == ("ok", 5, None, None)
        assert "stand" not in entry
