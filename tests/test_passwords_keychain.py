"""The password store of macOS (ADR 0012): the Keychain through the security tool — and the login keychain of
this Mac, tried when PG_EXPLORER_MCP_TEST_KEYCHAIN=1 asks for it, on a record of the test's own that it deletes."""

from __future__ import annotations

import base64
import json
import os
import sys
import traceback
from pathlib import Path

import pytest

from pg_explorer_mcp import passwords
from pg_explorer_mcp.passwords import (
    Keychain,
    PasswordStoreError,
    line_of,
)
from tests.passwords_helpers import LOGIN

KEYCHAIN_TEST = "PG_EXPLORER_MCP_TEST_KEYCHAIN"


FAKE_TOOL = """
import json
import sys
import time
from pathlib import Path

here = Path(__file__).parent
state, calls = here / "state.json", here / "calls.log"
args = sys.argv[1:]
with calls.open("a") as noted:
    noted.write(json.dumps(args) + "\\n")
data = json.loads(state.read_text()) if state.exists() else {}
if "sleep" in data:
    time.sleep(data["sleep"])
if args[0] == "find-generic-password":
    if data.get("locked"):
        sys.stderr.write("security: SecKeychainSearchCopyNext: User interaction is not allowed.")
        sys.exit(36)
    record = data.get(args[args.index("-s") + 1] + "/" + args[args.index("-a") + 1])
    if record is None:
        sys.stderr.write("security: SecKeychainSearchCopyNext: The specified item could not be found.")
        sys.exit(44)
    print(record)
elif args[0] == "add-generic-password":
    if data.get("refuse"):
        sys.stderr.write("security: SecKeychainAddGenericPassword: The user name or passphrase is not correct.")
        sys.exit(36)
    data[args[args.index("-s") + 1] + "/" + args[args.index("-a") + 1]] = args[args.index("-w") + 1]
    state.write_text(json.dumps(data))
elif args[0] == "delete-generic-password":
    data.pop(args[args.index("-s") + 1] + "/" + args[args.index("-a") + 1], None)
    state.write_text(json.dumps(data))
else:
    sys.exit(1)
"""


class TestKeychain:
    @pytest.fixture
    def folder(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        """A keychain whose tool is the script: it answers as the security tool does, from files in the folder."""
        script = tmp_path / "security.py"
        script.write_text(FAKE_TOOL, encoding="utf-8")
        monkeypatch.setattr(passwords, "_command", lambda *args: [sys.executable, str(script), *args])
        return tmp_path

    @staticmethod
    def records(folder: Path) -> dict[str, str]:
        loaded = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        assert isinstance(loaded, dict)
        return loaded

    @pytest.mark.usefixtures("folder")
    def test_nothing_is_stored_yet(self) -> None:
        assert Keychain().read() == ""

    @pytest.mark.usefixtures("folder")
    def test_what_is_written_is_read_back_with_every_line_and_letter(self) -> None:
        keychain = Keychain()
        keychain.write("db.example:5432:orders:billing:секрет\n*:*:*:billing:st\\:ar\n")
        assert keychain.read() == "db.example:5432:orders:billing:секрет\n*:*:*:billing:st\\:ar\n"

    def test_the_record_reaches_the_tool_on_one_base64_line_never_in_the_clear(self, folder: Path) -> None:
        Keychain().write("db.example:5432:orders:billing:s3cret\n")
        [record] = self.records(folder).values()
        assert "\n" not in record
        assert "s3cret" not in record
        assert base64.b64decode(record) == b"db.example:5432:orders:billing:s3cret\n"

    def test_the_tool_is_asked_by_our_service_and_account_without_a_terminal(self, folder: Path) -> None:
        Keychain().read()
        Keychain().write("x")
        asked = [json.loads(line) for line in (folder / "calls.log").read_text(encoding="utf-8").splitlines()]
        assert asked[0] == ["find-generic-password", "-s", "pg-explorer-mcp", "-a", "passwords", "-w"]
        assert asked[1][:5] == ["add-generic-password", "-U", "-s", "pg-explorer-mcp", "-a"]

    def test_a_locked_keychain_refuses_and_the_refusal_names_no_password(self, folder: Path) -> None:
        (folder / "state.json").write_text(json.dumps({"refuse": True}), encoding="utf-8")
        with pytest.raises(PasswordStoreError) as caught:
            Keychain().write("db.example:5432:orders:billing:s3cret\n")
        assert "did not answer" in str(caught.value)
        assert "s3cret" not in str(caught.value)

    def test_a_locked_keychain_cannot_be_read_and_the_error_says_why(self, folder: Path) -> None:
        (folder / "state.json").write_text(json.dumps({"locked": True}), encoding="utf-8")
        with pytest.raises(PasswordStoreError, match="did not answer: security: SecKeychainSearchCopyNext"):
            Keychain().read()

    def test_another_record_under_our_name_is_refused(self, folder: Path) -> None:
        (folder / "state.json").write_text(
            json.dumps({"pg-explorer-mcp/passwords": "not the server's"}), encoding="utf-8"
        )
        with pytest.raises(PasswordStoreError, match="another record under pg-explorer-mcp/passwords"):
            Keychain().read()

    def test_a_record_that_is_not_our_text_is_refused(self, folder: Path) -> None:
        not_text = base64.b64encode(b"\xff\xfe").decode("ascii")
        (folder / "state.json").write_text(json.dumps({"pg-explorer-mcp/passwords": not_text}), encoding="utf-8")
        with pytest.raises(PasswordStoreError, match="another record under pg-explorer-mcp/passwords"):
            Keychain().read()

    def test_a_tool_that_does_not_answer_in_time_is_refused(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (folder / "state.json").write_text(json.dumps({"sleep": 5}), encoding="utf-8")
        monkeypatch.setattr(passwords, "TOOL_TIMEOUT_S", 0.5)
        with pytest.raises(PasswordStoreError, match=r"did not answer in time \(reading the record, 0\.5 s\)"):
            Keychain().read()

    def test_a_writing_that_times_out_is_told_without_the_record(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The exception of a timeout quotes the whole command, and the command of a writing carries the record."""
        (folder / "state.json").write_text(json.dumps({"sleep": 5}), encoding="utf-8")
        monkeypatch.setattr(passwords, "TOOL_TIMEOUT_S", 0.5)
        record = line_of(LOGIN, "s3cret")
        with pytest.raises(PasswordStoreError) as caught:
            Keychain().write(record + "\n")
        assert "did not answer in time (writing the record, 0.5 s)" in str(caught.value)
        told = "".join(traceback.format_exception(caught.type, caught.value, caught.tb))
        assert (caught.value.__cause__, caught.value.__context__) == (None, None)  # the tool's exception is not chained
        # The values of the run alone: a traceback quotes the lines of the source, the literals of ours included.
        quoted = base64.b64encode((record + "\n").encode("utf-8")).decode("ascii")
        for value in ("s3cret", quoted, str(folder / "security.py"), "timed out after"):
            assert value not in str(caught.value)
            assert value not in told

    def test_a_tool_that_cannot_be_started_is_refused(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(passwords, "_command", lambda *_args: [str(tmp_path / "no-such-tool")])
        with pytest.raises(PasswordStoreError, match=r"could not be started \(reading the record\)") as caught:
            Keychain().read()
        assert str(tmp_path / "no-such-tool") not in str(caught.value)

    def test_forget_removes_the_record(self, folder: Path) -> None:
        keychain = Keychain()
        keychain.write("x")
        keychain.forget()
        assert keychain.read() == ""
        assert self.records(folder) == {}

    def test_the_record_of_the_tests_is_found_under_its_own_name(self, folder: Path) -> None:
        Keychain("pg-explorer-mcp-test", "test").write("x")
        assert self.records(folder) == {"pg-explorer-mcp-test/test": "eA=="}


@pytest.mark.skipif(
    sys.platform != "darwin" or os.environ.get(KEYCHAIN_TEST) != "1",
    reason=f"the login keychain of a Mac, when {KEYCHAIN_TEST}=1 asks for it",
)
def test_the_login_keychain_of_this_mac_keeps_a_record_without_a_dialog() -> None:
    """On a record of the test's own, deleted afterwards: the user's own record is never touched."""
    keychain = Keychain(f"pg-explorer-mcp-test-{os.getpid()}", "passwords")
    try:
        keychain.write("db.example:5432:orders:billing:секрет\n")
        assert keychain.read() == "db.example:5432:orders:billing:секрет\n"
    finally:
        keychain.forget()
    assert keychain.read() == ""
