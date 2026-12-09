"""The demo database of the README: scripts/demo.py makes it, and the tools answer as the README shows.

Needs a PostgreSQL where the PG* role may create databases and roles; the database
pg_mcp_demo_it and the role mcp_demo_it_agent are made and dropped here.
"""

from __future__ import annotations

import contextlib
import io
import os
from collections.abc import Iterator

import demo
import pytest

from pg_explorer_mcp import environment
from pg_explorer_mcp.db import Database, Settings
from pg_explorer_mcp.tools import Tool, ToolError, build_tools
from tests.helpers import ROOT, it_suffix

pytestmark = pytest.mark.integration

DATABASE = f"pg_mcp_demo_it{it_suffix()}"
ROLE = f"mcp_demo_it_agent{it_suffix()}"
PASSWORD = "demo-it"  # noqa: S105


@pytest.fixture(scope="module")
def made() -> tuple[dict[str, str], str]:
    """The demo database made by scripts/demo.py, the environment of its agent, and what demo.py printed."""
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        assert demo.main(["--database", DATABASE, "--role", ROLE, "--drop"]) == 0
        assert demo.main(["--database", DATABASE, "--role", ROLE, "--password", PASSWORD]) == 0
    return dict(os.environ, PGDATABASE=DATABASE, PGUSER=ROLE, PGPASSWORD=PASSWORD), output.getvalue()


@pytest.fixture(scope="module")
def tools(made: tuple[dict[str, str], str]) -> Iterator[dict[str, Tool]]:
    database = Database(made[0])
    yield {tool.name: tool for tool in build_tools(database, str(ROOT), profile="analyst")}
    database.close()
    assert demo.main(["--database", DATABASE, "--role", ROLE, "--drop"]) == 0


def lines_of(tool: Tool, **arguments: object) -> list[str]:
    return tool.call(arguments).splitlines()


def test_the_agent_sees_the_shop_as_the_readme_shows(tools: dict[str, Tool]) -> None:
    assert lines_of(tools["list_tables"]) == [
        "shop.customers | table | ~50 rows | Покупатели",
        "shop.order_items | table | ~2.2k rows | Позиции заказов: цена фиксируется на момент заказа",
        "shop.orders | table | ~500 rows | Заказы",
        "shop.products | table | ~20 rows | Каталог товаров",
    ]


def test_search_finds_the_table_and_the_column(tools: dict[str, Tool]) -> None:
    assert lines_of(tools["search_schema"], text="customer") == [
        "shop.customers | table | ~50 rows | Покупатели",
        "shop.orders.customer_id integer NOT NULL",
    ]


def test_orders_are_described_with_keys_and_indexes(tools: dict[str, Tool]) -> None:
    lines = lines_of(tools["describe_table"], table="shop.orders")
    assert lines[0] == "shop.orders | table | ~500 rows | Заказы"
    assert "  status text NOT NULL  -- new, paid, shipped или cancelled" in lines
    assert "  orders_customer_id_fkey: FOREIGN KEY (customer_id) REFERENCES shop.customers(id)" in lines
    assert "  shop.order_items: FOREIGN KEY (order_id) REFERENCES shop.orders(id)" in lines
    assert "  CREATE INDEX orders_customer_idx ON shop.orders USING btree (customer_id)" in lines


def test_the_shop_is_drawn_as_the_readme_shows(tools: dict[str, Tool]) -> None:
    """The ```mermaid block of the README is the tool's answer, so the picture there is a real one."""
    for readme, summary in (("README.md", "schema shop: 4 tables, 3 relationships"), ("README.ru.md", None)):
        text = (ROOT / readme).read_text(encoding="utf-8")
        block = text.split("```mermaid\n", 1)[1].split("```", 1)[0]
        if summary:
            assert "\n".join(lines_of(tools["schema_diagram"], schema="shop")) + "\n" == block
        else:
            assert block.splitlines()[1] == "  %% схема shop: 4 таблицы, 3 связи"
            assert block.splitlines()[2:] == lines_of(tools["schema_diagram"], schema="shop")[2:]


def test_the_orders_per_status_are_the_readme_numbers(tools: dict[str, Tool]) -> None:
    query = "SELECT status, count(*) FROM shop.orders GROUP BY status ORDER BY 2 DESC"
    assert lines_of(tools["run_select"], query=query) == [
        "status | count",
        "shipped | 174",
        "paid | 162",
        "cancelled | 90",
        "new | 74",
        "(4 rows)",
    ]


def test_hr_does_not_exist_for_the_agent(tools: dict[str, Tool]) -> None:
    with pytest.raises(ToolError, match="No readable table or view named 'salaries' in schema 'hr'"):
        tools["describe_table"].call({"table": "hr.salaries"})
    with pytest.raises(ToolError, match="permission denied for schema hr"):
        tools["run_select"].call({"query": "SELECT * FROM hr.employees"})


def test_what_demo_py_prints_is_the_password_command_and_the_registration(made: tuple[dict[str, str], str]) -> None:
    """The password used to come as a line of the password file, in clear (ADR 0012), and the registration
    named no client: it went to GigaCode CLI, the default, where the quick start names Qwen Code."""
    env, out = made
    settings = Settings.from_env(environment.with_legacy_names(env))
    script = str(ROOT / "install.py")
    password = f"  python3 {script} password --host {settings.host}"
    if settings.port != 5432:
        password += f" --port {settings.port}"  # the port is named when it is not the default
    password += f" --database {DATABASE} --user {ROLE}"
    register = f"  PGDATABASE={DATABASE} PGUSER={ROLE} python3 {script} --client qwen --profile analyst"
    assert out.splitlines()[-3:] == [
        password,
        "then register the server for the demo (--client qwen is for Qwen Code; GigaCode CLI needs no --client):",
        register,
    ]
    assert "install.py password --host" in out
    assert ".pgpass" not in out
    assert f"{settings.host}:{settings.port}" not in out  # no host:port:database:role line of the password file
    assert PASSWORD not in out  # the password goes into the store from a terminal, never onto the screen


def test_the_data_is_the_same_on_every_copy(tools: dict[str, Tool]) -> None:
    lines = lines_of(tools["sample_rows"], table="shop.orders", columns="id, status, created_at", limit=3)
    assert lines[:2] == ["shop.orders:", "id | status | created_at"]
    assert lines[2].startswith("1 | shipped | 2026-01-01 ")
    assert lines[3].startswith("2 | paid | 2026-01-01 ")
