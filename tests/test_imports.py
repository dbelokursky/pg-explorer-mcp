"""Import of stand connections: the stand a connection is there for, the plan, the preview, the writing, and the
address of a JDBC URL. The sources are read in test_imports_dbeaver.py, test_imports_datagrip.py and
test_imports_pg_service.py; what they share is tests/imports_helpers.py."""

from __future__ import annotations

import re
import stat
import sys
from pathlib import Path

import pytest

from pg_explorer_mcp import imports, passwords, user_files
from pg_explorer_mcp.imports import (
    ImportRefusedError,
    compile_pattern,
    jdbc_address,
    plan,
    preview,
    stand_from_name,
    stand_of,
    write,
)
from pg_explorer_mcp.passwords import Passwords, line_of
from pg_explorer_mcp.stands import load_registry
from tests.helpers import Memory
from tests.imports_helpers import PATTERN, connection, store


class TestStandOf:
    def test_the_folder_then_the_name_then_the_host(self) -> None:
        assert stand_of(connection(folder="Stands/DEV7", name="ift1 orders", host="ift2-db"), PATTERN) == "dev7"
        assert stand_of(connection(name="IFT1 orders", host="ift2-db"), PATTERN) == "ift1"
        assert stand_of(connection(name="orders", host="pg.ift2.corp"), PATTERN) == "ift2"
        assert stand_of(connection(name="orders", host="db.example"), PATTERN) is None

    def test_a_separator_between_the_letters_and_the_number_is_dropped(self) -> None:
        assert stand_of(connection(name="DEV-27"), PATTERN) == "dev27"
        assert stand_of(connection(name="orders", folder="Stands/dev_12"), PATTERN) == "dev12"
        assert stand_of(connection(name="Dev 3 orders"), PATTERN) == "dev3"
        assert stand_of(connection(name="IFT-Caldera", host="tvldd-cldr00007.delta.sbrf.ru"), PATTERN) is None

    def test_the_name_is_the_stand_when_the_pattern_finds_nothing(self) -> None:
        assert stand_from_name("IFT-Caldera") == "ift-caldera"
        assert stand_from_name("DEV be ai") == "dev-be-ai"
        assert stand_from_name("Local PostgreSQL 16 (dev)") == "local-postgresql-16-dev"
        assert stand_from_name("Заказы") is None  # nothing a section name may hold
        assert stand_from_name("42") is None  # a number alone is no name

    def test_a_named_group_picks_the_part_that_is_the_stand(self) -> None:
        pattern = compile_pattern(r"stand[-_](?P<stand>[a-z]+\d+)")
        assert stand_of(connection(name="stand-Dev12 orders"), pattern) == "dev12"

    def test_a_broken_pattern_is_refused(self) -> None:
        with pytest.raises(ImportRefusedError, match="not a regular expression"):
            compile_pattern("(dev")


def test_the_password_is_in_no_repr() -> None:
    """A repr ends up in a failing assert or a debugger: the password stays out of it."""
    connection = imports.Connection("DBeaver", "shop", "x", "db", "5432", "orders", "billing", "m0ved-secret")
    assert "m0ved-secret" not in repr(connection)
    plan = imports.plan([connection], imports.compile_pattern(imports.DEFAULT_STAND_PATTERN))
    assert "m0ved-secret" not in repr(plan)


@pytest.mark.parametrize(
    ("url", "address"),
    [
        ("jdbc:postgresql://db:6432/orders", ("db", "6432", "orders", {})),
        ("jdbc:postgresql://db/orders", ("db", "5432", "orders", {})),
        ("jdbc:postgresql://db", ("db", "5432", "", {})),  # pgjdbc wants the slash; DataGrip always writes it
        ("jdbc:postgresql://h1:6544,h2/orders", ("h1,h2", "6544,5432", "orders", {})),
        ("jdbc:postgresql://[::1]:5433/orders", ("::1", "5433", "orders", {})),
        ("jdbc:postgresql://db/orders?ApplicationName=a+b&ssl", ("db", "5432", "orders", {"ApplicationName": "a b"})),
        ("jdbc:postgresql:///orders", ("", "5432", "orders", {})),  # no host: none is guessed
        ("jdbc:postgresql:orders", ("", "5432", "", {})),
        ("jdbc:mysql://db/orders", ("", "5432", "", {})),
    ],
)
def test_jdbc_address(url: str, address: tuple[str, str, str, dict[str, str]]) -> None:
    assert jdbc_address(url) == address


class TestPlan:
    def test_targets_passwords_and_what_is_left_out(self) -> None:
        result = plan(
            [
                connection(),
                connection(name="shop on dev7", database="shop", user="shop", password=None),
                connection(name="copy of orders on dev7"),
                connection(name="orders", host="db.example"),  # no stand anywhere: its name serves as one
                connection(name="Заказы", host="db.example"),  # nor any Latin letter to make one
                connection(name="no host on dev7", host=""),
                connection(name="no user on dev7", user=""),
                connection(name="odd on dev7", database="my db"),
                connection(name="ift1 with port", host="ift1-db", port="6432", options={"sslmode": "require"}),
            ],
            PATTERN,
        )
        assert [target.name for target in result.targets] == [
            "dev7.orders.billing",
            "dev7.shop.shop",
            "orders.orders.billing",
            "ift1.orders.billing",
        ]
        assert [target.name for target in result.named] == ["orders.orders.billing"]
        assert result.targets[3].options == {"host": "ift1-db", "port": "6432", "sslmode": "require"}
        assert result.passwords == {
            ("db.example", "5432", "orders", "billing"): "s3cret",
            ("ift1-db", "6432", "orders", "billing"): "s3cret",
        }
        assert [target.name for target in result.without_password] == ["dev7.shop.shop"]
        assert [(c.name, reason) for c, reason in result.skipped] == [
            (
                "copy of orders on dev7",
                "the same stand, database and user as 'orders on dev7': [dev7.orders.billing] is already taken",
            ),
            ("Заказы", "no stand: the pattern matched nothing, and the name has no Latin letters to be one"),
            ("no host on dev7", "no host"),
            ("no user on dev7", "no user: pg-explorer-mcp reads a schema with the login of the same name"),
            ("odd on dev7", "'my db' cannot be a part of a section name (letters, digits, _ $ - only)"),
        ]

    def test_several_hosts_get_one_section_and_a_password_line_each(self, tmp_path: Path) -> None:
        odd = connection(name="odd on ift1", host="h1,h2", port="1,2,3")
        result = plan([connection(host="h1,h2", port="6544"), odd], PATTERN)
        assert result.targets[0].options == {"host": "h1,h2", "port": "6544"}
        assert result.passwords == {
            ("h1", "6544", "orders", "billing"): "s3cret",
            ("h2", "6544", "orders", "billing"): "s3cret",
        }
        assert [(c.name, reason) for c, reason in result.skipped] == [
            ("odd on ift1", "PGPORT='1,2,3' lists 3 ports for 2 hosts: give one port for all of them, or one for each")
        ]
        assert preview(result, tmp_path / "stands.conf", store())[1] == ("  [dev7.orders.billing]  h1:6544,h2:6544")

    def test_a_connection_through_an_ssh_tunnel_is_left_out_and_takes_no_section(self, tmp_path: Path) -> None:
        """Its host is the database's as the SSH server sees it, often the server's own localhost: its section would
        point at the user's localhost, and its password would be kept for that host."""
        result = plan(
            [
                connection(name="orders via bastion on dev7", host="localhost", tunnel="bastion.example:22"),
                connection(),  # the same stand, database and user, reached directly
                connection(name="shop on dev7", host="", database="shop", tunnel=""),  # the tunnel is told first
            ],
            PATTERN,
        )
        assert [target.name for target in result.targets] == ["dev7.orders.billing"]
        assert result.passwords == {("db.example", "5432", "orders", "billing"): "s3cret"}
        assert preview(result, tmp_path / "stands.conf", store())[-3:] == [
            "left out: 2",
            "  test: orders via bastion on dev7  through an SSH tunnel via bastion.example:22: "
            "pg-explorer-mcp opens no tunnels",
            "  test: shop on dev7  through an SSH tunnel: pg-explorer-mcp opens no tunnels",
        ]

    def test_the_preview_never_shows_a_password(self, tmp_path: Path) -> None:
        result = plan(
            [
                connection(),
                connection(name="shop on dev7", database="shop", user="shop", password=None),
                connection(name="x"),
                connection(name="Заказы"),
            ],
            PATTERN,
        )
        lines = preview(result, tmp_path / "stands.conf", store())
        assert lines[0] == f"3 connections go into {tmp_path / 'stands.conf'}:"
        assert lines[1] == "  [dev7.orders.billing]  db.example:5432"
        assert lines[2] == (
            "  [dev7.shop.shop]  db.example:5432  no saved password: put it in with "
            "`python3 install.py password --stand dev7 --schema shop`"
        )
        assert lines[3] == "  [x.orders.billing]  db.example:5432  stand from the connection name"
        assert lines[4] == "1 passwords go into the password store (the memory of the tests)"
        assert lines[5:] == [
            "left out: 1",
            "  test: Заказы  no stand: the pattern matched nothing, and the name has no Latin letters to be one",
        ]
        assert "s3cret" not in "\n".join(lines)


BILLING = ("db.example", "5432", "orders", "billing")


class Sealed(Memory):
    """A password store that cannot be written to."""

    def write(self, _text: str) -> None:
        raise passwords.PasswordStoreError("sealed")


class TestWrite:
    """What the import writes: the registry file, and the passwords into the password store (ADR 0012)."""

    def test_the_passwords_go_into_the_store_and_the_registry_is_a_file_of_its_own(self, tmp_path: Path) -> None:
        registry_file = tmp_path / "pg-explorer-mcp" / "stands.conf"
        odd = connection(name="ift1 orders", host="ift1-db", password="p:w\\d")  # noqa: S106
        result = plan([connection(), odd], PATTERN)
        memory = Memory()
        lines = write(result, registry_file, Passwords(memory))
        assert lines == [
            f"written {registry_file}",
            "2 passwords are in the password store (the memory of the tests)",
        ]
        assert memory.text == (
            line_of(BILLING, "s3cret") + "\n" + line_of(("ift1-db", "5432", "orders", "billing"), "p:w\\d") + "\n"
        )
        text = registry_file.read_text(encoding="utf-8")
        assert "[dev7.orders.billing]\nhost=db.example\n" in text
        assert "[ift1.orders.billing]\nhost=ift1-db\n" in text
        assert "Passwords belong in the password store." in text
        assert "s3cret" not in text  # the registry holds no password, ever
        assert "password=" not in text
        if sys.platform != "win32":
            assert stat.S_IMODE(registry_file.stat().st_mode) == 0o600
        registry = load_registry({"PG_EXPLORER_MCP_STANDS": "*"}, [registry_file])
        assert registry is not None
        assert [target.name for target in registry.targets] == ["dev7.orders.billing", "ift1.orders.billing"]
        assert [child.name for child in tmp_path.iterdir()] == ["pg-explorer-mcp"]  # and no file of passwords

    def test_a_stand_with_several_hosts_gets_a_password_of_its_own_per_host(self, tmp_path: Path) -> None:
        registry_file = tmp_path / "stands.conf"
        memory = Memory()
        write(plan([connection(host="h1,h2", port="6544,6545")], PATTERN), registry_file, Passwords(memory))
        assert "[dev7.orders.billing]\nhost=h1,h2\nport=6544,6545\n" in registry_file.read_text(encoding="utf-8")
        assert memory.text == (
            line_of(("h1", "6544", "orders", "billing"), "s3cret")
            + "\n"
            + line_of(("h2", "6545", "orders", "billing"), "s3cret")
            + "\n"
        )

    def test_adds_to_what_is_there_and_keeps_a_dated_copy_of_the_registry(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(user_files, "_now", lambda: "20261023-120000")
        registry_file = tmp_path / "stands.conf"
        before = "[dev1.orders.billing]\nhost=old-db\n\n[reports]\nhost=rep\n"
        registry_file.write_text(before, encoding="utf-8")
        memory = Memory()
        other = line_of(("other", "5432", "*", "me"), "keep") + "\n"
        memory.text = line_of(BILLING, "old") + "\n" + other
        lines = write(plan([connection()], PATTERN), registry_file, Passwords(memory))
        backup = tmp_path / "stands.conf.bak-20261023-120000"
        assert lines == [
            f"written {registry_file}; the old file is kept as {backup}",
            "1 passwords are in the password store (the memory of the tests)",
        ]
        text = registry_file.read_text(encoding="utf-8")
        assert "[dev1.orders.billing]\nhost=old-db\n" in text
        assert "[reports]\nhost=rep\n" in text
        assert "[dev7.orders.billing]\nhost=db.example\n" in text
        assert memory.text == line_of(BILLING, "s3cret") + "\n" + other  # the other login's line stays
        assert backup.read_text(encoding="utf-8") == before
        if sys.platform != "win32":
            assert stat.S_IMODE(backup.stat().st_mode) == 0o600

    def test_prune_replaces_the_registry_but_never_the_passwords(self, tmp_path: Path) -> None:
        registry_file = tmp_path / "stands.conf"
        registry_file.write_text("[dev1.orders.billing]\nhost=old-db\n", encoding="utf-8")
        memory = Memory()
        other = line_of(("other", "5432", "*", "me"), "keep") + "\n"
        memory.text = other
        write(plan([connection()], PATTERN), registry_file, Passwords(memory), prune=True)
        assert "dev1" not in registry_file.read_text(encoding="utf-8")
        assert memory.text == other + line_of(BILLING, "s3cret") + "\n"

    def test_a_registry_that_cannot_be_written_leaves_it_unwritten_and_the_store_untouched(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        registry_file = tmp_path / "stands.conf"

        def refused(*_args: object, **_options: object) -> None:
            raise PermissionError(13, "Permission denied", str(tmp_path))  # a folder that cannot be written

        monkeypatch.setattr("tempfile.mkstemp", refused)
        memory = Memory()
        with pytest.raises(ImportRefusedError, match="Nothing was changed"):
            write(plan([connection()], PATTERN), registry_file, Passwords(memory))
        assert not registry_file.exists()
        assert list(tmp_path.iterdir()) == []  # and no waiting text was left behind
        assert (memory.text, memory.readings) == ("", 0)

    def test_a_registry_that_cannot_be_replaced_stays_as_it_was_and_the_store_untouched(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        registry_file = tmp_path / "stands.conf"
        registry_file.write_text("[dev1.orders.billing]\nhost=old-db\n", encoding="utf-8")
        real_registry = registry_file.resolve()
        replace = Path.replace

        def busy(self: Path, target: Path) -> Path:
            if Path(target) == real_registry and user_files.NEW in self.name:
                raise PermissionError("the file is in use")
            return replace(self, target)

        monkeypatch.setattr(Path, "replace", busy)
        memory = Memory()
        with pytest.raises(ImportRefusedError) as caught:
            write(plan([connection()], PATTERN), registry_file, Passwords(memory))
        assert str(caught.value) == f"cannot replace {registry_file}: the file is in use. It is left as it was."
        assert registry_file.read_text(encoding="utf-8") == "[dev1.orders.billing]\nhost=old-db\n"
        assert sorted(child.name for child in tmp_path.iterdir()) == ["stands.conf"]
        assert (memory.text, memory.readings) == ("", 0)

    def test_when_the_passwords_cannot_be_kept_the_registry_goes_back_to_what_it_was(self, tmp_path: Path) -> None:
        registry_file = tmp_path / "stands.conf"
        before = "[dev1.orders.billing]\nhost=old-db\n"
        registry_file.write_text(before, encoding="utf-8")
        with pytest.raises(ImportRefusedError) as caught:
            write(plan([connection()], PATTERN), registry_file, Passwords(Sealed()))
        assert str(caught.value) == (
            "the passwords did not go into the password store (sealed), and the registry is as it was: "
            "nothing was written"
        )
        assert registry_file.read_text(encoding="utf-8") == before
        assert [child.name for child in tmp_path.iterdir()] == ["stands.conf"]  # the dated copy went back too

    def test_a_first_registry_is_taken_away_when_the_passwords_cannot_be_kept(self, tmp_path: Path) -> None:
        registry_file = tmp_path / "stands.conf"
        with pytest.raises(ImportRefusedError, match="nothing was written"):
            write(plan([connection()], PATTERN), registry_file, Passwords(Sealed()))
        assert not registry_file.exists()

    def test_where_there_is_no_password_store_an_import_with_passwords_is_refused_before_anything_is_written(
        self, tmp_path: Path
    ) -> None:
        registry_file = tmp_path / "stands.conf"
        with pytest.raises(ImportRefusedError, match="the passwords of the import would go nowhere"):
            write(plan([connection()], PATTERN), registry_file, None)
        assert not registry_file.exists()

    def test_where_there_is_no_password_store_an_import_without_passwords_needs_none(self, tmp_path: Path) -> None:
        registry_file = tmp_path / "stands.conf"
        lines = write(plan([connection(password=None)], PATTERN), registry_file, None)
        assert lines == [f"written {registry_file}"]
        assert preview(plan([connection(password=None)], PATTERN), registry_file, None)[1] == (
            "  [dev7.orders.billing]  db.example:5432  no saved password: put it in with "
            "`python3 install.py password --stand dev7 --schema billing`"
        )

    def test_a_registry_that_cannot_be_read_refuses_the_import(self, tmp_path: Path) -> None:
        registry_file = tmp_path / "stands.conf"
        kept = b"[dev1.orders.billing]\nhost=caf\xe9-db\n"
        registry_file.write_bytes(kept)
        memory = Memory()
        with pytest.raises(ImportRefusedError, match=re.escape(f"cannot read {registry_file}")):
            write(plan([connection()], PATTERN), registry_file, Passwords(memory))
        assert registry_file.read_bytes() == kept
        assert (memory.text, memory.readings) == ("", 0)

    def test_a_pruned_registry_is_replaced_without_being_read(self, tmp_path: Path) -> None:
        registry_file = tmp_path / "stands.conf"
        registry_file.write_bytes(b"[dev1.orders.billing]\nhost=caf\xe9-db\n")
        write(plan([connection()], PATTERN), registry_file, store(), prune=True)
        assert "[dev7.orders.billing]" in registry_file.read_text(encoding="utf-8")

    def test_two_imports_within_a_second_keep_both_copies(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(user_files, "_now", lambda: "20261023-120000")
        registry_file = tmp_path / "stands.conf"
        for password in ("first", "second", "third"):
            write(plan([connection(password=password)], PATTERN), registry_file, store())
        first, second = (tmp_path / f"stands.conf.bak-20261023-120000{suffix}" for suffix in ("", "-2"))
        written = registry_file.read_text(encoding="utf-8")
        assert (first.read_text(encoding="utf-8"), second.read_text(encoding="utf-8")) == (written, written)

    def test_nothing_to_write_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ImportRefusedError, match="nothing to import"):
            write(plan([], PATTERN), tmp_path / "stands.conf", store())

    def test_the_preview_names_the_database_when_the_schema_repeats_on_a_stand(self, tmp_path: Path) -> None:
        result = plan(
            [connection(database="orders", password=None), connection(database="archive", password=None)],
            PATTERN,
        )
        lines = preview(result, tmp_path / "stands.conf", store())
        notes = [line.split("  ")[-1] for line in lines if line.startswith("  [")]
        assert notes == [
            "no saved password: put it in with `python3 install.py password --stand dev7 --schema billing "
            "--database orders`",
            "no saved password: put it in with `python3 install.py password --stand dev7 --schema billing "
            "--database archive`",
        ]


def test_the_registry_text_sorts_stands_naturally(tmp_path: Path) -> None:
    result = plan(
        [connection(name=f"orders on {stand}", host=f"{stand}-db") for stand in ("dev10", "dev2", "ift1")], PATTERN
    )
    write(result, tmp_path / "stands.conf", store())
    names = re.findall(r"^\[(.+)\]$", (tmp_path / "stands.conf").read_text(encoding="utf-8"), re.MULTILINE)
    assert names == ["dev2.orders.billing", "dev10.orders.billing", "ift1.orders.billing"]
