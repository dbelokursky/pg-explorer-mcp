"""Texts of the glossary and of saved queries.

Keys glossary, queries — the first word of each key.
"""

from __future__ import annotations

EN: dict[str, str] = {
    # The glossary: business descriptions kept in a file beside the database (glossary.py).
    "glossary.unreadable": "The glossary {path} cannot be read: {error}",
    "glossary.entries.one": "{count} entry",
    "glossary.entries.other": "{count} entries",
    # Saved queries: the group's own SQL, run by name (queries.py).
    "queries.unreadable": "The saved queries {path} cannot be read: {error}",
    "queries.refused": "Query {name} was left out: {message}",
    "queries.not_rows": (
        "Query {name} was left out: only a query that returns rows can be saved (SELECT, WITH, VALUES, TABLE)"
    ),
    "queries.unknown": "No saved query {name!r}. Saved: {known}.",
    "queries.answer": "{name}: {description}",
    "queries.entries.one": "{count} query",
    "queries.entries.other": "{count} queries",
}

RU: dict[str, str] = {
    "glossary.unreadable": "Глоссарий {path} не читается: {error}",
    "glossary.entries.one": "{count} запись",
    "glossary.entries.few": "{count} записи",
    "glossary.entries.many": "{count} записей",
    "queries.unreadable": "Файл сохранённых запросов {path} не читается: {error}",
    "queries.refused": "Запрос {name} не взят: {message}",
    "queries.not_rows": (
        "Запрос {name} не взят: сохранить можно только запрос, возвращающий строки (SELECT, WITH, VALUES, TABLE)"
    ),
    "queries.unknown": "Нет сохранённого запроса {name!r}. Сохранены: {known}.",
    "queries.answer": "{name}: {description}",
    "queries.entries.one": "{count} запрос",
    "queries.entries.few": "{count} запроса",
    "queries.entries.many": "{count} запросов",
}
