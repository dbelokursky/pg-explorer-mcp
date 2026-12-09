"""The group's own SQL run by name, and the query log of the calls, against a real PostgreSQL.

The database, its fixtures and the helpers are in tests/db_fixtures.py."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from pg_explorer_mcp import i18n
from pg_explorer_mcp.db import Database, Settings
from pg_explorer_mcp.queries import SavedQueries
from pg_explorer_mcp.querylog import QueryLog
from pg_explorer_mcp.tools import (
    ToolError,
    build_tools,
    run_saved_query,
)
from tests import db_fixtures
from tests.db_fixtures import SCHEMA, lines_of
from tests.helpers import ROOT, by_name

admin = db_fixtures.admin
db = db_fixtures.db

pytestmark = pytest.mark.integration


class TestSavedQueries:
    """The group's own SQL, run by name: the rows come back as run_select's would."""

    @pytest.fixture
    def saved(self, tmp_path: Path) -> SavedQueries:
        path = tmp_path / "queries.conf"
        path.write_text(
            "[orders_total]\nen = Count of orders\nru = Число заказов\n"
            f"query = SELECT count(*) AS orders FROM {SCHEMA}.orders\n",
            encoding="utf-8",
        )
        return SavedQueries.from_env({"PG_EXPLORER_MCP_QUERIES_FILE": str(path)})

    def test_rows_under_the_description_header(self, db: Database, saved: SavedQueries) -> None:
        lines = run_saved_query(db, saved, "orders_total")
        assert lines[0] == "orders_total: Count of orders"
        assert lines[1] == "orders"
        assert int(lines[2]) == 1000
        assert lines[3] == "(1 row)"

    def test_the_row_limit_of_run_select_holds(self, db: Database, tmp_path: Path) -> None:
        path = tmp_path / "many.conf"
        path.write_text(f"[ids]\nquery = SELECT id FROM {SCHEMA}.orders ORDER BY id\n", encoding="utf-8")
        lines = run_saved_query(db, SavedQueries.from_env({"PG_EXPLORER_MCP_QUERIES_FILE": str(path)}), "ids")
        assert len(lines) == 203  # the header, the column line, 200 rows and the "there are more" line
        assert "there are more" in lines[-1]

    def test_the_description_follows_the_servers_language(self, db: Database, saved: SavedQueries) -> None:
        with i18n.speaking("ru"):
            assert run_saved_query(db, saved, "orders_total")[0] == "orders_total: Число заказов"

    def test_the_query_log_names_the_saved_query_not_the_sql(
        self, db: Database, saved: SavedQueries, tmp_path: Path
    ) -> None:
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_tools(db, str(ROOT), profile="analyst", saved=saved, query_log=QueryLog(str(log), db)))
        tools["run_saved_query"].call({"name": "orders_total"})
        entry = json.loads(log.read_text(encoding="utf-8"))
        assert (entry["tool"], entry["arguments"]) == ("run_saved_query", {"name": "orders_total"})
        assert entry["rows"] == 1

    def test_status_names_the_file(self, db: Database, saved: SavedQueries) -> None:
        tools = by_name(build_tools(db, str(ROOT), saved=saved))
        assert any(line.startswith("saved queries: 1 query from ") for line in tools["status"].call({}).splitlines())


class TestQueryLog:
    def test_rows_refusals_and_errors_reach_the_log(self, db: Database, tmp_path: Path) -> None:
        log_file = tmp_path / "queries.jsonl"
        tools = by_name(build_tools(db, str(ROOT), profile="analyst", query_log=QueryLog(str(log_file), db)))
        lines_of(tools["run_select"], query=f"SELECT id FROM {SCHEMA}.orders ORDER BY id LIMIT 3")
        lines_of(tools["sample_rows"], table=f"{SCHEMA}.orders", limit=2)
        lines_of(tools["describe_table"], table=f"{SCHEMA}.orders")
        for query in (f"DELETE FROM {SCHEMA}.orders", "SELECT * FROM no_such_table"):
            with pytest.raises(ToolError):
                tools["run_select"].call({"query": query})

        logged = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
        assert [(entry["tool"], entry["outcome"], entry.get("rows")) for entry in logged] == [
            ("run_select", "ok", 3),
            ("sample_rows", "ok", 2),
            ("describe_table", "ok", None),
            ("run_select", "refused", None),
            ("run_select", "error", None),
        ]
        assert "SQLSTATE 42P01" in logged[-1]["message"]
        assert logged[0]["role"] == Settings.from_env(os.environ).user
