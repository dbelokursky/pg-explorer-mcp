# pg-explorer-mcp

**English** | [Русский](README.ru.md)

Called pg-mcp until 0.8.0: what to do after an update is in [Updating and removing](#updating-and-removing).

[![tests](https://github.com/dbelokursky/pg-explorer-mcp/actions/workflows/tests.yml/badge.svg?branch=develop)](https://github.com/dbelokursky/pg-explorer-mcp/actions/workflows/tests.yml)
[![release](https://img.shields.io/github/v/release/dbelokursky/pg-explorer-mcp)](https://github.com/dbelokursky/pg-explorer-mcp/releases)
[![downloads](https://img.shields.io/github/downloads/dbelokursky/pg-explorer-mcp/total)](https://github.com/dbelokursky/pg-explorer-mcp/releases)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

An MCP server that gives an agent **read-only** access to a PostgreSQL database, or through one entry to
[dozens of stands](#many-stands). The agent sees the database structure, can look at sample rows and
query plans, and analysts can run their own `SELECT`s.
Nothing can change data, structure or settings through this server.

Works with any MCP client that starts servers over stdio, such as Claude Code or Qwen Code.
Runs on Python 3.11+ with nothing to install: the pg8000 driver ships inside the repository. Speaks
English or Russian.

## Contents

- [What it does](#what-it-does)
- [Quick start](#quick-start)
- [Try it on the demo database](#try-it-on-the-demo-database)
- [Installation step by step](#installation-step-by-step)
- [Docker image](#docker-image)
- [Usage](#usage)
- [Catalog diagnostics](#catalog-diagnostics)
- [Many stands](#many-stands)
- [Group profiles](#group-profiles)
- [Glossary](#glossary)
- [Saved queries](#saved-queries)
- [Language](#language)
- [Security](#security)
- [Query log](#query-log)
- [Settings](#settings)
- [For DBAs: a role for the agent](#for-dbas-a-role-for-the-agent)
- [Troubleshooting](#troubleshooting)
- [Updating and removing](#updating-and-removing)
- [FAQ](#faq)
- [Development](#development)

## What it does

| Tool | What it does | Profiles |
|---|---|---|
| `status` | which database, as which role, which profile and language, which limits; on failure, what to fix | all |
| `list_schemas` | with [many stands](#many-stands): the databases of a stand and their schemas, those the server has logins for or all that a single login reads | all |
| `list_tables` | tables, views and foreign tables the role can read, with estimated row counts and comments | all |
| `search_schema` | tables, views and columns whose name or comment contains a piece of text, in every readable schema; for large databases | all |
| `describe_table` | columns with types, `NOT NULL`, defaults and comments, and how an identity or generated column makes its values; keys, tables referencing it, indexes | all |
| `schema_diagram` | the data model as a Mermaid diagram the agent shows as a picture: the tables of a schema with their keys and foreign keys, or one table with its neighbours | all |
| `compare_schema` | with [many stands](#many-stands): how one schema differs between two stands: tables and views, what a view selects, columns (identity and generated ones included), constraints, indexes | all |
| `db_health` | catalog diagnostics: buffers, maintenance, index candidates, sequence headroom and sizes; no monitoring roles | `explore`, `analyst` |
| `sample_rows` | a few rows of a table, optionally only some columns | `explore`, `analyst` |
| `explain_query` | a query plan without running the query; in the `analyst` profile also with real timings (`ANALYZE`) | `explore`, `analyst` |
| `run_select` | one read-only statement: `SELECT`, `WITH … SELECT`, `VALUES`, `TABLE`, `EXPLAIN`, `SHOW` | `analyst` |
| `run_saved_query` | one of the queries this group wrote into `queries.conf`, by name; an unknown name lists them | `explore`, `analyst` |
| `top_queries` | the database's heaviest queries by total time, from `pg_stat_statements`: texts without literals, call counts, timings, rows ([ADR 0014](docs/adr/0014-top-queries.md)) | `analyst`, with `PG_EXPLORER_MCP_TOP_QUERIES=1` |

The group's administrator picks the profile at installation: [details](#group-profiles).

## Quick start

You need Python 3.11+, Qwen Code (or another MCP client) and a database role from your DBA.

```bash
git clone https://github.com/dbelokursky/pg-explorer-mcp.git
cd pg-explorer-mcp
export PGHOST=db.example.com PGDATABASE=app PGUSER=mcp_agent   # where the database is, which role
python3 install.py --client qwen --lang en                       # register and check
qwen extensions link "$(pwd)"                                    # context and the /pg:setup command
```

Put the password where the server keeps it: `python3 install.py password` asks for it in the
terminal ([how](#4-the-password-goes-into-the-password-store)). Restart Qwen Code and ask the agent:
"Check the database connection".

There is a shorter way too: link the extension (`qwen extensions link`), restart Qwen Code and run
`/pg:setup` in it. The agent finds Python, runs `install.py` and works through the hints itself.

No git? `pip install pg-explorer-mcp` (or `uvx pg-explorer-mcp` for one run without installing)
puts the `pg-explorer-mcp` command on the PATH — the same server, the password store and the read-only
checks, without `install.py` and its agent settings: point your client at the command with the `PG*`
environment of your own ([ADR 0016](docs/adr/0016-pypi.md)):

```json
{
  "mcpServers": {
    "pg": {
      "command": "pg-explorer-mcp",
      "timeout": 30000,
      "env": {
        "PGHOST": "db.example.com",
        "PGDATABASE": "app",
        "PGUSER": "mcp_agent",
        "PG_EXPLORER_MCP_PASSWORD_STORE": "keyring"
      }
    }
  }
}
```

Already have the stand connections in DBeaver, DataGrip or `pg_service.conf`? `python3 install.py import dbeaver`
(or `import datagrip`) shows what it would bring in, and `/pg:import` does the same through the agent:
[many stands](#many-stands).

## Try it on the demo database

The answers shown in [Usage](#usage) come from a small demo database: a shop the agent may read and an
`hr` schema it may not. `scripts/demo.py` makes it on any PostgreSQL where your `PG*` variables may
create a database and a role (a fresh local PostgreSQL will do):

```bash
python3 scripts/demo.py                                     # pg_mcp_demo and the role mcp_demo_agent, password demo
python3 install.py password --host localhost --database pg_mcp_demo --user mcp_demo_agent   # type: demo
PGDATABASE=pg_mcp_demo PGUSER=mcp_demo_agent python3 install.py --client qwen --profile analyst
```

Restart the agent and ask it: "How many orders are there per status?", "Describe the orders table",
"What is in the hr schema?". The data is the same on every copy (`docs/demo.sql` builds it with
arithmetic, not `random()`), so the agent's answers match the examples in this README.
`python3 scripts/demo.py --drop` removes the database and the role. The third command names the client of
the quick start (`--client qwen`); for GigaCode CLI, the default of `install.py`, leave the option out.

## Installation step by step

### 1. The code

```bash
git clone https://github.com/dbelokursky/pg-explorer-mcp.git
```

Without git, take `pg-explorer-mcp-<version>.zip` from the latest release on the
[Releases page](https://github.com/dbelokursky/pg-explorer-mcp/releases) and unpack it anywhere: inside is a `pg-explorer-mcp` folder
with everything the server needs, and `SHA256SUMS` next to the archive holds its checksum. The archive
carries a provenance attestation: `gh attestation verify pg-explorer-mcp-<version>.zip --repo dbelokursky/pg-explorer-mcp`
confirms that GitHub built it from this repository's tag. Do not move the folder afterwards: its path
goes into the agent settings. If you do move it, repeat step 5.

### 2. Python 3.11 or newer

| System | How to check | Where to get it |
|---|---|---|
| macOS | `python3 --version` | comes with the Command Line Tools (installing `git` brings them) |
| Linux | `python3 --version` | your distribution's `python3` package |
| Windows | `py -3 --version` or `python --version` | the installer from python.org, or the "embeddable package" zip, which unpacks without admin rights |

Nothing needs to be installed with pip.

### 3. Where the database is

The server reads the same environment variables as `psql`. Set them in the terminal you run
`install.py` from, and the script copies them into the server settings.

macOS and Linux:

```bash
export PGHOST=db.example.com PGPORT=5432 PGDATABASE=app PGUSER=mcp_agent
```

Windows (PowerShell):

```powershell
$env:PGHOST = "db.example.com"; $env:PGDATABASE = "app"; $env:PGUSER = "mcp_agent"
```

For TLS with certificate checks add `PGSSLMODE=verify-full` and `PGSSLROOTCERT=<path to the CA>`.
All variables are listed under [settings](#settings).

### 4. The password goes into the password store

The server keeps its passwords in the secure storage of the system, encrypted by the system itself,
and takes the password of its own login from there. Never put it into the agent settings and never
send it in the chat: type it where the server can keep it.

```bash
python3 install.py password        # asks for the password and does not show it
```

Without options the password is for the database that `PGHOST`, `PGPORT`, `PGDATABASE` and `PGUSER`
of the shell name; `--host`, `--port`, `--database` and `--user` name another one, and `--stand`
with `--schema` the login of a stand ([many stands](#many-stands)).

| System | Where the system keeps it | What it needs |
|---|---|---|
| macOS | the login keychain, record `pg-explorer-mcp` / `passwords` | nothing: the `security` tool is part of macOS |
| Windows | `%APPDATA%\pg-explorer-mcp\passwords`, sealed by DPAPI for the Windows account | nothing |
| Linux | the keyring of the desktop (Secret Service: GNOME Keyring, KWallet, KeePassXC), record `pg-explorer-mcp` / `passwords` | the `secret-tool` utility: `sudo apt install libsecret-tools` (Debian, Ubuntu), `sudo dnf install libsecret` (Fedora, RHEL) |

A password changed in the store is used by the next connection without a restart. `status` says which
store is in use and where the password came from. On a system that has none the server keeps no
password, and `status` says that too; when the tool of Linux is missing, `install.py password` names
what to install.

**Those who already have `~/.pgpass`.** The server still reads the libpq password file, and warns in
`status` that the password is in clear text. `python3 install.py password --move` carries the password
of a login over into the store and removes its line from the file, keeping a dated copy of the file;
a line with `*` stays, as it may serve other logins. From then on the store wins for that login.

`PG_EXPLORER_MCP_PASSWORD_STORE=off` switches the store off, for a machine where the storage of the
system must not be touched.

### 5. Register the server with the agent

```bash
python3 install.py --client qwen                                  # Qwen Code, profile explore, language from the system locale
python3 install.py --client qwen --profile analyst --lang en      # profile and language spelled out
py -3 install.py --client qwen                                    # Windows
```

What the script does:

1. backs up the agent settings (`~/.qwen/settings.json.bak-<date>`);
2. adds the server `pg` to `mcpServers`: the Python that runs the script, the path to `run.py`, the
   `PG*` variables from the terminal (except `PGPASSWORD`), the profile and the language;
3. starts the server the way the agent will, calls `status` and prints the answer. Exit code 0 means
   the database is reachable. It is 1 also when the server could not be added to the settings at step 2:
   the reason is printed, and the check is not run.

`python3 install.py --check` only starts the server and calls `status`; it changes nothing.

This is the entry in `~/.qwen/settings.json` after `install.py --client qwen --profile analyst --lang en`:

```json
{
  "mcpServers": {
    "pg": {
      "command": "/usr/bin/python3",
      "args": ["-I", "/Users/me/pg-explorer-mcp/run.py"],
      "timeout": 30000,
      "env": {
        "PGHOST": "db.example.com",
        "PGDATABASE": "app",
        "PGUSER": "mcp_agent",
        "PG_EXPLORER_MCP_PROFILE": "analyst",
        "PG_EXPLORER_MCP_LANG": "en"
      }
    }
  }
}
```

If `settings.json` contains comments, the script leaves it alone and prints the snippet to add by hand.

#### Several databases

One clone serves any number of databases: register each further one under its own name. Its entry becomes
`pg-<name>` next to `pg`, with its own connection, profile, language and query log:

```bash
PGDATABASE=sales python3 install.py --name sales
PGDATABASE=hr PGUSER=mcp_hr python3 install.py --name hr --profile schema
```

The agent then gets the tools of every entry, and the `status` of each names its server and database.

#### Other agents and editors

`--client` registers the server with other MCP clients as well, in each one's own file and format (without it
the server goes to GigaCode CLI):

| `--client` | Where the entry goes |
|---|---|
| `gigacode` | `~/.gigacode/settings.json`: GigaCode CLI, where the server goes when `--client` is not given |
| `qwen` | `~/.qwen/settings.json` |
| `vscode` | the user `mcp.json` of VS Code (GitHub Copilot agent mode), under `servers` |
| `cursor` | `~/.cursor/mcp.json` |
| `windsurf` | Windsurf, now Devin Desktop: `~/.config/devin/mcp_config.json`, or the older file where one is in use |
| `cline` | `~/.cline/data/settings/cline_mcp_settings.json`, shared by Cline in VS Code, JetBrains and its CLI |
| `roo` | the settings file of the Roo Code extension in VS Code (the extension is no longer developed) |
| `continue` | a block file `~/.continue/mcpServers/pg.yaml` |
| `lmstudio` | `~/.lmstudio/mcp.json` |
| `claude-desktop` | the app's `claude_desktop_config.json` |
| `junie` | `~/.junie/mcp/mcp.json` |
| `jetbrains` | nothing is written: AI Assistant keeps its servers in Settings, so the entry is printed to paste |

```bash
python3 install.py --client cursor            # write into Cursor's file (with a backup) and check
python3 install.py --client vscode --print    # only show the entry and where it goes
```

`--print` suits a client this list lacks, or a file you would rather edit yourself. A file with comments
is never rewritten: `install.py` prints what to add instead. Run at a terminal, `install.py` notices the
other clients installed on this machine once it has registered the server and offers to add it there
too. The extension (the context and the `/pg:` commands) exists for Qwen Code and for GigaCode CLI, the
client Qwen Code is the open-source base of.

### 6. The extension

```bash
qwen extensions link /path/to/pg-explorer-mcp
```

The extension gives the agent a short context (where to start, never to ask for passwords in the chat,
to answer in the user's language), the `/pg:setup` command for installing and repairing the server,
`/pg:import` for bringing stand connections in from DBeaver or `pg_service.conf`, and `/pg:diagram` for
drawing a data model and saving it next to the project.

### 7. Check

Restart the agent so it starts the server with the new settings, and ask: "Check the database
connection". The agent calls `status` and tells you what it says.

## Docker image

The repository's `Dockerfile` builds the server into an image, for the clients and directories that start MCP
servers in containers; the [Glama listing](https://glama.ai/mcp/servers/dbelokursky/pg-explorer-mcp) builds it
and starts the container to list the tools.

```bash
docker build -t pg-explorer-mcp .
docker run -i --rm -e PGHOST=db.example.com -e PGDATABASE=app -e PGUSER=mcp_agent -e PGPASSWORD=… pg-explorer-mcp
```

The container speaks MCP on its stdin and stdout, as the command does: a client starts it with `docker run -i`
and passes the `PG*` variables of its own with `-e`. A container has no
[password store](#4-the-password-goes-into-the-password-store), so the password goes in as `PGPASSWORD` or in a
password file mounted at `/home/mcp/.pgpass`. The image is Debian with Python 3.13, runs as the user `mcp`,
needs no port, and has no `HEALTHCHECK` to wait for.

## Usage

Talk to the agent in plain words; it picks the tools.

| You ask | The agent calls |
|---|---|
| "Check the database connection" | `status` |
| "Which tables are in the shop schema?" | `list_tables` |
| "Where are the customers stored?" | `search_schema` |
| "Describe the orders table" | `describe_table` |
| "Draw the data model of the shop" | `schema_diagram` |
| "Show me a few orders" | `sample_rows` |
| "Why is this query slow: …" | `explain_query` |
| "How many orders are there per status?" | `run_select` (profile `analyst`) |

Below are real answers of the tools on a demo database. The model reads them, and you see them in the
agent's interface.

`status`:

```text
pg-explorer-mcp 0.18.0 on Python 3.11.9, installed at /Users/me/pg-explorer-mcp
server name: pg
access: read only. Nothing can be inserted, changed or deleted through this server: decline such requests instead of asking the user to confirm them.
target: mcp_demo_agent@localhost:5432/pg_mcp_demo (sslmode=prefer)
password store: the login keychain of macOS (record pg-explorer-mcp/passwords)
password: from the password store
profile: analyst (status, list_tables, search_schema, describe_table, schema_diagram, db_health, sample_rows, explain_query, run_select)
language: en
query log: off
database: connected to pg_mcp_demo as mcp_demo_agent, PostgreSQL 16.15
limits: read only = on, statement timeout = 5s, list_tables returns at most 200 entries, answers are cut at 8000 characters
```

`list_tables`: table comments help the model see what lives where.

```text
shop.customers | table | ~50 rows | Покупатели
shop.order_items | table | ~2.2k rows | Позиции заказов: цена фиксируется на момент заказа
shop.orders | table | ~500 rows | Заказы
shop.products | table | ~20 rows | Каталог товаров
```

`search_schema` with `text: "customer"` finds the table and a column of another table:

```text
shop.customers | table | ~50 rows | Покупатели
shop.orders.customer_id integer NOT NULL
```

`describe_table` for `shop.orders`:

```text
shop.orders | table | ~500 rows | Заказы
columns:
  id integer NOT NULL
  customer_id integer NOT NULL
  status text NOT NULL  -- new, paid, shipped или cancelled
  created_at timestamp with time zone NOT NULL
constraints:
  orders_pkey: PRIMARY KEY (id)
  orders_customer_id_fkey: FOREIGN KEY (customer_id) REFERENCES shop.customers(id)
  orders_status_check: CHECK (status = ANY (ARRAY['new'::text, 'paid'::text, 'shipped'::text, 'cancelled'::text]))
referenced by:
  shop.order_items: FOREIGN KEY (order_id) REFERENCES shop.orders(id)
indexes:
  CREATE INDEX orders_created_idx ON shop.orders USING btree (created_at)
  CREATE INDEX orders_customer_idx ON shop.orders USING btree (customer_id)
  CREATE UNIQUE INDEX orders_pkey ON shop.orders USING btree (id)
```

The comments come from the database itself, so they stay in whatever language they were written in.

`schema_diagram` with `schema: shop` answers with the source of a Mermaid diagram, which the agent shows
as a picture; `columns: all` adds every column with its comment, and `table` with `depth` draws one
table with its neighbours by foreign keys:

```mermaid
erDiagram
  %% schema shop: 4 tables, 3 relationships
  customers {
    integer id PK
    text email UK
  }
  order_items {
    integer order_id PK, FK
    integer product_id PK, FK
  }
  orders {
    integer id PK
    integer customer_id FK
  }
  products {
    integer id PK
  }
  order_items }o--|| orders : order_id
  order_items }o--|| products : product_id
  orders }o--|| customers : customer_id
```

`sample_rows` with `columns: "id, status, created_at"` and `limit: 3`:

```text
shop.orders:
id | status | created_at
1 | shipped | 2026-01-01 09:00:00+02:00
2 | paid | 2026-01-01 16:00:00+02:00
3 | cancelled | 2026-01-01 23:00:00+02:00
(3 rows shown, there are more: narrow the query with WHERE, ORDER BY or LIMIT)
```

An error is a hint as well: the model sees what to fix and tries again.

```text
No column 'total' in shop.orders. Columns: id, customer_id, status, created_at.
DELETE is not allowed: this server only reads, so tell the user the change cannot be made here. Read-only statements: SELECT, WITH ... SELECT, VALUES, TABLE, EXPLAIN and SHOW.
No readable table or view named 'salaries' in schema 'hr'. Call list_tables to see what exists.
```

The last line is about the `hr` schema, which the role has no rights to: the tools show none of its tables.

### Catalog diagnostics

Ask "Check the database health" to call `db_health`. It takes an optional `schema`; with many stands,
`stand` is required and `database` selects one database. Without it, the tool checks the stand's databases
within one query budget. It is available in `explore` and `analyst`.

**How to call it.** After updating, restart the MCP server (or the client that starts it). Ask the
agent in plain language; it selects `db_health` and passes the arguments below. The stand, database
and schema names are examples: substitute names from your configuration.

| Request | Connection mode | `db_health` arguments |
|---|---|---|
| "Check the health of the connected database" | Single database | `{}` |
| "Check the shop schema in the connected database" | Single database | `{"schema":"shop"}` |
| "Check database health on dev1" | Many stands | `{"stand":"dev1"}` |
| "Check the orders database on dev1" | Many stands | `{"stand":"dev1","database":"orders"}` |
| "Check the billing schema in the orders database on dev1" | Many stands | `{"stand":"dev1","database":"orders","schema":"billing"}` |

For an MCP client that lets you call tools directly, select `db_health` and supply the JSON arguments
from the table. For example, the tool name and arguments of one call are:

```json
{
  "name": "db_health",
  "arguments": {"stand": "dev1", "database": "orders", "schema": "billing"}
}
```

On a single-database connection, only `schema` is accepted. On a stand connection, `stand` is required;
`database` and `schema` narrow the report. Use `status` and `list_schemas` to find configured stands and
schemas. If the tool is missing, check the installed version (0.9.0 or newer) and profile in `status`:
the `schema` profile does not offer it. Ask the administrator to select `explore` or `analyst` and restart
the MCP server after changing its configuration.

**How to read the result.** The first line records collection status for each check:

| Status | Meaning |
|---|---|
| `ok` | The check ran; this does not mean the database is healthy. |
| `limited` | More than five entries matched; the section shows only the first five. |
| `unavailable[SQLSTATE]` | The check failed; the code identifies the database error, for example `42501` for insufficient privileges. |
| `unavailable` | The database connection was unavailable. |
| `not_completed` | The check did not finish, or was not started after the time budget or connection failure. |

Sequence entries include `unknown_values_in_scope`: the count of sequences with unknown current values
across the selected scope, including entries outside the first five. `state: no_sequence_privilege`
means the current role cannot read the sequence value. If the report is truncated or a section says
`limited`, repeat the call with a narrower `schema` or `database`.

The report includes collection time, server version, primary/replica, `track_counts` and the database
statistics reset time; heap/index buffer counters and hit ratios; estimated live/dead rows, changes
since analyze and vacuum/analyze timestamps; indexes with no observed scans and equivalent index
candidates; sequence headroom; and table/index sizes. Physical partition leaves are listed separately,
without parent totals. Sizes include TOAST in the table component, not the table's indexes.

These are leads for investigation, not proof of the cause of a slowdown or instructions to drop indexes.
Counters may cover an unknown period, can be reset per object and describe local replica activity;
uptime is not their age. A buffer miss can still hit the OS cache. NULL means unknown, not zero.
The report does not estimate bloat, read query texts, scan application rows or perform repairs.

Only readable relations are included; with schema-specific stand logins, the registry determines the
schema scope, as for the other catalog tools. Sequence checks also include sequences owned by visible
table columns. `docs/role.sql` does not grant sequence access: missing privileges appear explicitly.
A DBA can optionally run `GRANT SELECT ON SEQUENCE app.orders_id_seq TO mcp_agent` for chosen sequences.
Do not grant `pg_monitor` or `pg_read_all_stats`. Cached sequence values give a conservative headroom
estimate; descending sequences and `CYCLE` are handled separately. Unused sequences have unknown values.

Each section shows at most five objects and says when more exist. Sequence entries prioritize the
least known headroom and report how many values are unknown in the selected scope. A compact status
line precedes the details so truncation does not hide failed or unfinished checks. A denied or failed
check leaves the other sections available. Queries share a 15-second budget (also capped by the configured per-statement
timeout); connection and transport timeouts still apply. The normal response-size limit can further
truncate a report. Narrow `schema` or `database` for detail. See [ADR 0009](docs/adr/0009-db-health.md).

### Data model diagrams

`schema_diagram` (and the `/pg:diagram` command of the extension) draws the structure of the database as a
Mermaid `erDiagram`. The answer is text, and GitHub, GitLab, Obsidian, VS Code and agent chats show it as a
picture.

**What it can draw:**

- **A whole schema** (`schema`): its tables, partitioned and foreign tables, the foreign keys among them, and
  the tables of other schemas that this schema refers to. Tables of other schemas that refer to this one are
  left out, so a table everybody refers to does not pull in the whole database.
- **One table with its neighbours** (`table` and `depth` from 0 to 3, 1 by default): the tables within
  that many foreign keys of it, in either direction.
- **The same on a stand**: with [many stands](#many-stands) pass `stand` and `schema`; the first line of
  the diagram is a `%%` comment saying stand / database / schema.

**How much of each table:**

| `columns` | What a table shows |
|---|---|
| `keys` (the default) | the key columns: `PK`, `FK`, `UK` |
| `all` | every column, with its comment cut to 60 characters |
| `none` | only the table name; the relationships stay |

**What a relationship line means:**

| Line | Foreign key |
|---|---|
| `}o--\|\|` | many to one, the key columns are `NOT NULL` |
| `}o--o\|` | many to one, the key may be empty |
| `\|o--\|\|`, `\|o--o\|` | one to one: the key is on the primary key or on unique columns |

The relationship is labelled with the key columns.

**When it does not fit.** An answer has a budget of 8000 characters (`PG_EXPLORER_MCP_MAX_RESPONSE_CHARS`).
A diagram either fits whole or is not sent: first the columns are left out, then the keys, and a
`%%` comment at the top says so. If even the tables and relationships do not fit, the answer says to draw a
part of it with `table` and `depth`.

**Names.** A table name with a dot, Cyrillic or a leading digit is put in quotes (`"hr.employees"`,
`"заказы"`). A column name keeps letters, digits, `_` and `-`, and gets a `_` before a leading digit. A
type is one word: `varchar(50)`, `timestamptz`, `numeric` without `(10,2)`. Cyrillic column names need
Mermaid 11 or newer.

**What it does not draw:** views (they have no keys), data (no row is read), defaults and indexes. For a
column's exact type and the indexes of a table, ask for `describe_table`.

To keep the picture, ask the agent to save it: `/pg:diagram` writes the block into `<schema>.md` (or the
bare source into `<schema>.mmd`) next to the project, and `mmdc -i <schema>.mmd -o <schema>.svg` from
mermaid-cli turns it into an SVG. The reasoning is in [ADR 0008](docs/adr/0008-schema-diagram.md).

### Limits

| What | How much |
|---|---|
| Entries from `list_tables` | at most 200; pass `schema` to narrow the list |
| Matches from `search_schema` | at most 100 |
| Rows from `sample_rows` | 10 by default, at most 50 |
| Rows from `run_select` | at most 200 |
| Plan lines | at most 500 |
| One value in an answer | at most 200 characters |
| Data read for one answer | at most 1 MiB at a time; the rows beyond it are not read, and the answer says so |
| A whole tool answer | 8000 characters (`PG_EXPLORER_MCP_MAX_RESPONSE_CHARS`) |
| One query | 5 seconds (`PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS`) |
| Open connections of an entry for stands | at most 8 (`PG_EXPLORER_MCP_MAX_CONNECTIONS`) |
| Stands in one call (`stands`) | at most 100, asked at the same time; the rows of `run_select` and the matches of `search_schema` are shared among them, at least 10 per stand |

A longer answer is cut at whole lines, and its last line says how much is shown. Local models run with
small context windows, and an answer that is too long can end the agent's session.

## Many stands

When there are dozens of stands (`dev1` to `dev50`, `ift1` to `ift3`), each with several databases and a
login per schema, an entry per connection would cost the model thousands of characters of tool
descriptions in every request. One entry serves them all instead: the tools are described once, and
each call names the stand and the schema.

**1. The registry.** Connections are kept in the `pg_service.conf` format of libpq, a section per schema
named `stand.database.schema`:

```ini
[dev7.demo.shop]
host=dev7-db.example.com

[dev7.demo.hr]
host=dev7-db.example.com

[ift2.demo.shop]
host=ift2-db.example.com
port=6432
user=shop_reader
```

- only `host` is required; `port` (5432), `dbname` (the database part of the name), `user` (the schema
  name), `sslmode`, `sslrootcert` and `connect_timeout` (10 seconds) are optional;
- `host` may list several hosts separated by commas, as libpq takes them: `host=h1,h2` with one `port` for
  both, or `port=6544,6545` with one per host. The server tries them in order and keeps the first that lets
  the login in, so a stand with a standby answers while its primary is down; when none does, the error
  names every host;
- a database whose sections all name one login (a single section is one) is read as a whole through that
  login: `schema` takes any schema the database holds, and `list_schemas` and `list_tables` show what the
  login can read, as for one database; a database with a login per schema keeps to the schemas of the
  registry;
- passwords go into the [password store](#4-the-password-goes-into-the-password-store), one line per login, as
  for one database: `python3 install.py password --stand dev7 --schema billing` (`--database` when the
  schema repeats on the stand). The password file is still read for those who had one before;
- the server reads `~/.pg-explorer-mcp/stands.conf` (on Windows `%APPDATA%\pg-explorer-mcp\stands.conf`, or the file
  `PG_EXPLORER_MCP_STANDS_FILE` names) and your own `~/.pg_service.conf`; with equal names the first file wins.
  While the new folder has no `stands.conf`, the one pg-mcp 0.7.0 wrote to `~/.pg-mcp/` is read, and the
  import and the exports use that folder too. Sections named otherwise are ordinary psql services and stay
  out of it;
- psql reads the same sections: `psql service=dev7.demo.shop`.

**2. The entry.**

```bash
PG_EXPLORER_MCP_STANDS='*' python3 install.py --name stands
```

This registers `pg-stands` next to `pg`. `PG_EXPLORER_MCP_STANDS` switches stands on: `*` takes every stand,
patterns such as `dev*,ift2` take some. The check succeeds once the stands are found: a stand behind a
VPN is reached only when a tool needs it.

**Importing connections.** When the connections already live in DBeaver, in DataGrip or another
JetBrains IDE with database tools, or in a `pg_service.conf` file, let `install.py` bring them in:

```bash
python3 install.py import dbeaver            # a preview: what would go where; nothing is written
python3 install.py import dbeaver --write    # write the registry, keep the passwords in the password store
python3 install.py import datagrip           # DataGrip, IntelliJ IDEA, PyCharm and the other JetBrains IDEs
python3 install.py import datagrip --project ~/IdeaProjects/shop   # and the data sources of a project
python3 install.py import pg-service ~/.pg_service.conf --write
```

The stand comes from the folder (DBeaver's folder, or the group of a JetBrains data source), then the
connection name, then the host, matched with the regular expression `(dev|ift)[-_ ]?\d+`
(`--stand-pattern` changes it); a separator between the letters and the number is dropped, so
`DEV-27` is the stand `dev27`. A connection the pattern matches nowhere
takes its own name as the stand, `IFT-Caldera` becoming `ift-caldera`, and the preview says so. The
database is the connection's, from its URL first, and the section is named after its login: which
schemas that login reads the import cannot know, so the server reads such a database as a whole through
it, and a stand with a login per schema gets a section per login, as before. The preview lists
what would be written and what is left out and why; passwords are never shown. A section the registry
reads already is left out too, and the preview names the file it reads it from: every section of
`~/.pg_service.conf` named `stand.database.schema`, which the server reads where it lies. `--write` rewrites
`~/.pg-explorer-mcp/stands.conf` (adding to what is there, or replacing it with `--prune`) and puts the
passwords into the [password store](#4-the-password-goes-into-the-password-store), a line per login; a
dated copy of the registry is kept, and when anything fails, nothing is changed: the passwords are kept
after the registry is written, and the registry is taken back when they cannot be. The commands of
`install.py` that write take turns: while one writes, it holds a `lock` file next to the registry. Where
the system has no password store, an import with passwords is refused: they would go nowhere. DBeaver's saved
passwords are read from its own files while DBeaver keeps them under its default key; with its secure
storage switched on they stay unknown, and the preview names the `install.py password` command for each
login that needs one by hand. The agent does the same with `/pg:import`, writing only after you confirm.
A running server notices a changed registry on its next call, so an import needs no restart; a registry
file that holds a `password=` line gets a warning in `status`, since a password in the registry is clear
text. A DBeaver connection with several hosts (`h1:6544,h2` with the port 6544, as DBeaver writes it, or a
URL `jdbc:postgresql://h1:6544,h2:6544/db`) keeps them all, and the store gets a line per host, since each
host may be a login of its own. The TLS settings of a DBeaver connection — its SSL handler, the driver
properties or the URL — come along as `sslmode` and `sslrootcert`; a connection with a client certificate
or key, which the registry does not carry, is left out, and the preview says so.

`import datagrip` reads the global data sources of each JetBrains IDE, from its newest version, and
DataGrip's projects in `~/DataGripProjects`; the other IDEs keep data sources in the projects of your
code, and `--project <folder>` brings one of those in. A URL with several hosts
(`jdbc:postgresql://h1:6544,h2:6545/db`) keeps them all, and a host without a port of its own gets 5432,
as in the JDBC driver. The IDEs keep passwords in the system keychain or in KeePass, which the import
never reads: the preview marks those logins and names the `install.py password` command for each. A
password, user or `sslmode` written in the URL itself is taken from there. Data sources that
`install.py export datagrip` wrote are not brought back.

A connection that DBeaver or a JetBrains IDE makes through an SSH tunnel is left out, and the preview
says so, naming the SSH server when the tool's files do (for the IDEs, the SSH configuration in the
project's `.idea/sshConfigs.xml` or in the IDE's settings): its host is the database's as the SSH server
sees it, often `localhost`, and pg-explorer-mcp opens no tunnels. To query such a stand, open the tunnel
yourself, say `ssh -N -L 15432:<database host>:5432 <SSH server>`, then add its section by hand with
`host=localhost` and `port=15432`, and its password with `python3 install.py password --host localhost
--port 15432 --database <database> --user <role>`. A
connection whose tunnel is switched off in the tool is brought in as usual.

**Exporting connections to database tools.** The other way round, `install.py export` puts the stands
into the tools you query them with yourself: a folder or group per stand. These tools cannot read the
server's password store: DBeaver, the JetBrains IDEs, pgAdmin, SQLTools and the PostgreSQL extension of VS
Code ask for each password once and keep it themselves. psql reads no other store than the password file,
so it asks every time — unless you add `--pgpass`, which writes the passwords of the exported connections
into the libpq password file, in clear, keeping a dated copy of the old file. No password is copied
anywhere else.

```bash
python3 install.py export dbeaver                # a preview: what would go where; nothing is written
python3 install.py export dbeaver --write
python3 install.py export pgadmin --write --stands 'dev*,ift2'
python3 install.py export pg-service --write --pgpass   # and the passwords into ~/.pgpass, in clear, for psql
```

| Tool | `export` | What it writes | Then |
|---|---|---|---|
| DBeaver | `dbeaver` | `data-sources-pg-mcp.json` next to DBeaver's `data-sources.json`, or in the folder `--workspace` names | Restart DBeaver |
| DataGrip and the JetBrains IDEs with database tools | `datagrip` | `.idea/dataSources.xml` and `dataSources.local.xml` in `~/.pg-explorer-mcp/datagrip`, or in the project `--project` names (close it first) | Open the folder as a project |
| pgAdmin 4 | `pgadmin` | `~/.pg-explorer-mcp/pgadmin-servers.json` | Tools > Import/Export Servers > Import |
| psql, pgcli | `pg-service` | Sections of `~/.pg_service.conf`, the schema first on the search path | `psql "service=dev7.demo.shop"`; `--pgpass` for the passwords |
| PostgreSQL extension of VS Code (Microsoft) | `vscode-pgsql` | `pgsql.connections` in the user settings; `--editor cursor` or `windsurf` for those editors | Reload the window |
| SQLTools | `sqltools` | `sqltools.connections` in the user settings, with an empty password | Reload the window |

A stand with several hosts goes to psql, DBeaver and DataGrip with all of them. In DBeaver a connection
is connected by its host, port and database fields when they mean the same in every DBeaver — one host,
or several on 5432 — and otherwise by URL («Connect by: URL» in its dialog), which DBeaver takes as
written: several hosts on another port, or with a port each. pgAdmin and the PostgreSQL extension have
one port field, so they get the list when the hosts share a port and the first host otherwise; SQLTools
connects to one host and gets the first.

An export replaces only the connections it brings, found by a stable id or by name, and keeps the
rest: what you made in the tool, and what an earlier export brought for other stands. Each changed
file keeps a dated copy and its permissions, and a file that is a link stays a link. Connections
DBeaver already has with the same host, port, database and user are left out, since the stands most
often come from DBeaver in the first place. In `~/.pg_service.conf` every exported section sits under
the line `# pg-explorer-mcp export`: the next export rewrites only such sections, the server does not take them
for stands, and a section of the same name that you wrote yourself stays as it is while its stand is
left out. The TLS settings of a stand, `sslmode` and `sslrootcert`, go along. A settings file with
comments is left alone, and the export prints what to add to it by hand. `--pgpass` takes the passwords
out of the password store for the connections it finds there and counts the others. Importing the file
into pgAdmin again adds the servers again, so remove the old ones first.
After `import --write`, and after registering an entry while stands exist, `install.py` at a terminal
looks for these tools on the machine and offers to export into them.

**3. Use.** Every tool takes `stand`. Reading data also takes `schema`: the server connects with that
schema's login and looks for unqualified names in it first. `database` is needed only when the schema
exists in several databases of the stand.

| You ask | The agent calls |
|---|---|
| "Which stands are there?" | `status` |
| "Is dev7 reachable?" | `status` with `stand` |
| "Which schemas are on dev7?" | `list_schemas` |
| "Where are the orders on dev7?" | `search_schema` with `stand` and `text` |
| "Draw the data model of shop on dev7" | `schema_diagram` with `stand` and `schema` |
| "How many orders per status are in shop on dev7?" | `run_select` with `stand` and `schema` (profile `analyst`) |
| "On which dev stand is there an order 123?" | `run_select` with `stands` and `schema` |
| "Which stands have a discount column in shop?" | `search_schema` with `stands` and `text` |
| "How does shop on dev7 differ from dev12?" | `compare_schema` with `stand_a`, `stand_b` and `schema` |
| "Which dev stands differ from dev7 in shop?" | `compare_schema` with `stand_a`, `stands` and `schema` |

Every answer starts with where it came from. Real answers on the demo database:

`list_schemas` with `stand: dev7`:

```text
dev7 / demo: hr, shop
```

`run_select` with `stand: dev7` and `schema: shop`:

```text
dev7 / demo / shop
status | count
shipped | 174
paid | 162
cancelled | 90
new | 74
(4 rows)
```

`compare_schema` with `stand_a: dev7`, `stand_b: dev12` and `schema: shop`, where dev12 is a copy of the demo
database in which the price gained two digits, orders gained a note and a table of returns, and an index
was dropped:

```text
dev7 / demo / shop  vs  dev12 / demo / shop
only on dev12:
  shop.returns | table
differ:
  shop.order_items.price: dev7 numeric(10,2) NOT NULL | dev12 numeric(12,2) NOT NULL
  shop.orders.note only on dev12: text
  shop.orders: index orders_customer_idx only on dev7: CREATE INDEX orders_customer_idx ON shop.orders USING btree (customer_id)
```

`compare_schema` with `stand_a: dev7`, `stands: dev*` and `schema: shop` — the stands that match, each
against dev7; up to three stands get the full differences, more stands get one line of counts each:

```text
dev7 / demo / shop  vs  3 stands:
dev8 / demo / shop: same as dev7
dev9 / demo / shop: same as dev7
dev12 / demo / shop
only on dev12:
  shop.returns | table
differ:
  shop.order_items.price: dev7 numeric(10,2) NOT NULL | dev12 numeric(12,2) NOT NULL
  shop.orders.note only on dev12: text
  shop.orders: index orders_customer_idx only on dev7: CREATE INDEX orders_customer_idx ON shop.orders USING btree (customer_id)
same as dev7: 2; different: 1; not checked: 0
```

The structure comes from the system catalog of each stand, read with the schema's own login in three
queries however many tables there are; the data is not read. A schema with no differences gets a single
line, such as `identical: 1 table, 3 columns`, and a schema the registry lists but one stand's database
lacks is an error, not a stand full of differences.

Without `schema`, `list_tables`, `search_schema` and `describe_table` cover the whole stand: the names
come from the system catalog, which every login can see, through one login per database, and only the
schemas of the registry are shown; a database with one login shows whatever that login can read. The data
stays behind each schema's own privileges: a login that cannot read a neighbouring schema gets
`permission denied` there.

**4. Several stands at once.** `search_schema` and `run_select` take `stands` instead of `stand`: stand
names separated by commas or a pattern, `dev1,dev2,dev3` or `dev*`, at most 100 stands in one call. The
stands are asked all at the same time, so the call takes as long as the slowest stand, not the sum, and
the answer lists them in the order `status` does, a section per stand under its `stand / database /
schema` line. A stand that is unreachable, has no login for the schema or rejects the query gets one line
saying so under its header, and the other stands still answer. Stands that answered with no rows, or no
matches, are folded into one line naming them, so the stand that has what was asked for stands out. The
200 rows of `run_select` and the 100 matches of `search_schema` are shared among the stands, at least 10
per stand, so the whole answer fits the budget. The call keeps to 25 of the client's 30 seconds: a stand
that has not answered by then is named as such, and the agent asks about it in another call. If the stand is
still running the query then, that call waits for it to end, no longer than the query timeout plus 5 seconds.

`run_select` with `stands: dev*`, `schema: shop` and `SELECT count(*) FROM orders WHERE id = 123`:

```text
dev1 / demo / shop
count
1
(1 row)
dev2 / demo / shop
count
0
(1 row)
dev3 / demo / shop
  Connecting to dev3-db.example.com:5432 timed out. The host may be behind a firewall or a VPN.
```

A failure stays small. An unreachable stand or a broken login affects only the answers that need it,
and `status` with `stand` tries a second login when the server turned the first one down. Without
`PG_EXPLORER_MCP_STANDS`, or when no stand is found, the entry works with the `PG*` variables as before, and
`status` says why. At most 8 connections stay open (`PG_EXPLORER_MCP_MAX_CONNECTIONS`). A host that does not
answer is given up after 10 seconds and not tried again for the rest of that call, whatever else the
stand has on it; a second login of a database is tried only when the server answered and turned the
first one down. The reasoning is in [ADR 0006](docs/adr/0006-stands.md).

## Group profiles

The profile decides which tools the agent sees:

| Profile | Tools | For |
|---|---|---|
| `schema` | `status`, `list_tables`, `search_schema`, `describe_table` | people who need the structure only: the agent sees no data rows at all |
| `explore` | plus `db_health`, `sample_rows`, `explain_query` | developers; the default |
| `analyst` | plus `run_select` and `explain_query` with `ANALYZE` | analysts who need their own SQL |

Set it at registration (`python3 install.py --profile schema`) or with `PG_EXPLORER_MCP_PROFILE` in the server's
`env` block. An unknown value turns on the strictest profile, `schema`, and `status` warns about it.
A profile is a convenience, not an access boundary: what can be read is decided by the role's
privileges in the database.

## Glossary

Databases written before the agents often carry no comments. The glossary file,
`~/.pg-explorer-mcp/glossary.conf` (on Windows `%APPDATA%\pg-explorer-mcp\glossary.conf`, or the file
`PG_EXPLORER_MCP_GLOSSARY_FILE` names), holds what the group knows about its data, one section per thing:

```ini
[table shop.orders]
ru = Заказы клиентов: статус и время
[column shop.orders.status]
en = new, paid, shipped or cancelled
[term average_receipt]
en = Sum of the paid orders of a month, divided by their count
ru = Сумма оплаченных заказов за месяц, делённая на их количество
```

- `table` and `column` take the full name; `term` is the group's own word. Each section holds `en`
  and `ru` lines: whichever language the server speaks comes first, the other stands in.
- `describe_table` and `list_tables` show a glossary text only where the table or column has no
  `COMMENT ON` of its own; `search_schema` also matches the glossary's texts and term names, so a
  question in the group's words finds the tables behind them. An edited file is picked up without a
  restart, and `status` names the file and its entry count. The reasoning is in
  [ADR 0010](docs/adr/0010-glossary.md).

## Saved queries

A group that does not want the agent writing its own SQL still wants it to answer questions with
data. The queries file, `~/.pg-explorer-mcp/queries.conf` (on Windows
`%APPDATA%\pg-explorer-mcp\queries.conf`, or the file `PG_EXPLORER_MCP_QUERIES_FILE` names), holds
one section per query — the name, the descriptions, the SQL:

```ini
[orders_by_status]
ru = Заказы по статусам
en = Orders by status
query = SELECT status, count(*) FROM shop.orders GROUP BY status ORDER BY 2 DESC
```

- Each query passes the same read-only check as `run_select` when the file is read: a query that
  changes anything is left out, and `status` says so. Rows run through the same limit and cursor.
- The tool `run_saved_query` (profiles `explore` and `analyst`) appears only when the file holds a
  query, so a group that does not use it carries none of its tokens. An unknown name lists the saved
  ones. On an entry for many stands the query takes the named schema's login, as `run_select` does.
- An edited file is re-read without a restart; the first query, since it adds the tool, costs one.
  The reasoning is in [ADR 0011](docs/adr/0011-saved-queries.md).

## Language

The server speaks English (`en`) or Russian (`ru`): tool descriptions, answers, hints, refusals and
the output of `install.py`. The language is chosen like this:

1. the `PG_EXPLORER_MCP_LANG` variable (`install.py --lang` writes it);
2. otherwise the system locale: the `LANGUAGE`, `LC_ALL`, `LC_MESSAGES` and `LANG` variables, and the
   regional settings on Windows;
3. otherwise English.

`status` shows the current language. To change it, run `python3 install.py --lang ru` or edit
`PG_EXPLORER_MCP_LANG` in the settings, then restart the agent.

Tool and argument names, JSON-RPC protocol errors, the server log and PostgreSQL's own messages are not
translated; the language of the latter is set by the database's `lc_messages`.

Either way, the model is asked to answer in the user's language. If your group's model picks tools less
reliably from Russian descriptions, set `PG_EXPLORER_MCP_LANG=en`: it will still answer in Russian. The reasons
behind this design are in [ADR 0004](docs/adr/0004-languages.md).

## Security

Any change to data, structure, privileges, settings or other sessions is refused. There are three
layers of defence, and each one holds even if the others miss something:

1. **The PostgreSQL role** is the real boundary: it has only `SELECT` on the chosen schemas
   ([a script for DBAs](#for-dbas-a-role-for-the-agent)).
2. **A `READ ONLY` transaction for every query**, always rolled back, with the statement timeout and the
   schema's search path set for that transaction alone: a connection pooler in transaction mode between
   the server and PostgreSQL (pgbouncer, Odyssey) changes nothing. A query goes out as a single
   statement, so PostgreSQL rejects a string such as `SELECT 1; COMMIT; DROP …`.
3. **A check of the query text** lets only read-only statements through and refuses `INSERT`, `UPDATE`,
   `DELETE`, `MERGE`, `SELECT … INTO`, row locks and functions with side effects (`pg_terminate_backend`,
   `set_config`, `dblink`, `pg_sleep` and others), telling the model why.

The full policy is in [ADR 0002](docs/adr/0002-read-only-sql-policy.md).

Everything the tools return goes into the model's context. With a local model inside your organisation
the data stays there, but pick the profile by the task: `schema` shows no data at all.

The server takes the password of its own login from its [password store](#4-the-password-goes-into-the-password-store)
in the secure storage of the system. Nothing of the server's is written in clear: `~/.pgpass` is still
read for those who had one before the store, and `status` warns about it.

## Query log

To keep a journal of what the agent asked the database, set `PG_EXPLORER_MCP_QUERY_LOG` to an absolute file path
(`~` is fine) before running `install.py`, or add it to the server's `env` block later:

```bash
export PG_EXPLORER_MCP_QUERY_LOG=~/pg-explorer-mcp-queries.jsonl
python3 install.py
```

Every tool call adds one JSON line. These two are real, from the demo database:

```json
{"time": "2026-10-22T13:54:20.570Z", "os_user": "anna", "pid": 95715, "python": "3.11.9", "role": "mcp_demo_agent", "database": "pg_mcp_demo", "tool": "run_select", "arguments": {"query": "SELECT status, count(*) FROM shop.orders GROUP BY status"}, "outcome": "ok", "rows": 4, "duration_ms": 12.6}
{"time": "2026-10-22T13:54:20.571Z", "os_user": "anna", "pid": 95715, "python": "3.11.9", "role": "mcp_demo_agent", "database": "pg_mcp_demo", "tool": "run_select", "arguments": {"query": "DELETE FROM shop.orders WHERE status = 'cancelled'"}, "outcome": "refused", "message": "DELETE is not allowed: this server only reads, so tell the user the change cannot be made here. Read-only statements: SELECT, WITH ... SELECT, VALUES, TABLE, EXPLAIN and SHOW.", "duration_ms": 0.0}
```

- `outcome` is `ok`, `refused` (by the SQL check), `error` (bad arguments or a PostgreSQL error),
  `unavailable` (no connection) or `failed` (a bug in the server);
- `rows` is how many rows the agent's own statement returned (`sample_rows`, `run_select`, `explain_query`);
- `python` is the version of Python the server runs on: the report below counts who runs which, which is
  what raising the minimum version would cost;
- a call over several stands (`stands`) is still one line: `stands` maps each stand to its outcome (`ok`,
  `unavailable`, `error`, or `skipped` when the call had no time left for it), `rows` is the total, and
  `role` and `database` are empty, since every stand has its own;
- the rows themselves and the tools' answers are never written.

The file is created readable by its owner only, since literals in SQL may carry personal data, and a
symlink in its place is refused. It is opened anew for every line, so several agent sessions can share
it and `logrotate` can move it away. If the file cannot be written, tool calls keep working and
`status` says why. A file that existed before keeps its permissions: when other users can read it,
`status` warns and names the `chmod 600`, and the server itself changes nothing on the file.

To sum the log up for whoever looks after the group, run `scripts/querylog_report.py` with the files,
rotated `.1` and `.gz` ones too, and, if needed, a UTC window of `--since` and `--until` (a date or a
date-time; a bare date in `--until` covers that whole day):

```bash
python3 scripts/querylog_report.py ~/pg-explorer-mcp-queries.jsonl ~/pg-explorer-mcp-queries.jsonl.1.gz --since 2026-10-20
```

The report counts calls by tool, by OS user and, in stands mode, by stand (a call over several stands
counts on each), and the users on each version of Python; it gives the median and 95th percentile of `duration_ms`, the ten longest calls and every
call the SQL check refused, which is what an attempt to write looks like. Arguments go on one line cut to
80 characters, values of keys that look like a password are hidden, and lines that are not complete log
lines, say cut by a crash or by rotation, are skipped and counted:

```text
Files: /home/anna/pg-explorer-mcp-queries.jsonl (13 lines, 1 broken)
Calls: 12  ok 8  error 1  refused 2  unavailable 1  failed 0
Period: 2026-10-22 09:12:03 .. 2026-10-22 16:41:05 UTC
Users: 2  Tools: 7
Duration: median 11.2 ms, 95th percentile 2003.5 ms

By tool
  tool            calls  ok  error  refused  unavailable  failed  problems
  run_select          5   2      1        2            0       0     60.0%
  list_tables         2   1      0        0            1       0     50.0%
  describe_table      1   1      0        0            0       0      0.0%
  explain_query       1   1      0        0            0       0      0.0%
  sample_rows         1   1      0        0            0       0      0.0%
  search_schema       1   1      0        0            0       0      0.0%
  status              1   1      0        0            0       0      0.0%

By user
  user   calls  queries  rows  refused
  anna       7        1     4        2
  boris      5        3    18        0

Longest calls (top 10)
  duration_ms  time                 user   tool            arguments
       2003.5  2026-10-22 16:30:00  anna   list_tables
         48.3  2026-10-22 14:05:11  boris  run_select      query=SELECT c.name, sum(o.total) AS total FROM shop.orders o JOIN shop.custome…
         35.0  2026-10-22 14:02:15  boris  search_schema   pattern=customer
  …

Refused by the SQL check (2)
  time                 user  tool        arguments
  2026-10-22 13:54:20  anna  run_select  query=DELETE FROM shop.orders WHERE status = 'cancelled'
  2026-10-22 16:41:05  anna  run_select  query=UPDATE shop.products SET price = price * 1.1
```

`--format json` gives the same figures to scripts, `--format csv` one table, the breakdown that
`--by user|tool|stand|day` chooses.

The file lives on the user's machine, so it is a journal, not a tamper-proof audit. To audit data access,
log on the PostgreSQL server (`pgaudit` or `log_statement`); the server's connections carry
`application_name = 'pg-explorer-mcp'`. The reasoning is in [ADR 0005](docs/adr/0005-query-log.md).

## Settings

All settings are environment variables in the `env` block of the `pg` server in the agent settings.
`install.py` copies them there from the terminal. Settings written by pg-mcp 0.7.0 and earlier name them
`PG_MCP_*`: those names keep working, the `PG_EXPLORER_MCP_*` one wins when both are set, and `install.py`
writes only the new ones.

| Variable | Default | Meaning |
|---|---|---|
| `PGHOST` | `localhost` | database host, or several separated by commas, tried in turn; or the Unix socket directory (starts with `/`) |
| `PGPORT` | `5432` | port; with several hosts, one for all of them or one per host, separated by commas |
| `PGDATABASE` | same as `PGUSER` | database |
| `PGUSER` | the OS user name | role |
| `PGSSLMODE` | `prefer` | `disable`, `allow`, `prefer`, `require`, `verify-ca`, `verify-full`; only the last two check the certificate |
| `PGSSLROOTCERT` | — | CA certificate for `verify-ca` and `verify-full` |
| `PGPASSFILE` | `~/.pgpass`, on Windows `%APPDATA%\postgresql\pgpass.conf` | the libpq password file, read for those who had one before the password store |
| `PGPASSWORD` | — | works, but `install.py` never copies it: the password belongs in the [password store](#4-the-password-goes-into-the-password-store) |
| `PG_EXPLORER_MCP_PASSWORD_STORE` | on | `off`: the storage of the system is neither read nor written |
| `PG_EXPLORER_MCP_PROFILE` | `explore` | `schema`, `explore` or `analyst` |
| `PG_EXPLORER_MCP_LANG` | from the locale | `en` or `ru` |
| `PG_EXPLORER_MCP_MAX_RESPONSE_CHARS` | `8000` | budget of one answer in characters, at least 500 |
| `PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS` | `5000` | timeout of one query in milliseconds |
| `PG_EXPLORER_MCP_LOG_LEVEL` | `INFO` | detail of the stderr log: `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `PG_EXPLORER_MCP_QUERY_LOG` | — (off) | absolute path of the [query log](#query-log) file |
| `PG_EXPLORER_MCP_TOP_QUERIES` | — (off) | `1`: the analyst profile also gets `top_queries`, the heaviest queries from pg_stat_statements ([ADR 0014](docs/adr/0014-top-queries.md); the grant is in [role.sql](docs/role.sql)) |
| `PG_EXPLORER_MCP_NAME` | `pg` | the entry's name that `status` shows; `install.py --name` writes it |
| `PG_EXPLORER_MCP_SOCKET_TIMEOUT_S` | `30`, for stands `10` | seconds to wait for a new connection; once connected, the socket waits at least the query timeout plus 5 seconds |
| `PG_EXPLORER_MCP_STANDS` | — (off) | `*` or stand name patterns such as `dev*,ift2`: one entry for [many stands](#many-stands) |
| `PG_EXPLORER_MCP_STANDS_FILE` | `~/.pg-explorer-mcp/stands.conf`, on Windows `%APPDATA%\pg-explorer-mcp\stands.conf` | the stands registry |
| `PG_EXPLORER_MCP_GLOSSARY_FILE` | `~/.pg-explorer-mcp/glossary.conf`, on Windows `%APPDATA%\pg-explorer-mcp\glossary.conf` | the [glossary](#glossary) of descriptions |
| `PG_EXPLORER_MCP_QUERIES_FILE` | `~/.pg-explorer-mcp/queries.conf`, on Windows `%APPDATA%\pg-explorer-mcp\queries.conf` | the [saved queries](#saved-queries) the group wrote |
| `PGSERVICEFILE` | `~/.pg_service.conf`, on Windows `%APPDATA%\postgresql\.pg_service.conf` | your psql services; stands are read from it too |
| `PG_EXPLORER_MCP_MAX_CONNECTIONS` | `8` | connections an entry for stands keeps open |

The budget counts characters. Russian text takes more tokens per character than English, so if the
model's context is small, lower the budget rather than raise it.

## For DBAs: a role for the agent

The [docs/role.sql](docs/role.sql) script creates a role that can only read the chosen schemas. Run
it as a superuser or as the owner of the schemas, in the database the agent will read:

```bash
psql -d app -v role=mcp_agent -v password='…' -v schemas=sales,reports -v owner=app_owner -f docs/role.sql
```

| Parameter | Meaning |
|---|---|
| `role` | name of the new role; PostgreSQL reserves names that start with `pg_` |
| `password` | its password; users put it into the [password store](#4-the-password-goes-into-the-password-store) with `install.py password` |
| `schemas` | comma-separated schemas the agent may read |
| `owner` | the role that creates tables in those schemas, so future tables become readable too |

The role gets `LOGIN` with no other attributes, at most 5 connections, `default_transaction_read_only`,
statement (5 s) and idle-in-transaction (60 s) timeouts, `CONNECT` on the database, `USAGE` on the
schemas, `SELECT` on all their tables, and default privileges on the owner's future tables.

Never grant this role `pg_read_all_stats` or `pg_monitor` (they show other sessions' query texts),
`pg_read_server_files`, `pg_write_server_files`, `pg_execute_server_program`, `pg_signal_backend`, or
membership in a role that owns tables.

Give each group its own role and its own set of schemas. For connections from outside, turn on TLS and
ask users to set `PGSSLMODE=verify-full`.

## Troubleshooting

Start with `python3 install.py --check`, or ask the agent to run `/pg:setup`: `status` nearly always
says what is wrong.

| What you see | What it means | What to do |
|---|---|---|
| The agent has no `pg` tools | the agent was not restarted, or the entry is missing | restart the agent; check that `pg` is in `mcpServers`; `install.py --check` |
| "Nothing accepts connections at …" | wrong host or port, the database is down, no VPN | check `PGHOST`, `PGPORT` and the VPN; compare with `psql` |
| "Host … cannot be resolved" | a typo in `PGHOST`, or a VPN is needed | fix `PGHOST` |
| "Connecting to … timed out" | a firewall or a VPN | check that the port is reachable from this machine |
| "… is unreachable from this machine" | no route to the host: the VPN is down | connect the VPN |
| "… accepted the connection, then closed it during the login" | the server refused the login, but its message was lost (Windows drops it on a reset); usually the password or `pg_hba.conf` | set the password again with `install.py password`, then ask the DBA |
| "Login as … failed" or "the server asks for a password" | no password in the password store, or a wrong one | `python3 install.py password`; on macOS unlock the keychain in Keychain Access if `status` says it cannot be read |
| "Database … does not exist" | wrong database name | fix `PGDATABASE` |
| "The server refused the login for …" | `pg_hba.conf`, or the role lacks `LOGIN`/`CONNECT` | ask the DBA |
| "TLS with … failed" | the TLS mode does not match the server | check `PGSSLMODE` and `PGSSLROOTCERT` |
| "The current role cannot read any table" | the role has no `SELECT` | ask the DBA: [a role for the agent](#for-dbas-a-role-for-the-agent) |
| `settings.json` "is not plain JSON" | the settings file has comments | add the printed snippet by hand |
| An answer ends with "… answer cut to" | the answer budget kicked in | narrow the question, or raise `PG_EXPLORER_MCP_MAX_RESPONSE_CHARS` with the model's context in mind |
| `python3` not found | Python is missing or has another name | `python --version`, on Windows `py -3 --version`; install Python 3.11+ |
| "query log: …, not written: …" | the folder does not exist, no permission, a relative path, or a symlink in place of the file | fix `PG_EXPLORER_MCP_QUERY_LOG` |
| "warning: the query log … is readable by other users: chmod 600 …" | the file existed before with permissions for the group or for others; SQL literals are written to it | `chmod 600` the file the warning names |
| "No stand … in the registry" | a typo, or the stand is missing from the registry or from `PG_EXPLORER_MCP_STANDS` | `status` lists the stands; check the registry |
| "PG_EXPLORER_MCP_STANDS is set, but no stands were found" | no registry file, or its sections are not named `stand.database.schema` | check the files the warning names |

The server logs to stderr; `PG_EXPLORER_MCP_LOG_LEVEL=DEBUG` adds detail. If the server does not answer the
check, `install.py --check` prints that log.

## Updating and removing

To update a clone, run `git pull` in its folder and restart the agent. To update an unpacked archive, take
the new `pg-explorer-mcp-<version>.zip` from the
[Releases page](https://github.com/dbelokursky/pg-explorer-mcp/releases), delete the old folder, unpack the new
one in its place and restart the agent. Run `install.py` again only if the folder's path changed or
you changed Python, the profile or the language.

**From 0.12.0 and earlier.** Nothing to redo after the update. `list_tables` and `search_schema` now leave
out the tables of schemas the role may not enter: reading one ended with error 42501, and naming one now
says what the role lacks. `compare_schema` reports a difference in what a view selects and in how a
column's values are made. One answer reads at most 1 MiB of rows and says when it left the rest unread.

**From 0.11.0 and earlier.** Nothing to redo after the update. A section of the stands registry that changed
gets a new connection without a restart. The commands of `install.py` that write take turns and keep a `lock`
file next to the registry. On Linux, a record written by 0.12.0 is not read by 0.11.0: going back, clear it
first with `secret-tool clear service pg-explorer-mcp account passwords` and put the passwords in again.

**From 0.10.0 and earlier.** Nothing to redo after the update. The server now keeps passwords in the
[password store](#4-the-password-goes-into-the-password-store) of the system; a `~/.pgpass` that exists still
works, and `status` warns that it holds the password in clear text. `python3 install.py password --move` carries
a password over into the store. The import of connections puts passwords there too: where the system has no
store, an import with passwords is refused.

**From pg-mcp 0.7.0 and earlier.**

- A clone needs only `git pull` and a restart. The agent settings point at its `run.py`, the extension
  shows up under the new name by itself, and the old `PG_MCP_*` variables, the stands registry in
  `~/.pg-mcp/` and earlier exports keep working.
- An archive now unpacks into `pg-explorer-mcp/` rather than `pg-mcp/`. Run `install.py` from the new
  folder once: it rewrites the paths in the agent settings. Then link the extension again.
- Qwen Code keeps an extension linked before 0.8.0 in `~/.qwen/extensions/pg-mcp` and refuses a new link while that folder is there. Delete it first;
  `install.py` names it when it finds it.
- The server's connections now carry `application_name = 'pg-explorer-mcp'`: a DBA's filter on
  `pg-mcp` needs the new name.

To remove, delete `pg` (and any `pg-<name>` entries) from `mcpServers` in the agent settings (backups of earlier settings sit next to
the file), run `qwen extensions uninstall pg-explorer-mcp` and delete the folder. An extension linked
before 0.8.0 is removed by deleting `~/.qwen/extensions/pg-mcp`.

## FAQ

**Does it need internet access, pip or admin rights?** No. Everything the server needs is in the
repository; it only needs a network path to the database.

**Is the `pg-mcp` package on PyPI this server?** No, that is another project; this server was called
pg-mcp too until 0.8.0. This one is `pg-explorer-mcp` on PyPI ([ADR 0016](docs/adr/0016-pypi.md)) and
installs from GitHub as well, as a clone or a release archive ([step 1](#1-the-code)); `pip install
pg-mcp` and `uvx pg-mcp` install the other project.

**Can the agent change anything in the database?** No. Even if text inside the data tricks the model,
the role's privileges, the read-only transaction and the text check stop the query.

**Which PostgreSQL versions does it work with?** CI tests it against PostgreSQL 13 to 18. Before 14,
a table PostgreSQL has never analyzed looks exactly like an empty one, so `list_tables` calls both
"empty or never analyzed".

**Which MCP protocol versions does it speak?** Revisions 2024-11-05 to 2025-11-25 (with the
`initialize` handshake) and 2026-07-28 (without it).

**Which clients is it checked with?** CI starts Qwen Code with the server registered by `install.py`: the
client must connect to the server and see the extension.

**Will another MCP client do?** Yes, any client that starts servers over stdio. `install.py --client`
writes the entry for GigaCode CLI, VS Code, Cursor, Windsurf, Cline, Roo Code, Continue, LM Studio, Claude
Desktop, Junie and JetBrains ([other agents and editors](#other-agents-and-editors)); for any other client,
`install.py --client cursor --print` shows the command, the arguments and the `PG*` variables to give it.

**Why does the agent answer in the wrong language?** The model chooses the language of its answers;
the server asks it to use the user's language. `PG_EXPLORER_MCP_LANG` sets the language of the tools themselves.

## Development

Environment, checks, code layout and rules are in [CONTRIBUTING.md](CONTRIBUTING.md). Decisions and
their reasons are in [docs/adr/](docs/adr/), the version history is in [CHANGELOG.md](CHANGELOG.md).
The decisions are in English; CONTRIBUTING.md and the changelog are in Russian. How to report a vulnerability is in [SECURITY.md](SECURITY.md).

## License

pg-explorer-mcp is under the MIT license ([LICENSE](LICENSE)). The packages it ships unchanged in
`src/pg_explorer_mcp/_vendor` keep their own licenses, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
