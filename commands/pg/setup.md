---
description: Install or repair pg-explorer-mcp when its tools are missing or status reports the database unavailable; to check the connection, call the status tool instead
---
Set up or repair the read-only PostgreSQL MCP server `pg` from the pg-explorer-mcp extension.

1. Find the pg-explorer-mcp folder. If the `status` tool of the `pg` server works, its first line says where
   pg-explorer-mcp is installed ("installed at", in Russian "установлен в"). Otherwise read
   `mcpServers.pg.args` (or `mcpServers.pg-<name>.args`) in the agent's settings file: `~/.qwen/settings.json`
   for Qwen Code, `~/.gigacode/settings.json` for GigaCode CLI (the path before `run.py`), or ask the user
   where they cloned pg-explorer-mcp.
2. Find Python 3.9 or newer: try `python3 --version`, then `python --version`, and on Windows
   `py -3 --version`. If none works, tell the user to install Python 3.9+ (from the corporate
   software catalog, or the "embeddable package" zip from python.org, which needs no admin rights)
   and stop.
3. Run `<python> <pg-explorer-mcp folder>/install.py --client qwen` for Qwen Code, with `--lang ru` if the
   user writes in Russian. It registers the server in `~/.qwen/settings.json`, backs up the old file, starts
   the server and prints its status. Without `--client` the script registers the server in GigaCode CLI
   (`~/.gigacode/settings.json`): that is its default, so name the agent every time. For a further database
   add `--name <name>`: it registers `pg-<name>` next to `pg`. For another agent or editor name it in
   `--client <name>` (qwen, gigacode, vscode, cursor, windsurf, cline, roo, continue, lmstudio,
   claude-desktop, junie, jetbrains); `--print` only shows the entry and where it goes.
   For many stands in one entry set `PG_EXPLORER_MCP_STANDS='*'` in the environment and add `--name stands`;
   the stands come from `~/.pg-explorer-mcp/stands.conf` (before 0.8.0 `~/.pg-mcp/stands.conf`) and
   `~/.pg_service.conf` (see the README).
4. If the status says the database is unavailable, follow its hint. Connection settings go into the
   `env` block of `mcpServers.pg` (or `pg-<name>`): PGHOST, PGPORT, PGDATABASE, PGUSER, PGSSLMODE.
   The password goes into the server's password store: tell the user to run
   `<python> <pg-explorer-mcp folder>/install.py password` in a terminal (with `--host`, `--port`,
   `--database` and `--user` when that shell does not name the database); it asks for the password
   there. Never ask for the password in the chat. Then run
   `<python> <pg-explorer-mcp folder>/install.py --check` again.
5. If the output says DBeaver connections or the data sources of a JetBrains IDE were found
   ("DBeaver connections found", "Data sources of DataGrip or another JetBrains IDE found", in Russian
   "Найдены подключения DBeaver", "Найдены источники данных DataGrip"), or warns that no stands were
   found, tell the user that their stands can be brought into pg-explorer-mcp and offer `/pg:import`:
   it shows a preview before writing anything and registers `pg-stands`, so one restart covers both.
6. When the check reports the database as connected ("database: connected", in Russian
   "база: подключено"), or an entry for stands lists them ("stands:", in Russian "стенды:"), tell the
   user to restart the agent so it starts the server with the new settings.

The tools the agent gets depend on the profile: `schema` (structure only), `explore` (the default:
adds sample rows and query plans) or `analyst` (adds read-only SQL). To change it, run
`<python> <pg-explorer-mcp folder>/install.py --client qwen --profile <name>` and restart the agent. The language works the
same way: `--lang en` or `--lang ru`.
