"""Many stands in one entry, without a database: the registry, the pool and the tools' routing (ADR 0006)."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from pg_explorer_mcp import db, i18n, stand_tools, stands
from pg_explorer_mcp.db import (
    Database,
    Settings,
    join_hosts,
    split_hosts,
)
from pg_explorer_mcp.stand_tools import build_stand_tools
from pg_explorer_mcp.stands import (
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
from pg_explorer_mcp.tools import Tool, build_tools
from tests.helpers import NAMES, ROOT, STANDS_ON, by_name, loaded, sections, write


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
            "[dev1.orders.highport]\nhost=db\nport=99999\n"
            "[dev1.orders.billing]\nhost=db\n",
        )
        registry = loaded(STANDS_ON, [own])
        assert [target.name for target in registry.targets] == ["dev1.orders.billing"]
        assert registry.warnings == [
            f"{own}: line 9 is neither [section] nor key=value",
            f"stand connection dev1.orders.nohost in {own} has no host, skipped",
            f"stand connection dev1.orders.badport in {own} has port='5432x', not a number, skipped",
            f"stand connection dev1.orders.slow in {own} has connect_timeout='ten', not a number, skipped",
            f"stand connection dev1.orders.highport in {own}: "
            "PGPORT='99999' is not a port number from 1 to 65535, skipped",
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


class TestFileTargets:
    """One file → its targets, with its warnings: the seam Registry.reread walks the files through."""

    def test_the_patterns_choose_the_targets_and_seen_takes_them(self, tmp_path: Path) -> None:
        own = write(tmp_path / "stands.conf", "[DEV7.orders.billing]\nhost=db\n" + sections())
        seen: set[str] = set()
        warnings: list[str] = []
        targets = stands._file_targets(own, own.read_text(encoding="utf-8"), ["dev2*", "dev7*"], seen, warnings)
        assert [target.name for target in targets] == [
            "dev7.orders.billing",
            "dev2.orders.billing",
            "dev2.orders.returns",
        ]
        assert seen == {"dev7.orders.billing", "dev2.orders.billing", "dev2.orders.returns"}
        assert warnings == []

    def test_what_an_earlier_file_brought_is_left_out_quietly(self, tmp_path: Path) -> None:
        own = write(tmp_path / "stands.conf", sections())
        targets = stands._file_targets(own, own.read_text(encoding="utf-8"), ["*"], {NAMES[0]}, [])
        assert [target.name for target in targets] == list(NAMES[1:])

    def test_its_warnings_come_in_the_order_they_are_met(self, tmp_path: Path) -> None:
        own = write(tmp_path / "stands.conf", "password=secret\nnonsense\n[dev1.orders.nohost]\nport=5432\n")
        warnings: list[str] = []
        assert stands._file_targets(own, own.read_text(encoding="utf-8"), ["*"], set(), warnings) == []
        assert warnings[1:] == [
            f"{own}: line 1 is neither [section] nor key=value",  # password= before any section
            f"{own}: line 2 is neither [section] nor key=value",
            f"stand connection dev1.orders.nohost in {own} has no host, skipped",
        ]
        assert warnings[0].startswith(f"{own} holds a password")  # readable by others or not: chmod 600, or the store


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
