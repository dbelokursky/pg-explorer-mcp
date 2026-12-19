from __future__ import annotations

import contextlib
import errno
import os
import socket
import ssl
import struct
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pg8000.exceptions
import pytest

from pg_explorer_mcp import db, passwords
from pg_explorer_mcp.db import Database, DatabaseUnavailableError, Endpoint, QueryFailedError, Settings
from pg_explorer_mcp.passwords import read_pgpass


def settings(**overrides: str) -> Settings:
    return Settings.from_env({"PGUSER": "app", "PGPASSFILE": os.devnull, **overrides})


def explain(error: Exception, s: Settings) -> str:
    """The hint for a failure on the first host of the settings."""
    return db._explain_connect_failure(error, s, s.endpoints[0])


class TestSettings:
    def test_libpq_defaults(self) -> None:
        s = settings()
        assert (s.host, s.port, s.database, s.sslmode) == ("localhost", 5432, "app", "prefer")

    def test_bad_value_is_reported_through_the_database_not_at_startup(self) -> None:
        assert "PGPORT='five' is not a number" in Database({"PGPORT": "five", "PGUSER": "app"}).describe_target()

    def test_bad_sslmode_is_explained(self) -> None:
        assert "PGSSLMODE='sometimes'" in Database({"PGSSLMODE": "sometimes"}).describe_target()

    def test_no_os_user_is_a_config_error_not_a_crash(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def no_user() -> str:
            raise OSError("no passwd entry")  # neither the variables nor /etc/passwd name a user

        monkeypatch.setattr("getpass.getuser", no_user)
        assert "PGUSER is not set" in Database({}).describe_target()

    @pytest.mark.parametrize(
        ("socket_s", "statement_ms", "expected"),
        [("10", "5000", 10), ("10", "60000", 65), ("0", "5000", 30), ("30", "0", 30), ("3", "0", 3)],
    )
    def test_the_socket_outwaits_the_statement_timeout(self, socket_s: str, statement_ms: str, expected: int) -> None:
        s = settings(PG_EXPLORER_MCP_SOCKET_TIMEOUT_S=socket_s, PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS=statement_ms)
        assert db.socket_timeout(s) == expected

    def test_a_statement_without_a_limit_is_not_cut_by_the_grace_of_one(self) -> None:
        """PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS=0 is no limit, as in PostgreSQL: the socket waits its own
        seconds, not five of grace — a cut there ends as a host-down lie over a statement that ran."""
        s = settings(PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS="0")
        assert db.socket_timeout(s) == 30
        assert "SET LOCAL statement_timeout = 0" in db.transaction_start(s)  # said outright: no limit

    def test_connecting_waits_only_its_own_timeout(self) -> None:
        s = settings(PG_EXPLORER_MCP_SOCKET_TIMEOUT_S="1", PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS="5000")
        assert (db.connect_timeout(s), db.socket_timeout(s)) == (1, 10)
        assert db.connect_timeout(settings(PG_EXPLORER_MCP_SOCKET_TIMEOUT_S="0")) == 30

    def test_settings_problem_reaches_the_tools_as_a_hint(self) -> None:
        with pytest.raises(DatabaseUnavailableError, match="Connection settings are invalid"):
            Database({"PGPORT": "five"}).server_info()

    @pytest.mark.parametrize(
        ("mode", "expected"),
        [("disable", [False]), ("allow", [False, True]), ("prefer", [None]), ("require", [True])],
    )
    def test_sslmode_maps_to_pg8000_attempts(self, mode: str, expected: list[object]) -> None:
        assert db._ssl_attempts(settings(PGSSLMODE=mode)) == expected

    @pytest.mark.parametrize(("mode", "check_hostname"), [("verify-ca", False), ("verify-full", True)])
    def test_verifying_modes_check_certificates(self, mode: str, check_hostname: bool) -> None:  # noqa: FBT001
        (context,) = db._ssl_attempts(settings(PGSSLMODE=mode))
        assert isinstance(context, ssl.SSLContext)
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is check_hostname


class TestPgpass:
    def write(self, tmp_path: Path, text: str, mode: int = 0o600) -> Path:
        path = tmp_path / ".pgpass"
        path.write_text(text, encoding="utf-8")
        path.chmod(mode)
        return path

    def test_first_matching_line_wins_and_star_matches_anything(self, tmp_path: Path) -> None:
        path = str(self.write(tmp_path, "# comment\n\ndb.local:5432:sales:app:first\n*:*:*:app:second\n"))
        assert read_pgpass(path, "db.local", 5432, "sales", "app") == "first"
        assert read_pgpass(path, "other", 6432, "hr", "app") == "second"
        assert read_pgpass(path, "db.local", 5432, "sales", "someone") is None

    def test_escaped_colon_and_backslash(self, tmp_path: Path) -> None:
        path = str(self.write(tmp_path, r"db:5432:sales:app:pa\:ss\\word" + "\n"))
        assert read_pgpass(path, "db", 5432, "sales", "app") == "pa:ss\\word"

    def test_socket_directory_matches_localhost(self, tmp_path: Path) -> None:
        path = str(self.write(tmp_path, "localhost:5432:sales:app:secret\n"))
        assert read_pgpass(path, "/tmp", 5432, "sales", "app") == "secret"  # noqa: S108

    def test_missing_file_gives_no_password(self, tmp_path: Path) -> None:
        assert read_pgpass(str(tmp_path / "absent"), "db", 5432, "sales", "app") is None

    @pytest.mark.skipif(sys.platform == "win32", reason="file modes are a Unix rule")
    def test_file_readable_by_others_is_ignored_like_libpq_does(self, tmp_path: Path) -> None:
        path = str(self.write(tmp_path, "*:*:*:*:secret\n", mode=0o644))
        assert read_pgpass(path, "db", 5432, "sales", "app") is None

    def test_password_file_location_follows_libpq(self, monkeypatch: pytest.MonkeyPatch) -> None:
        assert passwords.pgpass_path({"PGPASSFILE": "/etc/custom"}) == "/etc/custom"
        monkeypatch.setattr(sys, "platform", "win32")
        assert passwords.pgpass_path({"APPDATA": "C:/Users/a/AppData/Roaming"}).endswith("pgpass.conf")
        monkeypatch.setattr(sys, "platform", "linux")
        assert passwords.pgpass_path({}).endswith(".pgpass")


def failure(message: object, cause: BaseException | None = None) -> pg8000.exceptions.Error:
    error = pg8000.exceptions.InterfaceError(message)
    error.__cause__ = cause
    return error


@pytest.mark.parametrize(
    ("error", "hint"),
    [
        (failure("x", ConnectionRefusedError()), "Nothing accepts connections at localhost:5432"),
        (failure("x", socket.gaierror()), "cannot be resolved"),
        (failure("x", TimeoutError()), "timed out"),
        (failure({"C": "28P01", "M": "password authentication failed"}), "Set the password with"),
        (failure({"C": "3D000", "M": "database does not exist"}), "Database 'app' does not exist"),
        (failure({"C": "28000", "M": "no pg_hba.conf entry"}), "Check the role and pg_hba.conf"),
        (failure("Server refuses SSL"), "Check PGSSLMODE"),
        (failure({"C": "53300", "M": "too many connections"}), "Cannot connect to app@localhost:5432/app"),
    ],
)
def test_connection_failures_become_hints(error: pg8000.exceptions.Error, hint: str) -> None:
    assert hint in explain(error, settings(PGPASSWORD="x"))


@pytest.mark.parametrize("error", [failure("network error", ConnectionResetError()), failure("network error")])
def test_a_login_the_server_dropped_points_at_the_password_and_pg_hba(error: Exception) -> None:
    text = explain(error, settings(PGPASSWORD="x"))
    assert "localhost:5432 accepted the connection, then closed it during the login of 'app'" in text
    assert "set the password again" in text


def test_no_route_to_the_host_points_at_the_vpn() -> None:
    # pg8000 does not wrap the errors of its TLS request, so a bare OSError is explained too.
    error = OSError(errno.EHOSTUNREACH, "No route to host")
    assert "localhost:5432 is unreachable from this machine: No route to host" in explain(error, settings())


@pytest.mark.parametrize(
    ("error", "down"),
    [
        (failure("x", ConnectionRefusedError()), True),
        (failure("x", socket.gaierror()), True),
        (failure("x", TimeoutError()), True),
        (failure("x", OSError(errno.ENETUNREACH, "Network is unreachable")), True),
        (socket.timeout("timed out"), True),
        (failure("network error", socket.timeout("timed out")), True),  # what the driver gives from its second read on
        (failure("network error", TimeoutError()), True),
        (failure("x", ssl.SSLError("wrong version number")), False),
        (failure({"C": "28P01", "M": "password authentication failed"}), False),
        (failure("Server refuses SSL"), False),
        (failure("network error", ConnectionResetError()), False),  # accepted, then dropped: the host is up
        (failure("network error"), False),  # closed without a word, likewise
    ],
)
def test_only_a_silent_host_counts_as_down(error: Exception, down: bool) -> None:  # noqa: FBT001
    assert db._host_down(error) is down


def test_scram_login_without_a_password_gets_the_hint_of_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    def scram_without_password(**kwargs: object) -> None:  # noqa: ARG001
        # pg8000 1.31 fails on None.decode() when a SCRAM server asks for a password that is not set.
        raise AttributeError("'NoneType' object has no attribute 'decode'")

    monkeypatch.setattr("pg8000.native.Connection", scram_without_password)
    with pytest.raises(DatabaseUnavailableError, match="none is set") as caught:
        Database({"PGUSER": "app", "PGPASSFILE": os.devnull}).server_info()
    assert "Set the password with" in str(caught.value)


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("PGUSER", "po\udcffter"),
        ("PGDATABASE", "ba\udcffse"),
        ("PGPASSWORD", "pa\udcffs"),
        ("PGHOST", "ho\udcffst"),
    ],
)
def test_a_setting_no_encoding_can_send_names_the_setting_and_the_host_is_not_down(
    unreachable_env: dict[str, str], variable: str, value: str
) -> None:
    """os.environ may hold a byte that is no UTF-8 as a lone surrogate. The driver failed on it with a UnicodeError
    that nothing caught: an internal error with a traceback. Nothing reached the host: it is not down."""
    database = Database(dict(unreachable_env, **{variable: value}))
    with pytest.raises(DatabaseUnavailableError) as caught:
        database.query("SELECT 1")
    assert f"{variable} holds a broken character that no encoding can send" in str(caught.value)
    assert "\udcff" not in str(caught.value)  # the value itself is never said: a password may be the one
    assert caught.value.host_down is False


def test_a_text_the_driver_refused_that_is_no_setting_of_ours_names_the_candidates() -> None:
    refused = UnicodeEncodeError("utf-8", "something else", 0, 1, "surrogates not allowed")
    assert "PGUSER, PGDATABASE or PGPASSWORD holds a broken character" in explain(refused, settings())


class FakeConnection:
    """What db.py asks of a pg8000 connection once it is open, recording every statement it is sent."""

    def __init__(self) -> None:
        self.statements: list[str] = []
        self._usock = SimpleNamespace(settimeout=lambda _seconds: None)
        self._left = 1  # the rows the cursor of a reading still holds: one

    def run(self, sql: str, **params: object) -> list[object]:
        self.statements.append(sql)
        return [[params["x"]]] if params else []

    def execute_simple(self, sql: str) -> SimpleNamespace:
        self.statements.append(sql)
        rows = [[1]]
        if sql.startswith("FETCH"):  # as a cursor: a fetch gives what it asked for of what is left, then nothing
            taken = min(int(sql.split()[2]), self._left)
            self._left -= taken
            rows = [[1]] * taken
        return SimpleNamespace(columns=[{"name": "n"}], rows=rows)

    def execute_unnamed(self, sql: str) -> SimpleNamespace:
        self.statements.append(sql)
        return SimpleNamespace(columns=[{"name": "n"}], rows=[[1]])

    def prepare(self, sql: str) -> None:
        raise AssertionError(f"a named prepared statement for {sql!r}: a pooler may lose it between messages")

    def close(self) -> None:
        pass


def test_a_connection_whose_socket_is_elsewhere_still_gets_its_session_set_up() -> None:
    """A vendored pg8000 that renames _usock costs the longer socket wait, not every connection."""
    conn = FakeConnection()
    del conn._usock
    settings = Settings.from_env({"PGUSER": "app", "PGPASSFILE": os.devnull})
    assert db._prepared(conn, settings) is conn
    assert conn.statements[0] == "SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY"


class FailingSetup(FakeConnection):
    """A connection whose first statement of the session setup fails as the driver reports it; close() may fail too."""

    def __init__(self, failure: Exception, *, close_fails: bool = False) -> None:
        super().__init__()
        self.failure = failure
        self.close_fails = close_fails
        self.closed = 0

    def run(self, sql: str, **params: object) -> list[object]:  # noqa: ARG002
        raise self.failure

    def close(self) -> None:
        self.closed += 1
        if self.close_fails:
            raise pg8000.exceptions.InterfaceError("network error")


class RefusingWhatCannotBeEncoded(FakeConnection):
    """The driver's own refusal: a statement UTF-8 cannot carry fails before anything goes out (core.send_PARSE);
    counts its close."""

    def __init__(self) -> None:
        super().__init__()
        self.closed = 0

    def execute_unnamed(self, sql: str) -> SimpleNamespace:
        sql.encode("utf-8")
        return super().execute_unnamed(sql)

    def execute_simple(self, sql: str) -> SimpleNamespace:
        sql.encode("utf-8")  # as send_QUERY: the text is encoded before anything goes out
        return super().execute_simple(sql)

    def close(self) -> None:
        self.closed += 1


class Dropping(FakeConnection):
    """A session that drops, as the driver reports it, at the first statement of its transaction; counts its close."""

    def __init__(self, *, drops: bool) -> None:
        super().__init__()
        self.drops = drops
        self.closed = 0

    def execute_unnamed(self, sql: str) -> SimpleNamespace:
        if self.drops:
            self.drops = False
            raise pg8000.exceptions.InterfaceError("network error")
        return super().execute_unnamed(sql)

    def close(self) -> None:
        self.closed += 1


class TestSessionSetup:
    """The session is set up after the login: what fails there is a failure of the driver too (ADR 0001)."""

    ENV: ClassVar[dict[str, str]] = {"PGUSER": "app", "PGPASSFILE": os.devnull}

    def test_a_socket_that_times_out_during_the_setup_closes_the_session_and_says_so(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The first read of an answer is outside pg8000's own try: the raw socket.timeout escaped as an internal
        error, and the session was never closed."""
        conn = FailingSetup(socket.timeout("timed out"))
        monkeypatch.setattr("pg8000.native.Connection", lambda **_kwargs: conn)
        with pytest.raises(DatabaseUnavailableError, match="could not set up a read-only session: timed out") as caught:
            Database(self.ENV).query("SELECT 1")
        assert caught.value.host_down is True  # nothing answered: another login on that host would wait as long
        assert conn.closed == 1

    @pytest.mark.parametrize(
        ("failure", "down"),
        [
            (socket.timeout("timed out"), True),
            (pg8000.exceptions.InterfaceError("network error"), False),
            (pg8000.exceptions.DatabaseError({"C": "54000", "M": "too many connections"}), False),
        ],
        ids=["socket-timeout", "network-error", "server-refused"],
    )
    def test_a_session_that_cannot_close_does_not_hide_why_the_setup_failed(
        self,
        failure: Exception,
        down: bool,  # noqa: FBT001
    ) -> None:
        """close() of a session that is gone raises InterfaceError of its own: it used to replace the explanation."""
        conn = FailingSetup(failure, close_fails=True)
        with pytest.raises(DatabaseUnavailableError, match="could not set up a read-only session") as caught:
            db._prepared(conn, Settings.from_env(self.ENV))
        assert conn.closed == 1
        assert caught.value.__cause__ is failure
        assert caught.value.host_down is down

    def test_a_search_path_no_encoding_can_send_does_not_set_the_session_up(self) -> None:
        """The schema the session was to look in first is a setting of the server's own; a lone surrogate in it
        failed in the driver past every handler of the setup."""
        path = "sche\udcffma"
        conn = FailingSetup(UnicodeEncodeError("utf-8", path, 4, 5, "surrogates not allowed"))
        env = {"PGUSER": "app", "PGPASSFILE": os.devnull, "PG_EXPLORER_MCP_SEARCH_PATH": path}
        with pytest.raises(DatabaseUnavailableError, match="could not set up a read-only session") as caught:
            db._prepared(conn, Settings.from_env(env))
        assert conn.closed == 1
        assert caught.value.host_down is False


class TestEveryCallIsOneTransaction:
    """A pooler in transaction mode may serve each transaction from another session, or reset the session
    in between: a call pins one session with BEGIN and carries its limits with SET LOCAL."""

    @pytest.fixture
    def connection(self, monkeypatch: pytest.MonkeyPatch) -> FakeConnection:
        fake = FakeConnection()
        monkeypatch.setattr("pg8000.native.Connection", lambda **_kwargs: fake)
        return fake

    def test_query_runs_inside_a_read_only_transaction_with_its_limits(self, connection: FakeConnection) -> None:
        env = {
            "PGUSER": "app",
            "PGPASSFILE": os.devnull,
            "PG_EXPLORER_MCP_SEARCH_PATH": 'bill"ing',
            "PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS": "7000",
        }
        assert Database(env).query("SELECT :x", x=42) == [[42]]
        assert connection.statements == [
            "SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY",
            "SET statement_timeout = 7000",
            'SET search_path = "bill""ing", public',
            "BEGIN TRANSACTION READ ONLY; SET LOCAL statement_timeout = 7000; "
            'SET LOCAL search_path = "bill""ing", public',
            "SELECT :x",
            "ROLLBACK",
        ]

    def test_a_statement_no_encoding_can_send_fails_as_a_statement_and_keeps_the_session(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A lone surrogate in a name a tool puts into its SQL (sample_rows, describe_table): the driver raised
        UnicodeEncodeError, which nothing caught — an internal error with a traceback, "failed" in the query log,
        and a session left in the server's debt: with a parameter, Parse and Describe had gone out already, and
        the next statement read their answers instead of its own."""
        refusing = RefusingWhatCannotBeEncoded()
        monkeypatch.setattr("pg8000.native.Connection", lambda **_kwargs: refusing)
        database = Database({"PGUSER": "app", "PGPASSFILE": os.devnull})
        with pytest.raises(QueryFailedError, match="PostgreSQL cannot receive the request") as caught:
            database.query("SELECT '\ud800'")
        assert isinstance(caught.value.__cause__, UnicodeEncodeError)
        assert refusing.closed == 1  # closed, not rolled back: its ROLLBACK would have read the wrong messages
        assert database.query("SELECT 1") == [[1]]  # on a session opened anew
        assert refusing.closed == 1
        assert [statement for statement in refusing.statements if statement.startswith(("SELECT", "ROLLBACK"))] == [
            "SELECT 1",
            "ROLLBACK",
        ]

    def test_a_begin_over_a_search_path_no_encoding_can_send_is_the_statements_own_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The schema to look in first is the server's own setting, and it goes into BEGIN. The session setup
        refuses one no encoding can send already; a session that is open when the settings are read again (status
        does that) meets it in BEGIN, where the driver fails the same way, before anything is sent: the statement's
        own error, and the session is kept."""
        refusing = RefusingWhatCannotBeEncoded()
        monkeypatch.setattr("pg8000.native.Connection", lambda **_kwargs: refusing)
        env = {"PGUSER": "app", "PGPASSFILE": os.devnull}
        database = Database(env)
        assert database.query("SELECT 1") == [[1]]  # the session is open, over a search_path that encodes
        sent = len(refusing.statements)
        database.settings = Settings.from_env({**env, "PG_EXPLORER_MCP_SEARCH_PATH": "sche\udcffma"})  # as reread()
        with pytest.raises(QueryFailedError, match="PostgreSQL cannot receive the request") as caught:
            database.query("SELECT 1")
        assert isinstance(caught.value.__cause__, UnicodeEncodeError)
        assert refusing.statements[sent:] == []  # BEGIN itself never went out
        assert refusing.closed == 0
        database.settings = Settings.from_env(env)
        assert database.query("SELECT 1") == [[1]]  # on the same session
        assert refusing.closed == 0

    def test_a_statement_without_parameters_is_unnamed_too_and_rolled_back_on_failure(
        self, connection: FakeConnection, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db = Database({"PGUSER": "app", "PGPASSFILE": os.devnull})
        assert db.query("SELECT 1") == [[1]]
        assert connection.statements[-3:] == [
            "BEGIN TRANSACTION READ ONLY; SET LOCAL statement_timeout = 5000",
            "SELECT 1",
            "ROLLBACK",
        ]

        def refuse(sql: str) -> SimpleNamespace:
            raise pg8000.exceptions.DatabaseError({"C": "42P01", "M": f"{sql}: relation does not exist"})

        monkeypatch.setattr(connection, "execute_unnamed", refuse)
        with pytest.raises(QueryFailedError, match="42P01"):
            db.query("SELECT * FROM nowhere")
        assert connection.statements[-1] == "ROLLBACK"  # the transaction is closed whatever happened in it

    def test_read_only_sets_the_limits_for_its_transaction_too(self, connection: FakeConnection) -> None:
        db = Database({"PGUSER": "app", "PGPASSFILE": os.devnull, "PG_EXPLORER_MCP_SEARCH_PATH": "shop"})
        assert db.read_only("SELECT 1", 5, cursor=True) == (["n"], [[1]], False)
        # One row first, then as many as the data left allows: one more than the five that may be shown.
        assert connection.statements[-5:] == [
            'BEGIN TRANSACTION READ ONLY; SET LOCAL statement_timeout = 5000; SET LOCAL search_path = "shop", public',
            "DECLARE pg_explorer_mcp_rows NO SCROLL CURSOR FOR SELECT 1",
            "FETCH FORWARD 1 FROM pg_explorer_mcp_rows",
            "FETCH FORWARD 5 FROM pg_explorer_mcp_rows",
            "ROLLBACK",
        ]

    def test_a_session_that_drops_once_costs_one_transact_and_a_second_session(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The retry belongs to the one skeleton of query and _read (db._transact): query() goes through it
        once, and inside that one call the statement runs again on a session of its own."""
        sessions: list[Dropping] = []

        def opening(self: Database) -> Dropping:  # noqa: ARG001
            sessions.append(Dropping(drops=len(sessions) == 0))
            return sessions[-1]

        monkeypatch.setattr(Database, "_connect", opening)
        calls: list[str] = []
        transact = Database._transact

        def counting(self: Database, body: Any) -> Any:
            calls.append("transact")
            return transact(self, body)

        monkeypatch.setattr(Database, "_transact", counting)
        database = Database({"PGUSER": "app", "PGPASSFILE": os.devnull})
        assert database.query("SELECT 1") == [[1]]
        assert calls == ["transact"]  # one query is one transaction skeleton, the drop inside it included
        assert len(sessions) == 2  # the statement ran on a second session within that one skeleton
        assert (sessions[0].closed, sessions[1].closed) == (1, 0)  # the dropped one was closed first
        assert sessions[0].statements[-2:] == [
            "BEGIN TRANSACTION READ ONLY; SET LOCAL statement_timeout = 5000",
            "ROLLBACK",
        ]
        assert sessions[1].statements[-3:] == [
            "BEGIN TRANSACTION READ ONLY; SET LOCAL statement_timeout = 5000",
            "SELECT 1",
            "ROLLBACK",
        ]


class TestSeveralHosts:
    """PGHOST may list several hosts and PGPORT one port for all or one per host, as libpq takes them."""

    def test_hosts_and_ports_pair_up_like_libpq(self) -> None:
        s = settings(PGHOST="h1, h2", PGPORT="6544")
        assert [(e.host, e.port) for e in s.endpoints] == [("h1", 6544), ("h2", 6544)]
        assert s.describe() == "app@h1:6544,h2:6544/app (sslmode=prefer)"
        s = settings(PGHOST="h1,h2", PGPORT="6544,6545")
        assert [(e.host, e.port) for e in s.endpoints] == [("h1", 6544), ("h2", 6545)]
        assert (s.host, s.port) == ("h1", 6544)  # the first, where one host is asked for
        assert db.split_hosts(",h2", "1") == [("localhost", 1), ("h2", 1)]  # an empty host is localhost, as in libpq
        assert db.split_hosts("h", "65535") == [("h", 65535)]  # the first and the last port are ports

    @pytest.mark.parametrize(
        ("ports", "problem"),
        [
            ("1,2,3", "PGPORT='1,2,3' lists 3 ports for 2 hosts"),
            ("1,x", "PGPORT='1,x' is not a number"),
            ("99999", "PGPORT='99999' is not a port number from 1 to 65535"),
            ("-1", "PGPORT='-1' is not a port number from 1 to 65535"),
            ("0", "PGPORT='0' is not a port number from 1 to 65535"),
            ("65536", "PGPORT='65536' is not a port number from 1 to 65535"),
            ("1,65536", "PGPORT='1,65536' is not a port number from 1 to 65535"),
        ],
    )
    def test_ports_that_match_no_host_are_explained(self, ports: str, problem: str) -> None:
        """A port out of range is refused here: accepted, pg8000 failed on it later and the hint blamed PGHOST."""
        assert problem in Database({"PGHOST": "h1,h2", "PGPORT": ports, "PGUSER": "app"}).describe_target()

    def test_each_host_reads_its_own_password_line(self, tmp_path: Path) -> None:
        passfile = tmp_path / "pgpass"
        passfile.write_text("h1:6544:app:app:one\nh2:6545:app:app:two\n", encoding="utf-8")
        passfile.chmod(0o600)
        s = settings(PGPASSFILE=str(passfile), PGHOST="h1,h2", PGPORT="6544,6545")
        assert [e.password for e in s.endpoints] == ["one", "two"]

    def test_the_session_is_on_the_first_host_that_lets_the_login_in(self, monkeypatch: pytest.MonkeyPatch) -> None:
        tried: list[tuple[str, int]] = []

        class Connection(FakeConnection):
            def __init__(self, **kwargs: Any) -> None:
                tried.append((kwargs["host"], kwargs["port"]))
                if kwargs["host"] == "h1":
                    raise failure("x", ConnectionRefusedError())  # down
                if kwargs["host"] == "h2":
                    raise failure({"C": "28P01", "M": "password authentication failed"})  # up, but no
                super().__init__()

        monkeypatch.setattr("pg8000.native.Connection", Connection)
        database = Database({"PGUSER": "app", "PGPASSFILE": os.devnull, "PGHOST": "h1,h2,h3", "PGPORT": "6544"})
        conn = database._connection()
        assert tried == [("h1", 6544), ("h2", 6544), ("h3", 6544)]
        assert conn.statements[0] == "SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY"

    def test_every_host_failing_names_each_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(**kwargs: Any) -> None:
            if kwargs["host"] == "h1":
                raise failure("x", ConnectionRefusedError())
            raise failure({"C": "28P01", "M": "password authentication failed"})

        monkeypatch.setattr("pg8000.native.Connection", refuse)
        env = {"PGUSER": "app", "PGPASSFILE": os.devnull, "PGHOST": "h1,h2", "PGPORT": "6544", "PGPASSWORD": "x"}
        with pytest.raises(DatabaseUnavailableError) as caught:
            Database(env).server_info()
        assert str(caught.value).startswith(
            "None of the hosts let the login in. Nothing accepts connections at h1:6544"
        )
        assert "Login as 'app' failed" in str(caught.value)
        assert caught.value.host_down is False  # h2 answered: another login there may do

    def test_host_down_holds_only_when_no_host_answered(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def silence(**kwargs: Any) -> None:  # noqa: ARG001
            raise failure("x", ConnectionRefusedError())

        monkeypatch.setattr("pg8000.native.Connection", silence)
        with pytest.raises(DatabaseUnavailableError) as caught:
            Database({"PGUSER": "app", "PGPASSFILE": os.devnull, "PGHOST": "h1,h2"}).server_info()
        assert caught.value.host_down is True
        assert str(caught.value).count("Nothing accepts connections") == 2


class ServerWithoutTls:
    """A server with no SSL that refuses every password, the way one with a wrong password or pg_hba.conf does:
    "N" to an SSLRequest, ErrorResponse 28P01 to a startup packet. It notes what each connection came for."""

    SSL_REQUEST = 80877103

    def __init__(self) -> None:
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(8)
        self.port = self.server.getsockname()[1]
        self.came_for: list[str] = []  # "ssl" or "login", per message, in the order they came
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self) -> None:
        self.server.close()

    def _serve(self) -> None:
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return  # closed
            with client:
                self._answer(client)

    def _answer(self, client: socket.socket) -> None:
        client.settimeout(5)
        with contextlib.suppress(OSError):
            while head := _exactly(client, 4):
                (length,) = struct.unpack("!i", head)
                message = _exactly(client, length - 4)
                if struct.unpack("!i", message[:4])[0] == self.SSL_REQUEST:
                    self.came_for.append("ssl")
                    client.sendall(b"N")  # no SSL here: the client goes on in plain text or gives up
                else:
                    self.came_for.append("login")
                    fields = b'SFATAL\0C28P01\0Mpassword authentication failed for user "app"\0\0'
                    client.sendall(b"E" + struct.pack("!i", len(fields) + 4) + fields)
                    return


def _exactly(client: socket.socket, count: int) -> bytes:
    data = b""
    while len(data) < count:
        part = client.recv(count - len(data))
        if not part:
            return data
        data += part
    return data


class TestBothWaysOfAllow:
    """PGSSLMODE=allow tries the login in plain text and then over TLS: when both fail, both reasons are named."""

    @pytest.fixture
    def server(self) -> Iterator[ServerWithoutTls]:
        refusing = ServerWithoutTls()
        yield refusing
        refusing.close()

    def env(self, server: ServerWithoutTls, **overrides: str) -> dict[str, str]:
        return {
            "PGUSER": "app",
            "PGPASSWORD": "wrong-password",
            "PGHOST": "127.0.0.1",
            "PGPORT": str(server.port),
            "PGDATABASE": "app",
            "PGSSLMODE": "allow",
            "PGPASSFILE": os.devnull,
            **overrides,
        }

    def test_a_wrong_password_on_a_server_without_tls_names_the_password_and_the_tls(
        self, server: ServerWithoutTls
    ) -> None:
        """The first way fails with the server's own reason, the second mechanically ("Server refuses SSL"). The
        second alone came out: the user was told to check PGSSLMODE and PGSSLROOTCERT, and nothing of the password."""
        where = f"127.0.0.1:{server.port}"
        with pytest.raises(DatabaseUnavailableError) as caught:
            Database(self.env(server)).query("SELECT 1")
        text = str(caught.value)
        assert caught.value.host_down is False
        assert f"None of the ways of connecting to {where} let the login in. " in text
        refused = "Login as 'app' failed: password authentication failed for user"
        no_tls = f"TLS with {where} failed: Server refuses SSL. Check PGSSLMODE and PGSSLROOTCERT."
        assert refused in text  # what to fix
        assert no_tls in text  # the way that was only tried
        assert text.index(refused) < text.index(no_tls)  # in the order the ways were tried
        assert "Never paste it into the chat" in text
        assert server.came_for == ["login", "ssl"]  # plain text first, then TLS: as many attempts as before

    @pytest.mark.parametrize(
        ("mode", "came_for", "reason"),
        [
            ("disable", ["login"], "Login as 'app' failed"),
            ("require", ["ssl"], "Server refuses SSL"),
            ("prefer", ["ssl", "login"], "Login as 'app' failed"),  # no SSL offered: it goes on in plain text
        ],
    )
    def test_one_way_or_a_way_that_goes_on_has_its_one_reason(
        self, server: ServerWithoutTls, mode: str, came_for: list[str], reason: str
    ) -> None:
        """Only allow tries two ways one after the other; the others answer as they did."""
        with pytest.raises(DatabaseUnavailableError) as caught:
            Database(self.env(server, PGSSLMODE=mode)).query("SELECT 1")
        assert reason in str(caught.value)
        assert "None of the ways" not in str(caught.value)
        assert server.came_for == came_for

    def test_ways_that_fail_alike_are_named_once(self, server: ServerWithoutTls) -> None:
        """A setting no encoding can send fails both ways before either reaches the host."""
        with pytest.raises(DatabaseUnavailableError) as caught:
            Database(self.env(server, PGUSER="po\udcffter")).query("SELECT 1")
        assert str(caught.value).startswith("PGUSER holds a broken character that no encoding can send")
        assert server.came_for == []  # nothing reached the server

    def test_a_host_that_does_not_answer_is_not_tried_over_tls_either(self, unreachable_env: dict[str, str]) -> None:
        """The first way is the last when the host is down: it will not answer TLS either, as before."""
        with pytest.raises(DatabaseUnavailableError) as caught:
            Database(dict(unreachable_env, PGSSLMODE="allow")).query("SELECT 1")
        assert caught.value.host_down is True
        assert "Nothing accepts connections at" in str(caught.value)
        assert "None of the ways" not in str(caught.value)


class TestConnectFailure:
    """One place says what a failure to connect means, with the shape of the exception the driver gives (ADR 0001)."""

    ENDPOINT = Endpoint("db.example", 5432, None, None)

    def settings(self) -> Settings:
        return Settings.from_env({"PGUSER": "app", "PGPASSFILE": os.devnull})

    def test_a_scram_login_without_a_password_fails_on_none_decode_and_is_explained(self) -> None:
        failure = db.connect_failure(
            AttributeError("'NoneType' object has no attribute 'decode'"), self.settings(), self.ENDPOINT
        )
        assert failure is not None
        assert failure.host_down is False
        assert "Set the password with" in str(failure)

    def test_the_same_error_with_a_password_set_is_the_drivers_own_bug(self) -> None:
        endpoint = Endpoint("db.example", 5432, "s3cret", passwords.STORE)
        assert db.connect_failure(AttributeError("boom"), self.settings(), endpoint) is None

    def test_no_answer_and_a_dropped_connection_are_told_apart(self) -> None:
        settings = self.settings()
        refused = db.connect_failure(ConnectionRefusedError(61, "Connection refused"), settings, self.ENDPOINT)
        dropped = db.connect_failure(RuntimeError("network error"), settings, self.ENDPOINT)
        assert refused is not None
        assert refused.host_down is True  # nothing answered: no other login on this host will do either
        assert "Nothing accepts connections" in str(refused)
        assert dropped is not None
        assert dropped.host_down is False  # the host answered: it closed the connection, usually over a password
        assert "closed it during the login" in str(dropped)

    @pytest.mark.parametrize(
        ("exc", "fragment"),
        [
            (socket.gaierror(8, "nodename nor servname"), "cannot be resolved"),
            (socket.timeout("timed out"), "timed out"),
            (RuntimeError({"C": "3D000", "M": "database missing"}), "does not exist"),
            (RuntimeError({"C": "28000", "M": "no pg_hba.conf entry"}), "refused"),
            (ssl.SSLError("SSL handshake failed"), "TLS"),
        ],
    )
    def test_the_servers_answers_are_named_by_their_kind(self, exc: Exception, fragment: str) -> None:
        failure = db.connect_failure(exc, self.settings(), self.ENDPOINT)
        assert failure is not None
        assert fragment in str(failure)

    def test_a_timeout_the_driver_wrapped_as_a_network_error_is_a_silent_host(self) -> None:
        """The same timeout came as a raw socket.timeout (down) and as InterfaceError("network error") (not down),
        so the next login on the silent host was tried, and the stand cost a timeout per login (ADR 0006)."""
        found = db.connect_failure(
            failure("network error", socket.timeout("timed out")), self.settings(), self.ENDPOINT
        )
        assert found is not None
        assert found.host_down is True
        assert "timed out" in str(found)

    def test_a_root_cert_that_is_not_there_is_a_tls_failure_not_a_refusal(self, tmp_path: Path) -> None:
        """The SSL context is made before anything reaches the host: a missing PGSSLROOTCERT file escaped as a raw
        FileNotFoundError, an internal error to the model."""
        cert = tmp_path / "absent.pem"
        env = {"PGUSER": "app", "PGPASSFILE": os.devnull, "PGSSLMODE": "verify-ca", "PGSSLROOTCERT": str(cert)}
        with pytest.raises(DatabaseUnavailableError) as caught:
            Database(env).server_info()
        assert str(caught.value).startswith("TLS with localhost:5432 failed: [Errno 2] No such file or directory")
        assert "Check PGSSLMODE and PGSSLROOTCERT" in str(caught.value)
        assert caught.value.host_down is True  # every login of the entry has that root cert: no other is tried
