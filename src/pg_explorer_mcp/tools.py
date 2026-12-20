"""The tools the agent sees.

All of them only read, and their limits live here in code: a prompt can ask
the model to behave, only the server can make sure it does. Every answer passes
through the response budget (budget.py) on its way out, free SQL through the
read-only check (sqlguard.py), and the group profile decides which tools a
server offers at all.
"""

from __future__ import annotations

import json
import logging
import platform
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from . import __version__, diagram, health, i18n, passwords
from .budget import DEFAULT_BUDGET, VALUE_LIMIT, Keep, fit_to_budget, shorten
from .db import (
    MIB,
    ROWS_BYTES,
    Database,
    DatabaseUnavailableError,
    QueryFailedError,
    Rows,
    quote_ident,
    rows_of_call,
)
from .glossary import Glossary
from .i18n import current, number, plural, t
from .queries import SavedQueries
from .querylog import ERROR, FAILED, OK, REFUSED, UNAVAILABLE, Mark, QueryLog
from .sqlguard import ROW_SOURCES, SqlRejectedError, check_read_only
from .stands import StandError

log = logging.getLogger(__name__)

LIST_TABLES_LIMIT = 200
REFERENCED_BY_LIMIT = 50
SAMPLE_ROWS_DEFAULT = 10
SAMPLE_ROWS_LIMIT = 50
RUN_SELECT_LIMIT = 200
PLAN_LINES_LIMIT = 500
SEARCH_LIMIT = 100

# Tools per group profile, from structure only to free read-only SQL (ADR 0002).
PROFILES: dict[str, tuple[str, ...]] = {
    "schema": ("status", "list_tables", "search_schema", "describe_table", "schema_diagram"),
    "explore": (
        "status",
        "list_tables",
        "search_schema",
        "describe_table",
        "schema_diagram",
        "db_health",
        "sample_rows",
        "explain_query",
        "run_saved_query",
    ),
    "analyst": (
        "status",
        "list_tables",
        "search_schema",
        "describe_table",
        "schema_diagram",
        "db_health",
        "sample_rows",
        "explain_query",
        "run_select",
        "run_saved_query",
        "top_queries",
    ),
}
DEFAULT_PROFILE = "explore"
DEFAULT_NAME = "pg"  # the entry install.py writes; further databases are pg-<name>
STRICTEST_PROFILE = "schema"


class NothingLine(str):
    """The line an answer with nothing in it ends with, as search_schema and run_select write them.

    A call over several stands folds the stands that answered with nothing into one line; it tells
    them by what the line is, not by what it says: the wording may change, the fact may not. To
    everything else — the joining, the comparing, the wire — it is the line it carries.
    """


def _status_text(*, stands_note: bool = False) -> str:
    """The description of status, with the stands note when the entry offers stands."""
    return t("tool.status.description") + (" " + t("stands.status_note") if stands_note else "")


def _explain_text(*, analyze: bool = False) -> str:
    """The description of explain_query: ANALYZE is the analyst profile's alone."""
    return t("tool.explain_query.description_analyze" if analyze else "tool.explain_query.description")


# What each tool is called and says of itself, the same whichever entry offers it: the single database's
# or the stands' (ADR 0006: a tool keeps its name and its meaning). The numbers in a description are the
# limits the tools answer by.
TOOL_TEXTS: dict[str, tuple[str, Callable[..., str]]] = {
    "status": ("tool.status.title", _status_text),
    "list_schemas": ("tool.list_schemas.title", lambda: t("tool.list_schemas.description")),
    "list_tables": ("tool.list_tables.title", lambda: t("tool.list_tables.description", limit=LIST_TABLES_LIMIT)),
    "search_schema": ("tool.search_schema.title", lambda: t("tool.search_schema.description", limit=SEARCH_LIMIT)),
    "describe_table": ("tool.describe_table.title", lambda: t("tool.describe_table.description")),
    "compare_schema": ("tool.compare_schema.title", lambda: t("tool.compare_schema.description")),
    "schema_diagram": ("tool.schema_diagram.title", lambda: t("tool.schema_diagram.description")),
    "db_health": ("tool.db_health.title", lambda: t("tool.db_health.description")),
    "sample_rows": (
        "tool.sample_rows.title",
        lambda: t("tool.sample_rows.description", default=SAMPLE_ROWS_DEFAULT, limit=SAMPLE_ROWS_LIMIT),
    ),
    "explain_query": ("tool.explain_query.title", _explain_text),
    "run_select": ("tool.run_select.title", lambda: t("tool.run_select.description", limit=RUN_SELECT_LIMIT)),
    "run_saved_query": (
        "tool.run_saved_query.title",
        lambda: t("tool.run_saved_query.description", limit=RUN_SELECT_LIMIT),
    ),
    "top_queries": ("tool.top_queries.title", lambda: t("tool.top_queries.description", limit=TOP_QUERIES_LIMIT)),
}


def tool_text(name: str, **options: Any) -> dict[str, Any]:
    """The title and the description of a tool, in the current language; the options go to its description.

    A dict, to be unpacked into Tool(): what a tool is called is one fact, written once for both modes.
    """
    title, describe = TOOL_TEXTS[name]
    return {"title": t(title), "description": describe(**options)}


def offered_tools(names: Sequence[str], saved: SavedQueries | None, *, top_queries: bool = False) -> tuple[str, ...]:
    """The tools status names: a profile's conditional tool counts only when it is configured."""
    return tuple(
        name
        for name in names
        if (name != "run_saved_query" or (saved is not None and bool(saved.queries)))
        and (name != "top_queries" or top_queries)
    )


def make_server(
    install_dir: str,
    names: Sequence[str],
    *,
    budget: int,
    profile: str,
    warnings: Sequence[str],
    query_log: QueryLog,
    name: str = DEFAULT_NAME,
    glossary: Glossary | None = None,
    saved: SavedQueries | None = None,
    top_queries_offered: bool = False,
) -> Server:
    """The Server both entry points build the same way: one place for a field it gains tomorrow.

    Each builder (build_tools, build_stand_tools) makes one from its keyword arguments, and status,
    stand_status and the builders of their lines take it where the eight facts used to travel
    through every signature. offered are the tools status names, as the builder offered them.
    """
    return Server(
        install_dir,
        offered=offered_tools(names, saved, top_queries=top_queries_offered),
        name=name,
        budget=budget,
        profile=profile,
        warnings=warnings,
        query_log=query_log,
        glossary=glossary,
        saved=saved,
    )


@dataclass(frozen=True)
class Server:
    """What status says of the server itself, whichever database is asked about: the facts of one entry in one object.

    Each builder (build_tools, build_stand_tools) makes one from its keyword arguments, and status, stand_status
    and the builders of their lines (status_frame, status_head, status_tail) take it where the eight facts used to
    travel through every signature. offered are the tools status names, as the builder offered them.
    """

    install_dir: str
    offered: Sequence[str] = ()
    name: str = DEFAULT_NAME
    budget: int = DEFAULT_BUDGET
    profile: str = DEFAULT_PROFILE
    warnings: Sequence[str] = ()
    query_log: QueryLog = field(default_factory=lambda: QueryLog(None))
    glossary: Glossary | None = None
    saved: SavedQueries | None = None

    def catalog_warnings(self) -> list[str]:
        """The glossary's and the saved queries' warnings, of their files as they are now.

        Both are re-read when they changed, as the tools do before they use them: a warning raised by an
        edit reaches status without a restart.
        """
        for kept in (self.glossary, self.saved):
            if kept is not None:
                kept.refresh()
        return [
            *(self.glossary.warnings if self.glossary is not None else []),
            *(self.saved.warnings if self.saved is not None else []),
        ]


def argument(key: str, *, type: str = "string", **text: Any) -> dict[str, Any]:
    """A tool's argument: a string, described by the text argument.<key> with its placeholders filled from text.

    type makes it another kind, as the boolean analyze of explain_query.

    The name of the argument is the last word of the key: argument("table") says argument.table.
    """
    return {"type": type, "description": t(f"argument.{key}", **text)}


def saved_query_tool(
    saved: SavedQueries | None,
    properties: dict[str, Any],
    handle: Callable[[SavedQueries], Callable[[dict[str, Any]], Answer]],
    *,
    required: tuple[str, ...],
) -> list[Tool]:
    """run_saved_query when the group saved queries, nothing when it did not: a conditional tool is offered only then.

    handle gets the queries the tool may call, which are there by now; the tool is built in one place for both modes.
    """
    if saved is None or not saved.queries:
        return []
    return [
        Tool(
            name="run_saved_query",
            **tool_text("run_saved_query"),
            properties=properties,
            required=required,
            handler=handle(saved),
        )
    ]


def top_queries_tool(
    *,
    offered: bool,
    properties: dict[str, Any],
    handle: Callable[[dict[str, Any]], Answer],
) -> list[Tool]:
    """top_queries when the environment asked for it, nothing when it did not (ADR 0014).

    The view's query texts are other sessions' work, so the tool is the profile's and the flag's
    both: an analyst entry with PG_EXPLORER_MCP_TOP_QUERIES set.
    """
    if not offered:
        return []
    return [
        Tool(
            name="top_queries",
            **tool_text("top_queries"),
            properties=properties,
            handler=handle,
        )
    ]


TOP_QUERIES_LIMIT = 20
QUERY_TEXT_LIMIT = 120  # a normalized query's text: enough to know it, not to drown the answer


def top_queries(db: Database, limit: Any = None) -> list[str]:
    """The database's heaviest queries by total time, from pg_stat_statements (ADR 0014).

    The texts are normalized — no literals — and still other sessions' work: the tool answers only
    where the flag asked for it and the role can read the view. A database without the extension,
    or a role without the grant, is answered with what to do, not with a SQLSTATE.
    """
    count = _whole_number(limit, "limit", TOP_QUERIES_LIMIT, 1, TOP_QUERIES_LIMIT)
    try:
        rows = db.query(
            "SELECT query, calls, total_exec_time, mean_exec_time, rows "
            "FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT :limit",
            limit=count,
        )
    except QueryFailedError as exc:
        if exc.code == "42P01":
            raise ToolError(t("top.not_installed")) from exc
        if exc.code == "42501":
            raise ToolError(t("top.no_grant")) from exc
        raise
    lines = [t("top.intro", limit=count)]
    for text, calls, total, mean, returned in rows:
        lines.append(
            t(
                "top.line",
                calls=f"{calls:,}",
                total=f"{float(total):,.1f}",
                mean=f"{float(mean):,.2f}",
                rows=f"{returned:,}",
                query=shorten(str(text).strip(), QUERY_TEXT_LIMIT).replace("\n", " "),
            )
        )
    return lines


def finish(tools: list[Tool], names: Sequence[str], *, budget: int, query_log: QueryLog, **extra: Any) -> list[Tool]:
    """The tools the profile names, in the order they were built, each with the budget, the query log and the rest."""
    present = [tool for tool in tools if tool.name in names]
    return [replace(tool, budget=budget, query_log=query_log, **extra) for tool in present]


def schema_of(value: Any, text: str | Callable[[], str] = "error.schema") -> str | None:
    """The schema argument as every tool takes it: None when left out, else the name without spaces or quotes.

    Anything else, a number or a list, is refused with the text, which says what omitting the argument does;
    a callable text is called only then, for a message that costs a query.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ToolError(t(text) if isinstance(text, str) else text())
    return value.strip().strip('"') or None


def database_of(value: Any) -> str | None:
    """The database argument as the registry takes it: None when left out, else the name without spaces.

    Not a string is refused, as a schema that is not one is (schema_of).
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ToolError(t("error.database"))
    return value.strip() or None


def limit_property(limit: int = SAMPLE_ROWS_LIMIT, default: int = SAMPLE_ROWS_DEFAULT) -> dict[str, Any]:
    """A limit argument, from one row to the most the tool shows; sample_rows' unless told its own."""
    return {
        "type": "integer",
        "minimum": 1,
        "maximum": limit,
        "description": t("argument.limit", limit=limit, default=default),
    }


# MCP tool annotations: clients may run read-only tools without asking the user. destructiveHint and
# idempotentHint mean something only when readOnlyHint is false, so they are left out; the title goes
# here rather than beside the name, where clients of protocol 2025-06-18 look first and older ones never
# look: clients of every version fall back to this one.
READ_ONLY_HINTS = {"readOnlyHint": True, "openWorldHint": False}

# The SQLSTATE of a table PostgreSQL could not find, and its name in the message in any language:
# 'relation "orders" does not exist', 'отношение "orders" не существует', 'Relation »orders« ...'.
UNDEFINED_TABLE = "42P01"
UNDEFINED_COLUMN = "42703"
# The relations a statement reads: the name after FROM or JOIN, its schema and quotes as written.
_READ_RELATION = re.compile(
    r'\b(?:from|join)\s+("[^"]+"|[^\s,;()".]+)(?:\s*\.\s*("[^"]+"|[^\s,;()".]+))?', re.IGNORECASE
)
TABLES_LISTED = 5  # the tables of a statement whose columns a column error lists
COLUMNS_LISTED = 40
_QUOTED_NAME = re.compile(r'["«»„“]\s*([^"«»„“”]+?)\s*["«»“”]')

# pg_class.relkind values the tools show; each is named by the text kind.<relkind>.
RELATION_KINDS = ("r", "p", "v", "m", "f")


def _readable_relations(readable_by: str) -> str:
    """The catalog scan the listing queries share, narrowed to the relations `readable_by` admits."""
    return f"""
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
  AND n.nspname <> 'information_schema'
  AND n.nspname NOT LIKE 'pg\\_%'
  AND {readable_by}
"""


# What the role reads: a relation it may select from, in a schema it may enter. The privilege on the table
# is worth nothing without the one on its schema: the query for the table ends with 42501.
READABLE = "has_table_privilege(c.oid, 'SELECT') AND has_schema_privilege(n.oid, 'USAGE')"
_READABLE_RELATIONS = _readable_relations(READABLE)

# Estimated rows. PostgreSQL 14+ keeps -1 until a table is first analyzed; before 14 such a
# table shows 0 rows in 0 pages, exactly like an empty one, so that case becomes NULL.
_ESTIMATE = (
    "CASE WHEN c.reltuples = 0 AND c.relpages = 0 AND current_setting('server_version_num')::int < 140000"
    " THEN NULL ELSE c.reltuples::bigint END"
)

LIST_TABLES_SQL = (
    f"SELECT n.nspname, c.relname, c.relkind, {_ESTIMATE}, obj_description(c.oid, 'pg_class')"
    + _READABLE_RELATIONS
    + "  AND (CAST(:schema AS text) IS NULL OR n.nspname = CAST(:schema AS text))\n"
    + 'ORDER BY n.nspname COLLATE "C", c.relname COLLATE "C"\nLIMIT :limit'
)

ALL_SCHEMAS_SQL = "SELECT DISTINCT n.nspname" + _READABLE_RELATIONS + "ORDER BY 1"
SCHEMAS_SQL = ALL_SCHEMAS_SQL + "\nLIMIT 50"

# Whether this one schema is readable, whatever the database holds beside it: the list above is cut at
# fifty, and a schema past the cut is as readable as one before it, not closed to the role.
SCHEMA_READABLE_SQL = "SELECT 1" + _READABLE_RELATIONS + "  AND n.nspname = CAST(:schema AS text)\nLIMIT 1"

# Whether a schema holds a table or view at all, readable or not. One that holds none was guessed,
# "public" most often; one whose tables the role cannot read was not, and it is refused as before.
SCHEMA_HOLDS_RELATIONS_SQL = """
SELECT 1
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = CAST(:schema AS text) AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
LIMIT 1
"""

# A relation as the statement found it: to_regclass reads the name with its schema and quotes, or on
# the search path of the session, as the statement did. Only one the role reads, as everywhere else:
# PostgreSQL reports a missing column before it checks the privilege to read the table.
RELATION_BY_NAME_SQL = (
    """
SELECT c.oid, n.nspname, c.relname
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE c.oid = to_regclass(CAST(:name AS text))
  AND """
    + READABLE
    + "\n"
)

# Schemas with tables the role may select from and may not enter: with USAGE on the schema they become readable.
SEALED_SCHEMAS_SQL = (
    "SELECT DISTINCT n.nspname"
    + _readable_relations("has_table_privilege(c.oid, 'SELECT') AND NOT has_schema_privilege(n.oid, 'USAGE')")
    + "ORDER BY 1 LIMIT 10"
)

# A relation that is there and may be selected from, in a schema the role may not enter: named, it is not
# "not found" but exactly this, so that a model asks for the privilege instead of looking for another name.
SEALED_SCHEMA_SQL = """
SELECT 1
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE c.relname = CAST(:name AS text)
  AND n.nspname = CAST(:schema AS text)
  AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
  AND has_table_privilege(c.oid, 'SELECT')
  AND NOT has_schema_privilege(n.oid, 'USAGE')
LIMIT 1
"""

FIND_RELATION_SQL = (
    f"SELECT c.oid, n.nspname, c.relname, c.relkind, {_ESTIMATE}, obj_description(c.oid, 'pg_class')"
    + _READABLE_RELATIONS
    + "  AND c.relname = :name\n"
    + "  AND (CAST(:schema AS text) IS NULL OR n.nspname = CAST(:schema AS text))\n"
    + 'ORDER BY n.nspname COLLATE "C"'
)

# Names are ordered with COLLATE "C" so answers do not depend on the server's locale.
SIMILAR_RELATIONS_SQL = (
    "SELECT n.nspname || '.' || c.relname"
    + _READABLE_RELATIONS
    + "  AND c.relname ILIKE '%' || :fragment || '%'\n"
    + 'ORDER BY n.nspname COLLATE "C", c.relname COLLATE "C"\nLIMIT 10'
)

# Tables and views whose name or comment matches, then columns whose name or comment matches;
# a table's own line comes before its columns. A UNION may only be ordered by its output columns,
# so the collation is applied outside it.
_SEARCH_MATCHES = """
SELECT nspname, relname, relkind, estimate, comment, column_name, data_type, not_null, column_comment
FROM (
    SELECT r.nspname, r.relname, r.relkind, r.estimate, r.comment, NULL::name AS column_name,
           NULL::text AS data_type, NULL::boolean AS not_null, NULL::text AS column_comment, 0 AS position
    FROM readable r
    WHERE r.relname ILIKE ANY (CAST(:patterns AS text[])) OR r.comment ILIKE ANY (CAST(:patterns AS text[]))
    UNION ALL
    SELECT r.nspname, r.relname, r.relkind, NULL::bigint, NULL::text, a.attname,
           format_type(a.atttypid, a.atttypmod), a.attnotnull, col_description(a.attrelid, a.attnum), a.attnum
    FROM readable r
    JOIN pg_catalog.pg_attribute a ON a.attrelid = r.oid AND a.attnum > 0 AND NOT a.attisdropped
    WHERE a.attname ILIKE ANY (CAST(:patterns AS text[]))
       OR col_description(a.attrelid, a.attnum) ILIKE ANY (CAST(:patterns AS text[]))
) AS found
ORDER BY nspname COLLATE "C", relname COLLATE "C", position
LIMIT :limit
"""

SEARCH_SQL = (
    "WITH readable AS (\nSELECT c.oid, n.nspname, c.relname, c.relkind, "
    + _ESTIMATE
    + " AS estimate, obj_description(c.oid, 'pg_class') AS comment"
    + _READABLE_RELATIONS
    + "  AND (CAST(:schema AS text) IS NULL OR n.nspname = CAST(:schema AS text))\n)"
    + _SEARCH_MATCHES
)

# On a stand the catalog is read through any login of the database, so instead of that
# login's privileges the queries keep to the schemas the registry has logins for. A database
# one login reads as a whole is read with the queries above instead: its privileges decide.
_REGISTRY_RELATIONS = _readable_relations("n.nspname = ANY (CAST(:schemas AS text[]))")
LIST_TABLES_IN_SCHEMAS_SQL = LIST_TABLES_SQL.replace(_READABLE_RELATIONS, _REGISTRY_RELATIONS)
FIND_RELATION_IN_SCHEMAS_SQL = FIND_RELATION_SQL.replace(_READABLE_RELATIONS, _REGISTRY_RELATIONS)
SEARCH_IN_SCHEMAS_SQL = SEARCH_SQL.replace(_READABLE_RELATIONS, _REGISTRY_RELATIONS)

COLUMNS_SQL = """
SELECT a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
       pg_get_expr(d.adbin, d.adrelid), col_description(a.attrelid, a.attnum),
       a.attidentity, a.attgenerated
FROM pg_catalog.pg_attribute a
LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
WHERE a.attrelid = CAST(:oid AS oid) AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY a.attnum
"""

# NOT NULL constraints (contype 'n', PostgreSQL 18+) are left out: the column list shows them.
CONSTRAINTS_SQL = """
SELECT con.conname, pg_get_constraintdef(con.oid, true)
FROM pg_catalog.pg_constraint con
WHERE con.conrelid = CAST(:oid AS oid) AND con.contype IN ('p', 'u', 'f', 'c', 'x')
ORDER BY CASE con.contype WHEN 'p' THEN 0 WHEN 'u' THEN 1 WHEN 'f' THEN 2 ELSE 3 END, con.conname
"""

REFERENCED_BY_SQL = """
SELECT con.conrelid::regclass::text, pg_get_constraintdef(con.oid, true)
FROM pg_catalog.pg_constraint con
JOIN pg_catalog.pg_class c ON c.oid = con.conrelid
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE con.confrelid = CAST(:oid AS oid) AND con.contype = 'f'
  AND has_table_privilege(con.conrelid, 'SELECT') AND has_schema_privilege(n.oid, 'USAGE')
ORDER BY con.conrelid::regclass::text COLLATE "C", con.conname COLLATE "C"
LIMIT :limit
"""

INDEXES_SQL = """
SELECT pg_get_indexdef(ix.indexrelid)
FROM pg_catalog.pg_index ix
JOIN pg_catalog.pg_class i ON i.oid = ix.indexrelid
WHERE ix.indrelid = CAST(:oid AS oid)
ORDER BY i.relname COLLATE "C"
"""

Answer = str | list[str]


class ToolError(Exception):
    """A failure the model should read and act on; sent back as an isError result."""


@dataclass(frozen=True)
class Tool:
    """One tool the agent sees: its name, its schema and the handler that answers."""

    name: str
    title: str
    description: str
    properties: dict[str, Any]
    handler: Callable[[dict[str, Any]], Answer]
    required: tuple[str, ...] = ()
    budget: int = DEFAULT_BUDGET
    query_log: QueryLog | None = None
    # A better answer than "Missing argument(s)" for the arguments and what is missing, or None.
    missing_hint: Callable[[dict[str, Any], list[str]], str | None] | None = None

    def describe(self) -> dict[str, Any]:
        """The tool as tools/list tells it: name, description, input schema, hints."""
        schema: dict[str, Any] = {"type": "object", "properties": self.properties, "additionalProperties": False}
        if self.required:
            schema["required"] = list(self.required)
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": schema,
            "annotations": {"title": self.title, **READ_ONLY_HINTS},
        }

    def call(self, arguments: Any) -> str:
        """Run the tool; bad arguments, refused SQL and database failures become ToolError.

        Every call goes into the query log, however it ends.
        """
        mark = self.query_log.start() if self.query_log else None
        try:
            with rows_of_call(mark.call if mark is not None else None):
                # The reads inside count as this call's own — the mark's line says them, not the
                # pool's window — in the main thread and in every stand's thread alike.
                lines = self._run(arguments)
        except SqlRejectedError as exc:
            self._log(mark, arguments, REFUSED, str(exc))
            raise ToolError(str(exc)) from exc
        except DatabaseUnavailableError as exc:
            self._log(mark, arguments, UNAVAILABLE, str(exc))
            raise ToolError(str(exc)) from exc
        except (QueryFailedError, StandError) as exc:
            self._log(mark, arguments, ERROR, str(exc))
            raise ToolError(str(exc)) from exc
        except ToolError as exc:
            self._log(mark, arguments, ERROR, str(exc))
            raise
        except Exception as exc:
            self._log(mark, arguments, FAILED, f"{type(exc).__name__}: {exc}")
            raise
        self._log(mark, arguments, OK, None)
        return "\n".join(fit_to_budget(lines, self.budget))

    def _run(self, arguments: Any) -> list[str]:
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ToolError(t("error.arguments"))
        unknown = sorted(set(arguments) - set(self.properties))
        if unknown:
            allowed = ", ".join(sorted(self.properties)) or t("error.none")
            raise ToolError(t("error.unknown_arguments", unknown=", ".join(unknown), allowed=allowed))
        # Models often send "" for an argument they mean to leave out; take it as left out.
        arguments = {
            name: value
            for name, value in arguments.items()
            if name in self.required or not (isinstance(value, str) and not value.strip())
        }
        missing = [name for name in self.required if arguments.get(name) in (None, "")]
        if missing:
            hint = self.missing_hint(arguments, missing) if self.missing_hint else None
            raise ToolError(hint or t("error.missing_arguments", missing=", ".join(missing)))
        answer = self.handler(arguments)
        return answer.splitlines() if isinstance(answer, str) else answer

    def _log(self, mark: Mark | None, arguments: Any, outcome: str, message: str | None) -> None:
        """One line in the query log; a failure of the log's own never substitutes the tool's outcome (ADR 0005)."""
        if self.query_log is None or mark is None:
            return
        try:
            self.query_log.write(mark, self.name, arguments, outcome, message)
        except Exception as exc:  # a bug in the log: the call keeps the answer it earned, and status says so
            log.exception("cannot write the query log for %s", self.name)
            self.query_log.problem = f"{type(exc).__name__}: {exc}"


def profile_from_env(env: Mapping[str, str]) -> tuple[str, str | None]:
    """The profile PG_EXPLORER_MCP_PROFILE names, and a warning when the value is unusable."""
    raw = env.get("PG_EXPLORER_MCP_PROFILE") or DEFAULT_PROFILE
    if raw.strip().lower() in PROFILES:
        return raw.strip().lower(), None
    return STRICTEST_PROFILE, t("warning.profile", value=raw, choices=", ".join(PROFILES), fallback=STRICTEST_PROFILE)


def build_tools(
    db: Database,
    install_dir: str,
    *,
    budget: int = DEFAULT_BUDGET,
    profile: str = DEFAULT_PROFILE,
    warnings: Sequence[str] = (),
    query_log: QueryLog | None = None,
    name: str = DEFAULT_NAME,
    glossary: Glossary | None = None,
    saved: SavedQueries | None = None,
    top_queries_offered: bool = False,
) -> list[Tool]:
    """The tools of this profile, described in the current language, all writing to one query log."""
    query_log = query_log or QueryLog(None)
    names = PROFILES[profile]
    server = make_server(
        install_dir,
        names,
        budget=budget,
        profile=profile,
        warnings=warnings,
        query_log=query_log,
        name=name,
        glossary=glossary,
        saved=saved,
        top_queries_offered=top_queries_offered,
    )
    analyze = profile == "analyst"
    table = argument("table")
    schema = argument("schema")
    query = argument("query")
    explain_properties: dict[str, Any] = {"query": query}
    if analyze:
        explain_properties["analyze"] = argument("analyze", type="boolean")
    tools = [
        Tool(
            name="status",
            **tool_text("status"),
            properties={},
            handler=lambda _args: status(db, server),
        ),
        Tool(
            name="list_tables",
            **tool_text("list_tables"),
            properties={"schema": {"type": "string", "description": t("tool.list_tables.schema")}},
            handler=lambda args: list_tables(db, args.get("schema"), glossary=glossary),
        ),
        Tool(
            name="search_schema",
            **tool_text("search_schema"),
            properties={"text": argument("text"), "schema": schema},
            required=("text",),
            handler=lambda args: search_schema(db, args.get("text"), args.get("schema"), glossary=glossary),
        ),
        Tool(
            name="describe_table",
            **tool_text("describe_table"),
            properties={"table": table, "schema": schema},
            required=("table",),
            handler=lambda args: describe_table(db, args.get("table"), args.get("schema"), glossary=glossary),
        ),
        Tool(
            name="schema_diagram",
            **tool_text("schema_diagram"),
            properties={
                "schema": argument("schema_diagram"),
                **diagram_properties(),
            },
            handler=lambda args: schema_diagram(
                db, args.get("schema"), args.get("table"), args.get("depth"), args.get("columns"), budget=budget
            ),
        ),
        Tool(
            name="db_health",
            **tool_text("db_health"),
            properties={"schema": schema},
            handler=lambda args: db_health(db, args.get("schema")),
        ),
        Tool(
            name="sample_rows",
            **tool_text("sample_rows"),
            properties={
                "table": table,
                "schema": schema,
                "columns": argument("columns"),
                "limit": limit_property(),
            },
            required=("table",),
            handler=lambda args: sample_rows(
                db, args.get("table"), args.get("schema"), args.get("columns"), args.get("limit")
            ),
        ),
        Tool(
            name="explain_query",
            **tool_text("explain_query", analyze=analyze),
            properties=explain_properties,
            required=("query",),
            handler=lambda args: explain_query(db, args.get("query"), args.get("analyze") if analyze else None),
        ),
        Tool(
            name="run_select",
            **tool_text("run_select"),
            properties={"query": query},
            required=("query",),
            handler=lambda args: run_select(db, args.get("query")),
        ),
        *top_queries_tool(
            offered=top_queries_offered,
            properties={"limit": limit_property(TOP_QUERIES_LIMIT)},
            handle=lambda args: top_queries(db, args.get("limit")),
        ),
        *saved_query_tool(
            saved,
            {"name": argument("saved_query")},
            lambda queries: lambda args: run_saved_query(db, queries, args.get("name")),
            required=("name",),
        ),
    ]
    return finish(tools, names, budget=budget, query_log=query_log)


def store_lines(store: passwords.Passwords | None, *, off: bool) -> tuple[list[str], list[str]]:
    """What status says about the password store (ADR 0012): a line, and a warning when it is unreadable."""
    if store is None:
        said = "status.password_store_off" if off else "status.password_store_none"
        return [t(said, variable=passwords.STORE_VARIABLE)], []
    problem = store.problem()
    warned = [t("passwords.store_unreadable", error=problem)] if problem else []
    return [t("status.password_store", store=store.label)], warned


def password_lines(db: Database, *, with_store: bool = True) -> tuple[list[str], list[str]]:
    """What status says about passwords (ADR 0012): lines for among the others, and warnings for among the warnings.

    Where the password of these settings comes from, or that there is none; a password that comes from the
    libpq password file is clear text, and is warned about. Without the store, for a check of one stand:
    the status above it has named the store already.
    """
    about, warned = store_lines(db.passwords, off=db.passwords_off) if with_store else ([], [])
    db.reread()  # the settings say where the password came from when they were last read
    settings = db.settings
    if settings is None:
        return about, warned
    sources = {endpoint.source for endpoint in settings.endpoints}
    if passwords.FILE in sources:
        warned = [*warned, t("passwords.clear_text", path=settings.passfile, command=passwords.PASSWORD_COMMAND)]
    elif settings.source is None:
        about = [*about, t("status.password_unset", command=passwords.PASSWORD_COMMAND)]
    else:
        about = [*about, t("status.password_from", source=t(passwords.NAMES[settings.source]))]
    return about, warned


def status_head(server: Server) -> list[str]:
    """The lines every status starts with: the server's version, its name, that it only reads."""
    return [
        t("status.version", version=__version__, python=platform.python_version(), path=server.install_dir),
        t("status.name", name=server.name),
        t("status.read_only"),
    ]


def status_tail(server: Server) -> list[str]:
    """The profile, the language, the query log, then the glossary and the saved queries: both statuses end so."""
    glossary, saved = server.glossary, server.saved
    return [
        t("status.profile", profile=server.profile, tools=", ".join(server.offered)),
        t("status.language", language=current()),
        server.query_log.describe(),
        *catalog_lines(
            "status.glossary",
            glossary.entries if glossary is not None else (),
            "glossary.entries",
            glossary.paths if glossary is not None else (),
        ),
        *catalog_lines(
            "status.queries",
            saved.queries if saved is not None else (),
            "queries.entries",
            saved.paths if saved is not None else (),
        ),
    ]


def catalog_lines(key: str, entries: Sequence[Any], plural_key: str, paths: Sequence[Any]) -> list[str]:
    """What a catalog holds and where, when it holds anything; the glossary and the queries differ in texts only."""
    if not entries:
        return []
    return [
        t(
            key,
            entries=plural(plural_key, len(entries)),
            path=", ".join(str(path) for path in paths),
        )
    ]


def connected_lines(info: Mapping[str, str], budget: int) -> list[str]:
    """The lines of a database that answered: which one it is, and the limits its answers obey.

    The first survives the cut of a small answer budget (budget.Keep): it is what the answer is asked for,
    and install.py reads it to tell whether the server is ready (ready, below).
    """
    lines = [
        Keep(t("status.connected", database=info["database"], user=info["user"], version=info["server_version"])),
        t(
            "status.limits",
            read_only=info["read_only"],
            timeout=info["statement_timeout"],
            tables=LIST_TABLES_LIMIT,
            budget=budget,
        ),
    ]
    if info.get("is_superuser") == "on":
        # The read-only role of docs/role.sql is the first layer of the defence (ADR 0002); a superuser
        # says it is not there, whatever the two layers below still hold.
        lines.append(t("status.superuser"))
    return lines


def ready(status: str) -> bool:
    """Whether the status text reports a connection, in whichever language the server speaks.

    The lines connected_lines and the stands status start with are known here alone, so this is the one
    reading of a status that tells a server started (install.py --check) from one that did not. An entry
    for many stands connects to none until asked about one, and the stands may be out of reach (behind a
    VPN, say): for it, finding stands in the registry is enough.
    """
    keys = ("status.connected", "status.stands")
    markers = tuple(i18n.CATALOG[language][key].partition("{")[0] for language in i18n.LANGUAGES for key in keys)
    return any(line.startswith(markers) for line in status.splitlines())


def status_frame(server: Server, *, lead: Sequence[str], about: Sequence[str], complained: Sequence[str]) -> list[str]:
    """The frame of both statuses: the head, what is asked about (lead), the passwords (about), the tail, the warnings.

    Each complaint becomes a warning line; the query log's, the glossary's and the saved queries' own warnings
    join them there. Their files are re-read before the tail counts them, so the count and the warnings speak of
    one state of the files: status used to count the entries read at start-up and warn about a line of the file
    as it was now.
    """
    complained = (*complained, *server.query_log.warnings(), *server.catalog_warnings())
    return [
        *status_head(server),
        *lead,
        *about,
        *status_tail(server),
        *(t("status.warning", warning=warning) for warning in complained),
    ]


def status(db: Database, server: Server) -> list[str]:
    """The status answer: server, target, profile, language, limits and warnings."""
    about, password_warnings = password_lines(db)
    lines = status_frame(
        server,
        lead=[t("status.target", target=db.describe_target())],
        about=about,
        complained=(*server.warnings, *password_warnings),
    )
    try:
        info = db.server_info()
    except DatabaseUnavailableError as exc:
        lines.append(Keep(t("status.unavailable", reason=exc)))
        return lines
    lines.extend(connected_lines(info, server.budget))
    return lines


def list_tables(
    db: Database, schema: Any | None, schemas: Sequence[str] | None = None, glossary: Glossary | None = None
) -> list[str]:
    """Readable tables, or with schemas (on a stand) the tables of those schemas."""
    schema = schema_of(schema)
    if glossary is not None:
        glossary.refresh()  # an edited glossary shows up without a restart, as the stands registry does
    if schemas is None:
        rows = db.query(LIST_TABLES_SQL, schema=schema, limit=LIST_TABLES_LIMIT + 1)
    else:
        rows = db.query(LIST_TABLES_IN_SCHEMAS_SQL, schema=schema, schemas=list(schemas), limit=LIST_TABLES_LIMIT + 1)
    if not rows:
        if schemas is not None:  # the catalog does not depend on privileges here: the schemas are empty or gone
            raise ToolError(t("stands.no_tables", schemas=", ".join(schemas)))
        if schema is None:
            raise ToolError(_no_tables(db))
        if _guessed(db, schema):  # the question was what tables there are: those of every schema answer it
            return [t("list.guessed_schema", schema=schema), *list_tables(db, None, glossary=glossary)]
        raise ToolError(_closed_schema(db, schema))
    lines = [
        _describe_relation(schema, name, kind, estimate, comment, glossary=glossary)
        for schema, name, kind, estimate, comment in rows[:LIST_TABLES_LIMIT]
    ]
    if len(rows) > LIST_TABLES_LIMIT:
        lines.append(t("list.more", limit=LIST_TABLES_LIMIT))
    return lines


def search_schema(
    db: Database,
    text: Any,
    schema: Any,
    schemas: Sequence[str] | None = None,
    limit: int = SEARCH_LIMIT,
    *,
    glossary: Glossary | None = None,
) -> list[str]:
    """Matches of text; on a stand, schemas keeps to the registry's, and limit shares the matches among stands."""
    if not isinstance(text, str) or not text.strip():
        raise ToolError(t("error.text"))
    schema = schema_of(schema, "error.schema_search")
    fragment = text.strip()
    if glossary is not None:
        glossary.refresh()
    params: dict[str, Any] = {
        "patterns": _like_patterns(fragment),
        "schema": schema,
        "limit": limit + 1,
    }
    if schemas is None:
        rows = db.query(SEARCH_SQL, **params)
    else:
        rows = db.query(SEARCH_IN_SCHEMAS_SQL, schemas=list(schemas), **params)
    if not rows:
        if (
            schemas is None
            and params["schema"] is not None
            and not db.query(SCHEMA_READABLE_SQL, schema=params["schema"])
        ):
            if _guessed(db, params["schema"]):  # "public" most often: the other schemas answer the question
                lead = t("search.guessed_schema", schema=params["schema"])
                return [lead, *search_schema(db, fragment, None, limit=limit, glossary=glossary)]
            raise ToolError(_closed_schema(db, params["schema"]))
        return _with_glossary([], fragment, glossary) or [NothingLine(t("search.nothing", text=fragment))]
    lines = []
    for row in rows[:limit]:
        schema_name, relation, kind, estimate, comment, column, data_type, not_null, column_comment = row
        if column is None:
            lines.append(_describe_relation(schema_name, relation, kind, estimate, comment))
        else:
            name = f"{schema_name}.{relation}.{column}"
            lines.append(_column_line(name, data_type, not_null=not_null, comment=column_comment))
    if len(rows) > limit:
        lines.append(t("search.more", limit=limit))
    return lines + _with_glossary(_matched_names(rows[:limit]), fragment, glossary)


def _matched_names(rows: Sequence[Sequence[Any]]) -> list[str]:
    """The relations and columns the catalog itself matched, as the glossary spells them."""
    return [f"{row[0]}.{row[1]}.{row[5]}".lower() if row[5] else f"{row[0]}.{row[1]}".lower() for row in rows]


def _with_glossary(matched: list[str], fragment: str, glossary: Glossary | None) -> list[str]:
    """The glossary's own matches: what the group wrote about a thing, found by its words.

    Tables and columns the catalog already matched by name or comment are left out; the terms
    come last, for the model to read after what the database itself says.
    """
    if glossary is None:
        return []
    lines = []
    for entry in glossary.search(fragment):
        name = entry.name.lower()
        if name in matched:
            continue
        if entry.kind == "term":
            lines.append(f"{entry.name}: {entry.text()}")
        elif entry.kind == "column":
            lines.append(f"{entry.name}  -- {entry.text()}")
        else:
            # Not _describe_relation: the glossary knows no kind and no row estimate, only the words.
            lines.append(f"{entry.name} | {t('kind.r')} | {entry.text()}")
    return [t("search.glossary"), *lines] if lines else []


def _glossary_text(glossary: Glossary | None, kind: str, name: str) -> str | None:
    """What the glossary says about a thing, for where the database holds no comment of its own."""
    return glossary.describe(kind, name) if glossary is not None else None


def _system(schema: str) -> bool:
    """A schema the tools leave out, as _READABLE_RELATIONS does."""
    return schema == "information_schema" or schema.startswith("pg_")


def _guessed(db: Database, schema: str) -> bool:
    """A schema without a single table or view, readable or not: the model made it up."""
    return not _system(schema) and not db.query(SCHEMA_HOLDS_RELATIONS_SQL, schema=schema)


def _no_tables(db: Database) -> str:
    """Why no table is readable: none was granted, or the ones that were sit in schemas the role may not enter."""
    sealed = [row[0] for row in db.query(SEALED_SCHEMAS_SQL)]
    if sealed:
        return t("error.no_tables_sealed", schemas=", ".join(sealed))
    return t("error.no_tables")


def _closed_schema(db: Database, schema: str) -> str:
    """Why a schema that holds tables shows none: the tools leave system schemas out, or the role reads none.

    Said plainly, so that a model answers "no access to hr" rather than "hr has no tables". The
    readable schemas it names are a hint for the model, cut as every list is — the verdict itself
    comes from SCHEMA_READABLE_SQL, one schema at a time.
    """
    names = [row[0] for row in db.query(SCHEMAS_SQL)]
    key = "error.system_schema" if _system(schema) else "error.no_tables_in_schema"
    return t(key, schema=schema, visible=", ".join(names) or t("error.none"))


def describe_table(db: Database, table: Any, schema: Any, glossary: Glossary | None = None) -> list[str]:
    """A table as describe_table answers it: columns, constraints, references, indexes."""
    if glossary is not None:
        glossary.refresh()
    oid, schema_name, relation, kind, estimate, comment = _resolve_relation(db, table, schema)
    described = comment or _glossary_text(glossary, "table", f"{schema_name}.{relation}")
    lines = [_describe_relation(schema_name, relation, kind, estimate, described), t("describe.columns")]
    for column, data_type, not_null, default, column_comment, identity, generated in db.query(COLUMNS_SQL, oid=oid):
        noted = column_comment or _glossary_text(glossary, "column", f"{schema_name}.{relation}.{column}")
        line = _column_line(
            column,
            data_type,
            not_null=not_null,
            default=shorten(default) if default else None,
            comment=noted,
            identity=identity or "",
            generated=generated or "",
        )
        lines.append(f"  {line}")
    constraints = db.query(CONSTRAINTS_SQL, oid=oid)
    _section(lines, t("describe.constraints"), (f"{name}: {shorten(definition)}" for name, definition in constraints))
    referenced_by = db.query(REFERENCED_BY_SQL, oid=oid, limit=REFERENCED_BY_LIMIT + 1)
    _section(
        lines,
        t("describe.referenced_by"),
        (f"{source}: {shorten(definition)}" for source, definition in referenced_by[:REFERENCED_BY_LIMIT]),
    )
    if len(referenced_by) > REFERENCED_BY_LIMIT:
        lines.append(t("describe.more", limit=REFERENCED_BY_LIMIT))  # said, as list_tables says it
    indexes = db.query(INDEXES_SQL, oid=oid)
    _section(lines, t("describe.indexes"), (shorten(definition) for (definition,) in indexes))
    return lines


def sample_rows(db: Database, table: Any, schema: Any, columns: Any, limit: Any) -> list[str]:
    """A few rows of a table through the cursor, the columns the arguments chose."""
    oid, schema_name, relation = _resolve_relation(db, table, schema)[:3]
    available = [row[0] for row in db.query(COLUMNS_SQL, oid=oid)]
    chosen = _choose_columns(available, columns, f"{schema_name}.{relation}")
    count = _whole_number(limit, "limit", SAMPLE_ROWS_DEFAULT, 1, SAMPLE_ROWS_LIMIT)
    # Every name comes from the catalog and is quoted, so this string cannot smuggle SQL in.
    columns_sql = ", ".join(map(quote_ident, chosen))
    sql = f"SELECT {columns_sql} FROM {quote_ident(schema_name)}.{quote_ident(relation)}"  # noqa: S608
    found = db.read_rows(sql, count)
    return [f"{schema_name}.{relation}:", *_shown(found)]


def diagram_properties() -> dict[str, Any]:
    """The arguments of schema_diagram besides the schema, which a stand takes with its login."""
    return {
        "table": {"type": "string", "description": t("argument.table_diagram")},
        "depth": {
            "type": "integer",
            "minimum": 0,
            "maximum": diagram.DEPTH_LIMIT,
            "description": t("argument.depth", limit=diagram.DEPTH_LIMIT, default=diagram.DEPTH_DEFAULT),
        },
        "columns": {"type": "string", "enum": list(diagram.DETAILS), "description": t("argument.columns_diagram")},
    }


def schema_diagram(
    db: Database, schema: Any, table: Any, depth: Any, columns: Any, *, budget: int = DEFAULT_BUDGET
) -> list[str]:
    """Mermaid erDiagram of a schema, or of one table with its neighbours by foreign keys; the data is not read.

    The answer has to fit the budget whole, since a cut diagram does not render: when it would not,
    the columns go first, then the keys, and a diagram that does not fit even so is an error that
    says how to ask for a part of it.
    """
    detail = _detail(columns)
    hops = _whole_number(depth, "depth", diagram.DEPTH_DEFAULT, 0, diagram.DEPTH_LIMIT)
    if table not in (None, ""):
        oid, schema_name, relation = _resolve_relation(db, table, schema or None)[:3]
        model = diagram.around(db, oid, schema_name, relation, hops)
        name = f"{schema_name}.{relation}"
        if hops:
            what = t("diagram.of_table", table=name, hops=plural("diagram.hops", hops))
        else:
            what = t("diagram.of_table_alone", table=name)
    else:

        def need_schema() -> str:
            return t("diagram.need_schema", visible=_visible_schemas(db))

        wanted = schema_of(schema, need_schema)
        if wanted is None:
            raise ToolError(need_schema())
        model = diagram.of_schema(db, wanted)
        if not model.tables:
            raise ToolError(_closed_schema(db, wanted))
        what = t("diagram.of_schema", schema=wanted)
    tables = plural("diagram.tables", len(model.tables))
    relationships = plural("diagram.relationships", len(model.foreign_keys))
    summary = t("diagram.summary", what=what, tables=tables, relationships=relationships)
    for level in diagram.DETAILS[diagram.DETAILS.index(detail) :]:
        notes = [summary]
        if level != detail:
            notes.append(t("diagram.columns_cut" if level == diagram.KEYS else "diagram.keys_cut"))
        lines = diagram.render(model, level, notes)
        if len("\n".join(lines)) <= budget:
            return lines
    raise ToolError(t("diagram.too_big", budget=budget, tables=tables, relationships=relationships))


def _detail(columns: Any) -> str:
    """How much of the columns a diagram shows: the keys unless asked for every column or none."""
    if columns in (None, ""):
        return diagram.KEYS
    if isinstance(columns, str) and columns.strip().lower() in diagram.DETAILS:
        return columns.strip().lower()
    raise ToolError(t("diagram.columns_mode"))


def _visible_schemas(db: Database) -> str:
    return ", ".join(str(row[0]) for row in db.query(SCHEMAS_SQL)) or t("error.none")


def db_health(db: Database, schema: Any = None, schemas: Sequence[str] | None = None) -> list[str]:
    """The database's health, as health.report gathers it; the schema narrows the reading."""
    return health.report(db, schema_of(schema), schemas)


def explain_query(db: Database, query: Any, analyze: Any, schemas: Sequence[str] | None = None) -> list[str]:
    """The plan of one read-only query, run for real only when the profile allows it."""
    if check_read_only(query) not in ROW_SOURCES:
        raise ToolError(t("error.explain_row_sources"))
    options = "ANALYZE, BUFFERS, FORMAT TEXT" if _flag(analyze, "analyze") else "FORMAT TEXT"
    try:
        _, rows, more = db.read_only(f"EXPLAIN ({options}) {query}", PLAN_LINES_LIMIT, cursor=False)
    except QueryFailedError as exc:
        raise QueryFailedError(query_hint(db, exc, query, schemas)) from exc
    return _plan_lines(rows, more=more)


def run_select(
    db: Database, query: Any, limit: int = RUN_SELECT_LIMIT, schemas: Sequence[str] | None = None
) -> list[str]:
    """Rows of one read-only statement; limit is smaller when a call shares the rows among several stands.

    schemas, on a stand, are the registry's schemas of the database: where to look for a missing table.
    """
    kind = check_read_only(query)
    try:
        if kind in ROW_SOURCES:
            return _shown(db.read_rows(query, limit))
        names, rows, more = db.read_only(query, PLAN_LINES_LIMIT, cursor=False)
    except QueryFailedError as exc:
        raise QueryFailedError(query_hint(db, exc, query, schemas)) from exc
    return _plan_lines(rows, more=more) if kind == "explain" else _format_rows(names, rows, more=more)


def run_saved_query(db: Database, saved: SavedQueries, name: Any, schemas: Sequence[str] | None = None) -> list[str]:
    """Rows of a query the group wrote, by its name; the SQL never comes from the model."""
    if not isinstance(name, str) or not name.strip():
        raise ToolError(t("error.saved_query_name"))
    if saved is not None:
        saved.refresh()  # an edited file shows up without a restart, as the stands registry does
    query = saved.named(name) if saved is not None else None
    if query is None:
        known = ", ".join(saved.names()) if saved is not None and saved.queries else t("error.none")
        raise ToolError(t("queries.unknown", name=name, known=known))
    try:
        found = db.read_rows(query.sql, RUN_SELECT_LIMIT)
    except QueryFailedError as exc:
        raise QueryFailedError(query_hint(db, exc, query.sql, schemas)) from exc
    return [t("queries.answer", name=query.name, description=query.text()), *_shown(found)]


def query_hint(db: Database, error: QueryFailedError, query: Any, schemas: Sequence[str] | None) -> str:
    """The error, and what spares the model a call: where a missing table is, the columns of the tables read."""
    if error.code == UNDEFINED_TABLE:
        return missing_table_hint(db, error, schemas)
    if error.code == UNDEFINED_COLUMN:
        return missing_column_hint(db, error, query)
    return str(error)


def missing_column_hint(db: Database, error: QueryFailedError, query: Any) -> str:
    """The error, and for a column PostgreSQL could not find, the columns of the tables the statement reads.

    A model tends to guess a column ("order_id" for "id"); without the list it calls describe_table next.
    """
    text = query if isinstance(query, str) else ""
    names = [f"{first}.{second}" if second else first for first, second in _READ_RELATION.findall(text)]
    tables: dict[str, str] = {}
    try:
        for name in list(dict.fromkeys(names))[:TABLES_LISTED]:
            tables.update(_columns_of(db, name))
    except DatabaseUnavailableError:
        return str(error)  # the hint is a courtesy: the error itself still has to reach the model
    if not tables:
        return str(error)
    listed = "; ".join(f"{name}: {columns}" for name, columns in tables.items())
    return t("error.columns_of", error=error, tables=listed)


def _columns_of(db: Database, name: str) -> dict[str, str]:
    """The relation a name means, as schema.name with its columns; nothing when it is not a relation."""
    try:
        found = db.query(RELATION_BY_NAME_SQL, name=name)
        tables = {}
        for oid, schema, relation in found:
            columns = [str(row[0]) for row in db.query(COLUMNS_SQL, oid=oid)]
            more = ", …" if len(columns) > COLUMNS_LISTED else ""
            tables[f"{schema}.{relation}"] = ", ".join(columns[:COLUMNS_LISTED]) + more
    except QueryFailedError:
        return {}  # not a relation name after all: "FROM 2" in substring(), say
    return tables


def missing_table_hint(db: Database, error: QueryFailedError, schemas: Sequence[str] | None) -> str:
    """The error, and for a table PostgreSQL could not find, where a table of that name can be read.

    A model tends to write a table without its schema, or with "public". On a stand the answer names
    the schemas of the registry, whose logins the next call takes.
    """
    found = _QUOTED_NAME.search(error.server_message or "") if error.code == UNDEFINED_TABLE else None
    if found is None:
        return str(error)
    name = found.group(1).split(".")[-1]
    try:
        rows = relations_named(db, name, schemas)
        if not rows and name != name.lower():
            rows = relations_named(db, name.lower(), schemas)
    except (QueryFailedError, DatabaseUnavailableError):
        return str(error)  # the hint is a courtesy: the error itself still has to reach the model
    if not rows:
        return str(error)
    if schemas is not None:
        return t("stands.table_elsewhere", error=error, schemas=", ".join(str(row[1]) for row in rows))
    return t("error.table_elsewhere", error=error, tables=", ".join(f"{row[1]}.{row[2]}" for row in rows))


def relations_named(db: Database, name: str, schemas: Sequence[str] | None) -> list[Sequence[Any]]:
    """The readable relations of that name in any schema, or on a stand those in the registry's schemas."""
    if schemas is None:
        return db.query(FIND_RELATION_SQL, name=name, schema=None)
    return db.query(FIND_RELATION_IN_SCHEMAS_SQL, name=name, schema=None, schemas=list(schemas))


def _resolve_relation(db: Database, table: Any, schema: Any) -> tuple[Any, ...]:
    """The pg_class row of the one readable relation the arguments name, or a ToolError with a hint."""
    name, schema = split_name(table, schema)
    carried = split_qualified(name)[0]
    if carried is not None and schema is not None and not _guessed(db, schema):
        # The name carries one schema and the argument names another that is no guess: which one was meant
        # is not for the server to decide.
        raise ToolError(t("error.schema_conflict", name=name, schema=carried.strip().strip('"'), argument=schema))
    name, matches = _relations_by_name(db, name, schema)
    if not matches and schema is not None and _guessed(db, schema):
        # "public" most often: the name alone finds the table, or the schema it carries, as in shop.orders
        name, schema = split_name(table, None)
        name, matches = _relations_by_name(db, name, schema)
    if not matches:
        raise ToolError(_not_found(db, name, schema))
    if len(matches) > 1:
        options = ", ".join(f"{row[1]}.{row[2]}" for row in matches)
        raise ToolError(t("error.ambiguous", name=name, options=options))
    return tuple(matches[0])


def _relations_by_name(db: Database, name: str, schema: str | None) -> tuple[str, list[Sequence[Any]]]:
    matches = db.query(FIND_RELATION_SQL, name=name, schema=schema)
    if not matches and name != name.lower():
        # Unquoted identifiers are folded to lower case, so "Orders" usually means orders.
        name = name.lower()
        matches = db.query(FIND_RELATION_SQL, name=name, schema=schema)
    return name, matches


def split_name(table: Any, schema: Any) -> tuple[str, str | None]:
    """A table argument into its name and schema: "shop.orders" carries its own schema.

    With the schema argument given too, the name is taken as the bare table when both say the same schema:
    a model often sends "shop.orders" with schema "shop". When they disagree the name keeps its schema,
    and the callers say so: it is never read as a table of the schema the argument names.
    """
    if not isinstance(table, str) or not table.strip():
        raise ToolError(t("error.table"))
    whole = table.strip()
    given = schema_of(schema, "error.schema_search")
    carried, bare = split_qualified(whole)
    if carried is not None and (given is None or carried.strip().strip('"').lower() == given.lower()):
        return bare.strip().strip('"'), carried.strip().strip('"') if given is None else given
    return whole.strip().strip('"'), given


def split_qualified(name: str) -> tuple[str | None, str]:
    """A name into the schema it carries and the table, or None and the whole name: parted by a dot outside quotes."""
    quoted = False
    for place, char in enumerate(name):
        if char == '"':
            quoted = not quoted
        elif char == "." and not quoted:
            return name[:place], name[place + 1 :]
    return None, name


def _not_found(db: Database, name: str, schema: str | None) -> str:
    where = t("error.in_schema", schema=schema) if schema else ""
    if schema is not None and db.query(SEALED_SCHEMA_SQL, name=name, schema=schema):
        return t("error.no_schema_usage", schema=schema, name=name)
    similar = [row[0] for row in db.query(SIMILAR_RELATIONS_SQL, fragment=_like_escape(name))]
    if similar:
        return t("error.not_found_similar", name=name, where=where, similar=", ".join(similar))
    return t("error.not_found", name=name, where=where)


def _like_escape(text: str) -> str:
    """Text that LIKE matches literally: its wildcards and backslashes escaped."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _like_patterns(fragment: str) -> list[str]:
    """ILIKE patterns for the usual spellings of a fragment.

    Under LC_CTYPE=C, ILIKE folds only ASCII letters, so "заказ" would miss "Заказы";
    searching for the lower, upper and capitalized spellings as well covers the common cases.
    """
    escaped = _like_escape(fragment)
    spellings = dict.fromkeys((escaped, escaped.lower(), escaped.upper(), escaped.capitalize()))
    return [f"%{spelling}%" for spelling in spellings]


def column_definition(
    data_type: str, *, not_null: bool, default: str | None, identity: str = "", generated: str = ""
) -> str:
    """What follows a column's name: its type, NOT NULL, and how a value is there when more than by assignment.

    An identity column is said to be one and in which mode, always or by default: the catalog keeps no
    default for it. A generated column keeps its expression where defaults are kept, and is not a default.
    describe_table shows this and compare_schema compares on it, from this one place. default comes as it
    is to be shown or compared: describe_table shortens it first, the comparison does not.
    """
    definition = data_type
    if not_null:
        definition += " NOT NULL"
    if identity:
        definition += " GENERATED ALWAYS AS IDENTITY" if identity == "a" else " GENERATED BY DEFAULT AS IDENTITY"
    elif generated:
        expression = default or ""
        definition += f" GENERATED ALWAYS AS {expression if expression.startswith('(') else f'({expression})'} STORED"
    elif default:
        definition += f" DEFAULT {default}"
    return definition


def _column_line(
    name: str,
    data_type: str,
    *,
    not_null: bool,
    default: str | None = None,
    comment: str | None = None,
    identity: str = "",
    generated: str = "",
) -> str:
    line = f"{name} " + column_definition(
        data_type, not_null=not_null, default=default, identity=identity, generated=generated
    )
    if comment:
        line += f"  -- {shorten(comment)}"
    return line


def _choose_columns(available: list[str], columns: Any, relation: str) -> list[str]:
    if columns is None or columns == "":
        return available
    if isinstance(columns, str):
        wanted = [part.strip().strip('"') for part in columns.split(",") if part.strip()]
    elif isinstance(columns, list) and all(isinstance(part, str) for part in columns):
        wanted = [part.strip().strip('"') for part in columns if part.strip()]
    else:
        raise ToolError(t("error.columns"))
    by_name = {name: name for name in available}
    by_lower = {name.lower(): name for name in available}
    chosen = []
    for name in wanted:
        match = by_name.get(name) or by_lower.get(name.lower())
        if match is None:
            raise ToolError(t("error.no_column", name=name, relation=relation, columns=", ".join(available)))
        chosen.append(match)
    return chosen or available


def _whole_number(value: Any, name: str, default: int, low: int, high: int) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ToolError(t("error.whole_number", name=name, low=low, high=high))
    try:
        whole = int(value)
    except (TypeError, ValueError):
        raise ToolError(t("error.whole_number", name=name, low=low, high=high)) from None
    if whole != value and str(whole) != str(value).strip():
        raise ToolError(t("error.whole_number", name=name, low=low, high=high))
    if not low <= whole <= high:
        raise ToolError(t("error.out_of_range", name=name, low=low, high=high, number=whole))
    return whole


def _flag(value: Any, name: str) -> bool:
    if value is None or isinstance(value, bool):
        return bool(value)
    if isinstance(value, str) and value.strip().lower() in ("true", "false", "yes", "no", "1", "0"):
        return value.strip().lower() in ("true", "yes", "1")
    raise ToolError(t("error.flag", name=name))


def _shown(found: Rows) -> list[str]:
    """The lines of what a statement returned, with what was left unread and why."""
    return _format_rows(found.columns, found.rows, more=found.more, heavy=found.heavy)


def _format_rows(names: list[str], rows: list[Sequence[Any]], *, more: bool, heavy: bool = False) -> list[str]:
    lines = [" | ".join(names)] if names else []
    lines.extend(" | ".join(_cell(value) for value in row) for row in rows)
    if more and heavy:  # fewer rows than the limit allows: said, for the answer does not show why
        return [*lines, plural("rows.count", len(rows)) + "; " + t("rows.heavy", limit=f"{ROWS_BYTES // MIB} MiB")]
    line = plural("rows.more" if more else "rows.count", len(rows))
    lines.append(line if more or rows else NothingLine(line))  # nothing came back: named by what it is
    return lines


def _plan_lines(rows: list[Sequence[Any]], *, more: bool) -> list[str]:
    lines = [str(row[0]) for row in rows]
    if more:
        lines.append(t("plan.more", limit=PLAN_LINES_LIMIT))
    return lines


def _cell(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (bytes, bytearray, memoryview)):
        if len(value) > VALUE_LIMIT // 2:  # hex doubles: the whole value would be spelled out to be cut
            return "\\x" + bytes(value[: VALUE_LIMIT // 2]).hex()[: VALUE_LIMIT - 3] + "…"
        return "\\x" + bytes(value).hex()
    if isinstance(value, (dict, list)):
        return shorten(json.dumps(value, ensure_ascii=False, default=str))
    return shorten(str(value))


def _section(lines: list[str], title: str, entries: Any) -> None:
    entries = list(entries)
    if entries:
        lines.append(title)
        lines.extend(f"  {entry}" for entry in entries)


def _describe_relation(
    schema: str,
    name: str,
    kind: str,
    estimate: int | None,
    comment: str | None,
    *,
    glossary: Glossary | None = None,
) -> str:
    comment = comment or _glossary_text(glossary, "table", f"{schema}.{name}")
    parts = [f"{schema}.{name}", t(f"kind.{kind}") if kind in RELATION_KINDS else kind]
    if kind in ("r", "p", "m"):
        parts.append(_estimate(estimate))
    if comment:
        parts.append(shorten(comment))
    return " | ".join(parts)


def _estimate(rows: int | None) -> str:
    """A row estimate from _ESTIMATE: None is "empty or never analyzed", a negative count "never analyzed"."""
    if rows is None:
        return t("estimate.empty_or_unknown")
    if rows < 0:
        return t("estimate.unknown")
    for unit, scale in ((10**9, "estimate.billions"), (10**6, "estimate.millions"), (10**3, "estimate.thousands")):
        if rows >= unit:
            return t("estimate.scaled", amount=t(scale, value=number(rows / unit)))
    return plural("estimate.rows", rows)
