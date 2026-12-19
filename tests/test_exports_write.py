"""The preview of an export and its writing: a dated copy of the old file, a link that stays a link, nothing
changed when a file cannot be written; and how the tools are found on the machine."""

from __future__ import annotations

import shutil
import stat
import sys
from pathlib import Path

import pytest

from pg_explorer_mcp import exports, user_files
from pg_explorer_mcp.exports import Export, ExportRefusedError
from tests.exports_helpers import BILLING, IFT, ITEMS
from tests.imports_helpers import dbeaver_workspace


class TestPreviewAndWrite:
    def test_the_preview_counts_and_names_the_stands(self) -> None:
        path = Path("servers.json")
        assert exports.preview(Export("pgadmin", [IFT], [(path, "")], "")) == [
            "pgAdmin 4: 1 connection (ift2) goes into:",
            f"  {path}",
        ]
        assert exports.preview(Export("pgadmin", ITEMS, [(path, "")], ""))[0] == (
            "pgAdmin 4: 3 connections (dev7, ift2) go into:"
        )

    @pytest.mark.usefixtures("russian")
    @pytest.mark.parametrize(("count", "words"), [(1, "1 подключение"), (3, "3 подключения"), (5, "5 подключений")])
    def test_the_preview_counts_in_russian(self, count: int, words: str) -> None:
        export = Export("pgadmin", [BILLING] * count, [(Path("servers.json"), "")], "")
        assert exports.preview(export)[0].startswith(f"pgAdmin 4: {words} (dev7)")

    def test_write_keeps_a_copy_of_the_old_file_and_its_permissions(self, tmp_path: Path) -> None:
        path = tmp_path / "deep" / "pg_service.conf"
        assert exports.write(Export("pg-service", [], [(path, "one\n")], "next step")) == [
            f"written {path}",
            "next step",
        ]
        posix = sys.platform != "win32"
        if posix:
            assert stat.S_IMODE(path.stat().st_mode) == 0o600  # a new file is its owner's
            path.chmod(0o640)
        lines = exports.write(Export("pg-service", [], [(path, "two\n")], "next step"))
        [backup] = path.parent.glob("pg_service.conf.bak-*")
        assert lines[0] == f"written {path}; the old file is kept as {backup}"
        assert (path.read_text(encoding="utf-8"), backup.read_text(encoding="utf-8")) == ("two\n", "one\n")
        if posix:
            assert stat.S_IMODE(path.stat().st_mode) == stat.S_IMODE(backup.stat().st_mode) == 0o640
        assert sorted(child.name for child in path.parent.iterdir()) == ["pg_service.conf", backup.name]

    @pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need extra rights on Windows")
    def test_a_link_stays_a_link_to_the_changed_file(self, tmp_path: Path) -> None:
        dotfiles = tmp_path / "dotfiles"
        dotfiles.mkdir()
        (dotfiles / "settings.json").write_text("{}\n", encoding="utf-8")
        link = tmp_path / "settings.json"
        link.symlink_to(dotfiles / "settings.json")
        lines = exports.write(Export("sqltools", [], [(link, '{"a": 1}\n')], "next step"))
        [backup] = dotfiles.glob("settings.json.bak-*")
        assert link.is_symlink()
        assert (dotfiles / "settings.json").read_text(encoding="utf-8") == '{"a": 1}\n'
        assert not backup.is_symlink()
        assert backup.read_text(encoding="utf-8") == "{}\n"
        assert lines[0] == f"written {link}; the old file is kept as {backup}"

    def test_two_writes_within_a_second_keep_both_copies(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(user_files, "_now", lambda: "20261023-120000")
        path = tmp_path / "settings.json"
        path.write_text("original\n", encoding="utf-8")
        exports.write(Export("vscode-pgsql", [], [(path, "first\n")], ""))
        exports.write(Export("sqltools", [], [(path, "second\n")], ""))
        assert (tmp_path / "settings.json.bak-20261023-120000").read_text(encoding="utf-8") == "original\n"
        assert (tmp_path / "settings.json.bak-20261023-120000-2").read_text(encoding="utf-8") == "first\n"
        assert path.read_text(encoding="utf-8") == "second\n"

    def test_a_new_text_that_cannot_be_written_changes_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "settings.json"
        path.write_text("old\n", encoding="utf-8")

        def refused(*_args: object, **_options: object) -> None:
            raise PermissionError(13, "Permission denied", str(tmp_path))  # a folder that cannot be written

        monkeypatch.setattr("tempfile.mkstemp", refused)
        with pytest.raises(ExportRefusedError, match="cannot write"):
            exports.write(Export("sqltools", [], [(path, "new\n")], ""))
        assert path.read_text(encoding="utf-8") == "old\n"
        assert [child.name for child in tmp_path.iterdir()] == ["settings.json"]  # and nothing waits next to it

    def test_a_file_that_cannot_be_replaced_stays_as_it_was(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first, second = tmp_path / "dataSources.xml", tmp_path / "dataSources.local.xml"
        second.write_text("old\n", encoding="utf-8")
        replace = Path.replace

        def busy(self: Path, target: Path) -> Path:
            if Path(target) == second and user_files.NEW in self.name:
                raise PermissionError("the file is in use")
            return replace(self, target)

        monkeypatch.setattr(Path, "replace", busy)
        with pytest.raises(ExportRefusedError) as caught:
            exports.write(Export("datagrip", [], [(first, "one\n"), (second, "two\n")], "next step"))
        assert str(caught.value).splitlines() == [
            f"cannot replace {second}: the file is in use. It is left as it was.",
            "The files written before it were put back as they were: nothing was written.",
        ]
        assert second.read_text(encoding="utf-8") == "old\n"
        assert not first.exists()  # a new file, taken back: the tool is as it was
        assert [child.name for child in tmp_path.iterdir()] == ["dataSources.local.xml"]

    def test_a_file_that_was_there_is_put_back_as_it_was_when_a_later_one_cannot_be_replaced(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first, second = tmp_path / "dataSources.xml", tmp_path / "dataSources.local.xml"
        first.write_text("old first\n", encoding="utf-8")
        second.write_text("old second\n", encoding="utf-8")
        replace = Path.replace

        def busy(self: Path, target: Path) -> Path:
            if Path(target) == second and user_files.NEW in self.name:
                raise PermissionError("the file is in use")
            return replace(self, target)

        monkeypatch.setattr(Path, "replace", busy)
        with pytest.raises(ExportRefusedError, match="nothing was written"):
            exports.write(Export("datagrip", [], [(first, "one\n"), (second, "two\n")], ""))
        assert (first.read_text(encoding="utf-8"), second.read_text(encoding="utf-8")) == (
            "old first\n",
            "old second\n",
        )
        assert sorted(child.name for child in tmp_path.iterdir()) == ["dataSources.local.xml", "dataSources.xml"]

    def test_a_file_that_cannot_be_written_changes_nothing(self, tmp_path: Path) -> None:
        blocker = tmp_path / "blocker"
        blocker.write_text("a file where a folder should be", encoding="utf-8")
        export = Export("datagrip", [], [(tmp_path / "first.xml", "one"), (blocker / "second.xml", "two")], "")
        with pytest.raises(ExportRefusedError, match="cannot write"):
            exports.write(export)
        assert [child.name for child in tmp_path.iterdir()] == ["blocker"]


def test_the_tools_are_told_by_their_folders_and_programs(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)  # noqa: ARG005
    assert exports.installed({}, home) == []
    support = home / "Library" / "Application Support"
    dbeaver_workspace(home / "Library" / "DBeaverData" / "workspace6" / "General" / ".dbeaver", {}, {})
    (support / "JetBrains" / "IdeaIC2025.2").mkdir(parents=True)  # the Community edition has no database tools
    (home / ".pgadmin").mkdir()
    (home / ".cursor" / "extensions" / "mtxr.sqltools-0.28.4").mkdir(parents=True)
    (home / ".vscode" / "extensions" / "ms-ossdata.vscode-pgsql-1.4.0").mkdir(parents=True)
    assert exports.installed({}, home) == [
        ("dbeaver", ""),
        ("pgadmin", ""),
        ("vscode-pgsql", "vscode"),
        ("sqltools", "cursor"),
    ]
    (support / "JetBrains" / "DataGrip2025.2").mkdir()
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/pgcli" if name == "pgcli" else None)
    assert [tool for tool, _ in exports.installed({}, home)] == [
        "dbeaver",
        "datagrip",
        "pgadmin",
        "pg-service",
        "vscode-pgsql",
        "sqltools",
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="permission bits are a POSIX thing")
def test_a_folder_that_cannot_be_walked_counts_as_absent(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A corporate profile can deny the listing: the tool behind the folder is not offered, and no traceback
    ends the command that asks what is installed."""
    monkeypatch.setattr(shutil, "which", lambda name: None)  # noqa: ARG005
    (home / ".cursor" / "extensions" / "mtxr.sqltools-0.28.4").mkdir(parents=True)
    (home / ".vscode" / "extensions" / "ms-ossdata.vscode-pgsql-1.4.0").mkdir(parents=True)
    extensions = home / ".vscode" / "extensions"
    extensions.chmod(0o000)
    try:
        assert exports.installed({}, home) == [("sqltools", "cursor")]
    finally:
        extensions.chmod(0o755)  # or pytest's garbage collection of the tree fails, and the next run collects nothing
