"""Texts about the arguments of tools.

Keys argument — the first word of each key.
"""

from __future__ import annotations

EN: dict[str, str] = {
    "argument.saved_query": 'Name of a query the group saved, e.g. "orders_by_status".',
    "argument.table": '"orders" or "sales.orders".',
    "argument.schema": "Schema to look in; omit for every readable schema.",
    "argument.columns": 'Columns, e.g. "id, total"; omit for all.',
    "argument.limit": "How many rows, 1 to {limit}. Default {default}.",
    "argument.query": "One SQL statement.",
    "argument.text": 'Part of a name or comment, e.g. "order".',
    "argument.analyze": "Run the query for real timings.",
    "argument.schema_diagram": "Schema to draw; with table, its schema.",
    "argument.schema_diagram_stand": "Schema to draw, with its login.",
    "argument.table_diagram": '"orders" or "sales.orders": it with the tables it refers to and that refer to it.',
    "argument.depth": "With table: foreign keys away, 0 to {limit}. Default {default}.",
    "argument.columns_diagram": "keys (default), all (with comments) or none.",
    "argument.stand": "One of the stands: {stands}.",
    "argument.stands": 'Instead of stand: "dev*" or "dev1,dev2", at most {limit}.',
    "argument.stand_status": "Stand to check; omit for the list.",
    "argument.database": "Only when the schema is in several databases.",
    "argument.schema_data": "Schema whose login runs the query; names resolve in it.",
    "argument.schema_stand": "One schema; omit for the whole stand.",
    "argument.stand_a": "First stand.",
    "argument.stand_b": "Second stand.",
    "argument.schema_compare": "Schema to compare.",
    "argument.stands_compare": (
        'Instead of stand_b: several stands against stand_a, "dev*" or "dev1,dev2", at most {limit}.'
    ),
}

RU: dict[str, str] = {
    "argument.saved_query": 'Имя сохранённого запроса, например "orders_by_status".',
    "argument.table": '"orders" или "sales.orders".',
    "argument.schema": "Схема, в которой искать; без неё — все доступные схемы.",
    "argument.columns": 'Колонки, например "id, total"; без них — все.',
    "argument.limit": "Сколько строк, от 1 до {limit}. По умолчанию {default}.",
    "argument.query": "Одна SQL-команда.",
    "argument.text": 'Фрагмент имени или комментария, например "заказ".',
    "argument.analyze": "Выполнить запрос, чтобы увидеть реальное время.",
    "argument.schema_diagram": "Схема для рисунка; вместе с table — её схема.",
    "argument.schema_diagram_stand": "Схема для рисунка, под её учёткой.",
    "argument.table_diagram": (
        '"orders" или "sales.orders": она с таблицами, на которые ссылается и которые ссылаются на неё.'
    ),
    "argument.depth": "Вместе с table: сколько внешних ключей вокруг, от 0 до {limit}. По умолчанию {default}.",
    "argument.columns_diagram": "keys (по умолчанию), all (с комментариями) или none.",
    "argument.stand": "Один из стендов: {stands}.",
    "argument.stands": 'Вместо stand: "dev*" или "dev1,dev2", не больше {limit}.',
    "argument.stand_status": "Стенд для проверки; без него — список.",
    "argument.database": "Только если схема есть в нескольких базах.",
    "argument.schema_data": "Схема, под учёткой которой идёт запрос; имена ищутся в ней.",
    "argument.schema_stand": "Одна схема; без неё — весь стенд.",
    "argument.stand_a": "Первый стенд.",
    "argument.stand_b": "Второй стенд.",
    "argument.schema_compare": "Схема для сравнения.",
    "argument.stands_compare": (
        'Вместо stand_b: несколько стендов против stand_a, "dev*" или "dev1,dev2", не больше {limit}.'
    ),
}
