"""scripts/release.py: the version in every file, the release notes and the archive for users without git."""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
import release

import pg_explorer_mcp
from pg_explorer_mcp.protocol import SUPPORTED_PROTOCOL_VERSIONS
from tests.helpers import ROOT

VERSION = pg_explorer_mcp.__version__


@pytest.fixture(scope="module")
def archive(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The archive release.yml builds: HEAD's tree in a pg-explorer-mcp/ folder, minus what .gitattributes
    export-ignores."""
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("needs git and a checkout of the repository")
    path = tmp_path_factory.mktemp("release") / f"pg-explorer-mcp-{VERSION}.zip"
    subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=zip", "--prefix=pg-explorer-mcp/", f"--output={path}", "HEAD"],
        check=True,
        timeout=120,
    )
    return path


def fake_root(tmp_path: Path, changelog_version: str) -> Path:
    """A tree that declares version 1.2.0 everywhere; the CHANGELOG's first section has the version asked for."""
    (tmp_path / "src" / "pg_explorer_mcp").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "pg-explorer-mcp"\nversion = "1.2.0"\n', encoding="utf-8"
    )
    (tmp_path / "src" / "pg_explorer_mcp" / "__init__.py").write_text('__version__ = "1.2.0"\n', encoding="utf-8")
    for manifest in ("gigacode-extension.json", "qwen-extension.json"):
        (tmp_path / manifest).write_text('{"name": "pg-explorer-mcp", "version": "1.2.0"}\n', encoding="utf-8")
    (tmp_path / "CHANGELOG.md").write_text(
        f"# Изменения\n\n## Не выпущено\n\n- later\n\n## {changelog_version} — 2026-01-01\n\n- one\n- two\n\n"
        "## 1.0.0 — 2025-12-01\n\n- old\n",
        encoding="utf-8",
    )
    return tmp_path


def fake_archive(path: Path, install_py: str) -> Path:
    """An archive with every required file, all empty but install.py and the manifests."""
    with zipfile.ZipFile(path, "w") as zipped:
        for name in release.REQUIRED:
            content = install_py if name == "install.py" else '{"version": "1.2.0"}' if name.endswith(".json") else ""
            zipped.writestr(f"pg-explorer-mcp/{name}", content)
    return path


def test_the_version_is_read_from_every_file(tmp_path: Path) -> None:
    assert release.versions(fake_root(tmp_path, "1.2.0")) == {
        "pyproject.toml": "1.2.0",
        "src/pg_explorer_mcp/__init__.py": "1.2.0",
        "CHANGELOG.md": "1.2.0",
        "gigacode-extension.json": "1.2.0",
        "qwen-extension.json": "1.2.0",
    }


def test_the_notes_are_one_section_without_its_heading(tmp_path: Path) -> None:
    changelog = fake_root(tmp_path, "1.2.0") / "CHANGELOG.md"
    assert release.notes("1.2.0", changelog) == "- one\n- two\n"
    assert release.notes("1.0.0", changelog) == "- old\n"
    assert release.notes("1.2", changelog) is None


def test_the_version_command_prints_the_version_when_the_files_and_the_tag_agree(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert release.main(["version", "--tag", f"v{VERSION}"]) == 0
    assert capsys.readouterr().out == f"{VERSION}\n"


def test_the_version_command_refuses_a_tag_of_another_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert release.main(["version", "--tag", "v0.0.1"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"the tag is v0.0.1, the files say v{VERSION}" in captured.err


def test_the_version_command_names_the_file_that_disagrees(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert release.main(["version"], fake_root(tmp_path, "1.1.0")) == 1
    assert "CHANGELOG.md says 1.1.0, pyproject.toml says 1.2.0" in capsys.readouterr().err


def test_the_notes_command_prints_the_section_of_the_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert release.main(["notes"], fake_root(tmp_path, "1.2.0")) == 0
    assert capsys.readouterr().out == "- one\n- two\n"


def test_the_notes_command_fails_without_a_section_for_the_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert release.main(["notes"], fake_root(tmp_path, "1.1.0")) == 1
    assert "CHANGELOG.md has no section for 1.2.0" in capsys.readouterr().err


def test_the_archive_unpacks_into_one_folder_and_the_server_starts_from_it(
    archive: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert release.main(["check", str(archive)]) == 0
    assert f"OK: {archive.name} unpacks into pg-explorer-mcp/" in capsys.readouterr().out


def test_a_server_that_does_not_start_from_the_archive_is_reported(tmp_path: Path) -> None:
    problems = release.check(
        fake_archive(tmp_path / "pg-explorer-mcp-1.2.0.zip", f"print('protocol {SUPPORTED_PROTOCOL_VERSIONS[0]}')\n")
    )
    assert f"install.py --check did not say 'protocol {SUPPORTED_PROTOCOL_VERSIONS[0]}'" not in problems
    assert "install.py --check did not say 'database: unavailable'" in problems
    assert "install.py --check exited with 0, not 1 for an unreachable database" in problems


def test_a_traceback_from_the_archive_is_reported(tmp_path: Path) -> None:
    assert "install.py --check printed a traceback" in release.check(
        fake_archive(tmp_path / "pg-explorer-mcp-1.2.0.zip", "1 / 0\n")
    )


def test_an_archive_with_the_wrong_contents_is_refused_before_anything_runs(tmp_path: Path) -> None:
    archive = tmp_path / "pg-explorer-mcp-9.9.9.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("pg-explorer-mcp/.github/workflows/tests.yml", "")
        zipped.writestr("pg-explorer-mcp/qwen-extension.json", '{"version": "1.2.0"}')
        zipped.writestr("pg-explorer-mcp/run.py", "")
    problems = release.check(archive)
    assert "install.py is missing from the archive" in problems
    assert "run.py is missing from the archive" not in problems
    assert ".github/ is not for users and must stay out of the archive" in problems
    assert "pg-explorer-mcp-9.9.9.zip holds version 1.2.0" in problems


def test_an_archive_that_does_not_unpack_into_the_one_folder_is_refused(tmp_path: Path) -> None:
    archive = tmp_path / "loose.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("run.py", "")
        zipped.writestr("pg-explorer-mcp-1.2.0/install.py", "")
    assert release.check(archive) == [
        "the archive must unpack into the folder pg-explorer-mcp/ alone, not pg-explorer-mcp-1.2.0, run.py"
    ]


def test_bump_writes_the_version_everywhere_and_opens_a_new_unreleased(tmp_path: Path) -> None:
    """Eight files used to be edited by hand, and uv.lock fell out of the instructions: one command now."""
    root = fake_root(tmp_path, "1.2.0")
    (root / "README.md").write_text("pg-explorer-mcp 1.2.0 on Python 3.9.6\n", encoding="utf-8")
    (root / "uv.lock").write_text(
        '[[package]]\nname = "pg-explorer-mcp"\nversion = "1.2.0"\nsource = { editable = "." }\n', encoding="utf-8"
    )
    assert release.bump("1.3.0", root, date="2026-02-02", lock=False) == [
        "pyproject.toml",
        "__init__.py",
        "gigacode-extension.json",
        "qwen-extension.json",
        "uv.lock",
        "README.md",
        "CHANGELOG.md",
    ]
    assert set(release.versions(root).values()) == {"1.3.0"}
    assert (root / "README.md").read_text(encoding="utf-8") == "pg-explorer-mcp 1.3.0 on Python 3.9.6\n"
    assert (
        (root / "CHANGELOG.md")
        .read_text(encoding="utf-8")
        .startswith("# Изменения\n\n## Не выпущено\n\n## 1.3.0 — 2026-02-02\n\n- later\n")
    )
    assert release.notes("1.3.0", root / "CHANGELOG.md") == "- later\n"


def test_bump_refuses_when_the_files_disagree_and_writes_nothing(tmp_path: Path) -> None:
    root = fake_root(tmp_path, "1.2.0")
    (root / "qwen-extension.json").write_text('{"name": "pg-explorer-mcp", "version": "1.2.1"}\n', encoding="utf-8")
    before = {path: (root / path).read_text(encoding="utf-8") for path in release.versions(root)}
    with pytest.raises(ValueError, match=r"qwen-extension\.json says 1\.2\.1"):
        release.bump("1.3.0", root, lock=False)
    assert {path: (root / path).read_text(encoding="utf-8") for path in before} == before


def test_bump_refuses_a_version_that_is_not_x_y_z(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"X\.Y\.Z"):
        release.bump("2.0", fake_root(tmp_path, "1.2.0"), lock=False)


def test_the_bump_command_prints_the_files_it_wrote(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        release.main(["bump", "1.3.0", "--date", "2026-02-02"], fake_root(tmp_path / "one", "1.2.0"), lock=False) == 0
    )
    assert "written uv.lock" not in capsys.readouterr().out  # the tree of the tests has no lock
    assert release.main(["bump", "1.3.0"], fake_root(tmp_path / "two", "1.2.0"), lock=False) == 0
    assert "written CHANGELOG.md" in capsys.readouterr().out


def test_a_file_that_declares_no_version_is_named(tmp_path: Path) -> None:
    root = fake_root(tmp_path, "1.2.0")
    (root / "pyproject.toml").write_text('[project]\nname = "pg-explorer-mcp"\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"no version in .*pyproject\.toml"):
        release.versions(root)


def test_bump_needs_an_unreleased_section_to_become_the_release(tmp_path: Path) -> None:
    root = fake_root(tmp_path, "1.2.0")
    (root / "CHANGELOG.md").write_text("# Изменения\n\n## 1.2.0 — 2026-01-01\n\n- one\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"CHANGELOG\.md has no `## Не выпущено` section to become 1\.3\.0"):
        release.bump("1.3.0", root, lock=False)


def test_bump_runs_uv_lock_and_says_when_it_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """uv lock is what uv itself would write; when it fails the files are written already, and the message says so."""
    root = fake_root(tmp_path, "1.2.0")
    asked: list[tuple[list[str], Path]] = []
    codes = iter((1, 0))  # uv lock fails the first time, succeeds the second

    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        asked.append((command, options["cwd"]))
        return subprocess.CompletedProcess(command, next(codes), "", "uv: no network")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="uv lock failed after the bump, the files are written: uv: no network"):
        release.bump("1.3.0", root, date="2026-02-02", lock=True)
    assert asked == [(["uv", "lock"], root)]
    assert set(release.versions(root).values()) == {"1.3.0"}  # written before the lock ran
    assert "CHANGELOG.md" in release.bump("1.4.0", root, date="2026-02-02", lock=True)
    assert asked == [(["uv", "lock"], root)] * 2


def test_bump_leaves_a_readme_that_does_not_name_the_version_alone(tmp_path: Path) -> None:
    root = fake_root(tmp_path, "1.2.0")
    (root / "README.md").write_text("pg-explorer-mcp, a read-only MCP server\n", encoding="utf-8")
    assert release.bump("1.3.0", root, lock=False) == [
        "pyproject.toml",
        "__init__.py",
        "gigacode-extension.json",
        "qwen-extension.json",
        "CHANGELOG.md",
    ]
    assert (root / "README.md").read_text(encoding="utf-8") == "pg-explorer-mcp, a read-only MCP server\n"


def test_an_archive_named_for_a_version_without_the_extension_manifest_is_reported(tmp_path: Path) -> None:
    archive = tmp_path / "pg-explorer-mcp-1.2.0.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("pg-explorer-mcp/run.py", "")
    assert "install.py is missing from the archive" in release.check(archive)


def test_the_bump_command_says_why_it_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert release.main(["bump", "2.0"], fake_root(tmp_path, "1.2.0"), lock=False) == 1
    assert capsys.readouterr().err == "FAIL: the version must be X.Y.Z, not 2.0\n"


def test_the_check_command_says_each_problem(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    archive = tmp_path / "loose.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("run.py", "")
    assert release.main(["check", str(archive)]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "FAIL: the archive must unpack into the folder pg-explorer-mcp/ alone, not run.py"
    ]


def test_streams_that_cannot_be_reconfigured_are_left_as_they_are(monkeypatch: pytest.MonkeyPatch) -> None:
    """A harness that replaced the streams with its own (no reconfigure) still gets the answers printed to them."""
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", out)
    assert release.main(["version"]) == 0
    assert out.getvalue() == f"{VERSION}\n"
