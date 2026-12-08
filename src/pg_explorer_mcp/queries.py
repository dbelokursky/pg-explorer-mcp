"""Queries the group wrote, kept beside the database: the agent runs them by name.

A group that does not want the agent writing its own SQL still wants it to answer
questions with data: the DBA writes the query once, with the limits and the joins the
way the group counts them, and the agent calls it by name (ADR 0011). Each query is
checked by the read-only guard when the file is read, so a query that changes anything
is a warning, not a tool that runs it.

The file uses the pg_service.conf format, a section per query, beside the stands
registry and the glossary:

    [orders_by_status]
    ru = Заказы по статусам
    en = Orders by status
    query = SELECT status, count(*) FROM shop.orders GROUP BY status ORDER BY 2 DESC

The tool appears only when the file holds a query, so a group that does not use it
carries none of its tokens. An edited file is re-read when it changes on disk, like
the stands registry, by WatchedCatalog (watched.py); parameters are a later question
(ADR 0011).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import ClassVar

from .i18n import LANGUAGES, localized, t
from .sqlguard import ROW_SOURCES, SqlRejectedError, check_read_only
from .watched import WatchedCatalog, WatchedFiles

_NAME = re.compile(r"[A-Za-z0-9_$-]+")


@dataclass(frozen=True)
class SavedQuery:
    """One query the group wrote, with its descriptions and its read-only SQL."""

    name: str
    texts: Mapping[str, str]
    sql: str

    def text(self) -> str:
        """The description in the language the server speaks, or in the other one when it is missing."""
        return localized(self.texts)


@dataclass
class SavedQueries(WatchedCatalog[SavedQuery]):
    """The queries of the file, re-read when it changes on disk."""

    VARIABLE: ClassVar[str] = "PG_EXPLORER_MCP_QUERIES_FILE"
    FILE: ClassVar[str] = "queries.conf"  # in the folder of pg-explorer-mcp, beside the stands registry
    UNREADABLE: ClassVar[str] = "queries.unreadable"

    queries: list[SavedQuery] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    watched: WatchedFiles = field(default_factory=lambda: WatchedFiles([]))

    def items(self) -> list[SavedQuery]:
        """The queries the file holds."""
        return self.queries

    def read_section(self, name: str, options: Mapping[str, str]) -> SavedQuery | None:
        """The query a section describes; one the guard turns down is a warning, and not a query of ours."""
        try:
            return _query(name, options)
        except _RefusedError as refused:
            self.warnings.append(str(refused))
            return None

    def names(self) -> list[str]:
        """The saved queries in the file's order."""
        return [query.name for query in self.queries]

    def named(self, name: str) -> SavedQuery | None:
        """The query of that name, whatever its case; None when there is none."""
        wanted = name.strip().lower()
        for query in self.queries:
            if query.name.lower() == wanted:
                return query
        return None


def _query(name: str, options: Mapping[str, str]) -> SavedQuery | None:
    """The query a section describes; what the guard turns down raises _RefusedError for a warning."""
    sql = options.get("query", "").strip()
    if not _NAME.fullmatch(name.strip()) or not sql:
        return None  # an ordinary service section, or a section without a query: not ours
    texts = {language: options[language].strip() for language in LANGUAGES if options.get(language)}
    try:
        if check_read_only(sql) not in ROW_SOURCES:
            raise _RefusedError(t("queries.not_rows", name=name.strip()))
        return SavedQuery(name.strip(), texts, sql)
    except SqlRejectedError as exc:
        raise _RefusedError(t("queries.refused", name=name.strip(), message=exc)) from exc


class _RefusedError(Exception):
    """A saved query the read-only guard turned down; the caller turns it into a warning."""
