"""The password store of Windows (ADR 0012): a file under %APPDATA% sealed by DPAPI for the account."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pg_explorer_mcp import passwords
from pg_explorer_mcp.passwords import (
    STORE,
    DpapiFile,
    PasswordStoreError,
    line_of,
    lookup,
)
from tests.passwords_helpers import LOGIN


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows'")
class TestDpapiFile:
    def test_nothing_is_stored_yet(self, tmp_path: Path) -> None:
        assert DpapiFile(tmp_path / "passwords").read() == ""

    def test_what_is_written_is_read_back_by_another_store_over_the_same_file(self, tmp_path: Path) -> None:
        path = tmp_path / "deep" / "passwords"
        lines = "db.example:5432:orders:billing:секрет\n*:*:*:billing:st\\:ar\n"
        DpapiFile(path).write(lines)
        assert DpapiFile(path).read() == lines

    def test_the_file_holds_nothing_in_the_clear(self, tmp_path: Path) -> None:
        path = tmp_path / "passwords"
        DpapiFile(path).write(line_of(LOGIN, "s3cret") + "\n")
        raw = path.read_bytes()
        assert not any(word in raw for word in (b"s3cret", b"db.example", b"orders", b"billing"))
        assert DpapiFile(path).label == f"the file {path}, sealed by DPAPI for this Windows account"

    def test_a_file_that_is_not_ours_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "passwords"
        path.write_bytes(b"written by someone else")
        with pytest.raises(PasswordStoreError, match="cannot be read or written"):
            DpapiFile(path).read()

    def test_the_old_file_stays_as_a_dated_copy_that_opens_the_same_way(self, tmp_path: Path) -> None:
        path = tmp_path / "passwords"
        DpapiFile(path).write("one\n")
        DpapiFile(path).write("two\n")
        [backup] = tmp_path.glob("passwords.bak-*")
        assert DpapiFile(backup).read() == "one\n"

    def test_the_store_of_the_system_is_found_again_by_the_next_process(self, tmp_path: Path) -> None:
        env = {"APPDATA": str(tmp_path)}
        first = passwords.system(env)
        assert isinstance(first, DpapiFile)
        passwords.use(first)
        passwords.current(env).put({LOGIN: "s3cret"})  # type: ignore[union-attr]
        passwords.use(passwords.system(env))  # what a server started later decides
        assert lookup({}, "db.example", 5432, "orders", "billing") == ("s3cret", STORE)


# The keyring tool as the tests need it: the same arguments and exit codes, the items in a file next to it,
# and the same limit of 8 KiB on the secret it reads.
