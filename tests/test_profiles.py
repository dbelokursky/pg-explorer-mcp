from __future__ import annotations

from pathlib import Path

import pytest

from pg_explorer_mcp.db import Database
from pg_explorer_mcp.glossary import Glossary
from pg_explorer_mcp.queries import SavedQueries
from pg_explorer_mcp.tools import PROFILES, Tool, build_tools, connected_lines, profile_from_env
from tests.helpers import ROOT, by_name, write


def tools_for(profile: str, warning: str | None = None) -> dict[str, Tool]:
    database = Database({"PGPORT": "not-a-number"})  # never connects: building tools needs no database
    warnings = [warning] if warning else []
    return {tool.name: tool for tool in build_tools(database, str(ROOT), profile=profile, warnings=warnings)}


def test_the_status_warns_when_the_role_is_a_superuser() -> None:
    """The read-only role of docs/role.sql is the first layer of the defence (ADR 0002); a superuser says
    it is not there, and the status says so — and stays quiet for an ordinary role, and for an info
    that carries no verdict at all."""
    base = {
        "database": "shop",
        "user": "agent",
        "server_version": "16.4",
        "read_only": "on",
        "statement_timeout": "5s",
    }
    plain = connected_lines({**base, "is_superuser": "off"}, 8000)
    root = connected_lines({**base, "is_superuser": "on"}, 8000)
    assert len(plain) == 2
    assert root[2:] == [
        "warning: the role connects as a superuser. Give the agent the read-only role of docs/role.sql "
        "instead: for a superuser, READ ONLY is not the boundary it is for an ordinary role"
    ]
    assert connected_lines(base, 8000) == plain


@pytest.mark.parametrize(
    ("env", "expected"),
    [({}, ("explore", None)), ({"PG_EXPLORER_MCP_PROFILE": " Analyst "}, ("analyst", None))],
)
def test_profile_comes_from_the_environment(env: dict[str, str], expected: tuple[str, None]) -> None:
    assert profile_from_env(env) == expected


def test_unknown_profile_falls_back_to_the_strictest_with_a_warning() -> None:
    profile, warning = profile_from_env({"PG_EXPLORER_MCP_PROFILE": "admin"})
    assert profile == "schema"
    assert warning is not None
    assert "PG_EXPLORER_MCP_PROFILE='admin'" in warning
    status = tools_for(profile, warning)["status"].call({})
    assert "profile: schema (status, list_tables, search_schema, describe_table, schema_diagram)" in status
    # Said in the answer too, which no size limit binds: a model told "read only = on" still offered to delete.
    assert "access: read only. Nothing can be inserted, changed or deleted through this server" in status
    assert "warning: PG_EXPLORER_MCP_PROFILE='admin'" in status


# run_saved_query is offered only when the group saved queries (queries.py), top_queries only when the
# environment asks for it (ADR 0014): their place in the list, not their presence, is what the profile decides.
CONDITIONAL = ("run_saved_query", "top_queries")


@pytest.mark.parametrize(("profile", "names"), PROFILES.items())
def test_each_profile_offers_its_tools_in_a_fixed_order(profile: str, names: tuple[str, ...]) -> None:
    assert tuple(tools_for(profile)) == tuple(name for name in names if name not in CONDITIONAL)


def test_saved_queries_add_their_tool_where_the_profile_says(tmp_path: Path) -> None:
    file = tmp_path / "queries.conf"
    file.write_text("[one]\nquery = SELECT 1\n", encoding="utf-8")
    saved = SavedQueries.from_env({"PG_EXPLORER_MCP_QUERIES_FILE": str(file)})
    tools = build_tools(Database({"PGPORT": "not-a-number"}), str(ROOT), profile="analyst", saved=saved)
    assert tuple(tool.name for tool in tools) == tuple(name for name in PROFILES["analyst"] if name != "top_queries")


def test_the_flag_adds_top_queries_to_the_analyst_alone() -> None:
    """PG_EXPLORER_MCP_TOP_QUERIES is the profile's and the flag's both (ADR 0014): the texts the tool
    shows are other sessions' work, so nothing offers it until the entry says so out loud."""
    analyst = build_tools(Database({"PGPORT": "not-a-number"}), str(ROOT), profile="analyst", top_queries_offered=True)
    assert tuple(tool.name for tool in analyst) == tuple(
        name
        for name in PROFILES["analyst"]
        if name != "run_saved_query"  # no queries.conf in this test
    )
    explore = build_tools(Database({"PGPORT": "not-a-number"}), str(ROOT), profile="explore", top_queries_offered=True)
    assert "top_queries" not in tuple(tool.name for tool in explore)
    status = by_name(analyst)["status"].call({})
    assert "top_queries" in next(line for line in status.splitlines() if line.startswith("profile: "))
    assert "top_queries" not in tools_for("analyst")


def test_status_keeps_naming_the_conditional_tool_the_builder_offered(tmp_path: Path) -> None:
    """The tools status names (Server.offered) are fixed when the tools are built, as tools/list is: the saved queries
    emptied afterwards take the tool out of neither, and the profile line goes on naming it."""
    file = write(tmp_path / "queries.conf", "[one]\nquery = SELECT 1\n")
    saved = SavedQueries.from_env({"PG_EXPLORER_MCP_QUERIES_FILE": str(file)})
    tools = by_name(build_tools(Database({"PGPORT": "not-a-number"}), str(ROOT), profile="analyst", saved=saved))
    write(file, "")
    status = tools["status"].call({})
    assert "run_saved_query" in tools
    assert next(line for line in status.splitlines() if line.startswith("profile: ")).endswith("run_saved_query)")
    assert "saved queries:" not in status  # the file as it is now holds none


def test_only_analysts_may_ask_explain_to_run_the_query() -> None:
    assert "analyze" not in tools_for("explore")["explain_query"].properties
    assert "analyze" in tools_for("analyst")["explain_query"].properties


def test_an_argument_is_listed_as_it_was() -> None:
    """Both builders build their arguments with argument() now: a string with its text, and analyze a boolean."""
    assert tools_for("analyst")["explain_query"].describe()["inputSchema"] == {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "One SQL statement."},
            "analyze": {"type": "boolean", "description": "Run the query for real timings."},
        },
        "required": ["query"],
        "additionalProperties": False,
    }
    assert tools_for("explore")["search_schema"].describe()["inputSchema"]["properties"]["schema"] == {
        "type": "string",
        "description": "Schema to look in; omit for every readable schema.",
    }


def test_the_saved_query_tool_is_listed_as_it_was(tmp_path: Path) -> None:
    file = tmp_path / "queries.conf"
    file.write_text("[one]\nquery = SELECT 1\n", encoding="utf-8")
    saved = SavedQueries.from_env({"PG_EXPLORER_MCP_QUERIES_FILE": str(file)})
    tools = build_tools(Database({"PGPORT": "not-a-number"}), str(ROOT), profile="analyst", saved=saved)
    assert by_name(tools)["run_saved_query"].describe()["inputSchema"] == {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": 'Name of a query the group saved, e.g. "orders_by_status".'}
        },
        "required": ["name"],
        "additionalProperties": False,
    }


def test_status_keeps_the_order_of_its_blocks_whatever_is_configured(
    unreachable_env: dict[str, str], tmp_path: Path
) -> None:
    """The frame is one builder now: the catalogs come before the warnings, and the warnings before the database."""
    glossary_file = write(tmp_path / "glossary.conf", "[term orders]\nen = Orders of the shop\n")
    queries_file = write(tmp_path / "queries.conf", "[one]\nquery = SELECT 1\n")
    glossary = Glossary.from_env({"PG_EXPLORER_MCP_GLOSSARY_FILE": str(glossary_file)})
    saved = SavedQueries.from_env({"PG_EXPLORER_MCP_QUERIES_FILE": str(queries_file)})
    status = build_tools(
        Database(unreachable_env),
        str(ROOT),
        warnings=["a warning of start-up"],
        glossary=glossary,
        saved=saved,
    )[0]
    lines = status.call({}).splitlines()
    starts = (
        "profile: ",
        "language: ",
        "query log: ",
        "glossary: ",
        "saved queries: ",
        "warning: ",
        "database: unavailable",
    )
    places = [next(i for i, line in enumerate(lines) if line.startswith(start)) for start in starts]
    assert places == sorted(places), lines
