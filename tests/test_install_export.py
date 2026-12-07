"""install.py export: previews, writing, pgpass from the password store, the tools found on the machine."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

import install
from pg_explorer_mcp import clients, exports, passwords
from tests.helpers import Memory
from tests.install_helpers import both_stands_in_dbeaver, isolated, stands_home


def test_export_previews_then_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    service = stands_home(monkeypatch, tmp_path, unreachable_env)
    assert install.main(["export", "pg-service", "--lang", "en"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "psql, pgcli (pg_service.conf): 2 connections (dev7, ift2) go into:",
        f"  {service}",
        "This was a preview, nothing was written. Add --write to write the files.",
    ]
    assert not service.exists()
    assert install.main(["export", "pg-service", "--stands", "ift*", "--write", "--lang", "ru"]) == 0
    out = capsys.readouterr().out
    assert f"записан {service}" in out
    assert 'psql "service=ift2.orders.billing"' in out
    assert service.read_text(encoding="utf-8").startswith(
        "# pg-explorer-mcp export\n[ift2.orders.billing]\nhost=ift2-db.example\n"
    )


def test_export_pgpass_writes_into_the_password_file_what_the_store_has(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unreachable_env: dict[str, str],
    own_password_store: Memory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """psql reads no other store: --pgpass is the user's own decision to have the passwords in clear there."""
    service = stands_home(monkeypatch, tmp_path, unreachable_env)
    passfile = tmp_path / "pgpass"
    passfile.write_text("# mine\n", encoding="utf-8")
    own_password_store.text = passwords.line_of(("dev7-db.example", "5432", "orders", "billing"), "s3cret") + "\n"
    argv = ["export", "pg-service", "--write", "--pgpass", "--lang", "en"]
    assert install.main(argv) == 0
    out = capsys.readouterr().out
    assert (
        f"1 passwords are in {passfile}, in clear, for psql and pgAdmin; 1 of these connections had none in "
        "the password store."
    ) in out
    assert "записан" not in out
    [backup] = tmp_path.glob("pgpass.bak-*")
    assert f"written {passfile}; the old file is kept as {backup}" in out
    assert passfile.read_text(encoding="utf-8") == (
        "# mine\n" + passwords.line_of(("dev7-db.example", "5432", "orders", "billing"), "s3cret") + "\n"
    )
    assert backup.read_text(encoding="utf-8") == "# mine\n"
    assert service.exists()


def test_export_pgpass_leaves_the_password_file_alone_when_the_store_has_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    service = stands_home(monkeypatch, tmp_path, unreachable_env)
    argv = ["export", "pg-service", "--write", "--pgpass", "--lang", "en"]
    assert install.main(argv) == 1
    passfile = tmp_path / "pgpass"
    assert (
        f"no password of these connections is in the password store: {passfile} is left as it is (2 connections)"
    ) in capsys.readouterr().out
    assert not passfile.exists()
    assert service.exists()  # the export itself was written before that


def test_export_pgpass_needs_a_password_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    stands_home(monkeypatch, tmp_path, unreachable_env)
    passwords.use(None)
    argv = ["export", "pg-service", "--write", "--pgpass", "--lang", "en"]
    assert install.main(argv) == 1
    assert "no password store the server can use" in capsys.readouterr().out
    assert not (tmp_path / "pgpass").exists()


def test_export_says_why_it_cannot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    isolated(monkeypatch, tmp_path, unreachable_env)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    monkeypatch.setenv("PGSERVICEFILE", str(tmp_path / "pg_service.conf"))
    assert install.main(["export", "pgadmin", "--lang", "en"]) == 1
    assert "no stands to export" in capsys.readouterr().out
    stands_home(monkeypatch, tmp_path, unreachable_env)
    assert install.main(["export", "dbeaver", "--lang", "en"]) == 1
    assert "DBeaver's connections were not found" in capsys.readouterr().out
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where a folder should be", encoding="utf-8")
    assert install.main(["export", "datagrip", "--project", str(blocker / "project"), "--write", "--lang", "en"]) == 1
    assert "cannot write" in capsys.readouterr().out
    assert install.main(["export", "datagrip", "--project", "~/new-project", "--lang", "en"]) == 0
    assert f"  {tmp_path / 'new-project' / '.idea' / 'dataSources.xml'}" in capsys.readouterr().out.splitlines()


def test_a_tool_with_every_connection_gets_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    stands_home(monkeypatch, tmp_path, unreachable_env)
    folder = both_stands_in_dbeaver(tmp_path / "dbeaver")
    assert install.main(["export", "dbeaver", "--workspace", str(folder), "--write", "--lang", "en"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "left out, already in DBeaver with the same host, port, database and user: 2",
        "DBeaver has all of these connections already; nothing to write",
    ]
    assert not (folder / exports.DBEAVER_FILE).exists()


def test_the_database_tools_found_here_are_offered_the_stands(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    stands_home(monkeypatch, tmp_path, unreachable_env)
    monkeypatch.setattr(shutil, "which", lambda name: None)  # noqa: ARG005  (no psql on this machine)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def unexpected(prompt: str) -> str:
        raise AssertionError(prompt)

    monkeypatch.setattr("builtins.input", unexpected)
    install.offer_export()  # no tools here: no question
    assert capsys.readouterr().out == ""

    app = clients.app_data(os.environ, Path.home())
    both_stands_in_dbeaver(tmp_path / ".local" / "share" / "DBeaverData" / "workspace6" / "General" / ".dbeaver")
    (tmp_path / ".vscode" / "extensions" / "ms-ossdata.vscode-pgsql-1.4.0").mkdir(parents=True)
    (app / "Code" / "User").mkdir(parents=True)
    (app / "Code" / "User" / "settings.json").write_text("{\n  // mine\n}\n", encoding="utf-8")
    (tmp_path / ".pgadmin").mkdir()
    (tmp_path / ".cursor" / "extensions" / "mtxr.sqltools-0.28.4").mkdir(parents=True)
    (app / "Cursor" / "User").mkdir(parents=True)
    answers = iter(["n", "y", "n"])
    monkeypatch.setattr("builtins.input", lambda prompt: (sys.stdout.write(prompt), next(answers))[1])
    install.offer_export()  # DBeaver has both stands, and settings with comments are not offered
    out = capsys.readouterr().out
    command = f"{sys.executable} {install.ROOT / 'install.py'} export"
    assert out.startswith("Found pgAdmin 4, VS Code: SQLTools. Add the stand connections there (2)? [y/N] ")
    assert out.endswith(f"  {command} pgadmin --write\n  {command} sqltools --editor cursor --write\n")
    assert not (tmp_path / "pgadmin-servers.json").exists()
    install.offer_export()
    out = capsys.readouterr().out
    assert "pgAdmin 4: 2 connections (dev7, ift2) go into:" in out
    assert (tmp_path / "pgadmin-servers.json").exists()
    settings = json.loads((app / "Cursor" / "User" / "settings.json").read_text(encoding="utf-8"))
    assert [entry["name"] for entry in settings["sqltools.connections"]] == [
        "dev7 / orders / billing",
        "ift2 / orders / billing",
    ]
    install.offer_export(besides="pgadmin")
    assert capsys.readouterr().out.startswith("Found VS Code: SQLTools. Add the stand connections there (2)?")

    def closed(prompt: str) -> str:
        raise EOFError(prompt)

    monkeypatch.setattr("builtins.input", closed)
    install.offer_export()
    assert capsys.readouterr().out == ""
    monkeypatch.setattr("builtins.input", unexpected)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    install.offer_export()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "none.conf"))
    install.offer_export()  # no stands: nothing to offer
    assert capsys.readouterr().out == ""


def test_both_extensions_of_one_editor_get_their_connections(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str]
) -> None:
    stands_home(monkeypatch, tmp_path, unreachable_env)
    monkeypatch.setattr(shutil, "which", lambda name: None)  # noqa: ARG005
    user = clients.app_data(os.environ, Path.home()) / "Code" / "User"
    user.mkdir(parents=True)
    (user / "settings.json").write_text('{"editor.fontSize": 13}\n', encoding="utf-8")
    for extension in ("ms-ossdata.vscode-pgsql-1.4.0", "mtxr.sqltools-0.28.4"):
        (tmp_path / ".vscode" / "extensions" / extension).mkdir(parents=True)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "y")  # noqa: ARG005
    install.offer_export()  # both change settings.json: the second must see what the first wrote
    settings = json.loads((user / "settings.json").read_text(encoding="utf-8"))
    assert settings["editor.fontSize"] == 13
    assert len(settings["pgsql.connections"]) == len(settings["sqltools.connections"]) == 2
    assert len(list(user.glob("settings.json.bak-*"))) == 2
