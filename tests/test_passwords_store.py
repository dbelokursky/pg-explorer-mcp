"""The store in front of the lines (ADR 0012): read once however many logins ask and again once the reading has
grown old, put replaces the line of a login; and which store a system has."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

from pg_explorer_mcp import passwords
from pg_explorer_mcp.passwords import (
    REGISTRY,
    STORE,
    DpapiFile,
    Keychain,
    Passwords,
    PasswordStoreError,
    SecretService,
    line_of,
    lookup,
)
from pg_explorer_mcp.stands import Target
from tests.helpers import Memory
from tests.passwords_helpers import LOGIN, Locked


class TestTheStore:
    @staticmethod
    def store() -> Passwords:
        return passwords.current({}) or pytest.fail("the test's store is not in use")

    def test_the_store_is_read_once_however_many_logins_ask(self, own_password_store: Memory) -> None:
        store = self.store()
        for _ in range(3):
            assert store.lookup("db.example", 5432, "orders", "billing") is None
        assert own_password_store.readings == 1

    def test_the_store_is_read_again_once_the_reading_has_grown_old(
        self, own_password_store: Memory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = self.store()
        assert store.lookup("db.example", 5432, "orders", "billing") is None
        own_password_store.text = line_of(LOGIN, "changed")
        assert store.lookup("db.example", 5432, "orders", "billing") is None  # read a moment ago
        monkeypatch.setattr(passwords, "REFRESH_S", 0)
        assert store.lookup("db.example", 5432, "orders", "billing") == "changed"
        assert own_password_store.readings == 2

    def test_put_replaces_the_line_of_the_same_login_where_it_wins_and_keeps_every_other_line(
        self, own_password_store: Memory
    ) -> None:
        own_password_store.text = "# mine\n*:*:*:billing:star\n" + line_of(LOGIN, "old") + "\n"
        self.store().put({LOGIN: "new", ("h", "5432", "d", "u"): "x"})
        # The replaced line moves in front of the wildcard: below it, the first line that fits would
        # keep winning, and a lookup right after the put would hand back the password just replaced.
        assert own_password_store.text.splitlines() == [
            "# mine",
            line_of(LOGIN, "new"),
            "*:*:*:billing:star",
            "h:5432:d:u:x",
        ]
        assert own_password_store.text.endswith("\n")
        assert self.store().lookup("db.example", 5432, "orders", "billing") == "new"

    def test_a_line_whose_fields_are_escaped_is_replaced_too(self, own_password_store: Memory) -> None:
        login = ("db:1", "5432", "or\\ders", "billing")
        own_password_store.text = line_of(login, "old") + "\n"
        self.store().put({login: "new"})
        assert own_password_store.text == line_of(login, "new") + "\n"

    def test_a_store_that_cannot_be_read_gives_no_password_and_says_why(self) -> None:
        locked = Locked()
        store = Passwords(locked)
        assert store.lookup("db.example", 5432, "orders", "billing") is None
        assert store.lookup("h", 5432, "d", "u") is None
        assert (store.problem(), locked.tried) == ("locked", 1)  # asked once, not on every login

    def test_nothing_to_put_writes_nothing_and_creates_no_record(self) -> None:
        memory = Memory()
        Passwords(memory).put({})
        assert (memory.text, memory.readings) == ("", 0)

    def test_a_store_that_cannot_be_written_keeps_what_was_read(self) -> None:
        class Sealed(Memory):
            def write(self, _text: str) -> None:
                raise PasswordStoreError("sealed")

        sealed = Sealed()
        sealed.text = line_of(LOGIN, "old") + "\n"
        store = Passwords(sealed)
        with pytest.raises(PasswordStoreError, match="sealed"):
            store.put({LOGIN: "new"})
        assert store.lookup("db.example", 5432, "orders", "billing") == "old"
        assert sealed.text == line_of(LOGIN, "old") + "\n"


class TestWhichStore:
    def test_the_choice_is_made_once_from_the_first_environment_that_asks(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(passwords._process, "decided", False)
        monkeypatch.setattr(passwords._process, "passwords", None)
        assert passwords.current({passwords.STORE_VARIABLE: "off"}) is None
        assert passwords.current({}) is None  # the same process, the same answer

    def test_use_replaces_the_store_of_the_process(self, own_password_store: Memory) -> None:
        other = Memory()
        other.text = line_of(LOGIN, "other") + "\n"
        passwords.use(other)
        assert lookup({}, "db.example", 5432, "orders", "billing") == ("other", STORE)
        assert own_password_store.readings == 0

    def test_macos_has_the_keychain_when_its_tool_is_there(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/security")
        assert isinstance(passwords._of_this_system({}), Keychain)
        monkeypatch.setattr(shutil, "which", lambda _name: None)
        assert passwords._of_this_system({}) is None

    def test_linux_has_the_keyring_of_the_desktop_when_its_tool_is_there(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/secret-tool" if name == "secret-tool" else None)
        store = passwords._of_this_system({})
        assert isinstance(store, SecretService)
        assert store._tool == "/usr/bin/secret-tool"

    def test_linux_without_a_desktop_keyring(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "platform", "linux")
        # The keychain tool of macOS found under a Linux name: no keyring tool, no store.
        monkeypatch.setattr(shutil, "which", lambda name: None if name == "secret-tool" else "/usr/bin/security")
        assert passwords._of_this_system({}) is None

    def test_windows_has_a_file_under_appdata_sealed_by_dpapi(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "platform", "win32")
        store = passwords._of_this_system({"APPDATA": str(tmp_path)})
        assert isinstance(store, DpapiFile)
        assert store._path == tmp_path / "pg-explorer-mcp" / "passwords"


# The keychain tool as the tests need it: the same arguments and exit codes, the records in a file next to it.
def test_a_password_of_a_registry_section_is_not_the_entry_s_and_loses_to_the_store() -> None:
    target = Target("dev1", "orders", "billing", {"host": "db", "password": "written"}, "stands.conf")
    env = target.env({"PGPASSWORD": "entry-secret"})
    assert "PGPASSWORD" not in env  # the entry's password never reaches a stand
    assert env[passwords.REGISTRY_PASSWORD] == "written"
    assert lookup(env, "db", 5432, "orders", "billing") == ("written", REGISTRY)
    store = passwords.current(env)
    assert store is not None
    store.put({("db", "5432", "orders", "billing"): "kept"})
    assert lookup(env, "db", 5432, "orders", "billing") == ("kept", STORE)
