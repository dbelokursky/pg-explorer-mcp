"""Test configuration: the integration marker, the PostgreSQL it may start itself, shared fixtures.

Integration tests need a real PostgreSQL. One is there when PG_EXPLORER_MCP_IT=1 and the PG*
variables point at it (the way CI does); without the variable, a Docker that is running gets a
postgres:16 container for the length of the run — started through its CLI (tests/docker_container.py),
no Python package in between — so a plain `uv run pytest` tests everything.
PG_EXPLORER_MCP_IT=0 keeps the skips, and PGHOST set without the variable does too: a database
of one's own is opted into, not guessed at. The image is PG_EXPLORER_MCP_IT_IMAGE's, postgres:16
by default, so `PG_EXPLORER_MCP_IT_IMAGE=postgres:13 uv run pytest -m integration` tries another
version.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Iterator, Mapping
from contextlib import suppress
from pathlib import Path

import pytest

import pg_explorer_mcp  # noqa: F401  (puts the vendored packages, pg8000 among them, on sys.path)
from pg_explorer_mcp import i18n, passwords
from pg_explorer_mcp.stand_tools import build_stand_tools
from pg_explorer_mcp.stands import Pool, Registry
from pg_explorer_mcp.tools import Tool
from tests import docker_container
from tests.docker_container import Container
from tests.helpers import (
    ROOT,
    STANDS_ON,
    Memory,
    PsqlFile,
    by_name,
    loaded,
    sections,
    unreachable_database_env,
    write,
)

IT_VARIABLES = ("PG_EXPLORER_MCP_IT", "PG_MCP_IT")  # the second name is the one before 0.8.0
DEFAULT_IMAGE = "postgres:16"
INTEGRATION = any(os.environ.get(name) == "1" for name in IT_VARIABLES)
_started: Container | None = None  # the container this run started, stopped when the run ends
# A server the tests start as a process must leave the system's password store alone (ADR 0012); one that
# runs in this process gets a store of its own in memory, from the fixture below.
os.environ.setdefault(passwords.STORE_VARIABLE, "off")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:  # noqa: ARG001
    """Skip tests marked `integration` unless a PostgreSQL is there, or Docker can start one."""
    if not any("integration" in item.keywords for item in items):
        return  # a unit-only run starts nothing
    global INTEGRATION  # noqa: PLW0603
    if not INTEGRATION and not any(os.environ.get(name) for name in IT_VARIABLES) and not os.environ.get("PGHOST"):
        INTEGRATION = _start_postgres()  # nobody named a database: Docker's is the least surprise
    if INTEGRATION:
        return
    skip = pytest.mark.skip(
        reason="needs PostgreSQL: PG_EXPLORER_MCP_IT=1 with PG* variables pointing at it, "
        "or a running Docker to start postgres:16 for the run"
    )
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


def pytest_unconfigure(config: pytest.Config) -> None:  # noqa: ARG001
    if _started is not None:
        with suppress(Exception):  # the session is over either way; the label and its age find it for the next run
            _started.stop()


def _start_postgres() -> bool:
    """Start the container the tests will read, and point the PG* variables at it.

    Returns False, leaving everything as it was, when Docker is not there or cannot start the
    container. One that is up and never ready is another matter: that Docker is broken, and the run
    ends saying so — a skip would paint it green with every integration test left out.
    """
    global _started  # noqa: PLW0603
    if not docker_container.available():
        return False
    try:
        docker_container.remove_leftovers()
        container = Container(
            os.environ.get("PG_EXPLORER_MCP_IT_IMAGE", DEFAULT_IMAGE),
            env={
                # The tests create databases and roles, so the superuser it is; the password is this
                # throwaway container's own, not a secret anywhere.
                "POSTGRES_USER": "postgres",
                "POSTGRES_PASSWORD": "postgres",
                "POSTGRES_DB": "postgres",
            },
            ports=[5432],
            # pg_stat_statements needs the preload (ADR 0014); the rest of the tests never learn of it.
            command=["postgres", "-c", "shared_preload_libraries=pg_stat_statements"],
        )
        container.start()
    except docker_container.DockerError:
        return False  # the daemon does not answer, or the image would not come
    try:
        # Over TCP, on the loopback inside the container: during its init the image runs a temporary
        # server on the socket alone, which would answer a probe there before the database exists.
        container.wait_until(["pg_isready", "-h", "127.0.0.1", "-U", "postgres"])
    except docker_container.DockerError as exc:
        container.stop()
        raise pytest.UsageError(f"PostgreSQL for the integration tests: {exc}") from exc
    _started = container
    os.environ.update(
        PGHOST=docker_container.HOST,
        PGPORT=str(container.port(5432)),
        PGUSER="postgres",
        PGPASSWORD="postgres",
        PGDATABASE="postgres",
    )
    return True


@pytest.fixture(autouse=True)
def english() -> Iterator[None]:
    """Every test starts in English and leaves no other language behind, even if main() switched it."""
    with i18n.speaking("en"):
        yield


@pytest.fixture
def russian() -> Iterator[None]:
    """Russian for the length of one test."""
    with i18n.speaking("ru"):
        yield


@pytest.fixture(autouse=True)
def own_password_store(monkeypatch: pytest.MonkeyPatch) -> Memory:
    """Every test works on a password store of its own, in memory (ADR 0012): none comes near the system's."""
    memory = Memory()
    monkeypatch.setattr(passwords._process, "passwords", passwords.Passwords(memory))
    monkeypatch.setattr(passwords._process, "decided", True)
    return memory


@pytest.fixture
def unreachable_env() -> dict[str, str]:
    """PG* variables that point at a local port where nothing listens."""
    return unreachable_database_env()


@pytest.fixture
def registry(tmp_path: Path) -> Registry:
    """The six stands of tests/helpers.py, read from a stands.conf in tmp_path (ADR 0006)."""
    return loaded(STANDS_ON, [write(tmp_path / "stands.conf", sections())])


@pytest.fixture
def pool(tmp_path: Path, unreachable_env: dict[str, str]) -> Pool:
    """The registry's stands, every one on a local port where nothing listens."""
    own = write(tmp_path / "stands.conf", sections(host="127.0.0.1", port=unreachable_env["PGPORT"]))
    return Pool(loaded(STANDS_ON, [own]), unreachable_env)


@pytest.fixture
def tools(pool: Pool) -> dict[str, Tool]:
    """The stand tools of the pool, by name."""
    return by_name(build_stand_tools(pool, str(ROOT)))


@pytest.fixture(scope="session")
def own_postgres() -> Container | None:
    """The container this run started, or None when the database came from outside.

    Tests that need a program beside PostgreSQL find it in that container; an external
    database keeps them on the host, as it always did. pytest_unconfigure stops it.
    """
    return _started


@pytest.fixture(scope="session")
def run_psql_file(own_postgres: Container | None) -> Iterator[PsqlFile | None]:
    """A way to run a SQL file with psql the way a DBA would; None when there is no way.

    With this run's own container, psql runs inside it — the version matching the server, over
    the local socket, the file on its stdin. With an external database, the host's psql connects
    the way the PG* variables say. Neither being there is the caller's skip to explain.
    """
    if own_postgres is not None:

        def inside(sql: Path, variables: Mapping[str, str]) -> None:
            flags = [f"-v{name}={value}" for name, value in variables.items()]
            code, _out, err = own_postgres.exec(
                ["psql", "-X", "-q", *flags, "-f", "-"],
                stdin=sql.read_bytes(),
                environment={  # exec runs as root: the role is named, and it is the container's superuser
                    "PGUSER": "postgres",
                    "PGDATABASE": os.environ.get("PGDATABASE", "postgres"),
                },
            )
            if code != 0:
                tail = (err or b"").decode("utf-8", "replace").strip()[-2000:]
                raise AssertionError(f"psql in the container failed ({code}): {tail}")

        yield inside
        return

    if shutil.which("psql") is None:
        yield None
        return

    def on_host(sql: Path, variables: Mapping[str, str]) -> None:
        flags = [f"-v{name}={value}" for name, value in variables.items()]
        done = subprocess.run(["psql", "-X", "-q", *flags, "-f", str(sql)], capture_output=True, check=False)
        if done.returncode != 0:
            tail = done.stderr.decode("utf-8", "replace").strip()[-2000:]
            raise AssertionError(f"psql failed ({done.returncode}): {tail}")

    yield on_host


@pytest.fixture
def settings_path(tmp_path: Path) -> Path:
    """Where a client would keep its settings, under a home of the test's own (tests/test_install*.py)."""
    return tmp_path / ".gigacode" / "settings.json"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home folder where desktop applications keep their settings as on macOS."""
    monkeypatch.setattr(sys, "platform", "darwin")
    return tmp_path
