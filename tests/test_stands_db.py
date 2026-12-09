"""Many stands against a real PostgreSQL: stands emulated on one server, a login per schema (ADR 0006).

Run them with PG_EXPLORER_MCP_IT=1 and the usual PG* variables pointing at a database where the tests may
create and drop the schemas mcp_it_billing and mcp_it_orders, the roles of the same names and the role
mcp_it_reader, with a superuser login that may also create and drop the database mcp_it_stand next to
it. Most stands of the test registry point at the first database; dev4 and ift1 point at the second,
where billing holds other rows and orders is built differently, so that stands answer differently;
each schema's role logs in with a password from a password file of the test's own. ift2 is one section
named after mcp_it_reader, which reads both schemas of the first database: a database the registry
holds one login for is read as a whole through it, as a connection imported from DBeaver is.

Here: the stand tools' answers — status, the structure, the whole database through one login, the data.
The pool itself — test_stands_db_pool.py, many stands in one call — test_stands_db_many.py, compare_schema —
test_stands_db_compare.py."""

from __future__ import annotations

import pytest

from pg_explorer_mcp.tools import Tool, ToolError
from tests import stands_db_fixtures
from tests.helpers import Memory
from tests.stands_db_fixtures import BILLING, ORDERS, PASSWORDS, READER, lines_of, names_of

pool = stands_db_fixtures.pool
tools = stands_db_fixtures.tools

pytestmark = pytest.mark.integration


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
