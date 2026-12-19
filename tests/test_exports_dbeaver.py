"""Export to DBeaver: a folder per stand, the credentials of DBeaver's secure storage, the schema by default."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pg_explorer_mcp import exports
from pg_explorer_mcp.exports import ExportRefusedError
from tests.exports_helpers import BILLING, IFT, ITEMS, SHIPPING, VERIFIED
from tests.imports_helpers import dbeaver_workspace, postgres


class TestDBeaver:
    def test_a_folder_per_stand_pgpass_and_the_schema_by_default(self) -> None:
        data = json.loads(exports.dbeaver(ITEMS))
        assert data["folders"] == {"dev7": {}, "ift2": {}}
        connection = data["connections"][f"postgres-jdbc-pg-mcp-{BILLING.uid()}"]
        assert (connection["name"], connection["folder"], connection["save-password"]) == (
            "dev7 / orders / billing",
            "dev7",
            False,
        )
        configuration = connection["configuration"]
        assert configuration["auth-model"] == "postgres_pgpass"
        assert (configuration["host"], configuration["port"], configuration["database"]) == (
            "dev7-db.example",
            "5432",
            "orders",
        )
        assert configuration["user"] == "billing"
        assert configuration["bootstrap"] == {"defaultSchema": "billing"}
        assert '"password":' not in json.dumps(data)  # only "save-password": false

    def test_tls_goes_into_the_driver_properties(self) -> None:
        connections = json.loads(exports.dbeaver([SHIPPING, VERIFIED, BILLING]))["connections"]
        shipping = connections[f"postgres-jdbc-pg-mcp-{SHIPPING.uid()}"]["configuration"]
        assert shipping["url"] == "jdbc:postgresql://dev7-db.example:5432/orders"  # DBeaver builds its own
        assert shipping["properties"] == {"sslmode": "require"}
        verified = connections[f"postgres-jdbc-pg-mcp-{VERIFIED.uid()}"]["configuration"]
        assert verified["properties"] == {"sslmode": "verify-full", "sslrootcert": "/etc/my certs/ca.pem"}
        assert "properties" not in connections[f"postgres-jdbc-pg-mcp-{BILLING.uid()}"]["configuration"]

    def test_an_unknown_user_stands_for_a_login_only_when_there_is_one(self, tmp_path: Path) -> None:
        folder = dbeaver_workspace(tmp_path / ".dbeaver", {"pg-1": postgres("dev7", "dev7-db.example", "orders")}, {})
        export = exports.prepare("dbeaver", [BILLING, SHIPPING], {}, tmp_path, workspace=folder)
        assert (export.items, export.notes) == ([BILLING, SHIPPING], [])  # two logins: which one would it be?
        assert exports.prepare("dbeaver", [BILLING], {}, tmp_path, workspace=folder).items == []

    def test_an_earlier_export_keeps_what_this_one_does_not_bring(self) -> None:
        previous = json.loads(exports.dbeaver([IFT, BILLING]))
        previous["connection-types"] = {"dev": {"name": "Development"}}  # DBeaver may save more blocks
        previous["connections"][f"postgres-jdbc-pg-mcp-{BILLING.uid()}"]["name"] = "renamed in DBeaver"
        data = json.loads(exports.dbeaver([BILLING, SHIPPING], previous))
        assert list(data["connections"]) == [
            f"postgres-jdbc-pg-mcp-{IFT.uid()}",
            f"postgres-jdbc-pg-mcp-{BILLING.uid()}",
            f"postgres-jdbc-pg-mcp-{SHIPPING.uid()}",
        ]
        assert data["connections"][f"postgres-jdbc-pg-mcp-{BILLING.uid()}"]["name"] == "dev7 / orders / billing"
        assert data["folders"] == {"ift2": {}, "dev7": {}}
        assert data["connection-types"] == {"dev": {"name": "Development"}}

    def test_what_dbeaver_has_of_its_own_is_left_out(self, tmp_path: Path) -> None:
        folder = dbeaver_workspace(
            tmp_path / ".dbeaver",
            {
                "pg-1": postgres("orders", "DEV7-DB.example", "orders"),
                "pg-2": postgres("ift", "ift2-db.example", "orders_ift", port="6432"),  # its user is not known
                "pg-3": postgres("other user", "dev7-db.example", "orders", user="admin"),
            },
            {"pg-1": {"user": "billing", "password": "s3cret"}},
        )
        export = exports.prepare("dbeaver", ITEMS, {}, tmp_path, workspace=folder)
        assert export.items == [SHIPPING]
        assert export.notes == ["left out, already in DBeaver with the same host, port, database and user: 2"]
        [(path, text)] = export.files
        assert path == folder / exports.DBEAVER_FILE
        assert list(json.loads(text)["connections"]) == [f"postgres-jdbc-pg-mcp-{SHIPPING.uid()}"]
        assert "s3cret" not in text
        assert export.next_step.startswith("Restart DBeaver")

    def test_dbeaver_with_every_connection_gets_nothing(self, tmp_path: Path) -> None:
        folder = dbeaver_workspace(
            tmp_path / ".dbeaver", {"pg-1": postgres("orders", "dev7-db.example", "orders", user="billing")}, {}
        )
        export = exports.prepare("dbeaver", [BILLING], {}, tmp_path, workspace=folder)
        assert export.files == []
        assert exports.preview(export)[-1] == "DBeaver has all of these connections already; nothing to write"

    def test_a_workspace_without_connections_is_still_a_workspace(self, tmp_path: Path) -> None:
        export = exports.prepare("dbeaver", [BILLING], {}, tmp_path, workspace=tmp_path)
        assert export.items == [BILLING]
        assert export.files[0][0] == tmp_path / exports.DBEAVER_FILE

    def test_a_broken_file_of_our_own_is_refused_rather_than_replaced(self, tmp_path: Path) -> None:
        folder = dbeaver_workspace(tmp_path / ".dbeaver", {}, {})
        broken = folder / exports.DBEAVER_FILE
        broken.write_text("{oops", encoding="utf-8")
        with pytest.raises(ExportRefusedError) as exc:
            exports.prepare("dbeaver", [BILLING], {}, tmp_path, workspace=folder)
        assert str(broken) in str(exc.value)
        assert broken.read_text(encoding="utf-8") == "{oops"

    def test_dbeaver_needs_its_folder(self, tmp_path: Path) -> None:
        with pytest.raises(ExportRefusedError, match="is not a folder"):
            exports.prepare("dbeaver", ITEMS, {}, tmp_path, workspace=tmp_path / "missing")
        with pytest.raises(ExportRefusedError, match="DBeaver's connections were not found"):
            exports.prepare("dbeaver", ITEMS, {}, tmp_path)

    def test_the_workspace_is_found_where_dbeaver_keeps_it(self, home: Path) -> None:
        folder = dbeaver_workspace(home / "Library" / "DBeaverData" / "workspace6" / "General" / ".dbeaver", {}, {})
        export = exports.prepare("dbeaver", [BILLING], {}, home)
        assert export.files[0][0] == folder / exports.DBEAVER_FILE
