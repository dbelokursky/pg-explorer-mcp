"""scripts/package_smoke.py: the two ways of starting an installed copy are the ones run.py promises, the project's
own environment passes, and an environment without the package is named, not passed."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import package_smoke
import pytest

from tests.helpers import ROOT

RUN_PY = ROOT / "run.py"


def own_venv() -> Path | None:
    """The project's environment, when the tests run from one with the package installed in it (uv sync).

    sys.executable is not resolved: under uv it is the environment's own python, a link to the interpreter
    uv keeps elsewhere, and the folder wanted is the one the link is in.
    """
    venv = Path(sys.executable).absolute().parents[1]
    scripts = "Scripts" if sys.platform == "win32" else "bin"
    command = "pg-explorer-mcp.exe" if sys.platform == "win32" else "pg-explorer-mcp"
    return venv if (venv / scripts / command).exists() else None


def test_the_ways_are_the_two_run_py_names_for_an_installed_copy(tmp_path: Path) -> None:
    """run.py ends with "An installed copy starts with `pg-explorer-mcp` or `python -m pg_explorer_mcp`"."""
    promised = RUN_PY.read_text(encoding="utf-8").partition("An installed copy starts with ")[2]
    ways = re.findall(r"`([^`]+)`", promised.partition(".")[0])
    assert ways == ["pg-explorer-mcp", "python -m pg_explorer_mcp"]
    command, module = package_smoke.ways(tmp_path / "venv")
    assert (len(command), Path(command[0]).stem, Path(command[0]).is_absolute()) == (1, ways[0], True)
    assert [Path(module[0]).stem, *module[1:]] == ways[1].split()
    assert Path(module[0]).is_absolute()


def test_the_project_s_own_environment_passes() -> None:
    """The editable install of uv sync: both ways answer with the server's name and the tree's version."""
    venv = own_venv()
    if venv is None:
        pytest.skip("needs the project's virtual environment with the package in it: uv sync")
    assert package_smoke.problems(venv) == []


def test_an_environment_without_the_package_is_said_not_passed(tmp_path: Path) -> None:
    problems = package_smoke.problems(tmp_path)
    assert len(problems) == 1
    assert problems[0].endswith(f"is not there: {tmp_path.resolve()} is not a virtual environment")


def test_the_messages_are_a_handshake_and_the_tool_list() -> None:
    requests = package_smoke.messages("smoke")
    assert [message.get("id") for message in requests] == [1, None, 2]
    assert [message["method"] for message in requests] == ["initialize", "notifications/initialized", "tools/list"]
    assert requests[0]["params"]["clientInfo"]["name"] == "smoke"
