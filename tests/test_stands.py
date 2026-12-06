"""Many stands in one entry, without a database: the registry, the pool and the tools' routing (ADR 0006)."""

from __future__ import annotations

import contextvars
import io
import json
import os
import re
import socket
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pg8000.exceptions
import pytest

from pg_explorer_mcp import __main__ as entry
from pg_explorer_mcp import compare, db, i18n, stand_tools
from pg_explorer_mcp.budget import DEFAULT_BUDGET, fit_to_budget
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
    Settings,
    join_hosts,
    split_hosts,
    time_budget,
)
from pg_explorer_mcp.queries import SavedQueries
from pg_explorer_mcp.querylog import QueryLog
from pg_explorer_mcp.stand_tools import STAND_ONLY_TOOLS, STAND_PROFILES, build_stand_tools
from pg_explorer_mcp.stands import (
    Call,
    Pool,
    Registry,
    StandError,
    Target,
    by_database,
    exported_sections,
    listed,
    load_registry,
    parse_service_file,
    registry_files,
    stands_enabled,
    summarize,
    whole_database,
)
from pg_explorer_mcp.tools import ALL_SCHEMAS_SQL, PROFILES, Tool, ToolError, build_tools
from tests.helpers import ROOT, rpc

STANDS_ON = {"PG_EXPLORER_MCP_STANDS": "*"}
# dev1 mixes a database with a login per schema (orders) and one with a single section (archive); dev2 has a
# login per schema; ift1 is one section, as a connection imported from DBeaver is, read as a whole through it.
NAMES = (
    "dev1.orders.billing",
    "dev1.orders.shipping",
    "dev1.archive.billing",
    "dev2.orders.billing",
    "dev2.orders.returns",
    "ift1.orders.billing",
)


def sections(host: str = "db.example.com", port: str = "5432") -> str:
    return "".join(f"[{name}]\nhost={host}\nport={port}\n\n" for name in NAMES)


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def loaded(env: dict[str, str], files: list[Path]) -> Registry:
    registry = load_registry(env, files)
    assert registry is not None
    return registry


@pytest.fixture
def registry(tmp_path: Path) -> Registry:
    return loaded(STANDS_ON, [write(tmp_path / "stands.conf", sections())])


def by_name(tools: list[Tool]) -> dict[str, Tool]:
    return {tool.name: tool for tool in tools}


class TestServiceFile:
    def test_sections_keys_and_values(self) -> None:
        text = "# psql services\n[dev1.orders.billing]\n Host = db \nOPTIONS=-c search_path=x\n\n[reports]\nport=1\n"
        assert parse_service_file(text) == (
            {"dev1.orders.billing": {"host": "db", "options": "-c search_path=x"}, "reports": {"port": "1"}},
            [],
        )

    def test_the_sections_an_export_wrote_are_known_by_the_line_above_them(self) -> None:
        text = (
            "# pg-explorer-mcp export\n[dev1.orders.billing]\nhost=db\n\n# mine\n[dev2.orders.billing]\nhost=db\n"
            "# pg-explorer-mcp export\n\n[dev3.orders.billing]\nhost=db\n"
        )
        assert exported_sections(text) == {"dev1.orders.billing"}

    def test_the_sections_pg_mcp_0_7_exported_are_known_too(self) -> None:
        text = "# pg-mcp export\n[dev1.orders.billing]\nhost=db\n\n# mine\n[dev2.orders.billing]\nhost=db\n"
        assert exported_sections(text) == {"dev1.orders.billing"}

    def test_lines_it_cannot_read_are_reported_by_number(self) -> None:
        found, problems = parse_service_file("host=orphan\n[dev1.orders.billing]\nhost=db\njust words\n")
        assert found == {"dev1.orders.billing": {"host": "db"}}
        assert problems == ["line 1 is neither [section] nor key=value", "line 4 is neither [section] nor key=value"]


@pytest.mark.parametrize(
    ("raw", "patterns"),
    [("", None), ("  ", None), ("off", None), ("No", None), ("false", None), ("0", None), ("*", ["*"])],
)
def test_pg_mcp_stands_switches_stands_on(raw: str, patterns: list[str] | None) -> None:
    assert stands_enabled({"PG_EXPLORER_MCP_STANDS": raw}) == patterns


def test_pg_mcp_stands_takes_patterns_in_any_case() -> None:
    assert stands_enabled({}) is None
    assert stands_enabled({"PG_EXPLORER_MCP_STANDS": "Dev*, ift2,"}) == ["dev*", "ift2"]


class TestRegistryFiles:
    @pytest.fixture
    def home(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
        """A home folder of the test's own: a real one may hold the registry of pg-mcp 0.7.0."""
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        return tmp_path

    def test_defaults_are_in_the_home_folder(self, home: Path) -> None:
        assert registry_files({}) == [home / ".pg-explorer-mcp" / "stands.conf", home / ".pg_service.conf"]

    def test_the_registry_of_pg_mcp_0_7_is_read_while_there_is_no_new_one(self, home: Path) -> None:
        (home / ".pg-mcp").mkdir()
        old = write(home / ".pg-mcp" / "stands.conf", sections())
        assert registry_files({})[0] == old
        (home / ".pg-explorer-mcp").mkdir()
        new = write(home / ".pg-explorer-mcp" / "stands.conf", sections())
        assert registry_files({})[0] == new

    def test_windows_reads_the_old_registry_in_appdata_too(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(sys, "platform", "win32")
        (tmp_path / "pg-mcp").mkdir()
        old = write(tmp_path / "pg-mcp" / "stands.conf", sections())
        assert registry_files({"APPDATA": str(tmp_path)})[0] == old

    def test_windows_keeps_them_in_appdata(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setattr(sys, "platform", "win32")
        assert registry_files({"APPDATA": str(tmp_path)}) == [
            tmp_path / "pg-explorer-mcp" / "stands.conf",
            tmp_path / "postgresql" / ".pg_service.conf",
        ]

    def test_variables_name_the_files(self, tmp_path: Path) -> None:
        env = {"PG_EXPLORER_MCP_STANDS_FILE": "~/stands.conf", "PGSERVICEFILE": str(tmp_path / "service.conf")}
        assert registry_files(env) == [Path.home() / "stands.conf", tmp_path / "service.conf"]


class TestLoadRegistry:
    def test_off_without_pg_mcp_stands_whatever_lies_on_disk(self, tmp_path: Path) -> None:
        assert load_registry({}, [write(tmp_path / "stands.conf", sections())]) is None

    def test_reads_the_connections_named_stand_database_schema(self, tmp_path: Path) -> None:
        own = write(tmp_path / "stands.conf", sections())
        registry = loaded(STANDS_ON, [own])
        assert [target.name for target in registry.targets] == list(NAMES)
        assert registry.stands() == ["dev1", "dev2", "ift1"]
        assert (registry.files, registry.warnings) == ([str(own)], [])
        assert registry.targets[0].source == str(own)

    def test_ordinary_services_are_left_to_psql(self, tmp_path: Path) -> None:
        others = "[reports]\nhost=db\n[dev1.orders]\nhost=db\n[a.b.c.d]\nhost=db\n[dev1.orders.two words]\nhost=db\n"
        registry = loaded(STANDS_ON, [write(tmp_path / "stands.conf", others + sections())])
        assert (len(registry.targets), registry.warnings) == (len(NAMES), [])

    def test_patterns_choose_the_stands_and_names_fold_to_lower_case(self, tmp_path: Path) -> None:
        own = write(tmp_path / "stands.conf", "[DEV7.orders.billing]\nhost=db\n" + sections())
        assert loaded({"PG_EXPLORER_MCP_STANDS": "dev*"}, [own]).stands() == ["dev1", "dev2", "dev7"]

    def test_copies_an_export_wrote_are_not_stands(self, tmp_path: Path) -> None:
        service = write(
            tmp_path / "service.conf", "# pg-explorer-mcp export\n[dev3.orders.billing]\nhost=db\n" + sections()
        )
        assert [target.name for target in loaded(STANDS_ON, [service]).targets] == list(NAMES)

    def test_the_import_file_wins_over_pg_service_conf(self, tmp_path: Path) -> None:
        own = write(tmp_path / "stands.conf", "[dev1.orders.billing]\nhost=imported\n")
        service = write(
            tmp_path / "service.conf", "[dev1.orders.billing]\nhost=by-hand\n[dev2.orders.billing]\nhost=db2\n"
        )
        registry = loaded(STANDS_ON, [own, service])
        assert {target.name: target.options["host"] for target in registry.targets} == {
            "dev1.orders.billing": "imported",
            "dev2.orders.billing": "db2",
        }
        assert registry.files == [str(own), str(service)]

    def test_broken_sections_become_warnings_and_the_rest_still_loads(self, tmp_path: Path) -> None:
        own = write(
            tmp_path / "stands.conf",
            "[dev1.orders.nohost]\nport=5432\n"
            "[dev1.orders.badport]\nhost=db\nport=5432x\n"
            "[dev1.orders.slow]\nhost=db\nconnect_timeout=ten\nnonsense\n"
            "[dev1.orders.billing]\nhost=db\n",
        )
        registry = loaded(STANDS_ON, [own])
        assert [target.name for target in registry.targets] == ["dev1.orders.billing"]
        assert registry.warnings == [
            f"{own}: line 9 is neither [section] nor key=value",
            f"stand connection dev1.orders.nohost in {own} has no host, skipped",
            f"stand connection dev1.orders.badport in {own} has port='5432x', not a number, skipped",
            f"stand connection dev1.orders.slow in {own} has connect_timeout='ten', not a number, skipped",
        ]

    def test_a_stand_may_list_several_hosts_with_one_port_each(self, tmp_path: Path) -> None:
        own = write(
            tmp_path / "stands.conf",
            "[dev1.orders.billing]\nhost=h1,h2\nport=6544,6545\n"
            "[dev1.orders.shared]\nhost=h1, h2\nport=6544\n"
            "[dev1.orders.odd]\nhost=h1,h2\nport=1,2,3\n"
            "[dev1.orders.text]\nhost=h1,h2\nport=1,x\n",
        )
        registry = loaded(STANDS_ON, [own])
        assert [target.address for target in registry.targets] == ["h1:6544,h2:6545", "h1:6544,h2:6544"]
        assert registry.warnings == [
            f"stand connection dev1.orders.odd in {own}: PGPORT='1,2,3' lists 3 ports for 2 hosts: "
            "give one port for all of them, or one for each, skipped",
            f"stand connection dev1.orders.text in {own} has port='1,x', not a number, skipped",
        ]

    def test_missing_files_are_skipped_quietly(self, tmp_path: Path) -> None:
        registry = loaded(STANDS_ON, [tmp_path / "absent.conf", write(tmp_path / "stands.conf", sections())])
        assert (len(registry.targets), registry.warnings) == (len(NAMES), [])

    def test_a_file_it_cannot_read_is_a_warning(self, tmp_path: Path) -> None:
        binary = tmp_path / "binary.conf"
        binary.write_bytes(b"[dev9.orders.billing]\nhost=\xff\n")
        folder = tmp_path / "folder.conf"
        folder.mkdir()
        registry = loaded(STANDS_ON, [binary, folder, write(tmp_path / "stands.conf", sections())])
        assert len(registry.targets) == len(NAMES)
        assert [warning.startswith(f"cannot read the stands registry {path}: ") for path, warning in zip(
            (binary, folder), registry.warnings
        )] == [True, True]  # fmt: skip
        assert len(registry.warnings) == 2

    def test_no_stands_at_all_says_where_it_looked(self, tmp_path: Path) -> None:
        env = dict(
            STANDS_ON, PG_EXPLORER_MCP_STANDS_FILE=str(tmp_path / "a.conf"), PGSERVICEFILE=str(tmp_path / "b.conf")
        )
        registry = load_registry(env)
        assert registry is not None
        assert registry.targets == []
        assert registry.warnings == [
            f"PG_EXPLORER_MCP_STANDS is set, but no stands were found in {tmp_path / 'a.conf'}, {tmp_path / 'b.conf'}; "
            "working with the PG* settings; "
            "install.py import brings the stands in from DBeaver, DataGrip or a pg_service.conf file"
        ]

    def test_files_come_from_the_environment(self, tmp_path: Path) -> None:
        own = write(tmp_path / "stands.conf", sections())
        env = dict(STANDS_ON, PG_EXPLORER_MCP_STANDS_FILE=str(own), PGSERVICEFILE=str(tmp_path / "absent.conf"))
        registry = load_registry(env)
        assert registry is not None
        assert len(registry.targets) == len(NAMES)


class TestTarget:
    def test_the_name_gives_database_login_and_search_path(self) -> None:
        target = Target("dev1", "orders", "billing", {"host": "db"}, "stands.conf")
        assert (target.name, target.label) == ("dev1.orders.billing", "dev1 / orders / billing")
        base = {
            "PGHOST": "entry-host",
            "PGUSER": "entry-user",
            "PGPASSWORD": "entry-secret",
            "PGDATABASE": "entry-db",
            "PGPASSFILE": "/home/me/.pgpass",
            "PGSSLMODE": "verify-full",
            "PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS": "7000",
            "HOME": "/home/me",
        }
        assert target.env(base) == {
            "PGPASSFILE": "/home/me/.pgpass",
            "PGSSLMODE": "verify-full",
            "PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS": "7000",
            "PG_EXPLORER_MCP_SOCKET_TIMEOUT_S": "10",
            "PGHOST": "db",
            "PGPORT": "5432",
            "PGDATABASE": "orders",
            "PGUSER": "billing",
            "PG_EXPLORER_MCP_SEARCH_PATH": "billing",
        }

    def test_the_section_overrides_the_entry(self) -> None:
        options = {
            "host": "db",
            "port": "6432",
            "dbname": "orders_db",
            "user": "billing_ro",
            "connect_timeout": "3",
            "sslmode": "require",
            "sslrootcert": "/etc/ca.pem",
            "password": "in-the-section",
        }
        env = Target("dev1", "orders", "billing", options, "stands.conf").env(
            {"PGSSLMODE": "disable", "PG_EXPLORER_MCP_SOCKET_TIMEOUT_S": "20"}
        )
        settings = Settings.from_env(env)
        assert (settings.host, settings.port, settings.database, settings.user) == (
            "db",
            6432,
            "orders_db",
            "billing_ro",
        )
        assert (settings.sslmode, settings.sslrootcert, settings.password) == (
            "require",
            "/etc/ca.pem",
            "in-the-section",
        )
        assert (settings.socket_timeout_s, settings.search_path) == (3, "billing")

    def test_several_hosts_go_to_the_server_as_libpq_takes_them(self) -> None:
        target = Target("dev1", "orders", "billing", {"host": "h1,h2", "port": "6544,6545"}, "x")
        env = target.env({})
        assert (env["PGHOST"], env["PGPORT"]) == ("h1,h2", "6544,6545")
        assert (target.endpoints(), target.address) == ([("h1", 6544), ("h2", 6545)], "h1:6544,h2:6545")
        assert [endpoint.address for endpoint in Settings.from_env(env).endpoints] == ["h1:6544", "h2:6545"]
        assert Target("dev1", "orders", "billing", {"host": "h1, h2"}, "x").address == "h1:5432,h2:5432"

    def test_the_entry_timeout_applies_when_the_section_has_none(self) -> None:
        env = Target("dev1", "orders", "billing", {"host": "db"}, "x").env({"PG_EXPLORER_MCP_SOCKET_TIMEOUT_S": "20"})
        assert env["PG_EXPLORER_MCP_SOCKET_TIMEOUT_S"] == "20"

    def test_the_login_is_the_user_of_the_section_else_the_schema(self) -> None:
        assert Target("dev1", "orders", "billing", {"host": "db"}, "x").login == "billing"
        assert Target("dev1", "orders", "billing", {"host": "db", "user": "reader"}, "x").login == "reader"

    def test_for_schema_keeps_the_login_and_the_server_and_changes_the_rest(self) -> None:
        section = Target("ift1", "orders", "reader", {"host": "db", "port": "6432", "sslmode": "require"}, "x")
        target = section.for_schema("hr")
        assert (target.name, target.label, target.login) == ("ift1.orders.hr", "ift1 / orders / hr", "reader")
        env = target.env({})
        assert (env["PGHOST"], env["PGPORT"], env["PGDATABASE"], env["PGSSLMODE"]) == (
            "db",
            "6432",
            "orders",
            "require",
        )
        assert (env["PGUSER"], env["PG_EXPLORER_MCP_SEARCH_PATH"]) == ("reader", "hr")
        assert (section.schema, section.options.get("user")) == ("reader", None)  # the section is as it was


def test_a_database_is_read_as_a_whole_when_its_sections_share_one_login() -> None:
    reader = Target("ift2", "orders", "reader", {"host": "db"}, "x")
    billing = Target("ift2", "orders", "billing", {"host": "db", "user": "reader"}, "x")
    shipping = Target("ift2", "orders", "shipping", {"host": "db"}, "x")
    assert whole_database([reader]) is reader
    assert whole_database([reader, billing]) is reader  # two sections, one login
    assert whole_database([billing, shipping]) is None  # a login per schema
    assert by_database([shipping, reader]) == [("orders", [reader, shipping])]


class TestRegistry:
    def test_stands_sort_by_their_numbers(self) -> None:
        targets = [Target(stand, "o", "s", {"host": "db"}, "x") for stand in ("dev10", "ift1", "dev2", "prod")]
        assert Registry(targets).stands() == ["dev2", "dev10", "ift1", "prod"]

    def test_a_stand_is_found_whatever_the_case(self, registry: Registry) -> None:
        assert registry.stand(" DEV1 ") == "dev1"

    @pytest.mark.parametrize(
        ("name", "message"),
        [
            (None, "Pass stand, one of: dev1–dev2, ift1."),
            (" ", "Pass stand, one of: dev1–dev2, ift1."),
            ("dev11", "No stand 'dev11' in the registry. Similar: dev1, dev2."),
            ("prod", "No stand 'prod' in the registry. Stands: dev1–dev2, ift1."),
        ],
    )
    def test_a_wrong_stand_is_explained(self, registry: Registry, name: Any, message: str) -> None:
        with pytest.raises(StandError) as caught:
            registry.stand(name)
        assert str(caught.value) == message

    def test_the_schema_picks_the_login(self, registry: Registry) -> None:
        assert registry.target("dev1", "shipping").name == "dev1.orders.shipping"
        assert registry.target("dev1", '"Shipping"').name == "dev1.orders.shipping"
        assert registry.target("dev1", "billing", " Archive ").name == "dev1.archive.billing"

    @pytest.mark.parametrize(
        ("schema", "database", "message"),
        [
            (None, None, "Pass schema: on stand dev1 data is read in the schema you name, with its login."),
            ("", None, "Pass schema: on stand dev1 data is read in the schema you name, with its login."),
            ("billing", None, "Schema 'billing' exists in several databases of dev1: archive, orders. Pass database"),
            ("shipping", "archive", "Schema 'shipping' of dev1 is in orders, not in 'archive'. Pass one of those"),
            ("shiping", None, "Stand dev1 has no schema 'shiping' that the server has a login for. Similar: shipping."),
            (
                "hr",
                None,
                "Stand dev1 has no schema 'hr' that the server has a login for. Its schemas: billing, shipping; "
                "any schema of archive, passed with database.",
            ),
            ("hr", "nowhere", "Stand dev1 has no database 'nowhere' in the registry. Databases: archive, orders."),
        ],
    )
    def test_a_wrong_schema_is_explained(self, registry: Registry, schema: Any, database: Any, message: str) -> None:
        with pytest.raises(StandError) as caught:
            registry.target("dev1", schema, database)
        assert str(caught.value).startswith(message)

    def test_a_database_with_one_login_reads_any_schema_through_it(self, registry: Registry) -> None:
        """ift1 is one section: a stand where one login reads dozens of schemas is imported as such a section."""
        target = registry.target("ift1", ' "Public" ')
        assert (target.name, target.label, target.login) == ("ift1.orders.public", "ift1 / orders / public", "billing")
        env = target.env({})
        assert (env["PGUSER"], env["PG_EXPLORER_MCP_SEARCH_PATH"], env["PGHOST"]) == (
            "billing",
            "public",
            "db.example.com",
        )
        assert registry.target("ift1", "billing").name == "ift1.orders.billing"  # a schema of the registry, as it is
        # On dev1, archive is read as a whole and orders has a login per schema: a schema the registry lacks
        # is refused unless database names archive.
        assert registry.target("dev1", "hr", "archive").name == "dev1.archive.hr"
        assert registry.target("dev1", "hr", "archive").login == "billing"
        with pytest.raises(
            StandError, match=r"^Stand dev1 has no schema 'hr' .* any schema of archive, passed with database\.$"
        ):
            registry.target("dev1", "hr", "orders")

    def test_two_databases_read_as_a_whole_need_the_database_named(self, tmp_path: Path) -> None:
        text = (
            "[ift2.orders.reader]\nhost=db\n\n"
            "[ift2.orders.billing]\nhost=db\nuser=reader\n\n"  # two sections, one login: still read as a whole
            "[ift2.archive.reader]\nhost=db\n\n"
        )
        registry = loaded(STANDS_ON, [write(tmp_path / "stands.conf", text)])
        assert registry.target("ift2", "hr", "orders").login == "reader"
        assert registry.target("ift2", "billing").name == "ift2.orders.billing"
        with pytest.raises(StandError) as caught:
            registry.target("ift2", "hr")
        assert str(caught.value) == (
            "Schema 'hr' is not in the registry of ift2, and its databases archive, orders are each read as a whole "
            "with one login. Pass database to say which one holds it."
        )
        assert registry.schemas_hint("ift2") == "any schema of archive, orders: list_schemas shows them"
        with pytest.raises(StandError, match=r"Its schemas: any schema of archive, orders: list_schemas shows them\.$"):
            registry.target("ift2", "")

    @pytest.mark.usefixtures("russian")
    def test_the_schemas_hint_in_russian(self, registry: Registry) -> None:
        assert registry.schemas_hint("dev1") == "billing, shipping; любая схема базы archive вместе с database"
        assert registry.schemas_hint("ift1") == "любая схема базы orders: list_schemas покажет их"


@pytest.mark.parametrize(
    ("stands", "text"),
    [
        ([], "none"),
        (["dev1"], "dev1"),
        (["dev1", "dev2", "dev3", "dev5", "dev7", "dev8"], "dev1–dev3, dev5, dev7–dev8"),
        ([*(f"dev{number}" for number in range(1, 51)), "ift1", "ift2", "ift3"], "dev1–dev50, ift1–ift3"),
        (["dev2", "prod", "x1y"], "dev2, prod, x1y"),
    ],
)
def test_summarize_folds_numbered_runs(stands: list[str], text: str) -> None:
    assert summarize(stands) == text


def test_join_hosts_writes_what_split_hosts_reads() -> None:
    """One rule for the host and port lists, next to the rule that reads them: the import and the export agree."""
    assert join_hosts([("h1", 5432), ("h2", "5432")]) == ("h1,h2", "5432")  # one port for all of them
    assert join_hosts([("h1", 6544), ("h2", 6545)]) == ("h1,h2", "6544,6545")  # one per host
    assert split_hosts(*join_hosts([("h1", 6544), ("h2", 6545)])) == [("h1", 6544), ("h2", 6545)]


class TestCall:
    """The state of one call over stands, written by the call alone, and not at all once it has answered."""

    def test_a_note_that_comes_after_the_call_answered_is_taken_by_none(self) -> None:
        call = Call()
        assert call.note("dev1", "ok") is True
        with time_budget(-1):  # this thread's deadline is past: the call it worked for has answered
            assert call.note("dev2", "error") is False
        assert call.outcomes == {"dev1": "ok"}
        assert call.log_context() == {"stands": {"dev1": "ok"}}

    def test_the_login_names_the_stand_and_schema_until_the_call_answers(self, registry: Registry) -> None:
        target = registry.targets[0]
        call = Call(login=target)
        assert call.log_context() == {"stand": target.stand, "schema": target.schema}
        call.answered(["dev9"], "skipped")
        assert call.log_context() == {"stands": {"dev9": "skipped"}}  # the outcomes, not the login, which is no one's


class TestPool:
    def test_connections_open_on_demand_and_only_the_recent_ones_stay(self, registry: Registry, tmp_path: Path) -> None:
        pool = Pool(registry, {"PGPASSFILE": str(tmp_path / "absent")}, limit=2)
        first, second, third = registry.targets[:3]
        assert pool.open_count() == 0
        database = pool.database(first)
        assert pool.database(first) is database
        pool.database(second)
        pool.database(third)  # the first is the least recently used now
        assert pool.open_count() == 2
        assert pool.database(first) is not database
        pool.close()
        assert pool.open_count() == 0

    def test_at_least_one_connection_stays(self, registry: Registry) -> None:
        assert Pool(registry, {}, limit=0).limit == 1

    def test_the_query_log_sees_the_login_in_use(self, registry: Registry, tmp_path: Path) -> None:
        pool = Pool(registry, {"PGPASSFILE": str(tmp_path / "absent")})
        assert (pool.settings, pool.log_context(), pool.statements_run, pool.rows_read) == (None, {}, 0, 0)
        pool.database(registry.targets[1])
        assert pool.log_context() == {"stand": "dev1", "schema": "shipping"}
        assert pool.settings is not None
        assert (pool.settings.user, pool.settings.database) == ("shipping", "orders")

    def test_the_connect_timeout_is_the_sections_else_the_entrys(self, registry: Registry) -> None:
        target = registry.targets[0]
        assert Pool(registry, {}).connect_timeout(target) == 10
        assert Pool(registry, {"PG_EXPLORER_MCP_SOCKET_TIMEOUT_S": "20"}).connect_timeout(target) == 20
        assert Pool(registry, {"PG_EXPLORER_MCP_SOCKET_TIMEOUT_S": "ten"}).connect_timeout(target) == 10
        assert (
            Pool(registry, {"PG_EXPLORER_MCP_SOCKET_TIMEOUT_S": "²"}).connect_timeout(target) == 10
        )  # a digit to isdigit, no number to int
        slow = replace(target, options={**target.options, "connect_timeout": "3"})
        assert Pool(registry, {"PG_EXPLORER_MCP_SOCKET_TIMEOUT_S": "20"}).connect_timeout(slow) == 3

    def test_a_thread_of_a_call_over_several_stands_leaves_the_login_of_the_call_alone(
        self, registry: Registry, tmp_path: Path
    ) -> None:
        pool = Pool(registry, {"PGPASSFILE": str(tmp_path / "absent")})
        first, second = registry.targets[:2]
        pool.database(first)
        taken: list[object] = []

        def take(due: float) -> None:
            db.answer_by(due)
            try:
                taken.append(pool.database(second))
            except db.OverdueError:
                taken.append("overdue")

        for due in (time.monotonic() + 60, time.monotonic() - 1):
            thread = threading.Thread(target=contextvars.copy_context().run, args=(take, due))
            thread.start()
            thread.join()
        assert pool.current == first  # the query log names the login of the call, whatever its threads took
        assert isinstance(taken[0], Database)
        assert taken[1] == "overdue"  # a thread whose call has answered takes no connection
        assert pool.open_count() == 2

    def test_a_connection_stays_while_a_thread_that_took_it_runs_whoever_took_it_since(
        self, registry: Registry, tmp_path: Path
    ) -> None:
        """A late stand's thread took it, then the next call: closing it then would cut the late statement short."""
        pool = Pool(registry, {"PGPASSFILE": str(tmp_path / "absent")}, limit=1)
        first, second = registry.targets[:2]
        took, done = threading.Event(), threading.Event()

        def late() -> None:
            db.answer_by(time.monotonic() + 60)
            pool.database(first)
            took.set()
            done.wait(5)

        thread = threading.Thread(target=contextvars.copy_context().run, args=(late,))
        thread.start()
        took.wait(5)
        pool.database(first)  # the next call, on the same stand
        pool.database(second)  # then another stand: the first is the oldest connection beyond the limit
        assert pool.open_count() == 2
        done.set()
        thread.join()
        pool.trim()
        assert pool.open_count() == 1


@pytest.fixture
def pool(tmp_path: Path, unreachable_env: dict[str, str]) -> Pool:
    """The registry's stands, every one on a local port where nothing listens."""
    own = write(tmp_path / "stands.conf", sections(host="127.0.0.1", port=unreachable_env["PGPORT"]))
    return Pool(loaded(STANDS_ON, [own]), unreachable_env)


@pytest.fixture
def tools(pool: Pool) -> dict[str, Tool]:
    return by_name(build_stand_tools(pool, str(ROOT)))


class TestOfflineTools:
    """The stand tools with every stand unreachable: routing and messages, no database needed."""

    def test_a_tool_keeps_its_name_and_its_description_in_both_modes(self, pool: Pool) -> None:
        """The two builders used to carry a copy each of every title and description: the texts are one table now."""
        one = by_name(build_tools(Database({"PGPORT": "not-a-number"}), str(ROOT), profile="analyst"))
        many = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        assert set(many) - set(one) == {"list_schemas", "compare_schema"}  # the tools only a server with stands has
        for name, tool in many.items():
            if name in one:
                assert tool.title == one[name].title, name
                assert tool.description.startswith(one[name].description), name  # status adds a note on stands

    @pytest.mark.parametrize("profile", list(PROFILES))
    def test_every_profile_has_the_stand_tools_right_after_the_tools_they_follow(
        self, pool: Pool, profile: str
    ) -> None:
        names = [tool.name for tool in build_stand_tools(pool, str(ROOT), profile=profile)]
        # run_saved_query appears only when the group saved queries: without a file it is not offered.
        assert names == [name for name in STAND_PROFILES[profile] if name != "run_saved_query"]
        assert [name for name in names if name not in STAND_ONLY_TOOLS] == [
            name for name in PROFILES[profile] if name != "run_saved_query"
        ]
        assert [names[names.index(after) + 1] for after in STAND_ONLY_TOOLS.values()] == list(STAND_ONLY_TOOLS)

    def test_a_saved_query_on_a_stand_uses_the_schemas_login(self, pool: Pool, tmp_path: Path) -> None:
        file = write(tmp_path / "queries.conf", "[one]\nquery = SELECT 1\n")
        saved = SavedQueries.from_env({"PG_EXPLORER_MCP_QUERIES_FILE": str(file)})
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst", saved=saved))
        lines = tools["run_saved_query"].call({"stand": "dev1", "schema": "shipping", "name": "one"}).splitlines()
        assert lines[0] == "dev1 / orders / shipping"
        assert lines[1].startswith("  ")  # why the stand did not answer, under its label

    def test_status_tells_of_a_query_refused_after_an_edit(self, pool: Pool, tmp_path: Path) -> None:
        """Status showed the warnings of start-up only: the query was gone, and nothing said why."""
        file = write(tmp_path / "queries.conf", "[one]\nquery = SELECT 1\n")
        found = SavedQueries.from_env({"PG_EXPLORER_MCP_QUERIES_FILE": str(file)})
        tools = by_name(build_stand_tools(pool, str(ROOT), saved=found))
        assert "left out" not in tools["status"].call({})
        write(file, "[one]\nquery = SELECT 1\n[oops]\nquery = DELETE FROM orders\n")
        assert "warning: Query oops was left out:" in tools["status"].call({})

    def test_the_schema_profile_in_full(self) -> None:
        assert STAND_PROFILES["schema"] == (
            "status",
            "list_schemas",
            "list_tables",
            "search_schema",
            "describe_table",
            "compare_schema",
            "schema_diagram",
        )

    def test_every_tool_but_status_needs_a_stand_and_data_needs_a_schema(self, pool: Pool) -> None:
        required = {
            tool.name: tool.describe()["inputSchema"].get("required", [])
            for tool in build_stand_tools(pool, str(ROOT), profile="analyst")
        }
        # search_schema and run_select take stand or stands; the handler insists on one of them.
        assert required == {
            "status": [],
            "list_schemas": ["stand"],
            "list_tables": ["stand"],
            "search_schema": ["text"],
            "describe_table": ["stand", "table"],
            "compare_schema": ["stand_a", "schema"],
            "schema_diagram": ["stand", "schema"],
            "db_health": ["stand"],
            "sample_rows": ["stand", "table"],
            "explain_query": ["stand", "schema", "query"],
            "run_select": ["schema", "query"],
        }

    def test_only_the_analyst_can_ask_explain_to_run_the_query(self, pool: Pool, tools: dict[str, Tool]) -> None:
        analyst = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        assert "analyze" in analyst["explain_query"].properties
        assert "analyze" not in tools["explain_query"].properties
        assert "stand" not in tools["describe_table"].description  # the rule is in the instructions, once

    def test_status_without_a_stand_lists_the_stands_and_connects_nowhere(
        self, pool: Pool, tools: dict[str, Tool]
    ) -> None:
        lines = tools["status"].call({}).splitlines()
        assert "stands: 3 (dev1–dev2, ift1), connections in the registry: 6" in lines
        assert any(line.startswith("access: read only. Nothing can be inserted") for line in lines)
        assert any(line.endswith("stands covers at most 100 stands per call") for line in lines)
        assert "pass stand to status to check that stand's connection" in lines
        assert pool.open_count() == 0

    def test_status_with_a_stand_lists_its_schemas_and_checks_one_login(self, tools: dict[str, Tool]) -> None:
        lines = tools["status"].call({"stand": "dev1"}).splitlines()
        # archive is read as a whole: its schemas come from the catalog, which is out of reach here
        assert lines[-5].startswith("dev1 / archive: Nothing accepts connections at 127.0.0.1:")
        assert lines[-4:-2] == ["dev1 / orders: billing, shipping", "checked with dev1 / archive / billing"]
        assert lines[-2] == "password: not set. Put it into the password store: python3 install.py password"
        assert lines[-1].startswith("database: unavailable. Nothing accepts connections at 127.0.0.1:")

    def test_a_login_the_server_turned_down_is_followed_by_the_next_one(
        self, tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        logins: list[str] = []

        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            assert self.settings is not None
            logins.append(self.settings.user)
            if self.settings.user == "billing":
                raise DatabaseUnavailableError("Login as 'billing' failed", host_down=False)
            return [("orders", "parcels", "r", 10, None)]

        monkeypatch.setattr(Database, "query", query)
        lines = tools["list_tables"].call({"stand": "dev1", "database": "orders"}).splitlines()
        assert logins == ["billing", "shipping"]
        assert lines == ["dev1 / orders", "orders.parcels | table | ~10 rows"]

    def test_a_host_that_did_not_answer_is_not_tried_again_in_the_call(
        self, tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        logins: list[str] = []

        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            assert self.settings is not None
            logins.append(f"{self.settings.database}.{self.settings.user}")
            raise DatabaseUnavailableError("Connecting to db:5432 timed out.", host_down=True)

        monkeypatch.setattr(Database, "query", query)
        lines = tools["search_schema"].call({"stand": "dev1", "text": "parcel"}).splitlines()
        assert logins == ["archive.billing"]  # orders.billing and orders.shipping share the host
        assert lines == [
            "dev1 / archive",
            "  Connecting to db:5432 timed out.",
            "dev1 / orders",
            "  Connecting to db:5432 timed out.",
        ]

    def test_list_schemas_shows_the_databases_of_a_stand(self, tools: dict[str, Tool]) -> None:
        lines = tools["list_schemas"].call({"stand": "Dev1"}).splitlines()
        # a database with one login is listed from its catalog, and here its error stands in for the names
        assert lines[0].startswith("dev1 / archive: Nothing accepts connections at 127.0.0.1:")
        assert lines[1:] == ["dev1 / orders: billing, shipping"]  # a login per schema: the registry, no connection

    def test_list_schemas_reads_the_catalog_for_a_database_with_one_login(
        self, tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        names: list[tuple[str]] = [("hr",), ("shop",)]

        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            assert (self.settings is not None and self.settings.user, sql) == ("billing", ALL_SCHEMAS_SQL)
            return names

        monkeypatch.setattr(Database, "query", query)
        assert tools["list_schemas"].call({"stand": "ift1"}) == "ift1 / orders: hr, shop"
        names = [(f"s{number:03}",) for number in range(101)]
        assert tools["list_schemas"].call({"stand": "ift1"}).endswith("s098, s099 and more, 101 in all")
        names = []
        assert (
            tools["list_schemas"].call({"stand": "ift1"})
            == "ift1 / orders: no schema with tables that billing can read"
        )

    def test_a_database_with_one_login_is_listed_by_what_the_login_reads(
        self, tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        queries: list[tuple[str, dict[str, Any]]] = []

        def query(self: Database, sql: str, **params: Any) -> list[tuple[Any, ...]]:  # noqa: ARG001
            queries.append((sql, params))
            return [("hr", "people", "r", 3, None)]

        monkeypatch.setattr(Database, "query", query)
        assert tools["list_tables"].call({"stand": "ift1"}).splitlines() == [
            "ift1 / orders",
            "hr.people | table | ~3 rows",
        ]
        ((sql, params),) = queries
        assert "has_table_privilege" in sql
        assert "schemas" not in params  # no registry schemas to keep to: the login's privileges decide

    def test_one_database_failing_does_not_hide_the_others(self, pool: Pool, tools: dict[str, Tool]) -> None:
        lines = tools["list_tables"].call({"stand": "dev1"}).splitlines()
        assert [line for line in lines if not line.startswith("  ")] == ["dev1 / archive", "dev1 / orders"]
        assert len(lines) == 4
        assert pool.open_count() == 1  # the refused port was tried once, not once per login

    def test_an_unknown_database_lists_the_known_ones(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(
            ToolError, match=r"Stand dev1 has no database 'hr' in the registry\. Databases: archive, orders\."
        ):
            tools["search_schema"].call({"stand": "dev1", "text": "order", "database": "hr"})

    @pytest.mark.parametrize(
        ("tool", "arguments", "message"),
        [
            ("explain_query", {"stand": "dev1", "schema": " ", "query": "SELECT 1"}, "Pass schema: on stand dev1"),
            ("explain_query", {"stand": "dev11", "schema": "billing", "query": "SELECT 1"}, "No stand 'dev11'"),
            ("search_schema", {"stand": "dev1", "text": " "}, "text must be a non-empty string"),
            ("list_schemas", {"stand": " "}, "Pass stand, one of: dev1–dev2, ift1."),
        ],
    )
    def test_wrong_arguments_are_explained(
        self, tools: dict[str, Tool], tool: str, arguments: dict[str, Any], message: str
    ) -> None:
        with pytest.raises(ToolError) as caught:
            tools[tool].call(arguments)
        assert str(caught.value).startswith(message)

    def test_a_table_search_that_cannot_connect_says_so(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError) as caught:
            tools["describe_table"].call({"stand": "dev2", "table": "invoices"})
        assert "No table or view" not in str(caught.value)

    def test_a_schema_in_the_table_name_picks_the_login(self, pool: Pool, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError):
            tools["sample_rows"].call({"stand": "dev1", "table": "shipping.parcels", "schema": ""})
        assert pool.current is not None
        assert pool.current.name == "dev1.orders.shipping"

    def test_a_call_over_several_stands_logs_how_it_ended_on_each(self, pool: Pool, tmp_path: Path) -> None:
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), query_log=QueryLog(str(log), pool)))
        tools["search_schema"].call({"stands": "dev*", "text": "parcel"})
        entry = json.loads(log.read_text(encoding="utf-8"))
        assert entry["stands"] == {"dev1": "unavailable", "dev2": "unavailable"}
        assert "stand" not in entry  # the stands' outcomes replace the one login's name

    def test_the_query_log_names_the_stand_and_schema_of_each_call(self, pool: Pool, tmp_path: Path) -> None:
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), query_log=QueryLog(str(log), pool)))
        for stand in ("dev1", "dev11"):
            with pytest.raises(ToolError):
                tools["explain_query"].call({"stand": stand, "schema": "shipping", "query": "SELECT 1"})
        first, second = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
        assert (first["stand"], first["schema"], first["role"], first["database"]) == (
            "dev1",
            "shipping",
            "shipping",
            "orders",
        )
        assert first["outcome"] == "unavailable"
        assert ("stand" in second, second["role"]) == (False, None)  # not the previous call's login


def test_the_stand_argument_names_the_stands_of_the_registry(registry: Registry, tmp_path: Path) -> None:
    """A model that knows the stands looks on each, not only on the one an example names."""
    tools = by_name(build_stand_tools(Pool(registry, {}), str(ROOT), profile="analyst"))
    assert tools["run_select"].describe()["inputSchema"]["properties"]["stand"]["description"] == (
        "One of the stands: dev1–dev2, ift1."
    )
    names = [f"box{letter}" for letter in "abcdefghijklmnopqrst"]  # no numbers to fold into a range
    many = loaded(STANDS_ON, [write(tmp_path / "many.conf", "".join(f"[{name}.db.s]\nhost=h\n\n" for name in names))])
    listing = by_name(build_stand_tools(Pool(many, {}), str(ROOT)))["list_tables"]
    assert listing.describe()["inputSchema"]["properties"]["stand"]["description"] == (
        f"One of the stands: {', '.join(names[:12])} and more, 20 in all: status lists them."
    )


def test_an_answer_without_rows_names_the_other_stands_that_have_the_schema(registry: Registry) -> None:
    pool = Pool(registry, {})
    empty, found = ["id", "(0 rows)"], ["id", "1", "(1 row)"]
    billing = registry.target("dev2", "billing")
    assert stand_tools._elsewhere(pool, billing, empty) == [
        "Schema billing is on dev1, ift1 as well; pass stands to ask up to 100 stands in one call."
    ]
    assert stand_tools._elsewhere(pool, billing, found) == []
    assert stand_tools._elsewhere(pool, registry.target("dev1", "shipping"), empty) == []  # on dev1 only


@pytest.mark.parametrize("tool", ["run_select", "explain_query"])
def test_a_left_out_schema_is_answered_with_the_schemas_of_the_stand(pool: Pool, tool: str) -> None:
    """A model sends schema: ""; the answer names what to pass, not only that something is missing."""
    tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
    with pytest.raises(ToolError) as caught:
        tools[tool].call({"stand": "dev1", "schema": "", "query": "SELECT 1"})
    assert str(caught.value) == (
        "Pass schema: on stand dev1 data is read in the schema you name, with its login. "
        "Its schemas: billing, shipping; any schema of archive, passed with database."
    )
    with pytest.raises(ToolError, match=r"^No stand 'dev11' in the registry\. Similar: dev1, dev2\.$"):
        tools[tool].call({"stand": "dev11", "query": "SELECT 1"})
    with pytest.raises(ToolError, match=r"^Missing argument\(s\): schema\.$"):  # no stand whose schemas to name
        tools["run_select"].call({"stands": "dev*", "query": "SELECT 1"})


def test_an_unknown_kind_is_shown_as_the_catalog_spells_it() -> None:
    """A kind the catalog of a newer server spells and this one does not know is no internal error."""
    assert compare._relation_line("orders", compare.Relation(kind="X")) == "orders | X"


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


@pytest.fixture
def silent_port() -> Iterator[str]:
    """A port that accepts TCP connections and never answers: a host behind a dropped VPN."""
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(8)  # room for the stands of one call to wait on it together
        yield str(server.getsockname()[1])


class TestParallelStands:
    """A call over several stands asks them all at once: it takes as long as the slowest stand, not the sum."""

    @pytest.fixture
    def pool(self, tmp_path: Path, unreachable_env: dict[str, str], silent_port: str) -> Pool:
        text = "".join(
            f"[{name}]\nhost=127.0.0.1\nport={silent_port}\nconnect_timeout=1\n\n"
            for name in ("dev1.orders.billing", "dev2.orders.billing", "ift1.orders.billing")
        )
        return Pool(loaded(STANDS_ON, [write(tmp_path / "stands.conf", text)]), unreachable_env, limit=1)

    @pytest.fixture
    def tools(self, pool: Pool) -> dict[str, Tool]:
        return by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))

    def test_three_silent_stands_cost_one_timeout_not_three(self, pool: Pool, tools: dict[str, Tool]) -> None:
        started = time.monotonic()
        lines = tools["run_select"].call({"stands": "*", "schema": "billing", "query": "SELECT 1"}).splitlines()
        assert time.monotonic() - started < 2.5  # one second of connect timeout each, at the same time
        assert lines[::2] == [
            "dev1 / orders / billing",
            "dev2 / orders / billing",
            "ift1 / orders / billing",
        ]  # in the order of the registry, however the stands finished
        assert all(line.startswith("  ") for line in lines[1::2])  # what stopped each, under its label
        assert pool.outcomes == {"dev1": "unavailable", "dev2": "unavailable", "ift1": "unavailable"}
        assert pool.open_count() == 1  # the call opened three, the surplus is closed once it is over

    def test_stands_that_have_not_answered_in_time_are_named(
        self, monkeypatch: pytest.MonkeyPatch, pool: Pool, tools: dict[str, Tool]
    ) -> None:
        monkeypatch.setattr(stand_tools, "CALL_TIME_BUDGET_S", 0.5)  # the hosts keep silent for the second after
        arguments = {"stands": "*", "schema": "billing", "query": "SELECT 1"}
        assert tools["run_select"].call(arguments).splitlines() == [
            "dev1–dev2, ift1: no answer within the 0.5 seconds of the call; ask about them in another call."
        ]
        skipped = {"dev1": "skipped", "dev2": "skipped", "ift1": "skipped"}
        assert pool.outcomes == skipped
        pool.trim()
        assert pool.open_count() == 3  # their threads are still waiting on the host: nothing is closed under them
        deadline = time.monotonic() + 5
        while pool.open_count() > 1 and time.monotonic() < deadline:
            time.sleep(0.1)
            pool.trim()
        assert pool.open_count() == 1  # once the threads gave up, the next call's trim closed the surplus
        assert pool.outcomes == skipped  # what the threads met after the call had answered is noted nowhere

    def test_a_failing_thread_is_the_line_of_its_stand(self, pool: Pool) -> None:
        def run(stand: str) -> list[str]:
            if stand == "dev2":
                raise RuntimeError("a bug in the worker")
            return [stand, "  fine"]

        assert stand_tools._each_stand(pool, ["dev1", "dev2", "ift1"], run) == [
            "dev1",
            "  fine",
            "dev2",
            "  a bug in the worker",
            "ift1",
            "  fine",
        ]
        assert pool.outcomes == {"dev2": "error"}

    def test_the_stands_that_did_not_answer_survive_the_cut(self) -> None:
        """Their line comes last and the budget keeps the start: silent stands used to read as empty ones."""
        late = stand_tools._not_in_time(["dev1", "dev2", "ift1"])
        answered = ["dev4 / orders / billing", *(f"  order_id={number}" for number in range(2000))]
        fitted = fit_to_budget([*answered, *late], DEFAULT_BUDGET)
        assert len("\n".join(fitted)) <= DEFAULT_BUDGET
        assert fitted[-1].startswith("…")  # something was cut
        assert fitted[-2:-1] == late

    @pytest.mark.usefixtures("russian")
    def test_the_threads_speak_the_language_of_the_call(self, pool: Pool, tools: dict[str, Tool]) -> None:
        """A thread of its own starts in English, so a Russian server answered stand by stand in English."""
        no_rows = i18n.plural("rows.count", 0)
        answers, late = stand_tools._ask_stands(
            pool, ["dev1", "dev2"], lambda _stand: [i18n.current(), i18n.plural("rows.count", 0)]
        )
        assert late == []
        assert answers == {"dev1": ["ru", no_rows], "dev2": ["ru", no_rows]}  # what _folded compares with
        lines = tools["run_select"].call({"stands": "*", "schema": "billing", "query": "SELECT 1"}).splitlines()
        assert lines[::2] == ["dev1 / orders / billing", "dev2 / orders / billing", "ift1 / orders / billing"]
        assert all(re.search("[а-я]", line) for line in lines[1::2]), lines  # what stopped each stand, in Russian


@dataclass
class Sessions:
    """The sessions the server opens in a test, and every message they are sent, with the thread that sent it."""

    going: threading.Event  # lets the slow statements end
    opened: int = 0
    sent: list[tuple[str, str]] = field(default_factory=list)  # the thread's name and the message's first word

    def open(self, **_kwargs: object) -> Session:
        self.opened += 1
        return Session(self)


class Session:
    """What db.py asks of a pg8000 connection, on a table whose name says how to behave.

    A statement on "slow" waits until the test lets it go, as one still running when its call answers;
    one on "bad" then fails as a guessed column does. The others return 42.
    """

    def __init__(self, sessions: Sessions) -> None:
        self._sessions = sessions
        self._usock = SimpleNamespace(settimeout=lambda _seconds: None)
        self._rows: list[list[int]] = []

    def _send(self, sql: str) -> None:
        self._sessions.sent.append((threading.current_thread().name, sql.split(maxsplit=1)[0]))

    def run(self, sql: str, **_params: object) -> list[object]:
        self._send(sql)
        return []

    def execute_simple(self, sql: str) -> SimpleNamespace:
        self._send(sql)
        rows = self._rows
        if sql.startswith("FETCH"):  # as a cursor: each fetch takes what it asked for of what is left, then nothing
            asked = int(sql.split()[2])
            rows, self._rows = self._rows[:asked], self._rows[asked:]
        return SimpleNamespace(columns=[{"name": "n"}], rows=rows)

    def execute_unnamed(self, sql: str) -> SimpleNamespace:
        self._send(sql)
        if "slow" in sql:
            self._sessions.going.wait(10)
        if "bad" in sql:
            raise pg8000.exceptions.DatabaseError({"C": "42703", "M": 'column "x" does not exist'})
        self._rows = [[1], [2], [3]] if "slow" in sql else [[42]]
        return SimpleNamespace(columns=[{"name": "n"}], rows=self._rows)

    def close(self) -> None:
        pass


def early(timeout: float) -> float:
    """A timed wait as Windows may end it: on a tick of a timer that steps by 15.6 ms, while time.monotonic() has
    not yet reached the end of the wait. Here a wait longer than 50 ms ends 50 ms early."""
    return timeout - 0.05 if timeout > 0.05 else timeout


class EarlyLock:
    """The lock of a session, whose waits end early."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def acquire(self, *, timeout: float) -> bool:
        return self._lock.acquire(timeout=early(timeout))

    def release(self) -> None:
        self._lock.release()


class EarlyThread(threading.Thread):
    """The thread of a stand, whose join() ends early."""

    def join(self, timeout: float | None = None) -> None:
        super().join(None if timeout is None else early(timeout))


class TestLateStand:
    """A stand still at work when its call answers: its thread finishes the statement on the stand's session,
    the next call waits for that, and nothing the thread does afterwards reaches the next call."""

    LATE = "pg-explorer-mcp dev1"  # the name of the stand's thread

    @pytest.fixture(autouse=True, params=["precise", "early"])
    def timers(self, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
        """Every case runs with waits that end early too, as on Windows. There a thread's wait for the busy session
        ended before the end of its call, and the stand answered the call that the session was busy; and the call's
        wait for its threads ended early, so that a late thread went on to start a statement for the answered call."""
        if request.param == "early":
            monkeypatch.setattr(db, "threading", SimpleNamespace(Lock=EarlyLock))
            monkeypatch.setattr(stand_tools, "threading", SimpleNamespace(Lock=threading.Lock, Thread=EarlyThread))

    @pytest.fixture
    def sessions(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[Sessions]:
        opened = Sessions(threading.Event())
        monkeypatch.setattr("pg8000.native.Connection", opened.open)
        yield opened
        opened.going.set()  # whatever a test left waiting ends with it
        for thread in self.stand_threads():
            thread.join(5)

    def stand_threads(self) -> set[threading.Thread]:
        return {thread for thread in threading.enumerate() if thread.name == self.LATE}

    @pytest.fixture
    def pool(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Pool:
        monkeypatch.setattr(stand_tools, "CALL_TIME_BUDGET_S", 0.2)
        stands = write(tmp_path / "stands.conf", "[dev1.orders.billing]\nhost=db.example.com\nconnect_timeout=1\n")
        env = {"PGPASSFILE": str(tmp_path / "absent"), "PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS": "100"}
        return Pool(loaded(STANDS_ON, [stands]), env)

    def late_call(self, tools: dict[str, Tool], query: str) -> None:
        """A call over several stands that answers without dev1, still running the query."""
        lines = tools["run_select"].call({"stands": "dev1", "schema": "billing", "query": query}).splitlines()
        assert lines == ["dev1: no answer within the 0.2 seconds of the call; ask about them in another call."]

    def test_the_next_call_waits_for_the_late_statement_and_logs_only_itself(
        self, pool: Pool, sessions: Sessions, tmp_path: Path
    ) -> None:
        """The agent asks about a late stand right away, as the answer says. The call used to share the session
        with the late thread, whose ROLLBACK ended its transaction (25P01), and the late rows and outcome went into
        its query log line."""
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst", query_log=QueryLog(str(log), pool)))
        self.late_call(tools, "SELECT n FROM slow")
        threading.Timer(0.3, sessions.going.set).start()  # the late statement ends while the next call waits
        answer = tools["run_select"].call({"stand": "dev1", "schema": "billing", "query": "SELECT 42"})
        assert answer.splitlines()[:3] == ["dev1 / orders / billing", "n", "42"]
        call = threading.current_thread().name
        assert [message for message in sessions.sent if message[1] != "SET"] == [
            (self.LATE, "BEGIN"),
            (self.LATE, "DECLARE"),
            (self.LATE, "FETCH"),
            (self.LATE, "FETCH"),
            (self.LATE, "ROLLBACK"),
            (call, "BEGIN"),
            (call, "DECLARE"),
            (call, "FETCH"),
            (call, "FETCH"),
            (call, "ROLLBACK"),
        ]
        assert sessions.opened == 1
        first, second = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
        assert first["stands"] == {"dev1": "skipped"}
        assert (second["stand"], second["rows"], "stands" in second) == ("dev1", 1, False)

    def test_a_session_busy_for_longer_than_a_statement_may_run_is_named(
        self, monkeypatch: pytest.MonkeyPatch, pool: Pool, sessions: Sessions
    ) -> None:
        monkeypatch.setattr(db, "STATEMENT_GRACE_S", 0)  # the wait is then the section's connect timeout, a second
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        self.late_call(tools, "SELECT n FROM slow")
        started = time.monotonic()
        with pytest.raises(ToolError, match="still running a statement of an earlier call that ran out of time"):
            tools["run_select"].call({"stand": "dev1", "schema": "billing", "query": "SELECT 42"})
        assert 0.9 < time.monotonic() - started < 3
        assert not sessions.going.is_set()  # the late statement was still running

    def test_a_thread_whose_call_has_answered_starts_nothing_more(self, pool: Pool, sessions: Sessions) -> None:
        """The late statement fails on a guessed column: the columns of the table, a courtesy, are not asked for."""
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        self.late_call(tools, "SELECT x FROM slow_bad")
        (late,) = self.stand_threads()
        sessions.going.set()
        late.join(5)
        assert [word for thread, word in sessions.sent if thread == self.LATE and word != "SET"] == [
            "BEGIN",
            "DECLARE",
            "ROLLBACK",
        ]
        assert pool.outcomes == {"dev1": "skipped"}  # not the error the thread met afterwards

    def test_a_thread_that_waits_for_the_session_gives_up_when_its_call_answers(
        self, pool: Pool, sessions: Sessions
    ) -> None:
        """The stand is asked over several stands again while its session is busy: that call's thread waits no
        longer than the call, then runs nothing, so stale statements do not queue up on a slow stand."""
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))
        self.late_call(tools, "SELECT n FROM slow")
        (first,) = self.stand_threads()
        self.late_call(tools, "SELECT 42")
        for thread in self.stand_threads() - {first}:
            thread.join(1)
            assert not thread.is_alive()  # its wait for the session ended with its call, not seconds later
        sessions.going.set()
        first.join(5)
        # A reading is two fetches: one row, then as many as the data left allows (db._fetch)
        assert [word for _thread, word in sessions.sent if word != "SET"] == [
            "BEGIN",
            "DECLARE",
            "FETCH",
            "FETCH",
            "ROLLBACK",
        ]

    def test_two_threads_that_find_no_session_open_one(
        self, monkeypatch: pytest.MonkeyPatch, sessions: Sessions
    ) -> None:
        """The session opens in the turn too: two threads that found none used to open one each, and lose one."""

        def slowly(**kwargs: object) -> Session:
            time.sleep(0.2)  # long enough for the other thread to find no session either
            return sessions.open(**kwargs)

        monkeypatch.setattr("pg8000.native.Connection", slowly)
        database = Database({"PGUSER": "app", "PGPASSFILE": os.devnull})
        threads = [threading.Thread(target=database.query, args=("SELECT 1",)) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sessions.opened == 1


class TestSilentHost:
    """One timeout per call, not one per login and database, and the short connect timeout applies."""

    @pytest.fixture
    def pool(self, tmp_path: Path, unreachable_env: dict[str, str], silent_port: str) -> Pool:
        text = "".join(
            f"[{name}]\nhost=127.0.0.1\nport={silent_port}\nconnect_timeout=1\n\n"
            for name in ("dev1.orders.billing", "dev1.orders.shipping", "dev1.archive.billing")
        )
        return Pool(loaded(STANDS_ON, [write(tmp_path / "stands.conf", text)]), unreachable_env)

    @pytest.fixture
    def tools(self, pool: Pool) -> dict[str, Tool]:
        return by_name(build_stand_tools(pool, str(ROOT)))

    def test_the_whole_stand_costs_one_timeout(self, pool: Pool, tools: dict[str, Tool]) -> None:
        started = time.monotonic()
        lines = tools["list_tables"].call({"stand": "dev1"}).splitlines()
        assert time.monotonic() - started < 5  # one second of connect timeout, not ten of the query one
        assert pool.open_count() == 1
        assert [line.split(" timed out")[0] for line in lines] == [
            "dev1 / archive",
            f"  Connecting to 127.0.0.1:{pool.registry.targets[0].options['port']}",
            "dev1 / orders",
            f"  Connecting to 127.0.0.1:{pool.registry.targets[0].options['port']}",
        ]

    def test_status_stops_at_the_first_silent_login(self, tools: dict[str, Tool]) -> None:
        lines = tools["status"].call({"stand": "dev1"}).splitlines()
        assert len([line for line in lines if line.startswith("checked with")]) == 1
        assert "timed out" in lines[-1]

    def test_finding_a_table_gives_up_after_one_timeout(self, pool: Pool, tools: dict[str, Tool]) -> None:
        started = time.monotonic()
        with pytest.raises(ToolError, match="timed out"):
            tools["describe_table"].call({"stand": "dev1", "table": "parcels"})
        assert time.monotonic() - started < 5
        assert pool.open_count() == 1


class TestManyStands:
    """stands: the same request on several stands at once, each answering under its own label."""

    @pytest.fixture
    def pool(self, tmp_path: Path, unreachable_env: dict[str, str]) -> Pool:
        own = write(tmp_path / "stands.conf", sections(host="127.0.0.1", port=unreachable_env["PGPORT"]))
        return Pool(loaded(STANDS_ON, [own]), unreachable_env)

    @pytest.fixture
    def tools(self, pool: Pool) -> dict[str, Tool]:
        return by_name(build_stand_tools(pool, str(ROOT), profile="analyst"))

    @pytest.mark.parametrize(
        ("raw", "stands"),
        [
            ("dev1,dev2", ["dev1", "dev2"]),
            (" DEV2 , dev1 ,", ["dev1", "dev2"]),
            ("dev*", ["dev1", "dev2"]),
            ("*", ["dev1", "dev2", "ift1"]),
            ("ift1,dev?,dev1", ["dev1", "dev2", "ift1"]),
            (["ift1", "Dev1"], ["dev1", "ift1"]),
        ],
    )
    def test_names_and_patterns_mean_stands_in_the_registry_order(
        self, registry: Registry, raw: Any, stands: list[str]
    ) -> None:
        assert registry.matching(raw) == stands

    @pytest.mark.parametrize(
        ("raw", "message"),
        [
            (None, 'stands must be stand names separated by commas or a pattern, e.g. "dev1,dev2" or "dev*". Stands'),
            (" , ", "stands must be stand names separated by commas or a pattern"),
            (7, "stands must be stand names separated by commas or a pattern"),
            ("prod*", "No stand matches 'prod*'. Stands: dev1–dev2, ift1."),
            ("dev1,dev11", "No stand 'dev11' in the registry. Similar: dev1, dev2."),
        ],
    )
    def test_wrong_stands_are_explained(self, registry: Registry, raw: Any, message: str) -> None:
        with pytest.raises(StandError) as caught:
            registry.matching(raw)
        assert str(caught.value).startswith(message)

    def test_at_most_a_hundred_stands_fit_in_one_call(self) -> None:
        registry = Registry([Target(f"dev{n}", "orders", "billing", {"host": "db"}, "x") for n in range(1, 102)])
        hundred = ",".join(f"dev{n}" for n in range(1, 101))
        assert registry.matching(hundred) == [f"dev{n}" for n in range(1, 101)]
        with pytest.raises(StandError) as caught:
            registry.matching("dev*")
        assert str(caught.value) == (
            "'dev*' means 101 stands (dev1–dev101), and one call covers at most 100. "
            "Narrow the pattern or name up to 100 stands separated by commas."
        )

    @pytest.mark.parametrize(
        ("limit", "stands", "share"), [(200, 1, 200), (200, 3, 66), (200, 10, 20), (100, 7, 14), (100, 10, 10)]
    )
    def test_the_rows_are_shared_among_the_stands_with_a_floor(self, limit: int, stands: int, share: int) -> None:
        assert stand_tools._share(limit, stands) == share

    def test_stand_or_stands_not_both_and_not_neither(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match=r"Pass either stand or stands, not both\."):
            tools["run_select"].call({"stand": "dev1", "stands": "dev*", "schema": "shipping", "query": "SELECT 1"})
        with pytest.raises(ToolError) as caught:
            tools["search_schema"].call({"text": "order"})
        assert str(caught.value) == (
            'Pass stand, one of: dev1–dev2, ift1; or stands for several at once, e.g. "dev1,dev2" or "dev*".'
        )

    def test_each_stand_answers_under_its_label_and_a_failure_is_one_line(
        self, pool: Pool, tools: dict[str, Tool]
    ) -> None:
        lines = tools["run_select"].call({"stands": "dev*", "schema": "billing", "query": "SELECT 1"}).splitlines()
        assert lines[:3] == [
            "dev1",
            "  Schema 'billing' exists in several databases of dev1: archive, orders. Pass database to pick one.",
            "dev2 / orders / billing",
        ]
        assert lines[3].startswith("  ")
        assert len(lines) == 4
        assert pool.outcomes == {"dev1": "error", "dev2": "unavailable"}
        assert pool.current is None

    def test_a_schema_no_stand_has_fails_as_one_stand_would(self, tools: dict[str, Tool]) -> None:
        with pytest.raises(ToolError, match="Stand dev1 has no schema 'hr' that the server has a login for"):
            tools["run_select"].call({"stands": "dev1,dev2", "schema": "hr", "query": "SELECT 1"})
        # ift1 is read as a whole through its one login, so hr is read there, whatever the registry knows
        lines = tools["run_select"].call({"stands": "dev2,ift1", "schema": "hr", "query": "SELECT 1"}).splitlines()
        assert lines[:3] == [
            "dev2",
            "  Stand dev2 has no schema 'hr' that the server has a login for. Its schemas: billing, returns.",
            "ift1 / orders / hr",
        ]
        assert len(lines) == 4

    def test_a_refused_statement_asks_no_stand(self, pool: Pool, tools: dict[str, Tool]) -> None:
        arguments = {"stands": "dev*", "schema": "billing", "database": "orders", "query": "DELETE FROM invoices"}
        with pytest.raises(ToolError, match="DELETE is not allowed"):
            tools["run_select"].call(arguments)
        assert (pool.open_count(), pool.outcomes) == (0, {})

    @pytest.mark.parametrize(
        ("tool", "arguments"),
        [("run_select", {"schema": "billing", "query": "SELECT 1"}), ("search_schema", {"text": "order"})],
    )
    def test_an_unknown_stand_says_how_to_look_on_every_stand(
        self, tools: dict[str, Tool], tool: str, arguments: dict[str, str]
    ) -> None:
        """Told only that there is no stand 'pg', a model asked the user which stand to take."""
        with pytest.raises(ToolError) as caught:
            tools[tool].call({"stand": "pg", **arguments})
        assert str(caught.value) == (
            "No stand 'pg' in the registry. Stands: dev1–dev2, ift1. "
            'To look on every stand, call again with stands: "*" in place of stand.'
        )
        with pytest.raises(ToolError, match=r"^No stand 'pg' in the registry\. Stands: dev1–dev2, ift1\.$"):
            tools["list_tables"].call({"stand": "pg"})  # it takes one stand only

    def test_more_stands_than_one_call_asks_are_named_as_a_list_or_a_pattern(self, tmp_path: Path) -> None:
        names = [f"dev{number}" for number in range(1, 102)]
        many = loaded(
            STANDS_ON, [write(tmp_path / "many.conf", "".join(f"[{name}.db.s]\nhost=h\n\n" for name in names))]
        )
        tools = by_name(build_stand_tools(Pool(many, {}), str(ROOT), profile="analyst"))
        with pytest.raises(
            ToolError, match=r"pass stands in place of stand: a list or a pattern, at most 100 stands\.$"
        ):
            tools["run_select"].call({"stand": "pg", "schema": "s", "query": "SELECT 1"})

    @pytest.mark.parametrize("one", ["dev*", "dev2,dev1"])
    def test_a_pattern_or_a_list_in_stand_goes_as_stands(self, tools: dict[str, Tool], one: str) -> None:
        """Asked which stand has something, a model sends stand: "*"; no stand is named so."""
        for name, arguments in (
            ("run_select", {"schema": "billing", "database": "orders", "query": "SELECT 1"}),
            ("search_schema", {"text": "order"}),
        ):
            assert tools[name].call({"stand": one, **arguments}) == tools[name].call({"stands": one, **arguments})
        with pytest.raises(ToolError, match=r"^No stand '\*' in the registry\. Stands: dev1–dev2, ift1\.$"):
            tools["list_tables"].call({"stand": "*"})  # one stand or none: no stands to take it as

    def test_search_without_schema_goes_database_by_database_on_each_stand(
        self, pool: Pool, tools: dict[str, Tool]
    ) -> None:
        lines = tools["search_schema"].call({"stands": "dev2,dev1", "text": "order"}).splitlines()
        assert [line for line in lines if not line.startswith("  ")] == [
            "dev1 / archive",
            "dev1 / orders",
            "dev2 / orders",
        ]
        assert len(lines) == 6
        assert pool.outcomes == {"dev1": "unavailable", "dev2": "unavailable"}

    def test_search_in_a_schema_uses_the_login_of_each_stand(self, pool: Pool, tools: dict[str, Tool]) -> None:
        arguments = {"stands": "ift1,dev2,dev1", "text": "order", "schema": "shipping"}
        lines = tools["search_schema"].call(arguments).splitlines()
        assert (lines[0], lines[2], lines[4]) == ("dev1 / orders / shipping", "dev2", "ift1 / orders / shipping")
        assert lines[3].startswith("  Stand dev2 has no schema 'shipping' that the server has a login for.")
        assert len(lines) == 6
        assert pool.outcomes == {"dev1": "unavailable", "dev2": "error", "ift1": "unavailable"}

    def test_an_unknown_database_on_one_stand_is_a_line_there(self, pool: Pool, tools: dict[str, Tool]) -> None:
        arguments = {"stands": "dev1,dev2", "text": "order", "database": "archive"}
        lines = tools["search_schema"].call(arguments).splitlines()
        assert lines[0] == "dev1 / archive"
        assert lines[2:] == ["dev2", "  Stand dev2 has no database 'archive' in the registry. Databases: orders."]
        assert pool.outcomes == {"dev1": "unavailable", "dev2": "error"}

    def test_the_query_log_has_one_line_with_the_outcome_of_each_stand(self, pool: Pool, tmp_path: Path) -> None:
        log = tmp_path / "queries.jsonl"
        tools = by_name(build_stand_tools(pool, str(ROOT), profile="analyst", query_log=QueryLog(str(log), pool)))
        tools["run_select"].call({"stands": "dev*", "schema": "billing", "database": "orders", "query": "SELECT 1"})
        with pytest.raises(ToolError):
            tools["run_select"].call({"stand": "dev1", "schema": "billing", "database": "orders", "query": "SELECT 1"})
        many, one = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
        assert (many["outcome"], many["stands"]) == ("ok", {"dev1": "unavailable", "dev2": "unavailable"})
        assert (many["role"], many["database"], "stand" in many, "schema" in many) == (None, None, False, False)
        assert (one["stand"], one["schema"], "stands" in one) == ("dev1", "billing", False)


def serve(env: dict[str, str], *requests: dict[str, Any]) -> list[dict[str, Any]]:
    stdin = io.BytesIO(b"".join(json.dumps(request).encode() + b"\n" for request in requests))
    stdout = io.BytesIO()
    assert entry.main(stdin, stdout, env=env) == 0
    return [json.loads(line) for line in stdout.getvalue().splitlines()]


class TestEntry:
    """main(): stands only when PG_EXPLORER_MCP_STANDS asks and the registry has some, the PG* settings otherwise."""

    INITIALIZE = rpc(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
    TOOLS = rpc(2, "tools/list")
    STATUS = rpc(3, "tools/call", {"name": "status", "arguments": {}})

    @pytest.fixture
    def env(self, tmp_path: Path, unreachable_env: dict[str, str]) -> dict[str, str]:
        own = write(tmp_path / "stands.conf", sections(host="127.0.0.1", port=unreachable_env["PGPORT"]))
        return dict(
            unreachable_env,
            PG_EXPLORER_MCP_STANDS="*",
            PG_EXPLORER_MCP_STANDS_FILE=str(own),
            PGSERVICEFILE=str(tmp_path / "absent"),
        )

    def answers(self, env: dict[str, str]) -> tuple[str, list[str], str]:
        initialize, tools, status = serve(env, self.INITIALIZE, self.TOOLS, self.STATUS)
        names = [tool["name"] for tool in tools["result"]["tools"]]
        return initialize["result"]["instructions"], names, status["result"]["content"][0]["text"]

    def test_one_entry_serves_every_stand(self, env: dict[str, str]) -> None:
        instructions, names, status = self.answers(env)
        assert "This server reaches many stands." in instructions
        assert names == [name for name in STAND_PROFILES["explore"] if name != "run_saved_query"]  # no queries saved
        assert "stands: 3 (dev1–dev2, ift1), connections in the registry: 6" in status

    def test_without_pg_mcp_stands_the_entry_works_as_before(self, env: dict[str, str]) -> None:
        del env["PG_EXPLORER_MCP_STANDS"]
        instructions, names, status = self.answers(env)
        assert "many stands" not in instructions
        assert names == [name for name in PROFILES["explore"] if name != "run_saved_query"]  # no queries saved
        assert "database: unavailable" in status

    def test_no_stands_found_falls_back_to_the_pg_settings(self, env: dict[str, str], tmp_path: Path) -> None:
        write(tmp_path / "stands.conf", "")
        _, names, status = self.answers(env)
        assert names == [name for name in PROFILES["explore"] if name != "run_saved_query"]  # no queries saved
        assert "warning: PG_EXPLORER_MCP_STANDS is set, but no stands were found in" in status
        assert "database: unavailable" in status

    def test_registry_problems_past_ten_are_counted(self, env: dict[str, str], tmp_path: Path) -> None:
        write(tmp_path / "stands.conf", "".join(f"[dev{number}.orders.billing]\nport=1\n" for number in range(12)))
        status = self.answers(env)[2].splitlines()
        assert len([line for line in status if line.startswith("warning: stand connection")]) == 10
        assert "warning: ... and 3 more problems in the stands registry" in status

    @pytest.mark.parametrize(("raw", "connections"), [("3", 3), ("none", 8), ("0", 8)])
    def test_pg_mcp_max_connections_limits_open_connections(
        self, env: dict[str, str], raw: str, connections: int
    ) -> None:
        status = self.answers(dict(env, PG_EXPLORER_MCP_MAX_CONNECTIONS=raw))[2]
        assert f"at most {connections} connections stay open" in status


# Every request to the model carries tools/list, and local models run with small contexts.
# db_health adds one catalog tool, including stand/database/schema selectors.
SIZE_LIMITS = {("en", "single"): 5100, ("ru", "single"): 5500, ("en", "stands"): 8400, ("ru", "stands"): 8700}


@pytest.mark.parametrize(("language", "mode"), list(SIZE_LIMITS))
def test_tool_descriptions_stay_small(language: str, mode: str, tmp_path: Path) -> None:
    with i18n.speaking(language):
        if mode == "single":
            tools = build_tools(Database({"PGUSER": "x"}), str(ROOT), profile="analyst")
        else:
            registry = loaded(STANDS_ON, [write(tmp_path / "stands.conf", sections())])
            tools = build_stand_tools(Pool(registry, {}), str(ROOT), profile="analyst")
    size = len(json.dumps([tool.describe() for tool in tools], ensure_ascii=False))
    assert size <= SIZE_LIMITS[language, mode], f"tools/list in {language}, {mode}: {size} chars"


@pytest.mark.parametrize(("language", "mode"), list(SIZE_LIMITS))
def test_no_description_offers_public_as_an_example(language: str, mode: str, tmp_path: Path) -> None:
    """A model copies an example into the argument: list_tables {"schema": "public"} where no public is."""
    with i18n.speaking(language):
        if mode == "single":
            tools = build_tools(Database({"PGUSER": "x"}), str(ROOT), profile="analyst")
        else:
            registry = loaded(STANDS_ON, [write(tmp_path / "stands.conf", sections())])
            tools = build_stand_tools(Pool(registry, {}), str(ROOT), profile="analyst")
        assert "public" not in json.dumps([tool.describe() for tool in tools], ensure_ascii=False)


class TestReload:
    """The registry is re-read when its files change, so an import shows up without a restart."""

    @pytest.fixture
    def stands_file(self, tmp_path: Path) -> Path:
        return write(tmp_path / "stands.conf", "[dev1.orders.billing]\nhost=127.0.0.1\nport=1\n")

    @pytest.fixture
    def tools(self, stands_file: Path, unreachable_env: dict[str, str]) -> dict[str, Tool]:
        return by_name(build_stand_tools(Pool(loaded(STANDS_ON, [stands_file]), unreachable_env), str(ROOT)))

    def test_a_new_stand_in_the_file_is_seen_by_the_next_call(self, stands_file: Path, tools: dict[str, Tool]) -> None:
        assert "stands: 1 (dev1)" in tools["status"].call({})
        write(
            stands_file,
            "[dev1.orders.billing]\nhost=127.0.0.1\nport=1\n\n[dev2.orders.billing]\nhost=127.0.0.1\nport=1\n",
        )
        os.utime(stands_file, (time.time() + 5, time.time() + 5))  # a change within the same tick still counts
        assert "stands: 2 (dev1–dev2)" in tools["status"].call({})

    def test_a_change_that_leaves_no_stands_keeps_the_old_ones(self, stands_file: Path, tools: dict[str, Tool]) -> None:
        tools["status"].call({})
        write(stands_file, "[dev1.orders.billing]\nport=1\n")
        os.utime(stands_file, (time.time() + 5, time.time() + 5))
        lines = tools["status"].call({}).splitlines()
        assert "stands: 1 (dev1), connections in the registry: 1" in lines
        assert any(
            "warning: the stands registry changed" in line and "keeping the stands read before" in line
            for line in lines
        )
        assert any("has no host, skipped" in line for line in lines)


@pytest.mark.skipif(sys.platform == "win32", reason="no mode bits on Windows")
def test_a_registry_with_a_password_is_a_warning(tmp_path: Path) -> None:
    own = write(tmp_path / "stands.conf", "[dev1.orders.billing]\nhost=db\npassword=secret\n")
    own.chmod(0o644)
    registry = loaded(STANDS_ON, [own])
    assert registry.warnings == [f"{own} holds a password, and other users can read it: chmod 600 {own}"]
    own.chmod(0o600)
    # Clear text is warned about whoever can read it (ADR 0012): the password belongs in the store.
    assert loaded(STANDS_ON, [own]).warnings == [
        f"{own} holds a password in clear text: move it into the password store with "
        "python3 install.py password and drop the line"
    ]
    plain = write(tmp_path / "plain.conf", "[dev1.orders.billing]\nhost=db\n")
    plain.chmod(0o644)
    assert loaded(STANDS_ON, [plain]).warnings == []  # no password, nothing to protect


def test_a_stand_names_its_schemas_when_the_schema_is_missing_or_unknown(registry: Registry) -> None:
    with pytest.raises(
        StandError, match=r"Pass schema: .* Its schemas: billing, shipping; any schema of archive, passed"
    ):
        registry.target("dev1", " ")
    with pytest.raises(StandError, match=r"no schema 'public' .* Its schemas: billing, returns\.$"):
        registry.target("dev2", "public")


def test_a_long_list_of_schemas_is_cut_with_its_count() -> None:
    names = [f"s{number:02}" for number in range(20)]
    assert listed(names[:3]) == "s00, s01, s02"
    assert listed(names) == f"{', '.join(names[:15])} and more, 20 in all: list_schemas shows them"
    assert listed([]) == "none"


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"stand": "dev1", "database": "orders"}, [(None, ["billing", "shipping"])]),
        ({"stand": "dev1", "database": "orders", "schema": "shipping"}, [("shipping", ["billing", "shipping"])]),
        ({"stand": "ift1"}, [(None, None)]),
        ({"stand": "ift1", "schema": "other"}, [("other", None)]),
        ({"stand": "dev1"}, [(None, None), (None, ["billing", "shipping"])]),
    ],
)
def test_health_routes_catalog_scope(
    tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch, arguments: dict[str, str], expected: list[Any]
) -> None:
    calls: list[Any] = []

    def report(database: Database, schema: Any = None, schemas: Any = None) -> list[str]:  # noqa: ARG001
        calls.append((schema, schemas))
        return ["health evidence"]

    monkeypatch.setattr(stand_tools, "db_health", report)
    text = tools["db_health"].call(arguments)
    assert "health evidence" in text
    assert text.startswith(arguments["stand"] + " / ")
    assert calls == expected
    assert db.deadline() is None
