"""Business descriptions kept beside the database, in a file of the user's folder.

Databases written before the agents often have no COMMENT ON anything: the glossary
file is where a group writes, in its own languages, what its tables and columns mean
and what its business terms are. The tools show a glossary text where the database
holds no comment of its own, and search_schema also matches the texts, so a question
in the group's words finds the tables behind them (ADR 0010).

The file uses the pg_service.conf format, a section per thing described:

    [table shop.orders]
    ru = Заказы клиентов: статус и время
    [column shop.orders.status]
    en = new, paid, shipped or cancelled
    [term average_receipt]
    ru = Сумма оплаченных заказов за месяц, делённая на их количество

Only en and ru texts are read, in that spirit: whichever the server speaks comes
first, the other stands in when it is missing. The file is re-read when it changes
on disk, the way the stands registry is, so an edit needs no restart; that reading
is WatchedCatalog's (watched.py), and the glossary names its file and its entries.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import ClassVar

from .i18n import LANGUAGES, localized
from .watched import WatchedCatalog, WatchedFiles

GLOSSARY_SEARCH_LIMIT = 5  # matches a search adds from the glossary, after the catalog's own


@dataclass(frozen=True)
class Entry:
    """One thing the glossary describes, with a text per language that has one."""

    kind: str  # table, column or term
    name: str  # shop.orders, shop.orders.status, average_receipt
    texts: Mapping[str, str]

    def text(self) -> str:
        """The text in the language the server speaks, or in the other one when it is missing."""
        return localized(self.texts)


@dataclass
class Glossary(WatchedCatalog[Entry]):
    """The entries of the glossary file, re-read when the file changes on disk."""

    VARIABLE: ClassVar[str] = "PG_EXPLORER_MCP_GLOSSARY_FILE"
    FILE: ClassVar[str] = "glossary.conf"  # in the folder of pg-explorer-mcp, beside the stands registry
    UNREADABLE: ClassVar[str] = "glossary.unreadable"

    entries: list[Entry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    watched: WatchedFiles = field(default_factory=lambda: WatchedFiles([]))

    def items(self) -> list[Entry]:
        """The entries the glossary holds."""
        return self.entries

    def read_section(self, name: str, options: Mapping[str, str]) -> Entry | None:
        """The entry a section describes: "[table shop.orders]" with en=/ru= lines; None for any other."""
        return _entry(name, options)

    def describe(self, kind: str, name: str) -> str | None:
        """The text for a thing of that kind and name, or None when the glossary holds none."""
        wanted = name.lower()
        for entry in self.entries:
            if entry.kind == kind and entry.name.lower() == wanted and entry.text():
                return entry.text()
        return None

    def search(self, fragment: str, limit: int = GLOSSARY_SEARCH_LIMIT) -> list[Entry]:
        """The entries whose text in either language holds the fragment, tables and columns first.

        A match by text is what the glossary is for: the group's words for a thing lead to it
        even when its name says nothing.
        """
        needle = fragment.casefold()
        # A term's name spells its underscore as a space in a question: "average receipt" asks for average_receipt.
        found = [
            entry
            for entry in self.entries
            if needle in entry.name.casefold().replace("_", " ") or needle in entry.text().casefold()
        ]
        named = [entry for entry in found if entry.kind != "term"]
        terms = [entry for entry in found if entry.kind == "term"]
        return [*named, *terms][:limit]


def _entry(name: str, options: Mapping[str, str]) -> Entry | None:
    """The entry a section describes: "[table shop.orders]" with en=/ru= lines."""
    kind, _, rest = name.strip().partition(" ")
    if kind not in ("table", "column", "term") or not rest.strip():
        return None  # an ordinary service section, or a line the parser already complained about
    texts = {language: options[language].strip() for language in LANGUAGES if options.get(language)}
    if not texts:
        return None  # a section without a text in a language the server speaks describes nothing
    return Entry(kind, rest.strip(), texts)
