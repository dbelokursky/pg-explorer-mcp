"""Stdio transport: one JSON-RPC message per line in, one reply per line out.

stdin is read as raw bytes and replies are ASCII-only JSON, so neither the
console code page (cp866/cp1251 on Russian Windows) nor newline translation can
corrupt the protocol. Logs go to stderr; stdout carries nothing but replies.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, BinaryIO

from . import environment, i18n
from .budget import budget_from_env
from .db import Database
from .glossary import Glossary
from .protocol import MAX_MESSAGE_BYTES, Server
from .queries import SavedQueries
from .querylog import QueryLog
from .stand_tools import build_stand_tools, registry_warnings
from .stands import DEFAULT_MAX_CONNECTIONS, Pool, Registry, load_registry
from .tools import DEFAULT_NAME, build_tools, profile_from_env

_PACKAGE_DIR = Path(__file__).resolve().parent
# A checkout keeps run.py two levels up; an installed copy has only the package.
INSTALL_DIR = str(_PACKAGE_DIR.parents[1] if (_PACKAGE_DIR.parents[1] / "run.py").exists() else _PACKAGE_DIR)


def main(
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Serve MCP over the given byte streams (stdin and stdout by default) until input ends."""
    given = os.environ if env is None else env
    env = environment.with_legacy_names(given)
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(errors="backslashreplace")
    level = getattr(logging, env.get("PG_EXPLORER_MCP_LOG_LEVEL", "INFO").upper(), logging.INFO)
    logging.basicConfig(stream=sys.stderr, level=level, format="pg-explorer-mcp %(levelname)s %(message)s")
    old = environment.legacy_names(given)
    if old:
        logging.getLogger(__name__).info("old setting names %s; install.py writes the new ones", ", ".join(old))

    source = stdin if stdin is not None else sys.stdin.buffer
    sink = stdout if stdout is not None else sys.stdout.buffer
    # The language comes first: every text built below is in it.
    language, ignored = i18n.language_from_env(env, i18n.system_locale())
    i18n.use(language)
    warnings = []
    if ignored is not None:
        choices = ", ".join(i18n.LANGUAGES)
        warnings.append(i18n.t("warning.language", value=ignored, choices=choices, fallback=language))
    profile, profile_warning = profile_from_env(env)
    if profile_warning is not None:
        warnings.append(profile_warning)
    name = env.get("PG_EXPLORER_MCP_NAME", "").strip() or DEFAULT_NAME
    # Many stands only when PG_EXPLORER_MCP_STANDS asks and the registry has some; otherwise the PG* settings.
    glossary, saved, registry = _surroundings(env, warnings)
    connections, server = compose(
        env, registry=registry, profile=profile, name=name, warnings=warnings, glossary=glossary, saved=saved
    )
    try:
        for line in _lines(source):
            if not line.strip():
                continue
            reply = server.handle_line(line)
            if reply is not None:
                sink.write(reply + b"\n")
                sink.flush()
    except KeyboardInterrupt:
        pass
    except BrokenPipeError:
        return 0  # the client closed its end of stdout: there is nobody left to answer
    finally:
        connections.close()
    return 0


def compose(
    env: Mapping[str, str],
    *,
    registry: Registry | None,
    profile: str,
    name: str,
    warnings: list[str],
    glossary: Glossary,
    saved: SavedQueries,
) -> tuple[Database | Pool, Server]:
    """The server over its connections: the one place that decides between many stands and one database.

    A registry with stands makes a Pool of them and the tools of a server with stands, under the
    instructions of both; anything else makes one Database on the PG* settings with the single-database
    tools. The two differ in that alone: the budget, the profile, the warnings, the query log, the name,
    the glossary and the saved queries go to the tools the same way. The caller closes the connections.
    """
    connections: Database | Pool
    if registry is not None and registry.targets:
        connections = Pool(registry, env, _whole(env, "PG_EXPLORER_MCP_MAX_CONNECTIONS", DEFAULT_MAX_CONNECTIONS))
    else:
        connections = Database(env)
    options: dict[str, Any] = {
        "budget": budget_from_env(env),
        "profile": profile,
        "warnings": warnings,
        "query_log": QueryLog.from_env(env, connections),
        "name": name,
        "glossary": glossary,
        "saved": saved,
        # top_queries is the profile's and the flag's both (ADR 0014): the texts it shows are other
        # sessions' work, so nothing offers it until the entry says so out loud.
        "top_queries_offered": env.get("PG_EXPLORER_MCP_TOP_QUERIES", "").strip().lower() in ("1", "true", "yes", "on"),
    }
    if isinstance(connections, Pool):
        tools = build_stand_tools(connections, INSTALL_DIR, **options)
        return connections, Server(
            tools, instructions=i18n.t("server.instructions") + " " + i18n.t("stands.instructions")
        )
    return connections, Server(build_tools(connections, INSTALL_DIR, **options))


def _surroundings(env: Mapping[str, str], warnings: list[str]) -> tuple[Glossary, SavedQueries, Registry | None]:
    """The glossary, the saved queries and the stands registry; the registry's warnings are already in the list.

    The glossary's and the queries' warnings are not: status reads them from the files as they are then.
    """
    glossary, saved = Glossary.from_env(env), SavedQueries.from_env(env)
    registry = load_registry(env)
    if registry is not None and not registry.targets:
        warnings.extend(registry_warnings(registry))  # the single-database tools show why the stands are off
    return glossary, saved, registry


def _whole(env: Mapping[str, str], variable: str, default: int) -> int:
    """A whole-number setting of the entry; a wrong, zero or negative one takes the default in silence."""
    value = environment.whole(env, variable)
    return value if value is not None and value > 0 else default


def _lines(source: BinaryIO) -> Iterator[bytes]:
    """The lines of the input, a longer one cut to MAX_MESSAGE_BYTES and one byte more.

    The rest of such a line is left out a piece at a time, never kept: a client that does not end a
    line cannot make the server read it into memory. The piece is still too long for the protocol,
    which answers with its parse error, and what the client sends after the line is read as usual.
    The byte more is room for the newline of a message of exactly MAX_MESSAGE_BYTES: the limit is on
    the message, and such a line arrives whole.
    """
    while True:
        line = source.readline(MAX_MESSAGE_BYTES + 1)
        if not line:
            return
        if len(line) > MAX_MESSAGE_BYTES and not line.endswith(b"\n"):
            while True:
                rest = source.readline(MAX_MESSAGE_BYTES + 1)
                if not rest or rest.endswith(b"\n"):
                    break
        yield line


if __name__ == "__main__":
    sys.exit(main())
