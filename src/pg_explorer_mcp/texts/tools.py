"""Texts of the tool declarations: names, descriptions, answers.

Keys describe, estimate, list, search, tool — the first word of each key.
"""

from __future__ import annotations

EN: dict[str, str] = {
    "tool.db_health.title": "Database health",
    "tool.db_health.description": (
        "First-pass catalog diagnostics: sizes, maintenance, buffers, index candidates and sequence headroom. "
        "No monitoring grants or extensions. Findings are evidence, not a diagnosis; unavailable checks are "
        "reported."
    ),
    "search.glossary": "from the glossary:",
    # Tools as the model sees them in tools/list.
    "tool.status.title": "Connection status",
    "tool.status.description": (
        "Read-only server: database, role, profile and limits. Call it first, and when a tool reports a "
        "connection problem: it says what to fix."
    ),
    "tool.list_tables.title": "List tables",
    "tool.list_tables.description": (
        "Tables, views and foreign tables the role can read, with row estimates and comments. At most "
        "{limit}; pass schema to narrow."
    ),
    "tool.list_tables.schema": "Only list objects in this schema; omit it to list every schema.",
    "tool.search_schema.title": "Search the schema",
    "tool.search_schema.description": (
        "Find tables, views and columns by a piece of name or comment; use it instead of paging list_tables. "
        "At most {limit} matches."
    ),
    "tool.describe_table.title": "Describe a table",
    "tool.describe_table.description": (
        "Columns with types, NOT NULL, defaults and comments; keys, referencing tables, indexes."
    ),
    "tool.sample_rows.title": "Sample rows",
    "tool.sample_rows.description": (
        "A few rows of a table or view, optionally some columns. Default {default}, at most {limit}, in no order."
    ),
    "tool.explain_query.title": "Explain a query",
    "tool.explain_query.description": (
        "PostgreSQL's plan for one read-only query passed without EXPLAIN; the query is not run."
    ),
    "tool.explain_query.description_analyze": (
        "PostgreSQL's plan for one read-only query passed without EXPLAIN; with analyze it runs read-only and "
        "the plan shows real timings."
    ),
    "tool.run_saved_query.title": "Run a saved query",
    "tool.run_saved_query.description": (
        "One of the queries this group wrote into queries.conf, by name: an unknown name lists them. "
        "At most {limit} rows. Prefer it to run_select when the name fits."
    ),
    "tool.run_select.title": "Run a read-only query",
    "tool.run_select.description": (
        "One read-only statement: SELECT, WITH, VALUES, TABLE, EXPLAIN or SHOW. At most {limit} rows, so use "
        "WHERE and LIMIT. Data cannot be changed: decline such requests."
    ),
    # top_queries: the heaviest queries of the database from pg_stat_statements (ADR 0014).
    "tool.top_queries.title": "Show the heaviest queries",
    "tool.top_queries.description": (
        "The database's heaviest queries by total time, from pg_stat_statements: normalized texts with "
        "no literals, calls, total and mean time. At most {limit}."
    ),
    "top.intro": "The {limit} heaviest queries by total time:",
    "top.line": "{calls} calls, {total} ms total, {mean} ms mean, {rows} rows: {query}",
    "top.not_installed": (
        "pg_stat_statements is not installed in this database: the DBA adds the extension (it needs "
        "shared_preload_libraries and a restart), then docs/role.sql names the grant."
    ),
    "top.no_grant": (
        "The role cannot read pg_stat_statements. The DBA grants it in docs/role.sql: the view alone, never pg_monitor."
    ),
    # schema_diagram: the tables of a schema and their foreign keys as a Mermaid erDiagram (diagram.py).
    "tool.schema_diagram.title": "Draw a schema",
    "tool.schema_diagram.description": (
        "Mermaid erDiagram of a schema's tables with their keys and foreign keys, or of one table with its "
        "neighbours. Show it to the user in a ```mermaid block."
    ),
    "list.more": "... more than {limit} entries; pass schema to narrow the list",
    "list.guessed_schema": "Schema {schema!r} has no tables, so these are the readable tables of all schemas:",
    "search.nothing": "Nothing matches {text!r}. Try a shorter piece of the name, another spelling, or list_tables.",
    "search.more": "... more than {limit} matches; use a longer piece of text or pass schema",
    "search.guessed_schema": "Schema {schema!r} has no tables, so the search went through all schemas:",
    "describe.columns": "columns:",
    "describe.constraints": "constraints:",
    "describe.referenced_by": "referenced by:",
    "describe.more": "... more than {limit} referencing tables",
    "describe.indexes": "indexes:",
    "estimate.unknown": "rows unknown (never analyzed)",
    "estimate.empty_or_unknown": "empty or never analyzed",
    "estimate.rows.one": "~{count} row",
    "estimate.rows.other": "~{count} rows",
    "estimate.scaled": "~{amount} rows",
    "estimate.thousands": "{value}k",
    "estimate.millions": "{value}M",
    "estimate.billions": "{value}B",
    "tool.list_schemas.title": "List schemas",
    "tool.list_schemas.description": "Databases of a stand and their schemas; call it first on a new stand.",
    # compare_schema: one schema on two stands.
    "tool.compare_schema.title": "Compare a schema",
    "tool.compare_schema.description": (
        "How one schema differs between two stands, or between stand_a and several (stands): tables, columns, "
        "constraints, indexes. Data is not read."
    ),
}

RU: dict[str, str] = {
    "tool.db_health.title": "Здоровье базы",
    "tool.db_health.description": (
        "Первичная диагностика по каталогу: размеры, обслуживание, буферы, кандидаты среди индексов и запас "
        "sequences. Без мониторинговых ролей и расширений. Находки — факты для проверки, не диагноз; "
        "недоступные проверки указаны."
    ),
    "search.glossary": "из глоссария:",
    "tool.status.title": "Состояние подключения",
    "tool.status.description": (
        "Сервер только читает: база, роль, профиль и лимиты. Вызывайте первым и когда инструмент сообщает о "
        "проблеме с подключением: в ответе сказано, что исправить."
    ),
    "tool.list_tables.title": "Список таблиц",
    "tool.list_tables.description": (
        "Таблицы, представления и внешние таблицы, доступные роли, с оценкой числа строк и комментариями. Не "
        "больше {limit}; чтобы сузить, передайте schema."
    ),
    "tool.list_tables.schema": "Показать объекты только этой схемы; без него — все схемы.",
    "tool.search_schema.title": "Поиск по схеме",
    "tool.search_schema.description": (
        "Находит таблицы, представления и колонки по фрагменту имени или комментария; в большой базе — вместо "
        "листания list_tables. Не больше {limit} совпадений."
    ),
    "tool.describe_table.title": "Описание таблицы",
    "tool.describe_table.description": (
        "Колонки с типами, NOT NULL, значениями по умолчанию и комментариями; ключи, ссылающиеся таблицы, индексы."
    ),
    "tool.sample_rows.title": "Примеры строк",
    "tool.sample_rows.description": (
        "Несколько строк таблицы или представления, все колонки или выбранные. По умолчанию {default}, не "
        "больше {limit}, в произвольном порядке."
    ),
    "tool.explain_query.title": "План запроса",
    "tool.explain_query.description": (
        "План PostgreSQL для одного запроса на чтение, переданного без EXPLAIN; запрос не выполняется."
    ),
    "tool.explain_query.description_analyze": (
        "План PostgreSQL для одного запроса на чтение, переданного без EXPLAIN; с analyze запрос выполняется "
        "в транзакции только на чтение, и в плане видно реальное время."
    ),
    "tool.run_saved_query.title": "Выполнить сохранённый запрос",
    "tool.run_saved_query.description": (
        "Один из запросов, записанных группой в queries.conf, по имени; неизвестное имя перечисляет их. "
        "Не больше {limit} строк. Когда имя подходит, предпочти его run_select."
    ),
    "tool.run_select.title": "Выполнить запрос на чтение",
    "tool.run_select.description": (
        "Одна команда только на чтение: SELECT, WITH, VALUES, TABLE, EXPLAIN или SHOW. Возвращает не больше "
        "{limit} строк, поэтому отбирайте их через WHERE и LIMIT. Данные изменить нельзя: от таких просьб "
        "отказывайтесь."
    ),
    "tool.top_queries.title": "Показать самые тяжёлые запросы",
    "tool.top_queries.description": (
        "Самые тяжёлые запросы базы по суммарному времени, из pg_stat_statements: нормализованные тексты "
        "без литералов, число вызовов, суммарное и среднее время. Не больше {limit}."
    ),
    "top.intro": "Самые тяжёлые запросы по суммарному времени, до {limit}:",
    "top.line": "{calls} вызовов, всего {total} мс, в среднем {mean} мс, {rows} строк: {query}",
    "top.not_installed": (
        "pg_stat_statements в этой базе не установлен: DBA добавляет расширение (нужен "
        "shared_preload_libraries и перезапуск), затем грант из docs/role.sql."
    ),
    "top.no_grant": (
        "Роль не может читать pg_stat_statements. Грант даёт DBA из docs/role.sql: только сам view, но не pg_monitor."
    ),
    "tool.schema_diagram.title": "Нарисовать схему",
    "tool.schema_diagram.description": (
        "Диаграмма erDiagram в Mermaid: таблицы схемы с ключами и внешними ключами или одна таблица с "
        "соседями. Покажите её пользователю в блоке ```mermaid."
    ),
    "list.more": "... записей больше {limit}; чтобы сузить список, передайте schema",
    "list.guessed_schema": "В схеме {schema!r} нет таблиц, поэтому здесь доступные для чтения таблицы всех схем:",
    "search.nothing": (
        "Ничего не нашлось по {text!r}. Попробуйте фрагмент покороче, другое написание или list_tables."
    ),
    "search.more": "... совпадений больше {limit}; уточните фрагмент или передайте schema",
    "search.guessed_schema": "В схеме {schema!r} нет таблиц, поэтому поиск шёл по всем схемам:",
    "describe.columns": "колонки:",
    "describe.constraints": "ограничения:",
    "describe.referenced_by": "на неё ссылаются:",
    "describe.more": "... ссылающихся таблиц больше {limit}",
    "describe.indexes": "индексы:",
    "estimate.unknown": "число строк неизвестно (статистику ещё не собирали)",
    "estimate.empty_or_unknown": "пусто или статистику ещё не собирали",
    "estimate.rows.one": "~{count} строка",
    "estimate.rows.few": "~{count} строки",
    "estimate.rows.many": "~{count} строк",
    "estimate.scaled": "~{amount} строк",
    "estimate.thousands": "{value} тыс.",
    "estimate.millions": "{value} млн",
    "estimate.billions": "{value} млрд",
    "tool.list_schemas.title": "Список схем",
    "tool.list_schemas.description": "Базы стенда и их схемы; вызывайте первым на новом стенде.",
    "tool.compare_schema.title": "Сравнить схему",
    "tool.compare_schema.description": (
        "Чем одна схема отличается на двух стендах — или на stand_a и нескольких (stands): таблицы, колонки, "
        "ограничения, индексы. Данные не читаются."
    ),
}
