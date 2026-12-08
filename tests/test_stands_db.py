"""Many stands against a real PostgreSQL: stands emulated on one server, a login per schema (ADR 0006).

Run them with PG_EXPLORER_MCP_IT=1 and the usual PG* variables pointing at a database where the tests may
create and drop the schemas mcp_it_billing and mcp_it_orders, the roles of the same names and the role
mcp_it_reader, with a superuser login that may also create and drop the database mcp_it_stand next to
it. Most stands of the test registry point at the first database; dev4 and ift1 point at the second,
where billing holds other rows and orders is built differently, so that stands answer differently;
each schema's role logs in with a password from a password file of the test's own. ift2 is one section
named after mcp_it_reader, which reads both schemas of the first database: a database the registry
holds one login for is read as a whole through it, as a connection imported from DBeaver is.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pg8000.native
import pytest

import install
from pg_explorer_mcp import passwords, sqlguard, stand_tools
from pg_explorer_mcp.budget import MIN_BUDGET
from pg_explorer_mcp.db import Database, Settings
from pg_explorer_mcp.querylog import QueryLog
from pg_explorer_mcp.stand_tools import build_stand_tools
from pg_explorer_mcp.stands import Pool, load_registry
from pg_explorer_mcp.tools import Tool, ToolError
from tests.helpers import ROOT, Memory, it_suffix, unreachable_database_env

pytestmark = pytest.mark.integration

BILLING = f"mcp_it_billing{it_suffix()}"
ORDERS = f"mcp_it_orders{it_suffix()}"
READER = (
    f"mcp_it_reader{it_suffix()}"  # a role that reads both schemas of the first database, and has no schema of its own
)
OTHER_DATABASE = f"mcp_it_stand{it_suffix()}"  # a second database: the stand that points at it answers differently
PASSWORDS = {BILLING: "billing-secret", ORDERS: "orders-secret", READER: "reader-secret"}

FIXTURES = (
    f"DROP SCHEMA IF EXISTS {BILLING}, {ORDERS} CASCADE",
    f"CREATE SCHEMA {BILLING}",
    f"CREATE SCHEMA {ORDERS}",
    f"CREATE TABLE {BILLING}.invoices (id int PRIMARY KEY, amount numeric(10,2) NOT NULL)",
    f"COMMENT ON TABLE {BILLING}.invoices IS 'Счета'",
    f"INSERT INTO {BILLING}.invoices VALUES (1, 100), (2, 250.5)",
    f"CREATE TABLE {ORDERS}.orders (id int PRIMARY KEY, invoice_id int NOT NULL)",
    f"INSERT INTO {ORDERS}.orders VALUES (10, 1), (11, 2), (12, 2)",
    f"CREATE TABLE {ORDERS}.invoices (id int)",  # the same name as in billing
)
# The second database. Stand dev4 reads its billing: the table again, with other rows. Stand ift1 reads
# its orders, built differently, and the schema the first database lacks, for compare_schema.
OTHER_FIXTURES = (
    f"CREATE SCHEMA {BILLING}",
    f"CREATE TABLE {BILLING}.invoices (id int PRIMARY KEY, amount numeric(10,2) NOT NULL)",
    f"INSERT INTO {BILLING}.invoices VALUES (1, 10), (2, 20), (3, 30)",
    f"CREATE SCHEMA {ORDERS}",
    f"CREATE TABLE {ORDERS}.orders (id int PRIMARY KEY, invoice_id int CHECK (invoice_id > 0), note text DEFAULT '')",
    f"CREATE INDEX orders_invoice_idx ON {ORDERS}.orders (invoice_id)",
    f"CREATE TABLE {ORDERS}.shipments ()",  # a table without columns
    "CREATE SCHEMA mcp_it_ghost",  # exists, holds nothing
)


def connect(database: str | None = None) -> pg8000.native.Connection:
    s = Settings.from_env(os.environ)
    return pg8000.native.Connection(
        user=s.user, password=s.password, host=s.host, port=s.port, database=database or s.database
    )


def drop_role(admin: pg8000.native.Connection, role: str) -> None:
    if admin.run("SELECT 1 FROM pg_roles WHERE rolname = :name", name=role):
        admin.run(f"DROP OWNED BY {role}")
        admin.run(f"DROP ROLE {role}")


def registry_text(settings: Settings, dead_port: str) -> str:
    live = f"host={settings.host}\nport={settings.port}\ndbname={settings.database}\n"
    other = f"host={settings.host}\nport={settings.port}\ndbname={OTHER_DATABASE}\n"
    dead = f"host=127.0.0.1\nport={dead_port}\ndbname={settings.database}\nconnect_timeout=2\n"
    return (
        f"[dev1.shop.{BILLING}]\n{live}\n"
        f"[dev1.shop.{ORDERS}]\n{live}\n"
        f"[dev2.shop.mcp_it_aaa]\n{live}\n"  # a role the server does not have, first in line
        f"[dev2.shop.{BILLING}]\n{live}\n"
        f"[dev3.shop.mcp_it_ghost]\n{live}user={BILLING}\n\n"  # a schema the database does not have
        f"[dev3.shop.mcp_it_void]\n{live}user={ORDERS}\n\n"  # another, under another login: a login per schema
        f"[dev4.shop.{BILLING}]\n{other}\n"  # the same schema in the second database: other rows
        f"[dev9.shop.{BILLING}]\n{dead}\n"
        f"[ift1.shop.{ORDERS}]\n{other}\n"  # the second database again: the same schema built differently
        f"[ift1.shop.mcp_it_ghost]\n{other}user={ORDERS}\n\n"  # what the first database lacks
        f"[ift2.shop.{READER}]\n{live}\n"  # one login for the whole database, the section named after it
    )


@pytest.fixture(scope="module")
def pool(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Pool]:
    admin = connect()
    admin.run(f"DROP DATABASE IF EXISTS {OTHER_DATABASE} WITH (FORCE)")  # its grants would keep the roles alive
    for statement in FIXTURES:
        admin.run(statement)
    for role, password in PASSWORDS.items():
        drop_role(admin, role)
        admin.run(f"CREATE ROLE {role} LOGIN PASSWORD '{password}'")
    # As the Windows job creates its database: the cluster's own encoding may not be UTF-8.
    admin.run(f"CREATE DATABASE {OTHER_DATABASE} TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C'")
    other = connect(OTHER_DATABASE)
    for statement in OTHER_FIXTURES:
        other.run(statement)
    for database in (admin, other):  # the roles belong to the cluster, their privileges to each database
        for role in (BILLING, ORDERS):
            database.run(f"GRANT USAGE ON SCHEMA {role} TO {role}")
            database.run(f"GRANT SELECT ON ALL TABLES IN SCHEMA {role} TO {role}")
    for schema in (BILLING, ORDERS):  # the reader reads both schemas, in the first database only
        admin.run(f"GRANT USAGE ON SCHEMA {schema} TO {READER}")
        admin.run(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {READER}")
    other.close()
    folder = tmp_path_factory.mktemp("stands")
    passfile = folder / "pgpass"
    passfile.write_text("".join(f"*:*:*:{role}:{password}\n" for role, password in PASSWORDS.items()), encoding="utf-8")
    passfile.chmod(0o600)
    stands_file = folder / "stands.conf"
    dead_port = unreachable_database_env()["PGPORT"]
    stands_file.write_text(registry_text(Settings.from_env(os.environ), dead_port), encoding="utf-8")
    registry = load_registry({"PG_EXPLORER_MCP_STANDS": "*"}, [stands_file])
    assert registry is not None
    assert registry.warnings == []
    stands = Pool(registry, dict(os.environ, PGPASSFILE=str(passfile)), limit=2)
    yield stands
    stands.close()
    admin.run(f"DROP DATABASE {OTHER_DATABASE} WITH (FORCE)")
    admin.run(f"DROP SCHEMA {BILLING}, {ORDERS} CASCADE")
    for role in PASSWORDS:
        drop_role(admin, role)
    admin.close()


def by_name(tools: list[Tool]) -> dict[str, Tool]:
    return {tool.name: tool for tool in tools}


def billing_stands(folder: Path, count: int) -> Pool:
    """A pool of stands dev1 to dev<count>, each the billing schema of the first database under its own login."""
    settings = Settings.from_env(os.environ)
    live = f"host={settings.host}\nport={settings.port}\ndbname={settings.database}\n"
    stands_file = folder / "billing.conf"
    stands_file.write_text("".join(f"[dev{n}.shop.{BILLING}]\n{live}\n" for n in range(1, count + 1)), encoding="utf-8")
    registry = load_registry({"PG_EXPLORER_MCP_STANDS": "*"}, [stands_file])
    assert registry is not None
    passfile = folder / "pgpass"
    passfile.write_text(f"*:*:*:{BILLING}:{PASSWORDS[BILLING]}\n", encoding="utf-8")
    passfile.chmod(0o600)
    return Pool(registry, dict(os.environ, PGPASSFILE=str(passfile)), limit=2)


@pytest.fixture(scope="module")
def tools(pool: Pool) -> dict[str, Tool]:
    return by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))


def lines_of(tool: Tool, **arguments: object) -> list[str]:
    return tool.call(arguments).splitlines()


def names_of(lines: list[str]) -> list[str]:
    return [line.split(" | ")[0] for line in lines]


class TestStatus:
    def test_lists_the_stands(self, tools: dict[str, Tool]) -> None:
        assert "stands: 7 (dev1–dev4, dev9, ift1–ift2), connections in the registry: 11" in lines_of(tools["status"])

    def test_checks_a_stand_with_a_login_of_its_own(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["status"], stand="dev1")
        checked = lines.index(f"checked with dev1 / shop / {BILLING}")
        assert lines[checked + 1].startswith("warning: the password comes from ")  # the password file of this test
        assert lines[checked + 2].startswith("database: connected to ")
        assert f" as {BILLING}, PostgreSQL " in lines[checked + 2]
        assert "read only = on" in lines[-1]

    def test_a_password_in_the_store_logs_in_and_wins_over_the_password_file(
        self, tools: dict[str, Tool], own_password_store: Memory
    ) -> None:
        own_password_store.text = "".join(f"*:*:*:{role}:{password}\n" for role, password in PASSWORDS.items())
        lines = lines_of(tools["status"], stand="dev1")
        checked = lines.index(f"checked with dev1 / shop / {BILLING}")
        assert lines[checked + 1] == "password: from the password store"
        assert lines[checked + 2].startswith("database: connected to ")
        assert any(line.startswith("password store: ") for line in lines[:checked])
        assert not any("in clear text" in line for line in lines)

    def test_a_broken_login_does_not_hide_a_working_one(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["status"], stand="dev2")
        refused = lines.index("checked with dev2 / shop / mcp_it_aaa")
        assert lines[refused + 1] == "password: not set. Put it into the password store: python3 install.py password"
        assert lines[refused + 2].startswith("database: unavailable.")
        assert lines[refused + 3] == f"checked with dev2 / shop / {BILLING}"
        assert f" as {BILLING}, PostgreSQL " in lines[refused + 5]

    def test_an_unreachable_stand_is_reported(self, tools: dict[str, Tool]) -> None:
        assert lines_of(tools["status"], stand="dev9")[-1].startswith("database: unavailable.")


class TestStructure:
    def test_list_tables_covers_the_schemas_of_the_registry(self, tools: dict[str, Tool]) -> None:
        assert names_of(lines_of(tools["list_tables"], stand="dev1")) == [
            "dev1 / shop",
            f"{BILLING}.invoices",
            f"{ORDERS}.invoices",
            f"{ORDERS}.orders",
        ]

    def test_one_schema_is_listed_with_its_own_login(self, tools: dict[str, Tool]) -> None:

        assert names_of(lines_of(tools["list_tables"], stand="dev1", schema=ORDERS)) == [
            f"dev1 / shop / {ORDERS}",
            f"{ORDERS}.invoices",
            f"{ORDERS}.orders",
        ]

    def test_a_name_with_its_schema_and_the_same_schema_argument_is_one_table(self, tools: dict[str, Tool]) -> None:
        """A model often sends both: "mcp_it_billing.invoices" and schema "mcp_it_billing"."""
        alone = lines_of(tools["describe_table"], stand="dev1", table="invoices", schema=BILLING)
        assert lines_of(tools["describe_table"], stand="dev1", table=f"{BILLING}.invoices", schema=BILLING) == alone
        with pytest.raises(ToolError, match="names schema"):
            lines_of(tools["describe_table"], stand="dev1", table=f"{ORDERS}.orders", schema=BILLING)

    def test_the_catalog_falls_back_to_the_next_login(self, tools: dict[str, Tool]) -> None:
        assert names_of(lines_of(tools["list_tables"], stand="dev2")) == ["dev2 / shop", f"{BILLING}.invoices"]

    def test_schemas_missing_from_the_database_are_named(self, tools: dict[str, Tool]) -> None:
        assert lines_of(tools["list_tables"], stand="dev3") == [
            "dev3 / shop",
            "  No tables or views in mcp_it_ghost, mcp_it_void: these schemas are empty or missing in this database.",
        ]

    def test_an_unreachable_stand_is_a_line_not_an_error(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["list_tables"], stand="dev9")
        assert (len(lines), lines[0]) == (2, "dev9 / shop")

    def test_search_covers_the_whole_stand(self, tools: dict[str, Tool]) -> None:
        found = names_of(lines_of(tools["search_schema"], stand="dev1", text="invoice"))
        assert found[0] == "dev1 / shop"
        assert {f"{BILLING}.invoices", f"{ORDERS}.invoices"} <= set(found)
        assert any(name.startswith(f"{ORDERS}.orders.invoice_id") for name in found)

    def test_search_in_one_schema_uses_its_login(self, tools: dict[str, Tool]) -> None:
        found = names_of(lines_of(tools["search_schema"], stand="dev1", text="invoice", schema=ORDERS))
        assert found[0] == f"dev1 / shop / {ORDERS}"
        assert all(name.startswith(ORDERS) for name in found[1:])

    def test_database_keeps_to_one_database_whatever_the_case(self, tools: dict[str, Tool]) -> None:
        assert lines_of(tools["list_tables"], stand="dev1", database="SHOP")[0] == "dev1 / shop"

    def test_describe_finds_the_schema_of_a_table(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["describe_table"], stand="dev1", table="Orders")
        assert lines[0] == f"dev1 / shop / {ORDERS}"
        assert lines[1].startswith(f"{ORDERS}.orders")

    def test_a_table_in_two_schemas_asks_which(self, tools: dict[str, Tool]) -> None:
        options = rf"shop\.{BILLING}\.invoices, shop\.{ORDERS}\.invoices"
        with pytest.raises(ToolError, match=rf"'invoices' exists in several schemas of dev1: {options}\."):
            tools["describe_table"].call({"stand": "dev1", "table": "invoices"})
        assert lines_of(tools["describe_table"], stand="dev1", table=f"{BILLING}.invoices")[0] == (
            f"dev1 / shop / {BILLING}"
        )

    def test_schema_diagram_reads_the_schema_with_its_login(self, tools: dict[str, Tool]) -> None:
        assert lines_of(tools["schema_diagram"], stand="dev1", schema=ORDERS) == [
            f"%% dev1 / shop / {ORDERS}",
            "erDiagram",
            f"  %% schema {ORDERS}: 2 tables, 0 relationships",
            "  invoices",
            "  orders {",
            "    integer id PK",
            "  }",
        ]

    def test_a_missing_table_is_not_found(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match="No table or view 'parcels' in the schemas of dev1"):
            tools["describe_table"].call({"stand": "dev1", "table": "parcels"})


class TestWholeDatabase:
    """ift2: one section, named after a login that reads both schemas; the registry knows no schema of it."""

    def test_list_schemas_comes_from_the_catalog(self, tools: dict[str, Tool]) -> None:
        assert lines_of(tools["list_schemas"], stand="ift2") == [f"ift2 / shop: {BILLING}, {ORDERS}"]
        assert lines_of(tools["list_schemas"], stand="dev4") == [f"dev4 / shop: {BILLING}"]  # one section too
        assert lines_of(tools["list_schemas"], stand="dev1") == [f"dev1 / shop: {BILLING}, {ORDERS}"]  # the registry

    def test_list_tables_shows_what_the_login_reads(self, tools: dict[str, Tool]) -> None:
        assert names_of(lines_of(tools["list_tables"], stand="ift2")) == [
            "ift2 / shop",
            f"{BILLING}.invoices",
            f"{ORDERS}.invoices",
            f"{ORDERS}.orders",
        ]
        assert names_of(lines_of(tools["list_tables"], stand="dev4")) == ["dev4 / shop", f"{BILLING}.invoices"]
        found = names_of(lines_of(tools["search_schema"], stand="ift2", text="invoice"))
        assert {f"{BILLING}.invoices", f"{ORDERS}.invoices"} <= set(found)

    def test_any_schema_is_read_through_the_login(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["run_select"], stand="ift2", schema=ORDERS, query="SELECT count(*) FROM orders")
        assert lines[:3] == [f"ift2 / shop / {ORDERS}", "count", "3"]
        query = "SELECT current_user, current_setting('search_path')"
        assert lines_of(tools["run_select"], stand="ift2", schema=BILLING, query=query)[2] == (
            f"{READER} | {BILLING}, public"
        )
        # a schema the database lacks goes on the search path all the same: PostgreSQL does not mind
        assert lines_of(tools["run_select"], stand="ift2", schema="nowhere", query="SELECT 1")[2] == "1"
        assert lines_of(tools["list_tables"], stand="ift2", schema=ORDERS)[0] == f"ift2 / shop / {ORDERS}"

    def test_a_table_is_found_in_the_schemas_the_login_reads(self, tools: dict[str, Tool]) -> None:
        options = rf"shop\.{BILLING}\.invoices, shop\.{ORDERS}\.invoices"
        with pytest.raises(ToolError, match=rf"'invoices' exists in several schemas of ift2: {options}\."):
            tools["describe_table"].call({"stand": "ift2", "table": "invoices"})
        assert lines_of(tools["describe_table"], stand="ift2", table=f"{BILLING}.invoices")[0] == (
            f"ift2 / shop / {BILLING}"
        )
        assert lines_of(tools["sample_rows"], stand="ift2", table="orders", limit=1)[:2] == [
            f"ift2 / shop / {ORDERS}",
            f"{ORDERS}.orders:",
        ]
        with pytest.raises(ToolError, match="No table or view 'parcels' in the schemas of ift2 the server can read"):
            tools["describe_table"].call({"stand": "ift2", "table": "parcels"})

    def test_a_missing_table_is_pointed_to_with_its_schema(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match=f"42P01.* readable as {ORDERS}\\.orders: write the name with its schema"):
            tools["run_select"].call({"stand": "ift2", "schema": BILLING, "query": "SELECT count(*) FROM orders"})

    def test_compare_reads_the_schema_through_the_login(self, tools: dict[str, Tool]) -> None:
        assert lines_of(tools["compare_schema"], stand_a="dev1", stand_b="ift2", schema=ORDERS) == [
            f"dev1 / shop / {ORDERS}  vs  ift2 / shop / {ORDERS}",
            "identical: 2 tables, 3 columns",
        ]

    def test_status_checks_the_one_login(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["status"], stand="ift2")
        checked = lines.index(f"checked with ift2 / shop / {READER}")
        assert lines[checked - 1] == f"ift2 / shop: {BILLING}, {ORDERS}"
        assert lines[checked + 1].startswith("warning: the password comes from ")
        assert f" as {READER}, PostgreSQL " in lines[checked + 2]


class TestCompareSchema:
    """One schema on two stands: ift1 reads the second database, where orders is built differently."""

    def test_differences_are_listed_by_table(self, tools: dict[str, Tool]) -> None:
        index = f"CREATE INDEX orders_invoice_idx ON {ORDERS}.orders USING btree (invoice_id)"
        assert lines_of(tools["compare_schema"], stand_a="dev1", stand_b="ift1", schema=ORDERS) == [
            f"dev1 / shop / {ORDERS}  vs  ift1 / shop / {ORDERS}",
            "only on dev1:",
            f"  {ORDERS}.invoices | table",
            "only on ift1:",
            f"  {ORDERS}.shipments | table",
            "differ:",
            f"  {ORDERS}.orders.invoice_id: dev1 integer NOT NULL | ift1 integer",
            f"  {ORDERS}.orders.note only on ift1: text DEFAULT ''::text",
            f"  {ORDERS}.orders: constraint orders_invoice_id_check only on ift1: CHECK (invoice_id > 0)",
            f"  {ORDERS}.orders: index orders_invoice_idx only on ift1: {index}",
        ]

    def test_many_stands_against_a_reference(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["compare_schema"], stand_a="dev1", stands="dev*", schema=BILLING)
        assert lines[0] == f"dev1 / shop / {BILLING}  vs  4 stands:"
        assert f"dev2 / shop / {BILLING}: same as dev1" in lines
        assert f"dev4 / shop / {BILLING}: same as dev1" in lines
        assert "no schema" in lines[lines.index("dev3") + 1]  # the registry has no login for billing there
        assert any(line.startswith(f"  dev9 / shop / {BILLING}: ") for line in lines)
        assert lines[-1] == "same as dev1: 2; different: 0; not checked: 2"

    def test_a_few_stands_get_the_full_differences(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["compare_schema"], stand_a="dev1", stands="ift1", schema=ORDERS)
        assert lines[0] == f"dev1 / shop / {ORDERS}  vs  1 stands:"
        assert lines[1] == f"ift1 / shop / {ORDERS}"
        assert f"  {ORDERS}.orders.invoice_id: dev1 integer NOT NULL | ift1 integer" in lines
        assert lines[-1] == "same as dev1: 0; different: 1; not checked: 0"

    @pytest.mark.parametrize("stand_b", ["dev2", "dev4"])  # the same database, and the other one with other rows
    def test_the_same_structure_is_one_line_whatever_the_rows(self, tools: dict[str, Tool], stand_b: str) -> None:
        assert lines_of(tools["compare_schema"], stand_a="dev1", stand_b=stand_b, schema=BILLING) == [
            f"dev1 / shop / {BILLING}  vs  {stand_b} / shop / {BILLING}",
            "identical: 1 table, 2 columns",
        ]

    @pytest.mark.parametrize(("stand_a", "stand_b"), [("dev3", "ift1"), ("ift1", "dev3")])
    def test_a_schema_the_database_lacks_is_an_error(self, tools: dict[str, Tool], stand_a: str, stand_b: str) -> None:
        # ift1 has the schema, empty; the database of dev3 has no such schema at all
        with pytest.raises(ToolError) as caught:
            tools["compare_schema"].call({"stand_a": stand_a, "stand_b": stand_b, "schema": "mcp_it_ghost"})
        assert str(caught.value) == (
            "Stand dev3 has no schema 'mcp_it_ghost' in database shop: the registry lists it, but the database "
            "does not have it. Nothing to compare."
        )

    def test_an_unreachable_stand_is_named(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError) as caught:
            tools["compare_schema"].call({"stand_a": "dev1", "stand_b": "dev9", "schema": BILLING})
        # Windows answers a closed local port with a timeout rather than a refusal; the stand is named either way.
        assert str(caught.value).startswith(f"dev9 / shop / {BILLING}: ")
        assert "127.0.0.1:" in str(caught.value)


class TestData:
    def test_an_answer_without_rows_names_the_other_stands_with_the_schema(self, tools: dict[str, Tool]) -> None:
        query = "SELECT * FROM invoices WHERE id = 99"
        assert lines_of(tools["run_select"], stand="dev1", schema=BILLING, query=query)[-2:] == [
            "(0 rows)",
            f"Schema {BILLING} is on dev2, dev4, dev9 as well; pass stands to ask up to 100 stands in one call.",
        ]

    def test_names_resolve_in_the_schema_of_the_login(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["run_select"], stand="dev1", schema=BILLING, query="SELECT count(*) FROM invoices")
        assert lines[:3] == [f"dev1 / shop / {BILLING}", "count", "2"]

    def test_the_session_is_the_schema_login_and_read_only(self, tools: dict[str, Tool]) -> None:
        query = "SELECT current_user, current_setting('search_path'), current_setting('transaction_read_only')"
        assert lines_of(tools["run_select"], stand="dev1", schema=ORDERS, query=query)[2] == (
            f"{ORDERS} | {ORDERS}, public | on"
        )

    def test_a_login_reads_only_its_own_schema(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match=f"permission denied for schema {ORDERS}"):
            tools["run_select"].call({"stand": "dev1", "schema": BILLING, "query": f"SELECT * FROM {ORDERS}.orders"})

    def test_a_guessed_column_and_a_guessed_schema_get_the_names_there_are(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match=f"42703.* {ORDERS}\\.orders: id, invoice_id\\."):
            tools["run_select"].call({"stand": "dev1", "schema": ORDERS, "query": "SELECT order_id FROM orders"})
        with pytest.raises(ToolError, match=f"no schema 'public' .* Its schemas: {BILLING}, {ORDERS}\\."):
            tools["run_select"].call({"stand": "dev1", "schema": "public", "query": "SELECT 1"})

    def test_a_table_of_another_schema_is_pointed_to(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match=f"42P01.* in schema {ORDERS}: call again with that schema"):
            tools["run_select"].call({"stand": "dev1", "schema": BILLING, "query": "SELECT count(*) FROM orders"})

    def test_sample_rows_reads_with_the_login_of_the_table_schema(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["sample_rows"], stand="dev1", table="orders", limit=2)
        assert lines[:3] == [f"dev1 / shop / {ORDERS}", f"{ORDERS}.orders:", "id | invoice_id"]

    def test_explain_runs_with_the_schema_login(self, tools: dict[str, Tool]) -> None:
        query = "SELECT * FROM invoices"
        lines = lines_of(tools["explain_query"], stand="dev1", schema=BILLING, query=query, analyze=True)
        assert lines[0] == f"dev1 / shop / {BILLING}"
        assert any("Seq Scan on invoices" in line for line in lines)


class TestManyStands:
    """stands: the same request on several stands, each answering under its own label."""

    def test_the_same_query_answers_stand_by_stand(self, tools: dict[str, Tool]) -> None:
        query = "SELECT count(*) FROM invoices"
        assert lines_of(tools["run_select"], stands="dev4,dev1", schema=BILLING, query=query) == [
            f"dev1 / shop / {BILLING}",
            "count",
            "2",
            "(1 row)",
            f"dev4 / shop / {BILLING}",
            "count",
            "3",
            "(1 row)",
        ]

    def test_a_pattern_asks_every_stand_and_a_failure_is_one_line(self, tools: dict[str, Tool]) -> None:
        query = "SELECT count(*) FROM invoices"
        lines = lines_of(tools["run_select"], stands="dev*", schema=BILLING, query=query)
        first, second = lines[:4], lines[4:8]
        assert first == [f"dev1 / shop / {BILLING}", "count", "2", "(1 row)"]
        assert second == [f"dev2 / shop / {BILLING}", "count", "2", "(1 row)"]
        assert lines[8] == "dev3"
        assert lines[9].startswith(f"  Stand dev3 has no schema '{BILLING}' that the server has a login for.")
        assert lines[10:15] == [f"dev4 / shop / {BILLING}", "count", "3", "(1 row)", f"dev9 / shop / {BILLING}"]
        assert lines[15].startswith("  ")
        assert len(lines) == 16

    def test_the_rows_are_shared_among_the_stands(self, tools: dict[str, Tool]) -> None:
        query = "SELECT n FROM generate_series(1, 100) AS n"
        lines = lines_of(tools["run_select"], stands="dev1,dev2,dev4", schema=BILLING, query=query)
        more = "(66 rows shown, there are more: narrow the query with WHERE, ORDER BY or LIMIT)"
        assert lines.count(more) == 3
        assert len(lines) == 3 * (2 + 66 + 1)

    def test_a_query_that_fails_on_a_stand_is_one_line_there(self, pool: Pool, tools: dict[str, Tool]) -> None:
        query = f"SELECT count(*) FROM {ORDERS}.orders"  # billing may not read orders on either stand
        lines = lines_of(tools["run_select"], stands="dev1,dev4", schema=BILLING, query=query)
        assert (lines[0], lines[2], len(lines)) == (f"dev1 / shop / {BILLING}", f"dev4 / shop / {BILLING}", 4)
        assert all(f"permission denied for schema {ORDERS}" in line for line in (lines[1], lines[3]))
        assert pool.outcomes == {"dev1": "error", "dev4": "error"}

    def test_search_covers_each_stand_database_by_database(self, tools: dict[str, Tool]) -> None:
        found = names_of(lines_of(tools["search_schema"], stands="dev1,dev4", text="invoice"))
        split = found.index("dev4 / shop")
        assert found[0] == "dev1 / shop"
        assert {f"{BILLING}.invoices", f"{ORDERS}.invoices"} <= set(found[1:split])
        assert found[split + 1 :] == [f"{BILLING}.invoices"]

    def test_search_in_one_schema_uses_the_login_of_each_stand(self, tools: dict[str, Tool]) -> None:
        found = names_of(lines_of(tools["search_schema"], stands="dev1,dev4", text="invoice", schema=BILLING))
        assert found == [
            f"dev1 / shop / {BILLING}",
            f"{BILLING}.invoices",
            f"dev4 / shop / {BILLING}",
            f"{BILLING}.invoices",
        ]

    def test_stands_without_rows_are_folded_into_one_line(self, tools: dict[str, Tool]) -> None:
        """Asked which stand has a row, the model reads the stand that has it and one line naming the rest."""
        arguments = {"stands": "dev1,dev4", "schema": BILLING}
        assert lines_of(tools["run_select"], query="SELECT id FROM invoices WHERE id = 3", **arguments) == [
            f"dev4 / shop / {BILLING}",
            "id",
            "3",
            "(1 row)",
            "no rows on dev1",
        ]
        assert lines_of(tools["run_select"], query="SELECT id FROM invoices WHERE id = 99", **arguments) == [
            "no rows on dev1, dev4"
        ]
        assert lines_of(tools["search_schema"], text="zzz", **arguments) == ["nothing matches on dev1, dev4"]
        assert lines_of(tools["search_schema"], text="invoice", **arguments)[0] == f"dev1 / shop / {BILLING}"
        assert lines_of(tools["run_select"], stands="dev1", schema=BILLING, query="SELECT 1 WHERE false")[-1] == (
            "(0 rows)"  # one stand keeps its header: there is nothing to fold it into
        )

    @pytest.mark.usefixtures("russian")
    def test_stands_without_rows_are_folded_in_russian_too(self, tools: dict[str, Tool]) -> None:
        """The stands answer from threads: they must speak the call's language for their lines to fold."""
        arguments = {"stands": "dev1,dev4", "schema": BILLING}
        assert lines_of(tools["run_select"], query="SELECT id FROM invoices WHERE id = 99", **arguments) == [
            "нет строк на dev1, dev4"
        ]
        assert lines_of(tools["search_schema"], text="zzz", **arguments) == ["ничего не нашлось на dev1, dev4"]

    def test_twenty_stands_are_asked_at_once(self, pool: Pool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Twenty stands that each take a second answer in about a second, not twenty."""
        monkeypatch.delitem(sqlguard.FORBIDDEN_FUNCTIONS, "pg_sleep")  # here it stands in for a slow stand
        many = billing_stands(tmp_path, 20)
        try:
            tools = by_name(build_stand_tools(many, str(ROOT), profile="analyst"))
            started = time.monotonic()
            lines = lines_of(tools["run_select"], stands="dev*", schema=BILLING, query="SELECT pg_sleep(1), 1")
            elapsed = time.monotonic() - started
            assert elapsed < 8, elapsed  # twenty seconds one after another; here all twenty wait together
            assert [line for line in lines if line.startswith("dev")] == [
                f"dev{n} / shop / {BILLING}" for n in range(1, 21)
            ]
            assert set(many.outcomes.values()) == {"ok"}
            assert many.open_count() == 2  # the twenty connections of the call, trimmed to the limit after it
        finally:
            many.close()
        assert pool.open_count() <= pool.limit

    @pytest.mark.usefixtures("pool")  # the login and the schema
    def test_the_next_call_on_a_stand_that_answered_late_waits_for_its_statement(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The agent asks about a late stand right away, as the answer says. That call used to share the stand's
        session with the thread still running the statement: one thread's ROLLBACK ended the other's transaction
        (DECLARE CURSOR ... 25P01), and the late rows and outcome went into the call's query log line."""
        monkeypatch.delitem(sqlguard.FORBIDDEN_FUNCTIONS, "pg_sleep")  # here it stands in for a slow stand
        monkeypatch.setattr(stand_tools, "CALL_TIME_BUDGET_S", 0.5)
        late = billing_stands(tmp_path, 1)
        log = tmp_path / "queries.jsonl"
        try:
            tools = by_name(build_stand_tools(late, str(ROOT), profile="analyst", query_log=QueryLog(str(log), late)))
            slow = "SELECT n, pg_sleep(0.5) FROM generate_series(1, 3) AS n"  # three rows in a second and a half
            assert lines_of(tools["run_select"], stands="dev1", schema=BILLING, query=slow) == [
                "dev1: no answer within the 0.5 seconds of the call; ask about them in another call."
            ]
            started = time.monotonic()
            assert lines_of(tools["run_select"], stand="dev1", schema=BILLING, query="SELECT 42 AS answer") == [
                f"dev1 / shop / {BILLING}",
                "answer",
                "42",
                "(1 row)",
            ]
            assert time.monotonic() - started > 0.5  # the statement of the first call ended first
            first, second = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
            assert first["stands"] == {"dev1": "skipped"}
            assert (second["stand"], second["rows"], "stands" in second) == ("dev1", 1, False)
        finally:
            late.close()

    def test_a_list_in_stand_asks_those_stands(self, tools: dict[str, Tool]) -> None:
        arguments = {"schema": BILLING, "query": "SELECT count(*) FROM invoices"}
        lines = lines_of(tools["run_select"], stand="dev1,dev4", **arguments)
        assert lines == lines_of(tools["run_select"], stands="dev1,dev4", **arguments)
        assert lines == [
            f"dev1 / shop / {BILLING}",
            "count",
            "2",
            "(1 row)",
            f"dev4 / shop / {BILLING}",
            "count",
            "3",
            "(1 row)",
        ]

    def test_an_unreachable_stand_does_not_hide_the_others(self, tools: dict[str, Tool]) -> None:
        found = names_of(lines_of(tools["search_schema"], stands="dev9,dev4", text="invoice", schema=BILLING))
        assert found[:3] == [f"dev4 / shop / {BILLING}", f"{BILLING}.invoices", f"dev9 / shop / {BILLING}"]
        assert found[3].startswith("  ")
        assert len(found) == 4

    def test_the_query_log_has_one_line_with_the_outcome_of_each_stand(self, pool: Pool, tmp_path: Path) -> None:
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst", query_log=QueryLog(str(log), pool)))
        tools["run_select"].call({"stands": "dev1,dev4,dev9", "schema": BILLING, "query": "SELECT * FROM invoices"})
        (entry,) = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
        assert entry["stands"] == {"dev1": "ok", "dev4": "ok", "dev9": "unavailable"}
        assert (entry["outcome"], entry["rows"], entry["role"], entry["database"]) == ("ok", 5, None, None)
        assert "stand" not in entry


class TestChangedSections:
    """The registry is read again at every call: a section changed since its connection was made gets another."""

    SECTION = f"dev1.shop.{BILLING}"
    LABEL = f"dev1 / shop / {BILLING}"

    @staticmethod
    def stand(tmp_path: Path) -> tuple[Pool, dict[str, Tool], Path]:
        """One stand with its tools and its registry file: the billing login and the reader may both log in."""
        changed = billing_stands(tmp_path, 1)
        (tmp_path / "pgpass").write_text(
            f"*:*:*:{BILLING}:{PASSWORDS[BILLING]}\n*:*:*:{READER}:{PASSWORDS[READER]}\n", encoding="utf-8"
        )
        tools = by_name(build_stand_tools(changed, str(ROOT), profile="analyst"))
        return changed, tools, tmp_path / "billing.conf"

    @staticmethod
    def edit(pool: Pool, stands_file: Path, lines: str) -> None:
        """Add settings to the section of dev1, the last of the file: the last setting of a name wins, as with libpq."""
        stands_file.write_text(stands_file.read_text(encoding="utf-8") + lines, encoding="utf-8")
        assert pool.refresh()  # what the next call does first

    @staticmethod
    def noted_when_closed(database: Database, monkeypatch: pytest.MonkeyPatch) -> list[int]:
        """Where every closing of this connection is put, the closing itself going on."""
        closed: list[int] = []
        close = database.close

        def closing() -> None:
            closed.append(1)
            close()

        monkeypatch.setattr(database, "close", closing)
        return closed

    @classmethod
    def logged_in_as(cls, role: str) -> list[str]:
        """What run_select answers to SELECT current_user on the stand, logged in as this role."""
        return [cls.LABEL, "current_user", role, "(1 row)"]

    @pytest.mark.usefixtures("pool")  # the logins and the schemas
    def test_a_section_with_another_login_gets_another_connection(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        changed, tools, stands_file = self.stand(tmp_path)
        try:
            ask = {"stand": "dev1", "schema": BILLING, "query": "SELECT current_user"}
            assert lines_of(tools["run_select"], **ask) == self.logged_in_as(BILLING)
            old = changed._open[self.SECTION].database
            closed = self.noted_when_closed(old, monkeypatch)
            self.edit(changed, stands_file, f"user={READER}\n")
            assert lines_of(tools["run_select"], **ask) == self.logged_in_as(READER)
            assert changed._open[self.SECTION].database is not old
            assert closed == [1]  # no statement ran on the old connection: it was closed at once
        finally:
            changed.close()

    @pytest.mark.usefixtures("pool")  # the logins and the schemas
    def test_a_section_that_now_points_where_nothing_answers_does_not_answer_from_the_old_host(
        self, tmp_path: Path
    ) -> None:
        changed, tools, stands_file = self.stand(tmp_path)
        try:
            ask = {"stand": "dev1", "schema": BILLING, "query": "SELECT 42 AS answer"}
            assert "(1 row)" in lines_of(tools["run_select"], **ask)
            dead = unreachable_database_env()["PGPORT"]
            self.edit(changed, stands_file, f"host=127.0.0.1\nport={dead}\nconnect_timeout=2\n")
            # Refused at once on macOS and Linux; Windows waits the two seconds of the section first.
            with pytest.raises(ToolError, match=rf"127\.0\.0\.1:{dead}"):
                tools["run_select"].call(ask)  # not from the host the section named before
        finally:
            changed.close()

    @pytest.mark.usefixtures("pool")  # the logins and the schemas
    def test_the_old_connection_is_closed_when_the_statement_a_late_thread_runs_on_it_is_over(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A thread of a call that answered without its stand goes on with its statement: nothing closes under it."""
        monkeypatch.delitem(sqlguard.FORBIDDEN_FUNCTIONS, "pg_sleep")
        monkeypatch.setattr(stand_tools, "CALL_TIME_BUDGET_S", 0.5)
        changed, tools, stands_file = self.stand(tmp_path)
        try:
            slow = "SELECT n, pg_sleep(0.5) FROM generate_series(1, 6) AS n"  # three seconds
            assert lines_of(tools["run_select"], stands="dev1", schema=BILLING, query=slow) == [
                "dev1: no answer within the 0.5 seconds of the call; ask about them in another call."
            ]
            old = changed._open[self.SECTION].database
            closed = self.noted_when_closed(old, monkeypatch)
            self.edit(changed, stands_file, f"user={READER}\n")
            started = time.monotonic()
            ask = {"stand": "dev1", "schema": BILLING, "query": "SELECT current_user"}
            assert lines_of(tools["run_select"], **ask) == self.logged_in_as(READER)
            assert time.monotonic() - started < 2  # it did not wait for the statement of the old connection
            assert closed == []  # which goes on: the old connection is the late thread's until it is over
            [thread] = [thread for thread in threading.enumerate() if thread.name == "pg-explorer-mcp dev1"]
            thread.join(10)
            assert closed == [1]
        finally:
            changed.close()

    @pytest.mark.usefixtures("pool")  # the logins and the schemas
    def test_a_thread_of_a_call_that_is_over_asks_with_the_section_as_it_is_now(self, tmp_path: Path) -> None:
        """A late thread holds the registry as it was when its call began: it must not bring the old section back."""
        changed, tools, stands_file = self.stand(tmp_path)
        try:
            lines_of(tools["run_select"], stand="dev1", schema=BILLING, query="SELECT 1")
            stale = changed.registry.target("dev1", BILLING)
            self.edit(changed, stands_file, f"user={READER}\n")
            current = changed.database(changed.registry.target("dev1", BILLING))
            assert changed.database(stale) is current
            assert current.describe_target().startswith(f"{READER}@")
        finally:
            changed.close()


class TestMakingConnections:
    """Making a connection reads the password store, which may be slow to answer: that delays its own stand alone."""

    @staticmethod
    def two_stands(tmp_path: Path) -> tuple[Pool, str]:
        """dev1, the first database under the billing login, and dev9, where nothing answers; and dev9's port."""
        settings = Settings.from_env(os.environ)
        dead = unreachable_database_env()["PGPORT"]
        (tmp_path / "stands.conf").write_text(
            f"[dev1.shop.{BILLING}]\nhost={settings.host}\nport={settings.port}\ndbname={settings.database}\n"
            f"[dev9.shop.{BILLING}]\nhost=127.0.0.1\nport={dead}\nconnect_timeout=2\n"
            f"dbname={settings.database}\n",
            encoding="utf-8",
        )
        passfile = tmp_path / "pgpass"
        passfile.write_text(f"*:*:*:{BILLING}:{PASSWORDS[BILLING]}\n", encoding="utf-8")
        passfile.chmod(0o600)
        registry = load_registry({"PG_EXPLORER_MCP_STANDS": "*"}, [tmp_path / "stands.conf"])
        assert registry is not None
        return Pool(registry, dict(os.environ, PGPASSFILE=str(passfile)), limit=2), dead

    @pytest.mark.usefixtures("pool")  # the login and the schema
    def test_a_store_slow_to_answer_delays_its_own_stand_alone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A keyring waiting to be unlocked held the pool's lock: other stands waited for it, and so did the call."""
        monkeypatch.setattr(stand_tools, "CALL_TIME_BUDGET_S", 0.06)
        find = passwords.lookup
        slow_pool, dead = self.two_stands(tmp_path)
        tools = by_name(build_stand_tools(slow_pool, str(ROOT), profile="analyst"))

        def unlocked_late(env, host, port, database, user) -> tuple[str | None, str | None]:
            if port != int(dead):  # the store answers about dev1 after most of a second
                time.sleep(0.6)
            return find(env, host, port, database, user)

        monkeypatch.setattr(passwords, "lookup", unlocked_late)
        try:
            started = time.monotonic()
            lines = lines_of(tools["run_select"], stands="dev1,dev9", schema=BILLING, query="SELECT 1")
            elapsed = time.monotonic() - started
            assert "no answer within the 0.06 seconds" in "\n".join(lines)  # dev1 is named among those still at work
            assert elapsed < 0.45, elapsed  # the call answers at its budget, not when the store has answered
        finally:
            for thread in threading.enumerate():
                if thread.name == "pg-explorer-mcp dev1":
                    thread.join(10)
            slow_pool.close()

    def test_two_threads_that_make_the_connection_of_a_stand_at_once_leave_one(
        self, pool: Pool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The connection is made outside the lock, so two threads may each make one: the pool keeps the first."""
        name = f"dev1.shop.{BILLING}"
        with pool._lock:
            old = pool._open.pop(name, None)
        if old is not None:
            old.database.close()
        make = Database
        together = threading.Barrier(2, timeout=10)  # both have made theirs before either goes on
        made: list[Database] = []

        def making(env, counters=None) -> Database:
            made.append(make(env, counters=counters))
            together.wait()
            return made[-1]

        monkeypatch.setattr("pg_explorer_mcp.stands.Database", making)
        taken: list[Database] = []

        def take() -> None:
            taken.append(pool.database(pool.registry.target("dev1", BILLING)))

        threads = [threading.Thread(target=take) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        assert len(made) == 2
        assert taken[0] is taken[1]
        assert taken[0] in made  # one of the two, not a third
        with pool._lock:
            assert pool._open[name].database is taken[0]


def test_only_the_recent_connections_stay_open(pool: Pool, tools: dict[str, Tool]) -> None:
    for stand, schema in (("dev1", BILLING), ("dev1", ORDERS), ("dev2", BILLING)):
        tools["run_select"].call({"stand": stand, "schema": schema, "query": "SELECT 1"})
    assert pool.open_count() == 2


def test_the_query_log_names_the_stand_schema_and_login(pool: Pool, tmp_path: Path) -> None:
    log = tmp_path / "queries.jsonl"
    tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst", query_log=QueryLog(str(log), pool)))
    tools["run_select"].call({"stand": "dev1", "schema": ORDERS, "query": "SELECT * FROM orders"})
    entry = json.loads(log.read_text(encoding="utf-8"))
    assert (entry["stand"], entry["schema"], entry["role"], entry["outcome"], entry["rows"]) == (
        "dev1",
        ORDERS,
        ORDERS,
        "ok",
        3,
    )


def test_the_line_about_the_stands_survives_an_answer_cut_to_the_smallest_budget(pool: Pool) -> None:
    """install.py reads that line to tell an entry for stands is ready, whatever budget cuts the answer."""
    tools = by_name(build_stand_tools(pool, str(ROOT), budget=MIN_BUDGET))
    answer = tools["status"].call({})
    assert len(answer) <= MIN_BUDGET
    assert any(line.startswith("stands: ") for line in answer.splitlines())
    assert install.ready(answer)


class TestCompareSchemaBehaviour:
    """What a schema does, not only what it is made of: what a view selects, and how a column's values are made."""

    SCHEMA = f"mcp_it_cmp{it_suffix()}"

    @pytest.mark.usefixtures("pool")  # the roles, their passwords and the second database
    def test_a_view_defined_otherwise_and_a_column_generating_otherwise_are_differences(self, tmp_path: Path) -> None:
        first, second = connect(), connect(OTHER_DATABASE)
        schema = self.SCHEMA
        try:
            for admin, mode, factor, visible in (
                (first, "ALWAYS", 2, "body IS NOT NULL"),
                (second, "BY DEFAULT", 3, "body IS NULL"),
            ):
                admin.run(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
                admin.run(f"CREATE SCHEMA {schema}")
                admin.run(
                    f"CREATE TABLE {schema}.docs (id int GENERATED {mode} AS IDENTITY PRIMARY KEY, "
                    f"doubled int GENERATED ALWAYS AS (id * {factor}) STORED, body text)"
                )
                admin.run(f"CREATE VIEW {schema}.open_docs AS SELECT id, body FROM {schema}.docs WHERE {visible}")
                admin.run(f"GRANT USAGE ON SCHEMA {schema} TO {BILLING}")
                admin.run(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {BILLING}")
            pool, tools = self.tools(tmp_path, {"cmpa": False, "cmpb": True, "cmpa2": False})
            try:
                lines = lines_of(tools["compare_schema"], stand_a="cmpa", stand_b="cmpb", schema=schema)
                assert lines[:2] == [f"cmpa / shop / {schema}  vs  cmpb / shop / {schema}", "differ:"]
                assert lines[2:4] == [
                    f"  {schema}.docs.doubled: cmpa integer GENERATED ALWAYS AS (id * 2) STORED"
                    " | cmpb integer GENERATED ALWAYS AS (id * 3) STORED",
                    f"  {schema}.docs.id: cmpa integer NOT NULL GENERATED ALWAYS AS IDENTITY"
                    " | cmpb integer NOT NULL GENERATED BY DEFAULT AS IDENTITY",
                ]
                # What each view selects, as its server prints it
                [view] = lines[4:]
                left, _, right = view.partition(" | ")
                assert left.startswith(f"  {schema}.open_docs: cmpa SELECT")
                assert "WHERE body IS NOT NULL" in left
                assert right.startswith("cmpb SELECT")
                assert "WHERE body IS NULL" in right
                # The same database on both sides: nothing differs, whatever way its server prints a definition
                assert lines_of(tools["compare_schema"], stand_a="cmpa", stand_b="cmpa2", schema=schema) == [
                    f"cmpa / shop / {schema}  vs  cmpa2 / shop / {schema}",
                    "identical: 2 tables, 5 columns",
                ]
            finally:
                pool.close()
        finally:
            for admin in (first, second):
                admin.run(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
                admin.close()

    def tools(self, folder: Path, stands: dict[str, bool]) -> tuple[Pool, dict[str, Tool]]:
        """The pool and its tools over stands that read the schema under the billing login, on the database named."""
        settings = Settings.from_env(os.environ)
        (folder / "stands.conf").write_text(
            "".join(
                f"[{stand}.shop.{self.SCHEMA}]\nhost={settings.host}\nport={settings.port}\n"
                f"dbname={OTHER_DATABASE if other else settings.database}\nuser={BILLING}\n\n"
                for stand, other in stands.items()
            ),
            encoding="utf-8",
        )
        passfile = folder / "pgpass"
        passfile.write_text(f"*:*:*:{BILLING}:{PASSWORDS[BILLING]}\n", encoding="utf-8")
        passfile.chmod(0o600)
        registry = load_registry({"PG_EXPLORER_MCP_STANDS": "*"}, [folder / "stands.conf"])
        assert registry is not None
        pool = Pool(registry, dict(os.environ, PGPASSFILE=str(passfile)), limit=2)
        return pool, by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
