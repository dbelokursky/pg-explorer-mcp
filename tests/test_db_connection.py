"""How the server connects, against a real PostgreSQL.

Through its Unix socket; through the first of several hosts that answers; and what it says of a login
that fails: no database, a wrong password, no password, TLS asked for and not offered.

The database, its fixtures and the helpers are in tests/db_fixtures.py."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pg8000.exceptions
import pg8000.native
import pytest

from pg_explorer_mcp.db import Database, DatabaseUnavailableError, Settings
from pg_explorer_mcp.tools import (
    build_tools,
)
from tests import db_fixtures
from tests.db_fixtures import env_with
from tests.helpers import ROOT

admin = db_fixtures.admin

pytestmark = pytest.mark.integration

LOGIN = "mcp_it_login"


@pytest.fixture(scope="module")
def login(admin: pg8000.native.Connection) -> Iterator[str]:
    admin.run(f"DROP ROLE IF EXISTS {LOGIN}")
    admin.run(f"CREATE ROLE {LOGIN} LOGIN PASSWORD 'right-password'")
    yield LOGIN
    admin.run(f"DROP ROLE IF EXISTS {LOGIN}")


def status_with(**env: str | None) -> str:
    database = Database(env_with(**env))
    try:
        return build_tools(database, str(ROOT))[0].call({})
    finally:
        database.close()


def connects(**env: str | None) -> bool:
    database = Database(env_with(**env))
    try:
        database.server_info()
    except DatabaseUnavailableError:
        return False
    finally:
        database.close()
    return True


def test_the_server_can_be_reached_through_its_unix_socket(admin: pg8000.native.Connection) -> None:
    directories = str(admin.run("SHOW unix_socket_directories")[0][0])
    directory = directories.split(",", maxsplit=1)[0].strip()
    port = Settings.from_env(os.environ).port
    if sys.platform == "win32" or not directory or not (Path(directory) / f".s.PGSQL.{port}").exists():
        pytest.skip("the server's Unix socket is not on this machine")
    text = status_with(PGHOST=directory)
    assert f"target: {Settings.from_env(os.environ).user}@{directory}:{port}/" in text
    assert "database: connected to" in text


class TestSeveralHosts:
    """PGHOST may list several hosts: the server tries them in turn and keeps the first that lets it in."""

    def test_a_dead_first_host_only_costs_the_time_to_refuse(self, unreachable_env: dict[str, str]) -> None:
        dead, live = unreachable_env["PGPORT"], Settings.from_env(os.environ)
        text = status_with(PGHOST=f"127.0.0.1,{live.host}", PGPORT=f"{dead},{live.port}")
        assert f"@127.0.0.1:{dead},{live.host}:{live.port}/" in text
        assert "database: connected to" in text

    def test_every_dead_host_is_named(self, unreachable_env: dict[str, str]) -> None:
        dead = unreachable_env["PGPORT"]
        text = status_with(PGHOST="127.0.0.1,127.0.0.1", PGPORT=dead)
        assert "None of the hosts let the login in." in text
        assert text.count(f"Nothing accepts connections at 127.0.0.1:{dead}") == 2


class TestConnectionHints:
    """Connection failures come back as hints that say what to fix."""

    def test_missing_database(self) -> None:
        assert "Database 'mcp_it_no_such_db' does not exist" in status_with(PGDATABASE="mcp_it_no_such_db")

    def test_wrong_password(self, login: str) -> None:
        env: dict[str, str | None] = {"PGUSER": login, "PGPASSWORD": "wrong-password"}
        if connects(**env):
            pytest.skip("the server trusts these connections, passwords are not checked")
        text = status_with(**env)
        # Windows discards what the server sent before it reset the connection, so the refusal
        # sometimes arrives without the server's message; both answers point at the password.
        refused = f"Login as '{login}' failed" in text and "Never paste it into the chat" in text
        dropped = f"closed it during the login of '{login}'" in text and "set the password again" in text
        assert refused or dropped, text

    def test_missing_password_points_to_the_command(self, login: str) -> None:
        env: dict[str, str | None] = {"PGUSER": login, "PGPASSWORD": None, "PGPASSFILE": str(ROOT / "no-such-pgpass")}
        if connects(**env):
            pytest.skip("the server trusts these connections, passwords are not checked")
        assert "Set the password with" in status_with(**env)

    def test_a_setting_no_encoding_can_send_names_the_setting(self) -> None:
        text = status_with(PGUSER="pos\udcffter")
        # The target line shows the settings as they are; the reason names the variable and not the character.
        assert "PGUSER holds a broken character that no encoding can send to the server (a lone surrogate)." in text

    def test_tls_required_but_not_offered(self) -> None:
        if connects(PGSSLMODE="require"):
            pytest.skip("the server offers TLS")
        text = status_with(PGSSLMODE="require")
        assert "TLS with" in text
        assert "PGSSLMODE" in text
