"""Import of stand connections from DBeaver: the workspace, its data sources, the saved logins, the tunnels."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from pg_explorer_mcp import imports
from pg_explorer_mcp.imports import (
    ImportRefusedError,
    plan,
    read_dbeaver,
)
from tests.imports_helpers import PATTERN, dbeaver_workspace, postgres, ssh_tunnel, tls_handler


class TestDBeaver:
    def test_reads_postgres_connections_with_their_saved_logins(self, tmp_path: Path) -> None:
        folder = dbeaver_workspace(
            tmp_path / ".dbeaver",
            {
                "pg-1": postgres("orders", "dev7-db.example", "orders", folder="Stands/dev7"),
                "pg-2": postgres("IFT2 shop", "ift2-db.example", "shop", user="shop_ro"),
                "my-1": {"provider": "mysql", "name": "legacy", "configuration": {"host": "x"}},
                "pg-3": postgres("no password", "dev8-db.example", "orders"),
            },
            {"pg-1": {"user": "billing", "password": "s3cret"}},
        )
        found = {c.name: c for c in read_dbeaver(folder)}
        assert set(found) == {"orders", "IFT2 shop", "no password"}
        assert (found["orders"].folder, found["orders"].user, found["orders"].password) == (
            "Stands/dev7",
            "billing",
            "s3cret",
        )
        assert (found["IFT2 shop"].user, found["IFT2 shop"].password) == (
            "shop_ro",
            None,
        )  # the user is in the configuration
        assert (found["no password"].user, found["no password"].password) == ("", None)

    def test_the_url_comes_first_and_the_fields_fill_in_what_it_lacks(self, tmp_path: Path) -> None:
        by_url = postgres("by url", "localhost", "postgres", port="5432")  # DBeaver's defaults stay in the fields
        by_url["configuration"] = {
            "configurationType": "URL",
            "host": "localhost",
            "port": "5432",
            "database": "postgres",
            "url": "jdbc:postgresql://dev3-db.example:6432/sales?ssl=true",
        }
        bare = postgres("bare", "", "sales", port="")
        bare["configuration"] = {
            "database": "sales",
            "url": "jdbc:postgresql://dev4-db.example",
        }  # no slash, no database
        folder = dbeaver_workspace(tmp_path / ".dbeaver", {"pg-1": by_url, "pg-2": bare}, {})
        found = {c.name: c for c in read_dbeaver(folder)}
        assert (found["by url"].host, found["by url"].port, found["by url"].database) == (
            "dev3-db.example",
            "6432",
            "sales",
        )
        assert (found["bare"].host, found["bare"].port, found["bare"].database) == ("dev4-db.example", "5432", "sales")

    def test_several_hosts_come_as_dbeaver_keeps_them(self, tmp_path: Path) -> None:
        """DBeaver writes "h1:6544,h2" with the port 6544, and the URL jdbc:postgresql://h1:6544,h2:6544/db."""
        mixed = postgres("mixed", "h5:6544,h6:6545", "orders")
        mixed["configuration"] = {  # a port per host and the port field empty: the URL is the hosts as written
            "host": "h5:6544,h6:6545",
            "port": "",
            "database": "orders",
            "url": "jdbc:postgresql://h5:6544,h6:6545/orders",
        }
        shared = postgres("shared port", "h7,h8", "orders", port="6544")  # the URL DBeaver builds: h7,h8:6544
        folder = dbeaver_workspace(
            tmp_path / ".dbeaver",
            {
                "pg-1": postgres("IFT-Caldera", "h1:6544,h2", "caldera_ift1", port="6544"),
                "pg-2": mixed,
                "pg-3": shared,
            },
            {},
        )
        found = {c.name: c for c in read_dbeaver(folder)}
        assert (found["IFT-Caldera"].host, found["IFT-Caldera"].port) == ("h1,h2", "6544")
        assert found["IFT-Caldera"].address == "h1:6544,h2:6544"
        assert (found["mixed"].host, found["mixed"].port) == ("h5,h6", "6544,6545")
        assert (found["shared port"].host, found["shared port"].port) == ("h7,h8", "6544")

    def test_a_bare_ipv6_host_is_one_host_not_a_host_and_a_port(self, tmp_path: Path) -> None:
        """DBeaver keeps an IPv6 address in the host field bare (brackets are the URL's business), and libpq
        takes it bare: the colons are the address's own, not the one a port would stand behind."""
        loopback = postgres("loopback", "::1", "orders")
        loopback["configuration"] = {
            "host": "::1",
            "port": "5432",
            "database": "orders",
            "url": "jdbc:postgresql://[::1]:5432/orders",
        }
        full = postgres("full", "2001:db8::1", "orders", port="5433")
        full["configuration"] = {
            "host": "2001:db8::1",
            "port": "5433",
            "database": "orders",
            "url": "jdbc:postgresql://[2001:db8::1]:5433/orders",
        }
        folder = dbeaver_workspace(tmp_path / ".dbeaver", {"pg-1": loopback, "pg-2": full}, {})
        found = {c.name: c for c in read_dbeaver(folder)}
        assert (found["loopback"].host, found["loopback"].port) == ("::1", "5432")
        assert (found["full"].host, found["full"].port) == ("2001:db8::1", "5433")

    def test_a_data_sources_file_saved_with_a_bom_is_read_as_the_json_it_is(self, tmp_path: Path) -> None:
        """PowerShell and half the editors of Windows write UTF-8 with a BOM: plain JSON all the same."""
        folder = dbeaver_workspace(tmp_path / ".dbeaver", {}, {})
        (folder / "data-sources.json").write_bytes(json.dumps({"folders": {}, "connections": {}}).encode("utf-8-sig"))
        assert read_dbeaver(folder) == []

    @pytest.mark.parametrize(
        ("in_url", "database"),
        [
            ("a%20b", "a b"),
            ("a+b", "a b"),  # the driver decodes the database as x-www-form-urlencoded
            ("a%2Bb", "a+b"),
            ("a%2", "a%2"),  # a bad escape, which makes the driver refuse the URL: kept as written
        ],
    )
    def test_the_database_of_the_url_is_decoded_as_the_driver_decodes_it(
        self, tmp_path: Path, in_url: str, database: str
    ) -> None:
        by_url = postgres("by url", "localhost", "postgres")
        by_url["configuration"] = {  # a connection made by URL: DBeaver's defaults stay in the fields
            "configurationType": "URL",
            "host": "localhost",
            "port": "5432",
            "database": "postgres",
            "url": f"jdbc:postgresql://dev3-db.example:6432/{in_url}",
        }
        folder = dbeaver_workspace(tmp_path / ".dbeaver", {"pg-1": by_url}, {})
        assert read_dbeaver(folder)[0].database == database

    def test_the_user_and_the_tls_of_the_url_parameters_come_along(self, tmp_path: Path) -> None:
        """The driver takes the URL over the properties DBeaver passes: the user of the URL is the one the
        connection logs in as, not the saved login or the field, and its sslmode and sslrootcert are its TLS."""
        by_url = postgres("by url", "dev7-db.example", "postgres", user="postgres")
        by_url["configuration"] = {
            "configurationType": "URL",
            "host": "dev7-db.example",
            "port": "5432",
            "database": "postgres",
            "user": "postgres",
            "url": (
                "jdbc:postgresql://dev7-db.example:6432/sales"
                "?user=hr_reader&sslmode=verify-full&sslrootcert=/etc/my%20certs/ca.pem"
            ),
        }
        folder = dbeaver_workspace(
            tmp_path / ".dbeaver", {"pg-1": by_url}, {"pg-1": {"user": "admin", "password": "s3cret"}}
        )
        found = read_dbeaver(folder)[0]
        assert (found.database, found.user, found.password) == ("sales", "hr_reader", "s3cret")
        assert found.options == {"sslmode": "verify-full", "sslrootcert": "/etc/my certs/ca.pem"}
        [target] = plan([found], PATTERN).targets
        assert (target.name, target.options) == (
            "dev7.sales.hr_reader",
            {
                "host": "dev7-db.example",
                "port": "6432",
                "sslmode": "verify-full",
                "sslrootcert": "/etc/my certs/ca.pem",
            },
        )

    def test_a_connection_through_an_ssh_tunnel_is_left_out_naming_its_ssh_server(self, tmp_path: Path) -> None:
        """Its host is the database's as the SSH server sees it, here the server's own localhost."""
        tls = {"type": "CONFIG", "enabled": True, "save-password": False, "properties": {"sslMode": "require"}}
        folder = dbeaver_workspace(
            tmp_path / ".dbeaver",
            {
                "pg-1": postgres("orders on dev7", "localhost", "orders", handlers={"ssh_tunnel": ssh_tunnel()}),
                "pg-2": postgres(
                    "crm on dev8",
                    "dev8-db.example",
                    "crm",
                    handlers={"ssh_tunnel": ssh_tunnel(enabled=False), "postgre_ssl": tls},
                ),
            },
            {"pg-1": {"user": "billing", "password": "s3cret"}, "pg-2": {"user": "crm", "password": "pw"}},
        )
        found = {c.name: c for c in read_dbeaver(folder)}
        assert (found["orders on dev7"].tunnel, found["crm on dev8"].tunnel) == ("bastion.example:22", None)
        result = plan(found.values(), PATTERN)
        assert [target.name for target in result.targets] == ["dev8.crm.crm"]
        assert result.targets[0].options == {"host": "dev8-db.example", "sslmode": "require"}  # its SSL handler
        assert result.passwords == {("dev8-db.example", "5432", "crm", "crm"): "pw"}  # none under localhost
        assert [(c.name, reason) for c, reason in result.skipped] == [
            ("orders on dev7", "through an SSH tunnel via bastion.example:22: pg-explorer-mcp opens no tunnels")
        ]

    def test_credentials_in_secure_storage_or_absent_leave_the_logins_empty(self, tmp_path: Path) -> None:
        folder = dbeaver_workspace(tmp_path / ".dbeaver", {"pg-1": postgres("orders", "db", "orders")}, {})
        (folder / "credentials-config.json").write_bytes(os.urandom(48))  # not our key
        assert read_dbeaver(folder)[0].password is None
        (folder / "credentials-config.json").unlink()
        assert read_dbeaver(folder)[0].password is None

    def test_a_missing_or_broken_data_sources_file_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ImportRefusedError, match="cannot read"):
            read_dbeaver(tmp_path)
        (tmp_path / "data-sources.json").write_text("{", encoding="utf-8")
        with pytest.raises(ImportRefusedError, match="cannot read"):
            read_dbeaver(tmp_path)

    def test_the_workspace_is_found_where_this_os_keeps_it(self, tmp_path: Path) -> None:
        assert imports.dbeaver_workspace({}, tmp_path) is None
        folder = tmp_path / ".local" / "share" / "DBeaverData" / "workspace6" / "General" / ".dbeaver"
        dbeaver_workspace(folder, {}, {})
        assert imports.dbeaver_workspace({}, tmp_path) == folder
        windows = tmp_path / "AppData" / "DBeaverData" / "workspace6" / "General" / ".dbeaver"
        dbeaver_workspace(windows, {}, {})
        assert imports.dbeaver_workspace({"APPDATA": str(tmp_path / "AppData")}, tmp_path) == windows


VERIFIED = tls_handler({"sslMode": "verify-full"})  # DBeaver's SSL handler switched on
OFF = tls_handler({"sslMode": "verify-full"}, enabled=False)
DRIVER = {"properties": {"sslmode": "require"}}  # the driver properties of the connection
DRIVER_PROPS_CA = {"sslmode": "require", "sslrootcert": "/ca.pem"}


class TestDBeaverTLS:
    """The TLS of a DBeaver connection comes along, or the connection is left out with a reason.

    It used to be dropped without a word: a connection that verified the certificate of the server in
    DBeaver landed in the registry with libpq's sslmode=prefer, and one that logs in with a client
    certificate could not connect at all.
    """

    @pytest.mark.parametrize(
        ("properties", "expected"),
        [
            (
                {"sslMode": "verify-full", "ssl.ca.cert": "/etc/my certs/ca.pem"},
                {"sslmode": "verify-full", "sslrootcert": "/etc/my certs/ca.pem"},
            ),
            (
                {"sslMode": "verify-ca", "rootCert": "~/ca.crt"},  # as written before the dialog of the trust store
                {"sslmode": "verify-ca", "sslrootcert": "~/ca.crt"},
            ),
            ({"sslMode": "disable"}, {"sslmode": "disable"}),
            ({"ssl.ca.cert": "/etc/ca.pem"}, {"sslmode": "verify-full", "sslrootcert": "/etc/ca.pem"}),
            ({}, {"sslmode": "verify-full"}),  # ssl=true to the driver, which verifies the certificate then
            ({"sslMode": ""}, {"sslmode": "verify-full"}),
        ],
    )
    def test_the_ssl_handler_is_read(
        self, tmp_path: Path, properties: dict[str, object], expected: dict[str, str]
    ) -> None:
        """Since its dialog of the trust store DBeaver writes ssl.ca.cert, ssl.client.cert and ssl.client.key
        with the method ssl.method; before it wrote rootCert, clientCert and clientKey. Both are read."""
        handler: dict[str, object] = {"postgre_ssl": tls_handler(properties)}
        entry = postgres("orders on dev9", "dev9-db.example", "orders", user="billing", handlers=handler)
        [found] = read_dbeaver(dbeaver_workspace(tmp_path / ".dbeaver", {"pg-1": entry}, {}))
        assert (found.options, found.left_out) == (expected, None)
        [target] = plan([found], PATTERN).targets
        assert target.options == {"host": "dev9-db.example", **expected}

    @pytest.mark.parametrize(
        ("extra", "url_tail", "expected"),
        [
            ({"properties": {"sslmode": "require", "sslrootcert": "/ca.pem"}}, "", DRIVER_PROPS_CA),
            ({"properties": {"ssl": "true"}}, "", {"sslmode": "verify-full"}),  # the Use SSL of an old DBeaver
            ({"properties": {"ssl": "false"}}, "", {}),  # off and no mode: libpq's prefer, as for the driver
            ({"handlers": {"postgre_ssl": OFF}}, "", {}),  # the handler switched off: a direct connection
            ({"handlers": {"postgre_ssl": VERIFIED}, **DRIVER}, "", {"sslmode": "require"}),  # properties win
            ({"handlers": {"postgre_ssl": VERIFIED}, **DRIVER}, "?sslmode=verify-ca", {"sslmode": "verify-ca"}),
            ({}, "?ssl=true", {"sslmode": "verify-full"}),
        ],
    )
    def test_the_driver_properties_and_the_url_carry_tls_too(
        self, tmp_path: Path, extra: dict[str, object], url_tail: str, expected: dict[str, str]
    ) -> None:
        """DBeaver puts the properties over the handler's settings, and the driver takes the URL over both."""
        configuration: dict[str, object] = {
            "host": "dev9-db.example",
            "port": "5432",
            "database": "orders",
            "url": f"jdbc:postgresql://dev9-db.example:5432/orders{url_tail}",
            **extra,
        }
        entry: dict[str, object] = {"provider": "postgresql", "name": "orders on dev9", "configuration": configuration}
        [found] = read_dbeaver(dbeaver_workspace(tmp_path / ".dbeaver", {"pg-1": entry}, {}))
        assert (found.options, found.left_out) == (expected, None)

    @pytest.mark.parametrize("key", ["ssl.client.cert", "ssl.client.key", "clientCert", "clientKey"])
    def test_a_connection_with_a_client_certificate_is_left_out_with_a_reason(self, tmp_path: Path, key: str) -> None:
        """The registry carries no client certificate: such a connection could not log in from the server."""
        reason = "TLS with a client certificate or key, which the registry does not carry"
        settings: dict[str, object] = {"sslMode": "require", key: "~/client.pem"}
        handler: dict[str, object] = {"postgre_ssl": tls_handler(settings)}
        entry = postgres("orders on dev9", "dev9-db.example", "orders", user="billing", handlers=handler)
        folder = dbeaver_workspace(
            tmp_path / ".dbeaver", {"pg-1": entry}, {"pg-1": {"user": "billing", "password": "s3cret"}}
        )
        [found] = read_dbeaver(folder)
        assert (found.options, found.left_out) == ({}, reason)
        result = plan([found], PATTERN)
        assert (result.targets, result.passwords) == ([], {})
        assert [(connection.name, why) for connection, why in result.skipped] == [("orders on dev9", reason)]
        assert imports.preview(result, tmp_path / "stands.conf", None)[-1] == f"  DBeaver: orders on dev9  {reason}"


@pytest.mark.parametrize(
    ("handlers", "server"),
    [
        ({"ssh_tunnel": ssh_tunnel(port=22)}, "bastion.example:22"),
        ({"ssh_tunnel": ssh_tunnel(port=22.0)}, "bastion.example:22"),  # once DBeaver has read the file and saved it
        ({"ssh_tunnel": ssh_tunnel(port="2222")}, "bastion.example:2222"),
        ({"ssh_tunnel": ssh_tunnel(port=None)}, "bastion.example"),
        ({"ssh_tunnel": {"type": "TUNNEL", "enabled": True}}, ""),  # a tunnel that names no server
        ({"ssh_tunnel": ssh_tunnel(enabled=False)}, None),
        ({"postgre_ssl": {"type": "CONFIG", "enabled": True}}, None),  # TLS settings are a network handler too
        (None, None),
    ],
)
def test_dbeaver_tunnel(handlers: dict[str, object] | None, server: str | None) -> None:
    configuration: dict[str, object] = {"host": "localhost", "port": "5432", "database": "orders"}
    if handlers is not None:
        configuration["handlers"] = handlers
    assert imports.dbeaver_tunnel(configuration) == server
