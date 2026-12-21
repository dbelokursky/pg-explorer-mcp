# ADR 0014. top_queries: how the agent sees the heaviest queries

Status: accepted, 2026-12-19.

## Context

"Which queries load the database the most?" is a question db_health does not answer: its checks speak of tables and indexes, not of queries. The answer lives in `pg_stat_statements` — an extension PostgreSQL keeps ready with normalized query texts, call counts and timings.

The extension is not on by itself: it needs `shared_preload_libraries` and a server restart, and a grant on the view is a DBA's separate decision. The texts in it are normalized (no literals) but still other sessions' work: the agent's role gets neither `pg_read_all_stats` nor `pg_monitor`, and should not (role.sql says so plainly). Showing them by default is the entry owner's decision, not the server's.

## Decision

1. The `top_queries` tool is in the **analyst** profile only, and only with `PG_EXPLORER_MCP_TOP_QUERIES=1` (or true/yes/on) in the entry's environment: the profile and the flag, both. Without the flag the tool is not declared and `status` does not name it — like `run_saved_query` without queries.conf.
2. It reads one view: `SELECT query, calls, total_exec_time, mean_exec_time, rows FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT :limit`, the limit 1–20, 20 by default. The text is cut to 120 characters.
3. The grant comes from docs/role.sql, commented out: `GRANT SELECT ON pg_stat_statements` — the view itself, never `pg_monitor`. A fresh PostgreSQL grants the view to PUBLIC; the grant is for a server that revoked it. Enabling the extension is the DBA's work (`shared_preload_libraries`, `CREATE EXTENSION`), not the server's.
4. A database without the extension (SQLSTATE 42P01) and a role without the grant (42501) are answered with a clear text — what to do and where the grant is written — not with a SQLSTATE.
5. On a server with stands the tool takes one stand: the stand's database under its schema's login.

## Alternatives considered

- **Always on when the grant exists.** The DBA decides the grant, but the tool's very visibility in the list is a promise to the model; the entry owner's word is more honest.
- **pg_stat_activity.** Live sessions for a minute, not load; the texts there are not normalized.
- **A fan-out over the stands, like db_health.** One stand's load is a question about one stand; a one-time poll of all of them is a promise live statistics keeps poorly.

## Consequences

- `status` names the tool only when the flag is on; the CHANGELOG and both READMEs describe the flag and the grant.
- The query texts reach the model's answers — and the query log, as any tool call does (ADR 0005 writes the arguments; normalized ones hold no literals).
- The extension is not enabled everywhere: the tool answers with an instruction, and the integration test of the full path is skipped where the extension is absent (the unit tests cover both degradations).
