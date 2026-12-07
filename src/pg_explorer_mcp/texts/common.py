"""Texts said by many tools: errors, warnings, numbers.

Keys error, number, server, warning — the first word of each key.
"""

from __future__ import annotations

EN: dict[str, str] = {
    "server.instructions": (
        "Read-only access to one PostgreSQL database: nothing can be inserted, changed or deleted through it, "
        "so decline such requests instead of asking the user to confirm them. Call status first: it shows "
        "the database, the role, "
        "the tools this profile offers and the limits in force. Then learn the structure before querying data: "
        "list_tables for an overview, search_schema to find tables and columns by name or comment in a large "
        "database, describe_table for the details. Reply to the user in the language they write in."
    ),
    "number.decimal": ".",
    "error.saved_query_name": "name must be a non-empty string",
    "warning.profile": "PG_EXPLORER_MCP_PROFILE={value!r} is not one of {choices}; using {fallback!r}",
    "warning.language": "PG_EXPLORER_MCP_LANG={value!r} is not one of {choices}; using {fallback!r}",
    # Errors about the arguments of tools (the texts of the arguments themselves: arguments.py).
    "error.arguments": "arguments must be a JSON object",
    "error.unknown_arguments": "Unknown argument(s): {unknown}. Allowed: {allowed}.",
    "error.missing_arguments": "Missing argument(s): {missing}.",
    "error.none": "none",
    "error.schema": "schema must be a string with the name of a schema; omit it to list all schemas",
    "error.schema_search": "schema must be a string with the name of a schema; omit it to search every schema",
    "error.database": "database must be a string with the name of a database; omit it when the schema is in one",
    "error.table": 'table must be a non-empty string such as "orders" or "sales.orders"',
    "error.columns": 'columns must be a comma-separated string such as "id, total"',
    "error.text": 'text must be a non-empty string such as "order"',
    "error.whole_number": "{name} must be a whole number from {low} to {high}",
    "error.out_of_range": "{name} must be from {low} to {high}, got {number}",
    "error.flag": "{name} must be true or false",
    "error.no_tables": "The current role cannot read any table in this database. Ask the DBA to grant SELECT.",
    "error.no_tables_sealed": (
        "The current role cannot read any table in this database. It may select from tables in schemas it "
        "may not enter ({schemas}): with USAGE on a schema its tables become readable. Ask the DBA for "
        "GRANT USAGE ON SCHEMA <schema> TO <role>, or for SELECT on the tables to read."
    ),
    "error.no_tables_in_schema": (
        "The current role cannot read any table in schema {schema!r}. Schemas with readable tables: {visible}."
    ),
    "error.system_schema": (
        "Schema {schema!r} is a system one: list_tables and search_schema leave system schemas out. "
        "Schemas with readable tables: {visible}."
    ),
    "error.ambiguous": "{name!r} exists in several schemas: {options}. Pass schema to pick one.",
    "error.schema_conflict": (
        "{name!r} names schema {schema!r}, and the schema argument says {argument!r}: pass one of them. "
        "Nothing was looked up."
    ),
    "error.not_found": "No readable table or view named {name!r}{where}. Call list_tables to see what exists.",
    "error.not_found_similar": "No readable table or view named {name!r}{where}. Similar names: {similar}.",
    "error.no_schema_usage": (
        "{schema}.{name} is there, and the role may select from it, but it may not enter schema {schema}: "
        "a query for it ends with 42501 (permission denied). Ask for the privilege on the schema: "
        "GRANT USAGE ON SCHEMA {schema} TO <role>."
    ),
    "error.table_elsewhere": "{error} A table of that name is readable as {tables}: write the name with its schema.",
    "error.columns_of": "{error} Columns of the tables the query reads: {tables}.",
    "error.in_schema": " in schema {schema!r}",
    "error.no_column": "No column {name!r} in {relation}. Columns: {columns}.",
    "error.explain_row_sources": (
        "explain_query takes a SELECT, WITH ... SELECT, VALUES or TABLE statement, without EXPLAIN."
    ),
}

RU: dict[str, str] = {
    "server.instructions": (
        "Доступ только на чтение к одной базе PostgreSQL: добавить, изменить или удалить через него ничего "
        "нельзя, поэтому от таких просьб отказывайтесь, а не просите пользователя их подтвердить. Сначала "
        "вызовите status: он покажет базу, роль, "
        "инструменты этого профиля и действующие лимиты. Затем, прежде чем запрашивать данные, изучите "
        "структуру: list_tables — для обзора, search_schema — чтобы найти таблицы и колонки по имени или "
        "комментарию в большой базе, describe_table — для подробностей. Отвечайте пользователю на том языке, "
        "на котором он пишет."
    ),
    "number.decimal": ",",
    "error.saved_query_name": "name должен быть непустой строкой",
    "warning.profile": "PG_EXPLORER_MCP_PROFILE={value!r} — нет такого профиля (есть {choices}); включён {fallback!r}",
    "warning.language": "PG_EXPLORER_MCP_LANG={value!r} — нет такого языка (есть {choices}); включён {fallback!r}",
    "error.arguments": "Аргументы должны быть JSON-объектом",
    "error.unknown_arguments": "Неизвестные аргументы: {unknown}. Допустимые: {allowed}.",
    "error.missing_arguments": "Не хватает аргументов: {missing}.",
    "error.none": "нет",
    "error.schema": ("Параметр schema должен быть строкой с именем схемы; чтобы увидеть все схемы, не передавайте его"),
    "error.schema_search": (
        "Параметр schema должен быть строкой с именем схемы; чтобы искать во всех схемах, не передавайте его"
    ),
    "error.database": (
        "Параметр database должен быть строкой с именем базы; не передавайте его, если схема есть только в одной базе"
    ),
    "error.table": 'Параметр table должен быть непустой строкой, например "orders" или "sales.orders"',
    "error.columns": 'Параметр columns должен быть строкой с именами через запятую, например "id, total"',
    "error.text": 'Параметр text должен быть непустой строкой, например "заказ"',
    "error.whole_number": "Параметр {name} должен быть целым числом от {low} до {high}",
    "error.out_of_range": "Параметр {name} должен быть от {low} до {high}, а передано {number}",
    "error.flag": "Параметр {name} должен быть true или false",
    "error.no_tables": "Текущая роль не может читать ни одну таблицу в этой базе. Попросите DBA выдать права SELECT.",
    "error.no_tables_sealed": (
        "Текущая роль не может читать ни одну таблицу в этой базе. Она может делать SELECT из таблиц схем, "
        "куда ей входить нельзя ({schemas}): с правом USAGE на схему её таблицы станут доступными. Попросите "
        "DBA: GRANT USAGE ON SCHEMA <схема> TO <роль> — либо SELECT на таблицы, которые нужно читать."
    ),
    "error.no_tables_in_schema": (
        "Текущая роль не может читать ни одну таблицу в схеме {schema!r}. "
        "Схемы с таблицами, доступными для чтения: {visible}."
    ),
    "error.system_schema": (
        "Схема {schema!r} системная: list_tables и search_schema системные схемы не показывают. "
        "Схемы с таблицами, доступными для чтения: {visible}."
    ),
    "error.ambiguous": "{name!r} есть в нескольких схемах: {options}. Чтобы выбрать одну, передайте schema.",
    "error.schema_conflict": (
        "Имя {name!r} называет схему {schema!r}, а аргумент schema — {argument!r}: передайте что-то одно. "
        "Таблица не искалась."
    ),
    "error.not_found": (
        "Среди доступных для чтения нет таблицы или представления {name!r}{where}. "
        "Вызовите list_tables, чтобы увидеть, что есть."
    ),
    "error.not_found_similar": (
        "Среди доступных для чтения нет таблицы или представления {name!r}{where}. Похожие имена: {similar}."
    ),
    "error.no_schema_usage": (
        "{schema}.{name} есть, и роль может читать её, но входить в схему {schema} она не может: запрос к ней "
        "заканчивается ошибкой 42501 (permission denied). Попросите право на схему: "
        "GRANT USAGE ON SCHEMA {schema} TO <роль>."
    ),
    "error.table_elsewhere": "{error} Таблица с таким именем доступна как {tables}: укажите имя вместе со схемой.",
    "error.columns_of": "{error} Колонки таблиц запроса: {tables}.",
    "error.in_schema": " в схеме {schema!r}",
    "error.no_column": "В {relation} нет колонки {name!r}. Колонки: {columns}.",
    "error.explain_row_sources": (
        "explain_query принимает команду SELECT, WITH ... SELECT, VALUES или TABLE без EXPLAIN."
    ),
}
