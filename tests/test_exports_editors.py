"""Export to the editors: the PostgreSQL extension and SQLTools of VS Code."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from pg_explorer_mcp import exports
from pg_explorer_mcp.exports import ExportRefusedError
from tests.exports_helpers import BILLING, IFT, SAME, SHIPPING, STD, TWO, VERIFIED


class TestEditors:
    def test_postgresql_extension_connections_replace_ours_by_id_and_keep_the_rest(self) -> None:
        old = {"id": f"pg-mcp-{BILLING.uid()}", "server": "old"}
        settings: dict[str, Any] = {
            "editor.fontSize": 13,
            "pgsql.serverGroups": [{"id": "mine", "name": "Mine"}, {"id": "pg-mcp-dev7", "name": "old"}, "junk"],
            "pgsql.connections": [
                {"id": "mine-1", "profileName": "local"},
                old,
                {"id": f"pg-mcp-{IFT.uid()}", "profileName": "kept from an earlier export"},
            ],
        }
        result = exports.vscode_pgsql([BILLING, SHIPPING], settings)
        assert result["editor.fontSize"] == 13
        assert result["pgsql.serverGroups"] == [{"id": "mine", "name": "Mine"}, {"id": "pg-mcp-dev7", "name": "dev7"}]
        assert [entry["id"] for entry in result["pgsql.connections"]] == [
            "mine-1",
            f"pg-mcp-{IFT.uid()}",
            f"pg-mcp-{BILLING.uid()}",
            f"pg-mcp-{SHIPPING.uid()}",
        ]
        assert result["pgsql.connections"][-1] == {
            "id": f"pg-mcp-{SHIPPING.uid()}",
            "profileName": "dev7 / orders / shipping",
            "groupId": "pg-mcp-dev7",
            "server": "dev7-db.example",
            "port": "5432",
            "database": "orders",
            "user": "shipping_ro",
            "authenticationType": "SqlLogin",
            "options": "-c search_path=shipping,public",
            "sslmode": "require",
        }
        assert settings["pgsql.connections"][1] is old  # the settings given are not changed
        assert old == {"id": f"pg-mcp-{BILLING.uid()}", "server": "old"}

    def test_sqltools_connections_replace_the_same_names_and_choose_tls(self) -> None:
        verified = dataclasses.replace(VERIFIED, stand="dev10", sslrootcert=None)
        settings = {"sqltools.connections": [{"name": "local", "driver": "SQLite"}, {"name": BILLING.label}]}
        result = exports.sqltools([BILLING, SHIPPING, verified, VERIFIED], settings)
        connections = result["sqltools.connections"]
        assert [entry["name"] for entry in connections] == [
            "local",
            BILLING.label,
            SHIPPING.label,
            verified.label,
            VERIFIED.label,
        ]
        assert connections[1] == {
            "name": "dev7 / orders / billing",
            "group": "dev7",
            "driver": "PostgreSQL",
            "server": "dev7-db.example",
            "port": 5432,
            "database": "orders",
            "username": "billing",
            "password": "",
            "connectionTimeout": 15,
            "previewLimit": 50,
        }
        assert connections[2]["pgOptions"] == {"ssl": {"rejectUnauthorized": False}}
        assert connections[3]["pgOptions"] == {"ssl": True}
        assert connections[4]["pgOptions"] == {"ssl": {"rejectUnauthorized": True, "ca": "/etc/my certs/ca.pem"}}

    def test_the_postgresql_extension_gets_the_ca_certificate(self) -> None:
        [entry] = exports.vscode_pgsql([VERIFIED], {})["pgsql.connections"]
        assert (entry["sslmode"], entry["sslrootcert"]) == ("verify-full", "/etc/my certs/ca.pem")

    def test_a_setting_that_is_not_a_list_is_refused(self) -> None:
        with pytest.raises(ExportRefusedError, match=r"pgsql\.connections in the editor's settings is not a list"):
            exports.vscode_pgsql([BILLING], {"pgsql.connections": {}})

    def test_settings_are_read_only_when_they_are_plain_json(self, tmp_path: Path) -> None:
        path = tmp_path / "settings.json"
        assert exports.read_settings(path) == {}
        for text, expected in [
            ("  \n", {}),
            ('{"a": 1}', {"a": 1}),
            ('{\n  // mine\n  "a": 1\n}', None),
            ("[1]", None),
        ]:
            path.write_text(text, encoding="utf-8")
            assert exports.read_settings(path) == expected
        with pytest.raises(ExportRefusedError, match="cannot read"):
            exports.read_settings(tmp_path)  # a folder

    def test_the_settings_folder_that_exists_wins(self, home: Path) -> None:
        support = home / "Library" / "Application Support"
        assert exports.editor_settings({}, home, "windsurf") == support / "Windsurf" / "User" / "settings.json"
        (support / "Devin" / "User").mkdir(parents=True)
        assert exports.editor_settings({}, home, "windsurf") == support / "Devin" / "User" / "settings.json"
        assert exports.editor_settings({}, home, "cursor") == support / "Cursor" / "User" / "settings.json"

    def test_an_editor_needs_its_settings_folder_and_plain_json(self, home: Path) -> None:
        user = home / "Library" / "Application Support" / "Code" / "User"
        with pytest.raises(ExportRefusedError, match="the settings of vscode were not found"):
            exports.prepare("sqltools", [BILLING], {}, home)
        user.mkdir(parents=True)
        (user / "settings.json").write_text('{\n  // mine\n  "editor.fontSize": 13\n}\n', encoding="utf-8")
        with pytest.raises(ExportRefusedError) as caught:
            exports.prepare("vscode-pgsql", [BILLING], {}, home)
        message = str(caught.value)
        assert message.startswith(f"{user / 'settings.json'} is not plain JSON")
        assert json.loads(message.partition("\n")[2])["pgsql.connections"][0]["profileName"] == BILLING.label
        (user / "settings.json").write_text('{"editor.fontSize": 13}', encoding="utf-8")
        export = exports.prepare("sqltools", [BILLING], {}, home)
        [(path, text)] = export.files
        assert path == user / "settings.json"
        assert json.loads(text)["editor.fontSize"] == 13
        assert export.next_step.startswith("Reload the editor window: the connections are in SQLTools")

    def test_settings_saved_with_a_bom_are_read_as_the_json_they_are(self, home: Path) -> None:
        """PowerShell and half the editors of Windows write UTF-8 with a BOM: plain JSON all the same."""
        user = home / "Library" / "Application Support" / "Code" / "User"
        user.mkdir(parents=True)
        (user / "settings.json").write_bytes('{"editor.fontSize": 13}\n'.encode("utf-8-sig"))
        export = exports.prepare("sqltools", [BILLING], {}, home)
        [(path, text)] = export.files
        assert path == user / "settings.json"
        assert json.loads(text)["editor.fontSize"] == 13

    def test_sqltools_says_what_node_postgres_cannot_take_along(self, home: Path) -> None:
        """One host of several, and TLS the registry does not ask for: both are in the preview, not silence."""
        user = home / "Library" / "Application Support" / "Code" / "User"
        user.mkdir(parents=True)
        export = exports.prepare("sqltools", [STD, BILLING, SHIPPING], {}, home)
        assert export.notes == [
            "left with the first host of several: node-postgres connects to one: 1",
            "connects without TLS: the registry sets no sslmode, and node-postgres has none of libpq's: 2",
        ]

    def test_vscode_says_when_the_port_field_keeps_one_host_of_several(self, home: Path) -> None:
        user = home / "Library" / "Application Support" / "Code" / "User"
        user.mkdir(parents=True)
        export = exports.prepare("vscode-pgsql", [TWO, SAME], {}, home)
        assert export.notes == [
            "left with the first host of several: the tool's port field takes one number, and these hosts "
            "do not share theirs: 1"
        ]
