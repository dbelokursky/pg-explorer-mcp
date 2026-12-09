"""What status says of the password (ADR 0012): where it comes from, a store that cannot be read, a password
typed after the server started."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pg_explorer_mcp import passwords
from pg_explorer_mcp.db import Database
from pg_explorer_mcp.passwords import (
    STORE,
    Passwords,
    line_of,
)
from pg_explorer_mcp.tools import build_tools
from tests.helpers import ROOT, Memory, unreachable_database_env
from tests.passwords_helpers import Locked


def status_lines(env: dict[str, str]) -> list[str]:
    return {tool.name: tool for tool in build_tools(Database(env), str(ROOT))}["status"].call({}).splitlines()


UNSET = "password: not set. Put it into the password store: python3 install.py password"


class TestStatus:
    def test_with_no_password_anywhere(self) -> None:
        lines = status_lines(unreachable_database_env())
        assert "password store: the memory of the tests" in lines
        assert UNSET in lines

    def test_with_the_password_in_the_store(self, own_password_store: Memory) -> None:
        env = unreachable_database_env()
        own_password_store.text = line_of(("127.0.0.1", env["PGPORT"], "pg_mcp_test", "pg_mcp_test"), "s3cret")
        lines = status_lines(env)
        assert "password: from the password store" in lines
        assert not any(line.startswith("warning: the password") for line in lines)
        assert "s3cret" not in "\n".join(lines)

    def test_with_the_password_in_the_environment(self) -> None:
        assert "password: from PGPASSWORD in the environment" in status_lines(
            dict(unreachable_database_env(), PGPASSWORD="x")
        )

    def test_with_the_password_in_the_file_of_those_who_had_one(self, tmp_path: Path) -> None:
        passfile = tmp_path / "pgpass"
        passfile.write_text("*:*:*:pg_mcp_test:written\n", encoding="utf-8")
        if sys.platform != "win32":
            passfile.chmod(0o600)
        lines = status_lines(dict(unreachable_database_env(), PGPASSFILE=str(passfile)))
        assert lines.count(UNSET) == 0
        assert (
            f"warning: the password comes from {passfile} in clear text: move it into the password store "
            "with python3 install.py password --move"
        ) in lines

    def test_switched_off_by_the_variable(self) -> None:
        passwords.use(None)
        lines = status_lines(dict(unreachable_database_env(), **{passwords.STORE_VARIABLE: "off"}))
        assert "password store: off (PG_EXPLORER_MCP_PASSWORD_STORE)" in lines
        assert UNSET in lines

    def test_on_a_system_without_a_store(self) -> None:
        passwords.use(None)
        lines = status_lines(unreachable_database_env())
        assert (
            "password store: this system has none, so the password comes from PGPASSWORD or the password file" in lines
        )

    def test_a_store_that_cannot_be_read_is_a_warning(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(passwords._process, "passwords", Passwords(Locked()))
        lines = status_lines(unreachable_database_env())
        assert "password store: locked" in lines
        assert "warning: the password store cannot be read: locked" in lines
        assert UNSET in lines

    def test_the_settings_are_read_again_so_a_new_password_needs_no_restart(
        self, own_password_store: Memory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env = unreachable_database_env()
        database = Database(env)
        assert database.settings is not None
        assert database.settings.password is None
        login = ("127.0.0.1", env["PGPORT"], "pg_mcp_test", "pg_mcp_test")
        monkeypatch.setattr(passwords, "REFRESH_S", 0)  # another process wrote the record a while ago
        own_password_store.text = line_of(login, "typed later")
        assert database.settings.password is None  # read when the server started
        database.reread()
        reread = database.settings
        assert reread is not None
        assert (reread.password, reread.source) == ("typed later", STORE)

    @pytest.mark.usefixtures("russian")
    def test_in_russian(self, own_password_store: Memory) -> None:
        env = unreachable_database_env()
        own_password_store.text = line_of(("127.0.0.1", env["PGPORT"], "pg_mcp_test", "pg_mcp_test"), "s3cret")
        lines = status_lines(env)
        assert "пароль: из хранилища паролей" in lines
        assert "пароль: не задан. Положите его в хранилище паролей: python3 install.py password" in status_lines(
            unreachable_database_env()
        )
