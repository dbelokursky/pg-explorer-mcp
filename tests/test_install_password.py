"""install.py password: reading and moving the passwords of the registry into the store of the system (ADR 0012)."""

from __future__ import annotations

import getpass
import subprocess
import sys
from pathlib import Path

import pytest

import install
from pg_explorer_mcp import passwords, user_files
from pg_explorer_mcp.stands import registry_files
from tests.helpers import ROOT, Memory
from tests.install_helpers import (
    HOLDER,
    lock_is_held_by_the_command,
    stands_home,
)


@pytest.mark.usefixtures("shell")
class TestPassword:
    """`install.py password` (ADR 0012): the typed password goes into the store, and nowhere else."""

    LOGIN = "billing@db.example:5432/orders"

    @pytest.fixture
    def shell(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        """A terminal to type into, and a shell that names one database, whatever the machine's shell has."""
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
        monkeypatch.setenv("PG_EXPLORER_MCP_LANG", "en")
        # The command keeps its lock next to the registry: in a folder of the test's own, not the user's.
        monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
        for key in ("PGPORT", "PGPASSWORD"):
            monkeypatch.delenv(key, raising=False)
        monkeypatch.setenv("PGHOST", "db.example")
        monkeypatch.setenv("PGDATABASE", "orders")
        monkeypatch.setenv("PGUSER", "billing")

    @staticmethod
    def typed(monkeypatch: pytest.MonkeyPatch, *answers: str) -> None:
        given = iter(answers)
        monkeypatch.setattr(getpass, "getpass", lambda _prompt: next(given))

    def test_the_typed_password_goes_into_the_store_and_is_printed_nowhere(
        self, monkeypatch: pytest.MonkeyPatch, own_password_store: Memory, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self.typed(monkeypatch, "s3cret", "s3cret")
        assert install.main(["password"]) == 0
        assert own_password_store.text == "db.example:5432:orders:billing:s3cret\n"
        out = capsys.readouterr().out
        assert f"the password of {self.LOGIN} is in the password store (the memory of the tests)" in out
        assert "s3cret" not in out

    def test_two_different_entries_write_nothing(
        self, monkeypatch: pytest.MonkeyPatch, own_password_store: Memory, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self.typed(monkeypatch, "s3cret", "s3creT")
        assert install.main(["password"]) == 1
        assert (own_password_store.text, capsys.readouterr().out.strip()) == (
            "",
            "the two entries differ: nothing was written",
        )

    def test_an_empty_password_writes_nothing(
        self, monkeypatch: pytest.MonkeyPatch, own_password_store: Memory, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self.typed(monkeypatch, "", "")
        assert install.main(["password"]) == 1
        assert own_password_store.text == ""
        assert "the password is empty: nothing was written" in capsys.readouterr().out

    def test_without_a_terminal_it_asks_for_one(
        self, monkeypatch: pytest.MonkeyPatch, own_password_store: Memory, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
        assert install.main(["password"]) == 2
        assert "run it in a terminal, not through the agent" in capsys.readouterr().out
        assert own_password_store.text == ""

    def test_nothing_names_a_database(
        self, monkeypatch: pytest.MonkeyPatch, own_password_store: Memory, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.delenv("PGHOST")
        assert install.main(["password"]) == 2
        assert "name the login" in capsys.readouterr().out
        assert own_password_store.text == ""

    def test_the_options_name_the_login_and_each_host_gets_a_line_of_its_own(
        self, monkeypatch: pytest.MonkeyPatch, own_password_store: Memory
    ) -> None:
        self.typed(monkeypatch, "s3cret", "s3cret")
        options = ["--host", "h1,h2", "--port", "6544,6545", "--database", "d2", "--user", "u2"]
        assert install.main(["password", *options]) == 0
        assert own_password_store.text == "h1:6544:d2:u2:s3cret\nh2:6545:d2:u2:s3cret\n"

    @pytest.mark.usefixtures("own_password_store")
    def test_lang_is_taken_after_the_subcommand(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self.typed(monkeypatch, "s3cret", "s3cret")
        assert install.main(["password", "--lang", "ru"]) == 0  # argparse used to refuse the option there
        assert "лежит в хранилище паролей" in capsys.readouterr().out

    def test_move_says_so_when_the_password_file_cannot_be_replaced(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        own_password_store: Memory,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        passfile = tmp_path / "pgpass"
        before = "db.example:5432:orders:billing:m0ved-secret\n"
        passfile.write_text(before, encoding="utf-8")
        if sys.platform != "win32":
            passfile.chmod(0o600)  # as libpq, the reader wants the file for its owner alone
        monkeypatch.setenv("PGPASSFILE", str(passfile))

        def refuse(*_args: object, **_kwargs: object) -> Path:
            raise PermissionError("another process holds the file")

        monkeypatch.setattr(install, "place", refuse)
        assert install.main(["password", "--move"]) == 1
        out = capsys.readouterr().out
        assert f"cannot replace {passfile}" in out
        assert "Traceback" not in out
        assert own_password_store.text == "db.example:5432:orders:billing:m0ved-secret\n"  # in the store all the same
        assert passfile.read_text(encoding="utf-8") == before

    def test_a_stands_login_comes_from_the_registry(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        unreachable_env: dict[str, str],
        own_password_store: Memory,
    ) -> None:
        stands_home(monkeypatch, tmp_path, unreachable_env)
        monkeypatch.setenv("PG_EXPLORER_MCP_STANDS", "*")
        self.typed(monkeypatch, "s3cret", "s3cret")
        assert install.main(["password", "--stand", "dev7", "--schema", "billing"]) == 0
        assert own_password_store.text == "dev7-db.example:5432:orders:billing:s3cret\n"

    def test_a_stand_that_is_not_in_the_registry_is_refused(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        unreachable_env: dict[str, str],
        own_password_store: Memory,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        stands_home(monkeypatch, tmp_path, unreachable_env)
        monkeypatch.setenv("PG_EXPLORER_MCP_STANDS", "*")
        self.typed(monkeypatch, "s3cret", "s3cret")
        assert install.main(["password", "--stand", "dev9", "--schema", "billing"]) == 1
        assert "No stand 'dev9'" in capsys.readouterr().out
        assert own_password_store.text == ""

    def test_move_carries_the_password_over_and_drops_the_exact_line_only(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        own_password_store: Memory,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        passfile = tmp_path / "pgpass"
        # The line of this login comes first, as libpq reads the file: what is moved is what the server used.
        before = "# mine\ndb.example:5432:orders:billing:m0ved-secret\n*:*:*:billing:star\nother:5432:x:y:z\n"
        passfile.write_text(before, encoding="utf-8")
        if sys.platform != "win32":
            passfile.chmod(0o600)
        monkeypatch.setenv("PGPASSFILE", str(passfile))
        monkeypatch.setattr(getpass, "getpass", lambda _prompt: pytest.fail("nothing is typed"))
        assert install.main(["password", "--move"]) == 0
        assert own_password_store.text == "db.example:5432:orders:billing:m0ved-secret\n"
        assert passfile.read_text(encoding="utf-8") == "# mine\n*:*:*:billing:star\nother:5432:x:y:z\n"
        [backup] = tmp_path.glob("pgpass.bak-*")
        assert backup.read_text(encoding="utf-8") == before
        assert "1 line(s) of the password file moved into the password store" in capsys.readouterr().out

    def test_move_with_nothing_to_move_writes_nothing(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        own_password_store: Memory,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("PGPASSFILE", str(tmp_path / "pgpass"))
        assert install.main(["password", "--move"]) == 1
        assert (own_password_store.text, capsys.readouterr().out.strip()) == (
            "",
            f"the password file has no line for {self.LOGIN}: nothing to move",
        )

    @pytest.mark.skipif(sys.platform == "win32", reason="permission bits are a POSIX thing")
    def test_move_names_a_password_file_that_libpq_ignores_for_its_permissions(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        own_password_store: Memory,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The line is in the file, but with 0644 libpq reads none of it: saying "nothing to move" would
        send the user looking for a line that is right there."""
        passfile = tmp_path / "pgpass"
        passfile.write_text("db.example:5432:orders:billing:m0ved-secret\n", encoding="utf-8")
        passfile.chmod(0o644)
        monkeypatch.setenv("PGPASSFILE", str(passfile))
        assert install.main(["password", "--move"]) == 1
        out = capsys.readouterr().out
        assert f"chmod 600 {passfile}" in out
        assert "nothing to move" not in out
        assert own_password_store.text == ""

    def test_without_a_store_on_this_system_nothing_can_be_written(
        self, monkeypatch: pytest.MonkeyPatch, own_password_store: Memory, capsys: pytest.CaptureFixture[str]
    ) -> None:
        passwords.use(None)
        self.typed(monkeypatch, "s3cret", "s3cret")
        assert install.main(["password"]) == 1
        assert "no password store the server can use" in capsys.readouterr().out
        assert own_password_store.text == ""

    def test_a_stands_login_comes_from_the_registry_whatever_the_shell_says_of_stands(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        unreachable_env: dict[str, str],
        own_password_store: Memory,
    ) -> None:
        """PG_EXPLORER_MCP_STANDS is the agent's setting: the user who types --stand need not have it."""
        stands_home(monkeypatch, tmp_path, unreachable_env)
        monkeypatch.delenv("PG_EXPLORER_MCP_STANDS", raising=False)
        self.typed(monkeypatch, "s3cret", "s3cret")
        assert install.main(["password", "--stand", "dev7", "--schema", "billing"]) == 0
        assert own_password_store.text == "dev7-db.example:5432:orders:billing:s3cret\n"

    def test_a_section_with_a_dbname_keys_the_password_by_what_its_server_connects_to(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        unreachable_env: dict[str, str],
        own_password_store: Memory,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        stands_home(monkeypatch, tmp_path, unreachable_env)
        stands = tmp_path / "stands.conf"
        stands.write_text(
            "[dev7.orders.billing]\nhost=dev7-db.example\n\n"
            "[dev7.archive.billing]\nhost=dev7-db.example\ndbname=archive_ift\n",
            encoding="utf-8",
        )
        self.typed(monkeypatch, "s3cret", "s3cret")
        # The schema billing is in two databases of the stand: the registry wants to know which.
        assert install.main(["password", "--stand", "dev7", "--schema", "billing"]) == 1
        assert "in several databases" in capsys.readouterr().out
        assert install.main(["password", "--stand", "dev7", "--schema", "billing", "--database", "archive"]) == 0
        assert own_password_store.text == "dev7-db.example:5432:archive_ift:billing:s3cret\n"

    def test_the_lock_is_held_while_the_password_is_put_into_the_store_and_let_go_after(
        self, monkeypatch: pytest.MonkeyPatch, own_password_store: Memory
    ) -> None:
        """What the command reads and writes is one cycle, made under the lock of user_files (ADR 0012)."""
        put = passwords.Passwords.put
        held: list[bool] = []

        def putting(store: passwords.Passwords, found: dict[passwords.Login, str]) -> None:
            held.append(lock_is_held_by_the_command())
            put(store, found)

        monkeypatch.setattr(passwords.Passwords, "put", putting)
        self.typed(monkeypatch, "s3cret", "s3cret")
        assert not lock_is_held_by_the_command()
        assert install.main(["password"]) == 0
        assert held == [True]
        assert not lock_is_held_by_the_command()
        assert own_password_store.text == "db.example:5432:orders:billing:s3cret\n"

    def test_a_command_that_cannot_get_the_lock_in_time_writes_nothing_and_says_why(
        self,
        monkeypatch: pytest.MonkeyPatch,
        own_password_store: Memory,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setattr(user_files, "LOCK_TIMEOUT_S", 0.3)
        folder = registry_files(install.shell_env())[0].parent
        before = subprocess.Popen(  # another command, still writing
            [sys.executable, "-I", "-c", HOLDER, str(ROOT / "src"), str(folder)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            assert before.stdout is not None
            assert before.stdout.readline().strip() == "held"
            self.typed(monkeypatch, "s3cret", "s3cret")
            assert install.main(["password"]) == 1
            out = capsys.readouterr().out
            assert (
                "another command of pg-explorer-mcp is writing these files and did not finish in 0.3 seconds. "
                "Nothing was written: try again when it has."
            ) in out
            assert "s3cret" not in out
            assert own_password_store.text == ""
        finally:
            before.kill()
            before.wait(timeout=10)

    def test_without_a_store_on_linux_the_tool_to_install_is_named(
        self, monkeypatch: pytest.MonkeyPatch, own_password_store: Memory, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """There the desktop keyring is and its tool may not be; on macOS and Windows there is nothing to install."""
        monkeypatch.setattr(sys, "platform", "linux")
        passwords.use(None)
        self.typed(monkeypatch, "s3cret", "s3cret")
        assert install.main(["password"]) == 1
        out = capsys.readouterr().out
        assert "no password store the server can use" in out
        assert "install the secret-tool utility" in out
        assert own_password_store.text == ""

    @staticmethod
    def refusing(monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(_store: passwords.Passwords, _found: dict[passwords.Login, str]) -> None:
            raise passwords.PasswordStoreError("the keyring is sealed")

        monkeypatch.setattr(passwords.Passwords, "put", refuse)

    def test_a_store_that_refuses_is_reported_and_nothing_is_called_saved(
        self, monkeypatch: pytest.MonkeyPatch, own_password_store: Memory, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self.refusing(monkeypatch)
        self.typed(monkeypatch, "s3cret", "s3cret")
        assert install.main(["password"]) == 1
        out = capsys.readouterr().out
        assert "the keyring is sealed" in out
        assert "is in the password store" not in out
        assert own_password_store.text == ""

    def test_move_leaves_the_password_file_when_the_store_refuses(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        own_password_store: Memory,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        passfile = tmp_path / "pgpass"
        before = "db.example:5432:orders:billing:m0ved-secret\n"
        passfile.write_text(before, encoding="utf-8")
        if sys.platform != "win32":
            passfile.chmod(0o600)  # as libpq, the reader ignores a file others can read
        monkeypatch.setenv("PGPASSFILE", str(passfile))
        self.refusing(monkeypatch)
        assert install.main(["password", "--move"]) == 1
        assert "the keyring is sealed" in capsys.readouterr().out
        assert passfile.read_text(encoding="utf-8") == before  # the line stays: the store has nothing
        assert own_password_store.text == ""

    def test_move_keeps_a_file_whose_line_with_stars_serves_the_login(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        own_password_store: Memory,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A line with * may be the password of other logins too: the store wins from now on, and the line stays."""
        passfile = tmp_path / "pgpass"
        before = "*:*:*:billing:star\n"
        passfile.write_text(before, encoding="utf-8")
        if sys.platform != "win32":
            passfile.chmod(0o600)
        monkeypatch.setenv("PGPASSFILE", str(passfile))
        assert install.main(["password", "--move"]) == 0
        assert own_password_store.text == "db.example:5432:orders:billing:star\n"
        out = capsys.readouterr().out
        assert "moved into the password store" not in out
        assert passfile.read_text(encoding="utf-8") == before
        assert list(tmp_path.glob("pgpass.bak-*")) == []

    def test_move_says_so_when_the_password_file_cannot_be_read_after_the_saving(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        own_password_store: Memory,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The file is read once for the password and once more to drop the line: changed in between, it is
        left as it is."""
        passfile = tmp_path / "pgpass"
        passfile.write_text("db.example:5432:orders:billing:m0ved-secret\n", encoding="utf-8")
        if sys.platform != "win32":
            passfile.chmod(0o600)
        monkeypatch.setenv("PGPASSFILE", str(passfile))
        saved = install._saved

        def saving_then_changed(store: passwords.Passwords, found: dict[passwords.Login, str], named: str) -> int:
            code = saved(store, found, named)
            passfile.write_bytes(b"\xff\xfe\x00")  # rewritten by something else, in another encoding
            return code

        monkeypatch.setattr(install, "_saved", saving_then_changed)
        assert install.main(["password", "--move"]) == 1
        assert f"cannot read {passfile}" in capsys.readouterr().out
        assert own_password_store.text == "db.example:5432:orders:billing:m0ved-secret\n"  # in the store all the same


def test_the_switch_of_the_store_is_copied_into_the_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PG_EXPLORER_MCP_PASSWORD_STORE", "off")
    # The next line compares the name of a variable, not a password.
    assert install.server_entry()["env"]["PG_EXPLORER_MCP_PASSWORD_STORE"] == "off"  # noqa: S105


# --- one command at a time over the user's files (user_files.exclusive) ---
