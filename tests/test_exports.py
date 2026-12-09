"""Export of stand connections: the registry read into connections, and what several hosts make of one. The
files of each tool are in test_exports_<tool>.py; the stands the tests start from are in tests/exports_helpers.py."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from pg_explorer_mcp import exports, imports
from pg_explorer_mcp.exports import Connection, ExportRefusedError
from tests.exports_helpers import BILLING, CLUSTER, IFT, SAME, SHIPPING, STD, TWO, VERIFIED, registry
from tests.imports_helpers import PATTERN, dbeaver_workspace, postgres


def dbeaver_url(configuration: dict[str, object], version: str) -> str:
    """The URL DBeaver of this version connects with, for the configuration of a connection as the export
    writes it (PostgreDataSourceProvider.getConnectionURL).

    A connection of type URL is connected with its URL as it is. For MANUAL the URL is built from the host
    and port fields: since 26.2.5, with several hosts or a colon in one, every host that has a colon and no
    bracket of its own is wrapped in brackets, as an IPv6 address, and each host is given the port; the
    URL template then gives the port to the last host, before and since.
    """
    if configuration["configurationType"] == "URL":
        return str(configuration["url"])
    host, port = str(configuration["host"]), str(configuration["port"])
    wraps = tuple(int(part) for part in version.split(".")) >= (26, 2, 5)
    if wraps and ("," in host or ":" in host):
        parts = [f"[{part}]" if ":" in part and not part.startswith("[") else part for part in host.split(",")]
        host = (f":{port}," if port else ",").join(parts)  # the port, then the comma, between the hosts
    return f"jdbc:postgresql://{host}:{port}/db" if port else f"jdbc:postgresql://{host}/db"


def pgjdbc_hosts(url: str) -> list[tuple[str, str]]:
    """The hosts and ports pgjdbc reads in the authority of a URL (Driver.parseURL): the port is what follows
    the last colon outside brackets, and a host without one takes 5432. Brackets stay in the host, so only
    an IPv6 address resolves there."""
    authority = url.split("//", 1)[1].split("/", 1)[0]
    pairs = []
    for address in authority.split(","):
        index = address.rfind(":")
        ported = index != -1 and address.rfind("]") < index
        pairs.append((address[:index], address[index + 1 :]) if ported else (address, "5432"))
    return pairs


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

    def test_one_host_or_several_on_5432_go_as_fields_and_every_other_stand_as_a_url(self) -> None:
        """Fields are right in every generation of DBeaver for one host and for several on 5432; several on
        another port, one shared or a port each, go as type URL, which DBeaver takes as it is. The fields
        are filled in either way, as DBeaver fills them itself."""

        def fields(item: Connection) -> tuple[str, str, str, str]:
            [exported] = json.loads(exports.dbeaver([item]))["connections"].values()
            configuration = exported["configuration"]
            return (
                configuration["configurationType"],
                configuration["host"],
                configuration["port"],
                configuration["url"],
            )

        assert fields(IFT) == ("MANUAL", "ift2-db.example", "6432", "jdbc:postgresql://ift2-db.example:6432/orders_ift")
        assert fields(STD) == ("MANUAL", "h1,h2", "5432", "jdbc:postgresql://h1:5432,h2:5432/orders")
        assert fields(SAME) == ("URL", "h1,h2", "6544", "jdbc:postgresql://h1:6544,h2:6544/orders")
        assert fields(TWO) == ("URL", "h1,h2", "6544", "jdbc:postgresql://h1:6544,h2:6545/orders")

    @pytest.mark.parametrize("version", ["26.2.4", "26.2.5"])
    @pytest.mark.parametrize(
        "item",
        [BILLING, IFT, STD, SAME, TWO, CLUSTER],
        ids=["one host, 5432", "one host, 6432", "several on 5432", "shared 6544", "a port each", "TLS, a port each"],
    )
    def test_dbeaver_reaches_every_host_of_every_stand_in_both_generations(
        self, item: Connection, version: str
    ) -> None:
        """What the export writes, read as the DBeaver of each generation builds the connection URL from
        it and as pgjdbc reads that: every host with its own port.

        With the ports in the host field, as the export wrote at first, DBeaver since 26.2.5 wrapped the
        first host in brackets as an IPv6 address and lost it; with bare hosts and a port other than 5432,
        DBeaver before 26.2.5 gave the port to the last host alone and tried the others on 5432.
        """
        [exported] = json.loads(exports.dbeaver([item]))["connections"].values()
        hosts = pgjdbc_hosts(dbeaver_url(exported["configuration"], version))
        assert hosts == [(host, str(port)) for host, port in item.hosts]

    def test_the_two_forms_the_export_went_through_each_lose_hosts_in_one_generation(self) -> None:
        """Why fields serve one host and several on 5432 alone. The ports in the host field ("h1:6544,h2"
        with the port 6544): right in 26.2.4, and a bracketed "IPv6 address" since 26.2.5 that the driver
        cannot resolve. Bare hosts with that port: right since 26.2.5, and before it the last host alone
        gets the port, the others take pgjdbc's 5432."""
        with_ports: dict[str, object] = {"configurationType": "MANUAL", "host": "h1:6544,h2", "port": "6544", "url": ""}
        bare: dict[str, object] = {"configurationType": "MANUAL", "host": "h1,h2", "port": "6544", "url": ""}
        assert pgjdbc_hosts(dbeaver_url(with_ports, "26.2.4")) == [("h1", "6544"), ("h2", "6544")]
        assert pgjdbc_hosts(dbeaver_url(with_ports, "26.2.5")) == [("[h1:6544]", "6544"), ("h2", "6544")]
        assert pgjdbc_hosts(dbeaver_url(bare, "26.2.4")) == [("h1", "5432"), ("h2", "6544")]
        assert pgjdbc_hosts(dbeaver_url(bare, "26.2.5")) == [("h1", "6544"), ("h2", "6544")]

    def test_what_the_export_wrote_reads_back_as_the_stand(self, tmp_path: Path) -> None:
        """DBeaver loads every data-sources*.json of its project: the import reads what the export wrote,
        by URL or by fields, with every host, the database, the user and the TLS; the next export sees
        that DBeaver has the stands already."""
        items = [STD, SAME, TWO, CLUSTER]
        [(path, text)] = exports.prepare("dbeaver", items, {}, tmp_path, workspace=tmp_path).files
        assert path.name == "data-sources-pg-mcp.json"
        (tmp_path / "data-sources.json").write_text(text, encoding="utf-8")
        found = imports.read_dbeaver(tmp_path)
        tls = {"sslmode": "verify-full", "sslrootcert": "/etc/my certs/ca.pem"}
        assert [(item.host, item.port, item.database, item.user, dict(item.options)) for item in found] == [
            ("h1,h2", "5432", "orders", "billing", {}),
            ("h1,h2", "6544", "orders", "billing", {}),
            ("h1,h2", "6544,6545", "orders", "billing", {}),
            ("h1,h2", "6544,6545", "orders", "billing", tls),
        ]
        targets = imports.plan(found, PATTERN).targets
        assert [(target.name, target.options) for target in targets] == [
            ("ift3.orders.billing", {"host": "h1,h2"}),
            ("ift2.orders.billing", {"host": "h1,h2", "port": "6544"}),
            ("ift1.orders.billing", {"host": "h1,h2", "port": "6544,6545"}),
            ("dev9.orders.billing", {"host": "h1,h2", "port": "6544,6545", **tls}),
        ]
        assert exports.prepare("dbeaver", items, {}, tmp_path, workspace=tmp_path).items == []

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
