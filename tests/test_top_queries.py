"""top_queries without a database: the question it asks, the shape of the answer, the two refusals."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from pg_explorer_mcp.db import Database, QueryFailedError
from pg_explorer_mcp.tools import ToolError, top_queries


class Answering(Database):
    """Answers the one question top_queries asks, or raises the failure it was given."""

    def __init__(self, rows: Sequence[Sequence[Any]], failure: QueryFailedError | None = None) -> None:
        super().__init__({"PGPORT": "not-a-number"})
        self.rows = list(rows)
        self.failure = failure
        self.params: dict[str, Any] = {}

    def query(self, sql: str, **params: Any) -> list[Sequence[Any]]:
        assert "pg_stat_statements" in sql
        assert "total_exec_time DESC" in sql
        self.params = params
        if self.failure is not None:
            raise self.failure
        return self.rows


def test_the_heaviest_queries_with_their_numbers() -> None:
    db = Answering([("SELECT * FROM orders WHERE id = $1", 4210, 812345.6, 193.0, 99104)])
    assert top_queries(db) == [
        "The 20 heaviest queries by total time:",
        "4,210 calls, 812,345.6 ms total, 193.00 ms mean, 99,104 rows: SELECT * FROM orders WHERE id = $1",
    ]
    assert db.params == {"limit": 20}


def test_the_limit_is_read_and_bounded() -> None:
    assert top_queries(Answering([]), 5)[0] == "The 5 heaviest queries by total time:"
    with pytest.raises(ToolError):
        top_queries(Answering([]), 0)
    with pytest.raises(ToolError):
        top_queries(Answering([]), 21)


def test_a_long_normalized_text_is_cut_to_one_line() -> None:
    long = "SELECT * FROM " + ", ".join(f"table_{number}" for number in range(40))
    (line,) = top_queries(Answering([(long, 1, 1.0, 1.0, 1)]))[1:]
    assert len(line) <= 250
    assert "\n" not in line
    assert line.endswith("…")


def test_no_extension_and_no_grant_are_answered_with_what_to_do() -> None:
    with pytest.raises(ToolError, match="shared_preload_libraries"):
        top_queries(Answering([], QueryFailedError("no", code="42P01")))
    with pytest.raises(ToolError, match=r"role\.sql"):
        top_queries(Answering([], QueryFailedError("no", code="42501")))
    with pytest.raises(QueryFailedError):  # any other failure stays the server's own error
        top_queries(Answering([], QueryFailedError("boom", code="XX001")))
