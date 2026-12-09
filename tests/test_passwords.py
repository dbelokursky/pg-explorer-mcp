"""The password store of a Linux desktop (ADR 0012): Secret Service through secret-tool, the record in parts
under a generation of its own — and the real keyring of this machine, tried when PG_EXPLORER_MCP_TEST_KEYRING=1
asks for it, on a record of the test's own that it deletes.

The file keeps the broad name for CI: the job `password store (Linux keyring)` of tests.yml runs
`pytest tests/test_passwords.py` against gnome-keyring, and the night run takes that command from main. So the
test of the real keyring stays here. The rest of the store's tests: test_passwords_lines.py (the lines of the
password file and where a password is taken from), test_passwords_store.py (the store in front of them, and which
store a system has), test_passwords_status.py (what status says), test_passwords_keychain.py (the Keychain of
macOS), test_passwords_dpapi.py (the file of Windows sealed by DPAPI)."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import sys
import traceback
from pathlib import Path

import pytest

from pg_explorer_mcp import passwords
from pg_explorer_mcp.passwords import (
    PasswordStoreError,
    SecretService,
    line_of,
)
from tests.passwords_helpers import LOGIN

FAKE_KEYRING = """
import json
import sys
import time
from pathlib import Path

here = Path(__file__).parent
state, calls, flags = here / "items.json", here / "calls.log", here / "flags.json"
args = sys.argv[1:]
secret = sys.stdin.read()
items = json.loads(state.read_text()) if state.exists() else {}
extra = json.loads(flags.read_text()) if flags.exists() else {}
with calls.open("a") as noted:
    noted.write(json.dumps([args, secret]) + "\\n")
if "sleep" in extra:
    time.sleep(extra["sleep"])
if extra.get("refuse"):
    sys.stderr.write("secret-tool: The name org.freedesktop.secrets was not provided by any .service files")
    sys.exit(1)
action, rest = args[0], args[1:]
if action == "store":
    rest = rest[1:]  # --label=...
attributes = dict(zip(rest[::2], rest[1::2]))
key = json.dumps(attributes, sort_keys=True)
# What a test makes fail once: the head of a writing, or the part of this number.
if action == "store" and extra.get("refuse_head") and "head" in attributes.values():
    extra["refuse_head"] -= 1
    flags.write_text(json.dumps(extra))
    sys.stderr.write("secret-tool: Cannot create item: the session was disconnected")
    sys.exit(1)
if action == "store" and "refuse_part" in extra and extra["refuse_part"] == attributes.get("part"):
    extra.pop("refuse_part")
    flags.write_text(json.dumps(extra))
    sys.stderr.write("secret-tool: Cannot create item: the session was disconnected")
    sys.exit(1)
if action == "lookup":
    if key not in items:
        sys.exit(1)
    sys.stdout.write(items[key] + ("\\n" if extra.get("newline") else ""))
elif action == "store":
    items[key] = secret.encode("utf-8")[:8192].decode("utf-8", "ignore")  # as the real one: 8 KiB at most
    state.write_text(json.dumps(items))
elif action == "clear":
    def matches(kept):
        have = json.loads(kept)
        return all(have.get(name) == value for name, value in attributes.items())

    matching = [kept for kept in items if matches(kept)]
    for kept in matching:
        del items[kept]
    state.write_text(json.dumps(items))
    sys.exit(0 if matching else 1)
else:
    sys.exit(1)
"""


def items_of(folder: Path) -> dict[str, str]:
    """The items of the fake keyring: their attributes as a sorted JSON key, and the secret."""
    items = json.loads((folder / "items.json").read_text(encoding="utf-8"))
    assert isinstance(items, dict)
    return items


def calls_of(folder: Path) -> list[tuple[list[str], str]]:
    """What the fake keyring was asked, in order: the arguments, and the secret on its input."""
    asked = []
    for line in (folder / "calls.log").read_text(encoding="utf-8").splitlines():
        arguments, secret = json.loads(line)
        asked.append((arguments, secret))
    return asked


def generations_of(folder: Path) -> set[str]:
    """The generations the items of the fake keyring lie under."""
    return {json.loads(key)["generation"] for key in items_of(folder) if "generation" in json.loads(key)}


def head_of(folder: Path) -> str:
    """What the head of the fake keyring says."""
    [item] = [value for key, value in items_of(folder).items() if json.loads(key).get("kind") == "head"]
    return base64.b64decode(item).decode("utf-8")


def item_key(**attributes: str) -> str:
    """The key of an item in the fake keyring: its attributes."""
    return json.dumps(attributes, sort_keys=True)


def sealed(text: str) -> str:
    """A secret as the fake keyring keeps it: what the store gives it on its input."""
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


class TestSecretService:
    """secret-tool reads 8 KiB at most: the record lies in the keyring as parts, under a generation (ADR 0012)."""

    BIG = "".join(line_of((f"host{n}", "5432", "orders", "billing"), f"пароль-{n}") + "\n" for n in range(700))

    @pytest.fixture
    def folder(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        """A keyring whose tool is the script: it answers as secret-tool does, from files in the folder."""
        script = tmp_path / "secret-tool.py"
        script.write_text(FAKE_KEYRING, encoding="utf-8")
        monkeypatch.setattr(passwords, "_keyring_command", lambda _tool, *args: [sys.executable, str(script), *args])
        return tmp_path

    @pytest.mark.usefixtures("folder")
    def test_nothing_is_stored_yet(self) -> None:
        assert SecretService().read() == ""

    @pytest.mark.usefixtures("folder")
    def test_what_is_written_is_read_back_by_another_store(self) -> None:
        record = line_of(LOGIN, "секрет") + "\n"
        SecretService().write(record)
        assert SecretService().read() == record

    def test_a_long_record_lies_in_parts_the_tool_takes_whole(self, folder: Path) -> None:
        assert len(self.BIG.encode("utf-8")) > 3 * passwords.PART_BYTES
        SecretService().write(self.BIG)
        assert SecretService().read() == self.BIG  # a part too long would come back cut
        stored = [secret for args, secret in calls_of(folder) if args[0] == "store"]
        assert max(len(secret) for secret in stored) <= 8192
        assert sum("part" in args for args, _ in calls_of(folder) if args[0] == "store") >= 3

    def test_the_head_goes_in_last_and_names_the_generation_and_its_parts(self, folder: Path) -> None:
        SecretService().write("one\n" * 5000)
        stores = [args for args, _ in calls_of(folder) if args[0] == "store"]
        assert stores[-1][-2:] == ["kind", "head"]
        number = sum("part" in args for args in stores)
        assert re.fullmatch(rf"1-[0-9a-f]{{8}}:{number}", head_of(folder))  # the writing, a name of its own, the count

    def test_a_second_writing_makes_a_new_generation_and_clears_the_old_one(self, folder: Path) -> None:
        SecretService().write("one\n" * 5000)
        first = passwords._head(head_of(folder)).generation
        SecretService().write("two\n")
        assert SecretService().read() == "two\n"
        [second] = generations_of(folder)
        assert second != first
        assert second.startswith("2-")
        heads = [key for key in items_of(folder) if json.loads(key).get("kind") == "head"]
        assert len(heads) == 1  # the tool updates the item of the same attributes and makes no duplicate

    def test_the_secret_goes_in_on_the_input_and_never_as_an_argument(self, folder: Path) -> None:
        SecretService().write(line_of(LOGIN, "s3cret") + "\n")
        for args, _secret in calls_of(folder):
            assert "s3cret" not in " ".join(args)
        given = [secret for args, secret in calls_of(folder) if args[0] == "store"]
        assert any("s3cret" in base64.b64decode(secret).decode("utf-8") for secret in given)

    def test_a_tool_that_ends_the_secret_with_a_line_end_is_understood(self, folder: Path) -> None:
        (folder / "flags.json").write_text(json.dumps({"newline": True}), encoding="utf-8")
        SecretService().write("one\ntwo\n")
        assert SecretService().read() == "one\ntwo\n"

    def test_a_keyring_that_refuses_is_an_error_that_names_no_password(self, folder: Path) -> None:
        (folder / "flags.json").write_text(json.dumps({"refuse": True}), encoding="utf-8")
        with pytest.raises(PasswordStoreError) as caught:
            SecretService().write(line_of(LOGIN, "s3cret") + "\n")
        assert "did not answer" in str(caught.value)
        assert "s3cret" not in str(caught.value)

    def test_a_tool_that_does_not_answer_in_time_is_refused(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (folder / "flags.json").write_text(json.dumps({"sleep": 5}), encoding="utf-8")
        monkeypatch.setattr(passwords, "TOOL_TIMEOUT_S", 0.5)
        with pytest.raises(PasswordStoreError, match=r"did not answer in time \(reading the record, 0\.5 s\)"):
            SecretService().read()

    def test_a_failure_of_the_tool_is_told_without_its_command(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """What is told of the tool's own exception holds its command: told is the operation and the cause alone."""
        (folder / "flags.json").write_text(json.dumps({"sleep": 5}), encoding="utf-8")
        monkeypatch.setattr(passwords, "TOOL_TIMEOUT_S", 0.5)
        with pytest.raises(PasswordStoreError) as caught:
            SecretService().write(line_of(LOGIN, "s3cret") + "\n")
        assert "did not answer in time (writing the record, 0.5 s)" in str(caught.value)
        assert (caught.value.__cause__, caught.value.__context__) == (None, None)
        told = "".join(traceback.format_exception(caught.type, caught.value, caught.tb))
        assert told.count("Traceback (most recent call last)") == 1  # nothing of the tool's exception is chained
        assert "secret-tool" not in told

    def test_a_head_that_is_not_a_number_is_another_record(self, folder: Path) -> None:
        head = json.dumps({"account": "passwords", "kind": "head", "service": "pg-explorer-mcp"}, sort_keys=True)
        (folder / "items.json").write_text(json.dumps({head: "not the server's"}), encoding="utf-8")
        with pytest.raises(PasswordStoreError, match="another record under pg-explorer-mcp/passwords"):
            SecretService().read()

    def test_a_head_without_its_parts_is_an_error_not_an_empty_record(self, folder: Path) -> None:
        SecretService().write("one\n")
        items = {key: value for key, value in items_of(folder).items() if "part" not in json.loads(key)}
        (folder / "items.json").write_text(json.dumps(items), encoding="utf-8")
        with pytest.raises(PasswordStoreError, match=r"names generation 1-[0-9a-f]{8}:1 and has no parts"):
            SecretService().read()

    def test_a_part_that_is_gone_is_an_error_not_a_shorter_record(self, folder: Path) -> None:
        SecretService().write(self.BIG)
        kept = {key: value for key, value in items_of(folder).items() if json.loads(key).get("part") != "1"}
        (folder / "items.json").write_text(json.dumps(kept), encoding="utf-8")
        parts = len([key for key in items_of(folder) if "part" in json.loads(key)]) + 1
        with pytest.raises(
            PasswordStoreError, match=rf"names generation 1-[0-9a-f]{{8}}:{parts} and has 1 of its {parts}"
        ):
            SecretService().read()

    def test_a_writing_tried_again_after_a_failure_meets_nothing_of_the_failed_one(self, folder: Path) -> None:
        """A failed writing left no head, so the next one takes its number: its parts must not lie under its name."""
        (folder / "flags.json").write_text(json.dumps({"refuse_head": 1}), encoding="utf-8")
        with pytest.raises(PasswordStoreError, match="did not answer"):
            SecretService().write(self.BIG)  # every part went in, the head did not
        SecretService().write("two\n")
        assert SecretService().read() == "two\n"
        assert len(generations_of(folder)) == 2  # the failed one's parts are a leftover nobody names

    def test_two_writings_that_find_the_same_head_do_not_share_a_generation(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Two commands writing at once both read the head that was: their parts must not share a name."""
        find = SecretService._item

        def item(_self: SecretService, *attributes: tuple[str, str], operation: str) -> str | None:
            return None if attributes == (("kind", "head"),) else find(_self, *attributes, operation=operation)

        monkeypatch.setattr(SecretService, "_item", item)
        SecretService().write("one\n" * 5000)
        SecretService().write("two\n" * 5000)
        assert len(generations_of(folder)) == 2

    def test_the_parts_of_a_writing_that_cannot_finish_are_taken_away(self, folder: Path) -> None:
        SecretService().write("before\n")
        (folder / "flags.json").write_text(json.dumps({"refuse_part": "2"}), encoding="utf-8")
        with pytest.raises(PasswordStoreError, match="did not answer"):
            SecretService().write(self.BIG)
        assert SecretService().read() == "before\n"  # the record is as it was
        assert len(generations_of(folder)) == 1  # and nothing is left of the writing that failed

    def test_a_record_from_before_the_count_was_kept_is_read_and_then_written_afresh(self, folder: Path) -> None:
        ours = {"service": passwords.SERVICE, "account": passwords.ACCOUNT}
        (folder / "items.json").write_text(
            json.dumps(
                {
                    item_key(kind="head", **ours): sealed("7"),
                    item_key(generation="7", part="0", **ours): sealed("one\n"),
                    item_key(generation="7", part="1", **ours): sealed("two\n"),
                }
            ),
            encoding="utf-8",
        )
        assert SecretService().read() == "one\ntwo\n"
        SecretService().write("x")
        assert SecretService().read() == "x"
        [generation] = generations_of(folder)
        assert generation.startswith("8-")  # the parts of the old generation are gone, a new one is there
        assert head_of(folder) == f"{generation}:1"

    def test_a_record_rewritten_between_its_head_and_its_parts_is_read_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[tuple[tuple[str, str], ...]] = []

        def item(_self: SecretService, *attributes: tuple[str, str]) -> str | None:
            asked.append(attributes)
            if attributes == (("kind", "head"),):
                return "1" if asked.count(attributes) == 1 else "2"
            return "kept" if attributes[:2] == (("generation", "2"), ("part", "0")) else None

        monkeypatch.setattr(SecretService, "_item", item)
        assert SecretService().read() == "kept"

    def test_forget_removes_every_item(self, folder: Path) -> None:
        SecretService().write(self.BIG)
        SecretService().forget()
        assert (items_of(folder), SecretService().read()) == ({}, "")

    @pytest.mark.usefixtures("folder")
    def test_a_collection_named_is_an_option_of_the_store(self, folder: Path) -> None:
        SecretService(collection=SESSION_COLLECTION).write("one\n")
        store = next(args for args, _ in calls_of(folder) if args[0] == "store")
        assert store[store.index("--label=pg-explorer-mcp passwords") + 1] == f"--collection={SESSION_COLLECTION}"

    def test_the_label_names_the_record(self) -> None:
        label = "the keyring of the desktop, record pg-explorer-mcp/passwords (Secret Service)"
        assert SecretService().label == label


KEYRING_TEST = "PG_EXPLORER_MCP_TEST_KEYRING"
SESSION_COLLECTION = "/org/freedesktop/secrets/collection/session"


@pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("secret-tool") is None or os.environ.get(KEYRING_TEST) != "1",
    reason=f"the keyring of a Linux desktop, when {KEYRING_TEST}=1 asks for it and secret-tool is there",
)
def test_the_keyring_of_this_linux_keeps_the_record() -> None:
    """On a record of the test's own, deleted afterwards: the user's own record is never touched."""
    tool = shutil.which("secret-tool")
    assert tool is not None
    account = f"passwords-test-{os.getpid()}"
    record = "".join(line_of((f"host{n}", "5432", "orders", "billing"), f"пароль-{n}") + "\n" for n in range(700))

    def keyring() -> SecretService:
        # The session collection is always there. The login one is made by the login to the desktop,
        # which a machine without a desktop never went through.
        return SecretService(tool, passwords.SERVICE, account, SESSION_COLLECTION)

    try:
        keyring().write(record)
        assert keyring().read() == record
        keyring().write("one\n")
        assert keyring().read() == "one\n"  # the head updated in place, not duplicated
    finally:
        keyring().forget()
    assert keyring().read() == ""
