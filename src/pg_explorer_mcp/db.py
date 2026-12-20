"""Read-only access to PostgreSQL through the vendored pg8000 driver.

Connection settings come from the PG* environment variables; the password comes from
PGPASSWORD, from the server's password store in the system's secure storage (ADR 0012)
or, for those who had one before the store, from the password file psql uses. PGHOST
may list several hosts separated by commas, with one port for all of them or one per
host in PGPORT, and they are tried in turn, as libpq tries them. Failures are raised
with a message that tells the model, and through it the user, what to fix.
"""

from __future__ import annotations

import contextlib
import errno
import getpass
import json
import math
import os
import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn, TypeVar

import pg8000.exceptions
import pg8000.native

from . import environment, passwords
from .i18n import t

T = TypeVar("T")
# No route to the host: with the stands behind a VPN, the usual sign that the VPN is down.
_NO_ROUTE = frozenset(
    code for code in (errno.EHOSTUNREACH, errno.ENETUNREACH, errno.ENETDOWN, getattr(errno, "EHOSTDOWN", None)) if code
)
SSL_MODES = ("disable", "allow", "prefer", "require", "verify-ca", "verify-full")
DEFAULT_STATEMENT_TIMEOUT_MS = 5000
SOCKET_TIMEOUT_S = 30
STATEMENT_GRACE_S = 5  # a socket outwaits the statement timeout, so PostgreSQL's own error comes first
CURSOR_NAME = "pg_explorer_mcp_rows"  # the cursor of read_only: one transaction old, so the rename cost nothing
MIB = 1024 * 1024
ROWS_BYTES = MIB  # of data read for one answer: beyond it rows are left unread, and the answer says so
FIRST_ROWS = 1  # the first batch through a cursor: from its weight the size of the next follows


@dataclass(frozen=True)
class Rows:
    """What one statement returned through a cursor.

    more: rows were left unread. heavy: they were left because of ROWS_BYTES and not because of the limit
    of rows, which allows more than were read: the rows are large.
    """

    columns: list[str]
    rows: list[Sequence[Any]]
    more: bool
    heavy: bool = False


class DatabaseUnavailableError(Exception):
    """The server cannot reach or log in to the database.

    host_down says the host did not answer at all (refused, unresolved, unreachable,
    timed out, or the connection was lost), as opposed to a server that answered and
    turned the login down: another login on that host would fail the same way.
    """

    def __init__(self, message: str, *, host_down: bool = False) -> None:
        super().__init__(message)
        self.host_down = host_down


class QueryFailedError(Exception):
    """PostgreSQL rejected a statement: code is its SQLSTATE and server_message its own text, when it sent them."""

    def __init__(self, text: str, code: str | None = None, server_message: str | None = None) -> None:
        super().__init__(text)
        self.code = code
        self.server_message = server_message


class OverdueError(Exception):
    """The call this thread works for has answered without it, so nothing more is done for that call."""


# For a thread that asks one stand of a call over several, when that call answers (time.monotonic());
# None in the call's own thread. The call answers then without the stands still at work (ADR 0006).
_deadline: ContextVar[float | None] = ContextVar("pg_mcp_deadline", default=None)
# Whether this context is such a thread's (answer_by). time_budget() sets the same deadline for the call's own
# thread, so the deadline alone does not tell the two apart: the pool goes by this (Pool.database).
_worker: ContextVar[bool] = ContextVar("pg_mcp_worker", default=False)
# Only explicitly budgeted diagnostics shorten running statements. Multi-stand response deadlines
# retain their existing behavior: the worker may finish its current statement after the response.
_query_deadline: ContextVar[float | None] = ContextVar("pg_mcp_query_deadline", default=None)


def answer_by(deadline: float) -> None:
    """Work for a call that answers by this time (time.monotonic()), from now on in the current context.

    Past it the call has answered without this thread, which may still be running a statement: the thread
    takes no connection and starts no statement, a wait for a busy session ends, and rows that arrive
    later count for no call.
    """
    _deadline.set(deadline)
    _worker.set(True)


def deadline() -> float | None:
    """When the call this context works for answers; None in the call's own thread."""
    return _deadline.get()


def worker() -> bool:
    """Whether this context is a thread asking one stand of a call over several (answer_by).

    Not the call's own thread working within a time budget (time_budget), which sets the same deadline:
    that thread is the call still, and the pool treats it so.
    """
    return _worker.get()


@contextlib.contextmanager
def time_budget(seconds: float) -> Iterator[None]:
    """Bound a series of queries, preserving any earlier caller's deadline."""
    due = time.monotonic() + seconds
    previous = deadline()
    due = min(due, previous) if previous is not None else due
    token = _deadline.set(due)
    query_token = _query_deadline.set(due)
    try:
        yield
    finally:
        _query_deadline.reset(query_token)
        _deadline.reset(token)


def overdue() -> bool:
    """Whether the call this context works for has answered already, without this thread."""
    due = _deadline.get()
    return due is not None and time.monotonic() >= due


@dataclass
class Counters:
    """Statements run through read_only and the rows they returned, for the query log.

    A call over several stands runs its statements in threads, so the counts are bumped under a lock.
    """

    statements: int = 0
    rows: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def count(self, rows: int) -> None:
        """One more statement has run, returning that many rows."""
        with self._lock:
            self.statements += 1
            self.rows += rows


# The rows of the call this code runs in, apart from the pool's totals; set by a tool's call (see
# rows_of_call), carried into every stand's thread by the context copy the thread starts with.
_rows_of_call: ContextVar[Counters | None] = ContextVar("pg_explorer_mcp_rows_of_call", default=None)


@contextlib.contextmanager
def rows_of_call(counters: Counters | None) -> Iterator[Counters | None]:
    """Count the rows read inside as this call's own, however the pool's windows fall.

    The query log's line of a call says how many rows it read: with only the pool's running totals,
    a stand's thread finishing late — after its call answered, before its own deadline — would add
    to whatever call runs then. These counters follow the call's context instead. None counts for
    no call: a mark made by hand, or a log that is off.
    """
    token = _rows_of_call.set(counters)
    try:
        yield counters
    finally:
        _rows_of_call.reset(token)


@dataclass(frozen=True)
class Endpoint:
    """One host of the settings, with its port, the password for that host and where the password came from.

    source is one of passwords.ENVIRONMENT, STORE, FILE and REGISTRY, or None when there is no password.
    """

    host: str
    port: int
    password: str | None
    source: str | None = None

    @property
    def address(self) -> str:
        """host:port of this endpoint."""
        return f"{self.host}:{self.port}"


@dataclass(frozen=True)
class Settings:
    """Connection settings read from the PG* variables, as libpq reads them."""

    endpoints: tuple[Endpoint, ...]  # the hosts in the order to try them; at least one
    database: str
    user: str
    sslmode: str
    sslrootcert: str | None
    statement_timeout_ms: int
    passfile: str
    socket_timeout_s: int = SOCKET_TIMEOUT_S
    search_path: str | None = None  # a schema to look in first, for one of many stands

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        """Read libpq-style settings; ValueError explains a bad value."""
        user = env.get("PGUSER")
        if not user:
            try:
                user = getpass.getuser()  # the libpq default: the name the server runs as
            except (OSError, KeyError) as exc:  # no login name in the environment and no passwd entry either
                raise ValueError(t("db.no_os_user", error=exc)) from exc
        database = env.get("PGDATABASE") or user
        sslmode = (env.get("PGSSLMODE") or "prefer").lower()
        if sslmode not in SSL_MODES:
            raise ValueError(t("db.bad_sslmode", value=sslmode, choices=", ".join(SSL_MODES)))
        passfile = passwords.pgpass_path(env)
        # Each host may have a password of its own, as libpq reads the password file; see passwords.lookup
        # for where a password is taken from.
        endpoints = tuple(
            Endpoint(host, port, *passwords.lookup(env, host, port, database, user))
            for host, port in split_hosts(env.get("PGHOST") or "localhost", env.get("PGPORT") or "5432")
        )
        return cls(
            endpoints=endpoints,
            database=database,
            user=user,
            sslmode=sslmode,
            sslrootcert=env.get("PGSSLROOTCERT") or None,
            statement_timeout_ms=_int_setting(
                env, "PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS", DEFAULT_STATEMENT_TIMEOUT_MS
            ),
            passfile=passfile,
            socket_timeout_s=_int_setting(env, "PG_EXPLORER_MCP_SOCKET_TIMEOUT_S", SOCKET_TIMEOUT_S),
            search_path=env.get("PG_EXPLORER_MCP_SEARCH_PATH") or None,
        )

    @property
    def host(self) -> str:
        """The first host: the only one of most settings."""
        return self.endpoints[0].host

    @property
    def port(self) -> int:
        """The first host's port: the only one of most settings."""
        return self.endpoints[0].port

    @property
    def password(self) -> str | None:
        """The first host's password: each host may have one of its own."""
        return self.endpoints[0].password

    @property
    def source(self) -> str | None:
        """Where the first host's password came from (passwords.ENVIRONMENT, STORE, FILE, REGISTRY), if any."""
        return self.endpoints[0].source

    @property
    def addresses(self) -> str:
        """host:port of every host, separated by commas."""
        return ",".join(endpoint.address for endpoint in self.endpoints)

    def describe(self) -> str:
        """The settings as one line, user@hosts/database, for errors and status."""
        return f"{self.user}@{self.addresses}/{self.database} (sslmode={self.sslmode})"


class Database:
    """One lazily opened, read-only session that reconnects once if it drops.

    The session runs one transaction at a time. A call over several stands answers without a stand
    that is slow, and that stand's thread goes on with its statement: the next call that needs the
    session waits for the statement to end (ADR 0006).
    """

    def __init__(self, env: Mapping[str, str] | None = None, counters: Counters | None = None) -> None:
        self._conn: pg8000.native.Connection | None = None
        self.settings: Settings | None = None
        self._config_error: str | None = None
        self._counters = counters or Counters()  # shared by all connections of a stands pool
        self._lock = threading.Lock()  # held for a transaction, and for opening the session it runs in
        self._env = environment.with_legacy_names(os.environ) if env is None else env
        # The server's password store (ADR 0012); None where the system has none, or it is switched off.
        self.passwords = passwords.current(self._env)
        self.passwords_off = passwords.is_off(self._env)
        try:
            self.settings = Settings.from_env(self._env)
        except ValueError as exc:
            self._config_error = str(exc)

    def configured_with(self, env: Mapping[str, str]) -> bool:
        """Whether this connection was made from exactly these variables: a section changed since makes another."""
        return dict(self._env) == dict(env)

    @property
    def statements_run(self) -> int:
        """Statements this connection has run: for the query log."""
        return self._counters.statements

    @property
    def rows_read(self) -> int:
        """Rows those statements returned: for the query log."""
        return self._counters.rows

    def describe_target(self) -> str:
        """What to answer when the settings do not configure a database: the reason."""
        if self.settings is None:
            return t("db.not_configured", error=self._config_error)
        return self.settings.describe()

    def log_context(self) -> dict[str, str]:
        """One database has no stand to name: the query log says nothing more of it (the pool of many stands does)."""
        return {}

    def query(self, sql: str, **params: Any) -> list[Sequence[Any]]:
        """Run exactly one statement in a transaction of its own; :name placeholders take values from params."""
        return self._transact(lambda conn: _run_one_statement(conn, sql, params))

    def read_only(self, sql: str, max_rows: int, *, cursor: bool) -> tuple[list[str], list[Sequence[Any]], bool]:
        """Run one statement inside a READ ONLY transaction that is always rolled back.

        The text goes to PostgreSQL as it is, through the extended protocol, so it can
        hold one statement only, and pg8000 never parses it for :name parameters.
        With cursor=True the rows come through a cursor, never more than max_rows + 1,
        to learn whether more exist. Returns column names, rows and that flag.
        """
        found = self._read(sql, max_rows, cursor=cursor)
        return found.columns, found.rows, found.more

    def read_rows(self, sql: str, max_rows: int) -> Rows:
        """What read_only gives for rows, and whether they were left unread because they are large."""
        return self._read(sql, max_rows, cursor=True)

    def _read(self, sql: str, max_rows: int, *, cursor: bool) -> Rows:
        """One statement's rows, cut to max_rows and counted for the query log; _transact does the rest."""

        def body(conn: pg8000.native.Connection) -> tuple[list[str], list[Sequence[Any]], bool, bool]:
            if cursor:
                return _fetch(conn, sql, max_rows)
            context = conn.execute_unnamed(sql)
            columns = [str(column["name"]) for column in context.columns or []]
            return columns, list(context.rows or []), False, False

        columns, rows, more, heavy = self._transact(body)
        returned = rows[:max_rows]
        if not overdue():  # rows that arrive after the call has answered count for no call
            self._counted(len(returned))
        return Rows(columns, returned, more or len(rows) > max_rows, heavy)

    def _counted(self, rows: int) -> None:
        """Rows into the pool's totals and the call's own: the window they land in is not whose they are.

        A stand's thread may finish its statement after its call has answered but before its own
        deadline: the pool's counters then grow inside the window of whatever call runs next, and
        that call's line would count rows it never saw. The call's own counters travel with the
        call's context, of which the stand's thread carries a copy.
        """
        self._counters.count(rows)
        mine = _rows_of_call.get()
        if mine is not None:
            mine.count(rows)

    def server_info(self) -> dict[str, str]:
        """Database, role, version, read-only flag, statement timeout and superuserness, as status shows them."""
        row = self.query(
            "SELECT current_database(), current_user, current_setting('server_version'), "
            "current_setting('transaction_read_only'), current_setting('statement_timeout'), "
            "current_setting('is_superuser')"
        )[0]
        keys = ("database", "user", "server_version", "read_only", "statement_timeout", "is_superuser")
        return {key: str(value) for key, value in zip(keys, row, strict=True)}

    def close(self) -> None:
        """Close the session, if one is open; what cannot be closed is gone anyway."""
        if self._conn is not None:
            with contextlib.suppress(Exception):  # the session is gone either way
                self._conn.close()
            self._conn = None

    def _lost(self, exc: Exception) -> str:
        return t("db.lost", target=self.describe_target(), error=exc)

    def _transact(self, body: Callable[[pg8000.native.Connection], T]) -> T:
        """What body returns, read on the session inside a transaction of its own that is always rolled back.

        One skeleton for query and _read: the session for one transaction (_turn), BEGIN with the limits
        of the call and ROLLBACK whatever happened in between, and what a failure means. A statement the
        server rejects is QueryFailedError, and so is a statement the driver could not encode in UTF-8: that
        session is closed, not rolled back (see below). A rollback of its own that fails — a backend killed
        in that exact moment, a connection dropped — is neither: what body read is returned as it was, and
        the session is closed, for a transaction left open in it would hand the next call a stale snapshot.
        A connection that drops is closed and the statement runs once more on a new session, as a pooler
        may have taken the old one between two calls; a second drop is DatabaseUnavailableError: the host is
        not to be relied on now. Opening the session is outside the attempts: its failures are already
        DatabaseUnavailableError, with every host that was tried.
        """
        with self._turn():
            for attempt in (1, 2):
                conn = self._connection()
                try:
                    conn.execute_simple(transaction_start(self.settings))
                    try:
                        result = body(conn)
                    except UnicodeEncodeError as exc:
                        # A lone surrogate in a name or a value of the statement. Not all of it stayed in: with a
                        # parameter the driver sends Parse and Describe before it fails on the value, and the
                        # server's answers to those wait in the socket for the next statement, which then reads
                        # the messages of the last (rows without columns, an exception in the driver). Such a
                        # session is closed here, never rolled back; the next call opens a new one.
                        self.close()
                        _unencodable(exc)
                    finally:
                        if self._conn is conn and self._conn is not None:  # else closed above: no rollback
                            try:
                                self._conn.execute_simple("ROLLBACK")
                            except (pg8000.exceptions.DatabaseError, pg8000.exceptions.InterfaceError, OSError):
                                # What the statement did is already answered for, one way or the other; the
                                # rollback failing is not another verdict on it. The session cannot run another
                                # transaction on top of the one still open, so it is closed.
                                self.close()
                    return result
                except pg8000.exceptions.DatabaseError as exc:
                    raise _query_failed(exc) from exc
                except UnicodeEncodeError as exc:
                    _unencodable(exc)  # BEGIN itself, over a search_path no encoding can send: nothing went out
                except (pg8000.exceptions.InterfaceError, OSError) as exc:
                    self.close()
                    if attempt == 2:
                        raise DatabaseUnavailableError(self._lost(exc), host_down=True) from exc
        raise AssertionError("unreachable")

    @contextlib.contextmanager
    def _turn(self) -> Iterator[None]:
        """The session for one transaction, once the transaction another thread runs on it has ended.

        That thread can only be a stand's that did not answer in time: its call answered without it, and
        it is finishing its statement. The wait is no longer than an open socket waits for an answer, past
        the statement timeout, and not past the end of the waiting thread's own call; a session busy for
        longer than the socket waits is reported as such. A wait that the end of the call cuts short ends
        with the call, though on Windows it may end a few milliseconds before time.monotonic() gets there:
        the thread gives up, and the call names the stand among those that did not answer in time. The
        session is opened in the turn too, so two threads never open two.
        """
        if overdue():
            raise OverdueError
        wait: float = socket_timeout(self.settings) if self.settings else SOCKET_TIMEOUT_S
        due = deadline()
        left = math.inf if due is None else due - time.monotonic()  # until the call answers
        if not self._lock.acquire(timeout=max(0.0, min(wait, left))):
            if left <= wait or overdue():
                raise OverdueError
            raise DatabaseUnavailableError(t("db.busy", target=self.describe_target()))
        try:
            yield
        finally:
            self._lock.release()

    def _connection(self) -> pg8000.native.Connection:
        if self._conn is None:
            self._conn = self._connect()
        return self._conn

    def _connect(self) -> pg8000.native.Connection:
        self.reread()
        settings = self.settings
        if settings is None:
            raise DatabaseUnavailableError(t("db.settings_invalid", error=self._config_error))
        # The hosts in turn, as libpq tries them: the session is on the first that lets the login in.
        # The error names every host that did not, and host_down holds only when none of them answered.
        failures: list[DatabaseUnavailableError] = []
        for endpoint in settings.endpoints:
            try:
                conn = _open(settings, endpoint)
            except DatabaseUnavailableError as exc:
                failures.append(exc)
                continue
            return _prepared(conn, settings)
        every_host_down = all(failure.host_down for failure in failures)
        if len(failures) == 1:
            raise failures[0]
        message = t("db.every_host_failed", failures="; ".join(str(failure) for failure in failures))
        raise DatabaseUnavailableError(message, host_down=every_host_down) from failures[-1]

    def reread(self) -> None:
        """Read the settings again: before a session is opened, and before status describes them.

        A password put into the store, or changed in the password file, since the settings were read
        needs no restart. These cannot have got worse: they were good enough to get this far.
        """
        with contextlib.suppress(ValueError):
            self.settings = Settings.from_env(self._env)


def _fetch(
    conn: pg8000.native.Connection, sql: str, max_rows: int
) -> tuple[list[str], list[Sequence[Any]], bool, bool]:
    """Rows through a cursor, a batch at a time, with what tells why the reading stopped.

    The columns, the rows (one past max_rows at most), whether rows were left unread, and whether the
    limit of data, not the limit of rows, is what stopped the reading.

    A value in an answer is cut to 200 characters, so rows are loaded for nothing: a result of large ones
    is read only as far as ROWS_BYTES. The first batch is one row: the batch that follows takes as many rows
    as the data left allows at the weight of those read, so a result of small rows still takes two or three
    round trips. The first row of a result is read whole, whatever its size.
    """
    conn.execute_unnamed(f"DECLARE {CURSOR_NAME} NO SCROLL CURSOR FOR {sql}")
    columns: list[str] = []
    rows: list[Sequence[Any]] = []
    weight = 0
    heavy = False
    asked = min(FIRST_ROWS, max_rows + 1)  # one row past the limit only tells that there are more
    while True:
        context = conn.execute_simple(f"FETCH FORWARD {asked} FROM {CURSOR_NAME}")
        columns = columns or [str(column["name"]) for column in context.columns or []]
        batch = list(context.rows or [])
        rows.extend(batch)
        weight += sum(_weight(value) for row in batch for value in row)
        if len(batch) < asked or len(rows) > max_rows:
            break  # no rows left, or enough read to know that there are
        if weight >= ROWS_BYTES:
            heavy = True
            break
        per_row = max(weight / len(rows), 1.0)
        asked = max(1, min(max_rows + 1 - len(rows), int((ROWS_BYTES - weight) // per_row)))
    more = len(rows) > max_rows
    if heavy and not more:
        more = bool(conn.execute_simple(f"FETCH FORWARD 1 FROM {CURSOR_NAME}").rows)  # is any row left?
    return columns, rows, more, heavy


def _weight(value: Any) -> int:
    """The bytes a value takes as text, roughly: what tells how much of ROWS_BYTES a row used."""
    if isinstance(value, (str, bytes, bytearray, memoryview)):
        return len(value)
    if isinstance(value, (dict, list)):
        return len(json.dumps(value, ensure_ascii=False, default=str))
    return 16


def _open(settings: Settings, endpoint: Endpoint) -> pg8000.native.Connection:
    """A connection to one host, or DatabaseUnavailableError with what went wrong there."""
    socket_dir = endpoint.host if endpoint.host.startswith("/") else None
    try:
        attempts = _ssl_attempts(settings)
    except OSError as exc:  # PGSSLROOTCERT names no file, or no certificate: nothing reached the host yet
        raise DatabaseUnavailableError(t("db.tls", where=endpoint.address, detail=exc), host_down=True) from exc
    failures: list[DatabaseUnavailableError] = []
    for number, ssl_context in enumerate(attempts, start=1):
        try:
            conn = pg8000.native.Connection(
                user=settings.user,
                password=endpoint.password,
                host=None if socket_dir else endpoint.host,
                port=endpoint.port,
                database=settings.database,
                unix_sock=str(Path(socket_dir) / f".s.PGSQL.{endpoint.port}") if socket_dir else None,
                ssl_context=ssl_context,
                timeout=connect_timeout(settings),
                application_name="pg-explorer-mcp",
            )
            break
        except (pg8000.exceptions.Error, OSError, AttributeError, UnicodeError) as exc:
            failure = connect_failure(exc, settings, endpoint)
            if failure is None:
                raise
            failures.append(failure)
            if failure.host_down or number == len(attempts):  # a host that did not answer will not answer TLS either
                raise _every_attempt_failed(failures, endpoint.address) from exc
    return conn


def _every_attempt_failed(failures: list[DatabaseUnavailableError], where: str) -> DatabaseUnavailableError:
    """The failure of the last way tried, or one naming the reason of every way when they differ.

    PGSSLMODE=allow tries the login in plain text and then over TLS. libpq prints the reason of both; the last
    one alone came out here, and a user with a wrong password on a server without SSL was told to check
    PGSSLMODE and PGSSLROOTCERT, and nothing of the password. Ways that fail alike are named once.
    """
    reasons = list(dict.fromkeys(str(failure) for failure in failures))
    if len(reasons) == 1:
        return failures[-1]
    text = t("db.every_attempt_failed", where=where, failures="; ".join(reasons))
    return DatabaseUnavailableError(text, host_down=failures[-1].host_down)


def connect_failure(exc: Exception, settings: Settings, endpoint: Endpoint) -> DatabaseUnavailableError | None:
    """What went wrong in opening a connection to one host, in words, with whether the host is down.

    One place for what the vendored driver does with failures (pg8000 1.31.5, ADR 0001): it wraps most
    socket errors but not those of its TLS request, reports "network error" when the server closes the
    connection before the login is through, passes the server's fields as a dict in args[0], and fails a
    SCRAM login without a password on None.decode() — an AttributeError — instead of saying so, as it
    does for cleartext and MD5. A setting the driver cannot encode in UTF-8 (a lone surrogate in PGUSER,
    PGDATABASE or PGPASSWORD) or the DNS cannot resolve (in PGHOST) is a UnicodeError, raised before the
    host was reached: it names the variable, and the host is not down. None when the AttributeError is
    the driver's own bug and no failure of the connection: a password was set, and the caller lets it through.
    """
    if isinstance(exc, AttributeError):
        if endpoint.password is not None:
            return None
        return DatabaseUnavailableError(_password_hint(settings, t("db.password_unset")))
    # pg8000 wraps most socket errors, but not those of its TLS request.
    return DatabaseUnavailableError(_explain_connect_failure(exc, settings, endpoint), host_down=_host_down(exc))


def _prepared(conn: pg8000.native.Connection, settings: Settings) -> pg8000.native.Connection:
    """The connection with the session set up: read only, the statement timeout, the schema first."""
    # Connecting waited connect_timeout(); a statement may run for statement_timeout_ms,
    # so from here on the socket waits longer. pg8000 keeps the socket in _usock; the guard, so
    # that a vendored rename costs the longer wait, not every connection with an internal error.
    socket = getattr(conn, "_usock", None)
    if socket is not None:
        socket.settimeout(socket_timeout(settings))
    try:
        # Guardrails, not the security boundary: the role's privileges are. Every transaction sets
        # them again for itself (transaction_start), since a pooler may not keep the session.
        conn.run("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
        conn.run(f"SET statement_timeout = {int(settings.statement_timeout_ms)}")
        if settings.search_path:
            conn.run(f"SET search_path = {quote_ident(settings.search_path)}, public")
    except (pg8000.exceptions.Error, OSError, UnicodeEncodeError) as exc:
        # The first read of an answer is outside pg8000's own try (core._read): a socket that times out or
        # drops there raises its OSError itself; a search_path no encoding can send fails in the driver before
        # anything goes out. The session is gone either way, and closing it may fail too.
        with contextlib.suppress(Exception):
            conn.close()
        raise DatabaseUnavailableError(t("db.session_setup", error=exc), host_down=_host_down(exc)) from exc
    return conn


def _run_one_statement(conn: pg8000.native.Connection, sql: str, params: dict[str, Any]) -> list[Sequence[Any]]:
    # Always the extended query protocol, where PostgreSQL rejects a string with
    # several statements. pg8000's run() without parameters uses the simple
    # protocol instead, which executes "SELECT 1; COMMIT; DROP ..." in full.
    # The unnamed statement rather than a named one (prepare): a name is one more
    # thing a pooler can lose between the messages of a call.
    if params:
        rows: list[Sequence[Any]] = conn.run(sql, **params)
        return rows
    return list(conn.execute_unnamed(sql).rows or [])


def transaction_start(settings: Settings | None) -> str:
    """BEGIN with the limits of the call set for that transaction alone, as one message.

    A pooler in transaction mode between the server and PostgreSQL (pgbouncer, Odyssey) may serve each
    transaction from another server session, or reset the session in between (DISCARD ALL): what was
    SET when the connection was made is not there any more, and a prepared statement does not survive
    from one message to the next. So every call is one transaction, which pins one session for all its
    messages and carries its own limits.
    """
    statements = ["BEGIN TRANSACTION READ ONLY"]
    timeout = settings.statement_timeout_ms if settings is not None else 0
    due = _query_deadline.get()
    if due is not None:
        remaining = int((due - time.monotonic()) * 1000)
        if remaining <= 0:
            raise OverdueError
        timeout = min(timeout, remaining) if timeout > 0 else remaining
    if settings is not None or due is not None:
        statements.append(f"SET LOCAL statement_timeout = {timeout}")
    if settings is not None and settings.search_path:
        statements.append(f"SET LOCAL search_path = {quote_ident(settings.search_path)}, public")
    return "; ".join(statements)


def quote_ident(name: str) -> str:
    """An SQL name in double quotes, the quotes inside doubled: how every module of the server quotes an identifier."""
    return '"' + name.replace('"', '""') + '"'


def connect_timeout(settings: Settings) -> int:
    """Seconds to wait for the server to answer a new connection."""
    return settings.socket_timeout_s if settings.socket_timeout_s > 0 else SOCKET_TIMEOUT_S


def socket_timeout(settings: Settings) -> int:
    """Seconds the connected socket may wait.

    Past the statement timeout, so a slow statement fails with its own error. A socket that gave
    up first would drop the session, and query() would run the statement again.
    """
    if settings.statement_timeout_ms <= 0:
        # No statement limit: there is nothing for the socket to outlive, and the grace of a statement
        # that does not exist would cut a slow one off with a host-down lie and a second run of what
        # already ran. The socket waits what its own setting says, as it does while connecting.
        return connect_timeout(settings)
    return max(connect_timeout(settings), settings.statement_timeout_ms // 1000 + STATEMENT_GRACE_S)


def _host_down(exc: Exception) -> bool:
    """Whether the host did not answer at all, so that no login on it can succeed right now."""
    cause = exc.__cause__ if exc.__cause__ is not None else exc
    # A timeout is a silent host whatever pg8000 wrapped it in: from the second read on, the driver reports it
    # as "network error" (InterfaceError) with the socket.timeout underneath, which _dropped would take for a host
    # that answered (ADR 0006: one timeout per call, not one per login).
    if isinstance(exc, (socket.timeout, TimeoutError)) or isinstance(exc.__cause__, (socket.timeout, TimeoutError)):
        return True
    if isinstance(cause, ssl.SSLError) or _dropped(exc):
        return False  # the host accepted the connection: it answered
    return isinstance(cause, OSError)


def _dropped(exc: Exception) -> bool:
    """Whether the server accepted the connection and then closed it before the login was through.

    pg8000 reports that as "network error", with or without the reset underneath. Windows
    discards what the server sent before a reset, so the server's own refusal, usually of a
    password, may arrive this way instead of as an error message.
    """
    cause = exc.__cause__ if exc.__cause__ is not None else exc
    return (
        isinstance(cause, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError))
        or str(exc) == "network error"
    )


def split_hosts(hosts: str, ports: str) -> list[tuple[str, int]]:
    """Hosts paired with their ports the way libpq pairs PGHOST and PGPORT.

    Both are comma-separated lists; a single port goes with every host, otherwise there is one per
    host. An empty host means localhost. ValueError explains a port that is not a number or not a
    port (1 to 65535), or a count of ports that matches no host.
    """
    names = [name.strip() or "localhost" for name in hosts.split(",")]
    numbers = [number.strip() for number in ports.split(",")]
    if len(numbers) == 1:
        numbers = numbers * len(names)
    if len(numbers) != len(names):
        raise ValueError(t("db.ports_mismatch", value=ports, ports=len(numbers), hosts=len(names)))
    try:
        ports_of_hosts = [int(number) for number in numbers]
    except ValueError:
        raise ValueError(t("db.not_a_number", name="PGPORT", value=ports)) from None
    if any(not 1 <= port <= 65535 for port in ports_of_hosts):  # later pg8000 fails on it, and the hint blames PGHOST
        raise ValueError(t("db.port_range", name="PGPORT", value=ports))
    return list(zip(names, ports_of_hosts, strict=True))


def join_hosts(pairs: Sequence[tuple[str, Any]]) -> tuple[str, str]:
    """split_hosts the other way: the hosts as libpq takes them, one port when every host has the same, else each.

    The import and the export both write a section so: one rule for the list, next to the rule that reads it.
    """
    numbers = [str(number) for _, number in pairs]
    return ",".join(name for name, _ in pairs), numbers[0] if len(set(numbers)) == 1 else ",".join(numbers)


def _ssl_attempts(settings: Settings) -> list[Any]:
    """ssl_context values for pg8000, in the order to try them.

    pg8000 reads False as plain TCP, None as TLS when the server offers it
    (certificate not checked) and True as TLS required (certificate not checked).
    """
    if settings.sslmode == "disable":
        return [False]
    if settings.sslmode == "allow":
        return [False, True]
    if settings.sslmode == "prefer":
        return [None]
    if settings.sslmode == "require":
        return [True]
    context = ssl.create_default_context(cafile=settings.sslrootcert)
    if settings.sslmode == "verify-ca":
        context.check_hostname = False
    return [context]


def _error_fields(exc: Exception) -> dict[str, str]:
    # pg8000 passes the server's error message fields (C = SQLSTATE, M = text, H = hint) as a dict.
    return exc.args[0] if exc.args and isinstance(exc.args[0], dict) else {}


def _unencodable(exc: UnicodeEncodeError) -> NoReturn:
    """A statement the driver could not encode in UTF-8: one the server never saw whole."""
    raise QueryFailedError(t("db.unencodable_statement")) from exc


def _query_failed(exc: Exception) -> QueryFailedError:
    fields = _error_fields(exc)
    return QueryFailedError(_server_message(exc), code=fields.get("C"), server_message=fields.get("M"))


def _server_message(exc: Exception) -> str:
    fields = _error_fields(exc)
    if not fields:
        return str(exc)
    text = t("db.server_error", message=fields.get("M", "error"), code=fields.get("C", "?"))
    if fields.get("H"):
        text = t("db.server_hint", text=text, hint=fields["H"])
    return text


def _explain_connect_failure(exc: Exception, settings: Settings, endpoint: Endpoint) -> str:
    cause = exc.__cause__ if exc.__cause__ is not None else exc
    fields = _error_fields(exc)
    code = fields.get("C")
    detail = fields.get("M") or str(exc)
    where = endpoint.address
    if isinstance(cause, UnicodeError):
        return t("db.unencodable_setting", name=_unencodable_setting(cause, settings, endpoint))
    if isinstance(cause, (ConnectionRefusedError, FileNotFoundError)):
        return t("db.refused", where=where)
    if isinstance(cause, socket.gaierror):
        return t("db.unresolved", host=endpoint.host)
    if isinstance(cause, (socket.timeout, TimeoutError)):
        return t("db.timeout", where=where)
    if isinstance(cause, OSError) and cause.errno in _NO_ROUTE:
        return t("db.unreachable", where=where, error=cause.strerror or cause)
    if _dropped(exc):
        return t("db.dropped", where=where, user=settings.user, command=passwords.PASSWORD_COMMAND)
    if code == "28P01" or (not endpoint.password and "password" in detail.lower()):
        return _password_hint(settings, detail)
    if code == "3D000":
        return t("db.no_database", database=settings.database, where=where)
    if code == "28000":
        return t("db.login_refused", user=settings.user, detail=detail)
    if isinstance(cause, ssl.SSLError) or "SSL" in detail:
        return t("db.tls", where=where, detail=cause or detail)
    return t("db.cannot_connect", target=settings.describe(), detail=detail)


def _unencodable_setting(exc: UnicodeError, settings: Settings, endpoint: Endpoint) -> str:
    """The variable whose value no encoding can send to the server, by the text the codec refused.

    The user, the database and the password are encoded by the driver itself, which names what it refused. A host
    the DNS cannot take fails inside its codec, which names nothing: a bare UnicodeError is PGHOST, where the
    name of the host is the only text the connection has not encoded yet.
    """
    failed = getattr(exc, "object", None)
    if failed is None:
        return "PGHOST"
    # In this order: the database is the user's name unless PGDATABASE names another, and then it is PGUSER's.
    for name, value in (
        ("PGUSER", settings.user),
        ("PGDATABASE", settings.database),
        ("PGPASSWORD", endpoint.password),
        ("PGHOST", endpoint.host),
    ):
        if value == failed:
            return name
    return "PGUSER, PGDATABASE or PGPASSWORD"


def _password_hint(settings: Settings, detail: str) -> str:
    return t("db.password", user=settings.user, detail=detail, command=passwords.PASSWORD_COMMAND)


def _int_setting(env: Mapping[str, str], name: str, default: int) -> int:
    """A whole-number setting; ValueError names a wrong value, which leaves the database not configured."""
    if not env.get(name, "").strip():
        return default
    value = environment.whole(env, name)
    if value is None:
        raise ValueError(t("db.not_a_number", name=name, value=env[name]))
    return value
