"""English and Russian texts for everything the model and the user read.

The server picks a language once at start-up and every message goes through
t(), or plural() for counted things. JSON-RPC protocol errors and the log stay
in English: clients act on error codes, and logs are for whoever runs the server.
"""

from __future__ import annotations

import locale
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar

LANGUAGES = ("en", "ru")
DEFAULT_LANGUAGE = "en"
# The order Python's gettext reads them in; the first one that is set decides.
LOCALE_VARIABLES = ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")
# CLDR plural categories for whole numbers: "1 row, 2 rows" and "1 строка, 2 строки, 5 строк".
PLURAL_FORMS = {"en": ("one", "other"), "ru": ("one", "few", "many")}

_language: ContextVar[str] = ContextVar("pg_mcp_language", default=DEFAULT_LANGUAGE)


def language_from_env(env: Mapping[str, str], system_locale: str | None = None) -> tuple[str, str | None]:
    """The language to speak, and the PG_EXPLORER_MCP_LANG value it had to ignore, if any.

    PG_EXPLORER_MCP_LANG decides when it is set. Otherwise the locale variables do and,
    when none is set (as on Windows), the locale the system reports.
    """
    explicit = env.get("PG_EXPLORER_MCP_LANG", "").strip()
    if explicit:
        code = re.split(r"[-_.@]", explicit.lower(), maxsplit=1)[0]
        return (code, None) if code in LANGUAGES else (DEFAULT_LANGUAGE, explicit)
    name = next((env[name] for name in LOCALE_VARIABLES if env.get(name, "").strip()), system_locale)
    return ("ru" if name and name.strip().lower().startswith("ru") else DEFAULT_LANGUAGE), None


def system_locale() -> str | None:
    """The locale the system gives this process: "ru_RU" on Linux and macOS, "Russian_Russia" on Windows."""
    try:
        return locale.getlocale()[0]
    except ValueError:  # macOS may report LC_CTYPE=UTF-8, which the locale module cannot parse
        return None


def use(language: str) -> None:
    """Speak this language from now on, in the current context."""
    _check(language)
    _language.set(language)


@contextmanager
def speaking(language: str) -> Iterator[None]:
    """Speak this language inside the block, then return to the previous one."""
    _check(language)
    token = _language.set(language)
    try:
        yield
    finally:
        _language.reset(token)


def current() -> str:
    """The language the server speaks in this context."""
    return _language.get()


def t(key: str, **params: object) -> str:
    """The text for key in the current language, with its {placeholders} filled in."""
    return CATALOG[_language.get()][key].format(**params)


def plural(key: str, count: int, **params: object) -> str:
    """t() for a counted thing: picks key.one, key.few, key.many or key.other by count; {count} is filled in."""
    return t(f"{key}.{_plural_form(_language.get(), count)}", count=count, **params)


def number(value: float) -> str:
    """A number with at most one decimal, written the local way: 1.2 in English, 1,2 in Russian."""
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return text.replace(".", t("number.decimal"))


def _check(language: str) -> None:
    if language not in LANGUAGES:
        raise ValueError(f"unsupported language {language!r}; expected one of {', '.join(LANGUAGES)}")


def _plural_form(language: str, count: int) -> str:
    if language == "ru":
        if count % 10 == 1 and count % 100 != 11:
            return "one"  # 1, 21, 101
        if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
            return "few"  # 2-4, 22-24, but not 12-14
        return "many"  # 0, 5-20, 25-30, 111
    return "one" if count == 1 else "other"


EN: dict[str, str] = {
    "tool.db_health.title": "Database health",
    "tool.db_health.description": (
        "First-pass catalog diagnostics: sizes, maintenance, buffers, index candidates and sequence headroom. "
        "No monitoring grants or extensions. Findings are evidence, not a diagnosis; unavailable checks are "
        "reported."
    ),
    "health.intro": (
        "Catalog diagnostics: evidence for investigation, not a complete diagnosis or a database health guarantee."
    ),
    "health.scope": (
        "Scope: permitted relations, schema={schema}; physical partition leaves separately, no parent totals."
    ),
    "health.limits": (
        "Cumulative counters: object reset dates and observation windows may be unknown; uptime is not their "
        "age. track_counts=off makes usage conclusions unreliable. Replica activity is local. NULL means "
        "unknown, not zero. No bloat estimate or automatic repair."
    ),
    "health.checks": (
        "Checks (ok=collected, limited=more rows, unavailable=failed, not_completed=unfinished; "
        "not a health verdict): {checks}"
    ),
    "health.context": "Collection context:",
    "health.cache": (
        "Buffer counters (heap/index separately; excludes OS cache and TOAST; no traffic gives NULL ratio):"
    ),
    "health.maintenance": (
        "Maintenance (largest dead estimates first; old/NULL timestamps alone do not prove a problem):"
    ),
    "health.unused": (
        "Index candidates with no observed scans (check workload, replicas and dependencies before considering "
        "removal):"
    ),
    "health.duplicates": (
        "Equivalent index candidates (protected indexes may enforce constraints or replica identity; sizes are "
        "not reclaimable-space estimates):"
    ),
    "health.sequences": (
        "Sequence headroom (least known headroom first; unknown values counted; "
        "cached values are conservative; CYCLE is not exhaustion):"
    ),
    "health.sizes": "Largest physical relations (table includes TOAST; indexes reported separately):",
    "health.empty": "  No matching objects in this scope; this does not establish database health.",
    "health.more": "  Showing {limit} entries; more exist. Narrow the schema to inspect further.",
    "health.unavailable": "  Check unavailable (SQLSTATE {code}); other checks continue.",
    "health.budget": "  Query time budget exhausted; this and remaining checks were not completed.",
    "health.disconnected": "  Database unavailable; this and remaining checks were not completed.",
    "server.instructions": (
        "Read-only access to one PostgreSQL database: nothing can be inserted, changed or deleted through it, "
        "so decline such requests instead of asking the user to confirm them. Call status first: it shows "
        "the database, the role, "
        "the tools this profile offers and the limits in force. Then learn the structure before querying data: "
        "list_tables for an overview, search_schema to find tables and columns by name or comment in a large "
        "database, describe_table for the details. Reply to the user in the language they write in."
    ),
    "number.decimal": ".",
    # The glossary: business descriptions kept in a file beside the database (glossary.py).
    "glossary.unreadable": "The glossary {path} cannot be read: {error}",
    "glossary.entries.one": "{count} entry",
    "glossary.entries.other": "{count} entries",
    "status.glossary": "glossary: {entries} from {path}",
    "search.glossary": "from the glossary:",
    # Saved queries: the group's own SQL, run by name (queries.py).
    "queries.unreadable": "The saved queries {path} cannot be read: {error}",
    "queries.refused": "Query {name} was left out: {message}",
    "queries.not_rows": (
        "Query {name} was left out: only a query that returns rows can be saved (SELECT, WITH, VALUES, TABLE)"
    ),
    "queries.unknown": "No saved query {name!r}. Saved: {known}.",
    "queries.answer": "{name}: {description}",
    "queries.entries.one": "{count} query",
    "queries.entries.other": "{count} queries",
    "status.queries": "saved queries: {entries} from {path}",
    # Tools as the model sees them in tools/list.
    "tool.status.title": "Connection status",
    "tool.status.description": (
        "Read-only server: database, role, profile and limits. Call it first, and when a tool reports a "
        "connection problem: it says what to fix."
    ),
    "tool.list_tables.title": "List tables",
    "tool.list_tables.description": (
        "Tables, views and foreign tables the role can read, with row estimates and comments. At most "
        "{limit}; pass schema to narrow."
    ),
    "tool.list_tables.schema": "Only list objects in this schema; omit it to list every schema.",
    "tool.search_schema.title": "Search the schema",
    "tool.search_schema.description": (
        "Find tables, views and columns by a piece of name or comment; use it instead of paging list_tables. "
        "At most {limit} matches."
    ),
    "tool.describe_table.title": "Describe a table",
    "tool.describe_table.description": (
        "Columns with types, NOT NULL, defaults and comments; keys, referencing tables, indexes."
    ),
    "tool.sample_rows.title": "Sample rows",
    "tool.sample_rows.description": (
        "A few rows of a table or view, optionally some columns. Default {default}, at most {limit}, in no order."
    ),
    "tool.explain_query.title": "Explain a query",
    "tool.explain_query.description": (
        "PostgreSQL's plan for one read-only query passed without EXPLAIN; the query is not run."
    ),
    "tool.explain_query.description_analyze": (
        "PostgreSQL's plan for one read-only query passed without EXPLAIN; with analyze it runs read-only and "
        "the plan shows real timings."
    ),
    "tool.run_saved_query.title": "Run a saved query",
    "tool.run_saved_query.description": (
        "One of the queries this group wrote into queries.conf, by name: an unknown name lists them. "
        "At most {limit} rows. Prefer it to run_select when the name fits."
    ),
    "argument.saved_query": 'Name of a query the group saved, e.g. "orders_by_status".',
    "error.saved_query_name": "name must be a non-empty string",
    "tool.run_select.title": "Run a read-only query",
    "tool.run_select.description": (
        "One read-only statement: SELECT, WITH, VALUES, TABLE, EXPLAIN or SHOW. At most {limit} rows, so use "
        "WHERE and LIMIT. Data cannot be changed: decline such requests."
    ),
    "argument.table": '"orders" or "sales.orders".',
    "argument.schema": "Schema to look in; omit for every readable schema.",
    "argument.columns": 'Columns, e.g. "id, total"; omit for all.',
    "argument.limit": "How many rows, 1 to {limit}. Default {default}.",
    "argument.query": "One SQL statement.",
    "argument.text": 'Part of a name or comment, e.g. "order".',
    "argument.analyze": "Run the query for real timings.",
    # schema_diagram: the tables of a schema and their foreign keys as a Mermaid erDiagram (diagram.py).
    "tool.schema_diagram.title": "Draw a schema",
    "tool.schema_diagram.description": (
        "Mermaid erDiagram of a schema's tables with their keys and foreign keys, or of one table with its "
        "neighbours. Show it to the user in a ```mermaid block."
    ),
    "argument.schema_diagram": "Schema to draw; with table, its schema.",
    "argument.schema_diagram_stand": "Schema to draw, with its login.",
    "argument.table_diagram": '"orders" or "sales.orders": it with the tables it refers to and that refer to it.',
    "argument.depth": "With table: foreign keys away, 0 to {limit}. Default {default}.",
    "argument.columns_diagram": "keys (default), all (with comments) or none.",
    "diagram.need_schema": (
        "Pass schema to draw a schema, or table to draw a table with its neighbours. "
        "Schemas with readable tables: {visible}."
    ),
    "diagram.columns_mode": 'columns must be "keys", "all" or "none"',
    "diagram.summary": "{what}: {tables}, {relationships}",
    "diagram.of_schema": "schema {schema}",
    "diagram.of_table": "{table} and its neighbours within {hops}",
    "diagram.of_table_alone": "{table} alone",
    "diagram.hops.one": "{count} foreign key",
    "diagram.hops.other": "{count} foreign keys",
    "diagram.tables.one": "{count} table",
    "diagram.tables.other": "{count} tables",
    "diagram.relationships.one": "{count} relationship",
    "diagram.relationships.other": "{count} relationships",
    "diagram.columns_cut": (
        "columns left out: with them the diagram would not fit the answer; pass table and depth for a part"
    ),
    "diagram.keys_cut": "tables and relationships only: even the keys would not fit the answer",
    "diagram.too_big": (
        "The diagram does not fit {budget} characters even without columns: {tables}, {relationships}. "
        "Pass table with depth to draw a part of it."
    ),
    "status.version": "pg-explorer-mcp {version} on Python {python}, installed at {path}",
    "status.name": "server name: {name}",
    "status.read_only": (
        "access: read only. Nothing can be inserted, changed or deleted through this server: decline such "
        "requests instead of asking the user to confirm them."
    ),
    "status.target": "target: {target}",
    "status.profile": "profile: {profile} ({tools})",
    "status.language": "language: {language}",
    "status.query_log": "query log: {path}",
    "status.query_log_off": "query log: off",
    "status.query_log_problem": "query log: {path}, not written: {problem}",
    "querylog.relative": "the path must be absolute",
    "status.warning": "warning: {warning}",
    "status.unavailable": "database: unavailable. {reason}",
    "status.connected": "database: connected to {database} as {user}, PostgreSQL {version}",
    "status.limits": (
        "limits: read only = {read_only}, statement timeout = {timeout}, list_tables returns at most "
        "{tables} entries, answers are cut at {budget} characters"
    ),
    # Passwords: the store of the system, and where a password came from (passwords.py, ADR 0012).
    "status.password_store": "password store: {store}",
    "status.password_store_off": "password store: off ({variable})",
    "status.password_store_none": (
        "password store: this system has none, so the password comes from PGPASSWORD or the password file"
    ),
    "status.password_from": "password: from {source}",
    "status.password_unset": "password: not set. Put it into the password store: {command}",
    "passwords.keychain": "the login keychain of macOS (record pg-explorer-mcp/passwords)",
    "passwords.the_store": "the password store",
    "passwords.the_environment": "PGPASSWORD in the environment",
    "passwords.the_registry": "a password= line of the registry",
    "passwords.reading": "reading the record",
    "passwords.writing": "writing the record",
    "passwords.removing": "removing the record",
    "passwords.store_unreadable": "the password store cannot be read: {error}",
    "passwords.clear_text": (
        "the password comes from {path} in clear text: move it into the password store with {command} --move"
    ),
    "passwords.keychain_error": "the login keychain did not answer: {error}",
    "passwords.keychain_timeout": (
        "the keychain tool did not answer in time ({operation}, {seconds} s). The keychain may be locked "
        "or asking for permission: unlock it and try again."
    ),
    "passwords.keychain_unstarted": "the keychain tool could not be started ({operation}): {error}",
    "passwords.not_ours": "the keychain holds another record under {service}/{account}: {error}",
    "passwords.dpapi": "the file {path}, sealed by DPAPI for this Windows account",
    "passwords.dpapi_error": (
        "the password file {path} cannot be read or written: {error}. It is sealed for the Windows "
        "account that made it."
    ),
    "passwords.secret_service": "the keyring of the desktop, record {service}/{account} (Secret Service)",
    "passwords.keyring_error": "the keyring did not answer: {error}",
    "passwords.keyring_timeout": (
        "the keyring tool did not answer in time ({operation}, {seconds} s). The keyring may be locked "
        "and waiting for the desktop to ask for its password."
    ),
    "passwords.keyring_unstarted": "the keyring tool could not be started ({operation}): {error}",
    "passwords.keyring_not_ours": "the keyring holds another record under {service}/{account}: {error}",
    "passwords.keyring_missing": (
        "the record {service}/{account} in the keyring names generation {generation} and has no parts: "
        "the passwords have to be put in again"
    ),
    "passwords.keyring_incomplete": (
        "the record {service}/{account} in the keyring names generation {generation} and has {found} of its "
        "{count} parts: the passwords have to be put in again"
    ),
    "warning.profile": "PG_EXPLORER_MCP_PROFILE={value!r} is not one of {choices}; using {fallback!r}",
    "warning.language": "PG_EXPLORER_MCP_LANG={value!r} is not one of {choices}; using {fallback!r}",
    # Arguments and answers of the tools.
    "error.arguments": "arguments must be a JSON object",
    "error.unknown_arguments": "Unknown argument(s): {unknown}. Allowed: {allowed}.",
    "error.missing_arguments": "Missing argument(s): {missing}.",
    "error.none": "none",
    "error.schema": "schema must be a string with the name of a schema; omit it to list all schemas",
    "error.schema_search": "schema must be a string with the name of a schema; omit it to search every schema",
    "error.table": 'table must be a non-empty string such as "orders" or "sales.orders"',
    "error.columns": 'columns must be a comma-separated string such as "id, total"',
    "error.text": 'text must be a non-empty string such as "order"',
    "error.whole_number": "{name} must be a whole number from {low} to {high}",
    "error.out_of_range": "{name} must be from {low} to {high}, got {number}",
    "error.flag": "{name} must be true or false",
    "error.no_tables": "The current role cannot read any table in this database. Ask the DBA to grant SELECT.",
    "error.no_tables_sealed": (
        "The current role cannot read any table in this database. It may select from tables in schemas it "
        "may not enter ({schemas}): with USAGE on a schema its tables become readable. Ask the DBA for "
        "GRANT USAGE ON SCHEMA <schema> TO <role>, or for SELECT on the tables to read."
    ),
    "error.no_tables_in_schema": (
        "The current role cannot read any table in schema {schema!r}. Schemas with readable tables: {visible}."
    ),
    "error.system_schema": (
        "Schema {schema!r} is a system one: list_tables and search_schema leave system schemas out. "
        "Schemas with readable tables: {visible}."
    ),
    "error.ambiguous": "{name!r} exists in several schemas: {options}. Pass schema to pick one.",
    "error.schema_conflict": (
        "{name!r} names schema {schema!r}, and the schema argument says {argument!r}: pass one of them. "
        "Nothing was looked up."
    ),
    "error.not_found": "No readable table or view named {name!r}{where}. Call list_tables to see what exists.",
    "error.not_found_similar": "No readable table or view named {name!r}{where}. Similar names: {similar}.",
    "error.no_schema_usage": (
        "{schema}.{name} is there, and the role may select from it, but it may not enter schema {schema}: "
        "a query for it ends with 42501 (permission denied). Ask for the privilege on the schema: "
        "GRANT USAGE ON SCHEMA {schema} TO <role>."
    ),
    "error.table_elsewhere": "{error} A table of that name is readable as {tables}: write the name with its schema.",
    "error.columns_of": "{error} Columns of the tables the query reads: {tables}.",
    "error.in_schema": " in schema {schema!r}",
    "error.no_column": "No column {name!r} in {relation}. Columns: {columns}.",
    "error.explain_row_sources": (
        "explain_query takes a SELECT, WITH ... SELECT, VALUES or TABLE statement, without EXPLAIN."
    ),
    "list.more": "... more than {limit} entries; pass schema to narrow the list",
    "list.guessed_schema": "Schema {schema!r} has no tables, so these are the readable tables of all schemas:",
    "search.nothing": "Nothing matches {text!r}. Try a shorter piece of the name, another spelling, or list_tables.",
    "search.more": "... more than {limit} matches; use a longer piece of text or pass schema",
    "search.guessed_schema": "Schema {schema!r} has no tables, so the search went through all schemas:",
    "describe.columns": "columns:",
    "describe.constraints": "constraints:",
    "describe.referenced_by": "referenced by:",
    "describe.more": "... more than {limit} referencing tables",
    "describe.indexes": "indexes:",
    "kind.r": "table",
    "kind.p": "partitioned table",
    "kind.v": "view",
    "kind.m": "materialized view",
    "kind.f": "foreign table",
    "estimate.unknown": "rows unknown (never analyzed)",
    "estimate.empty_or_unknown": "empty or never analyzed",
    "estimate.rows.one": "~{count} row",
    "estimate.rows.other": "~{count} rows",
    "estimate.scaled": "~{amount} rows",
    "estimate.thousands": "{value}k",
    "estimate.millions": "{value}M",
    "estimate.billions": "{value}B",
    "rows.count.one": "({count} row)",
    "rows.count.other": "({count} rows)",
    "rows.more.one": "({count} row shown, there are more: narrow the query with WHERE, ORDER BY or LIMIT)",
    "rows.more.other": "({count} rows shown, there are more: narrow the query with WHERE, ORDER BY or LIMIT)",
    "rows.heavy": (
        "the rest is not read: the rows are large, and at most {limit} of data is read at once. "
        "Select fewer or shorter columns, or narrow the query with WHERE or LIMIT."
    ),
    "plan.more": "... plan longer than {limit} lines",
    "budget.notice": (
        "… answer cut to {budget} characters: {shown} of {total} lines shown. "
        "Narrow the request (one schema or table, fewer columns or rows) to see the rest."
    ),
    # Connection settings and failures.
    "db.not_configured": "not configured: {error}",
    "db.settings_invalid": (
        "Connection settings are invalid: {error}. Fix the env block of the pg server entry in the agent settings."
    ),
    "db.no_os_user": (
        "PGUSER is not set and the OS user name is not available either: {error}. Set PGUSER to the role to log in as."
    ),
    "db.bad_sslmode": "PGSSLMODE={value!r} is not one of {choices}",
    "db.not_a_number": "{name}={value!r} is not a number",
    "db.ports_mismatch": (
        "PGPORT={value!r} lists {ports} ports for {hosts} hosts: give one port for all of them, or one for each"
    ),
    "db.every_host_failed": "None of the hosts let the login in. {failures}",
    "db.lost": "Lost the connection to {target}: {error}",
    "db.busy": "{target} is still running a statement of an earlier call that ran out of time; ask again.",
    "db.session_setup": "Connected, but could not set up a read-only session: {error}",
    "db.password_unset": "the server asks for a password and none is set",
    "db.password": (
        "Login as {user!r} failed: {detail}. Set the password with `{command}` in a terminal. "
        "Never paste it into the chat."
    ),
    "db.refused": (
        "Nothing accepts connections at {where}. Check PGHOST and PGPORT, and that the database is reachable "
        "from this machine (VPN?)."
    ),
    "db.unresolved": "Host {host!r} cannot be resolved. Check PGHOST.",
    "db.timeout": "Connecting to {where} timed out. The host may be behind a firewall or a VPN.",
    "db.unreachable": "{where} is unreachable from this machine: {error}. Connect the VPN and check PGHOST.",
    "db.dropped": (
        "{where} accepted the connection, then closed it during the login of {user!r} without saying why. "
        "Usually a wrong password or pg_hba.conf: set the password again with `{command}`, then ask the DBA."
    ),
    "db.no_database": "Database {database!r} does not exist at {where}. Check PGDATABASE.",
    "db.login_refused": (
        "The server refused the login for {user!r}: {detail}. Check the role and pg_hba.conf with the DBA."
    ),
    "db.tls": "TLS with {where} failed: {detail}. Check PGSSLMODE and PGSSLROOTCERT.",
    "db.cannot_connect": "Cannot connect to {target}: {detail}",
    "db.server_error": "{message} (SQLSTATE {code})",
    "db.server_hint": "{text}. Hint: {hint}",
    # The read-only SQL check.
    "sql.summary": "SELECT, WITH ... SELECT, VALUES, TABLE, EXPLAIN and SHOW",
    "sql.empty": "query must be a non-empty string with one SQL statement",
    "sql.only_comments": "The query has no statement, only comments.",
    "sql.one_statement": "Send one statement per call: the query has ';' between statements.",
    "sql.not_allowed": (
        "{word} is not allowed: this server only reads, so tell the user the change cannot be made here. "
        "Read-only statements: {allowed}."
    ),
    "sql.not_allowed_other": "This statement is not allowed: this server only reads. Read-only statements: {allowed}.",
    "sql.explain": "EXPLAIN is allowed only for SELECT, WITH ... SELECT, VALUES and TABLE.",
    "sql.forbidden_word": (
        "{word} is not allowed: {reason}. This server only reads: tell the user the change cannot be made here."
    ),
    "sql.row_locks": "Row locks (FOR SHARE, FOR KEY SHARE) are not allowed: they block other sessions.",
    "sql.function": "Function {name}() is not allowed: {reason}.",
    "sql.unterminated_dollar": "Unterminated dollar-quoted string.",
    "sql.unterminated_comment": "Unterminated /* comment.",
    "sql.unterminated_quote": "Unterminated {quote} quote.",
    "sql.unicode_identifier": (
        'Identifiers written as U&"..." are not allowed: write the name as it is, in double quotes if it needs them.'
    ),
    "sql.word.insert": "INSERT changes data",
    "sql.word.update": "UPDATE changes data, and FOR UPDATE locks rows",
    "sql.word.delete": "DELETE changes data",
    "sql.word.merge": "MERGE changes data",
    "sql.word.into": "SELECT ... INTO creates a table",
    "sql.reason.ends_session": "it ends another session",
    "sql.reason.cancels_query": "it cancels another session's query",
    "sql.reason.settings": "it changes session settings",
    "sql.reason.unseen_sql": "it runs SQL text this check never saw",
    "sql.reason.unseen_cursor": "it reads a cursor this check never saw",
    "sql.reason.reads_files": "it reads files on the database server",
    "sql.reason.inspects_files": "it inspects files on the database server",
    "sql.reason.writes_files": "it writes files on the database server",
    "sql.reason.lists_files": "it lists files on the database server",
    "sql.reason.large_objects": "it changes large objects",
    "sql.reason.administers": "it administers the server",
    "sql.reason.signals": "it signals another session",
    "sql.reason.wal": "it writes to the WAL",
    "sql.reason.catalog": "it changes the catalog",
    "sql.reason.wakes": "it wakes other sessions",
    "sql.reason.sequence": "it changes a sequence",
    "sql.reason.sleeps": "it holds the connection doing nothing",
    "sql.reason.dblink": "it opens a separate connection that this server's read-only mode does not cover",
    "sql.reason.resets_stats": "it resets statistics",
    "sql.reason.replication": "it controls replication",
    "sql.reason.advisory": "advisory locks outlive the query and block other sessions",
    "sql.reason.slots": "it changes replication slots",
    # Many stands in one server entry (ADR 0006).
    "stands.instructions": (
        "This server reaches many stands. status lists them, list_schemas shows the schemas of one. Every "
        "tool takes stand; reading data also takes schema, whose login the server uses; database only when "
        "the schema is in several databases of the stand. search_schema and run_select take stands instead of "
        "stand for several stands in one call; compare_schema compares one schema on two stands."
    ),
    "stands.status_note": "With stand it also checks that stand.",
    "tool.list_schemas.title": "List schemas",
    "tool.list_schemas.description": "Databases of a stand and their schemas; call it first on a new stand.",
    "argument.stand": "One of the stands: {stands}.",
    "argument.stands": 'Instead of stand: "dev*" or "dev1,dev2", at most {limit}.',
    "argument.stand_status": "Stand to check; omit for the list.",
    "argument.database": "Only when the schema is in several databases.",
    "argument.schema_data": "Schema whose login runs the query; names resolve in it.",
    "argument.schema_stand": "One schema; omit for the whole stand.",
    "status.stands": "stands: {count} ({stands}), connections in the registry: {connections}",
    "status.registry": "registry: {files}",
    "status.limits_stands": (
        "limits: list_tables returns at most {tables} entries per database, answers are cut at {budget} "
        "characters, at most {connections} connections stay open, stands covers at most {many} stands per call"
    ),
    "status.stand_hint": "pass stand to status to check that stand's connection",
    "status.checked_with": "checked with {label}",
    "stands.no_stand_argument": "Pass {argument}, one of: {stands}.",
    "stands.unknown": "No stand {stand!r} in the registry. Stands: {stands}.",
    "stands.unknown_similar": "No stand {stand!r} in the registry. Similar: {similar}.",
    "stands.no_stand_or_stands": (
        'Pass stand, one of: {stands}; or stands for several at once, e.g. "dev1,dev2" or "dev*".'
    ),
    "stands.bad_stands_argument": (
        'stands must be stand names separated by commas or a pattern, e.g. "dev1,dev2" or "dev*". Stands: {stands}.'
    ),
    "stands.one_or_many": "Pass either stand or stands, not both.",
    "stands.no_match": "No stand matches {pattern!r}. Stands: {stands}.",
    "stands.too_many.one": (
        "{patterns!r} means {count} stand ({stands}), and one call covers at most {limit}. "
        "Narrow the pattern or name up to {limit} stands separated by commas."
    ),
    "stands.too_many.other": (
        "{patterns!r} means {count} stands ({stands}), and one call covers at most {limit}. "
        "Narrow the pattern or name up to {limit} stands separated by commas."
    ),
    "stands.out_of_time": (
        "{stands}: no answer within the {budget} seconds of the call; ask about them in another call."
    ),
    "stands.no_rows": "no rows on {stands}",
    "stands.no_matches": "nothing matches on {stands}",
    "stands.no_schema_argument": (
        "Pass schema: on stand {stand} data is read in the schema you name, with its login. Its schemas: {schemas}."
    ),
    "stands.unknown_schema": (
        "Stand {stand} has no schema {schema!r} that the server has a login for. Its schemas: {schemas}."
    ),
    "stands.any_schema": "any schema of {databases}: list_schemas shows them",
    "stands.whole_databases": "any schema of {databases}, passed with database",
    "stands.schema_in_whole_databases": (
        "Schema {schema!r} is not in the registry of {stand}, and its databases {databases} are each read as a "
        "whole with one login. Pass database to say which one holds it."
    ),
    "stands.more_schemas": "{names} and more, {count} in all",
    "stands.no_readable_schemas": "no schema with tables that {login} can read",
    "stands.more_names": "{names} and more, {count} in all: list_schemas shows them",
    "stands.more_stands": "{names} and more, {count} in all: status lists them",
    "stands.ask_every": 'To look on every stand, call again with stands: "*" in place of stand.',
    "stands.ask_several": (
        "To look on several stands in one call, pass stands in place of stand: a list or a pattern, "
        "at most {limit} stands."
    ),
    "stands.elsewhere": "Schema {schema} is on {stands} as well; pass stands to ask up to {limit} stands in one call.",
    "stands.unknown_schema_similar": (
        "Stand {stand} has no schema {schema!r} that the server has a login for. Similar: {similar}."
    ),
    "stands.schema_in_databases": (
        "Schema {schema!r} exists in several databases of {stand}: {databases}. Pass database to pick one."
    ),
    "stands.schema_elsewhere": (
        "Schema {schema!r} of {stand} is in {databases}, not in {database!r}. Pass one of those as database."
    ),
    "stands.unknown_database": "Stand {stand} has no database {database!r} in the registry. Databases: {databases}.",
    "stands.table_in_several": "{name!r} exists in several schemas of {stand}: {options}. Pass schema to pick one.",
    "stands.no_tables": "No tables or views in {schemas}: these schemas are empty or missing in this database.",
    "stands.table_not_found": (
        "No table or view {name!r} in the schemas of {stand} the server can read. Call search_schema or list_schemas."
    ),
    "stands.table_elsewhere": (
        "{error} In this database a table of that name is in schema {schemas}: call again with that schema."
    ),
    "stands.unreadable": "cannot read the stands registry {path}: {error}",
    "stands.bad_line": "{path}: {problem}",
    "stands.line": "line {number} is neither [section] nor key=value",
    "stands.no_host": "stand connection {name} in {path} has no host, skipped",
    "stands.bad_number": "stand connection {name} in {path} has {option}={value!r}, not a number, skipped",
    "stands.bad_hosts": "stand connection {name} in {path}: {problem}, skipped",
    "stands.none_found": (
        "PG_EXPLORER_MCP_STANDS is set, but no stands were found in {files}; working with the PG* settings; "
        "install.py import brings the stands in from DBeaver, DataGrip or a pg_service.conf file"
    ),
    "stands.more_warnings": "... and {count} more problems in the stands registry",
    # compare_schema: one schema on two stands.
    "tool.compare_schema.title": "Compare a schema",
    "tool.compare_schema.description": (
        "How one schema differs between two stands, or between stand_a and several (stands): tables, columns, "
        "constraints, indexes. Data is not read."
    ),
    "argument.stand_a": "First stand.",
    "argument.stand_b": "Second stand.",
    "argument.schema_compare": "Schema to compare.",
    "compare.header": "{a}  vs  {b}",
    "compare.only_on": "only on {stand}:",
    "compare.differ": "differ:",
    "compare.same": "identical: {tables}, {columns}",
    "compare.tables.one": "{count} table",
    "compare.tables.other": "{count} tables",
    "compare.columns.one": "{count} column",
    "compare.columns.other": "{count} columns",
    "compare.constraint": "{table}: constraint {name}",
    "compare.index": "{table}: index {name}",
    "compare.only_here": "{what} only on {stand}: {definition}",
    "compare.same_stand": "stand_a and stand_b are both {stand!r}. Pass two different stands.",
    "argument.stands_compare": (
        'Instead of stand_b: several stands against stand_a, "dev*" or "dev1,dev2", at most {limit}.'
    ),
    "compare.many_header": "{a}  vs  {count} stands:",
    "compare.like": "same as {a}",
    "compare.summary": "tables only on {a}: {only_a}, only here: {only_b}, differences: {differ}",
    "compare.totals": "same as {a}: {same}; different: {differ}; not checked: {skipped}",
    "compare.b_or_stands": "Pass either stand_b or stands, not both.",
    "compare.need_b": "Pass stand_b, or stands for several stands at once.",
    "compare.no_others": "{pattern!r} names only {stand!r}, the reference itself. Name other stands.",
    "compare.no_schema": (
        "Stand {stand} has no schema {schema!r} in database {database}: the registry lists it, but the database "
        "does not have it. Nothing to compare."
    ),
    "stands.readable_by_others": "{path} holds a password, and other users can read it: chmod 600 {path}",
    "stands.password_in_registry": (
        "{path} holds a password in clear text: move it into the password store with {command} and drop the line"
    ),
    "stands.reload_kept": (
        "the stands registry changed ({files}), but no stands could be read from it: keeping the stands read before"
    ),
    # install.py import
    "install.help.import": (
        "bring stand connections from DBeaver, DataGrip or a pg_service.conf file into pg-explorer-mcp"
    ),
    "install.help.source": (
        "where the connections come from: dbeaver, datagrip (and the other JetBrains IDEs) or pg-service"
    ),
    "install.help.file": "the pg_service.conf file to read (for pg-service)",
    "install.help.workspace": "DBeaver's folder with data-sources.json (default: the usual place for this OS)",
    "install.help.project": (
        "for datagrip: a JetBrains project to read as well (always read: the global data sources of the IDEs "
        "and DataGrip's projects in ~/DataGripProjects)"
    ),
    "install.help.write": (
        "write the registry, keep the passwords in the password store and register pg-stands; without it, only show"
    ),
    "install.help.password": (
        "put a password into the password store: for this database, or with --stand and --schema for a stand's login"
    ),
    "install.help.host": "the database host; PGHOST of the shell when left out",
    "install.help.port": "the port; PGPORT of the shell when left out",
    "install.help.database": (
        "the database; PGDATABASE of the shell when left out; with --stand, the database of the schema when "
        "its name repeats"
    ),
    "install.help.user": "the role; PGUSER of the shell when left out",
    "install.help.stand": "a stand of the registry: the password is for the login of its --schema there",
    "install.help.schema": "the schema of the stand whose login the password is for",
    "install.help.move": (
        "take the password from the password file instead of typing it, and remove the lines of this login there"
    ),
    "install.password_prompt": "Password for {login}: ",
    "install.password_again": "Once more, to be sure: ",
    "install.password_differ": "the two entries differ: nothing was written",
    "install.password_empty": "the password is empty: nothing was written",
    "install.password_saved": "the password of {login} is in the password store ({store})",
    "install.password_needs_terminal": (
        "this command asks for the password: run it in a terminal, not through the agent"
    ),
    "install.password_login": (
        "name the login with --host, --port, --database and --user, or with --stand and --schema; "
        "or set PGHOST in the shell"
    ),
    "install.locked": (
        "another command of pg-explorer-mcp is writing these files and did not finish in {seconds} seconds. "
        "Nothing was written: try again when it has."
    ),
    "install.no_store": (
        "this system has no password store the server can use: the password can only come from PGPASSWORD"
    ),
    "install.nothing_to_move": "the password file has no line for {login}: nothing to move",
    "install.secret_tool_missing": (
        "To keep passwords in the keyring of the desktop, install the secret-tool utility: "
        "`sudo apt install libsecret-tools` (Debian, Ubuntu), `sudo dnf install libsecret` (Fedora, RHEL)."
    ),
    "install.password_moved": (
        "{count} line(s) of the password file moved into the password store; the old file is kept as {backup}"
    ),
    "install.help.prune": "with --write: replace the registry instead of adding to it",
    "install.help.stand_pattern": (
        "regular expression that finds the stand in a folder, connection name or host (default: {pattern}); "
        "a connection it matches nowhere takes its own name as the stand"
    ),
    "import.unreadable": "cannot read {path}: {error}",
    "import.bad_pattern": "the stand pattern {pattern!r} is not a regular expression: {error}",
    "import.duplicate": "the same stand, database and user as {other!r}: [{name}] is already taken",
    "import.no_host": "no host",
    "import.no_database": "no database",
    "import.no_user": "no user: pg-explorer-mcp reads a schema with the login of the same name",
    "import.no_stand": "no stand: the pattern matched nothing, and the name has no Latin letters to be one",
    "import.bad_name": "{part!r} cannot be a part of a section name (letters, digits, _ $ - only)",
    "import.ssh_tunnel": "through an SSH tunnel via {server}: pg-explorer-mcp opens no tunnels",
    "import.ssh_tunnel_unnamed": "through an SSH tunnel: pg-explorer-mcp opens no tunnels",
    "import.reading": "reading {source}",
    "import.preview_header": "{count} connections go into {registry}:",
    "import.preview_named": "stand from the connection name",
    "import.preview_no_password": "no saved password: put it in with `{command}`",
    "import.preview_passwords": "{count} passwords go into the password store ({where})",
    "import.passwords_stored": "{count} passwords are in the password store ({store})",
    "import.no_store": (
        "this system has no password store the server can use, so the passwords of the import would go "
        "nowhere: nothing was written"
    ),
    "import.passwords_not_stored": (
        "the passwords did not go into the password store ({error}), and the registry is as it was: nothing was written"
    ),
    "import.preview_skipped": "left out: {count}",
    "import.nothing": "nothing to import",
    "import.dry_run": (
        "This was a preview, nothing was written. Add --write to write the files and register pg-stands."
    ),
    "import.cannot_write": "cannot write {path}: {error}. Nothing was changed.",
    "import.cannot_place": "cannot replace {path}: {error}. It is left as it was.",
    "import.written": "written {path}",
    "import.written_backup": "written {path}; the old file is kept as {backup}",
    "import.no_dbeaver": (
        "DBeaver's connections were not found on this machine; pass --workspace with the folder that holds "
        "data-sources.json"
    ),
    "import.need_file": "pg-service needs the file to read: install.py import pg-service ~/.pg_service.conf",
    "import.no_datagrip": (
        "no data sources of DataGrip or another JetBrains IDE were found on this machine; pass --project with "
        "the folder of the project that has them"
    ),
    "import.found_dbeaver": "DBeaver connections found in {path}.",
    "import.found_datagrip": "Data sources of DataGrip or another JetBrains IDE found in {paths}.",
    "import.offer": "{where} Show what an import would bring into pg-explorer-mcp? [y/N] ",
    "import.offer_hint": "To import them, run:",
    "import.found": "{where} To see what an import would bring into pg-explorer-mcp: {command}",
    # install.py export
    "export.help": "add the stand connections to a database tool: DBeaver, DataGrip, pgAdmin, psql, VS Code",
    "export.help.tool": (
        "the tool: dbeaver, datagrip (and the other JetBrains IDEs), pgadmin, pg-service (psql, pgcli), "
        "vscode-pgsql or sqltools"
    ),
    "export.help.stands": "the stands to export: names or patterns separated by commas (default: all)",
    "export.help.write": "write the files; without it, only show what would be written",
    "export.help.project": (
        "for datagrip: the project folder to add the data sources to; close the project in the IDE first "
        "(default: {path})"
    ),
    "export.help.editor": "for vscode-pgsql and sqltools: the editor whose user settings get the connections",
    "export.no_stands": (
        "no stands to export: import them first (install.py import) or check PG_EXPLORER_MCP_STANDS_FILE"
    ),
    "export.no_match": "no stands match {patterns}; the registry has {stands}",
    "export.no_dbeaver": (
        "DBeaver's connections were not found on this machine; pass --workspace with the folder that holds "
        "data-sources.json"
    ),
    "export.not_a_folder": "{path} is not a folder",
    "export.no_editor": "the settings of {editor} were not found in {path}: is it installed?",
    "export.unreadable": "cannot read {path}: {error}. Nothing was changed.",
    "export.not_json": (
        "{path} is not plain JSON (comments?), so it is left alone. Merge this into it by hand:\n{snippet}"
    ),
    "export.not_a_list": "{setting} in the editor's settings is not a list. Nothing was changed.",
    "export.preview.one": "{tool}: {count} connection ({stands}) goes into:",
    "export.preview.other": "{tool}: {count} connections ({stands}) go into:",
    "export.present_dbeaver": "left out, already in DBeaver with the same host, port, database and user: {count}",
    "export.present_service": "left out, already in {path}: {count}",
    "export.nothing_new": "{tool} has all of these connections already; nothing to write",
    "export.dry_run": "This was a preview, nothing was written. Add --write to write the files.",
    "export.cannot_place": "cannot replace {path}: {error}. It is left as it was.",
    "export.taken_back": "The files written before it were put back as they were: nothing was written.",
    "export.help.pgpass": (
        "also write the passwords of these connections into the libpq password file, in clear: for psql, "
        "which reads no other store"
    ),
    "export.pgpass_written": (
        "{count} passwords are in {path}, in clear, for psql and pgAdmin; {missing} of these connections had "
        "none in the password store."
    ),
    "export.pgpass_nothing": (
        "no password of these connections is in the password store: {path} is left as it is ({missing} connections)"
    ),
    "export.next_dbeaver": (
        "Restart DBeaver: the connections are in a folder per stand. DBeaver asks for each password once and "
        "keeps it itself: the password store of the server is not DBeaver's to read."
    ),
    "export.next_datagrip": (
        "Open the folder {path} as a project in DataGrip or another JetBrains IDE (File | Open), or reopen the "
        "project if it is open: the data sources are grouped by stand. The IDE asks for each password once and "
        "keeps it itself: the password store of the server is not the IDE's to read."
    ),
    "export.next_pgadmin": (
        "In pgAdmin: Tools | Import/Export Servers, Import, the file {path}. The servers are grouped by stand. "
        "pgAdmin asks for each password once; `install.py export pgadmin --write --pgpass` writes them into "
        "{passfile}, in clear, where psql reads them too."
    ),
    "export.next_pg_service": (
        'Connect with psql "service={service}" or pgcli "service={service}": the schema comes first on the search '
        "path. psql asks for each password, unless `--pgpass` wrote them into the password file."
    ),
    "export.next_vscode_pgsql": (
        "Reload the editor window: the connections are in the PostgreSQL view, a group per stand. The extension "
        "cannot read the password file: it asks for each password once and keeps it in the system keychain."
    ),
    "export.next_sqltools": (
        "Reload the editor window: the connections are in SQLTools, a group per stand. SQLTools asks for each "
        "password once and keeps it in its settings."
    ),
    "export.offer": "Found {tools}. Add the stand connections there ({count})? [y/N] ",
    "export.offer_hint": "To add them later:",
    # install.py
    "install.description": "Register the pg-explorer-mcp server in the agent's settings and check it.",
    "install.help.client": "the agent or editor to register the server with (default: gigacode)",
    "install.help.print": "print the entry and where it goes instead of registering it",
    "clients.where_file": "for {client}, add this to {path}:",
    "clients.where_paste": (
        "{client} keeps its servers in the IDE: Settings | Tools | AI Assistant | Model Context Protocol (MCP) | "
        "Add, then paste this into the JSON configuration field:"
    ),
    "clients.offer": "Also found {clients}. Register {name} there too? [y/N] ",
    "clients.offer_hint": "To register {name} there later: {command}",
    "install.help.check": "only start the server and call status; change nothing",
    "install.help.profile": "tools for this group: schema, explore (default) or analyst (adds run_select)",
    "install.help.lang": "language of the server and of this script: en or ru (default: from the system locale)",
    "install.help.name": "register a further database as pg-NAME next to pg (lowercase letters, digits, hyphens)",
    "install.bad_name": "{name!r} cannot be a server name: use lowercase letters, digits and hyphens, at most 30",
    "install.old_python": "pg-explorer-mcp needs Python {need} or newer, this is {have}",
    "install.backup": "backup of the old settings: {path}",
    "install.not_json": "{path} is not plain JSON (comments?). Merge this into it by hand:\n{snippet}",
    "install.registered": "registered MCP server {name!r} in {path}",
    "install.did_not_run": "the server did not run: {error}",
    "install.no_answer": "the server did not answer as expected:",
    "install.protocol": "protocol {version}",
    "install.next": "next: {client} extensions link {path}",
    "install.old_extension": (
        "{path} still holds the extension linked as pg-mcp before 0.8.0: if that command says it is installed"
        " already, delete the folder and run the command again"
    ),
    "install.restart": "then restart the agent so it starts the server with the new settings",
}

RU: dict[str, str] = {
    "tool.db_health.title": "Здоровье базы",
    "tool.db_health.description": (
        "Первичная диагностика по каталогу: размеры, обслуживание, буферы, кандидаты среди индексов и запас "
        "sequences. Без мониторинговых ролей и расширений. Находки — факты для проверки, не диагноз; "
        "недоступные проверки указаны."
    ),
    "health.intro": (
        "Диагностика по каталогу: данные для расследования, не полный диагноз и не гарантия здоровья базы."
    ),
    "health.scope": (
        "Область: разрешённые объекты, схема={schema}; физические партиции отдельно, без итогов по родителям."
    ),
    "health.limits": (
        "Счётчики накопительные: даты сброса объектов и период наблюдения могут быть неизвестны; uptime не "
        "равен их возрасту. При track_counts=off выводы об использовании ненадёжны. На реплике активность "
        "локальная. NULL — неизвестно, не ноль. Без оценки bloat и автоматического исправления."
    ),
    "health.checks": (
        "Сбор (ok=собрано, limited=есть ещё, unavailable=ошибка, not_completed=не завершено; "
        "не оценка здоровья): {checks}"
    ),
    "health.context": "Контекст сбора:",
    "health.cache": "Счётчики буферов (таблицы/индексы отдельно; без кеша ОС и TOAST; без обращений доля NULL):",
    "health.maintenance": (
        "Обслуживание (сначала наибольшие оценки dead tuples; старые/NULL даты сами по себе не доказывают проблему):"
    ),
    "health.unused": (
        "Индексы без наблюдавшихся сканирований (перед рассмотрением удаления проверить нагрузку, реплики и "
        "зависимости):"
    ),
    "health.duplicates": (
        "Кандидаты с эквивалентными определениями (protected — ограничения или replica identity; размеры не "
        "означают объём освобождаемого места):"
    ),
    "health.sequences": (
        "Запас sequences (сначала наименьший известный запас; неизвестные посчитаны; "
        "кеш даёт нижнюю оценку; CYCLE не означает исчерпание):"
    ),
    "health.sizes": "Крупнейшие физические объекты (таблица включает TOAST; индексы отдельно):",
    "health.empty": "  Подходящих объектов в этой области нет; это не подтверждает здоровье базы.",
    "health.more": "  Показано {limit} записей; есть другие. Уточните схему для дальнейшей проверки.",
    "health.unavailable": "  Проверка недоступна (SQLSTATE {code}); остальные проверки продолжаются.",
    "health.budget": "  Бюджет времени запросов исчерпан; эта и оставшиеся проверки не завершены.",
    "health.disconnected": "  База недоступна; эта и оставшиеся проверки не завершены.",
    "server.instructions": (
        "Доступ только на чтение к одной базе PostgreSQL: добавить, изменить или удалить через него ничего "
        "нельзя, поэтому от таких просьб отказывайтесь, а не просите пользователя их подтвердить. Сначала "
        "вызовите status: он покажет базу, роль, "
        "инструменты этого профиля и действующие лимиты. Затем, прежде чем запрашивать данные, изучите "
        "структуру: list_tables — для обзора, search_schema — чтобы найти таблицы и колонки по имени или "
        "комментарию в большой базе, describe_table — для подробностей. Отвечайте пользователю на том языке, "
        "на котором он пишет."
    ),
    "number.decimal": ",",
    "glossary.unreadable": "Глоссарий {path} не читается: {error}",
    "glossary.entries.one": "{count} запись",
    "glossary.entries.few": "{count} записи",
    "glossary.entries.many": "{count} записей",
    "status.glossary": "глоссарий: {entries} из {path}",
    "search.glossary": "из глоссария:",
    "queries.unreadable": "Файл сохранённых запросов {path} не читается: {error}",
    "queries.refused": "Запрос {name} не взят: {message}",
    "queries.not_rows": (
        "Запрос {name} не взят: сохранить можно только запрос, возвращающий строки (SELECT, WITH, VALUES, TABLE)"
    ),
    "queries.unknown": "Нет сохранённого запроса {name!r}. Сохранены: {known}.",
    "queries.answer": "{name}: {description}",
    "queries.entries.one": "{count} запрос",
    "queries.entries.few": "{count} запроса",
    "queries.entries.many": "{count} запросов",
    "status.queries": "сохранённые запросы: {entries} из {path}",
    "tool.status.title": "Состояние подключения",
    "tool.status.description": (
        "Сервер только читает: база, роль, профиль и лимиты. Вызывайте первым и когда инструмент сообщает о "
        "проблеме с подключением: в ответе сказано, что исправить."
    ),
    "tool.list_tables.title": "Список таблиц",
    "tool.list_tables.description": (
        "Таблицы, представления и внешние таблицы, доступные роли, с оценкой числа строк и комментариями. Не "
        "больше {limit}; чтобы сузить, передайте schema."
    ),
    "tool.list_tables.schema": "Показать объекты только этой схемы; без него — все схемы.",
    "tool.search_schema.title": "Поиск по схеме",
    "tool.search_schema.description": (
        "Находит таблицы, представления и колонки по фрагменту имени или комментария; в большой базе — вместо "
        "листания list_tables. Не больше {limit} совпадений."
    ),
    "tool.describe_table.title": "Описание таблицы",
    "tool.describe_table.description": (
        "Колонки с типами, NOT NULL, значениями по умолчанию и комментариями; ключи, ссылающиеся таблицы, индексы."
    ),
    "tool.sample_rows.title": "Примеры строк",
    "tool.sample_rows.description": (
        "Несколько строк таблицы или представления, все колонки или выбранные. По умолчанию {default}, не "
        "больше {limit}, в произвольном порядке."
    ),
    "tool.explain_query.title": "План запроса",
    "tool.explain_query.description": (
        "План PostgreSQL для одного запроса на чтение, переданного без EXPLAIN; запрос не выполняется."
    ),
    "tool.explain_query.description_analyze": (
        "План PostgreSQL для одного запроса на чтение, переданного без EXPLAIN; с analyze запрос выполняется "
        "в транзакции только на чтение, и в плане видно реальное время."
    ),
    "tool.run_saved_query.title": "Выполнить сохранённый запрос",
    "tool.run_saved_query.description": (
        "Один из запросов, записанных группой в queries.conf, по имени; неизвестное имя перечисляет их. "
        "Не больше {limit} строк. Когда имя подходит, предпочти его run_select."
    ),
    "argument.saved_query": 'Имя сохранённого запроса, например "orders_by_status".',
    "error.saved_query_name": "name должен быть непустой строкой",
    "tool.run_select.title": "Выполнить запрос на чтение",
    "tool.run_select.description": (
        "Одна команда только на чтение: SELECT, WITH, VALUES, TABLE, EXPLAIN или SHOW. Возвращает не больше "
        "{limit} строк, поэтому отбирайте их через WHERE и LIMIT. Данные изменить нельзя: от таких просьб "
        "отказывайтесь."
    ),
    "argument.table": '"orders" или "sales.orders".',
    "argument.schema": "Схема, в которой искать; без неё — все доступные схемы.",
    "argument.columns": 'Колонки, например "id, total"; без них — все.',
    "argument.limit": "Сколько строк, от 1 до {limit}. По умолчанию {default}.",
    "argument.query": "Одна SQL-команда.",
    "argument.text": 'Фрагмент имени или комментария, например "заказ".',
    "argument.analyze": "Выполнить запрос, чтобы увидеть реальное время.",
    "tool.schema_diagram.title": "Нарисовать схему",
    "tool.schema_diagram.description": (
        "Диаграмма erDiagram в Mermaid: таблицы схемы с ключами и внешними ключами или одна таблица с "
        "соседями. Покажите её пользователю в блоке ```mermaid."
    ),
    "argument.schema_diagram": "Схема для рисунка; вместе с table — её схема.",
    "argument.schema_diagram_stand": "Схема для рисунка, под её учёткой.",
    "argument.table_diagram": (
        '"orders" или "sales.orders": она с таблицами, на которые ссылается и которые ссылаются на неё.'
    ),
    "argument.depth": "Вместе с table: сколько внешних ключей вокруг, от 0 до {limit}. По умолчанию {default}.",
    "argument.columns_diagram": "keys (по умолчанию), all (с комментариями) или none.",
    "diagram.need_schema": (
        "Передайте schema, чтобы нарисовать схему, или table — таблицу с соседями. "
        "Схемы с доступными таблицами: {visible}."
    ),
    "diagram.columns_mode": 'columns должно быть "keys", "all" или "none"',
    "diagram.summary": "{what}: {tables}, {relationships}",
    "diagram.of_schema": "схема {schema}",
    "diagram.of_table": "{table} и соседи не дальше {hops}",
    "diagram.of_table_alone": "{table} без соседей",
    "diagram.hops.one": "{count} внешнего ключа",
    "diagram.hops.few": "{count} внешних ключей",
    "diagram.hops.many": "{count} внешних ключей",
    "diagram.tables.one": "{count} таблица",
    "diagram.tables.few": "{count} таблицы",
    "diagram.tables.many": "{count} таблиц",
    "diagram.relationships.one": "{count} связь",
    "diagram.relationships.few": "{count} связи",
    "diagram.relationships.many": "{count} связей",
    "diagram.columns_cut": (
        "колонки опущены: с ними диаграмма не уместилась бы в ответ; передайте table и depth, чтобы нарисовать часть"
    ),
    "diagram.keys_cut": "только таблицы и связи: даже ключи не уместились бы в ответ",
    "diagram.too_big": (
        "Диаграмма не умещается в {budget} символов даже без колонок: {tables}, {relationships}. "
        "Передайте table с depth, чтобы нарисовать часть."
    ),
    "status.version": "pg-explorer-mcp {version} на Python {python}, установлен в {path}",
    "status.name": "имя сервера: {name}",
    "status.read_only": (
        "доступ: только чтение. Добавить, изменить или удалить данные через этот сервер нельзя: от таких "
        "просьб отказывайтесь, а не просите пользователя их подтвердить."
    ),
    "status.target": "адрес: {target}",
    "status.profile": "профиль: {profile} ({tools})",
    "status.language": "язык: {language}",
    "status.query_log": "журнал запросов: {path}",
    "status.query_log_off": "журнал запросов: выключен",
    "status.query_log_problem": "журнал запросов: {path}, запись не удалась: {problem}",
    "querylog.relative": "путь должен быть абсолютным",
    "status.warning": "предупреждение: {warning}",
    "status.unavailable": "база: недоступна. {reason}",
    "status.connected": "база: подключено к {database} под ролью {user}, PostgreSQL {version}",
    "status.limits": (
        "лимиты: только чтение = {read_only}, таймаут запроса = {timeout}, list_tables возвращает не больше "
        "{tables} записей, ответы обрезаются до {budget} символов"
    ),
    "status.password_store": "хранилище паролей: {store}",
    "status.password_store_off": "хранилище паролей: выключено ({variable})",
    "status.password_store_none": (
        "хранилище паролей: на этой системе его нет, пароль берётся из PGPASSWORD или файла паролей"
    ),
    "status.password_from": "пароль: из {source}",
    "status.password_unset": "пароль: не задан. Положите его в хранилище паролей: {command}",
    "passwords.keychain": "связка ключей macOS (запись pg-explorer-mcp/passwords)",
    "passwords.the_store": "хранилища паролей",
    "passwords.the_environment": "переменной PGPASSWORD",
    "passwords.the_registry": "строки password= реестра",
    "passwords.reading": "чтение записи",
    "passwords.writing": "запись паролей",
    "passwords.removing": "удаление записи",
    "passwords.store_unreadable": "хранилище паролей не читается: {error}",
    "passwords.clear_text": (
        "пароль лежит в {path} открытым текстом: перенесите его в хранилище паролей командой {command} --move"
    ),
    "passwords.keychain_error": "связка ключей не ответила: {error}",
    "passwords.keychain_timeout": (
        "утилита связки ключей не ответила вовремя ({operation}, {seconds} с). Связка может быть заперта "
        "или спрашивать разрешение: разблокируйте её и повторите."
    ),
    "passwords.keychain_unstarted": "не удалось запустить утилиту связки ключей ({operation}): {error}",
    "passwords.not_ours": "в связке ключей под именем {service}/{account} лежит чужая запись: {error}",
    "passwords.dpapi": "файл {path}, запечатанный DPAPI для этой учётной записи Windows",
    "passwords.dpapi_error": (
        "файл паролей {path} не читается или не записывается: {error}. Он запечатан для той учётной "
        "записи Windows, которая его создала."
    ),
    "passwords.secret_service": "связка ключей рабочего стола, запись {service}/{account} (Secret Service)",
    "passwords.keyring_error": "связка ключей не ответила: {error}",
    "passwords.keyring_timeout": (
        "утилита связки ключей не ответила вовремя ({operation}, {seconds} с). Связка может быть заперта "
        "и ждать, пока рабочий стол спросит её пароль."
    ),
    "passwords.keyring_unstarted": "не удалось запустить утилиту связки ключей ({operation}): {error}",
    "passwords.keyring_not_ours": "в связке ключей под именем {service}/{account} лежит чужая запись: {error}",
    "passwords.keyring_missing": (
        "запись {service}/{account} в связке ключей называет поколение {generation}, а частей у него нет: "
        "пароли придётся положить заново"
    ),
    "passwords.keyring_incomplete": (
        "запись {service}/{account} в связке ключей называет поколение {generation}, а частей у него {found} "
        "из {count}: пароли придётся положить заново"
    ),
    "warning.profile": "PG_EXPLORER_MCP_PROFILE={value!r} — нет такого профиля (есть {choices}); включён {fallback!r}",
    "warning.language": "PG_EXPLORER_MCP_LANG={value!r} — нет такого языка (есть {choices}); включён {fallback!r}",
    "error.arguments": "Аргументы должны быть JSON-объектом",
    "error.unknown_arguments": "Неизвестные аргументы: {unknown}. Допустимые: {allowed}.",
    "error.missing_arguments": "Не хватает аргументов: {missing}.",
    "error.none": "нет",
    "error.schema": ("Параметр schema должен быть строкой с именем схемы; чтобы увидеть все схемы, не передавайте его"),
    "error.schema_search": (
        "Параметр schema должен быть строкой с именем схемы; чтобы искать во всех схемах, не передавайте его"
    ),
    "error.table": 'Параметр table должен быть непустой строкой, например "orders" или "sales.orders"',
    "error.columns": 'Параметр columns должен быть строкой с именами через запятую, например "id, total"',
    "error.text": 'Параметр text должен быть непустой строкой, например "заказ"',
    "error.whole_number": "Параметр {name} должен быть целым числом от {low} до {high}",
    "error.out_of_range": "Параметр {name} должен быть от {low} до {high}, а передано {number}",
    "error.flag": "Параметр {name} должен быть true или false",
    "error.no_tables": "Текущая роль не может читать ни одну таблицу в этой базе. Попросите DBA выдать права SELECT.",
    "error.no_tables_sealed": (
        "Текущая роль не может читать ни одну таблицу в этой базе. Она может делать SELECT из таблиц схем, "
        "куда ей входить нельзя ({schemas}): с правом USAGE на схему её таблицы станут доступными. Попросите "
        "DBA: GRANT USAGE ON SCHEMA <схема> TO <роль> — либо SELECT на таблицы, которые нужно читать."
    ),
    "error.no_tables_in_schema": (
        "Текущая роль не может читать ни одну таблицу в схеме {schema!r}. "
        "Схемы с таблицами, доступными для чтения: {visible}."
    ),
    "error.system_schema": (
        "Схема {schema!r} системная: list_tables и search_schema системные схемы не показывают. "
        "Схемы с таблицами, доступными для чтения: {visible}."
    ),
    "error.ambiguous": "{name!r} есть в нескольких схемах: {options}. Чтобы выбрать одну, передайте schema.",
    "error.schema_conflict": (
        "Имя {name!r} называет схему {schema!r}, а аргумент schema — {argument!r}: передайте что-то одно. "
        "Таблица не искалась."
    ),
    "error.not_found": (
        "Среди доступных для чтения нет таблицы или представления {name!r}{where}. "
        "Вызовите list_tables, чтобы увидеть, что есть."
    ),
    "error.not_found_similar": (
        "Среди доступных для чтения нет таблицы или представления {name!r}{where}. Похожие имена: {similar}."
    ),
    "error.no_schema_usage": (
        "{schema}.{name} есть, и роль может читать её, но входить в схему {schema} она не может: запрос к ней "
        "заканчивается ошибкой 42501 (permission denied). Попросите право на схему: "
        "GRANT USAGE ON SCHEMA {schema} TO <роль>."
    ),
    "error.table_elsewhere": "{error} Таблица с таким именем доступна как {tables}: укажите имя вместе со схемой.",
    "error.columns_of": "{error} Колонки таблиц запроса: {tables}.",
    "error.in_schema": " в схеме {schema!r}",
    "error.no_column": "В {relation} нет колонки {name!r}. Колонки: {columns}.",
    "error.explain_row_sources": (
        "explain_query принимает команду SELECT, WITH ... SELECT, VALUES или TABLE без EXPLAIN."
    ),
    "list.more": "... записей больше {limit}; чтобы сузить список, передайте schema",
    "list.guessed_schema": "В схеме {schema!r} нет таблиц, поэтому здесь доступные для чтения таблицы всех схем:",
    "search.nothing": (
        "Ничего не нашлось по {text!r}. Попробуйте фрагмент покороче, другое написание или list_tables."
    ),
    "search.more": "... совпадений больше {limit}; уточните фрагмент или передайте schema",
    "search.guessed_schema": "В схеме {schema!r} нет таблиц, поэтому поиск шёл по всем схемам:",
    "describe.columns": "колонки:",
    "describe.constraints": "ограничения:",
    "describe.referenced_by": "на неё ссылаются:",
    "describe.more": "... ссылающихся таблиц больше {limit}",
    "describe.indexes": "индексы:",
    "kind.r": "таблица",
    "kind.p": "секционированная таблица",
    "kind.v": "представление",
    "kind.m": "материализованное представление",
    "kind.f": "внешняя таблица",
    "estimate.unknown": "число строк неизвестно (статистику ещё не собирали)",
    "estimate.empty_or_unknown": "пусто или статистику ещё не собирали",
    "estimate.rows.one": "~{count} строка",
    "estimate.rows.few": "~{count} строки",
    "estimate.rows.many": "~{count} строк",
    "estimate.scaled": "~{amount} строк",
    "estimate.thousands": "{value} тыс.",
    "estimate.millions": "{value} млн",
    "estimate.billions": "{value} млрд",
    "rows.count.one": "({count} строка)",
    "rows.count.few": "({count} строки)",
    "rows.count.many": "({count} строк)",
    "rows.more.one": "(показана {count} строка, есть ещё: сузьте запрос через WHERE, ORDER BY или LIMIT)",
    "rows.more.few": "(показаны {count} строки, есть ещё: сузьте запрос через WHERE, ORDER BY или LIMIT)",
    "rows.more.many": "(показано {count} строк, есть ещё: сузьте запрос через WHERE, ORDER BY или LIMIT)",
    "rows.heavy": (
        "остальное не прочитано: строки крупные, за раз читается не больше {limit} данных. "
        "Выберите меньше колонок или более короткие либо сузьте запрос через WHERE или LIMIT."
    ),
    "plan.more": "... план длиннее {limit} строк",
    "budget.notice": (
        "… ответ обрезан до {budget} символов: показано строк — {shown} из {total}. "
        "Чтобы увидеть остальное, сузьте запрос: одна схема или таблица, меньше колонок или строк."
    ),
    "db.not_configured": "не настроено: {error}",
    "db.settings_invalid": (
        "Неверные настройки подключения: {error}. Исправьте блок env у сервера pg в настройках агента."
    ),
    "db.no_os_user": (
        "PGUSER не задан, а имя пользователя ОС узнать не удалось: {error}. Задайте PGUSER — роль для подключения."
    ),
    "db.bad_sslmode": "PGSSLMODE={value!r} — не один из вариантов: {choices}",
    "db.not_a_number": "{name}={value!r} — не число",
    "db.ports_mismatch": (
        "PGPORT={value!r}: портов {ports}, а хостов {hosts}; укажите один порт для всех или по одному на хост"
    ),
    "db.every_host_failed": "Ни один из хостов не пустил. {failures}",
    "db.lost": "Соединение с {target} потеряно: {error}",
    "db.busy": "{target} ещё выполняет запрос прошлого вызова, которому не хватило времени; спросите ещё раз.",
    "db.session_setup": "Подключение есть, но включить сессию только на чтение не удалось: {error}",
    "db.password_unset": "сервер просит пароль, а он не задан",
    "db.password": (
        "Вход под ролью {user!r} не удался: {detail}. Задайте пароль командой `{command}` в терминале. "
        "Никогда не вставляйте его в чат."
    ),
    "db.refused": (
        "По адресу {where} никто не принимает подключения. Проверьте PGHOST и PGPORT и доступна ли база "
        "с этой машины (нужен VPN?)."
    ),
    "db.unresolved": "Имя хоста {host!r} не находится в DNS. Проверьте PGHOST.",
    "db.timeout": "Подключение к {where} не дождалось ответа. Возможно, хост закрыт файрволом или нужен VPN.",
    "db.unreachable": "{where} недоступен с этой машины: {error}. Подключите VPN и проверьте PGHOST.",
    "db.dropped": (
        "{where} принял подключение, но закрыл его при входе под ролью {user!r}, не объяснив причину. "
        "Обычно это неверный пароль или pg_hba.conf: задайте пароль заново командой `{command}`, потом спросите DBA."
    ),
    "db.no_database": "На {where} нет базы {database!r}. Проверьте PGDATABASE.",
    "db.login_refused": "Сервер не пустил роль {user!r}: {detail}. Проверьте роль и pg_hba.conf вместе с DBA.",
    "db.tls": "TLS-соединение с {where} не установилось: {detail}. Проверьте PGSSLMODE и PGSSLROOTCERT.",
    "db.cannot_connect": "Не удалось подключиться к {target}: {detail}",
    "db.server_error": "{message} (SQLSTATE {code})",
    "db.server_hint": "{text}. Подсказка: {hint}",
    "sql.summary": "SELECT, WITH ... SELECT, VALUES, TABLE, EXPLAIN и SHOW",
    "sql.empty": "Параметр query должен быть непустой строкой с одной SQL-командой",
    "sql.only_comments": "В запросе нет команды, только комментарии.",
    "sql.one_statement": "Отправляйте одну команду за вызов: в запросе есть ';' между командами.",
    "sql.not_allowed": (
        "Команда {word} запрещена: этот сервер только читает, поэтому скажите пользователю, что изменить "
        "данные здесь нельзя. Разрешены команды на чтение: {allowed}."
    ),
    "sql.not_allowed_other": (
        "Такая команда запрещена: этот сервер только читает. Разрешены команды на чтение: {allowed}."
    ),
    "sql.explain": "EXPLAIN разрешён только для SELECT, WITH ... SELECT, VALUES и TABLE.",
    "sql.forbidden_word": (
        "Ключевое слово {word} запрещено: {reason}. Этот сервер только читает: скажите пользователю, что "
        "изменить данные здесь нельзя."
    ),
    "sql.row_locks": "Блокировки строк (FOR SHARE, FOR KEY SHARE) запрещены: они мешают другим сессиям.",
    "sql.function": "Функция {name}() запрещена: {reason}.",
    "sql.unterminated_dollar": "Строка в долларовых кавычках не закрыта.",
    "sql.unterminated_comment": "Комментарий /* не закрыт.",
    "sql.unterminated_quote": "Кавычка {quote} не закрыта.",
    "sql.unicode_identifier": (
        'Идентификаторы в записи U&"..." запрещены: напишите имя как есть, при необходимости в двойных кавычках.'
    ),
    "sql.word.insert": "INSERT меняет данные",
    "sql.word.update": "UPDATE меняет данные, а FOR UPDATE блокирует строки",
    "sql.word.delete": "DELETE меняет данные",
    "sql.word.merge": "MERGE меняет данные",
    "sql.word.into": "SELECT ... INTO создаёт таблицу",
    "sql.reason.ends_session": "она завершает чужую сессию",
    "sql.reason.cancels_query": "она отменяет запрос чужой сессии",
    "sql.reason.settings": "она меняет настройки сессии",
    "sql.reason.unseen_sql": "она выполняет текст SQL, который эта проверка не видела",
    "sql.reason.unseen_cursor": "она читает курсор, который эта проверка не видела",
    "sql.reason.reads_files": "она читает файлы на сервере базы",
    "sql.reason.inspects_files": "она смотрит файлы на сервере базы",
    "sql.reason.writes_files": "она пишет файлы на сервере базы",
    "sql.reason.lists_files": "она перечисляет файлы на сервере базы",
    "sql.reason.large_objects": "она меняет большие объекты",
    "sql.reason.administers": "она управляет сервером",
    "sql.reason.signals": "она посылает сигнал чужой сессии",
    "sql.reason.wal": "она пишет в WAL",
    "sql.reason.catalog": "она меняет системный каталог",
    "sql.reason.wakes": "она будит другие сессии",
    "sql.reason.sequence": "она меняет последовательность",
    "sql.reason.sleeps": "она держит соединение впустую",
    "sql.reason.dblink": "она открывает отдельное соединение, на которое режим только чтения не распространяется",
    "sql.reason.resets_stats": "она сбрасывает статистику",
    "sql.reason.replication": "она управляет репликацией",
    "sql.reason.advisory": "advisory-блокировки переживают запрос и мешают другим сессиям",
    "sql.reason.slots": "она меняет слоты репликации",
    "stands.instructions": (
        "Этот сервер работает со многими стендами. status перечисляет их, list_schemas показывает схемы "
        "стенда. Каждый инструмент принимает stand; для чтения данных нужна и schema — сервер берёт её "
        "учётку; database — только если схема есть в нескольких базах стенда. search_schema и run_select "
        "принимают вместо stand ещё и stands — несколько стендов за один вызов; compare_schema сравнивает "
        "одну схему на двух стендах."
    ),
    "stands.status_note": "Со stand ещё и проверяет этот стенд.",
    "tool.list_schemas.title": "Список схем",
    "tool.list_schemas.description": "Базы стенда и их схемы; вызывайте первым на новом стенде.",
    "argument.stand": "Один из стендов: {stands}.",
    "argument.stands": 'Вместо stand: "dev*" или "dev1,dev2", не больше {limit}.',
    "argument.stand_status": "Стенд для проверки; без него — список.",
    "argument.database": "Только если схема есть в нескольких базах.",
    "argument.schema_data": "Схема, под учёткой которой идёт запрос; имена ищутся в ней.",
    "argument.schema_stand": "Одна схема; без неё — весь стенд.",
    "status.stands": "стенды: {count} ({stands}), подключений в реестре: {connections}",
    "status.registry": "реестр: {files}",
    "status.limits_stands": (
        "лимиты: list_tables возвращает не больше {tables} записей на базу, ответы обрезаются до {budget} "
        "символов, открытыми держатся не больше {connections} подключений, stands охватывает не больше {many} "
        "стендов за вызов"
    ),
    "status.stand_hint": "передайте status стенд, чтобы проверить подключение к нему",
    "status.checked_with": "проверено через {label}",
    "stands.no_stand_argument": "Передайте {argument}, один из: {stands}.",
    "stands.unknown": "В реестре нет стенда {stand!r}. Стенды: {stands}.",
    "stands.unknown_similar": "В реестре нет стенда {stand!r}. Похожие: {similar}.",
    "stands.no_stand_or_stands": (
        'Передайте stand, один из: {stands}; или stands для нескольких сразу, например "dev1,dev2" или "dev*".'
    ),
    "stands.bad_stands_argument": (
        'Параметр stands должен быть именами стендов через запятую или шаблоном, например "dev1,dev2" или "dev*". '
        "Стенды: {stands}."
    ),
    "stands.one_or_many": "Передайте либо stand, либо stands, но не оба сразу.",
    "stands.no_match": "Под {pattern!r} не подходит ни один стенд. Стенды: {stands}.",
    "stands.too_many.one": (
        "{patterns!r} — это {count} стенд ({stands}), а один вызов охватывает не больше {limit}. "
        "Сузьте шаблон или перечислите через запятую не больше {limit} стендов."
    ),
    "stands.too_many.few": (
        "{patterns!r} — это {count} стенда ({stands}), а один вызов охватывает не больше {limit}. "
        "Сузьте шаблон или перечислите через запятую не больше {limit} стендов."
    ),
    "stands.too_many.many": (
        "{patterns!r} — это {count} стендов ({stands}), а один вызов охватывает не больше {limit}. "
        "Сузьте шаблон или перечислите через запятую не больше {limit} стендов."
    ),
    "stands.out_of_time": "{stands}: не ответили за {budget} секунд вызова; спросите о них отдельным вызовом.",
    "stands.no_rows": "нет строк на {stands}",
    "stands.no_matches": "ничего не нашлось на {stands}",
    "stands.no_schema_argument": (
        "Передайте schema: на стенде {stand} данные читаются в схеме, которую вы назовёте, под её учёткой. "
        "Его схемы: {schemas}."
    ),
    "stands.unknown_schema": (
        "На стенде {stand} нет схемы {schema!r}, для которой у сервера есть учётка. Его схемы: {schemas}."
    ),
    "stands.any_schema": "любая схема базы {databases}: list_schemas покажет их",
    "stands.whole_databases": "любая схема базы {databases} вместе с database",
    "stands.schema_in_whole_databases": (
        "Схемы {schema!r} нет в реестре стенда {stand}, а его базы {databases} читаются целиком, каждая одной "
        "учёткой. Передайте database, чтобы сказать, в какой из них она."
    ),
    "stands.more_schemas": "{names} и другие, всего {count}",
    "stands.no_readable_schemas": "ни одной схемы с таблицами, которые читает {login}",
    "stands.more_names": "{names} и другие, всего {count}: list_schemas покажет все",
    "stands.more_stands": "{names} и другие, всего {count}: status покажет все",
    "stands.ask_every": 'Чтобы посмотреть на всех стендах, вызовите ещё раз со stands: "*" вместо stand.',
    "stands.ask_several": (
        "Чтобы посмотреть на нескольких стендах одним вызовом, передайте stands вместо stand: список или шаблон, "
        "не больше {limit} стендов."
    ),
    "stands.elsewhere": (
        "Схема {schema} есть и на {stands}; передайте stands, чтобы спросить до {limit} стендов одним вызовом."
    ),
    "stands.unknown_schema_similar": (
        "На стенде {stand} нет схемы {schema!r}, для которой у сервера есть учётка. Похожие: {similar}."
    ),
    "stands.schema_in_databases": (
        "Схема {schema!r} есть в нескольких базах стенда {stand}: {databases}. Передайте database, чтобы выбрать."
    ),
    "stands.schema_elsewhere": (
        "Схема {schema!r} стенда {stand} есть в {databases}, а не в {database!r}. Передайте одну из них в database."
    ),
    "stands.unknown_database": "На стенде {stand} в реестре нет базы {database!r}. Базы: {databases}.",
    "stands.table_in_several": (
        "{name!r} есть в нескольких схемах стенда {stand}: {options}. Передайте schema, чтобы выбрать одну."
    ),
    "stands.no_tables": "В схемах {schemas} нет таблиц и представлений: схемы пустые или их нет в этой базе.",
    "stands.table_not_found": (
        "В схемах стенда {stand}, которые читает сервер, нет таблицы или представления {name!r}. "
        "Вызовите search_schema или list_schemas."
    ),
    "stands.table_elsewhere": (
        "{error} В этой базе таблица с таким именем есть в схеме {schemas}: повторите вызов с этой схемой."
    ),
    "stands.unreadable": "не удалось прочитать реестр стендов {path}: {error}",
    "stands.bad_line": "{path}: {problem}",
    "stands.line": "строка {number} — не [секция] и не ключ=значение",
    "stands.no_host": "у подключения {name} в {path} нет host, пропущено",
    "stands.bad_number": "у подключения {name} в {path} {option}={value!r} — не число, пропущено",
    "stands.bad_hosts": "у подключения {name} в {path}: {problem}, пропущено",
    "stands.none_found": (
        "PG_EXPLORER_MCP_STANDS задана, но в {files} не нашлось ни одного стенда; работаю по переменным PG*; "
        "стенды из DBeaver, DataGrip или файла pg_service.conf переносит install.py import"
    ),
    "stands.more_warnings": "... и ещё проблем в реестре стендов: {count}",
    "tool.compare_schema.title": "Сравнить схему",
    "tool.compare_schema.description": (
        "Чем одна схема отличается на двух стендах — или на stand_a и нескольких (stands): таблицы, колонки, "
        "ограничения, индексы. Данные не читаются."
    ),
    "argument.stand_a": "Первый стенд.",
    "argument.stand_b": "Второй стенд.",
    "argument.schema_compare": "Схема для сравнения.",
    "compare.header": "{a}  vs  {b}",
    "compare.only_on": "только на {stand}:",
    "compare.differ": "отличаются:",
    "compare.same": "одинаково: {tables}, {columns}",
    "compare.tables.one": "{count} таблица",
    "compare.tables.few": "{count} таблицы",
    "compare.tables.many": "{count} таблиц",
    "compare.columns.one": "{count} колонка",
    "compare.columns.few": "{count} колонки",
    "compare.columns.many": "{count} колонок",
    "compare.constraint": "{table}: ограничение {name}",
    "compare.index": "{table}: индекс {name}",
    "compare.only_here": "{what} только на {stand}: {definition}",
    "compare.same_stand": "stand_a и stand_b — один и тот же стенд {stand!r}. Передайте два разных стенда.",
    "argument.stands_compare": (
        'Вместо stand_b: несколько стендов против stand_a, "dev*" или "dev1,dev2", не больше {limit}.'
    ),
    "compare.many_header": "{a}  против стендов: {count}",
    "compare.like": "как {a}",
    "compare.summary": "таблиц только на {a}: {only_a}, только здесь: {only_b}, отличий: {differ}",
    "compare.totals": "как {a}: {same}; отличаются: {differ}; не проверены: {skipped}",
    "compare.b_or_stands": "Передайте либо stand_b, либо stands, не оба.",
    "compare.need_b": "Передайте stand_b или stands для нескольких стендов сразу.",
    "compare.no_others": "{pattern!r} называет только {stand!r} — сам эталон. Назовите другие стенды.",
    "compare.no_schema": (
        "На стенде {stand} в базе {database} нет схемы {schema!r}: она есть в реестре, но не в базе. Сравнивать нечего."
    ),
    "stands.readable_by_others": "в {path} есть пароль, а читать файл могут другие пользователи: chmod 600 {path}",
    "stands.password_in_registry": (
        "в {path} пароль лежит открытым текстом: перенесите его в хранилище паролей командой {command} и уберите строку"
    ),
    "stands.reload_kept": (
        "реестр стендов изменился ({files}), но прочитать из него стенды не удалось: остаются стенды, прочитанные "
        "раньше"
    ),
    "install.help.import": (
        "перенести подключения к стендам из DBeaver, DataGrip или файла pg_service.conf в pg-explorer-mcp"
    ),
    "install.help.source": "откуда брать подключения: dbeaver, datagrip (и другие IDE JetBrains) или pg-service",
    "install.help.file": "файл pg_service.conf, который читать (для pg-service)",
    "install.help.workspace": "папка DBeaver с data-sources.json (по умолчанию — обычное место для этой ОС)",
    "install.help.project": (
        "для datagrip: ещё и этот проект JetBrains (читаются всегда: глобальные источники данных IDE "
        "и проекты DataGrip в ~/DataGripProjects)"
    ),
    "install.help.write": (
        "записать реестр, положить пароли в хранилище паролей и зарегистрировать pg-stands; без него — только показать"
    ),
    "install.help.password": (
        "положить пароль в хранилище паролей: для этой базы или, с --stand и --schema, для входа схемы стенда"
    ),
    "install.help.host": "хост базы; без него — PGHOST из оболочки",
    "install.help.port": "порт; без него — PGPORT из оболочки",
    "install.help.database": "база; без неё — PGDATABASE из оболочки; с --stand — база схемы, если её имя повторяется",
    "install.help.user": "роль; без неё — PGUSER из оболочки",
    "install.help.stand": "стенд из реестра: пароль для входа его схемы (--schema) на этом стенде",
    "install.help.schema": "схема стенда, для входа которой предназначен пароль",
    "install.help.move": ("взять пароль из файла паролей вместо ввода и убрать строки этого подключения оттуда"),
    "install.password_prompt": "Пароль для {login}: ",
    "install.password_again": "Ещё раз, для проверки: ",
    "install.password_differ": "введённые пароли не совпадают: ничего не записано",
    "install.password_empty": "пароль пуст: ничего не записано",
    "install.password_saved": "пароль для {login} лежит в хранилище паролей ({store})",
    "install.password_needs_terminal": "команда спрашивает пароль: запустите её в терминале, а не через агента",
    "install.password_login": (
        "назовите подключение: --host, --port, --database и --user либо --stand и --schema; "
        "или задайте PGHOST в оболочке"
    ),
    "install.locked": (
        "другая команда pg-explorer-mcp записывает эти файлы и не закончила за {seconds} с. "
        "Ничего не записано: повторите, когда она закончит."
    ),
    "install.no_store": (
        "на этой системе нет хранилища паролей, которое сервер умеет использовать: "
        "пароль может прийти только из PGPASSWORD"
    ),
    "install.nothing_to_move": "в файле паролей нет строки для {login}: переносить нечего",
    "install.secret_tool_missing": (
        "Чтобы держать пароли в связке ключей рабочего стола, поставьте утилиту secret-tool: "
        "`sudo apt install libsecret-tools` (Debian, Ubuntu), `sudo dnf install libsecret` (Fedora, RHEL)."
    ),
    "install.password_moved": (
        "строк файла паролей перенесено в хранилище паролей: {count}; прежний файл сохранён как {backup}"
    ),
    "install.help.prune": "вместе с --write: заменить реестр, а не дополнять",
    "install.help.stand_pattern": (
        "регулярное выражение, которое находит стенд в папке, имени подключения или хосте (по умолчанию: {pattern}); "
        "подключение, где оно ничего не нашло, получает стендом своё имя"
    ),
    "import.unreadable": "не удалось прочитать {path}: {error}",
    "import.bad_pattern": "шаблон стенда {pattern!r} — не регулярное выражение: {error}",
    "import.duplicate": "тот же стенд, база и пользователь, что у {other!r}: [{name}] уже занята",
    "import.no_host": "нет хоста",
    "import.no_database": "нет базы",
    "import.no_user": "нет пользователя: pg-explorer-mcp читает схему под одноимённой учёткой",
    "import.no_stand": "нет стенда: шаблон ничего не нашёл, а в имени нет латинских букв, чтобы стать им",
    "import.bad_name": "{part!r} не годится в имя секции (только буквы, цифры, _ $ -)",
    "import.ssh_tunnel": "через SSH-туннель на {server}: pg-explorer-mcp туннелей не поднимает",
    "import.ssh_tunnel_unnamed": "через SSH-туннель: pg-explorer-mcp туннелей не поднимает",
    "import.reading": "читаю {source}",
    "import.preview_header": "в {registry} попадут подключения: {count}",
    "import.preview_named": "стенд из имени подключения",
    "import.preview_no_password": "пароль не сохранён: положите его командой `{command}`",
    "import.preview_passwords": "в хранилище паролей ({where}) попадут пароли: {count}",
    "import.passwords_stored": "паролей в хранилище паролей ({store}): {count}",
    "import.no_store": (
        "на этой системе нет хранилища паролей, которое сервер умеет использовать: пароли импорта было бы "
        "некуда положить, ничего не записано"
    ),
    "import.passwords_not_stored": (
        "пароли не попали в хранилище паролей ({error}), реестр остался прежним: ничего не записано"
    ),
    "import.preview_skipped": "пропущено: {count}",
    "import.nothing": "импортировать нечего",
    "import.dry_run": (
        "Это был предпросмотр, ничего не записано. Добавьте --write, чтобы записать файлы и зарегистрировать pg-stands."
    ),
    "import.cannot_write": "не удалось записать {path}: {error}. Ничего не изменено.",
    "import.cannot_place": "не удалось заменить {path}: {error}. Файл остался прежним.",
    "import.written": "записан {path}",
    "import.written_backup": "записан {path}; прежний файл сохранён как {backup}",
    "import.no_dbeaver": (
        "подключения DBeaver на этой машине не найдены; передайте --workspace с папкой, где лежит data-sources.json"
    ),
    "import.need_file": "pg-service нужен файл: install.py import pg-service ~/.pg_service.conf",
    "import.no_datagrip": (
        "источники данных DataGrip и других IDE JetBrains на этой машине не найдены; передайте --project с папкой "
        "проекта, где они есть"
    ),
    "import.found_dbeaver": "Найдены подключения DBeaver в {path}.",
    "import.found_datagrip": "Найдены источники данных DataGrip и других IDE JetBrains в {paths}.",
    "import.offer": "{where} Показать, что импорт перенесёт в pg-explorer-mcp? [y/N] ",
    "import.offer_hint": "Чтобы перенести их, выполните:",
    "import.found": "{where} Посмотреть, что импорт перенесёт в pg-explorer-mcp: {command}",
    "export.help": (
        "добавить подключения к стендам в инструмент работы с БД: DBeaver, DataGrip, pgAdmin, psql, VS Code"
    ),
    "export.help.tool": (
        "инструмент: dbeaver, datagrip (и другие IDE JetBrains), pgadmin, pg-service (psql, pgcli), "
        "vscode-pgsql или sqltools"
    ),
    "export.help.stands": "какие стенды выгрузить: имена или шаблоны через запятую (по умолчанию — все)",
    "export.help.write": "записать файлы; без него — только показать, что будет записано",
    "export.help.project": (
        "для datagrip: папка проекта, куда добавить источники данных; сначала закройте проект в IDE "
        "(по умолчанию: {path})"
    ),
    "export.help.editor": "для vscode-pgsql и sqltools: редактор, в чьи настройки пользователя добавить подключения",
    "export.no_stands": (
        "стендов для выгрузки нет: сначала импортируйте их (install.py import) "
        "или проверьте PG_EXPLORER_MCP_STANDS_FILE"
    ),
    "export.no_match": "под {patterns} не подходит ни один стенд; в реестре есть {stands}",
    "export.no_dbeaver": (
        "подключения DBeaver на этой машине не найдены; передайте --workspace с папкой, где лежит data-sources.json"
    ),
    "export.not_a_folder": "{path} — не папка",
    "export.no_editor": "настройки {editor} не найдены в {path}: редактор установлен?",
    "export.unreadable": "не удалось прочитать {path}: {error}. Ничего не изменено.",
    "export.not_json": (
        "{path} — не чистый JSON (комментарии?), поэтому файл не тронут. Добавьте это в него вручную:\n{snippet}"
    ),
    "export.not_a_list": "{setting} в настройках редактора — не список. Ничего не изменено.",
    "export.preview.one": "{tool}: {count} подключение ({stands}) попадёт в:",
    "export.preview.few": "{tool}: {count} подключения ({stands}) попадут в:",
    "export.preview.many": "{tool}: {count} подключений ({stands}) попадут в:",
    "export.present_dbeaver": ("пропущены, уже есть в DBeaver с тем же хостом, портом, базой и пользователем: {count}"),
    "export.present_service": "пропущены, уже есть в {path}: {count}",
    "export.nothing_new": "в {tool} все эти подключения уже есть, записывать нечего",
    "export.dry_run": "Это был предпросмотр, ничего не записано. Добавьте --write, чтобы записать файлы.",
    "export.cannot_place": "не удалось заменить {path}: {error}. Файл остался прежним.",
    "export.taken_back": "Записанные до него файлы возвращены как были: ничего не записано.",
    "export.help.pgpass": (
        "заодно записать пароли этих подключений в файл паролей libpq открытым текстом — ради psql, "
        "который другого хранилища не читает"
    ),
    "export.pgpass_written": (
        "паролей в {path} открытым текстом, для psql и pgAdmin: {count}; у {missing} подключений пароля в "
        "хранилище не было."
    ),
    "export.pgpass_nothing": (
        "в хранилище паролей нет пароля ни одного из этих подключений: {path} оставлен как был (подключений: {missing})"
    ),
    "export.next_dbeaver": (
        "Перезапустите DBeaver: подключения лежат в папках по стендам. DBeaver спросит каждый пароль один раз "
        "и сохранит его сам: хранилище паролей сервера DBeaver не читает."
    ),
    "export.next_datagrip": (
        "Откройте папку {path} как проект в DataGrip или другой IDE JetBrains (File | Open), а если проект уже "
        "открыт — откройте его заново: источники данных сгруппированы по стендам. IDE спросит каждый пароль "
        "один раз и сохранит его сама: хранилище паролей сервера IDE не читает."
    ),
    "export.next_pgadmin": (
        "В pgAdmin: Tools | Import/Export Servers, Import, файл {path}. Серверы сгруппированы по стендам. "
        "pgAdmin спросит каждый пароль один раз; `install.py export pgadmin --write --pgpass` запишет их "
        "в {passfile} открытым текстом — оттуда их берёт и psql."
    ),
    "export.next_pg_service": (
        'Подключайтесь так: psql "service={service}" или pgcli "service={service}"; схема идёт первой в '
        "search_path. psql спросит каждый пароль, если `--pgpass` не записал их в файл паролей."
    ),
    "export.next_vscode_pgsql": (
        "Перезагрузите окно редактора: подключения появятся в панели PostgreSQL, по группе на стенд. Расширение "
        "не умеет читать файл паролей: оно спросит каждый пароль один раз и сохранит его в системной связке ключей."
    ),
    "export.next_sqltools": (
        "Перезагрузите окно редактора: подключения появятся в SQLTools, по группе на стенд. SQLTools спросит "
        "каждый пароль один раз и сохранит его в настройках."
    ),
    "export.offer": "Найдены {tools}. Добавить туда подключения к стендам ({count})? [y/N] ",
    "export.offer_hint": "Чтобы добавить их позже, выполните:",
    "install.description": "Регистрирует сервер pg-explorer-mcp в настройках агента и проверяет его.",
    "install.help.client": "агент или редактор, где зарегистрировать сервер (по умолчанию: gigacode)",
    "install.help.print": "напечатать запись и куда её положить, ничего не регистрируя",
    "clients.where_file": "для {client} добавьте это в {path}:",
    "clients.where_paste": (
        "{client} хранит серверы в настройках IDE: Settings | Tools | AI Assistant | Model Context Protocol (MCP) | "
        "Add, затем вставьте это в поле JSON configuration:"
    ),
    "clients.offer": "Найдены ещё {clients}. Зарегистрировать {name} и там? [y/N] ",
    "clients.offer_hint": "Чтобы зарегистрировать {name} там позже: {command}",
    "install.help.check": "только запустить сервер и вызвать status, ничего не меняя",
    "install.help.profile": "инструменты для группы: schema, explore (по умолчанию) или analyst (добавляет run_select)",
    "install.help.lang": "язык сервера и этого скрипта: en или ru (по умолчанию — по локали системы)",
    "install.help.name": (
        "зарегистрировать ещё одну базу как pg-ИМЯ рядом с pg (строчные латинские буквы, цифры, дефисы)"
    ),
    "install.bad_name": (
        "{name!r} не годится в имя сервера: нужны строчные латинские буквы, цифры и дефисы, до 30 знаков"
    ),
    "install.old_python": "pg-explorer-mcp нужен Python {need} или новее, а здесь {have}",
    "install.backup": "копия прежних настроек: {path}",
    "install.not_json": "{path} — не чистый JSON (комментарии?). Добавьте это в него вручную:\n{snippet}",
    "install.registered": "MCP-сервер {name!r} зарегистрирован в {path}",
    "install.did_not_run": "сервер не запустился: {error}",
    "install.no_answer": "сервер ответил не так, как ожидалось:",
    "install.protocol": "протокол {version}",
    "install.next": "дальше: {client} extensions link {path}",
    "install.old_extension": (
        "в {path} осталась запись расширения, подключённого как pg-mcp до 0.8.0: если команда ответит, что"
        " расширение уже установлено, удалите эту папку и выполните команду снова"
    ),
    "install.restart": "затем перезапустите агента, чтобы он запустил сервер с новыми настройками",
}

CATALOG: dict[str, dict[str, str]] = {"en": EN, "ru": RU}
