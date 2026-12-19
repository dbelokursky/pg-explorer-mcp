"""_transact against sessions that fail on cue: what a failing rollback means for the answer and the session."""

from __future__ import annotations

import pg8000.exceptions
import pytest

from pg_explorer_mcp.db import Database, QueryFailedError


class Answer:
    def __init__(self) -> None:
        self.rows: list[list[int]] = [[42]]


class Session:
    """A stand-in session: the statement runs (or raises what it was given), ROLLBACK raises what it was."""

    def __init__(self, rollback: Exception | None = None, statement: Exception | None = None) -> None:
        self.rollback = rollback
        self.statement = statement
        self.statements: list[str] = []
        self.closed = False

    def execute_simple(self, sql: str) -> None:
        self.statements.append(sql)
        if sql == "ROLLBACK" and self.rollback is not None:
            raise self.rollback

    def execute_unnamed(self, sql: str) -> Answer:
        self.statements.append(sql)
        if self.statement is not None:
            raise self.statement
        return Answer()

    def close(self) -> None:
        self.closed = True


def _database(unreachable_env: dict[str, str], monkeypatch: pytest.MonkeyPatch, *sessions: Session) -> Database:
    """A database whose sessions are these, one per connection: no server is reached."""
    given = iter(sessions)
    database = Database(unreachable_env)
    monkeypatch.setattr(database, "_connect", lambda: next(given))
    return database


def test_a_rollback_that_fails_does_not_fail_the_read_answer(
    unreachable_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rows are read: the rollback's failure is not their failure. The session is closed, not kept with
    the transaction still open in it — the next call would read a stale snapshot."""
    killed = pg8000.exceptions.DatabaseError("terminating connection due to administrator command")
    session = Session(rollback=killed)
    database = _database(unreachable_env, monkeypatch, session)
    assert database.query("SELECT 42") == [[42]]
    assert session.closed
    assert database._conn is None  # not kept with the transaction still open in it


def test_a_rollback_that_fails_does_not_run_the_statement_again(
    unreachable_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dropped connection retried the statement after a successful read: the answer was in hand, and the
    hosts paid for the same statement twice."""
    session = Session(rollback=pg8000.exceptions.InterfaceError("connection closed"))
    fresh = Session()
    database = _database(unreachable_env, monkeypatch, session, fresh)
    assert database.query("SELECT 42") == [[42]]
    assert session.statements.count("SELECT 42") == 1  # ran once, not again on a second attempt
    assert fresh.statements == []  # no retry happened: the answer had already been read


def test_a_rollback_that_fails_does_not_replace_the_statements_own_failure(
    unreachable_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    statement = pg8000.exceptions.DatabaseError('relation "gone" does not exist')
    session = Session(rollback=pg8000.exceptions.DatabaseError("rollback broken too"), statement=statement)
    database = _database(unreachable_env, monkeypatch, session)
    with pytest.raises(QueryFailedError, match="gone"):
        database.query("SELECT * FROM gone")
    assert database._conn is None


def test_the_call_after_a_failed_rollback_opens_a_new_session(
    unreachable_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = Session(rollback=OSError("socket gone"))
    fresh = Session()
    database = _database(unreachable_env, monkeypatch, broken, fresh)
    assert database.query("SELECT 1") == [[42]]
    assert database.query("SELECT 2") == [[42]]
    assert fresh.statements[0].startswith("BEGIN")
    assert fresh.statements[1] == "SELECT 2"
