"""The export against a real client: psql connects through the service file install.py export writes.

Needs PostgreSQL where the PG* role may create schemas, and psql on PATH; the schemas mcp_it_export and
Mcp_it_Export are made and dropped here.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pg8000.native
import pytest

from pg_explorer_mcp import exports
from pg_explorer_mcp.db import Settings
from tests.helpers import it_suffix

pytestmark = pytest.mark.integration

SCHEMA = f"mcp_it_export{it_suffix()}"
MIXED = f"Mcp_it_Export{it_suffix()}"  # upper-case letters: unquoted, PostgreSQL would fold it to lower case


@pytest.fixture
def settings() -> Iterator[Settings]:
    settings = Settings.from_env(os.environ)
    admin = pg8000.native.Connection(
        user=settings.user,
        password=settings.password,
        host=settings.host,
        port=settings.port,
        database=settings.database,
    )
    try:
        admin.run(f"DROP SCHEMA IF EXISTS {SCHEMA}")
        admin.run(f'DROP SCHEMA IF EXISTS "{MIXED}"')
        admin.run(f"CREATE SCHEMA {SCHEMA}")
        admin.run(f'CREATE SCHEMA "{MIXED}"')
        yield settings
    finally:
        admin.run(f"DROP SCHEMA IF EXISTS {SCHEMA}")
        admin.run(f'DROP SCHEMA IF EXISTS "{MIXED}"')
        admin.close()


def through_psql(psql: str, service: Path, name: str, query: str) -> subprocess.CompletedProcess[str]:
    # Only the service names the server: what libpq would take from the shell is left out.
    shell = {key: value for key, value in os.environ.items() if key not in ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER")}
    return subprocess.run(
        [psql, f"service={name}", "-XAt", "-c", query],
        env=dict(shell, PGSERVICEFILE=str(service)),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_psql_connects_through_the_exported_service_with_the_schema_first(settings: Settings, tmp_path: Path) -> None:
    psql = shutil.which("psql")
    if psql is None:
        pytest.skip("needs psql on PATH")
    plain = f"dev1.{settings.database}.{SCHEMA}"
    mixed = f"dev1.{settings.database}.{MIXED}"
    registry = tmp_path / "stands.conf"
    connection = f"host={settings.host}\nport={settings.port}\ndbname={settings.database}\nuser={settings.user}\n"
    registry.write_text(f"[{plain}]\n{connection}\n\n[{mixed}]\n{connection}", encoding="utf-8")
    service = tmp_path / "pg_service.conf"
    env = {"PG_EXPLORER_MCP_STANDS_FILE": str(registry), "PGSERVICEFILE": str(service)}
    items, _ = exports.connections(env)
    exports.write(exports.prepare("pg-service", items, env, tmp_path))
    answer = through_psql(psql, service, plain, "SELECT current_database(), current_setting('search_path')")
    assert answer.returncode == 0, answer.stderr
    assert answer.stdout.strip() == f"{settings.database}|{SCHEMA},public"  # as the export spells it
    # The schema in double quotes inside the options value: libpq and the server keep its case, as SET search_path does
    answer = through_psql(psql, service, mixed, "SELECT (current_schemas(false))[1]")
    assert answer.returncode == 0, answer.stderr
    assert answer.stdout.strip() == MIXED  # folded to lower case, the schema would not be found and public would be
