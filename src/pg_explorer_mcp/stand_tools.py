"""The tools of a server with many stands: the same tools, told which stand and schema to use.

Every tool takes stand. Reading data needs schema too, and the server connects
with that schema's own login (ADR 0006); a database the registry holds one login
for is read through it as a whole, whatever schema is named. Structure across a
whole stand comes from the catalog, one query per database, kept to the schemas
the registry has logins for, or to what the one login reads. Every answer starts
with where it came from: stand / database / schema. search_schema and run_select
also take stands, several stands for the same request: they are asked at the
same time, and the answer has a section per stand. compare_schema reads one
schema on two stands with its login on each.
"""

from __future__ import annotations

import contextvars
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Optional, TypeVar

from . import health
from .budget import DEFAULT_BUDGET, Keep
from .compare import Structure, compare_schema, comparison, read_structure
from .db import Database, DatabaseUnavailableError, OverdueError, QueryFailedError, answer_by, overdue, time_budget
from .glossary import Glossary
from .i18n import t
from .queries import SavedQueries
from .querylog import ERROR, OK, SKIPPED, UNAVAILABLE, QueryLog
from .sqlguard import check_read_only
from .stands import (
    MAX_STANDS_PER_CALL,
    Pool,
    Registry,
    StandError,
    Target,
    by_database,
    names_several,
    stand_ranges,
    summarize,
    whole_database,
)
from .tools import (
    ALL_SCHEMAS_SQL,
    DEFAULT_NAME,
    DEFAULT_PROFILE,
    LIST_TABLES_LIMIT,
    PROFILES,
    RUN_SELECT_LIMIT,
    SEARCH_LIMIT,
    TOP_QUERIES_LIMIT,
    Answer,
    NothingLine,
    Server,
    Tool,
    ToolError,
    argument,
    connected_lines,
    database_of,
    db_health,
    describe_table,
    diagram_properties,
    explain_query,
    finish,
    limit_property,
    list_tables,
    make_server,
    password_lines,
    relations_named,
    run_saved_query,
    run_select,
    sample_rows,
    saved_query_tool,
    schema_diagram,
    schema_of,
    search_schema,
    split_name,
    split_qualified,
    status_frame,
    store_lines,
    tool_text,
    top_queries,
    top_queries_tool,
)

T = TypeVar("T")

# The tools only a server with stands has, and the single-database tool each one follows.
STAND_ONLY_TOOLS = {"list_schemas": "status", "compare_schema": "describe_table"}
# A call over several stands asks them all at once, a thread each, and must answer within the client's
# timeout (install.py registers the entry with "timeout": 30000): after this many seconds it answers
# without the stands still at work, and the rows are shared among the stands.
CALL_TIME_BUDGET_S = 25
DETAILED_COMPARE_STANDS = 3  # against more stands than this, compare_schema gives counts, not lines
ROWS_PER_STAND_MIN = 10
CATALOG_ATTEMPTS = 2  # logins tried per database for the catalog before giving up on it
SCHEMAS_PER_DATABASE = 100  # schemas list_schemas names for a database read as a whole; the rest are counted
MAX_REGISTRY_WARNINGS = 10  # more would crowd status; the rest are counted
STANDS_DESCRIBED = 12  # entries of the stand list in a tool's description; status names every stand


def _stand_names(names: Sequence[str]) -> tuple[str, ...]:
    """A profile's tools with the stand-only ones in place."""
    result: list[str] = []
    for name in names:
        result.append(name)
        result.extend(tool for tool, after in STAND_ONLY_TOOLS.items() if after == name)
    return tuple(result)


STAND_PROFILES: dict[str, tuple[str, ...]] = {profile: _stand_names(names) for profile, names in PROFILES.items()}

Arguments = Mapping[str, Any]
Down = dict[str, str]  # host:port -> why it did not answer, remembered for the rest of one call
# A catalog query on one database: the schemas to keep to, or None when one login reads the database as a whole.
Catalog = Callable[[Database, Optional[list[str]]], list[str]]


def build_stand_tools(
    pool: Pool,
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
    """The tools of this profile for the stands of the pool's registry."""
    names = STAND_PROFILES[profile]
    query_log = query_log or QueryLog(None)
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
    stand = argument("stand", stands=_stands_named(pool.registry))
    stands = argument("stands", limit=MAX_STANDS_PER_CALL)
    database = argument("database")
    data_schema = argument("schema_data")
    any_schema = argument("schema_stand")
    table = argument("table")
    query = argument("query")
    explain_properties: dict[str, Any] = {"stand": stand, "schema": data_schema, "database": database, "query": query}
    if analyze:
        explain_properties["analyze"] = argument("analyze", type="boolean")
    tools = [
        Tool(
            name="status",
            **tool_text("status", stands_note=True),
            properties={"stand": argument("stand_status")},
            handler=lambda args: stand_status(pool, server, args.get("stand")),
        ),
        Tool(
            name="list_schemas",
            **tool_text("list_schemas"),
            properties={"stand": stand},
            required=("stand",),
            handler=lambda args: list_schemas(pool, args.get("stand")),
        ),
        Tool(
            name="list_tables",
            **tool_text("list_tables"),
            properties={"stand": stand, "schema": any_schema, "database": database},
            required=("stand",),
            handler=lambda args: stand_list_tables(pool, args, glossary),
        ),
        Tool(
            name="search_schema",
            **tool_text("search_schema"),
            properties={
                "stand": stand,
                "stands": stands,
                "text": argument("text"),
                "schema": any_schema,
                "database": database,
            },
            required=("text",),
            handler=lambda args: stand_search(pool, args, glossary),
        ),
        Tool(
            name="describe_table",
            **tool_text("describe_table"),
            properties={"stand": stand, "table": table, "schema": any_schema, "database": database},
            required=("stand", "table"),
            handler=lambda args: stand_describe(pool, args, glossary),
        ),
        Tool(
            name="compare_schema",
            **tool_text("compare_schema"),
            properties={
                "stand_a": argument("stand_a"),
                "stand_b": argument("stand_b"),
                "stands": argument("stands_compare", limit=MAX_STANDS_PER_CALL),
                "schema": argument("schema_compare"),
                "database": database,
            },
            required=("stand_a", "schema"),
            handler=lambda args: stand_compare(pool, args),
        ),
        Tool(
            name="schema_diagram",
            **tool_text("schema_diagram"),
            properties={
                "stand": stand,
                "schema": argument("schema_diagram_stand"),
                "database": database,
                **diagram_properties(),
            },
            required=("stand", "schema"),
            handler=lambda args: stand_diagram(pool, args, budget),
        ),
        Tool(
            name="db_health",
            **tool_text("db_health"),
            properties={"stand": stand, "database": database, "schema": any_schema},
            required=("stand",),
            handler=lambda args: stand_health(pool, args),
        ),
        Tool(
            name="sample_rows",
            **tool_text("sample_rows"),
            properties={
                "stand": stand,
                "table": table,
                "schema": any_schema,
                "database": database,
                "columns": argument("columns"),
                "limit": limit_property(),
            },
            required=("stand", "table"),
            handler=lambda args: stand_sample(pool, args),
        ),
        Tool(
            name="explain_query",
            **tool_text("explain_query", analyze=analyze),
            properties=explain_properties,
            required=("stand", "schema", "query"),
            handler=lambda args: stand_explain(pool, args, analyze=analyze),
        ),
        Tool(
            name="run_select",
            **tool_text("run_select"),
            properties={"stand": stand, "stands": stands, "schema": data_schema, "database": database, "query": query},
            required=("schema", "query"),
            handler=lambda args: stand_run(pool, args),
        ),
        *top_queries_tool(
            offered=top_queries_offered,
            properties={
                "stand": stand,
                "schema": data_schema,
                "database": database,
                "limit": limit_property(TOP_QUERIES_LIMIT),
            },
            handle=lambda args: stand_top_queries(pool, args),
        ),
        *saved_query_tool(
            saved,
            {"stand": stand, "schema": data_schema, "database": database, "name": argument("saved_query")},
            lambda queries: lambda args: stand_run_saved(pool, args, queries),
            required=("schema", "name"),  # on a stand the data is read in the schema named
        ),
    ]
    return finish(
        [replace(tool, handler=_fresh(pool, tool.handler)) for tool in tools],
        names,
        budget=budget,
        query_log=query_log,
        missing_hint=lambda args, missing: _schema_left_out(pool, args, missing),
    )


def _schema_left_out(pool: Pool, args: Arguments, missing: Sequence[str]) -> str | None:
    """A schema left out on a stand: the registry's answer, which names the schemas of that stand.

    A model sends schema: "" and, told only that the argument is missing, spends a call on list_schemas.
    """
    argument = "stand" if args.get("stand") else "stand_a"
    stand = args.get(argument)
    if list(missing) != ["schema"] or not isinstance(stand, str) or not stand.strip():
        return None
    try:
        pool.registry.target(pool.registry.stand(stand, argument), args.get("schema"))
    except StandError as exc:
        return str(exc)
    return None


def _stands_named(registry: Registry) -> str:
    """The stands for the stand argument, so that a model knows them before its first call.

    They are the registry's at start; status and the errors name the stands as they are now.
    """
    entries = stand_ranges(registry.stands())
    if len(entries) <= STANDS_DESCRIBED:
        return ", ".join(entries) or t("error.none")
    return t("stands.more_stands", names=", ".join(entries[:STANDS_DESCRIBED]), count=len(registry.stands()))


def _read(args: dict[str, Any]) -> dict[str, Any]:
    """The arguments with schema and database as the registry takes them: None when left out, else the name.

    A number where a name should be is refused here, once for every tool of a stand, the way the single-database
    tools refuse it (schema_of, database_of): the registry used to take such a schema for one left out and ask
    for it, and such a database for none and read every database.
    """
    read = dict(args)
    if "schema" in read:
        read["schema"] = schema_of(read["schema"])
    if "database" in read:
        read["database"] = database_of(read["database"])
    return read


def _fresh(pool: Pool, handler: Callable[[dict[str, Any]], Answer]) -> Callable[[dict[str, Any]], Answer]:
    """The handler, run with the pool forgetting the previous call's login and with the arguments read.

    The query log names this call's login, then, not the previous call's; _read refuses a schema or a database
    that is not a name, once for every tool. Once the handler is over, the call's thread is off the connections it
    took (Pool.done), as a stand's thread is when it ends.
    """

    def run(args: dict[str, Any]) -> Answer:
        pool.forget()
        pool.refresh()
        try:
            return handler(_read(args))
        finally:
            pool.done()  # off its connections: one put away that it alone kept can be closed now

    return run


def stand_status(pool: Pool, server: Server, stand: Any) -> list[str]:
    """Status of the entry for many stands: every stand, or one that is asked about."""
    registry = pool.registry
    stands = registry.stands()
    about, store_warnings = store_lines(pool.passwords, off=pool.passwords_off)
    lines = status_frame(
        server,
        lead=[
            # Survives the cut of a small budget: install.py reads it to tell whether the entry is ready.
            Keep(t("status.stands", count=len(stands), stands=summarize(stands), connections=len(registry.targets))),
            t("status.registry", files=", ".join(registry.files) or t("error.none")),
        ],
        about=about,
        complained=(*server.warnings, *store_warnings),
    )
    # The registry's own problems come last.
    lines.extend(t("status.warning", warning=warning) for warning in registry_warnings(registry))
    if not isinstance(stand, str) or not stand.strip():
        lines.append(
            t(
                "status.limits_stands",
                tables=LIST_TABLES_LIMIT,
                budget=server.budget,
                connections=pool.limit,
                many=MAX_STANDS_PER_CALL,
            )
        )
        lines.append(t("status.stand_hint"))
        return lines
    chosen = registry.stand(stand)
    lines.extend(list_schemas(pool, chosen))
    # The logins in the order list_schemas shows them: a login the server turned down is
    # reported and the next one tried; a host that did not answer ends the check.
    logins = [target for _, targets in by_database(registry.of_stand(chosen)) for target in targets]
    for target in logins[:CATALOG_ATTEMPTS]:
        failure, checked = _check(pool, target, server.budget)
        lines.extend(checked)
        if failure is None or failure.host_down:
            break
    return lines


def _check(pool: Pool, target: Target, budget: int) -> tuple[DatabaseUnavailableError | None, list[str]]:
    """The status lines of connecting with this login, and the failure if it did not connect."""
    lines = [t("status.checked_with", label=target.label)]
    database = pool.database(target)
    about, warned = password_lines(database, with_store=False)
    lines.extend(about)
    lines.extend(t("status.warning", warning=warning) for warning in warned)
    try:
        info = database.server_info()
    except DatabaseUnavailableError as exc:
        return exc, [*lines, Keep(t("status.unavailable", reason=exc))]
    lines.extend(connected_lines(info, budget))
    return None, lines


def registry_warnings(registry: Registry) -> list[str]:
    """The registry's problems for status: at most MAX_REGISTRY_WARNINGS of them, the rest counted."""
    shown = registry.warnings[:MAX_REGISTRY_WARNINGS]
    if len(registry.warnings) > MAX_REGISTRY_WARNINGS:
        shown.append(t("stands.more_warnings", count=len(registry.warnings) - MAX_REGISTRY_WARNINGS))
    return shown


def list_schemas(pool: Pool, stand: Any) -> list[str]:
    """The databases of a stand and their schemas: the registry's, or what the one login of a database reads.

    A database with a login per schema is listed from the registry, without connecting. One read as a
    whole is listed from its catalog, and when it cannot be read its error stands in for the names:
    status calls this first and has to answer for an unreachable stand too.
    """
    chosen = pool.registry.stand(stand)
    lines = []
    down: Down = {}
    for database, sections in by_database(pool.registry.of_stand(chosen)):
        if whole_database(sections) is None:
            names = ", ".join(target.schema for target in sections)
        else:
            names = _readable_schemas(pool, sections, down)
        lines.append(f"{chosen} / {database}: {names}")
    return lines


def _readable_schemas(pool: Pool, sections: Sequence[Target], down: Down) -> str:
    """The schemas with tables the one login of a database reads, from its catalog; its error when it cannot."""
    login = sections[0].login

    def run(db: Database, _schemas: list[str] | None) -> list[str]:
        names = [str(row[0]) for row in db.query(ALL_SCHEMAS_SQL)]
        if not names:
            return [t("stands.no_readable_schemas", login=login)]
        if len(names) > SCHEMAS_PER_DATABASE:
            return [t("stands.more_schemas", names=", ".join(names[:SCHEMAS_PER_DATABASE]), count=len(names))]
        return [", ".join(names)]

    try:
        return _catalog(pool, sections, run, down)[0]
    except (DatabaseUnavailableError, QueryFailedError, ToolError) as exc:
        return str(exc)


def outcome_of(exc: Exception) -> str:
    """How a stand's failure counts in the query log: UNAVAILABLE for a database that cannot be reached, ERROR else."""
    return UNAVAILABLE if isinstance(exc, DatabaseUnavailableError) else ERROR


def failure(pool: Pool, stand: str, label: str | None, exc: Exception) -> list[str]:
    """A stand that failed in a call over several stands: its outcome noted for the query log, and its two lines.

    The first line is the label, and the second says why under it. The label is the target's once the arguments
    named one, and the stand's own name when the registry itself refused them. Whatever the exception, it is
    the stand's line, never a lost stand.
    """
    pool.note(stand, outcome_of(exc))
    return [label or stand, f"  {exc}"]


def labelled(target: Target, run: Callable[[], T]) -> T:
    """Run on the target's connection; a failure names the stand, the database and the schema before its reason.

    Tool.call flattens an exception into its text. Alone, «Nothing accepts connections at 127.0.0.1:1» left
    the model to guess which stand, database and schema the server had picked from the registry itself.
    The exception keeps its type, so the query log's outcome is the same as before; compare.read_structure
    does the same for a schema read on two stands.
    """
    try:
        return run()
    except DatabaseUnavailableError as exc:
        raise DatabaseUnavailableError(f"{target.label}: {exc}", host_down=exc.host_down) from exc
    except QueryFailedError as exc:
        raise QueryFailedError(f"{target.label}: {exc}", exc.code, exc.server_message) from exc
    except ToolError as exc:
        raise ToolError(f"{target.label}: {exc}") from exc


def stand_list_tables(pool: Pool, args: Arguments, glossary: Glossary | None = None) -> list[str]:
    """The stand's tables: one schema with its login, or every database from the catalog."""
    target = _optional_target(pool, args)
    if target is not None:
        tables = labelled(target, lambda: list_tables(pool.database(target), target.schema, glossary=glossary))
        return [target.label, *tables]
    stand = pool.registry.stand(args.get("stand"))
    return _each_database(
        pool, stand, args.get("database"), lambda db, schemas: list_tables(db, None, schemas, glossary)
    )


def stand_search(pool: Pool, args: Arguments, glossary: Glossary | None = None) -> list[str]:
    """The search over the stand, or over many stands at once when the argument says so."""
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ToolError(t("error.text"))
    stands = _many_stands(pool, args)
    if stands is not None:
        return _search_stands(pool, stands, args, text, glossary)
    target = _optional_target(pool, args)
    if target is not None:
        found = labelled(target, lambda: search_schema(pool.database(target), text, target.schema, glossary=glossary))
        return [target.label, *found]
    stand = pool.registry.stand(args.get("stand"))
    return _each_database(
        pool, stand, args.get("database"), lambda db, schemas: search_schema(db, text, None, schemas, glossary=glossary)
    )


def _search_stands(
    pool: Pool, stands: Sequence[str], args: Arguments, text: str, glossary: Glossary | None = None
) -> list[str]:
    """search_schema on every stand at once: one schema with its login, or every schema from the catalog."""
    limit = _share(SEARCH_LIMIT, len(stands))
    if args.get("schema") is None:

        def catalog(db: Database, schemas: list[str] | None) -> list[str]:
            return search_schema(db, text, None, schemas, limit, glossary=glossary)

        return _each_stand(pool, stands, lambda stand: _whole_stand(pool, stand, args.get("database"), catalog))
    _schema_on_some(pool, stands, args)

    def with_login(target: Target) -> list[str]:
        return search_schema(pool.database(target), text, target.schema, limit=limit, glossary=glossary)

    answers, late = _ask_stands(pool, stands, lambda stand: _with_login(pool, stand, args, with_login))
    return _folded(pool, stands, answers, late, empty=_answered_nothing, key="stands.no_matches")


def _answered_nothing(lines: Sequence[str]) -> bool:
    """Whether an answer ends in a line of nothing.

    That is how search_schema and run_select write that they found none — after the stand's label,
    and for run_select after the columns of the empty answer too; it is told by the line being
    NothingLine, not by its wording.
    """
    return bool(lines) and isinstance(lines[-1], NothingLine)


def stand_describe(pool: Pool, args: Arguments, glossary: Glossary | None = None) -> list[str]:
    """A table of the stand, described under that schema's login."""
    target, table = _table_target(pool, args)
    described = labelled(target, lambda: describe_table(pool.database(target), table, target.schema, glossary))
    return [target.label, *described]


def stand_compare(pool: Pool, args: Arguments) -> list[str]:
    """One schema on two stands, or on stand_a against several; database picks the login the same way on all."""
    registry = pool.registry
    first = registry.stand(args.get("stand_a"), "stand_a")
    schema, database = args.get("schema"), args.get("database")
    many, second_name = args.get("stands"), args.get("stand_b")
    if many not in (None, ""):
        if second_name not in (None, ""):
            raise StandError(t("compare.b_or_stands"))
        others = [stand for stand in registry.matching(many) if stand != first]
        if not others:
            raise StandError(t("compare.no_others", pattern=many, stand=first))
        return _compare_many(pool, registry.target(first, schema, database), others, args)
    if second_name in (None, ""):
        raise StandError(t("compare.need_b"))
    second = registry.stand(second_name, "stand_b")
    if first == second:
        raise StandError(t("compare.same_stand", stand=first))
    return compare_schema(pool, registry.target(first, schema, database), registry.target(second, schema, database))


def _compare_many(pool: Pool, reference: Target, stands: Sequence[str], args: Arguments) -> list[str]:
    """The reference read once, then every stand at once; detail for a few stands, counts for many."""
    base = read_structure(pool, reference)  # the reference failing fails the call: nothing to compare with
    detailed = len(stands) <= DETAILED_COMPARE_STANDS
    totals = {"same": 0, "differ": 0, "skipped": 0}
    counting = threading.Lock()  # the stands are read in threads, and each adds itself to one total

    def run(stand: str) -> list[str]:
        label: str | None = None  # the stand's own name, until the registry has named its target
        try:
            target = pool.registry.target(stand, args.get("schema"), args.get("database"))
            label = target.label
            structure = read_structure(pool, target)
        except (StandError, DatabaseUnavailableError, QueryFailedError, ToolError) as exc:
            failed = failure(pool, stand, label, exc)
            with counting:
                totals["skipped"] += 1
            return failed
        pool.note(stand, OK)
        with counting:
            return _compared(base, structure, totals, detailed=detailed)

    lines = [t("compare.many_header", a=reference.label, count=len(stands))]
    lines.extend(_each_stand(pool, stands, run))
    totals["skipped"] += sum(1 for stand in stands if pool.outcomes.get(stand) == SKIPPED)
    lines.append(t("compare.totals", a=reference.stand, **totals))
    return lines


def _compared(base: Structure, structure: Structure, totals: dict[str, int], *, detailed: bool) -> list[str]:
    found = comparison(base, structure)
    if found.same:
        totals["same"] += 1
        return [f"{structure.target.label}: {t('compare.like', a=base.target.stand)}"]
    totals["differ"] += 1
    if detailed:
        return [structure.target.label, *found.sections()]
    return [f"{structure.target.label}: {found.summary()}"]


def stand_diagram(pool: Pool, args: Arguments, budget: int) -> list[str]:
    """The diagram of a schema of a stand, read with the schema's login, under its label as a Mermaid comment.

    The label is a comment so that the whole answer renders when the agent pastes it as it is.
    """
    target = _required_target(pool, args)
    label = f"%% {target.label}"
    room = budget - len(label) - 1

    def draw(db: Database) -> list[str]:
        return schema_diagram(db, target.schema, args.get("table"), args.get("depth"), args.get("columns"), budget=room)

    return [label, *labelled(target, lambda: draw(pool.database(target)))]


def stand_health(pool: Pool, args: Arguments) -> list[str]:
    """Catalog diagnostics within the same database/schema scope as the structure tools."""
    with time_budget(health.TIME_BUDGET_S):
        target = _optional_target(pool, args)
        if target is not None:
            schemas = _database_schemas(pool, target)
            return [target.label, *db_health(pool.database(target), target.schema, schemas)]
        stand = pool.registry.stand(args.get("stand"))
        # The budget is one for the whole stand (ADR 0009): spent between two databases, the next one takes no
        # connection, and the answer ends as a database's own report does, keeping what the others read.
        return _each_database(
            pool,
            stand,
            args.get("database"),
            lambda db, schemas: db_health(db, None, schemas),
            out_of_time=[t("health.budget")],
        )


def stand_sample(pool: Pool, args: Arguments) -> list[str]:
    """Rows of a table of the stand, under its label."""
    target, table = _table_target(pool, args)
    rows = labelled(
        target,
        lambda: sample_rows(pool.database(target), table, target.schema, args.get("columns"), args.get("limit")),
    )
    return [target.label, *rows]


def stand_explain(pool: Pool, args: Arguments, *, analyze: bool) -> list[str]:
    """The plan of a query on the stand, under its label."""
    target = _required_target(pool, args)
    analyzed = args.get("analyze") if analyze else None
    plan = labelled(
        target,
        lambda: explain_query(pool.database(target), args.get("query"), analyzed, _database_schemas(pool, target)),
    )
    return [target.label, *plan]


def stand_run_saved(pool: Pool, args: Arguments, saved: SavedQueries) -> list[str]:
    """A saved query on one stand, with that schema's login, under its label."""
    return _with_login(pool, args.get("stand", ""), args, lambda target: _saved(pool, target, args, saved))


def _saved(pool: Pool, target: Target, args: Arguments, saved: SavedQueries) -> list[str]:
    others = [other for other in pool.registry.of_stand(target.stand) if other.database == target.database]
    schemas = [other.schema for other in others] if len({other.login for other in others}) > 1 else None
    return run_saved_query(pool.database(target), saved, args.get("name"), schemas)


def stand_top_queries(pool: Pool, args: Arguments) -> list[str]:
    """The heaviest queries of one stand's database, read under the login of the schema named."""
    target = _required_target(pool, args)
    return [target.label, *top_queries(pool.database(target), args.get("limit"))]


def stand_run(pool: Pool, args: Arguments) -> list[str]:
    """One query on the stand, or the same query on many stands at once."""
    stands = _many_stands(pool, args)
    if stands is None:
        target = _required_target(pool, args)
        lines = labelled(
            target,
            lambda: run_select(pool.database(target), args.get("query"), schemas=_database_schemas(pool, target)),
        )
        return [target.label, *lines, *_elsewhere(pool, target, lines)]
    query = args.get("query")
    check_read_only(query)  # a statement the policy refuses is refused once, before any stand is asked
    _schema_on_some(pool, stands, args)
    limit = _share(RUN_SELECT_LIMIT, len(stands))

    def with_login(target: Target) -> list[str]:
        return run_select(pool.database(target), query, limit, _database_schemas(pool, target))

    answers, late = _ask_stands(pool, stands, lambda stand: _with_login(pool, stand, args, with_login))
    return _folded(pool, stands, answers, late, empty=_answered_nothing, key="stands.no_rows")


def _elsewhere(pool: Pool, target: Target, lines: Sequence[str]) -> list[str]:
    """For an answer without rows, the other stands with the schema: what one stand lacks, another may hold.

    Asked which stand has an order, a model looked on one stand, found nothing, and named stands that do not exist.
    """
    if not (lines and isinstance(lines[-1], NothingLine)):
        return []
    registry = pool.registry
    others = [
        stand
        for stand in registry.stands()
        if stand != target.stand and any(other.schema == target.schema for other in registry.of_stand(stand))
    ]
    if not others:
        return []
    return [t("stands.elsewhere", schema=target.schema, stands=summarize(others), limit=MAX_STANDS_PER_CALL)]


def _many_stands(pool: Pool, args: Arguments) -> list[str] | None:
    """The stands of a call over several of them (stands), or None when stand names one.

    A model asked which stand has something sends stand: "*" for every stand; no stand is named so,
    and a pattern or a list in stand goes as stands.
    """
    one, many = args.get("stand"), args.get("stands")
    if many in (None, ""):
        if one in (None, ""):
            raise StandError(t("stands.no_stand_or_stands", stands=summarize(pool.registry.stands())))
        if isinstance(one, str) and names_several(one):
            return pool.registry.matching(one)
        _known_stand(pool, one)
        return None
    if one not in (None, ""):
        raise StandError(t("stands.one_or_many"))
    return pool.registry.matching(many)


def _known_stand(pool: Pool, stand: Any) -> None:
    """A stand of the registry, or its error with the way to look on several stands at once.

    Told only that there is no stand 'pg' (the server's name), a model asked the user which stand to take.
    """
    try:
        pool.registry.stand(stand)
    except StandError as exc:
        every = len(pool.registry.stands()) <= MAX_STANDS_PER_CALL
        hint = t("stands.ask_every") if every else t("stands.ask_several", limit=MAX_STANDS_PER_CALL)
        raise StandError(f"{exc} {hint}") from exc


def _share(limit: int, stands: int) -> int:
    """Rows or matches per stand of a call over several: the limit shared out, at least ROWS_PER_STAND_MIN each."""
    return max(ROWS_PER_STAND_MIN, limit // stands)


def _schema_on_some(pool: Pool, stands: Sequence[str], args: Arguments) -> None:
    """Fail as one stand would when no stand of the call has the schema; stands that lack it get a line each."""
    complaints = [_complaint(pool, stand, args) for stand in stands]
    first = complaints[0]
    if first is not None and all(complaints):
        raise first


def _complaint(pool: Pool, stand: str, args: Arguments) -> StandError | None:
    """What the registry holds against the schema on this stand, if anything."""
    try:
        pool.registry.target(stand, args.get("schema"), args.get("database"))
    except StandError as exc:
        return exc
    return None


def _each_stand(pool: Pool, stands: Sequence[str], run: Callable[[str], list[str]]) -> list[str]:
    """The lines of run on every stand, in the order of stands; the stands that have not answered in time last."""
    answers, late = _ask_stands(pool, stands, run)
    lines = [line for stand in stands if stand in answers for line in answers[stand]]
    return [*lines, *_not_in_time(late)]


def _ask_stands(
    pool: Pool, stands: Sequence[str], run: Callable[[str], list[str]]
) -> tuple[dict[str, list[str]], list[str]]:
    """Run on every stand at the same time, one thread each, for as long as the call may take.

    The answers of the stands that made it, and the stands that did not: the client waits only so long
    for the call, so the call does not wait for them. Their threads finish the statement they are running,
    and the pool keeps their connections until then; whatever they do once the call has answered counts
    for no call (answer_by). The time a call takes is that of its slowest stand, not the sum.

    Each thread runs in a copy of the call's context, so that t() speaks the server's language there:
    a thread of its own starts with the default language, English, whatever the server was told.
    """
    answers: dict[str, list[str]] = {}
    deadline = time.monotonic() + CALL_TIME_BUDGET_S

    def ask(stand: str) -> None:
        answer_by(deadline)
        try:
            lines = run(stand)
        except OverdueError:
            return  # the call answers without the stand, naming it among those that did not answer in time
        except Exception as exc:  # whatever stops a thread is the stand's line, not a lost stand
            lines = failure(pool, stand, None, exc)
        finally:
            pool.done()  # off its connections: one put away can be closed now
        if not overdue():
            answers[stand] = lines

    threads = [
        threading.Thread(
            target=contextvars.copy_context().run, args=(ask, stand), name=f"pg-explorer-mcp {stand}", daemon=True
        )
        for stand in stands
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        # A wait may end a little before time.monotonic() gets to its end (Windows), and the threads, which go by
        # that clock, would still be working for the call after it has answered.
        while thread.is_alive() and time.monotonic() < deadline:
            thread.join(max(0.0, deadline - time.monotonic()))
    late = [stand for stand in stands if stand not in answers]
    pool.answered(late, SKIPPED)  # the query log names the call's stands and their outcomes, not the last login
    pool.trim()  # the connections the call opened beyond the limit, except those a late stand still uses
    return answers, late


def _not_in_time(late: Sequence[str]) -> list[str]:
    """The stands that did not answer in time, kept whatever the budget cuts: read without them, a stand looks empty."""
    if not late:
        return []
    return [Keep(t("stands.out_of_time", stands=summarize(late), budget=CALL_TIME_BUDGET_S))]


def _folded(
    pool: Pool,
    stands: Sequence[str],
    answers: dict[str, list[str]],
    late: Sequence[str],
    *,
    empty: Callable[[list[str]], bool],
    key: str,
) -> list[str]:
    """The answers in order, with the stands that answered but found nothing folded into one line.

    Asked which of fifty stands has a row, a model reads one stand with rows and one line naming the rest.
    """
    folded = [
        stand
        for stand in stands
        if len(stands) > 1 and pool.outcomes.get(stand) == OK and stand in answers and empty(answers[stand])
    ]
    lines = [line for stand in stands if stand in answers and stand not in folded for line in answers[stand]]
    if folded:
        lines.append(t(key, stands=summarize(folded)))
    return [*lines, *_not_in_time(late)]


def _with_login(pool: Pool, stand: str, args: Arguments, run: Callable[[Target], list[str]]) -> list[str]:
    """Run with the schema's login on the stand, under its label; whatever stops it is one line under the label."""
    try:
        target = pool.registry.target(stand, args.get("schema"), args.get("database"))
    except StandError as exc:
        return failure(pool, stand, None, exc)
    try:
        answer = run(target)
    except (DatabaseUnavailableError, QueryFailedError, ToolError) as exc:
        return failure(pool, stand, target.label, exc)
    pool.note(stand, OK)
    return [target.label, *answer]


def _whole_stand(pool: Pool, stand: str, database: str | None, run: Catalog) -> list[str]:
    """The catalog of the stand's databases, as for one stand; the outcome is the best any of its databases had."""
    seen: list[str] = []

    def noted(db: Database, schemas: list[str] | None) -> list[str]:
        try:
            answer = run(db, schemas)
        except (DatabaseUnavailableError, QueryFailedError, ToolError) as exc:
            seen.append(outcome_of(exc))
            raise
        seen.append(OK)
        return answer

    try:
        lines = _each_database(pool, stand, database, noted)
    except StandError as exc:
        return failure(pool, stand, None, exc)
    pool.note(stand, next((outcome for outcome in (OK, ERROR, UNAVAILABLE) if outcome in seen), UNAVAILABLE))
    return lines


def _optional_target(pool: Pool, args: Arguments) -> Target | None:
    """The login of the schema the arguments name, or None for the whole stand."""
    stand = pool.registry.stand(args.get("stand"))
    schema = args.get("schema")
    if schema is None:
        return None
    return pool.registry.target(stand, schema, args.get("database"))


def _database_schemas(pool: Pool, target: Target) -> list[str] | None:
    """The registry's schemas of the target's database on its stand, where a missing table may be.

    None for a database read as a whole: there the hint names whatever schema the login reads it in.
    """
    sections = [other for other in pool.registry.of_stand(target.stand) if other.database == target.database]
    return _scope(sections)[1]


def _required_target(pool: Pool, args: Arguments) -> Target:
    """The login of the schema the arguments name; reading data always needs one."""
    stand = pool.registry.stand(args.get("stand"))
    return pool.registry.target(stand, args.get("schema"), args.get("database"))


def _databases(pool: Pool, stand: str, database: str | None) -> list[tuple[str, list[Target]]]:
    groups = by_database(pool.registry.of_stand(stand))
    if database is not None:
        groups = [group for group in groups if group[0].lower() == database.strip().lower()]
        if not groups:
            raise pool.registry.unknown_database(stand, database)
    return groups


def _scope(sections: Sequence[Target]) -> tuple[list[Target], list[str] | None]:
    """The logins the catalog of a database may be read through, and the schemas to keep to: None for one login.

    A database read as a whole has one login, and what it reads is the answer. One with a login per
    schema keeps to the registry's schemas, through any of its logins: the catalog is the same under each.
    """
    section = whole_database(sections)
    if section is not None:
        return [section], None
    logins: dict[str, Target] = {}
    for target in sections:
        logins.setdefault(target.login, target)
    return list(logins.values()), [target.schema for target in sections]


def _catalog(pool: Pool, sections: Sequence[Target], run: Catalog, down: Down) -> list[str]:
    """Run a catalog query through the first login of the database that connects.

    A login the server turned down is followed by the next one. A host that did not
    answer goes into down for the rest of the call, and nothing else on it is tried: a
    stand behind a dropped VPN costs one timeout, not one per login and database.
    """
    logins, schemas = _scope(sections)
    attempts = [target for target in logins if target.address not in down][:CATALOG_ATTEMPTS]
    if not attempts:
        raise DatabaseUnavailableError(down[logins[0].address], host_down=True)
    for target in attempts[:-1]:
        answer = _attempt(pool, target, schemas, run, down, last=False)
        if answer is not None:
            return answer
    return _attempt(pool, attempts[-1], schemas, run, down, last=True) or []  # the last one raises, never None


def _attempt(
    pool: Pool,
    target: Target,
    schemas: list[str] | None,
    run: Catalog,
    down: Down,
    *,
    last: bool,
) -> list[str] | None:
    try:
        return run(pool.database(target), schemas)
    except DatabaseUnavailableError as exc:
        if exc.host_down:
            down[target.address] = str(exc)
        if exc.host_down or last:
            raise
        return None  # the server turned this login down: the next one may do


def _each_database(
    pool: Pool, stand: str, database: str | None, run: Catalog, *, out_of_time: Sequence[str] = ()
) -> list[str]:
    """The lines of run on every database, in name order: one failing does not hide the others.

    out_of_time is what ends the answer where the time budget of the call runs out between two databases:
    the next one takes no connection (Pool.database raises OverdueError), and what the databases before it
    read stands, as health.report keeps it within one. Without it the error goes on: a thread of a call over
    several stands whose call has answered keeps nothing.
    """
    lines: list[str] = []
    down: Down = {}
    for name, sections in _databases(pool, stand, database):
        lines.append(f"{stand} / {name}")
        try:
            lines.extend(_catalog(pool, sections, run, down))
        except OverdueError:
            if not out_of_time:
                raise
            lines.extend(out_of_time)
            break
        except (DatabaseUnavailableError, QueryFailedError, ToolError) as exc:
            lines.append(f"  {exc}")  # one database failing does not hide the others
    return lines


def _table_target(pool: Pool, args: Arguments) -> tuple[Target, str]:
    """The login of the schema the table lives in, and the table's bare name."""
    stand = pool.registry.stand(args.get("stand"))
    table, schema = split_name(args.get("table"), args.get("schema") or None)
    carried = split_qualified(table)[0]
    if schema and carried is not None:  # the name carries another schema than the argument: no guessing which
        raise ToolError(t("error.schema_conflict", name=table, schema=carried.strip().strip('"'), argument=schema))
    if schema:
        return pool.registry.target(stand, schema, args.get("database")), table
    found: list[tuple[str, str]] = []
    unreachable: tuple[str, DatabaseUnavailableError] | None = None  # a database that could not be asked, with its name
    down: Down = {}
    for name, targets in _databases(pool, stand, args.get("database")):
        try:
            rows = _catalog(pool, targets, lambda db, schemas: _find(db, table, schemas), down)
        except DatabaseUnavailableError as exc:
            unreachable = name, exc
            continue
        found.extend((name, schema_name) for schema_name in rows)
    if len(found) == 1:
        name, schema_name = found[0]
        return pool.registry.target(stand, schema_name, name), table
    if found:
        options = ", ".join(f"{name}.{schema_name}.{table}" for name, schema_name in found)
        raise StandError(t("stands.table_in_several", name=table, stand=stand, options=options))
    if unreachable is not None:
        # No database could be asked: the failure names the stand and the last database tried, as labelled does.
        database, lost = unreachable
        raise DatabaseUnavailableError(f"{stand} / {database}: {lost}", host_down=lost.host_down) from lost
    raise StandError(t("stands.table_not_found", name=table, stand=stand))


def _find(db: Database, table: str, schemas: list[str] | None) -> list[str]:
    """Schemas among these, or any the login reads, that hold the table; unquoted names fold to lower case."""
    rows = relations_named(db, table, schemas)
    if not rows and table != table.lower():
        rows = relations_named(db, table.lower(), schemas)
    return [str(row[1]) for row in rows]
