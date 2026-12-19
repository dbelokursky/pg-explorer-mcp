"""The query log: one JSON line per tool call, in a file the user chooses.

Off unless PG_EXPLORER_MCP_QUERY_LOG names a file. A line says who asked what and how it
ended: time, OS user, process, role and database, the tool and its arguments (the
SQL text among them), the outcome with the refusal or error text, how many rows the
agent's own statement returned, and how long the call took. Rows themselves are
never written.

The file lives on the user's machine: it is a journal of what the agent did, not a
tamper-proof audit, which belongs on the database server (ADR 0005). Writing it never
breaks a tool call; status reports a file that cannot be written, and warns of one that
other users can read.
"""

from __future__ import annotations

import contextlib
import datetime
import errno
import getpass
import json
import logging
import math
import os
import platform
import stat
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .db import Counters, Settings
from .i18n import t

log = logging.getLogger(__name__)

# How a tool call ended.
OK = "ok"
REFUSED = "refused"  # the read-only check turned the SQL down
ERROR = "error"  # bad arguments, or PostgreSQL rejected the statement
UNAVAILABLE = "unavailable"  # the database could not be reached
FAILED = "failed"  # a bug in the server; its stderr log has the traceback
SKIPPED = "skipped"  # a stand that had not answered when a call over several stands was out of time (stand_tools.py)

# One write per line, always at the end of the file: several servers can share it, and
# opening it anew for every line lets logrotate move it away without a restart. A symlink in
# place of the file is refused, so a link planted in a shared folder cannot redirect the lines.
_OPEN_FLAGS = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
_FILE_MODE = 0o600  # SQL literals may carry personal data


class LogSource(Protocol):
    """Where the queries go: one Database, or the pool of a server with many stands."""

    @property
    def statements_run(self) -> int:
        """Statements the source has run, for the line the log writes."""
        ...

    @property
    def rows_read(self) -> int:
        """Rows they returned."""
        ...

    @property
    def settings(self) -> Settings | None:
        """Whose login the line names: None when no database answers."""
        ...

    def log_context(self) -> dict[str, str]:
        """What else the line names: the stand and schema on a server with many stands; nothing for one database."""
        ...


@dataclass(frozen=True)
class Mark:
    """Where a tool call started: the clock, the database's counters, and the call's own.

    The call's own counters (set by the tool's call, carried into every stand's thread) are what
    its line counts: the pool's running totals grow inside whatever call's window a late stand's
    thread lands in, and that call's line must not count rows it never saw.
    """

    started: float
    statements: int
    rows: int
    call: Counters | None = None


class QueryLog:
    """The journal of tool calls, one JSON line each, when a path names it."""

    def __init__(self, path: str | None, db: LogSource | None = None) -> None:
        self.path = path
        self.problem: str | None = None
        self._db = db
        self._target = path if path and Path(path).is_absolute() else None
        if path and self._target is None:
            self.problem = t("querylog.relative")
        self._os_user = _os_user()

    @classmethod
    def from_env(cls, env: Mapping[str, str], db: LogSource | None = None) -> QueryLog:
        """The log PG_EXPLORER_MCP_QUERY_LOG asks for, reading the path's ~ and such."""
        raw = env.get("PG_EXPLORER_MCP_QUERY_LOG", "").strip()
        return cls(str(Path(raw).expanduser()) if raw else None, db)

    def describe(self) -> str:
        """The status line about the log."""
        if self.path is None:
            return t("status.query_log_off")
        if self.problem:
            return t("status.query_log_problem", path=self.path, problem=self.problem)
        return t("status.query_log", path=self.path)

    def warnings(self) -> list[str]:
        """What status warns of about the log: that other users can read its file, looked at as the file is now.

        Only a new file is made readable by its owner alone (_FILE_MODE). One that existed before keeps its
        permissions and receives the lines all the same — SQL literals may be personal data (ADR 0005) — and
        status used to say nothing. The file is the user's: the server changes nothing on it, and the warning
        names the chmod. A file that is not there (none is written yet, or logrotate moved it away) has nothing
        to warn about; a link in its place is a problem already (describe). Windows has no mode bits, so there is
        no warning there; neither is a mode the system will not tell.
        """
        if self._target is None or sys.platform == "win32":
            return []
        with contextlib.suppress(OSError):
            mode = Path(self._target).lstat().st_mode
            if stat.S_ISREG(mode) and stat.S_IMODE(mode) & 0o077:
                return [t("querylog.readable_by_others", path=self.path)]
        return []

    def start(self) -> Mark:
        """The moment before a tool runs, to count its statements and rows after."""
        db = self._db
        return Mark(time.monotonic(), db.statements_run if db else 0, db.rows_read if db else 0, Counters())

    def write(self, mark: Mark, tool: str, arguments: Any, outcome: str, message: str | None = None) -> None:
        """One line: the tool, its arguments, how it ended. Never raises on a tool's behalf."""
        if self._target is None:
            return
        db = self._db
        settings = db.settings if db else None
        entry: dict[str, Any] = {
            "time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")[:-6] + "Z",
            "os_user": self._os_user,
            "pid": os.getpid(),
            "python": platform.python_version(),  # which Python the group runs: what a newer minimum would cost
            "role": settings.user if settings else None,
            "database": settings.database if settings else None,
            **(db.log_context() if db else {}),  # the stand and schema, on a server with many stands
            "tool": tool,
            "arguments": arguments,
            "outcome": outcome,
        }
        if message:
            entry["message"] = message
        if mark.call is not None and mark.call.statements:
            # This call's own reads, not the pool's window: a late stand's thread of the call before
            # lands in that window, and its rows are not this call's.
            entry["rows"] = mark.call.rows
        entry["duration_ms"] = round((time.monotonic() - mark.started) * 1000, 1)
        try:
            # A lone surrogate in an argument (one half of a pair, sent by a client that splits it) is no text
            # UTF-8 can carry: as its escape it stays in the line, which is still JSON.
            line = (
                json.dumps(_infinite_as_text(entry), ensure_ascii=False, default=str, allow_nan=False) + "\n"
            ).encode("utf-8", "backslashreplace")
            descriptor = os.open(self._target, _OPEN_FLAGS, _FILE_MODE)
            try:
                _write_whole(descriptor, line, self._target)
            finally:
                os.close(descriptor)
        except (OSError, TypeError, ValueError, RecursionError) as exc:
            # The file, or what was to go into it: an argument nested past where json's encoder goes. The log
            # is auxiliary; the call keeps its outcome, and status shows the reason.
            if self.problem != str(exc):
                log.warning("cannot write the query log %s: %s", self._target, exc)
            self.problem = str(exc)
        else:
            self.problem = None


def _infinite_as_text(value: Any) -> Any:
    """The value with the floats that are no numbers of JSON (inf, -inf, nan) as their text, all the way down.

    1e400 on the wire is a float that is infinite. Written as Infinity it made the line one no strict reader
    can load; "inf" is what the argument was.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {key: _infinite_as_text(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_infinite_as_text(item) for item in value]
    return value


def _write_whole(descriptor: int, data: bytes, where: str) -> None:
    """The whole of data to the file: in one write normally, the rest after a short one.

    os.write may write a part of what it was asked to and say so by the number it returns (it raised nothing
    on a RAM disk of 2 MB, having written 3 595 of 7 000 208 bytes). Unnoticed, the file kept half a line
    with the next one glued to it, and status said all was well. A write that puts out nothing at all is
    refused: nothing is left for the next line to be glued to.
    """
    view = memoryview(data)
    while view:
        written = os.write(descriptor, view)
        if written <= 0:
            raise OSError(errno.EIO, "nothing written of the line", where)
        view = view[written:]


def _os_user() -> str | None:
    try:
        return getpass.getuser()
    except (OSError, KeyError):  # no login name in the environment and no passwd entry either
        return None
