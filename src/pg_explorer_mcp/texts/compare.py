"""Texts of the comparison of two databases and of its diagram.

Keys compare, diagram — the first word of each key.
"""

from __future__ import annotations

EN: dict[str, str] = {
    "compare.like": "same as {a}",
    "diagram.need_schema": (
        "Pass schema to draw a schema, or table to draw a table with its neighbours. "
        "Schemas with readable tables: {visible}."
    ),
    "diagram.columns_mode": 'columns must be "keys", "all" or "none"',
    "diagram.summary": "{what}: {tables}, {relationships}",
    "diagram.of_schema": "schema {schema}",
    "diagram.of_table": "{table} and its neighbours within {hops}",
    "diagram.of_table_alone": "{table} alone",
    "diagram.hops.one": "{count} foreign key",
    "diagram.hops.other": "{count} foreign keys",
    "diagram.tables.one": "{count} table",
    "diagram.tables.other": "{count} tables",
    "diagram.relationships.one": "{count} relationship",
    "diagram.relationships.other": "{count} relationships",
    "diagram.columns_cut": (
        "columns left out: with them the diagram would not fit the answer; pass table and depth for a part"
    ),
    "diagram.keys_cut": "tables and relationships only: even the keys would not fit the answer",
    "diagram.too_big": (
        "The diagram does not fit {budget} characters even without columns: {tables}, {relationships}. "
        "Pass table with depth to draw a part of it."
    ),
    "compare.header": "{a}  vs  {b}",
    "compare.only_on": "only on {stand}:",
    "compare.differ": "differ:",
    "compare.same": "identical: {tables}, {columns}",
    "compare.tables.one": "{count} table",
    "compare.tables.other": "{count} tables",
    "compare.columns.one": "{count} column",
    "compare.columns.other": "{count} columns",
    "compare.constraint": "{table}: constraint {name}",
    "compare.index": "{table}: index {name}",
    "compare.only_here": "{what} only on {stand}: {definition}",
    "compare.same_stand": "stand_a and stand_b are both {stand!r}. Pass two different stands.",
    "compare.many_header": "{a}  vs  {count} stands:",
    "compare.summary": "tables only on {a}: {only_a}, only here: {only_b}, differences: {differ}",
    "compare.totals": "same as {a}: {same}; different: {differ}; not checked: {skipped}",
    "compare.b_or_stands": "Pass either stand_b or stands, not both.",
    "compare.need_b": "Pass stand_b, or stands for several stands at once.",
    "compare.no_others": "{pattern!r} names only {stand!r}, the reference itself. Name other stands.",
    "compare.no_schema": (
        "Stand {stand} has no schema {schema!r} in database {database}: the registry lists it, but the database "
        "does not have it. Nothing to compare."
    ),
}

RU: dict[str, str] = {
    "compare.like": "как {a}",
    "diagram.need_schema": (
        "Передайте schema, чтобы нарисовать схему, или table — таблицу с соседями. "
        "Схемы с доступными таблицами: {visible}."
    ),
    "diagram.columns_mode": 'columns должно быть "keys", "all" или "none"',
    "diagram.summary": "{what}: {tables}, {relationships}",
    "diagram.of_schema": "схема {schema}",
    "diagram.of_table": "{table} и соседи не дальше {hops}",
    "diagram.of_table_alone": "{table} без соседей",
    "diagram.hops.one": "{count} внешнего ключа",
    "diagram.hops.few": "{count} внешних ключей",
    "diagram.hops.many": "{count} внешних ключей",
    "diagram.tables.one": "{count} таблица",
    "diagram.tables.few": "{count} таблицы",
    "diagram.tables.many": "{count} таблиц",
    "diagram.relationships.one": "{count} связь",
    "diagram.relationships.few": "{count} связи",
    "diagram.relationships.many": "{count} связей",
    "diagram.columns_cut": (
        "колонки опущены: с ними диаграмма не уместилась бы в ответ; передайте table и depth, чтобы нарисовать часть"
    ),
    "diagram.keys_cut": "только таблицы и связи: даже ключи не уместились бы в ответ",
    "diagram.too_big": (
        "Диаграмма не умещается в {budget} символов даже без колонок: {tables}, {relationships}. "
        "Передайте table с depth, чтобы нарисовать часть."
    ),
    "compare.header": "{a}  vs  {b}",
    "compare.only_on": "только на {stand}:",
    "compare.differ": "отличаются:",
    "compare.same": "одинаково: {tables}, {columns}",
    "compare.tables.one": "{count} таблица",
    "compare.tables.few": "{count} таблицы",
    "compare.tables.many": "{count} таблиц",
    "compare.columns.one": "{count} колонка",
    "compare.columns.few": "{count} колонки",
    "compare.columns.many": "{count} колонок",
    "compare.constraint": "{table}: ограничение {name}",
    "compare.index": "{table}: индекс {name}",
    "compare.only_here": "{what} только на {stand}: {definition}",
    "compare.same_stand": "stand_a и stand_b — один и тот же стенд {stand!r}. Передайте два разных стенда.",
    "compare.many_header": "{a}  против стендов: {count}",
    "compare.summary": "таблиц только на {a}: {only_a}, только здесь: {only_b}, отличий: {differ}",
    "compare.totals": "как {a}: {same}; отличаются: {differ}; не проверены: {skipped}",
    "compare.b_or_stands": "Передайте либо stand_b, либо stands, не оба.",
    "compare.need_b": "Передайте stand_b или stands для нескольких стендов сразу.",
    "compare.no_others": "{pattern!r} называет только {stand!r} — сам эталон. Назовите другие стенды.",
    "compare.no_schema": (
        "На стенде {stand} в базе {database} нет схемы {schema!r}: она есть в реестре, но не в базе. Сравнивать нечего."
    ),
}
