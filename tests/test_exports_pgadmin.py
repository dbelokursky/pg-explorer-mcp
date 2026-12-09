"""Export to pgAdmin: servers.json with the password file beside it."""

from __future__ import annotations

import json
from pathlib import Path

from pg_explorer_mcp import exports
from pg_explorer_mcp.db import quote_ident
from tests.exports_helpers import BILLING, SHIPPING, VERIFIED, registry


class TestPgAdmin:
    def test_servers_for_import_with_the_password_file_and_the_schema_first(self) -> None:
        data = json.loads(exports.pgadmin([BILLING, SHIPPING], "/home/me/.pgpass"))
        assert data["Servers"]["2"] == {
            "Name": "dev7 / orders / shipping",
            "Group": "dev7",
            "Host": "dev7-db.example",
            "Port": 5432,
            "MaintenanceDB": "orders",
            "Username": "shipping_ro",
            "DBRestriction": "orders",
            "DBRestrictionType": "databases",
            "PostConnectionSQL": 'SET search_path TO "shipping", public',
            "ConnectionParameters": {"sslmode": "require", "connect_timeout": 10, "passfile": "/home/me/.pgpass"},
        }
        assert data["Servers"]["1"]["ConnectionParameters"]["sslmode"] == "prefer"

    def test_the_ca_certificate_goes_into_the_connection_parameters(self) -> None:
        parameters = json.loads(exports.pgadmin([VERIFIED], "/p"))["Servers"]["1"]["ConnectionParameters"]
        assert parameters == {
            "sslmode": "verify-full",
            "connect_timeout": 10,
            "passfile": "/p",
            "sslrootcert": "/etc/my certs/ca.pem",
        }

    def test_a_quote_in_a_schema_name_is_doubled(self) -> None:
        assert quote_ident('we"ird') == '"we""ird"'  # the one quote_ident of the server, in db.py

    def test_the_file_goes_next_to_the_registry_and_names_the_password_file_in_full(self, tmp_path: Path) -> None:
        env = {**registry(tmp_path, ""), "PGPASSFILE": str(tmp_path / "secrets" / ".." / "pgpass")}
        export = exports.prepare("pgadmin", [BILLING], env, tmp_path)
        [(path, text)] = export.files
        passfile = str((tmp_path / "pgpass").resolve())
        assert path == tmp_path / "pgadmin-servers.json"
        assert json.loads(text)["Servers"]["1"]["ConnectionParameters"]["passfile"] == passfile
        assert str(path) in export.next_step
        assert passfile in export.next_step
