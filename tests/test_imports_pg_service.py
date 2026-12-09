"""Import of stand connections from pg_service.conf: the sections psql and pgcli read."""

from __future__ import annotations

from pathlib import Path

import pytest

from pg_explorer_mcp.imports import (
    ImportRefusedError,
    read_pg_service,
)


class TestPgService:
    def test_sections_become_connections_with_their_options(self, tmp_path: Path) -> None:
        path = tmp_path / "service.conf"
        path.write_text(
            "[dev7-orders]\nhost=dev7-db\nport=6432\ndbname=orders\nuser=billing\npassword=pw\nsslmode=require\n"
            "[reports]\nhost=db\n",
            encoding="utf-8",
        )
        first, second = read_pg_service(path)
        assert (first.name, first.host, first.port, first.database, first.user, first.password) == (
            "dev7-orders", "dev7-db", "6432", "orders", "billing", "pw"
        )  # fmt: skip
        assert first.options == {"sslmode": "require"}
        assert (second.database, second.user, second.password) == ("", "", None)

    def test_the_copies_an_export_wrote_are_not_brought_back(self, tmp_path: Path) -> None:
        path = tmp_path / "service.conf"
        path.write_text(
            "# pg-explorer-mcp export\n[dev7.orders.billing]\nhost=db\n\n[reports]\nhost=db\n", encoding="utf-8"
        )
        assert [connection.name for connection in read_pg_service(path)] == ["reports"]

    def test_an_unreadable_file_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ImportRefusedError, match="cannot read"):
            read_pg_service(tmp_path / "absent.conf")
