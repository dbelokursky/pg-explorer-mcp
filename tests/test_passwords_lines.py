"""The lines of the password file (ADR 0012) and where a password is taken from: the environment, the store, the
file of those who had one, the registry — in that order."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pg_explorer_mcp import passwords
from pg_explorer_mcp.db import Settings
from pg_explorer_mcp.passwords import (
    ENVIRONMENT,
    FILE,
    REGISTRY,
    STORE,
    line_of,
    login_of,
    lookup,
    matches,
    without,
)
from tests.helpers import Memory
from tests.passwords_helpers import LOGIN


class TestLines:
    def test_a_line_escapes_a_colon_and_a_backslash_and_comes_back_as_it_was(self) -> None:
        login = ("db:1", "5432", "or\\ders", "bi:ll\\ing")
        line = line_of(login, "pa:ss\\word")
        assert line == r"db\:1:5432:or\\ders:bi\:ll\\ing:pa\:ss\\word"
        assert login_of(line) == login
        assert matches([line], *login[:1], 5432, "or\\ders", "bi:ll\\ing") == "pa:ss\\word"

    def test_a_comment_or_a_broken_line_is_no_login(self) -> None:
        assert login_of("# a comment") is None
        assert login_of("db:5432:orders") is None

    def test_the_first_line_that_fits_wins_and_a_star_matches_anything(self) -> None:
        lines = ["# comment", "", "db.example:5432:orders:billing:first", "*:5432:*:billing:second"]
        assert matches(lines, "db.example", 5432, "orders", "billing") == "first"
        assert matches(lines, "other", 5432, "hr", "billing") == "second"
        assert matches(lines, "other", 6432, "hr", "billing") is None
        assert matches(lines, "db.example", 5432, "orders", "someone") is None

    def test_a_socket_directory_is_matched_against_localhost_as_libpq_does(self) -> None:
        assert matches(["localhost:5432:orders:billing:secret"], "/tmp", 5432, "orders", "billing") == "secret"  # noqa: S108  (a socket directory, as libpq takes PGHOST)

    def test_without_drops_the_lines_of_exactly_these_logins_and_keeps_the_rest(self) -> None:
        lines = ["# mine", "*:*:*:billing:star", line_of(LOGIN, "exact")]
        assert without(lines, [LOGIN]) == ["# mine", "*:*:*:billing:star"]

    def test_merged_puts_a_new_login_in_front_of_a_wildcard_that_would_beat_it(self) -> None:
        # libpq takes the first line that fits, so a line appended after "*:*:*:*" would never be
        # used, whatever the command that wrote it says.
        out = passwords.merged(
            ["# mine", "*:*:*:*:old"], {("dev7-db", "5432", "orders", "billing"): "s3cret"}
        )
        assert out == ["# mine", "dev7-db:5432:orders:billing:s3cret", "*:*:*:*:old"]

    def test_merged_moves_the_line_of_a_login_that_stood_below_its_winner(self) -> None:
        lines = ["*:*:orders:billing:star", "dev7-db:5432:orders:billing:exact"]
        out = passwords.merged(lines, {("dev7-db", "5432", "orders", "billing"): "s3cret"})
        assert out == ["dev7-db:5432:orders:billing:s3cret", "*:*:orders:billing:star"]

    def test_merged_replaces_and_appends_when_nothing_in_the_file_beats_the_lines(self) -> None:
        lines = ["dev7-db:5432:orders:billing:old", "# mine"]
        written = {("dev7-db", "5432", "orders", "billing"): "s3cret", ("h", "5432", "db", "u"): "pw"}
        out = passwords.merged(lines, written)
        assert out == ["dev7-db:5432:orders:billing:s3cret", "# mine", "h:5432:db:u:pw"]


class TestLookup:
    @staticmethod
    def env(tmp_path: Path, text: str = "", **more: str) -> dict[str, str]:
        """The shell of a server whose password file is the test's; more variables as named."""
        passfile = tmp_path / "pgpass"
        passfile.write_text(text, encoding="utf-8")
        if sys.platform != "win32":
            passfile.chmod(0o600)
        return {"PGHOST": LOGIN[0], "PGUSER": LOGIN[3], "PGDATABASE": LOGIN[2], "PGPASSFILE": str(passfile), **more}

    def test_nothing_has_the_password(self, tmp_path: Path) -> None:
        assert lookup(self.env(tmp_path), "db.example", 5432, "orders", "billing") == (None, None)

    def test_the_environment_wins_over_the_store_the_file_and_the_registry(
        self, tmp_path: Path, own_password_store: Memory
    ) -> None:
        own_password_store.text = line_of(LOGIN, "kept")
        env = self.env(
            tmp_path, line_of(LOGIN, "written"), PGPASSWORD="given", **{passwords.REGISTRY_PASSWORD: "lined"}
        )
        assert lookup(env, "db.example", 5432, "orders", "billing") == ("given", ENVIRONMENT)

    def test_the_store_wins_over_the_file_and_the_registry(self, tmp_path: Path, own_password_store: Memory) -> None:
        own_password_store.text = line_of(LOGIN, "kept")
        env = self.env(tmp_path, line_of(LOGIN, "written"), **{passwords.REGISTRY_PASSWORD: "lined"})
        assert lookup(env, "db.example", 5432, "orders", "billing") == ("kept", STORE)

    def test_the_file_feeds_those_who_had_one_before_the_store(self, tmp_path: Path) -> None:
        env = self.env(tmp_path, line_of(LOGIN, "written"), **{passwords.REGISTRY_PASSWORD: "lined"})
        assert lookup(env, "db.example", 5432, "orders", "billing") == ("written", FILE)

    def test_a_password_written_in_the_registry_is_the_last_resort(self, tmp_path: Path) -> None:
        env = self.env(tmp_path, **{passwords.REGISTRY_PASSWORD: "lined"})
        assert lookup(env, "db.example", 5432, "orders", "billing") == ("lined", REGISTRY)

    def test_a_file_that_others_can_read_is_ignored_and_leaves_no_password(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "platform", "linux")
        env = self.env(tmp_path, line_of(LOGIN, "written"))
        (tmp_path / "pgpass").chmod(0o644)
        assert lookup(env, "db.example", 5432, "orders", "billing") == (None, None)

    def test_the_settings_say_where_the_password_of_each_host_comes_from(
        self, tmp_path: Path, own_password_store: Memory
    ) -> None:
        own_password_store.text = line_of(("h1", "5432", "orders", "billing"), "kept")
        env = self.env(
            tmp_path, line_of(("h2", "6544", "orders", "billing"), "written"), PGHOST="h1,h2", PGPORT="5432,6544"
        )
        settings = Settings.from_env(env)
        assert [(endpoint.password, endpoint.source) for endpoint in settings.endpoints] == [
            ("kept", STORE),
            ("written", FILE),
        ]
        assert (settings.password, settings.source) == ("kept", STORE)

    def test_switched_off_the_store_is_left_alone_however_full_it_is(
        self, tmp_path: Path, own_password_store: Memory
    ) -> None:
        own_password_store.text = line_of(LOGIN, "kept")
        env = self.env(tmp_path, line_of(LOGIN, "written"), **{passwords.STORE_VARIABLE: "off"})
        assert passwords.system(env) is None
        passwords.use(None)
        assert lookup(env, "db.example", 5432, "orders", "billing") == ("written", FILE)
        assert own_password_store.readings == 0

    @pytest.mark.parametrize("value", ["off", "OFF", " no ", "0", "false"])
    def test_off_in_any_spelling(self, value: str) -> None:
        assert passwords.system({passwords.STORE_VARIABLE: value}) is None
