"""top_queries against a real PostgreSQL with pg_stat_statements (ADR 0014).

The container the run starts carries the preload; a server named by PG* without it — CI's Windows
leg, a service container — skips this file, for CREATE EXTENSION succeeds without the preload and
only the view refuses. The extension lives in the database for the length of this module only
(pytest-randomly runs the modules in any order): left in, its objects in public would surface in
every other module's listings. The two refusals are covered without a database, in
tests/test_top_queries.py."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pg8000.exceptions
import pg8000.native
import pytest

from pg_explorer_mcp.db import Database
from pg_explorer_mcp.tools import ToolError, top_queries
from tests import db_fixtures

admin = db_fixtures.admin
db = db_fixtures.db

pytestmark = pytest.mark.integration

ROLE = "mcp_it_top_queries"


@pytest.fixture(scope="module")
def extension(admin: pg8000.native.Connection) -> Iterator[None]:
    try:
        admin.run("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
    except pg8000.exceptions.DatabaseError as exc:
        pytest.skip(f"pg_stat_statements is not available on this server ({exc})")
    # The CREATE succeeds without the preload too; the view refuses only when asked (55000). The
    # setting is what says whether this server can be asked at all, not the CREATE's outcome.
    # (pg8000's run answers rows, never a scalar: the one value comes out of the one row.)
    loaded = admin.run(
        "SELECT position('pg_stat_statements' IN coalesce(current_setting('shared_preload_libraries', true), '')) > 0"
    )[0][0]
    if not loaded:
        # What the CREATE did must not outlive the skip: the extension's objects in public would
        # surface in every other module's listings.
        admin.run("DROP EXTENSION pg_stat_statements")
        pytest.skip("the server runs without shared_preload_libraries=pg_stat_statements")
    # A fresh PostgreSQL grants the view to PUBLIC; the grant of role.sql matters on a hardened
    # server that revoked it. This one is revoked for the length of the module — and dropped with
    # the extension at its end, so no other module sees either.
    admin.run("REVOKE SELECT ON pg_stat_statements FROM PUBLIC")
    yield
    admin.run("DROP EXTENSION pg_stat_statements")


@pytest.mark.usefixtures("extension")
def test_the_heaviest_queries_come_from_the_view(db: Database, admin) -> None:
    admin.run("SELECT pg_stat_statements_reset()")
    for _ in range(6):
        db.query("SELECT 1")  # normalized to "SELECT $1" by the view
    lines = top_queries(db)
    assert lines[0] == "The 20 heaviest queries by total time:"
    assert any("SELECT $1" in line and "6 calls" in line for line in lines[1:])


@pytest.mark.usefixtures("extension")
def test_without_the_grant_the_answer_says_what_to_do(admin) -> None:
    """role.sql grants the view alone; a role without it is told that, not a SQLSTATE."""
    admin.run(f"DROP ROLE IF EXISTS {ROLE}")
    admin.run(f"CREATE ROLE {ROLE} LOGIN PASSWORD 'top-queries-test'")
    env = dict(os.environ, PGUSER=ROLE, PGPASSWORD="top-queries-test")
    env.pop("PGPASSFILE", None)  # CI's administrator passfile must not stand in for the login's own
    reader = Database(env)
    try:
        with pytest.raises(ToolError, match=r"role\.sql"):
            top_queries(reader)
        admin.run(f"GRANT SELECT ON pg_stat_statements TO {ROLE}")
        assert top_queries(reader)  # the view alone is enough: no pg_monitor anywhere
    finally:
        admin.run(f"DROP OWNED BY {ROLE}")  # the grant the test gave it would hold the role in place
        admin.run(f"DROP ROLE {ROLE}")
