"""Roles against a real PostgreSQL.

The role docs/role.sql makes, which reads the granted schema and writes nowhere; and a role with SELECT
on a table of a schema it may not enter, for it has no USAGE on the schema (42501).

The database, its fixtures and the helpers are in tests/db_fixtures.py."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pg8000.exceptions
import pg8000.native
import pytest

from pg_explorer_mcp.db import Database, Settings
from pg_explorer_mcp.tools import (
    ToolError,
    build_tools,
)
from tests import db_fixtures
from tests.db_fixtures import SCHEMA, connect, env_with, lines_of, never_analyzed
from tests.helpers import ROOT, PsqlFile, by_name, it_suffix

admin = db_fixtures.admin
db = db_fixtures.db

pytestmark = pytest.mark.integration

ROLE, PASSWORD, ROLE_SCHEMA = f"mcp_it_agent{it_suffix()}", "agent-secret-1", f"mcp_it_role{it_suffix()}"


def drop_role(admin: pg8000.native.Connection, role: str) -> None:
    if admin.run("SELECT 1 FROM pg_roles WHERE rolname = :name", name=role):
        admin.run(f"DROP OWNED BY {role}")
        admin.run(f"DROP ROLE {role}")


@pytest.fixture(scope="module")
def agent(admin: pg8000.native.Connection, run_psql_file: PsqlFile | None) -> Iterator[Database]:
    """A role made by docs/role.sql, run by psql the way a DBA would: in this run's container, or on the host."""
    if run_psql_file is None:
        pytest.skip("needs psql: in the run's own container, or on PATH with an external database")
    admin.run(f"DROP SCHEMA IF EXISTS {ROLE_SCHEMA} CASCADE")
    admin.run(f"CREATE SCHEMA {ROLE_SCHEMA}")
    admin.run(f"CREATE TABLE {ROLE_SCHEMA}.items (id int PRIMARY KEY)")
    admin.run(f"INSERT INTO {ROLE_SCHEMA}.items VALUES (1), (2)")
    drop_role(admin, ROLE)
    run_psql_file(
        ROOT / "docs" / "role.sql",
        {
            "role": ROLE,
            "password": PASSWORD,
            "schemas": ROLE_SCHEMA,
            "owner": Settings.from_env(os.environ).user,
        },
    )
    database = Database(env_with(PGUSER=ROLE, PGPASSWORD=PASSWORD))
    yield database
    database.close()
    admin.run(f"DROP SCHEMA {ROLE_SCHEMA} CASCADE")
    drop_role(admin, ROLE)


class TestRoleScript:
    """docs/role.sql gives a role that reads the granted schema and cannot write anywhere."""

    def test_the_role_reads_only_the_granted_schema(self, agent: Database) -> None:
        tools = by_name(build_tools(agent, str(ROOT), profile="analyst"))
        assert f"as {ROLE}" in tools["status"].call({})
        assert lines_of(tools["list_tables"]) == [f"{ROLE_SCHEMA}.items | table | {never_analyzed(agent)}"]
        assert lines_of(tools["run_select"], query=f"SELECT count(*) FROM {ROLE_SCHEMA}.items")[1] == "2"

    def test_search_shows_only_what_the_role_can_read(self, agent: Database) -> None:
        tools = by_name(build_tools(agent, str(ROOT)))
        assert lines_of(tools["search_schema"], text="item") == [
            f"{ROLE_SCHEMA}.items | table | {never_analyzed(agent)}"
        ]
        assert lines_of(tools["search_schema"], text="orders")[0].startswith("Nothing matches 'orders'.")

    @pytest.mark.usefixtures("db")  # the tables of SCHEMA, which the role cannot read
    def test_a_schema_the_role_cannot_read_is_refused_and_one_without_tables_answered(self, agent: Database) -> None:
        tools = by_name(build_tools(agent, str(ROOT)))
        refusal = rf"cannot read any table in schema '{SCHEMA}'\. Schemas with readable tables: {ROLE_SCHEMA}\."
        with pytest.raises(ToolError, match=refusal):
            tools["list_tables"].call({"schema": SCHEMA})
        with pytest.raises(ToolError, match=refusal):
            tools["search_schema"].call({"text": "order", "schema": SCHEMA})
        assert lines_of(tools["list_tables"], schema="no_such_schema") == [
            "Schema 'no_such_schema' has no tables, so these are the readable tables of all schemas:",
            f"{ROLE_SCHEMA}.items | table | {never_analyzed(agent)}",
        ]
        assert lines_of(tools["describe_table"], table="items", schema="no_such_schema")[0].startswith(
            f"{ROLE_SCHEMA}.items | table"
        )
        with pytest.raises(ToolError, match=f"No readable table or view named 'orders' in schema '{SCHEMA}'"):
            tools["describe_table"].call({"table": "orders", "schema": SCHEMA})

    def test_a_column_error_lists_only_the_tables_the_role_reads(
        self, agent: Database, admin: pg8000.native.Connection
    ) -> None:
        # PostgreSQL reports the missing column first: the privilege is checked when the plan starts
        admin.run(f"CREATE TABLE {ROLE_SCHEMA}.salaries (id int, amount numeric)")
        admin.run(f"REVOKE ALL ON {ROLE_SCHEMA}.salaries FROM {ROLE}")
        try:
            tools = by_name(build_tools(agent, str(ROOT), profile="analyst"))
            query = f"SELECT nosuch FROM {ROLE_SCHEMA}.items JOIN {ROLE_SCHEMA}.salaries USING (id)"
            with pytest.raises(ToolError, match=rf"42703.* reads: {ROLE_SCHEMA}\.items: id\.$") as caught:
                tools["run_select"].call({"query": query})
            assert "amount" not in str(caught.value)
        finally:
            admin.run(f"DROP TABLE {ROLE_SCHEMA}.salaries")

    @pytest.mark.usefixtures("agent")
    def test_the_role_cannot_write_even_with_read_only_mode_switched_off(self) -> None:
        connection = connect(PGUSER=ROLE, PGPASSWORD=PASSWORD)
        try:
            connection.run("SET default_transaction_read_only = off")
            for statement in (f"INSERT INTO {ROLE_SCHEMA}.items VALUES (3)", f"CREATE TABLE {ROLE_SCHEMA}.x (id int)"):
                with pytest.raises(pg8000.exceptions.DatabaseError, match="permission denied"):
                    connection.run(statement)
        finally:
            connection.close()


LOCKED, LOCKED_PASSWORD, LOCKED_SCHEMA = f"mcp_it_locked{it_suffix()}", "locked-secret-1", f"mcp_it_vault{it_suffix()}"


@pytest.fixture
def locked_out(admin: pg8000.native.Connection) -> Iterator[Database]:
    """A login with SELECT on one table and no USAGE on its schema: a query for it ends with 42501."""
    admin.run(f"DROP SCHEMA IF EXISTS {LOCKED_SCHEMA} CASCADE")
    drop_role(admin, LOCKED)
    admin.run(f"CREATE SCHEMA {LOCKED_SCHEMA}")
    admin.run(f"CREATE TABLE {LOCKED_SCHEMA}.secrets (id int PRIMARY KEY, body text)")
    admin.run(f"INSERT INTO {LOCKED_SCHEMA}.secrets VALUES (1, 'open')")
    admin.run(f"CREATE ROLE {LOCKED} LOGIN PASSWORD '{LOCKED_PASSWORD}'")
    admin.run(f"GRANT SELECT ON {LOCKED_SCHEMA}.secrets TO {LOCKED}")
    database = Database(env_with(PGUSER=LOCKED, PGPASSWORD=LOCKED_PASSWORD))
    yield database
    database.close()
    admin.run(f"DROP SCHEMA {LOCKED_SCHEMA} CASCADE")
    drop_role(admin, LOCKED)


class TestASchemaTheRoleMayNotEnter:
    """SELECT on a table is worth nothing without USAGE on its schema: PostgreSQL answers 42501 to the query."""

    def test_the_table_is_not_among_the_readable_ones(self, locked_out: Database) -> None:
        tools = by_name(build_tools(locked_out, str(ROOT), profile="analyst"))
        with pytest.raises(ToolError) as caught:
            tools["list_tables"].call({})
        assert f"schemas it may not enter ({LOCKED_SCHEMA})" in str(caught.value)  # and what to ask for
        assert "GRANT USAGE ON SCHEMA" in str(caught.value)
        found = tools["search_schema"].call({"text": "secret"})
        assert found.startswith("Nothing matches 'secret'.")

    def test_naming_the_table_says_what_the_role_lacks(self, locked_out: Database) -> None:
        tools = by_name(build_tools(locked_out, str(ROOT), profile="analyst"))
        for tool, arguments in (
            ("sample_rows", {"table": "secrets", "schema": LOCKED_SCHEMA}),
            ("describe_table", {"table": f"{LOCKED_SCHEMA}.secrets"}),
        ):
            with pytest.raises(ToolError) as caught:
                tools[tool].call(arguments)
            assert f"may not enter schema {LOCKED_SCHEMA}" in str(caught.value), (tool, caught.value)

    def test_with_usage_on_the_schema_the_table_is_listed_and_read(
        self, locked_out: Database, admin: pg8000.native.Connection
    ) -> None:
        admin.run(f"GRANT USAGE ON SCHEMA {LOCKED_SCHEMA} TO {LOCKED}")
        tools = by_name(build_tools(locked_out, str(ROOT), profile="analyst"))
        assert lines_of(tools["list_tables"])[0].startswith(f"{LOCKED_SCHEMA}.secrets | table")
        assert "open" in tools["sample_rows"].call({"table": "secrets", "schema": LOCKED_SCHEMA})
