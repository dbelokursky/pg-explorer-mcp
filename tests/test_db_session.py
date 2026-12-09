"""The session under the tools (ADR 0002), against a real PostgreSQL.

A read-only transaction that the rollback keeps, one statement per query, a statement cancelled by the
server's timeout and a socket that outwaits it, a lost connection reopened; and rows read a batch at a
time, whatever their size.

The database, its fixtures and the helpers are in tests/db_fixtures.py."""

from __future__ import annotations

import time
import tracemalloc

import pg8000.exceptions
import pg8000.native
import pytest

from pg_explorer_mcp.db import Database, QueryFailedError
from pg_explorer_mcp.tools import (
    Tool,
)
from tests import db_fixtures
from tests.db_fixtures import SCHEMA, SLOW_STATEMENT, env_with

admin = db_fixtures.admin
db = db_fixtures.db
analyst = db_fixtures.analyst

pytestmark = pytest.mark.integration


class TestDefences:
    """The layers of ADR 0002 below the SQL check."""

    def test_rollback_undoes_setting_changes_that_slip_past_the_check(self, db: Database) -> None:
        db.read_only("SELECT set_config('statement_timeout', '1min', false)", 1, cursor=True)
        assert db.server_info()["statement_timeout"] == "5s"

    def test_cursor_refuses_a_data_modifying_cte_even_without_the_check(self, db: Database) -> None:
        with pytest.raises(QueryFailedError):
            db.read_only(f"WITH gone AS (DELETE FROM {SCHEMA}.orders RETURNING *) SELECT * FROM gone", 5, cursor=True)

    def test_session_refuses_to_write(self, db: Database) -> None:
        with pytest.raises(QueryFailedError, match="read-only transaction"):
            db.query(f"CREATE TABLE {SCHEMA}.forbidden (id int)")

    def test_query_never_runs_a_second_statement(self, db: Database) -> None:
        # The hole in the archived reference server: "SELECT 1; COMMIT; DROP ..." in one string.
        with pytest.raises(QueryFailedError, match="cannot insert multiple commands into a prepared statement"):
            db.query("SELECT 1; COMMIT; SELECT 2")

    def test_a_slow_statement_is_cancelled_by_postgresql(self) -> None:
        database = Database(env_with(PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS="200"))
        try:
            with pytest.raises(QueryFailedError, match="statement timeout"):
                database.read_only(SLOW_STATEMENT, 1, cursor=True)
            assert database.server_info()["statement_timeout"] == "200ms"  # the session outlived the cancel
        finally:
            database.close()

    def test_the_socket_outwaits_the_statement_timeout(self) -> None:
        """A short socket timeout must not cut a running statement, or it would be run again."""
        database = Database(env_with(PG_EXPLORER_MCP_SOCKET_TIMEOUT_S="1", PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS="2500"))
        try:
            started = time.monotonic()
            with pytest.raises(QueryFailedError, match="statement timeout"):
                database.read_only(SLOW_STATEMENT, 1, cursor=True)
            assert time.monotonic() - started >= 2  # PostgreSQL's timeout spoke, not the socket's
        finally:
            database.close()

    def test_lost_connection_is_reopened(self, db: Database, admin: pg8000.native.Connection) -> None:
        db.server_info()
        admin.run("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = 'pg-explorer-mcp'")
        assert db.server_info()["read_only"] == "on"


HEAVY = "SELECT n, repeat('x', 262144) AS text FROM generate_series(1, 80) AS n"  # 80 values of 256 KiB
MIB = 1024 * 1024


class TestLargeValues:
    """A value in an answer is cut to 200 characters; the rows were loaded whole all the same, 200 at a time."""

    def test_rows_are_read_a_batch_at_a_time_and_not_far_past_the_limit_of_data(self, db: Database) -> None:
        """80 values of 256 KiB took 20 MiB of memory for an answer of 8000 characters."""
        tracemalloc.start()
        try:
            names, rows, more = db.read_only(HEAVY, 200, cursor=True)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        assert (names, more) == (["n", "text"], True)
        assert 0 < len(rows) <= 8, len(rows)
        assert all(len(row[1]) == 262144 for row in rows)
        assert peak < 6 * MIB, peak  # before: about 21 MiB

    def test_the_answer_says_that_rows_were_left_unread_because_they_are_large(self, analyst: dict[str, Tool]) -> None:
        lines = analyst["run_select"].call({"query": HEAVY}).splitlines()
        assert lines[0] == "n | text"
        assert lines[1] == "1 | " + "x" * 199 + "…"  # the value itself is cut, as every long one is
        assert lines[-1] == (
            f"({len(lines) - 2} rows); the rest is not read: the rows are large, and at most 1 MiB of data is "
            "read at once. Select fewer or shorter columns, or narrow the query with WHERE or LIMIT."
        )

    def test_one_large_row_that_is_the_whole_answer_leaves_nothing_unread(self, analyst: dict[str, Tool]) -> None:
        lines = analyst["run_select"].call({"query": "SELECT repeat('x', 5242880) AS text"}).splitlines()
        assert lines[-1] == "(1 row)"

    @pytest.mark.parametrize(("total", "expected"), [(5, (5, False)), (200, (200, False)), (201, (200, True))])
    def test_small_rows_are_read_to_the_row_limit_as_before(
        self, db: Database, total: int, expected: tuple[int, bool]
    ) -> None:
        _, rows, more = db.read_only(f"SELECT n FROM generate_series(1, {total}) AS n", 200, cursor=True)
        assert (len(rows), more, rows[0][0], rows[-1][0]) == (*expected, 1, expected[0])
