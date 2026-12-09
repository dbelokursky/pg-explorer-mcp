"""Texts of the read-only policy, the budget, the query log and the plan and rows tools.

Keys budget, plan, querylog, rows, sql — the first word of each key.
"""

from __future__ import annotations

EN: dict[str, str] = {
    "querylog.relative": "the path must be absolute",
    "querylog.readable_by_others": "the query log {path} is readable by other users: chmod 600 {path}",
    "rows.count.one": "({count} row)",
    "rows.count.other": "({count} rows)",
    "rows.more.one": "({count} row shown, there are more: narrow the query with WHERE, ORDER BY or LIMIT)",
    "rows.more.other": "({count} rows shown, there are more: narrow the query with WHERE, ORDER BY or LIMIT)",
    "rows.heavy": (
        "the rest is not read: the rows are large, and at most {limit} of data is read at once. "
        "Select fewer or shorter columns, or narrow the query with WHERE or LIMIT."
    ),
    "plan.more": "... plan longer than {limit} lines",
    "budget.notice": (
        "… answer cut to {budget} characters: {shown} of {total} lines shown. "
        "Narrow the request (one schema or table, fewer columns or rows) to see the rest."
    ),
    # The read-only SQL check.
    "sql.summary": "SELECT, WITH ... SELECT, VALUES, TABLE, EXPLAIN and SHOW",
    "sql.empty": "query must be a non-empty string with one SQL statement",
    "sql.only_comments": "The query has no statement, only comments.",
    "sql.one_statement": "Send one statement per call: the query has ';' between statements.",
    "sql.not_allowed": (
        "{word} is not allowed: this server only reads, so tell the user the change cannot be made here. "
        "Read-only statements: {allowed}."
    ),
    "sql.not_allowed_other": "This statement is not allowed: this server only reads. Read-only statements: {allowed}.",
    "sql.explain": "EXPLAIN is allowed only for SELECT, WITH ... SELECT, VALUES and TABLE.",
    "sql.forbidden_word": (
        "{word} is not allowed: {reason}. This server only reads: tell the user the change cannot be made here."
    ),
    "sql.row_locks": "Row locks (FOR SHARE, FOR KEY SHARE) are not allowed: they block other sessions.",
    "sql.function": "Function {name}() is not allowed: {reason}.",
    "sql.unterminated_dollar": "Unterminated dollar-quoted string.",
    "sql.unterminated_comment": "Unterminated /* comment.",
    "sql.unterminated_quote": "Unterminated {quote} quote.",
    "sql.unicode_identifier": (
        'Identifiers written as U&"..." are not allowed: write the name as it is, in double quotes if it needs them.'
    ),
    "sql.unencodable": (
        "The query holds a broken character that no encoding can send to PostgreSQL (a lone surrogate, "
        "{character}). A client that split a surrogate pair sent one half of it: write the character itself, "
        "or remove it."
    ),
    "sql.word.insert": "INSERT changes data",
    "sql.word.update": "UPDATE changes data, and FOR UPDATE locks rows",
    "sql.word.delete": "DELETE changes data",
    "sql.word.merge": "MERGE changes data",
    "sql.word.into": "SELECT ... INTO creates a table",
    "sql.reason.ends_session": "it ends another session",
    "sql.reason.cancels_query": "it cancels another session's query",
    "sql.reason.settings": "it changes session settings",
    "sql.reason.unseen_sql": "it runs SQL text this check never saw",
    "sql.reason.unseen_cursor": "it reads a cursor this check never saw",
    "sql.reason.reads_files": "it reads files on the database server",
    "sql.reason.inspects_files": "it inspects files on the database server",
    "sql.reason.writes_files": "it writes files on the database server",
    "sql.reason.lists_files": "it lists files on the database server",
    "sql.reason.large_objects": "it changes large objects",
    "sql.reason.administers": "it administers the server",
    "sql.reason.signals": "it signals another session",
    "sql.reason.wal": "it writes to the WAL",
    "sql.reason.catalog": "it changes the catalog",
    "sql.reason.wakes": "it wakes other sessions",
    "sql.reason.sequence": "it changes a sequence",
    "sql.reason.sleeps": "it holds the connection doing nothing",
    "sql.reason.dblink": "it opens a separate connection that this server's read-only mode does not cover",
    "sql.reason.resets_stats": "it resets statistics",
    "sql.reason.replication": "it controls replication",
    "sql.reason.advisory": "advisory locks outlive the query and block other sessions",
    "sql.reason.slots": "it changes replication slots",
}

RU: dict[str, str] = {
    "querylog.relative": "путь должен быть абсолютным",
    "querylog.readable_by_others": "журнал запросов {path} могут читать и другие пользователи: chmod 600 {path}",
    "rows.count.one": "({count} строка)",
    "rows.count.few": "({count} строки)",
    "rows.count.many": "({count} строк)",
    "rows.more.one": "(показана {count} строка, есть ещё: сузьте запрос через WHERE, ORDER BY или LIMIT)",
    "rows.more.few": "(показаны {count} строки, есть ещё: сузьте запрос через WHERE, ORDER BY или LIMIT)",
    "rows.more.many": "(показано {count} строк, есть ещё: сузьте запрос через WHERE, ORDER BY или LIMIT)",
    "rows.heavy": (
        "остальное не прочитано: строки крупные, за раз читается не больше {limit} данных. "
        "Выберите меньше колонок или более короткие либо сузьте запрос через WHERE или LIMIT."
    ),
    "plan.more": "... план длиннее {limit} строк",
    "budget.notice": (
        "… ответ обрезан до {budget} символов: показано строк — {shown} из {total}. "
        "Чтобы увидеть остальное, сузьте запрос: одна схема или таблица, меньше колонок или строк."
    ),
    "sql.summary": "SELECT, WITH ... SELECT, VALUES, TABLE, EXPLAIN и SHOW",
    "sql.empty": "Параметр query должен быть непустой строкой с одной SQL-командой",
    "sql.only_comments": "В запросе нет команды, только комментарии.",
    "sql.one_statement": "Отправляйте одну команду за вызов: в запросе есть ';' между командами.",
    "sql.not_allowed": (
        "Команда {word} запрещена: этот сервер только читает, поэтому скажите пользователю, что изменить "
        "данные здесь нельзя. Разрешены команды на чтение: {allowed}."
    ),
    "sql.not_allowed_other": (
        "Такая команда запрещена: этот сервер только читает. Разрешены команды на чтение: {allowed}."
    ),
    "sql.explain": "EXPLAIN разрешён только для SELECT, WITH ... SELECT, VALUES и TABLE.",
    "sql.forbidden_word": (
        "Ключевое слово {word} запрещено: {reason}. Этот сервер только читает: скажите пользователю, что "
        "изменить данные здесь нельзя."
    ),
    "sql.row_locks": "Блокировки строк (FOR SHARE, FOR KEY SHARE) запрещены: они мешают другим сессиям.",
    "sql.function": "Функция {name}() запрещена: {reason}.",
    "sql.unterminated_dollar": "Строка в долларовых кавычках не закрыта.",
    "sql.unterminated_comment": "Комментарий /* не закрыт.",
    "sql.unterminated_quote": "Кавычка {quote} не закрыта.",
    "sql.unicode_identifier": (
        'Идентификаторы в записи U&"..." запрещены: напишите имя как есть, при необходимости в двойных кавычках.'
    ),
    "sql.unencodable": (
        "В запросе повреждённый символ, который ни одна кодировка не отправит PostgreSQL (одиночный суррогат, "
        "{character}). Клиент, разделивший суррогатную пару, прислал одну его половину: напишите сам символ "
        "или уберите его."
    ),
    "sql.word.insert": "INSERT меняет данные",
    "sql.word.update": "UPDATE меняет данные, а FOR UPDATE блокирует строки",
    "sql.word.delete": "DELETE меняет данные",
    "sql.word.merge": "MERGE меняет данные",
    "sql.word.into": "SELECT ... INTO создаёт таблицу",
    "sql.reason.ends_session": "она завершает чужую сессию",
    "sql.reason.cancels_query": "она отменяет запрос чужой сессии",
    "sql.reason.settings": "она меняет настройки сессии",
    "sql.reason.unseen_sql": "она выполняет текст SQL, который эта проверка не видела",
    "sql.reason.unseen_cursor": "она читает курсор, который эта проверка не видела",
    "sql.reason.reads_files": "она читает файлы на сервере базы",
    "sql.reason.inspects_files": "она смотрит файлы на сервере базы",
    "sql.reason.writes_files": "она пишет файлы на сервере базы",
    "sql.reason.lists_files": "она перечисляет файлы на сервере базы",
    "sql.reason.large_objects": "она меняет большие объекты",
    "sql.reason.administers": "она управляет сервером",
    "sql.reason.signals": "она посылает сигнал чужой сессии",
    "sql.reason.wal": "она пишет в WAL",
    "sql.reason.catalog": "она меняет системный каталог",
    "sql.reason.wakes": "она будит другие сессии",
    "sql.reason.sequence": "она меняет последовательность",
    "sql.reason.sleeps": "она держит соединение впустую",
    "sql.reason.dblink": "она открывает отдельное соединение, на которое режим только чтения не распространяется",
    "sql.reason.resets_stats": "она сбрасывает статистику",
    "sql.reason.replication": "она управляет репликацией",
    "sql.reason.advisory": "advisory-блокировки переживают запрос и мешают другим сессиям",
    "sql.reason.slots": "она меняет слоты репликации",
}
