"""Export to pg_service.conf for psql and pgcli: a section per stand under the export line, the user's own
sections kept, an earlier export replaced."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from pg_explorer_mcp import exports
from pg_explorer_mcp.exports import ExportRefusedError
from tests.exports_helpers import BILLING, IFT, SHIPPING, VERIFIED, registry


class TestPgService:
    def test_sections_for_psql_under_the_export_line_with_the_schema_first(self) -> None:
        assert exports.pg_service([BILLING, SHIPPING, VERIFIED], "") == (
            "# pg-explorer-mcp export\n[dev7.orders.billing]\nhost=dev7-db.example\nport=5432\ndbname=orders\n"
            "user=billing\noptions=-c search_path=billing,public\n"
            "\n# pg-explorer-mcp export\n[dev7.orders.shipping]\nhost=dev7-db.example\nport=5432\ndbname=orders\n"
            "user=shipping_ro\nsslmode=require\noptions=-c search_path=shipping,public\n"
            "\n# pg-explorer-mcp export\n[dev9.orders.billing]\nhost=h\nport=5432\ndbname=orders\nuser=billing\n"
            "sslmode=verify-full\nsslrootcert=/etc/my certs/ca.pem\noptions=-c search_path=billing,public\n"
        )

    def test_an_earlier_export_is_replaced_and_everything_else_stays(self) -> None:
        earlier = exports.pg_service(
            [dataclasses.replace(BILLING, host="old"), IFT], "# my services\n[reports]\nhost=rep\n"
        )
        earlier += "\n# the reporting replica\n[replica]\nhost=replica\n"  # the user's, after the export
        assert exports.pg_service([BILLING], earlier) == (
            "# my services\n[reports]\nhost=rep\n"
            "\n# pg-explorer-mcp export\n[ift2.orders.billing]\nhost=ift2-db.example\nport=6432\ndbname=orders_ift\n"
            "user=billing\noptions=-c search_path=billing,public\n"
            "\n# the reporting replica\n[replica]\nhost=replica\n"
            "\n# pg-explorer-mcp export\n[dev7.orders.billing]\nhost=dev7-db.example\nport=5432\ndbname=orders\n"
            "user=billing\noptions=-c search_path=billing,public\n"
        )
        assert exports.pg_service([BILLING], "[reports]\nhost=rep\n\n\n").startswith(
            # one empty line, however many before
            "[reports]\nhost=rep\n\n# pg-explorer-mcp export\n[dev7.orders.billing]\n"
        )

    def test_a_section_pg_mcp_0_7_exported_is_replaced_under_the_new_line(self) -> None:
        earlier = "# my services\n[reports]\nhost=rep\n\n# pg-mcp export\n[dev7.orders.billing]\nhost=old\n"
        assert exports.pg_service([BILLING], earlier) == (
            "# my services\n[reports]\nhost=rep\n"
            "\n# pg-explorer-mcp export\n[dev7.orders.billing]\nhost=dev7-db.example\nport=5432\ndbname=orders\n"
            "user=billing\noptions=-c search_path=billing,public\n"
        )

    def test_the_export_line_tells_the_sections_apart(self) -> None:
        text = (
            "[DEV7.orders.billing]\nhost=mine\n\n# pg-explorer-mcp export\n[dev8.orders.billing]\nhost=h\n"
            "\n# pg-explorer-mcp export\n\n[dev9.orders.billing]\nhost=h\n[reports]\nhost=r\n"
        )
        assert exports.service_sections(text) == {
            "dev7.orders.billing": False,  # the user's, whatever the case of the stand
            "dev8.orders.billing": True,
            "dev9.orders.billing": False,  # the line has to be right above the section
            "reports": False,
        }

    def test_a_section_the_user_wrote_is_never_touched(self, tmp_path: Path) -> None:
        mine = "[dev7.orders.billing]\nhost=dev7-db.example\nsslrootcert=/etc/ca.pem\napplication_name=me\n"
        stands = (
            "[dev7.orders.billing]\nhost=dev7-db.example\n\n"
            "[ift2.orders.billing]\nhost=ift2-db.example\nport=6432\ndbname=orders_ift\n"
        )
        env = registry(tmp_path, stands, mine)
        items, _ = exports.connections(env)  # dev7 comes from stands.conf, which the registry reads first
        export = exports.prepare("pg-service", items, env, tmp_path)
        assert export.items == [IFT]
        assert export.notes == [f"left out, already in {tmp_path / 'service.conf'}: 1"]
        [(_, text)] = export.files
        assert text.startswith(mine + "\n# pg-explorer-mcp export\n[ift2.orders.billing]\n")

    def test_the_sections_read_from_the_service_file_itself_are_left_out(self, tmp_path: Path) -> None:
        env = registry(
            tmp_path, "[dev7.orders.billing]\nhost=dev7-db.example\n", "# mine\n[dev8.crm.sales]\nhost=dev8-db\n"
        )
        items, _ = exports.connections(env)
        export = exports.prepare("pg-service", items, env, tmp_path)
        service = tmp_path / "service.conf"
        assert export.items == [BILLING]
        assert export.notes == [f"left out, already in {service}: 1"]
        [(path, text)] = export.files
        assert path == service
        assert text.startswith(
            "# mine\n[dev8.crm.sales]\nhost=dev8-db\n\n# pg-explorer-mcp export\n[dev7.orders.billing]\n"
        )
        assert export.next_step.startswith('Connect with psql "service=dev7.orders.billing"')

    def test_the_registry_does_not_take_exported_sections_for_stands(self, tmp_path: Path) -> None:
        env = registry(tmp_path, "[dev7.orders.billing]\nhost=dev7-db.example\n")
        items, _ = exports.connections(env)
        exports.write(exports.prepare("pg-service", items, env, tmp_path))
        (tmp_path / "stands.conf").write_text("", encoding="utf-8")  # the stand is gone from the registry
        with pytest.raises(ExportRefusedError, match="no stands to export"):
            exports.connections(env)

    def test_nothing_is_written_when_every_section_is_there_already(self, tmp_path: Path) -> None:
        env = registry(tmp_path, "", "[dev8.crm.sales]\nhost=dev8-db\n")
        items, _ = exports.connections(env)
        export = exports.prepare("pg-service", items, env, tmp_path)
        assert export.files == []
        assert exports.preview(export) == [
            f"left out, already in {tmp_path / 'service.conf'}: 1",
            "psql, pgcli (pg_service.conf) has all of these connections already; nothing to write",
        ]

    def test_a_service_file_that_cannot_be_read_is_refused(self, tmp_path: Path) -> None:
        env = registry(tmp_path, "[dev7.orders.billing]\nhost=a\n")
        (tmp_path / "service.conf").write_bytes(b"\xff\xfe not utf-8")
        items, _ = exports.connections(env)  # the registry only warns about it
        with pytest.raises(ExportRefusedError, match="cannot read"):
            exports.prepare("pg-service", items, env, tmp_path)

    @pytest.mark.parametrize(
        ("schema", "option"),
        [
            ("billing", "search_path=billing,public"),  # a plain lower-case schema: the same text as before
            ("Billing", 'search_path="Billing",public'),  # unquoted, PostgreSQL folded it to billing
            ("заказы", 'search_path="заказы",public'),
            ("1c", 'search_path="1c",public'),
            ("my schema", 'search_path="my\\ schema",public'),  # the server separates options at whitespace
            ("a\\b", 'search_path="a\\\\b",public'),  # and reads a backslash as an escape
            ('we"ird', 'search_path="we""ird",public'),
        ],
    )
    def test_the_schema_is_quoted_in_the_options_when_postgresql_would_fold_it(self, schema: str, option: str) -> None:
        """The server runs SET search_path = "Billing", public; the export wrote search_path=Billing,public."""
        item = dataclasses.replace(BILLING, schema=schema)
        assert exports.search_path_option(schema) == option
        assert exports.pg_service([item], "").endswith(f"options=-c {option}\n")
        [entry] = exports.vscode_pgsql([item], {})["pgsql.connections"]
        assert entry["options"] == f"-c {option}"
