"""Many stands in one server entry: the registry of connections and the pool that opens them.

The registry uses the pg_service.conf format of libpq: one section per
connection, named stand.database.schema, with host, port, dbname and user (the
schema's name when omitted); passwords stay in the server's password store
(ADR 0012), and a password= line of a section is clear text that status warns
about. A database whose sections all share one login is read through it as a whole: that login
takes any schema, and the catalog, not the registry, says which schemas there
are. The server only reads the registry, and reads it leniently: a missing
file, an unreadable file or a broken section becomes a warning in status, never
a failure (ADR 0006).
"""

from __future__ import annotations

import difflib
import fnmatch
import re
import stat
import sys
import threading
import uuid
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import groupby
from pathlib import Path
from typing import Any

from . import environment, passwords
from .db import (
    DEFAULT_STATEMENT_TIMEOUT_MS,
    Counters,
    Database,
    OverdueError,
    Settings,
    overdue,
    split_hosts,
    worker,
)
from .i18n import plural, t
from .watched import WatchedFiles, folder_file, parse_service_file, user_home

DEFAULT_MAX_CONNECTIONS = 8
DEFAULT_SOCKET_TIMEOUT_S = 10  # a dropped VPN should not hold the agent for long
SCHEMAS_LISTED = 15  # schemas an error names before it says how many more there are
MAX_STANDS_PER_CALL = (
    100  # stands one call asks at once: the answer has a section per stand, and the budget holds about that
)
_WILDCARDS = "*?["  # what makes an item of stands a pattern rather than a name
# What a part of a stand.database.schema section may hold; the import and the registry agree on it.
SECTION_PART = re.compile(r"[A-Za-z0-9_$-]+")
_STAND_NUMBER = re.compile(r"(\D*)(\d*)(.*)")
_RANGE = "\u2013"  # an en dash between the first and the last stand of a run
_PASSWORD_LINE = re.compile(r"^\s*password\s*=", re.MULTILINE)
# install.py export writes this line above every section it puts into a service file: such a section
# is a copy of a stand for psql, not a stand of its own, and the next export may rewrite it. Sections
# that pg-mcp 0.7.0 exported carry the old line; they are ours too, and an export rewrites them (ADR 0007).
EXPORTED = "# pg-explorer-mcp export"
EXPORT_MARKS = (EXPORTED, "# pg-mcp export")
# The ids install.py export gives the connections it puts into the tools, one per section: a re-export
# updates a connection instead of adding another, and an import knows the connections it must not bring back.
EXPORT_NAMESPACE = uuid.UUID("6f0f7a4e-2b43-4d0b-8a5e-3d1f2a9c7e10")


class StandError(Exception):
    """The arguments do not name a stand or schema of the registry; the message says what does."""


@dataclass(frozen=True)
class Target:
    """One connection of the registry: a schema of a database on a stand."""

    stand: str
    database: str
    schema: str
    options: Mapping[str, str]
    source: str

    @property
    def name(self) -> str:
        """The registry's name of the connection: stand.database.schema."""
        return section_name(self.stand, self.database, self.schema)

    @property
    def label(self) -> str:
        """How answers name it: stand / database / schema."""
        return section_label(self.stand, self.database, self.schema)

    @property
    def address(self) -> str:
        """host:port of every host, shared by the logins of one server; a stand may list several hosts."""
        return ",".join(f"{host}:{port}" for host, port in self.endpoints())

    @property
    def login(self) -> str:
        """The role the server connects as: the section's user, else the schema's own name (ADR 0006)."""
        return self.options.get("user", self.schema)

    def endpoints(self) -> list[tuple[str, int]]:
        """The hosts with their ports, in the order the server tries them: host=h1,h2 with port=p or port=p1,p2."""
        return split_hosts(self.options["host"], self.options.get("port", "5432"))

    def for_schema(self, schema: str) -> Target:
        """The section's login reading another schema of its database, for a database read as a whole.

        The login stays fixed, the schema goes first on the search path, and the name changes with it:
        the pool keeps a connection per name, so each schema read this way has one of its own.
        """
        return replace(self, schema=schema, options={**self.options, "user": self.login})

    def env(self, base: Mapping[str, str]) -> dict[str, str]:
        """PG* variables for Database: the section's settings over what the server itself got."""
        # TLS settings and timeouts of the entry apply to every stand unless a section says otherwise;
        # the entry's own host, login and password never do.
        keep = (
            "PGPASSFILE",
            "APPDATA",
            "PGSSLMODE",
            "PGSSLROOTCERT",
            "PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS",
            "PG_EXPLORER_MCP_SOCKET_TIMEOUT_S",
        )
        env = {key: base[key] for key in keep if base.get(key)}
        env.setdefault("PG_EXPLORER_MCP_SOCKET_TIMEOUT_S", str(DEFAULT_SOCKET_TIMEOUT_S))
        env["PGHOST"] = self.options["host"]
        env["PGPORT"] = self.options.get("port", "5432")
        env["PGDATABASE"] = self.options.get("dbname", self.database)
        env["PGUSER"] = self.login
        env["PG_EXPLORER_MCP_SEARCH_PATH"] = self.schema
        optional = (
            ("sslmode", "PGSSLMODE"),
            ("sslrootcert", "PGSSLROOTCERT"),
            ("connect_timeout", "PG_EXPLORER_MCP_SOCKET_TIMEOUT_S"),
            # Not PGPASSWORD: a password written in the registry is clear text, and the store wins over it.
            ("password", passwords.REGISTRY_PASSWORD),
        )
        for option, variable in optional:
            if self.options.get(option):
                env[variable] = self.options[option]
        return env


def by_database(targets: Sequence[Target]) -> list[tuple[str, list[Target]]]:
    """The sections of a stand grouped by database, databases and schemas in name order."""
    ordered = sorted(targets, key=lambda target: (target.database, target.schema))
    return [(database, list(group)) for database, group in groupby(ordered, key=lambda target: target.database)]


def whole_database(sections: Sequence[Target]) -> Target | None:
    """The section whose login reads a database as a whole: the first, when the database's sections share one login.

    A database with a login per schema has a section per schema, each under its own login (ADR 0006).
    A database the registry holds one login for is read through that login as a whole: a connection
    imported from DBeaver is one section, named after its login, whatever schemas that login reads.
    For such a database the schema a call names need not be in the registry, and the catalog, read
    with the login's own privileges, says which schemas there are.
    """
    logins = {section.login for section in sections}
    return sections[0] if len(logins) == 1 else None


@dataclass
class Registry:
    """The connections the registry holds: what the tools may reach."""

    targets: list[Target] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    watched: WatchedFiles = field(default_factory=lambda: WatchedFiles([]))  # every file looked at, present or not
    patterns: list[str] = field(default_factory=list)  # the PG_EXPLORER_MCP_STANDS patterns the stands were chosen by

    @property
    def paths(self) -> list[Path]:
        """Every file looked at, present or not."""
        return self.watched.paths

    def changed(self) -> bool:
        """Whether any of the files looked at has changed since the registry was read."""
        return self.watched.changed()

    def reread(self) -> Registry:
        """The registry as its files read now, over the same files and the same patterns: a new one.

        Never raises: what is wrong with a file becomes a warning of the new registry, in the order
        the files are read. Pool.refresh() takes the new one when it has stands, and keeps this one
        otherwise. A registry made to be read starts with the files and the patterns alone.
        """
        fresh = Registry(watched=WatchedFiles(self.paths), patterns=list(self.patterns))
        seen: set[str] = set()
        for path, text in fresh.watched.texts(fresh.warnings, "stands.unreadable"):
            fresh.files.append(str(path))
            fresh.targets.extend(_file_targets(path, text, fresh.patterns, seen, fresh.warnings))
        if not fresh.targets:
            fresh.warnings.append(t("stands.none_found", files=", ".join(map(str, fresh.paths))))
        return fresh

    def stands(self) -> list[str]:
        """The stands of the registry, in the order status lists them."""
        return sorted({target.stand for target in self.targets}, key=_natural)

    def of_stand(self, stand: str) -> list[Target]:
        """The targets of one stand, as the registry read them."""
        return [target for target in self.targets if target.stand == stand]

    def stand(self, name: Any, argument: str = "stand") -> str:
        """The registry's stand that name means, or StandError with similar names; argument names the parameter."""
        if not isinstance(name, str) or not name.strip():
            raise StandError(t("stands.no_stand_argument", argument=argument, stands=summarize(self.stands())))
        wanted = name.strip().lower()
        if wanted in self.stands():
            return wanted
        similar = difflib.get_close_matches(wanted, self.stands(), n=5, cutoff=0.6)
        if similar:
            raise StandError(t("stands.unknown_similar", stand=name, similar=", ".join(similar)))
        raise StandError(t("stands.unknown", stand=name, stands=summarize(self.stands())))

    def matching(self, raw: Any) -> list[str]:
        """The stands of names separated by commas or fnmatch patterns ("dev1,dev2", "dev*"), in stands() order.

        Names fold to lower case, as in stand(). More than MAX_STANDS_PER_CALL stands is an error
        that shows what matched: a call asks them all at once, and its answer has a section per stand.
        """
        items = raw if isinstance(raw, list) else raw.split(",") if isinstance(raw, str) else []
        wanted = [item.strip().lower() for item in items if isinstance(item, str) and item.strip()]
        if not wanted:
            raise StandError(t("stands.bad_stands_argument", stands=summarize(self.stands())))
        chosen: set[str] = set()
        for item in wanted:
            if any(char in item for char in _WILDCARDS):
                found = [stand for stand in self.stands() if fnmatch.fnmatchcase(stand, item)]
                if not found:
                    raise StandError(t("stands.no_match", pattern=item, stands=summarize(self.stands())))
                chosen.update(found)
            else:
                chosen.add(self.stand(item))
        stands = [stand for stand in self.stands() if stand in chosen]
        if len(stands) > MAX_STANDS_PER_CALL:
            patterns = ", ".join(wanted)
            raise StandError(
                plural(
                    "stands.too_many",
                    len(stands),
                    patterns=patterns,
                    stands=summarize(stands),
                    limit=MAX_STANDS_PER_CALL,
                )
            )
        return stands

    def unknown_database(self, stand: str, database: str) -> StandError:
        """The error of a database this stand does not hold, naming the ones it does.

        The one reading of the rule: the login of a schema (target) and the database argument of the
        stands' tools (_databases in stand_tools) refuse the same way, whatever asks.
        """
        known = ", ".join(name for name, _ in by_database(self.of_stand(stand)))
        return StandError(t("stands.unknown_database", stand=stand, database=database, databases=known))

    def target(self, stand: str, schema: str | None, database: str | None = None) -> Target:
        """The connection for a schema of a stand; database only matters when the schema repeats.

        A schema the registry lacks is read through the login of a database that is read as a whole,
        when every database in question is one; with several of them, database says which. Both come
        as the tools read them (schema_of, database_of): a name, or None; a number is refused before.
        """
        if schema is None or not schema.strip():
            raise StandError(t("stands.no_schema_argument", stand=stand, schemas=self.schemas_hint(stand)))
        wanted = schema.strip().strip('"').lower()
        chosen = self.of_stand(stand)
        matches = [target for target in chosen if target.schema.lower() == wanted]
        if database is not None and database.strip():
            named = database.strip().lower()
            chosen = [target for target in chosen if target.database.lower() == named]
            if matches and not any(target in chosen for target in matches):
                databases = ", ".join(sorted(target.database for target in matches))
                raise StandError(
                    t("stands.schema_elsewhere", stand=stand, schema=schema, database=database, databases=databases)
                )
            if not chosen:
                raise self.unknown_database(stand, database)
            matches = [target for target in matches if target in chosen]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            databases = ", ".join(sorted(target.database for target in matches))
            raise StandError(t("stands.schema_in_databases", stand=stand, schema=schema, databases=databases))
        return self._through_one_login(stand, schema, wanted, chosen)

    def _through_one_login(self, stand: str, schema: str, wanted: str, chosen: Sequence[Target]) -> Target:
        """A schema the registry lacks: the login of the one database read as a whole, or what is wrong."""
        groups = by_database(chosen)
        whole = {database: whole_database(sections) for database, sections in groups}
        logins = [section for section in whole.values() if section is not None]
        if logins and len(logins) == len(whole):
            if len(logins) == 1:
                return logins[0].for_schema(wanted)
            databases = ", ".join(whole)
            raise StandError(t("stands.schema_in_whole_databases", stand=stand, schema=schema, databases=databases))
        known = sorted({target.schema for name, sections in groups if whole[name] is None for target in sections})
        similar = difflib.get_close_matches(wanted, known, n=5, cutoff=0.6)
        if similar:
            raise StandError(t("stands.unknown_schema_similar", stand=stand, schema=schema, similar=", ".join(similar)))
        raise StandError(t("stands.unknown_schema", stand=stand, schema=schema, schemas=self.schemas_hint(stand)))

    def schemas_hint(self, stand: str) -> str:
        """The schemas an error names for a stand: those with logins of their own, and the databases read as a whole."""
        groups = by_database(self.of_stand(stand))
        whole = {database: whole_database(sections) for database, sections in groups}
        known = sorted({target.schema for name, sections in groups if whole[name] is None for target in sections})
        as_whole = ", ".join(name for name, section in whole.items() if section is not None)
        if not known:
            return t("stands.any_schema", databases=as_whole) if as_whole else t("error.none")
        parts = [listed(known)]
        if as_whole:
            parts.append(t("stands.whole_databases", databases=as_whole))
        return "; ".join(parts)


def listed(names: Sequence[str], limit: int = SCHEMAS_LISTED) -> str:
    """Names for an error message: all of them, or the first ones and how many there are in all."""
    if len(names) <= limit:
        return ", ".join(names) or t("error.none")
    return t("stands.more_names", names=", ".join(names[:limit]), count=len(names))


def stands_enabled(env: Mapping[str, str]) -> list[str] | None:
    """The stand name patterns PG_EXPLORER_MCP_STANDS asks for, or None when stands are off."""
    raw = env.get("PG_EXPLORER_MCP_STANDS", "").strip()
    if not raw or raw.lower() in ("off", "no", "false", "0"):
        return None
    return [pattern.strip().lower() for pattern in raw.split(",") if pattern.strip()]


def registry_files(env: Mapping[str, str]) -> list[Path]:
    """The stands file the import writes, then the user's own pg_service.conf."""
    home = user_home(env)
    own = env.get("PG_EXPLORER_MCP_STANDS_FILE") or str(_own_registry(env))
    if env.get("PGSERVICEFILE"):
        service = env["PGSERVICEFILE"]
    elif sys.platform == "win32":
        service = str(home / "postgresql" / ".pg_service.conf")
    else:
        service = str(home / ".pg_service.conf")
    return [Path(own).expanduser(), Path(service).expanduser()]


def _own_registry(env: Mapping[str, str]) -> Path:
    """stands.conf in the folder of pg-explorer-mcp, or in that of pg-mcp 0.7.0 while only it has one."""
    new, old = (folder_file(env, "stands.conf", folder=name) for name in ("pg-explorer-mcp", "pg-mcp"))
    return old if old.exists() and not new.exists() else new


def load_registry(
    env: Mapping[str, str], files: Sequence[Path] | None = None, patterns: Sequence[str] | None = None
) -> Registry | None:
    """Read the stands; None when PG_EXPLORER_MCP_STANDS is off. Never raises: problems become warnings.

    The files are registry_files(env) unless a caller names them, and the patterns are what
    PG_EXPLORER_MCP_STANDS asks for unless a caller names them: the export and install.py read every
    stand whatever the switch says, and the tests read files of their own. The server's own registry
    re-reads itself (Registry.reread) once it exists.
    """
    wanted = stands_enabled(env) if patterns is None else list(patterns)
    if wanted is None:
        return None
    paths = list(registry_files(env) if files is None else files)
    return Registry(watched=WatchedFiles(paths), patterns=wanted).reread()


def _readable_by_others(path: Path) -> bool:
    if sys.platform == "win32":
        return False  # no mode bits to speak of; the file lives under the user's profile
    try:
        return bool(path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO))
    except OSError:
        return False


def exported_sections(text: str) -> set[str]:
    """The sections of a service file that install.py export wrote: the EXPORTED line is right above them."""
    found: set[str] = set()
    previous = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]") and previous.startswith(EXPORT_MARKS):
            found.add(line[1:-1].strip())
        previous = line
    return found


def export_uuid(name: str) -> str:
    """The id install.py export gives the connection of the section stand.database.schema in every tool."""
    return str(uuid.uuid5(EXPORT_NAMESPACE, name))


def section_name(stand: str, database: str, schema: str) -> str:
    """The registry's name of a connection, stand.database.schema: one rule for the registry and for the export."""
    return f"{stand}.{database}.{schema}"


def section_label(stand: str, database: str, schema: str) -> str:
    """How answers name a connection: stand / database / schema."""
    return f"{stand} / {database} / {schema}"


@dataclass
class Call:
    """One tool call over the pool: the login the query log names, and how the call ended on each of its stands.

    A thread that asks one stand of a call over several may finish after the call has answered (ADR 0006):
    what it meets then belongs to no call. The call is the one place that says so: a note that comes
    after the call answered is taken by none, and the next call begins with a call of its own.
    """

    login: Target | None = None
    outcomes: dict[str, str] = field(default_factory=dict)  # stand -> how a call over several stands ended there

    def note(self, stand: str, outcome: str) -> bool:
        """How the call ended on a stand; False when the call has answered already, and the note is for no call.

        By then the next call may have begun, and a stand it never asked would show up in its query log line.
        """
        if overdue():
            return False
        self.outcomes[stand] = outcome
        return True

    def answered(self, late: Sequence[str], outcome: str) -> None:
        """The call answered without these stands: they are noted so, and the login is no one's from now on."""
        self.outcomes.update(dict.fromkeys(late, outcome))
        self.login = None

    def log_context(self) -> dict[str, Any]:
        """What the query log writes for the call: each stand's outcome, or the stand and schema of its login."""
        if self.outcomes:
            return {"stands": dict(self.outcomes)}  # a call over several stands: how it ended on each
        if self.login is None:
            return {}
        return {"stand": self.login.stand, "schema": self.login.schema}


@dataclass
class Entry:
    """One connection of the pool and the threads that took it, until they are over it.

    Whether anyone still runs on the connection is the entry's one answer: a thread that ended
    without saying so (Pool.done) is over it too. A connection the pool puts away is closed at once
    when nobody runs on it, and otherwise when the last of them is over.
    """

    database: Database
    users: set[threading.Thread] = field(default_factory=set)  # the threads that took the connection

    def in_use(self) -> bool:
        """Whether a thread still runs on the connection; the ones that ended are let go here."""
        self.users = {user for user in self.users if user.is_alive()}
        return bool(self.users)


class Pool:
    """Opens the registry's connections on demand and keeps only the most recently used ones.

    A call over several stands asks them from threads, one per stand, so the pool is shared: its
    bookkeeping runs under one lock, by these rules.
    - A connection is made from the section as the registry holds it when the pool takes it, whoever
      asks — a thread whose call is over included: the registry as it was is never brought back. One
      made from a section that changed meanwhile is never installed either: it is closed, and the
      section is taken again.
    - Whoever takes a connection is its user (Entry): a stand's thread until it ends, the call's own
      thread until it takes another (it holds one at a time) or its call is over; both say so (done).
    - A connection is never closed under a live user. One whose section changed, or beyond the limit,
      is retired: closed at once when nobody uses it, and otherwise when the last user is over. One made
      and not kept — the section changed while it was made, or another thread's was installed first —
      is closed: it holds no socket yet, and the pool keeps one connection per name.
    - A stand that has not answered in time keeps its thread after the call has answered. The thread
      finishes its statement, and the next call that needs the session waits for it (Database), but it
      takes no new connection and changes nothing the call reports: the login, the outcomes and the
      rows in the query log belong to the call (Call), not to the pool; only the call's own thread
      names the login and trims.
    """

    def __init__(self, registry: Registry, env: Mapping[str, str], limit: int = DEFAULT_MAX_CONNECTIONS) -> None:
        self.registry = registry
        self._env = env
        self._limit = max(1, limit)
        self._open: OrderedDict[str, Entry] = OrderedDict()  # name -> its connection, the least recently used first
        # Put away (its section changed, or the pool is over its limit) while a thread still runs on it.
        self._held: list[Entry] = []
        self._lock = threading.RLock()
        self._counters = Counters()
        self.call = Call()  # the call in progress: what the query log names and what each stand answered
        self._named = {target.name: target for target in registry.targets}  # the sections as last read, by name
        # The server's password store (ADR 0012), as every Database of the pool will see it.
        self.passwords = passwords.current(env)
        self.passwords_off = passwords.is_off(env)

    def database(self, target: Target) -> Database:
        """The target's connection, opened on first use; the call's own thread makes it the login the log names.

        The section is taken as the registry holds it now, whoever asks: a thread of a call that is over
        still holds the registry as it was. One changed since its connection was made gets another
        connection, and the old one is put away (closed now, or when the threads on it are over).

        A connection is made outside the lock: making one reads the password store, which may be slow
        to answer (a keyring waiting to be unlocked). It delays its own stand alone, then, and neither
        the stands asked with it nor the end of their call. Two threads may so each make the connection
        of a stand: the pool keeps one, both take it, and the other is closed. The section is read again
        under the second lock: a thread that held it as it was takes the connection of the section as the
        registry holds it by then, as everyone does, and puts away nothing that was made from it. Nor is
        a connection made from a section that changed meanwhile installed under the name: it is closed,
        and the section is taken again, until the call this thread works for is over (OverdueError).
        """
        thread, stand_thread = threading.current_thread(), worker()
        while True:
            if overdue():
                raise OverdueError
            if not stand_thread:
                self.done()  # the call's own thread holds one connection at a time: off the one it took before
            with self._lock:
                held, env = self._section(target)
                entry = self._pooled(target.name, env)
            # Made here: the pool's once installed, closed otherwise.
            made = None if entry else Database(env, counters=self._counters)
            with self._lock:
                held, env = self._section(target)
                entry = self._pooled(target.name, env)
                if entry is None and made is not None and made.configured_with(env):
                    entry = self._open[target.name] = Entry(made)
                    made = None
                if made is not None:  # the section changed since it was made, or another thread's was installed first
                    made.close()
                if entry is None:
                    continue  # made (or taken) from the section as it was: the section is taken again
                entry.users.add(thread)  # its user until it is over (done), whoever it is
                if not stand_thread:  # the call's own thread, with a time budget (db_health) or without one
                    self.call.login = held
                    self.trim()
                return entry.database

    def _section(self, target: Target) -> tuple[Target, dict[str, str]]:
        """Under the lock: the section as the registry holds it now, by the target's name, and its PG* variables."""
        held = self._named.get(target.name, target)
        return held, held.env(self._env)

    def _pooled(self, name: str, env: Mapping[str, str]) -> Entry | None:
        """Under the lock: the section's connection, made the most recently used, when it was made from these variables.

        None when there is none, or when the section changed since it was made: that one is put away.
        The entry stays in the pool between the two locks of database(): its users go with it.
        """
        entry = self._open.get(name)
        if entry is None:
            return None
        if not entry.database.configured_with(env):
            del self._open[name]
            self._retire(entry)
            return None
        self._open.move_to_end(name)
        return entry

    def done(self) -> None:
        """The thread is over the connections it took: one put away that only it still served is closed now.

        The call's own thread says so when it takes another connection (it holds one at a time) and when
        its call is over (stand_tools._fresh); a stand's thread when it ends, whatever it met (_ask_stands).
        A thread that ends without saying so is let go by the entries it still uses (Entry.in_use).
        """
        thread = threading.current_thread()
        with self._lock:
            for entry in self._entries():
                entry.users.discard(thread)
            self._sweep()

    def _entries(self) -> list[Entry]:
        """Under the lock: every connection the pool still holds, the put away ones included."""
        return [*self._open.values(), *self._held]

    def _retire(self, entry: Entry) -> None:
        """Put away a connection: no longer the pool's; under the lock.

        Closed at once when no thread runs on it, and otherwise when the last of them is over.
        """
        if entry.in_use():
            self._held.append(entry)
        else:
            entry.database.close()

    def _sweep(self) -> None:
        """Close the connections put away whose threads are all over; under the lock."""
        kept: list[Entry] = []
        for entry in self._held:
            if entry.in_use():
                kept.append(entry)
            else:
                entry.database.close()
        self._held = kept

    def trim(self) -> None:
        """Retire the oldest connections beyond the limit; one a thread still uses is closed when it is over.

        During a call over many stands the pool holds a connection per stand; the end of the call
        retires the surplus. A stand that has not answered when the call is over keeps its connection
        until its thread ends, whoever has taken the connection since, so that nothing is closed
        under a running statement. The newest connections stay whatever the older ones do: the one
        database() is handing out is among them.
        """
        with self._lock:
            self._sweep()
            for name in list(self._open)[: -self._limit]:
                self._retire(self._open.pop(name))

    @property
    def limit(self) -> int:
        """How many connections the pool may keep open."""
        return self._limit

    def open_count(self) -> int:
        """How many connections are open now, held ones included."""
        return len(self._open) + len(self._held)

    def close(self) -> None:
        """Close every open connection; the pool is done."""
        with self._lock:
            for entry in self._entries():
                entry.database.close()
            self._open.clear()
            self._held.clear()

    def refresh(self) -> bool:
        """Re-read the registry when its files changed, so an import shows up without a restart.

        A change that leaves no stands readable keeps the stands read before, with a warning.
        """
        if not self.registry.changed():
            return False
        fresh = self.registry.reread()
        if fresh.targets:
            self.registry = fresh
            self._named = {target.name: target for target in fresh.targets}
            return True
        self.registry.watched = WatchedFiles(self.registry.paths)  # noted: no point re-reading until the next change
        kept = [*fresh.warnings, t("stands.reload_kept", files=", ".join(map(str, self.registry.paths)))]
        self.registry.warnings = kept
        return False

    # The query log reads these, as it does from a single Database.
    @property
    def statements_run(self) -> int:
        """Statements the pool's connections have run: for the query log."""
        return self._counters.statements

    @property
    def rows_read(self) -> int:
        """Rows they returned."""
        return self._counters.rows

    @property
    def settings(self) -> Settings | None:
        """The login in use: the query log names it."""
        with self._lock:  # the retiring and the trimming of a call's threads change _open under it
            entry = self._open.get(self.current.name) if self.current else None
            return entry.database.settings if entry else None

    @property
    def current(self) -> Target | None:
        """The call's login, for the query log and the tests; the call alone changes it."""
        return self.call.login

    @property
    def outcomes(self) -> dict[str, str]:
        """How the call ended on each of its stands, for the query log and the tests; the call alone writes it."""
        return self.call.outcomes

    def log_context(self) -> dict[str, Any]:
        """What the query log writes for a call: the stand, or each stand's outcome."""
        return self.call.log_context()

    def note(self, stand: str, outcome: str) -> None:
        """How a call over several stands ended on a stand, unless the call has answered without it."""
        with self._lock:
            self.call.note(stand, outcome)

    def answered(self, late: Sequence[str], outcome: str) -> None:
        """The call answered without these stands: noted so, by the call, under the pool's lock."""
        with self._lock:
            self.call.answered(late, outcome)

    def forget(self) -> None:
        """Forget the previous call, so that the query log describes this one only."""
        with self._lock:
            self.call = Call()

    def connect_timeout(self, target: Target) -> int:
        """Seconds a connection to the target may wait for an answer: the section's, else the entry's."""
        seconds = environment.whole(target.env(self._env), "PG_EXPLORER_MCP_SOCKET_TIMEOUT_S")
        return seconds if seconds is not None and seconds > 0 else DEFAULT_SOCKET_TIMEOUT_S

    def statement_timeout(self, target: Target) -> int:
        """Seconds a statement on the target may run before PostgreSQL stops it, rounded up.

        Zero is a statement without a limit, as the session reads it too — not the default.
        """
        found = environment.whole(target.env(self._env), "PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS")
        milliseconds = found if found is not None and found >= 0 else DEFAULT_STATEMENT_TIMEOUT_MS
        return -(-milliseconds // 1000)


def names_several(text: str) -> bool:
    """Whether a stand argument is a pattern or a list ("*", "dev7,dev12"): no stand is named so."""
    return any(char in text for char in (*_WILDCARDS, ","))


def summarize(stands: Sequence[str]) -> str:
    """Stand names with numbered runs folded into ranges, so fifty dev stands take one entry."""
    return ", ".join(stand_ranges(stands)) or t("error.none")


def stand_ranges(stands: Sequence[str]) -> list[str]:
    """The entries of summarize: a name, or a numbered run as one range."""
    groups: dict[str, list[int]] = {}
    others: list[str] = []
    for name in stands:
        prefix, digits, rest = _STAND_NUMBER.fullmatch(name).groups()  # type: ignore[union-attr]
        if digits and not rest:
            groups.setdefault(prefix, []).append(int(digits))
        else:
            others.append(name)
    parts = []
    for prefix, numbers in groups.items():
        numbers.sort()
        start = previous = numbers[0]
        for number in [*numbers[1:], None]:
            if number is not None and number == previous + 1:
                previous = number
                continue
            parts.append(f"{prefix}{start}" if start == previous else f"{prefix}{start}{_RANGE}{prefix}{previous}")
            if number is not None:
                start = previous = number
    return [*parts, *others]


def _file_targets(path: Path, text: str, patterns: Sequence[str], seen: set[str], warnings: list[str]) -> list[Target]:
    """The targets of one registry file: those the patterns choose and no earlier file brought, in the file's order.

    What is wrong with the file goes to warnings as it is met: a password in clear text (ADR 0012), a line
    that is neither a section nor a setting, and a section that does not make a stand connection. A copy
    the export wrote is not a stand: the stand itself is in another file, or was removed from it. seen
    holds the names the files before brought, and takes the names taken here.
    """
    if _PASSWORD_LINE.search(text):
        # A password written in the registry is clear text (ADR 0012); other users reading it is worse.
        if _readable_by_others(path):
            warnings.append(t("stands.readable_by_others", path=path))
        else:
            warnings.append(t("stands.password_in_registry", path=path, command=passwords.PASSWORD_COMMAND))
    sections, problems = parse_service_file(text)
    warnings.extend(t("stands.bad_line", path=path, problem=problem) for problem in problems)
    copies = exported_sections(text)
    found: list[Target] = []
    for name, options in sections.items():
        if name in copies:
            continue
        target = _target(name, options, str(path), warnings)
        if target is None or target.name in seen:
            continue
        if any(fnmatch.fnmatchcase(target.stand, pattern) for pattern in patterns):
            seen.add(target.name)
            found.append(target)
    return found


def _target(name: str, options: dict[str, str], source: str, warnings: list[str]) -> Target | None:
    parts = name.split(".")
    if len(parts) != 3 or not all(SECTION_PART.fullmatch(part) for part in parts):
        return None  # an ordinary psql service, not one of ours
    if not options.get("host"):
        warnings.append(t("stands.no_host", name=name, path=source))
        return None
    for option in ("port", "connect_timeout"):
        if option not in options:
            continue
        # port may list one port per host, as libpq takes it: host=h1,h2 with port=6544,6545
        numbers = options[option].split(",") if option == "port" else [options[option]]
        if not all(number.strip().isdecimal() for number in numbers):
            warnings.append(t("stands.bad_number", name=name, path=source, option=option, value=options[option]))
            return None
    try:
        split_hosts(options["host"], options.get("port", "5432"))
    except ValueError as exc:  # more ports than hosts, or fewer
        warnings.append(t("stands.bad_hosts", name=name, path=source, problem=exc))
        return None
    stand, database, schema = parts
    return Target(stand.lower(), database, schema, dict(options), source)


def _natural(name: str) -> tuple[str, int, str]:
    prefix, digits, rest = _STAND_NUMBER.fullmatch(name).groups()  # type: ignore[union-attr]
    return prefix, int(digits) if digits else -1, rest
