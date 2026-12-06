"""Many stands in one entry, without a database: the registry, the pool and the tools' routing (ADR 0006)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pg_explorer_mcp import stand_tools
from pg_explorer_mcp.compare import (
    RELATIONS_SQL,
    SCHEMA_CONSTRAINTS_SQL,
    SCHEMA_INDEXES_SQL,
    Relation,
    Structure,
    differences,
    read_structure,
)
from pg_explorer_mcp.db import (
    Database,
    DatabaseUnavailableError,
    QueryFailedError,
)
from pg_explorer_mcp.querylog import QueryLog
from pg_explorer_mcp.stand_tools import build_stand_tools
from pg_explorer_mcp.stands import (
    Pool,
    Target,
)
from pg_explorer_mcp.tools import Tool, ToolError

# The registry, the pool and the tools of many stands are those of test_stands.py; here: compare_schema alone.
from tests import test_stands as stands_tests
from tests.helpers import ROOT

by_name = stands_tests.by_name
pool = stands_tests.pool
registry = stands_tests.registry
tools = stands_tests.tools


class TestCompareSchema:
    """compare_schema without a database: the arguments, failures that name the stand, and the catalog reading."""

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            (
                {"stand_a": "dev1", "stand_b": "dev2"},
                "Pass schema: on stand dev1 data is read in the schema you name, with its login. "
                "Its schemas: billing, shipping; any schema of archive, passed with database.",
            ),
            ({"stand_a": " ", "stand_b": "dev2", "schema": "billing"}, "Pass stand_a, one of: dev1–dev2, ift1."),
            (
                {"stand_a": "dev1", "stand_b": "dev11", "schema": "billing"},
                "No stand 'dev11' in the registry. Similar: dev1, dev2.",
            ),
            (
                {"stand_a": "dev1", "stand_b": "DEV1 ", "schema": "billing"},
                "stand_a and stand_b are both 'dev1'. Pass two different stands.",
            ),
            (
                {"stand_a": "dev1", "stand_b": "dev2", "schema": "billing"},
                "Schema 'billing' exists in several databases of dev1: archive, orders. Pass database to pick one.",
            ),
            (
                {"stand_a": "dev1", "stand_b": "dev2", "schema": "billing", "database": "archive"},
                "Schema 'billing' of dev2 is in orders, not in 'archive'. Pass one of those as database.",
            ),
            (
                {"stand_a": "dev2", "stand_b": "dev1", "schema": "shipping"},
                "Stand dev2 has no schema 'shipping' that the server has a login for. Its schemas: billing, returns.",
            ),
        ],
    )
    def test_wrong_arguments_are_explained(
        self, tools: dict[str, Tool], arguments: dict[str, Any], message: str
    ) -> None:
        with pytest.raises(ToolError) as caught:
            tools["compare_schema"].call(arguments)
        assert str(caught.value) == message

    def test_an_unreachable_stand_is_named_and_logged_as_unavailable(self, pool: Pool, tmp_path: Path) -> None:
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), query_log=QueryLog(str(log), pool)))
        arguments = {"stand_a": "dev2", "stand_b": "dev1", "schema": "billing", "database": "orders"}
        with pytest.raises(ToolError) as caught:
            tools["compare_schema"].call(arguments)
        assert str(caught.value).startswith("dev2 / orders / billing: ")
        assert "127.0.0.1:" in str(caught.value)  # refused, or on Windows sometimes timed out
        entry = json.loads(log.read_text(encoding="utf-8"))
        assert (entry["outcome"], entry["stand"], entry["schema"]) == ("unavailable", "dev2", "billing")

    def test_a_failed_statement_names_the_stand(self, tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch) -> None:
        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            raise QueryFailedError("canceling statement due to statement timeout (SQLSTATE 57014)")

        monkeypatch.setattr(Database, "query", query)
        arguments = {"stand_a": "dev1", "stand_b": "dev2", "schema": "billing", "database": "orders"}
        with pytest.raises(ToolError, match=r"^dev1 / orders / billing: canceling statement due to statement timeout"):
            tools["compare_schema"].call(arguments)

    def test_a_schema_the_database_lacks_is_an_error_not_a_difference(
        self, tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            return []

        monkeypatch.setattr(Database, "query", query)
        with pytest.raises(ToolError) as caught:
            tools["compare_schema"].call(
                {"stand_a": "dev1", "stand_b": "dev2", "schema": "billing", "database": "orders"}
            )
        assert str(caught.value) == (
            "Stand dev1 has no schema 'billing' in database orders: the registry lists it, but the database does "
            "not have it. Nothing to compare."
        )

    def test_the_structure_is_read_in_three_queries(self, pool: Pool, monkeypatch: pytest.MonkeyPatch) -> None:
        asked: list[str] = []
        index = "CREATE UNIQUE INDEX invoices_pkey ON billing.invoices USING btree (id)"

        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            asked.append(sql)
            assert params == {"schema": "billing"}
            if sql is RELATIONS_SQL:
                return [
                    ("bare", "r", None, None, None, None, None, None, None),  # a table without columns
                    ("invoices", "r", None, "id", "integer", True, None, "a", ""),
                    ("invoices", "r", None, "note", "text", False, None, "", ""),
                    # what a view selects, as its server prints it on several lines
                    (
                        "daily",
                        "v",
                        " SELECT day\n  FROM invoices\n   WHERE day > now() - 7; ",
                        "day",
                        "date",
                        False,
                        None,
                        "",
                        "",
                    ),
                    (
                        "totals",
                        "m",
                        "SELECT sum(total) FROM invoices;",
                        "sum",
                        "numeric",
                        False,
                        "(total * 2)",
                        "",
                        "s",
                    ),
                ]
            if sql is SCHEMA_CONSTRAINTS_SQL:
                return [("invoices", "r", "invoices_pkey", "PRIMARY KEY (id)")]
            return [("invoices", "r", "invoices_pkey", index)]

        monkeypatch.setattr(Database, "query", query)
        structure = read_structure(pool, pool.registry.targets[0])
        assert asked == [RELATIONS_SQL, SCHEMA_CONSTRAINTS_SQL, SCHEMA_INDEXES_SQL]
        assert structure.target.name == "dev1.orders.billing"
        assert structure.relations == {
            "bare": Relation("r"),
            "invoices": Relation(
                "r",
                {"id": "integer NOT NULL GENERATED ALWAYS AS IDENTITY", "note": "text"},
                {"invoices_pkey": "PRIMARY KEY (id)"},
                {"invoices_pkey": index},
            ),
            "daily": Relation("v", {"day": "date"}, definition="SELECT day FROM invoices WHERE day > now() - 7;"),
            "totals": Relation(
                "m",
                {"sum": "numeric GENERATED ALWAYS AS (total * 2) STORED"},
                definition="SELECT sum(total) FROM invoices;",
            ),
        }

    def test_an_empty_schema_has_no_relations(self, pool: Pool, monkeypatch: pytest.MonkeyPatch) -> None:
        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            return [(None,) * 9] if sql is RELATIONS_SQL else []

        monkeypatch.setattr(Database, "query", query)
        assert read_structure(pool, pool.registry.targets[0]).relations == {}

    @pytest.mark.parametrize(
        ("printed", "one_line"),
        [
            (
                " SELECT docs.id, docs.body\n   FROM docs\n  WHERE docs.body IS NOT NULL; ",
                "SELECT id, body FROM docs WHERE body IS NOT NULL;",
            ),  # what PostgreSQL 13.23 prints; 16 and 18 print the same view as on the right
            (
                " SELECT id, body\n  FROM docs\n WHERE body IS NOT NULL; ",
                "SELECT id, body FROM docs WHERE body IS NOT NULL;",
            ),
            (
                " SELECT d.id, d.body\n FROM shop.docs d\n WHERE d.body IS NOT NULL; ",
                "SELECT id, body FROM shop.docs d WHERE body IS NOT NULL;",
            ),
            (' SELECT "Docs".id\n FROM "Docs"\n WHERE "Docs".id > 1; ', 'SELECT id FROM "Docs" WHERE id > 1;'),
            (
                " SELECT a.id, b.note\n FROM a JOIN b ON b.a_id = a.id; ",
                "SELECT a.id, b.note FROM a JOIN b ON b.a_id = a.id;",
            ),
            (" SELECT s.id\n FROM (SELECT a.id FROM a) s; ", "SELECT s.id FROM (SELECT a.id FROM a) s;"),
        ],
    )
    def test_the_way_a_server_prints_a_view_is_not_a_difference(
        self, pool: Pool, monkeypatch: pytest.MonkeyPatch, printed: str, one_line: str
    ) -> None:
        """A view of one relation: its relation is not named at the columns, whichever server printed it."""

        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            if sql is RELATIONS_SQL:
                return [("open_docs", "v", printed, "id", "integer", False, None, "", "")]
            return []

        monkeypatch.setattr(Database, "query", query)
        definition = read_structure(pool, pool.registry.targets[0]).relations["open_docs"].definition
        assert definition == one_line


def structure(stand: str, **relations: Relation) -> Structure:
    return Structure(Target(stand, "orders", "shop", {"host": "db"}, "stands.conf"), dict(relations))


PRIMARY_KEY = "CREATE UNIQUE INDEX orders_pkey ON shop.orders USING btree (id)"
CUSTOMER_INDEX = "CREATE INDEX orders_customer_idx ON shop.orders USING btree (customer_id)"


class TestDifferences:
    """The lines of compare_schema, on structures built by hand."""

    def test_the_same_structure_is_one_line(self) -> None:
        def same(stand: str) -> Structure:
            orders = Relation("r", {"id": "integer NOT NULL", "total": "numeric(12,2)"}, {"pk": "PRIMARY KEY (id)"})
            return structure(stand, orders=orders, daily=Relation("v", {"day": "date"}))

        assert differences(same("dev7"), same("dev12")) == [
            "dev7 / orders / shop  vs  dev12 / orders / shop",
            "identical: 2 tables, 3 columns",
        ]

    def test_every_kind_of_difference_has_a_line_of_its_own(self) -> None:
        a = structure(
            "dev7",
            archive=Relation("r", {"id": "integer"}),
            items=Relation("r", {"id": "integer"}),
            orders=Relation(
                "r",
                {"id": "integer NOT NULL", "total": "numeric(12,2) NOT NULL"},
                {"orders_pkey": "PRIMARY KEY (id)", "orders_status_check": "CHECK (status = 'new')"},
                {"orders_pkey": PRIMARY_KEY, "orders_customer_idx": CUSTOMER_INDEX},
            ),
        )
        b = structure(
            "dev12",
            daily=Relation("v", {"day": "date"}),
            items=Relation("v", {"id": "integer"}),
            orders=Relation(
                "r",
                {"id": "integer NOT NULL", "total": "numeric(10,2)", "note": "text DEFAULT ''::text"},
                {
                    "orders_pkey": "PRIMARY KEY (id)",
                    "orders_status_check": "CHECK (status = 'paid')",
                    "orders_total_check": "CHECK (total > 0::numeric)",
                },
                {"orders_pkey": PRIMARY_KEY},
            ),
        )
        assert differences(a, b) == [
            "dev7 / orders / shop  vs  dev12 / orders / shop",
            "only on dev7:",
            "  shop.archive | table",
            "only on dev12:",
            "  shop.daily | view",
            "differ:",
            "  shop.items: dev7 table | dev12 view",
            "  shop.orders.note only on dev12: text DEFAULT ''::text",
            "  shop.orders.total: dev7 numeric(12,2) NOT NULL | dev12 numeric(10,2)",
            "  shop.orders: constraint orders_status_check: dev7 CHECK (status = 'new') "
            "| dev12 CHECK (status = 'paid')",
            "  shop.orders: constraint orders_total_check only on dev12: CHECK (total > 0::numeric)",
            f"  shop.orders: index orders_customer_idx only on dev7: {CUSTOMER_INDEX}",
        ]

    def test_a_view_defined_otherwise_is_a_difference_and_so_is_how_a_column_generates_its_values(self) -> None:
        a = structure(
            "dev7",
            daily=Relation("v", {"day": "date"}, definition="SELECT day FROM orders WHERE paid;"),
            docs=Relation("r", {"id": "integer NOT NULL GENERATED ALWAYS AS IDENTITY"}),
        )
        b = structure(
            "dev12",
            daily=Relation("v", {"day": "date"}, definition="SELECT day FROM orders WHERE NOT paid;"),
            docs=Relation("r", {"id": "integer NOT NULL GENERATED BY DEFAULT AS IDENTITY"}),
        )
        assert differences(a, b) == [
            "dev7 / orders / shop  vs  dev12 / orders / shop",
            "differ:",
            "  shop.daily: dev7 SELECT day FROM orders WHERE paid; | dev12 SELECT day FROM orders WHERE NOT paid;",
            "  shop.docs.id: dev7 integer NOT NULL GENERATED ALWAYS AS IDENTITY "
            "| dev12 integer NOT NULL GENERATED BY DEFAULT AS IDENTITY",
        ]

    def test_definitions_that_differ_only_far_from_their_start_are_shown_from_where_they_differ(self) -> None:
        same = "SELECT " + ", ".join(f"column_{number}" for number in range(30)) + " FROM orders WHERE "
        a = structure("dev7", daily=Relation("v", definition=same + "paid;"))
        b = structure("dev12", daily=Relation("v", definition=same + "NOT paid;"))
        [line] = differences(a, b)[2:]
        window = "umn_24, column_25, column_26, column_27, column_28, column_29 FROM orders WHERE "
        assert line == f"  shop.daily: dev7 …{window}paid; | dev12 …{window}NOT paid;"
        assert "column_0," not in line  # cut from the start: the answer shows where they differ

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"stand_a": "dev1", "schema": "billing", "database": "orders"}, "Pass stand_b, or stands for several"),
            (
                {"stand_a": "dev1", "stand_b": "dev2", "stands": "dev*", "schema": "billing"},
                "Pass either stand_b or stands",
            ),
            ({"stand_a": "dev1", "stands": "dev1", "schema": "billing"}, "'dev1' names only 'dev1', the reference"),
            ({"stand_a": "dev1", "stands": "prod*", "schema": "billing"}, "No stand matches 'prod*'"),
        ],
    )
    def test_many_stands_need_the_right_arguments(
        self, tools: dict[str, Tool], arguments: dict[str, Any], message: str
    ) -> None:
        with pytest.raises(ToolError) as caught:
            tools["compare_schema"].call(arguments)
        assert str(caught.value).startswith(message)

    def test_many_stands_against_a_reference_detail_a_few_and_count_many(
        self, pool: Pool, tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def structure(pool_: Pool, target: Target) -> Structure:  # noqa: ARG001
            relations = {"invoices": Relation("r", {"id": "integer NOT NULL"})}
            if target.stand == "dev2":
                relations["invoices"].columns["note"] = "text"
            if target.stand == "ift1":
                raise DatabaseUnavailableError(f"{target.label}: Connecting to ift1 timed out.", host_down=True)
            return Structure(target, relations)

        monkeypatch.setattr(stand_tools, "read_structure", structure)
        arguments = {"stand_a": "dev1", "stands": "dev2,ift1", "schema": "billing", "database": "orders"}
        assert tools["compare_schema"].call(arguments).splitlines() == [
            "dev1 / orders / billing  vs  2 stands:",
            "dev2 / orders / billing",
            "differ:",
            "  billing.invoices.note only on dev2: text",
            "ift1 / orders / billing",
            "  ift1 / orders / billing: Connecting to ift1 timed out.",
            "same as dev1: 0; different: 1; not checked: 1",
        ]
        assert pool.outcomes == {"dev2": "ok", "ift1": "unavailable"}
        monkeypatch.setattr(stand_tools, "DETAILED_COMPARE_STANDS", 0)
        arguments = {"stand_a": "dev1", "stands": "dev2", "schema": "billing", "database": "orders"}
        lines = tools["compare_schema"].call(arguments).splitlines()
        assert lines[1] == "dev2 / orders / billing: tables only on dev1: 0, only here: 0, differences: 1"

    def test_the_reference_failing_fails_the_call(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match="dev1 / orders / billing: Nothing accepts connections"):
            tools["compare_schema"].call(
                {"stand_a": "dev1", "stands": "dev2", "schema": "billing", "database": "orders"}
            )

    def test_definitions_are_compared_whole_and_shortened_only_for_display(self) -> None:
        long_check = "CHECK (" + "x" * 300 + ")"
        a = structure("dev7", orders=Relation("r", constraints={"c": long_check}))
        same = structure("dev12", orders=Relation("r", constraints={"c": long_check}))
        other = structure("dev12", orders=Relation("r", constraints={"c": long_check[:-2] + "y)"}))
        assert differences(a, same)[-1] == "identical: 1 table, 0 columns"
        line = differences(a, other)[-1]
        assert line.startswith("  shop.orders: constraint c: dev7 CHECK (xxx")
        assert line.count("…") == 2
        assert len(line) < 2 * 200 + 50  # two shortened definitions and the qualified name around them

    @pytest.mark.usefixtures("russian")
    def test_in_russian(self) -> None:
        a = structure("dev7", orders=Relation("r", {"id": "integer"}, indexes={"orders_pkey": PRIMARY_KEY}))
        b = structure("dev12", orders=Relation("r", {"id": "integer"}), log=Relation("r", {"at": "date"}))
        assert differences(a, b) == [
            "dev7 / orders / shop  vs  dev12 / orders / shop",
            "только на dev12:",
            "  shop.log | таблица",
            "отличаются:",
            f"  shop.orders: индекс orders_pkey только на dev7: {PRIMARY_KEY}",
        ]
        assert differences(a, structure("dev12", orders=a.relations["orders"]))[-1] == "одинаково: 1 таблица, 1 колонка"
