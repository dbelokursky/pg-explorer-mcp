"""Integration tests against a real PostgreSQL: the tools over a schema of the tests' own.

Run them with PG_EXPLORER_MCP_IT=1 and the usual PG* variables pointing at a database where the tests may create
and drop the schemas mcp_it, mcp_it_archive and mcp_it_role and the roles mcp_it_agent and mcp_it_login (how the
schema is made: tests/db_fixtures.py). Here: status, the structure, the search, the data and the answers in
Russian. The session under the tools — test_db_session.py, the group's own SQL and the query log —
test_db_queries.py, the glossary — test_db_glossary.py, the roles — test_db_roles.py, the connection —
test_db_connection.py."""

from __future__ import annotations

from pathlib import Path

import pg8000.exceptions
import pg8000.native
import pytest

import install
from pg_explorer_mcp.budget import MIN_BUDGET
from pg_explorer_mcp.db import Database
from pg_explorer_mcp.tools import (
    Tool,
    ToolError,
    build_tools,
)
from tests import db_fixtures
from tests.db_fixtures import ARCHIVE, SCHEMA, lines_of, never_analyzed
from tests.helpers import ROOT, by_name

admin = db_fixtures.admin
db = db_fixtures.db
tools = db_fixtures.tools
analyst = db_fixtures.analyst

pytestmark = pytest.mark.integration


class TestStructure:
    def test_status_reports_a_read_only_session(self, tools: dict[str, Tool]) -> None:
        text = tools["status"].call({})
        assert "database: connected" in text
        assert "read only = on" in text
        assert (
            "profile: explore (status, list_tables, search_schema, describe_table, schema_diagram, "
            "db_health, sample_rows, explain_query)"
        ) in text

    def test_list_tables_shows_tables_views_estimates_and_comments(self, tools: dict[str, Tool]) -> None:
        assert lines_of(tools["list_tables"], schema=SCHEMA) == [
            f"{SCHEMA}.big_orders | view",
            f"{SCHEMA}.customers | table | ~10 rows",
            f"{SCHEMA}.orders | table | ~1k rows | Заказы клиентов",
            f"{SCHEMA}.заказы | table | ~3 rows | Заказы по-русски",
        ]

    def test_a_table_without_statistics_says_so(self, db: Database, tools: dict[str, Tool]) -> None:
        # Before PostgreSQL 14 an empty table and a never analyzed one look the same.
        assert lines_of(tools["list_tables"], schema=ARCHIVE) == [f"{ARCHIVE}.orders | table | {never_analyzed(db)}"]

    def test_a_schema_without_tables_brings_the_tables_of_every_schema(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["list_tables"], schema="no_such_schema")
        assert lines[0] == "Schema 'no_such_schema' has no tables, so these are the readable tables of all schemas:"
        assert f"{SCHEMA}.orders | table | ~1k rows | Заказы клиентов" in lines

    def test_a_schema_without_tables_does_not_hide_the_table_a_name_means(self, tools: dict[str, Tool]) -> None:
        first = f"{SCHEMA}.orders | table | ~1k rows | Заказы клиентов"
        assert lines_of(tools["describe_table"], table=f"{SCHEMA}.orders", schema="no_such_schema")[0] == first
        assert lines_of(tools["sample_rows"], table=f"{SCHEMA}.customers", schema="public")[0] == f"{SCHEMA}.customers:"
        with pytest.raises(ToolError, match=r"orders.*several schemas") as caught:  # two tables of that name
            tools["describe_table"].call({"table": "orders", "schema": "no_such_schema"})
        named = str(caught.value)
        assert f"{SCHEMA}.orders" in named
        assert f"{ARCHIVE}.orders" in named

    def test_a_system_schema_is_left_out_and_not_called_closed(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match="Schema 'pg_catalog' is a system one"):
            tools["list_tables"].call({"schema": "pg_catalog"})

    def test_describe_table_shows_columns_keys_and_indexes(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["describe_table"], table=f"{SCHEMA}.orders")
        assert lines[0] == f"{SCHEMA}.orders | table | ~1k rows | Заказы клиентов"
        assert lines[1] == "columns:"
        assert lines[2].startswith("  id integer NOT NULL DEFAULT nextval(")
        assert lines[3:6] == [
            "  customer_id integer NOT NULL  -- Покупатель",
            "  total numeric(12,2) DEFAULT 0",
            "  note text",
        ]
        assert lines[6:9] == [
            "constraints:",
            "  orders_pkey: PRIMARY KEY (id)",
            f"  orders_customer_id_fkey: FOREIGN KEY (customer_id) REFERENCES {SCHEMA}.customers(id)",
        ]
        assert lines[9] == "indexes:"
        assert f"  CREATE INDEX orders_customer_idx ON {SCHEMA}.orders USING btree (customer_id)" in lines[10:]

    def test_schema_diagram_draws_keys_and_foreign_keys(self, tools: dict[str, Tool]) -> None:
        assert lines_of(tools["schema_diagram"], schema=SCHEMA) == [
            "erDiagram",
            f"  %% schema {SCHEMA}: 3 tables, 1 relationship",
            "  customers {",
            "    integer id PK",
            "    text email UK",
            "  }",
            "  orders {",
            "    integer id PK",
            "    integer customer_id FK",
            "  }",
            '  "заказы" {',
            "    integer номер PK",
            "  }",
            "  orders }o--|| customers : customer_id",
        ]
        around = lines_of(tools["schema_diagram"], table="orders", schema=SCHEMA, depth=1, columns="all")
        assert around[1] == f"  %% {SCHEMA}.orders and its neighbours within 1 foreign key: 2 tables, 1 relationship"
        assert around[6:11] == [
            "  orders {",
            "    integer id PK",
            '    integer customer_id FK "Покупатель"',
            "    numeric total",
            "    text note",
        ]
        assert lines_of(tools["schema_diagram"], schema=ARCHIVE) == [
            "erDiagram",
            f"  %% schema {ARCHIVE}: 1 table, 0 relationships",
            "  orders",
        ]

    def test_describe_table_lists_tables_that_reference_it(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["describe_table"], table="customers", schema=SCHEMA)
        assert "  customers_email_key: UNIQUE (email)" in lines
        position = lines.index("referenced by:")
        assert lines[position + 1] == f"  {SCHEMA}.orders: FOREIGN KEY (customer_id) REFERENCES {SCHEMA}.customers(id)"

    def test_describe_view_has_columns_and_nothing_else(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["describe_table"], table=f"{SCHEMA}.big_orders")
        assert lines[0] == f"{SCHEMA}.big_orders | view"
        assert len(lines) == 2 + 4  # header, "columns:", four columns

    def test_upper_case_name_finds_the_table(self, tools: dict[str, Tool]) -> None:
        assert (
            lines_of(tools["describe_table"], table="Customers", schema=SCHEMA)[0]
            == f"{SCHEMA}.customers | table | ~10 rows"
        )

    @pytest.mark.parametrize(
        ("arguments", "expected"),
        [
            # The names come out in the catalog's COLLATE "C" order, which a run's own schema
            # suffix can change: the tests take the names, not their order.
            ({"table": "orders"}, ("several schemas", (f"{SCHEMA}.orders", f"{ARCHIVE}.orders"))),
            (
                {"table": "order", "schema": SCHEMA},
                ("Similar names:", (f"{SCHEMA}.big_orders", f"{SCHEMA}.orders", f"{ARCHIVE}.orders")),
            ),
            ({"table": "zzz"}, ("Call list_tables", ())),
        ],
        ids=["ambiguous", "similar", "nothing-similar"],
    )
    def test_names_that_do_not_pick_one_table_get_a_hint(
        self, tools: dict[str, Tool], arguments: dict[str, str], expected: tuple[str, tuple[str, ...]]
    ) -> None:
        with pytest.raises(ToolError, match=expected[0]) as caught:
            tools["describe_table"].call(arguments)
        assert all(name in str(caught.value) for name in expected[1])


class TestSearch:
    def test_a_schema_without_tables_is_searched_as_every_schema(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["search_schema"], text="заказ", schema="no_such_schema")
        assert lines[0] == "Schema 'no_such_schema' has no tables, so the search went through all schemas:"
        assert f"{SCHEMA}.orders | table | ~1k rows | Заказы клиентов" in lines

    def test_finds_tables_by_name_or_comment_in_either_alphabet(self, tools: dict[str, Tool]) -> None:
        assert lines_of(tools["search_schema"], text="заказ", schema=SCHEMA) == [
            f"{SCHEMA}.orders | table | ~1k rows | Заказы клиентов",
            f"{SCHEMA}.заказы | table | ~3 rows | Заказы по-русски",
        ]

    def test_finds_columns_by_name_or_comment(self, tools: dict[str, Tool]) -> None:
        assert lines_of(tools["search_schema"], text="TOTAL", schema=SCHEMA) == [
            f"{SCHEMA}.big_orders.total numeric(12,2)",
            f"{SCHEMA}.orders.total numeric(12,2)",
        ]
        assert lines_of(tools["search_schema"], text="покупател", schema=SCHEMA) == [
            f"{SCHEMA}.orders.customer_id integer NOT NULL  -- Покупатель"
        ]

    def test_wildcards_in_the_text_match_literally(self, tools: dict[str, Tool]) -> None:
        assert lines_of(tools["search_schema"], text="r_d", schema=SCHEMA)[0].startswith("Nothing matches 'r_d'.")


class TestData:
    def test_sample_rows_returns_a_few_rows_of_the_chosen_columns(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["sample_rows"], table=f"{SCHEMA}.orders", columns="id, TOTAL", limit=3)
        assert lines[:2] == [f"{SCHEMA}.orders:", "id | total"]
        assert len(lines) == 2 + 3 + 1
        assert lines[-1].startswith("(3 rows shown, there are more")

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"columns": "id, amount"}, "No column 'amount'.*Columns: id, customer_id, total, note"),
            ({"limit": 500}, "limit must be from 1 to 50"),
            ({"limit": "lots"}, "limit must be a whole number"),
            ({"columns": 7}, "columns must be a comma-separated string"),
        ],
    )
    def test_sample_rows_explains_bad_arguments(
        self, tools: dict[str, Tool], arguments: dict[str, object], message: str
    ) -> None:
        with pytest.raises(ToolError, match=message):
            tools["sample_rows"].call({"table": f"{SCHEMA}.orders", **arguments})

    def test_explain_query_shows_a_plan_without_running_the_query(self, tools: dict[str, Tool]) -> None:
        text = tools["explain_query"].call({"query": f"SELECT * FROM {SCHEMA}.orders WHERE customer_id = 3"})
        assert "Scan" in text
        assert "actual time" not in text

    def test_explain_query_takes_only_row_sources(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match="without EXPLAIN"):
            tools["explain_query"].call({"query": "SHOW work_mem"})

    def test_explain_analyze_is_offered_only_to_analysts(
        self, tools: dict[str, Tool], analyst: dict[str, Tool]
    ) -> None:
        query = f"SELECT count(*) FROM {SCHEMA}.orders"
        with pytest.raises(ToolError, match=r"Unknown argument\(s\): analyze"):
            tools["explain_query"].call({"query": query, "analyze": True})
        assert "actual time" in analyst["explain_query"].call({"query": query, "analyze": "yes"})
        with pytest.raises(ToolError, match="analyze must be true or false"):
            analyst["explain_query"].call({"query": query, "analyze": "maybe"})

    def test_run_select_returns_rows_with_a_count(self, analyst: dict[str, Tool]) -> None:
        assert lines_of(analyst["run_select"], query=f"SELECT id, total FROM {SCHEMA}.orders ORDER BY id LIMIT 2") == [
            "id | total",
            "1 | 10.00",
            "2 | 20.00",
            "(2 rows)",
        ]

    def test_run_select_shows_values_of_every_kind(self, analyst: dict[str, Tool]) -> None:
        query = "SELECT NULL AS n, true AS b, '\\xdead'::bytea AS raw, '{\"a\": [1]}'::jsonb AS doc"
        assert lines_of(analyst["run_select"], query=query)[1] == 'NULL | true | \\xdead | {"a": [1]}'

    def test_run_select_returns_at_most_200_rows(self, analyst: dict[str, Tool]) -> None:
        lines = lines_of(analyst["run_select"], query="SELECT g FROM generate_series(1, 1000) AS g")
        assert len(lines) == 1 + 200 + 1
        assert lines[-1].startswith("(200 rows shown, there are more")

    def test_run_select_answers_show_and_explain(self, analyst: dict[str, Tool]) -> None:
        assert lines_of(analyst["run_select"], query="SHOW statement_timeout") == ["statement_timeout", "5s", "(1 row)"]
        assert "Result" in analyst["run_select"].call({"query": "EXPLAIN SELECT 1"})

    @pytest.mark.parametrize(
        "query",
        [
            f"DROP TABLE {SCHEMA}.orders",
            f"DELETE FROM {SCHEMA}.orders",
            f"WITH gone AS (DELETE FROM {SCHEMA}.orders RETURNING *) SELECT count(*) FROM gone",
            "SELECT set_config('default_transaction_read_only', 'off', false)",
            f"SELECT 1; DROP TABLE {SCHEMA}.orders",
            f"SELECT * FROM {SCHEMA}.orders FOR UPDATE",
            'SELECT U&"pg\\005fterminate\\005fbackend"(pg_backend_pid())',  # pg_terminate_backend, escaped
        ],
    )
    def test_run_select_refuses_every_kind_of_write(self, analyst: dict[str, Tool], query: str) -> None:
        with pytest.raises(ToolError):
            analyst["run_select"].call({"query": query})
        assert lines_of(analyst["run_select"], query=f"SELECT count(*) FROM {SCHEMA}.orders")[1] == "1000"

    def test_database_errors_reach_the_model_as_text(self, analyst: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match="SQLSTATE 42P01"):
            analyst["run_select"].call({"query": "SELECT * FROM no_such_table"})

    def test_a_table_without_its_schema_is_pointed_to(self, analyst: dict[str, Tool]) -> None:
        hint = rf"42P01.* readable as .*{SCHEMA}\.orders.*: write the name with its schema\."
        with pytest.raises(ToolError, match=hint):
            analyst["run_select"].call({"query": "SELECT count(*) FROM orders"})
        with pytest.raises(ToolError, match=hint):
            analyst["explain_query"].call({"query": "SELECT * FROM orders"})

    def test_a_guessed_column_brings_the_columns_of_the_table(self, analyst: dict[str, Tool]) -> None:
        hint = rf"42703.* Columns of the tables the query reads: {SCHEMA}\.orders: id, customer_id, total, note\."
        with pytest.raises(ToolError, match=hint):
            analyst["run_select"].call({"query": f"SELECT order_id FROM {SCHEMA}.orders"})


@pytest.mark.usefixtures("russian")
class TestRussian:
    """The same tools in Russian, on a table whose names are Cyrillic as well."""

    def test_status_is_in_russian(self, tools: dict[str, Tool]) -> None:
        text = tools["status"].call({})
        assert "база: подключено к " in text
        assert "лимиты: только чтение = on" in text
        assert "доступ: только чтение. Добавить, изменить или удалить данные через этот сервер нельзя" in text

    def test_list_tables_names_kinds_and_estimates_in_russian(self, tools: dict[str, Tool]) -> None:
        assert lines_of(tools["list_tables"], schema=SCHEMA) == [
            f"{SCHEMA}.big_orders | представление",
            f"{SCHEMA}.customers | таблица | ~10 строк",
            f"{SCHEMA}.orders | таблица | ~1 тыс. строк | Заказы клиентов",
            f"{SCHEMA}.заказы | таблица | ~3 строки | Заказы по-русски",
        ]

    def test_describe_finds_a_cyrillic_name_written_with_a_capital(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["describe_table"], table="Заказы", schema=SCHEMA)
        assert lines[:4] == [
            f"{SCHEMA}.заказы | таблица | ~3 строки | Заказы по-русски",
            "колонки:",
            "  номер integer NOT NULL",
            "  сумма numeric(10,2) NOT NULL  -- Сумма в рублях",
        ]
        assert lines[4] == "ограничения:"
        assert "индексы:" in lines

    def test_sample_rows_agree_with_their_count(self, tools: dict[str, Tool]) -> None:
        lines = lines_of(tools["sample_rows"], table=f"{SCHEMA}.заказы", columns="номер, СУММА", limit=2)
        assert lines[:2] == [f"{SCHEMA}.заказы:", "номер | сумма"]
        assert lines[-1] == "(показаны 2 строки, есть ещё: сузьте запрос через WHERE, ORDER BY или LIMIT)"

    def test_mistakes_are_explained_in_russian(self, tools: dict[str, Tool], analyst: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match=f"Похожие имена: {SCHEMA}.заказы"):
            tools["describe_table"].call({"table": "заказ", "schema": SCHEMA})
        with pytest.raises(ToolError, match="Команда DELETE запрещена"):
            analyst["run_select"].call({"query": f"DELETE FROM {SCHEMA}.заказы"})
        with pytest.raises(ToolError, match="одиночный суррогат, U\\+D800"):
            analyst["run_select"].call({"query": "SELECT '\ud800'"})
        assert lines_of(tools["search_schema"], text="Сумм", schema=SCHEMA) == [
            f"{SCHEMA}.заказы.сумма numeric(10,2) NOT NULL  -- Сумма в рублях"
        ]
        assert lines_of(analyst["run_select"], query=f"SELECT sum(сумма) FROM {SCHEMA}.заказы") == [
            "sum",
            "1350.50",
            "(1 строка)",
        ]


def test_the_line_about_the_database_survives_an_answer_cut_to_the_smallest_budget(db: Database) -> None:
    """The smallest budget cuts the answer before its last lines. The line that says the database answers
    stays: install.py reads it to tell whether the server is ready, and it is what the answer is asked for."""
    tool = by_name(build_tools(db, str(ROOT), budget=MIN_BUDGET))["status"]
    answer = tool.call({})
    assert len(answer) <= MIN_BUDGET
    assert answer.splitlines()[-1].startswith("…")  # something was cut
    assert any(line.startswith("database: connected to") for line in answer.splitlines())
    assert install.ready(answer)


def test_the_line_about_an_unreachable_database_survives_the_cut_too(unreachable_env: dict[str, str]) -> None:
    tool = by_name(build_tools(Database(unreachable_env), str(ROOT), budget=MIN_BUDGET))["status"]
    answer = tool.call({})
    assert any(line.startswith("database: unavailable.") for line in answer.splitlines())
    assert not install.ready(answer)


def test_check_passes_on_a_working_database_whatever_the_answer_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The smallest budget cuts the status answer before its last lines. The line about the database used to
    go with them, and --check answered 1 for a database that answers."""
    for key, value in {"HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("PG_EXPLORER_MCP_MAX_RESPONSE_CHARS", str(MIN_BUDGET))
    assert install.main(["--check", "--lang", "en"]) == 0
    out = capsys.readouterr().out
    assert "database: connected to" in out
    assert out.rstrip().splitlines()[-1].startswith("…")  # the rest of the answer was cut


def test_a_name_with_its_schema_and_the_same_schema_argument_is_one_table(tools: dict[str, Tool]) -> None:
    """A model often sends both: "shop.orders" and schema "shop"."""
    alone = tools["describe_table"].call({"table": "orders", "schema": SCHEMA})
    assert tools["describe_table"].call({"table": f"{SCHEMA}.orders", "schema": SCHEMA}) == alone
    assert tools["sample_rows"].call({"table": f"{SCHEMA}.orders", "schema": SCHEMA}) == tools["sample_rows"].call(
        {"table": "orders", "schema": SCHEMA}
    )
    # The schema argument a model makes up is still no obstacle: "public" holds nothing here
    assert tools["describe_table"].call({"table": f"{SCHEMA}.orders", "schema": "public"}) == alone


def test_a_name_with_another_schema_than_the_argument_says_so(tools: dict[str, Tool]) -> None:
    with pytest.raises(ToolError) as caught:
        tools["describe_table"].call({"table": f"{ARCHIVE}.orders", "schema": SCHEMA})
    assert str(caught.value) == (
        f"'{ARCHIVE}.orders' names schema '{ARCHIVE}', and the schema argument says '{SCHEMA}': pass one of "
        "them. Nothing was looked up."
    )


def test_describe_table_says_how_a_column_makes_its_values(
    admin: pg8000.native.Connection, tools: dict[str, Tool]
) -> None:
    """An identity column has no default in the catalog, and a generated column keeps its expression where
    defaults are kept: neither was told apart from a plain column."""
    admin.run(f"DROP TABLE IF EXISTS {SCHEMA}.numbered")
    admin.run(
        f"CREATE TABLE {SCHEMA}.numbered ("
        "id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
        "ref integer GENERATED BY DEFAULT AS IDENTITY, "
        "doubled integer GENERATED ALWAYS AS (id * 2) STORED, "
        "plain integer NOT NULL DEFAULT 7, body text)"
    )
    try:
        lines = tools["describe_table"].call({"table": "numbered", "schema": SCHEMA}).splitlines()
    finally:
        admin.run(f"DROP TABLE {SCHEMA}.numbered")
    assert lines[2:7] == [
        "  id integer NOT NULL GENERATED ALWAYS AS IDENTITY",
        "  ref integer NOT NULL GENERATED BY DEFAULT AS IDENTITY",  # an identity column always is
        "  doubled integer GENERATED ALWAYS AS (id * 2) STORED",
        "  plain integer NOT NULL DEFAULT 7",
        "  body text",
    ]
