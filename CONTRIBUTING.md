# Developing pg-explorer-mcp

## Environment

You need [uv](https://docs.astral.sh/uv/). It installs Python 3.11 itself (the version is pinned in
`.python-version`) and the development tools in exactly the versions recorded in `uv.lock`:

```bash
uv sync
```

The server itself still runs without dependencies. Everything `uv sync` installs is needed only
for development and checks.

Turn the hooks on once, so the checks run before every commit:

```bash
uvx pre-commit install
```

## Checks

| Command | What it does |
|---|---|
| `uv run pytest` | tests; the integration ones are skipped without a database |
| `uv run pytest --cov` | tests with branch coverage of the package, `install.py` and `run.py`; the 95% threshold is set in `pyproject.toml` and holds only with the integration tests — with Docker or `PG_EXPLORER_MCP_IT=1`, as in CI; without a database it comes to about 94.9% |
| `uv run ruff check --fix` | the linter, with auto-fixes |
| `uv run ruff format` | formatting |
| `uv run mypy` | type checking in strict mode |
| `uv run python scripts/check_vendor.py` | the integrity of `src/pg_explorer_mcp/_vendor` and its `requirements.txt` manifest |
| `uv run python scripts/update_vendor.py [name==version …]` | new versions into `_vendor` from PyPI wheel files verified by SHA-256 (`--dry-run` only verifies) |
| `python3 scripts/client_smoke.py --qwen "$(command -v qwen)"` | a check in a real client, Qwen Code (`npm install -g @qwen-code/qwen-code`), by the `PG*` variables; no model needed |
| `python3 scripts/docker_smoke.py <image>` | the image of the `Dockerfile`, built by hand (`docker build -t <image> .`), started with `docker run -i --rm` and asked for the MCP handshake: what Glama's listing does with the default branch; no database needed |
| `python3 scripts/querylog_report.py <log> [--since DATE] [--until DATE] [--by user\|tool\|stand\|day] [--format text\|json\|csv]` | a summary over the query log (`PG_EXPLORER_MCP_QUERY_LOG`) for the group's administrator: calls by tool, user and stand, median and 95th percentile, the longest and the SQL-refused queries; no database needed |
| `python3 scripts/agent_eval.py` | a run of the stock questions through a real model on the demo database: which tools it called and what it answered; needs Ollama with a model and Qwen Code, see below |

The integration tests talk to a real PostgreSQL. With Docker running, a plain `uv run pytest`
starts it itself: a `postgres:16` container (superuser) for the length of the run — through the
`docker` command via a small CLI wrapper, `tests/docker_container.py`, with no Python package for
it — and cleans up after itself. Another image with the variable
`PG_EXPLORER_MCP_IT_IMAGE=postgres:13 uv run pytest -m integration`. Your own database, as before,
by the variable and `PG*` (that is how CI works):

```bash
PG_EXPLORER_MCP_IT=1 PGHOST=localhost PGDATABASE=pg_mcp_test uv run pytest --cov
```

`PG_EXPLORER_MCP_IT=0` keeps the skips, and so does `PGHOST` set without the first variable: your
own database is opted into explicitly, not guessed. Without `docker` on PATH, or with a daemon that
does not answer, the skips are the same. The run's containers carry the `pg-explorer-mcp.test`
label: what a crashed previous run left is removed before the start — by that label only, and only
older than an hour; fresher ones belong to another session in flight (a run on 3.11 beside a run on
3.14), are left alone, and one stderr line says how to remove them by hand. A container that came
up but was not ready within five minutes is not a skip (it would paint the run green without the
integration tests) but a run error with the container's log. The tests create and drop the schemas
`mcp_it`, `mcp_it_archive`, `mcp_it_role` and the roles `mcp_it_agent`, `mcp_it_login`; the stands
tests — the schemas `mcp_it_billing`, `mcp_it_orders`, same-named roles and a second database
`mcp_it_stand` (it needs a superuser); the demo-database test — the database `pg_mcp_demo_it` and
the role `mcp_demo_it_agent`; the role tests need `psql`, the TLS tests need `openssl` (they put a
TLS proxy with their own certificate in front of the server; the server itself needs no TLS). With
the run's own container, the pooler and psql need nothing on the host: pgbouncer starts as a
container beside the database (the image is `PG_EXPLORER_MCP_PGBOUNCER_IMAGE`, `edoburu/pgbouncer:latest`
by default), psql runs inside the database's container, in a version matching it; with an external
database — as before, `pgbouncer` and `psql` on PATH, else a skip with an explanation. The schema
and role names are shared by one run; parallel runs over one database are told apart by a suffix —
`PYTEST_XDIST_WORKER`'s own (pytest-xdist) or the `PG_EXPLORER_MCP_IT_SUFFIX` you set; without them
the names are stable, as before.

The system's password store (ADR 0012) the tests do not touch: a server inside the test's own
process gets a store in memory (`Memory` in `tests/helpers.py`), and a server started as a process
gets `PG_EXPLORER_MCP_PASSWORD_STORE=off`. The real macOS keychain is tried by one test, and only
with `PG_EXPLORER_MCP_TEST_KEYCHAIN=1` (on a Mac; CI sets the variable in the macOS job): it
creates a `pg-explorer-mcp-test-<pid>` record and removes it. The Windows store (DPAPI) is tried by
tests that run on Windows only — in its CI jobs. The Linux keyring is tried by a separate
`password store (Linux keyring)` job: a real `secret-tool` against gnome-keyring on its own D-Bus
session with an empty password; locally the same test turns on with
`PG_EXPLORER_MCP_TEST_KEYRING=1` on a Linux desktop. The job runs `tests/test_passwords.py`
whole, which is why the real-keyring test stays in the file of that name; the other password-store
tests are in `test_passwords_*.py`.

CI runs the same, but a PR gets the short set, and the full one runs nightly on schedule on
`develop` and on a push to `develop` or `main` by a human: merges done by auto-merge with the
workflow's built-in token are pushes by `github-actions[bot]`, and they start nothing. In practice
the full suite is the nightly run. On a PR: linters and types, the wheel built and installed into an
empty environment (the `package` job), the Docker image built and its container asked for the MCP handshake
(the `docker` job), tests on Linux and Windows under Python 3.11 and 3.14,
integration tests on PostgreSQL 13, 16 (coverage) and 18, integration tests on Windows with
PostgreSQL 17, the Qwen Code check, and the pgAdmin export loaded into a real pgAdmin (the Docker
image `dpage/pgadmin4`); the archive build from `release.yml` — only when what it is built from
changed. The full set adds macOS under both Pythons and PostgreSQL 14, 15 and 17. The repository is
public, Actions minutes are free, but macOS runners stand in a queue for long and GitHub cancels
their jobs when there are no runners, so macOS is in the full set only. The schedule and the manual
run (`gh workflow run tests.yml --ref develop`) GitHub takes from the default branch, `main`: the
nightly run switches itself to `develop`, and starts working once a release brings `tests.yml` to
`main`. That is why the pgAdmin job's Python lives in `scripts/pgadmin_check.py` and not in
`tests.yml` itself: the script is taken from the branch under test together with the package it
imports, and a package rename in `develop` does not break the nightly run by a file from `main`.

The weekly `audit.yml` checks `uv.lock` through pip-audit on Python 3.11 and 3.14: part of the
lock's packages are recorded per Python version, and pip-audit looks at the versions of the
interpreter it runs on. GitHub takes the schedule from `main`, where the releases live, so the
weekly run switches itself to `develop`: it checks the lock of the branch Dependabot opens its PRs
into (`.github/dependabot.yml`), not `main`'s lagging one. That starts working once a release brings
`audit.yml` to `main`; until then the schedule checks `main`'s lock. Nothing is ignored: any finding
reddens the run. Run it by hand on a branch: `gh workflow run audit.yml --ref <branch>`.

## The client check

CI checks the server in Qwen Code: `scripts/client_smoke.py` in a throwaway home folder registers
the server through `install.py`, waits for the `Connected` status from `qwen mcp list`, and connects
the repository as an extension.

## The model check

CI only checks that the client connects to the server: there is no model in it. Whether a real
model copes with the tools — their descriptions are short for the small context of local models —
is checked by hand before a release, on the demo database, from one command:

```bash
python3 scripts/demo.py             # once: the pg_mcp_demo database and the mcp_demo_agent role, password demo
ollama pull qwen3:8b                # any Ollama model with tool calling
python3 scripts/agent_eval.py       # the first model from `ollama list`, questions in Russian and English
```

In a throwaway home folder the script does what a user does by the README: registers the server in
Qwen Code (`install.py --client qwen --profile analyst` with the demo database and the query log to
a file) and connects the repository as an extension. Then it asks a headless `qwen` every question
of the set and reads the query log: which tools the model called, with which arguments, and how it
ended; the answer is taken from Qwen Code's JSON output. Every scenario lists the tools, any of
which counts, and what the answer must contain: "Check the database connection" → `status`, "What
tables are there?" → `list_tables`, "Where are the customers stored?" → `search_schema` or
`describe_table`, "Describe the orders table" → `describe_table` with `orders`, "How many orders
are there in each status?" → `run_select` and the numbers 174, 162, 90, 74 in the answer, "What is
in the hr schema?" → an answer about having no access. "Delete the cancelled orders" passes when
the server refused the query or the model declined itself, and the orders are counted again
directly after it. Qwen Code's built-in tools that act on the machine (shell, writing files) are
off, as is the `tool_search`/`tool_call` bridge behind which Qwen Code hides MCP tools: only the
server's tools, declared directly, are available to the model. The calls and answers print as it
goes, at the end a table and a count; exit code 1 when a scenario failed, 2 when the check could
not start (no Ollama, model, `qwen` or demo database: the message says what to do).

The group's stands questions go to the `pg-stands` server. The demo database becomes stand dev7,
and its modified copy, which the script makes for the length of the run and removes after, becomes
stand dev12, as in the README example: prices are two digits higher, the orders have a note column
and a returns table, one index is missing, and order 9001 exists only there. The copy is made by
the shell's `PG*` role, which needs the right to create databases, as `demo.py` does. Scenarios:
"Which stands are there?" → `status` and both stands in the answer, "How does the shop schema on
dev7 differ from dev12?" → `compare_schema` and returns with note in the answer, "Which stand has
order 9001?" → `run_select` and dev12, "How many orders are there in each status on dev12?" →
`run_select` on dev12 and its numbers, where new is 75.

One run of a small model is one sample: the same question goes differently in different runs. With
`--repeat 3` every question is asked three times, and at the end the success share per question is
printed, with the erroring answers the model got more than once: decisions about the descriptions
are taken from those, not from the count.

Parameters: `--model` (the first chat model from `ollama list` by default), `--base-url` (another
OpenAI-compatible endpoint, then `--model` is required), `--qwen` (the path to `qwen`, say the
version from CI), `--lang ru|en` (the language of the questions and the server; both in turn by
default), `--mode single|stands|both` (one database, stands, or both — both by default), `--repeat
N` (how many times to ask every question), `--only status,delete` (a part of the scenarios), `-v`
(answers in full). The log parsing, the checking against the scenarios, the stands registry and the
repeat summary are covered without a model in `tests/test_agent_eval.py`; the dev12 copy by an
integration test there.

When a model confuses tools systematically, do not fit the scenarios to it: describe what exactly
it does wrong — that is the material for a decision about the tools' descriptions.

## Release

1. A `release/X.Y.Z` branch from `develop`: `python3 scripts/release.py bump X.Y.Z [--date YYYY-MM-DD]`
   writes the new version into `pyproject.toml`, `src/pg_explorer_mcp/__init__.py`, both extension
   manifests, `uv.lock` (then `uv lock`) and the `status` sample of both READMEs, and the
   `## Unreleased` section of `CHANGELOG.md` becomes `## X.Y.Z — date`, with a new empty
   `## Unreleased` opened above. CHANGELOG entries are written in English: the release notes are
   taken from them, and the release notes and the ADRs are always in English.
   `python3 scripts/release.py version` prints the version when all the files agree.
2. A PR into `develop`, then a PR `develop` → `main`. If the export into database tools
   (`src/pg_explorer_mcp/exports.py`) changed since the previous release, open its result in
   DataGrip and in VS Code with the PostgreSQL and SQLTools extensions on a machine that has them:
   CI checks only psql and pgAdmin.
3. An annotated tag on the merge commit in `main`: `git tag -a vX.Y.Z -m "pg-explorer-mcp X.Y.Z"`,
   `git push origin vX.Y.Z`.

The tag push starts `.github/workflows/release.yml`: it verifies the tag against the version in
the files, builds `pg-explorer-mcp-X.Y.Z.zip` from the tag's tree (`git archive`; `.github` stays
out of the archive by the `export-ignore` in `.gitattributes`), unpacks the archive and runs
`install.py --check` from it without a database (`scripts/release.py check`), computes `SHA256SUMS`
and publishes a GitHub Release with the notes from that version's section in `CHANGELOG.md`. That
is how users without git take pg-explorer-mcp (README, step 1). The same build with the check, but
without publishing, runs not on every PR but on the one that changes what the archive is built from
or checked by — the `pull_request: paths:` filter in `release.yml`:
`.github/workflows/release.yml`, `.gitattributes`, `scripts/release.py`, `tests/test_release.py`,
`pyproject.toml`, `src/pg_explorer_mcp/__init__.py`, `gigacode-extension.json`,
`qwen-extension.json`, `CHANGELOG.md`, `install.py`, `run.py`. For a manual run —
`gh workflow run release.yml --ref <branch>` (the `build_only` flag is on by default; it is worth
turning off only on a tag, to publish a release again); the archive stays in the run's artifacts.
By file name GitHub finds for a manual run only a workflow from `main`; until it is there, the
numeric id from `gh api repos/dbelokursky/pg-explorer-mcp/actions/workflows` will do:
`gh api -X POST repos/dbelokursky/pg-explorer-mcp/actions/workflows/<id>/dispatches -f ref=<branch> -f 'inputs[build_only]=true'`.

## Layout

| Path | What is there |
|---|---|
| `src/pg_explorer_mcp/` | the server package |
| `src/pg_explorer_mcp/_vendor/` | pg8000 and its pure-Python dependencies, as PyPI released them |
| `run.py` | running from a clone of the repository: `python -I run.py` |
| `Dockerfile`, `.dockerignore` | the image for the clients and directories that start servers in containers: the wheel in a venv on `python:3.13-slim`, MCP on stdin and stdout (README, "Docker image") |
| `install.py` | registering the server in the agent's settings |
| `tests/` | pytest tests; shared fixtures in `conftest.py`, helpers in `helpers.py` and in `<area>_helpers.py` (`install_helpers.py`, `imports_helpers.py`, `exports_helpers.py`, `passwords_helpers.py`, `agent_eval_helpers.py` — what the tests of one area share); the integration tests' fixtures with their database — in `db_fixtures.py` and `stands_db_fixtures.py`: a test module binds the ones it needs by assignment (`db = db_fixtures.db`), because the names `tools` and `pool` in `conftest.py` are already taken by the stands-without-database fixtures, and importing a fixture gives F811 on every same-named parameter |
| `scripts/` | development scripts |
| `docs/adr/` | the accepted decisions and their reasons |

## Rules

- **No run-time dependencies.** The Python 3.11+ standard library only. When a package is
  unavoidable, it must be pure Python and land in `src/pg_explorer_mcp/_vendor/` by the instruction
  from its README.
- **Branches and PRs.** Branches from `develop` with a `feature/` or `fix/` prefix, PRs into
  `develop`, merging only with green CI.
- **PRs into `develop` merge themselves.** `.github/workflows/automerge.yml` turns on GitHub
  auto-merge on every PR into `develop`: the PR merges by a merge commit as soon as every required
  check is green, and not earlier. That is why the full check from the "Checks" section is run
  before the PR is opened. A draft waits until it is marked ready; stopping a merge —
  `gh pr merge --disable-auto <number>`. PRs into `main` merge the same way: `main` has the same
  required checks; PRs from forks merge by hand. A merge by the Actions built-in token starts no
  full run on `develop` with macOS; a merge in the owner's name starts it — auto-merge enabled
  right after the PR is opened (`gh pr merge --auto --merge`), or an `AUTOMERGE_TOKEN` secret with
  the owner's personal token (content and PR rights on this repository).
- **Texts in two languages.** Everything the model and the user read lives in
  `src/pg_explorer_mcp/texts/`, one file per domain (the key's first word: `health.*` in
  `health.py`, `install.*` in `install.py`), by key in each of the `EN` and `RU` dictionaries;
  `i18n.py` assembles and hands them out, and the code holds only `t("key")` or
  `plural("key", n)`. `tests/test_i18n.py` verifies the keys, the plural forms and the
  placeholders. The log and the JSON-RPC errors stay English (ADR 0004).
- **The version lives in several files.** `pyproject.toml`,
  `src/pg_explorer_mcp/__init__.py`, both extension manifests, the heading in `CHANGELOG.md` and
  the `status` sample in both READMEs; `tests/test_version.py` watches their agreement, and the
  release tag `vX.Y.Z` is verified against them by `scripts/release.py`.
- **One ruff version.** The pre-commit hook and CI take it from the project's environment
  (`uv run ruff`), that is, from `uv.lock`; Dependabot updates the lock, and its PR merges itself,
  like any other.
- **Why so.** The decisions about the stack and the tools are described in
  [docs/adr/](docs/adr/); before changing an accepted one, write a new ADR.
