"""compare_schema over the stands of the registry, against a real PostgreSQL.

One schema on two stands, many stands against a reference; and what a schema does — what a view selects,
how a column makes its values — beside what it is made of.

The pool, its registry and its tools are in tests/stands_db_fixtures.py."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from pg_explorer_mcp.db import Settings
from pg_explorer_mcp.stand_tools import build_stand_tools
from pg_explorer_mcp.stands import Pool, load_registry
from pg_explorer_mcp.tools import Tool, ToolError
from tests import stands_db_fixtures
from tests.helpers import ROOT, by_name, it_suffix
from tests.stands_db_fixtures import BILLING, ORDERS, OTHER_DATABASE, PASSWORDS, connect, lines_of

pool = stands_db_fixtures.pool
tools = stands_db_fixtures.tools

pytestmark = pytest.mark.integration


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
