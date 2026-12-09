"""Export of stand connections: the registry read into connections, and what several hosts make of one. The
files of each tool are in test_exports_<tool>.py; the stands the tests start from are in tests/exports_helpers.py."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from pg_explorer_mcp import exports, imports
from pg_explorer_mcp.exports import Connection, ExportRefusedError
from tests.exports_helpers import BILLING, SAME, SHIPPING, TWO, VERIFIED, registry
from tests.imports_helpers import dbeaver_workspace, postgres


class TestConnections:
    def test_the_registry_defaults_are_spelled_out(self, tmp_path: Path) -> None:
        env = registry(
            tmp_path,
            "[dev7.orders.billing]\nhost=dev7-db.example\n\n"
            "[ift2.orders.billing]\nhost=ift2-db.example\nport=6432\ndbname=orders_ift\nsslmode=require\n",
        )
        items, warnings = exports.connections(env)
        assert items == [
            BILLING,
            Connection("ift2", "orders", "billing", "ift2-db.example", 6432, "orders_ift", "billing", "require"),
        ]
        assert warnings == []
        assert items[0].source == str(tmp_path / "stands.conf")  # where it comes from, not part of equality

    def test_patterns_choose_the_stands_in_any_case(self, tmp_path: Path) -> None:
        env = registry(tmp_path, "[dev7.orders.billing]\nhost=a\n\n[ift2.orders.billing]\nhost=b\n")
        assert [item.stand for item in exports.connections(env, ["IFT*"])[0]] == ["ift2"]
        assert [item.stand for item in exports.connections(env, [" ", ""])[0]] == ["dev7", "ift2"]

    def test_no_stands_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ExportRefusedError, match="no stands to export"):
            exports.connections(registry(tmp_path, ""))

    def test_a_pattern_that_matches_nothing_names_the_stands_there_are(self, tmp_path: Path) -> None:
        env = registry(tmp_path, "[dev7.orders.billing]\nhost=a\n\n[dev8.orders.billing]\nhost=b\n")
        with pytest.raises(ExportRefusedError, match=r"no stands match qa\*, uat; the registry has dev7–dev8"):
            exports.connections(env, ["qa*", "uat"])

    def test_the_problems_of_the_registry_come_along(self, tmp_path: Path) -> None:
        env = registry(tmp_path, "[dev7.orders.billing]\nhost=a\n\n[dev7.orders.broken]\nport=1\n")
        items, warnings = exports.connections(env)
        assert [item.schema for item in items] == ["billing"]
        assert any("dev7.orders.broken" in warning for warning in warnings)

    def test_ids_are_stable_so_a_new_export_updates_the_same_connection(self) -> None:
        assert BILLING.uid() == Connection(*[*BILLING.__dict__.values()]).uid()
        assert BILLING.uid() != SHIPPING.uid()

    def test_the_jdbc_url_carries_the_tls_settings_and_the_schema_when_asked(self) -> None:
        assert exports.jdbc_url(BILLING) == "jdbc:postgresql://dev7-db.example:5432/orders"
        assert exports.jdbc_url(SHIPPING) == "jdbc:postgresql://dev7-db.example:5432/orders?sslmode=require"
        assert exports.jdbc_url(SHIPPING, current_schema=True) == (
            "jdbc:postgresql://dev7-db.example:5432/orders?currentSchema=shipping,public&sslmode=require"
        )
        assert exports.jdbc_url(SHIPPING, tls=False) == "jdbc:postgresql://dev7-db.example:5432/orders"
        assert exports.jdbc_url(VERIFIED).endswith("?sslmode=verify-full&sslrootcert=/etc/my%20certs/ca.pem")
        windows = dataclasses.replace(VERIFIED, sslrootcert="C:\\certs\\ca+1.pem")
        assert exports.jdbc_url(windows).endswith("&sslrootcert=C:%5Ccerts%5Cca%2B1.pem")  # pgjdbc decodes it

    def test_the_ca_certificate_of_a_stand_comes_along(self, tmp_path: Path) -> None:
        env = registry(
            tmp_path, "[dev9.orders.billing]\nhost=h\nsslmode=verify-full\nsslrootcert=/etc/my certs/ca.pem\n"
        )
        assert exports.connections(env)[0] == [VERIFIED]

    @pytest.mark.parametrize(
        ("schema", "dbname", "in_url", "read_back"),
        [
            ("billing", "orders", "orders?currentSchema=billing,public", "billing,public"),  # plain names stay plain
            ("billing", "a+b", "a%2Bb?currentSchema=billing,public", "billing,public"),  # used to read back as "a b"
            ("billing", "db?x", "db%3Fx?currentSchema=billing,public", "billing,public"),  # and as "db"
            ("billing", "my db", "my%20db?currentSchema=billing,public", "billing,public"),
            (
                "billing",
                "заказы",
                "%D0%B7%D0%B0%D0%BA%D0%B0%D0%B7%D1%8B?currentSchema=billing,public",
                "billing,public",
            ),
            ("Billing", "orders", "orders?currentSchema=%22Billing%22,public", '"Billing",public'),
        ],
    )
    def test_the_url_reads_back_as_it_was_written(self, schema: str, dbname: str, in_url: str, read_back: str) -> None:
        """pgjdbc decodes the name and the values as x-www-form-urlencoded, and passes currentSchema as search_path:
        unquoted there, Billing became billing, as in an unquoted SET."""
        item = dataclasses.replace(BILLING, schema=schema, dbname=dbname)
        url = exports.jdbc_url(item, current_schema=True)
        assert url == f"jdbc:postgresql://dev7-db.example:5432/{in_url}"
        assert imports.jdbc_address(url) == ("dev7-db.example", "5432", dbname, {"currentSchema": read_back})


class TestSeveralHosts:
    """A stand with several hosts: every tool gets as many of them as it can take."""

    def test_the_registry_gives_each_host_its_port(self, tmp_path: Path) -> None:
        env = registry(
            tmp_path,
            "[ift1.orders.billing]\nhost=h1,h2\nport=6544,6545\n\n[ift2.orders.billing]\nhost=h1, h2\nport=6544\n",
        )
        items, _ = exports.connections(env)
        assert items == [TWO, SAME]
        assert (items[0].hosts, items[1].hosts) == ((("h1", 6544), ("h2", 6545)), (("h1", 6544), ("h2", 6544)))

    def test_libpq_and_pgjdbc_take_every_host(self) -> None:
        assert exports.jdbc_url(TWO) == "jdbc:postgresql://h1:6544,h2:6545/orders"
        assert exports.pg_service([TWO, SAME], "") == (
            "# pg-explorer-mcp export\n[ift1.orders.billing]\nhost=h1,h2\nport=6544,6545\ndbname=orders\n"
            "user=billing\noptions=-c search_path=billing,public\n"
            "\n# pg-explorer-mcp export\n[ift2.orders.billing]\nhost=h1,h2\nport=6544\ndbname=orders\n"
            "user=billing\noptions=-c search_path=billing,public\n"
        )

    def test_dbeaver_gets_the_hosts_the_way_it_writes_them(self) -> None:
        connections = json.loads(exports.dbeaver([TWO, SAME]))["connections"]
        two = connections[f"postgres-jdbc-pg-mcp-{TWO.uid()}"]["configuration"]
        assert (two["host"], two["port"], two["url"]) == (
            "h1:6544,h2",
            "6545",
            "jdbc:postgresql://h1:6544,h2:6545/orders",
        )
        same = connections[f"postgres-jdbc-pg-mcp-{SAME.uid()}"]["configuration"]
        assert (same["host"], same["port"]) == ("h1:6544,h2", "6544")

    def test_a_dbeaver_connection_with_the_same_hosts_is_left_out(self, tmp_path: Path) -> None:
        entry = postgres("ift", "H1:6544,h2", "orders", user="billing", port="6544")
        folder = dbeaver_workspace(tmp_path / ".dbeaver", {"pg-1": entry}, {})
        assert exports.prepare("dbeaver", [SAME, TWO], {}, tmp_path, workspace=folder).items == [TWO]

    def test_tools_with_one_port_field_take_every_host_only_when_the_port_is_shared(self) -> None:
        servers = json.loads(exports.pgadmin([SAME, TWO], "/p"))["Servers"]
        assert (servers["1"]["Host"], servers["1"]["Port"]) == ("h1,h2", 6544)
        assert (servers["2"]["Host"], servers["2"]["Port"]) == ("h1", 6544)
        pgsql = exports.vscode_pgsql([SAME, TWO], {})["pgsql.connections"]
        assert [(entry["server"], entry["port"]) for entry in pgsql] == [("h1,h2", "6544"), ("h1", "6544")]
        [sqltools] = exports.sqltools([SAME], {})["sqltools.connections"]
        assert (sqltools["server"], sqltools["port"]) == ("h1", 6544)  # node-postgres takes one host
