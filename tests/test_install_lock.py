"""install.py and the lock of user_files.exclusive: two commands never write the same files at once (ADR 0011)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import install
from pg_explorer_mcp import clients, exports, imports, user_files
from pg_explorer_mcp.stands import registry_files
from tests.helpers import ROOT, Memory
from tests.install_helpers import (
    ENTRY,
    HOLDER,
    dbeaver_folder,
    isolated,
    lock_is_held_by_the_command,
    read,
    stands_home,
    use_env,
)


def test_import_write_holds_the_lock_while_it_reads_merges_and_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], own_password_store: Memory
) -> None:
    """Two imports at once would each write the registry from what they read before the other wrote."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    monkeypatch.setattr(install, "offer_export", lambda **_kwargs: None)
    write = imports.write
    held: list[bool] = []

    def writing(*args: object, **options: object) -> list[str]:
        held.append(lock_is_held_by_the_command())
        return write(*args, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(imports, "write", writing)
    argv = ["import", "dbeaver", "--workspace", str(dbeaver_folder(tmp_path)), "--write", "--lang", "en"]
    assert install.main(argv) == 0
    assert held == [True]
    assert not lock_is_held_by_the_command()
    assert own_password_store.text != ""  # the import itself went as it does


def test_export_write_holds_the_lock_from_the_reading_to_the_writing_and_a_preview_takes_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str]
) -> None:
    stands_home(monkeypatch, tmp_path, unreachable_env)
    prepare, write = exports.prepare, exports.write
    held: list[bool] = []

    def preparing(*args: object, **options: object) -> exports.Export:
        held.append(lock_is_held_by_the_command())  # the files it merges with are read under the lock too
        return prepare(*args, **options)  # type: ignore[arg-type]

    def writing(export: exports.Export) -> list[str]:
        held.append(lock_is_held_by_the_command())
        return write(export)

    monkeypatch.setattr(exports, "prepare", preparing)
    monkeypatch.setattr(exports, "write", writing)
    assert install.main(["export", "pg-service", "--write", "--lang", "en"]) == 0
    assert held == [True, True]
    assert not lock_is_held_by_the_command()
    held.clear()
    assert install.main(["export", "pg-service", "--lang", "en"]) == 0  # a preview writes nothing
    assert held == [False]


# --- the settings of the agents and editors: written as every user's file is, under the lock -------------------


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes are POSIX")
def test_a_writing_command_goes_on_where_the_lock_file_cannot_be_locked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str]
) -> None:
    """A FIFO named `lock` opens; whether the system locks it is its own (macOS refuses). The refusal came out of
    the command as a raw OSError, a traceback, though the files could be written."""
    pg_service = stands_home(monkeypatch, tmp_path, unreachable_env)
    folder = registry_files(install.shell_env())[0].parent
    folder.mkdir(parents=True, exist_ok=True)
    os.mkfifo(folder / user_files.LOCK)
    assert install.main(["export", "pg-service", "--write", "--lang", "en"]) == 0
    assert pg_service.exists()


def test_two_registrations_within_a_second_keep_both_copies(
    settings_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both copies used to take the name of the second they were made in: the second wrote over the first."""
    monkeypatch.setattr(user_files, "_now", lambda: "20261126-120000")
    settings_path.parent.mkdir()
    settings_path.write_text('{"theme": "dark"}\n', encoding="utf-8")
    install.register(str(settings_path), ENTRY)
    install.register(str(settings_path), ENTRY, "pg-sales")
    assert sorted(child.name for child in settings_path.parent.iterdir()) == [
        "settings.json",
        "settings.json.bak-20261126-120000",
        "settings.json.bak-20261126-120000-2",
    ]
    first, second = (
        read(settings_path.parent / name)
        for name in ("settings.json.bak-20261126-120000", "settings.json.bak-20261126-120000-2")
    )
    assert isinstance(first, dict)
    assert isinstance(second, dict)
    assert (first, set(second["mcpServers"])) == ({"theme": "dark"}, {"pg"})


def test_registering_with_a_client_holds_the_lock_while_its_settings_are_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str]
) -> None:
    """The agent rewrites its settings itself, and another command of ours may: one at a time over the file."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    register = install.register
    held: list[bool] = []

    def registering(path: str | Path, entry: dict[str, object], name: str = install.SERVER_NAME) -> bool:
        held.append(lock_is_held_by_the_command())
        return bool(register(path, entry, name))

    monkeypatch.setattr(install, "register", registering)
    assert install.install_into("gigacode", "pg", ENTRY) is True
    assert held == [True]
    assert not lock_is_held_by_the_command()
    settings = read(tmp_path / ".gigacode" / "settings.json")
    assert isinstance(settings, dict)
    assert set(settings["mcpServers"]) == {"pg"}


def test_registering_with_an_editor_holds_the_lock_too(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str]
) -> None:
    isolated(monkeypatch, tmp_path, unreachable_env)  # an editor's settings live where XDG_CONFIG_HOME says
    (clients.app_data(os.environ, Path.home()) / "Code" / "User").mkdir(parents=True)
    write = clients.write
    held: list[bool] = []

    def writing(*args: object, **options: object) -> Path | None:
        held.append(lock_is_held_by_the_command())
        return write(*args, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(clients, "write", writing)
    assert install.install_into("vscode", "pg", {**ENTRY, "env": {}}) is True
    assert held == [True]
    assert not lock_is_held_by_the_command()


def test_a_command_that_cannot_get_the_lock_registers_nothing_and_says_why(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unreachable_env: dict[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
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
        assert install.install_into("gigacode", "pg", ENTRY) is False
        assert "another command of pg-explorer-mcp is writing these files" in capsys.readouterr().out
        assert not (tmp_path / ".gigacode" / "settings.json").exists()
    finally:
        before.kill()
        before.wait(timeout=10)


@pytest.mark.parametrize(
    "client",
    [("vscode", ("Code", "User"), "servers"), ("cursor", (".cursor",), "mcpServers")],
    ids=["vscode", "cursor"],
)
def test_a_client_whose_settings_cannot_be_written_fails_the_command(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unreachable_env: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    client: tuple[str, tuple[str, ...], str],
) -> None:
    """The command used to answer 0: it paid no attention to whether the server got registered at all."""
    name, where, key = client
    isolated(monkeypatch, tmp_path, unreachable_env)  # an editor's settings live where XDG_CONFIG_HOME says
    base = Path.home() if name == "cursor" else clients.app_data(os.environ, Path.home())
    folder = base.joinpath(*where)
    folder.mkdir(parents=True)
    settings = '{\n  // comments are fine for the editor, not for json\n  "' + key + '": {}\n}\n'
    (folder / "mcp.json").write_text(settings, encoding="utf-8")
    checked: list[object] = []

    def checking(entry: dict[str, object]) -> bool:
        checked.append(entry)
        return True

    monkeypatch.setattr(install, "check", checking)
    assert install.main(["--client", name, "--lang", "en"]) == 1
    assert checked == []  # nothing was registered, so there was nothing to check the reach of
    out = capsys.readouterr().out
    assert '"pg"' in out  # the text to paste by hand
    assert '"type": "stdio"' in out
    assert (folder / "mcp.json").read_text(encoding="utf-8") == settings
    assert list(folder.iterdir()) == [folder / "mcp.json"]  # and no dated copy of a writing that did not happen


def test_a_lock_another_command_holds_fails_the_command_too(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unreachable_env: dict[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setattr(user_files, "LOCK_TIMEOUT_S", 0.3)
    folder = registry_files(install.shell_env())[0].parent
    before = subprocess.Popen(  # another command, still writing
        [sys.executable, "-I", "-c", HOLDER, str(ROOT / "src"), str(folder)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    checked: list[object] = []

    def checking(entry: dict[str, object]) -> bool:
        checked.append(entry)
        return True

    monkeypatch.setattr(install, "check", checking)
    try:
        assert before.stdout is not None
        assert before.stdout.readline().strip() == "held"
        assert install.main(["--client", "gigacode", "--lang", "en"]) == 1
        assert checked == []
        assert "another command of pg-explorer-mcp is writing these files" in capsys.readouterr().out
        assert not (tmp_path / ".gigacode" / "settings.json").exists()
    finally:
        before.kill()
        before.wait(timeout=10)


def test_an_import_that_cannot_get_the_lock_writes_nothing_and_answers_1(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unreachable_env: dict[str, str],
    own_password_store: Memory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The registry and the passwords are written under the lock (ADR 0011): without it, nothing, and the
    command says so."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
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
        argv = ["import", "dbeaver", "--workspace", str(dbeaver_folder(tmp_path)), "--write", "--lang", "en"]
        assert install.main(argv) == 1
        assert "another command of pg-explorer-mcp is writing these files" in capsys.readouterr().out
        assert not (tmp_path / "stands.conf").exists()
        assert own_password_store.text == ""
    finally:
        before.kill()
        before.wait(timeout=10)
