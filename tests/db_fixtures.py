"""The PostgreSQL of the tests over one database: the schema of the tests' own, the fixtures over it — `admin`,
`db`, `tools`, `analyst` — and the plain helpers beside them.

A test module binds the fixtures it asks for by name (`db = db_fixtures.db`), the way test_compare_schema.py once
took those of test_stands.py. conftest.py is no home for them: it already has a `tools`, the stand tools of a
registry where nothing answers; and an import of a fixture trips F811 at every parameter that shadows it, an
assignment does not."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pg8000.exceptions
import pg8000.native
import pytest

from pg_explorer_mcp.db import Database, Settings
from pg_explorer_mcp.tools import (
    Tool,
    build_tools,
)
from tests.helpers import ROOT, by_name, it_suffix

SCHEMA = f"mcp_it{it_suffix()}"  # PostgreSQL reserves the pg_ prefix for system schemas
SLOW_STATEMENT = "SELECT count(*) FROM generate_series(1, 1000000000)"  # minutes of work, no pg_sleep needed
ARCHIVE = f"mcp_it_archive{it_suffix()}"

FIXTURES = (
    f"DROP SCHEMA IF EXISTS {SCHEMA}, {ARCHIVE} CASCADE",
    f"CREATE SCHEMA {SCHEMA}",
    f"CREATE SCHEMA {ARCHIVE}",
    f"CREATE TABLE {SCHEMA}.customers (id int PRIMARY KEY, email text NOT NULL UNIQUE)",
    f"""CREATE TABLE {SCHEMA}.orders (
        id serial PRIMARY KEY,
        customer_id int NOT NULL REFERENCES {SCHEMA}.customers (id),
        total numeric(12,2) DEFAULT 0,
        note text)""",
    f"COMMENT ON TABLE {SCHEMA}.orders IS 'Заказы клиентов'",
    f"COMMENT ON COLUMN {SCHEMA}.orders.customer_id IS 'Покупатель'",
    f"CREATE INDEX orders_customer_idx ON {SCHEMA}.orders (customer_id)",
    f"INSERT INTO {SCHEMA}.customers SELECT g, 'c' || g || '@example.com' FROM generate_series(1, 10) g",
    f"INSERT INTO {SCHEMA}.orders (customer_id, total) SELECT 1 + g % 10, g * 10 FROM generate_series(1, 1000) g",
    f"ANALYZE {SCHEMA}.customers",
    f"ANALYZE {SCHEMA}.orders",
    f"CREATE VIEW {SCHEMA}.big_orders AS SELECT * FROM {SCHEMA}.orders WHERE total > 5000",
    f"CREATE TABLE {ARCHIVE}.orders (id int)",
    # Cyrillic names, unquoted as people write them: PostgreSQL folds only ASCII letters to lower case.
    f"CREATE TABLE {SCHEMA}.заказы (номер int PRIMARY KEY, сумма numeric(10,2) NOT NULL)",
    f"COMMENT ON TABLE {SCHEMA}.заказы IS 'Заказы по-русски'",
    f"COMMENT ON COLUMN {SCHEMA}.заказы.сумма IS 'Сумма в рублях'",
    f"INSERT INTO {SCHEMA}.заказы VALUES (1, 100), (2, 250.5), (3, 1000)",
    f"ANALYZE {SCHEMA}.заказы",
)


def connect(**overrides: str) -> pg8000.native.Connection:
    s = Settings.from_env({**os.environ, **overrides})
    return pg8000.native.Connection(user=s.user, password=s.password, host=s.host, port=s.port, database=s.database)


def env_with(**overrides: str | None) -> dict[str, str]:
    env = dict(os.environ)
    for key, value in overrides.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


@pytest.fixture(scope="module")
def admin() -> Iterator[pg8000.native.Connection]:
    connection = connect()
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def db(admin: pg8000.native.Connection) -> Iterator[Database]:
    for statement in FIXTURES:
        admin.run(statement)
    database = Database()
    yield database
    database.close()
    admin.run(f"DROP SCHEMA {SCHEMA}, {ARCHIVE} CASCADE")


@pytest.fixture(scope="module")
def tools(db: Database) -> dict[str, Tool]:
    return by_name(build_tools(db, str(ROOT)))


@pytest.fixture(scope="module")
def analyst(db: Database) -> dict[str, Tool]:
    return by_name(build_tools(db, str(ROOT), profile="analyst"))


def lines_of(tool: Tool, **arguments: object) -> list[str]:
    return tool.call(arguments).splitlines()


def never_analyzed(db: Database) -> str:
    """How list_tables describes a table without statistics on this server."""
    version = int(db.query("SELECT current_setting('server_version_num')")[0][0])
    return "rows unknown (never analyzed)" if version >= 140000 else "empty or never analyzed"
