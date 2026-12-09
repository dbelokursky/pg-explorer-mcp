"""Import of stand connections from pg_service.conf: the sections psql and pgcli read."""

from __future__ import annotations

from pathlib import Path

import pytest

from pg_explorer_mcp.imports import (
    ImportRefusedError,
    plan,
    read_pg_service,
    registered_sections,
)
from tests.imports_helpers import PATTERN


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

    def test_a_section_the_registry_reads_already_is_left_out_naming_its_file(self, tmp_path: Path) -> None:
        """A login per schema: the section of ~/.pg_service.conf keeps its own name, the registry reads it, and
        the import used to copy it once more, as stand.database.user, next to the original."""
        path = tmp_path / ".pg_service.conf"
        path.write_text(
            "[dev7.orders.hr]\nhost=dev7-db\ndbname=demo\nuser=hr_reader\n\n"
            "[dev7-orders]\nhost=dev7-db\ndbname=orders\nuser=billing\n",
            encoding="utf-8",
        )
        first, second = read_pg_service(path, {"DEV7.orders.hr": str(path)})  # the stand as the registry names it
        reason = f"in the registry already: it reads this section from {path}"
        assert (first.name, first.left_out) == ("dev7.orders.hr", reason)
        assert second.left_out is None
        result = plan([first, second], PATTERN)
        assert [target.name for target in result.targets] == ["dev7.orders.billing"]
        assert [(connection.name, why) for connection, why in result.skipped] == [("dev7.orders.hr", reason)]
        assert read_pg_service(path)[0].left_out is None  # nothing named as read: every section comes in

    def test_the_sections_the_registry_reads_are_named_with_their_file(self, tmp_path: Path) -> None:
        """What the server reads it reads already: both of its files. A copy an export wrote into a service
        file is no stand, nor is an ordinary psql service, and the agent's switch is not the import's."""
        stands = tmp_path / "stands.conf"
        stands.write_text("[ift2.orders.billing]\nhost=ift2-db\n", encoding="utf-8")
        service = tmp_path / "pg_service.conf"
        service.write_text(
            "# pg-explorer-mcp export\n[ift2.orders.shipping]\nhost=ift2-db\n\n"
            "[dev7.orders.hr]\nhost=dev7-db\ndbname=demo\nuser=hr_reader\n\n[dev7-orders]\nhost=dev7-db\n",
            encoding="utf-8",
        )
        env = {"HOME": str(tmp_path), "PG_EXPLORER_MCP_STANDS_FILE": str(stands), "PGSERVICEFILE": str(service)}
        expected = {"ift2.orders.billing": str(stands), "dev7.orders.hr": str(service)}
        assert registered_sections(env) == expected
        assert registered_sections({**env, "PG_EXPLORER_MCP_STANDS": "ift*"}) == expected  # every stand is asked for

    def test_an_unreadable_file_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ImportRefusedError, match="cannot read"):
            read_pg_service(tmp_path / "absent.conf")
