"""Texts of the stand registry: listing, status, kinds of failures.

Keys kind, stands, status — the first word of each key.
"""

from __future__ import annotations

EN: dict[str, str] = {
    "status.glossary": "glossary: {entries} from {path}",
    "status.queries": "saved queries: {entries} from {path}",
    "status.version": "pg-explorer-mcp {version} on Python {python}, installed at {path}",
    "status.name": "server name: {name}",
    "status.read_only": (
        "access: read only. Nothing can be inserted, changed or deleted through this server: decline such "
        "requests instead of asking the user to confirm them."
    ),
    "status.target": "target: {target}",
    "status.profile": "profile: {profile} ({tools})",
    "status.language": "language: {language}",
    "status.query_log": "query log: {path}",
    "status.query_log_off": "query log: off",
    "status.query_log_problem": "query log: {path}, not written: {problem}",
    "status.warning": "warning: {warning}",
    "status.unavailable": "database: unavailable. {reason}",
    "status.connected": "database: connected to {database} as {user}, PostgreSQL {version}",
    "status.limits": (
        "limits: read only = {read_only}, statement timeout = {timeout}, list_tables returns at most "
        "{tables} entries, answers are cut at {budget} characters"
    ),
    "status.superuser": (
        "warning: the role connects as a superuser. Give the agent the read-only role of docs/role.sql "
        "instead: for a superuser, READ ONLY is not the boundary it is for an ordinary role"
    ),
    # Passwords: the store of the system, and where a password came from (passwords.py, ADR 0012).
    "status.password_store": "password store: {store}",
    "status.password_store_off": "password store: off ({variable})",
    "status.password_store_none": (
        "password store: this system has none, so the password comes from PGPASSWORD or the password file"
    ),
    "status.password_from": "password: from {source}",
    "status.password_unset": "password: not set. Put it into the password store: {command}",
    "kind.r": "table",
    "kind.p": "partitioned table",
    "kind.v": "view",
    "kind.m": "materialized view",
    "kind.f": "foreign table",
    # Many stands in one server entry (ADR 0006).
    "stands.instructions": (
        "This server reaches many stands. status lists them, list_schemas shows the schemas of one. Every "
        "tool takes stand; reading data also takes schema, whose login the server uses; database only when "
        "the schema is in several databases of the stand. search_schema and run_select take stands instead of "
        "stand for several stands in one call; compare_schema compares one schema on two stands."
    ),
    "stands.status_note": "With stand it also checks that stand.",
    "status.stands": "stands: {count} ({stands}), connections in the registry: {connections}",
    "status.registry": "registry: {files}",
    "status.limits_stands": (
        "limits: list_tables returns at most {tables} entries per database, answers are cut at {budget} "
        "characters, at most {connections} connections stay open, stands covers at most {many} stands per call"
    ),
    "status.stand_hint": "pass stand to status to check that stand's connection",
    "status.checked_with": "checked with {label}",
    "stands.no_stand_argument": "Pass {argument}, one of: {stands}.",
    "stands.unknown": "No stand {stand!r} in the registry. Stands: {stands}.",
    "stands.unknown_similar": "No stand {stand!r} in the registry. Similar: {similar}.",
    "stands.no_stand_or_stands": (
        'Pass stand, one of: {stands}; or stands for several at once, e.g. "dev1,dev2" or "dev*".'
    ),
    "stands.bad_stands_argument": (
        'stands must be stand names separated by commas or a pattern, e.g. "dev1,dev2" or "dev*". Stands: {stands}.'
    ),
    "stands.one_or_many": "Pass either stand or stands, not both.",
    "stands.no_match": "No stand matches {pattern!r}. Stands: {stands}.",
    "stands.too_many.one": (
        "{patterns!r} means {count} stand ({stands}), and one call covers at most {limit}. "
        "Narrow the pattern or name up to {limit} stands separated by commas."
    ),
    "stands.too_many.other": (
        "{patterns!r} means {count} stands ({stands}), and one call covers at most {limit}. "
        "Narrow the pattern or name up to {limit} stands separated by commas."
    ),
    "stands.out_of_time": (
        "{stands}: no answer within the {budget} seconds of the call; ask about them in another call."
    ),
    "stands.no_rows": "no rows on {stands}",
    "stands.no_matches": "nothing matches on {stands}",
    "stands.no_schema_argument": (
        "Pass schema: on stand {stand} data is read in the schema you name, with its login. Its schemas: {schemas}."
    ),
    "stands.unknown_schema": (
        "Stand {stand} has no schema {schema!r} that the server has a login for. Its schemas: {schemas}."
    ),
    "stands.any_schema": "any schema of {databases}: list_schemas shows them",
    "stands.whole_databases": "any schema of {databases}, passed with database",
    "stands.schema_in_whole_databases": (
        "Schema {schema!r} is not in the registry of {stand}, and its databases {databases} are each read as a "
        "whole with one login. Pass database to say which one holds it."
    ),
    "stands.more_schemas": "{names} and more, {count} in all",
    "stands.no_readable_schemas": "no schema with tables that {login} can read",
    "stands.more_names": "{names} and more, {count} in all: list_schemas shows them",
    "stands.more_stands": "{names} and more, {count} in all: status lists them",
    "stands.ask_every": 'To look on every stand, call again with stands: "*" in place of stand.',
    "stands.ask_several": (
        "To look on several stands in one call, pass stands in place of stand: a list or a pattern, "
        "at most {limit} stands."
    ),
    "stands.elsewhere": "Schema {schema} is on {stands} as well; pass stands to ask up to {limit} stands in one call.",
    "stands.unknown_schema_similar": (
        "Stand {stand} has no schema {schema!r} that the server has a login for. Similar: {similar}."
    ),
    "stands.schema_in_databases": (
        "Schema {schema!r} exists in several databases of {stand}: {databases}. Pass database to pick one."
    ),
    "stands.schema_elsewhere": (
        "Schema {schema!r} of {stand} is in {databases}, not in {database!r}. Pass one of those as database."
    ),
    "stands.unknown_database": "Stand {stand} has no database {database!r} in the registry. Databases: {databases}.",
    "stands.table_in_several": "{name!r} exists in several schemas of {stand}: {options}. Pass schema to pick one.",
    "stands.no_tables": "No tables or views in {schemas}: these schemas are empty or missing in this database.",
    "stands.table_not_found": (
        "No table or view {name!r} in the schemas of {stand} the server can read. Call search_schema or list_schemas."
    ),
    "stands.table_elsewhere": (
        "{error} In this database a table of that name is in schema {schemas}: call again with that schema."
    ),
    "stands.unreadable": "cannot read the stands registry {path}: {error}",
    "stands.bad_line": "{path}: {problem}",
    "stands.line": "line {number} is neither [section] nor key=value",
    "stands.no_host": "stand connection {name} in {path} has no host, skipped",
    "stands.bad_number": "stand connection {name} in {path} has {option}={value!r}, not a number, skipped",
    "stands.bad_hosts": "stand connection {name} in {path}: {problem}, skipped",
    "stands.none_found": (
        "PG_EXPLORER_MCP_STANDS is set, but no stands were found in {files}; working with the PG* settings; "
        "install.py import brings the stands in from DBeaver, DataGrip or a pg_service.conf file"
    ),
    "stands.more_warnings": "... and {count} more problems in the stands registry",
    "stands.readable_by_others": "{path} holds a password, and other users can read it: chmod 600 {path}",
    "stands.password_in_registry": (
        "{path} holds a password in clear text: move it into the password store with {command} and drop the line"
    ),
    "stands.reload_kept": (
        "the stands registry changed ({files}), but no stands could be read from it: keeping the stands read before"
    ),
}

RU: dict[str, str] = {
    "status.glossary": "глоссарий: {entries} из {path}",
    "status.queries": "сохранённые запросы: {entries} из {path}",
    "status.version": "pg-explorer-mcp {version} на Python {python}, установлен в {path}",
    "status.name": "имя сервера: {name}",
    "status.read_only": (
        "доступ: только чтение. Добавить, изменить или удалить данные через этот сервер нельзя: от таких "
        "просьб отказывайтесь, а не просите пользователя их подтвердить."
    ),
    "status.target": "адрес: {target}",
    "status.profile": "профиль: {profile} ({tools})",
    "status.language": "язык: {language}",
    "status.query_log": "журнал запросов: {path}",
    "status.query_log_off": "журнал запросов: выключен",
    "status.query_log_problem": "журнал запросов: {path}, запись не удалась: {problem}",
    "status.warning": "предупреждение: {warning}",
    "status.unavailable": "база: недоступна. {reason}",
    "status.connected": "база: подключено к {database} под ролью {user}, PostgreSQL {version}",
    "status.limits": (
        "лимиты: только чтение = {read_only}, таймаут запроса = {timeout}, list_tables возвращает не больше "
        "{tables} записей, ответы обрезаются до {budget} символов"
    ),
    "status.superuser": (
        "предупреждение: роль подключается как суперпользователь. Дайте агенту роль только для чтения "
        "из docs/role.sql: для суперпользователя READ ONLY — не та граница, что для обычной роли"
    ),
    "status.password_store": "хранилище паролей: {store}",
    "status.password_store_off": "хранилище паролей: выключено ({variable})",
    "status.password_store_none": (
        "хранилище паролей: на этой системе его нет, пароль берётся из PGPASSWORD или файла паролей"
    ),
    "status.password_from": "пароль: из {source}",
    "status.password_unset": "пароль: не задан. Положите его в хранилище паролей: {command}",
    "kind.r": "таблица",
    "kind.p": "секционированная таблица",
    "kind.v": "представление",
    "kind.m": "материализованное представление",
    "kind.f": "внешняя таблица",
    "stands.instructions": (
        "Этот сервер работает со многими стендами. status перечисляет их, list_schemas показывает схемы "
        "стенда. Каждый инструмент принимает stand; для чтения данных нужна и schema — сервер берёт её "
        "учётку; database — только если схема есть в нескольких базах стенда. search_schema и run_select "
        "принимают вместо stand ещё и stands — несколько стендов за один вызов; compare_schema сравнивает "
        "одну схему на двух стендах."
    ),
    "stands.status_note": "Со stand ещё и проверяет этот стенд.",
    "status.stands": "стенды: {count} ({stands}), подключений в реестре: {connections}",
    "status.registry": "реестр: {files}",
    "status.limits_stands": (
        "лимиты: list_tables возвращает не больше {tables} записей на базу, ответы обрезаются до {budget} "
        "символов, открытыми держатся не больше {connections} подключений, stands охватывает не больше {many} "
        "стендов за вызов"
    ),
    "status.stand_hint": "передайте status стенд, чтобы проверить подключение к нему",
    "status.checked_with": "проверено через {label}",
    "stands.no_stand_argument": "Передайте {argument}, один из: {stands}.",
    "stands.unknown": "В реестре нет стенда {stand!r}. Стенды: {stands}.",
    "stands.unknown_similar": "В реестре нет стенда {stand!r}. Похожие: {similar}.",
    "stands.no_stand_or_stands": (
        'Передайте stand, один из: {stands}; или stands для нескольких сразу, например "dev1,dev2" или "dev*".'
    ),
    "stands.bad_stands_argument": (
        'Параметр stands должен быть именами стендов через запятую или шаблоном, например "dev1,dev2" или "dev*". '
        "Стенды: {stands}."
    ),
    "stands.one_or_many": "Передайте либо stand, либо stands, но не оба сразу.",
    "stands.no_match": "Под {pattern!r} не подходит ни один стенд. Стенды: {stands}.",
    "stands.too_many.one": (
        "{patterns!r} — это {count} стенд ({stands}), а один вызов охватывает не больше {limit}. "
        "Сузьте шаблон или перечислите через запятую не больше {limit} стендов."
    ),
    "stands.too_many.few": (
        "{patterns!r} — это {count} стенда ({stands}), а один вызов охватывает не больше {limit}. "
        "Сузьте шаблон или перечислите через запятую не больше {limit} стендов."
    ),
    "stands.too_many.many": (
        "{patterns!r} — это {count} стендов ({stands}), а один вызов охватывает не больше {limit}. "
        "Сузьте шаблон или перечислите через запятую не больше {limit} стендов."
    ),
    "stands.out_of_time": "{stands}: не ответили за {budget} секунд вызова; спросите о них отдельным вызовом.",
    "stands.no_rows": "нет строк на {stands}",
    "stands.no_matches": "ничего не нашлось на {stands}",
    "stands.no_schema_argument": (
        "Передайте schema: на стенде {stand} данные читаются в схеме, которую вы назовёте, под её учёткой. "
        "Его схемы: {schemas}."
    ),
    "stands.unknown_schema": (
        "На стенде {stand} нет схемы {schema!r}, для которой у сервера есть учётка. Его схемы: {schemas}."
    ),
    "stands.any_schema": "любая схема базы {databases}: list_schemas покажет их",
    "stands.whole_databases": "любая схема базы {databases} вместе с database",
    "stands.schema_in_whole_databases": (
        "Схемы {schema!r} нет в реестре стенда {stand}, а его базы {databases} читаются целиком, каждая одной "
        "учёткой. Передайте database, чтобы сказать, в какой из них она."
    ),
    "stands.more_schemas": "{names} и другие, всего {count}",
    "stands.no_readable_schemas": "ни одной схемы с таблицами, которые читает {login}",
    "stands.more_names": "{names} и другие, всего {count}: list_schemas покажет все",
    "stands.more_stands": "{names} и другие, всего {count}: status покажет все",
    "stands.ask_every": 'Чтобы посмотреть на всех стендах, вызовите ещё раз со stands: "*" вместо stand.',
    "stands.ask_several": (
        "Чтобы посмотреть на нескольких стендах одним вызовом, передайте stands вместо stand: список или шаблон, "
        "не больше {limit} стендов."
    ),
    "stands.elsewhere": (
        "Схема {schema} есть и на {stands}; передайте stands, чтобы спросить до {limit} стендов одним вызовом."
    ),
    "stands.unknown_schema_similar": (
        "На стенде {stand} нет схемы {schema!r}, для которой у сервера есть учётка. Похожие: {similar}."
    ),
    "stands.schema_in_databases": (
        "Схема {schema!r} есть в нескольких базах стенда {stand}: {databases}. Передайте database, чтобы выбрать."
    ),
    "stands.schema_elsewhere": (
        "Схема {schema!r} стенда {stand} есть в {databases}, а не в {database!r}. Передайте одну из них в database."
    ),
    "stands.unknown_database": "На стенде {stand} в реестре нет базы {database!r}. Базы: {databases}.",
    "stands.table_in_several": (
        "{name!r} есть в нескольких схемах стенда {stand}: {options}. Передайте schema, чтобы выбрать одну."
    ),
    "stands.no_tables": "В схемах {schemas} нет таблиц и представлений: схемы пустые или их нет в этой базе.",
    "stands.table_not_found": (
        "В схемах стенда {stand}, которые читает сервер, нет таблицы или представления {name!r}. "
        "Вызовите search_schema или list_schemas."
    ),
    "stands.table_elsewhere": (
        "{error} В этой базе таблица с таким именем есть в схеме {schemas}: повторите вызов с этой схемой."
    ),
    "stands.unreadable": "не удалось прочитать реестр стендов {path}: {error}",
    "stands.bad_line": "{path}: {problem}",
    "stands.line": "строка {number} — не [секция] и не ключ=значение",
    "stands.no_host": "у подключения {name} в {path} нет host, пропущено",
    "stands.bad_number": "у подключения {name} в {path} {option}={value!r} — не число, пропущено",
    "stands.bad_hosts": "у подключения {name} в {path}: {problem}, пропущено",
    "stands.none_found": (
        "PG_EXPLORER_MCP_STANDS задана, но в {files} не нашлось ни одного стенда; работаю по переменным PG*; "
        "стенды из DBeaver, DataGrip или файла pg_service.conf переносит install.py import"
    ),
    "stands.more_warnings": "... и ещё проблем в реестре стендов: {count}",
    "stands.readable_by_others": "в {path} есть пароль, а читать файл могут другие пользователи: chmod 600 {path}",
    "stands.password_in_registry": (
        "в {path} пароль лежит открытым текстом: перенесите его в хранилище паролей командой {command} и уберите строку"
    ),
    "stands.reload_kept": (
        "реестр стендов изменился ({files}), но прочитать из него стенды не удалось: остаются стенды, прочитанные "
        "раньше"
    ),
}
