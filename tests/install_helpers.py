"""What the tests of install.py share: an example entry, the env of an isolated home, a DBeaver workspace,
the holder and the probe of the lock (ADR 0011). Plain functions; the fixture settings_path is in conftest."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import install
from pg_explorer_mcp.stands import registry_files
from tests.helpers import ROOT
from tests.imports_helpers import dbeaver_workspace, postgres

ENTRY = {"command": "/usr/bin/python3", "args": ["-I", "/opt/pg-explorer-mcp/run.py"]}


def read(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def use_env(monkeypatch: pytest.MonkeyPatch, env: dict[str, str], home: Path) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))


def dbeaver_folder(tmp_path: Path) -> Path:
    """A DBeaver workspace with two stands, written the way DBeaver writes it."""
    return dbeaver_workspace(
        tmp_path / ".dbeaver",
        {
            "pg-1": postgres("orders", "dev7-db.example", "orders", folder="Stands/dev7"),
            "pg-2": postgres("IFT2 shop", "ift2-db.example", "shop", user="shop"),
        },
        {"pg-1": {"user": "billing", "password": "s3cret"}, "pg-2": {"user": "shop", "password": "pw"}},
    )


def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str]) -> None:
    """use_env, and the folders of desktop apps under the temporary home on every system."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))


def stands_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str]) -> Path:
    """isolated(), with two stands in the registry; the path of the pg_service.conf that is not there yet."""
    isolated(monkeypatch, tmp_path, unreachable_env)
    stands = tmp_path / "stands.conf"
    stands.write_text(
        "[dev7.orders.billing]\nhost=dev7-db.example\n\n[ift2.orders.billing]\nhost=ift2-db.example\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(stands))
    monkeypatch.setenv("PGSERVICEFILE", str(tmp_path / "pg_service.conf"))
    monkeypatch.setenv("PGPASSFILE", str(tmp_path / "pgpass"))
    return tmp_path / "pg_service.conf"


def both_stands_in_dbeaver(folder: Path) -> Path:
    return dbeaver_workspace(
        folder,
        {
            "pg-1": postgres("dev7", "dev7-db.example", "orders", user="billing"),
            "pg-2": postgres("ift2", "ift2-db.example", "orders", user="billing"),
        },
        {},
    )


HOLDER = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from pg_explorer_mcp.user_files import exclusive

with exclusive(Path(sys.argv[2])):
    print("held", flush=True)
    sys.stdin.readline()  # until the test says so
"""

PROBE = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from pg_explorer_mcp.user_files import StillLockedError, exclusive

try:
    with exclusive(Path(sys.argv[2]), timeout=0):
        print("free")
except StillLockedError:
    print("held")
"""


def lock_is_held_by_the_command() -> bool:
    """Whether another process can take the lock right now, asked of a process of its own: no while a command writes."""
    folder = registry_files(install.shell_env())[0].parent
    probe = subprocess.run(
        [sys.executable, "-I", "-c", PROBE, str(ROOT / "src"), str(folder)],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert probe.stdout.strip() in {"free", "held"}, probe.stdout + probe.stderr
    return probe.stdout.strip() == "held"
