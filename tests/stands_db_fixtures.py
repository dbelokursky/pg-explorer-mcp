"""The PostgreSQL of the tests over many stands: the schemas, the logins and the second database the stands are
emulated on; the fixtures `pool` and `tools` over them; the plain helpers beside.

A test module binds the fixtures it asks for by name (`pool = stands_db_fixtures.pool`), the way
test_compare_schema.py once took them from test_stands.py. conftest.py is no home for them: it already has a
`pool` and a `tools` of its own, stands on a port where nothing answers; and an import of a fixture trips F811 at
every parameter that shadows it, an assignment does not."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pg8000.native
import pytest

from pg_explorer_mcp.db import Settings
from pg_explorer_mcp.stand_tools import build_stand_tools
from pg_explorer_mcp.stands import Pool, load_registry
from pg_explorer_mcp.tools import Tool
from tests.helpers import ROOT, by_name, it_suffix, unreachable_database_env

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
