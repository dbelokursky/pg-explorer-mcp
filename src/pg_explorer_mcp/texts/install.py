"""Texts of the installer: clients, registration, its help.

Keys clients, install — the first word of each key.
"""

from __future__ import annotations

EN: dict[str, str] = {
    # install.py import
    "install.help.import": (
        "bring stand connections from DBeaver, DataGrip or a pg_service.conf file into pg-explorer-mcp"
    ),
    "install.help.source": (
        "where the connections come from: dbeaver, datagrip (and the other JetBrains IDEs) or pg-service"
    ),
    "install.help.file": "the pg_service.conf file to read (for pg-service)",
    "install.help.workspace": "DBeaver's folder with data-sources.json (default: the usual place for this OS)",
    "install.help.project": (
        "for datagrip: a JetBrains project to read as well (always read: the global data sources of the IDEs "
        "and DataGrip's projects in ~/DataGripProjects)"
    ),
    "install.help.write": (
        "write the registry, keep the passwords in the password store and register pg-stands; without it, only show"
    ),
    "install.help.password": (
        "put a password into the password store: for this database, or with --stand and --schema for a stand's login"
    ),
    "install.help.host": "the database host; PGHOST of the shell when left out",
    "install.help.port": "the port; PGPORT of the shell when left out",
    "install.help.database": (
        "the database; PGDATABASE of the shell when left out; with --stand, the database of the schema when "
        "its name repeats"
    ),
    "install.help.user": "the role; PGUSER of the shell when left out",
    "install.help.stand": "a stand of the registry: the password is for the login of its --schema there",
    "install.help.schema": "the schema of the stand whose login the password is for",
    "install.help.move": (
        "take the password from the password file instead of typing it, and remove the lines of this login there"
    ),
    "install.password_prompt": "Password for {login}: ",
    "install.password_again": "Once more, to be sure: ",
    "install.password_differ": "the two entries differ: nothing was written",
    "install.password_empty": "the password is empty: nothing was written",
    "install.password_saved": "the password of {login} is in the password store ({store})",
    "install.password_needs_terminal": (
        "this command asks for the password: run it in a terminal, not through the agent"
    ),
    "install.password_login": (
        "name the login with --host, --port, --database and --user, or with --stand and --schema; "
        "or set PGHOST in the shell"
    ),
    "install.locked": (
        "another command of pg-explorer-mcp is writing these files and did not finish in {seconds} seconds. "
        "Nothing was written: try again when it has."
    ),
    "install.no_store": (
        "this system has no password store the server can use: the password can only come from PGPASSWORD"
    ),
    "install.nothing_to_move": "the password file has no line for {login}: nothing to move",
    "install.pgpass_open": (
        "the password file {path} is there, but libpq ignores a file that group or others can read: "
        "chmod 600 {path}, then run the move again"
    ),
    "install.secret_tool_missing": (
        "To keep passwords in the keyring of the desktop, install the secret-tool utility: "
        "`sudo apt install libsecret-tools` (Debian, Ubuntu), `sudo dnf install libsecret` (Fedora, RHEL)."
    ),
    "install.password_moved": (
        "{count} line(s) of the password file moved into the password store; the old file is kept as {backup}"
    ),
    "install.help.prune": "with --write: replace the registry instead of adding to it",
    "install.help.stand_pattern": (
        "regular expression that finds the stand in a folder, connection name or host (default: {pattern}); "
        "a connection it matches nowhere takes its own name as the stand"
    ),
    # install.py
    "install.description": "Register the pg-explorer-mcp server in the agent's settings and check it.",
    "install.help.client": "the agent or editor to register the server with (default: gigacode)",
    "install.help.print": "print the entry and where it goes instead of registering it",
    "clients.where_file": "for {client}, add this to {path}:",
    "clients.where_paste": (
        "{client} keeps its servers in the IDE: Settings | Tools | AI Assistant | Model Context Protocol (MCP) | "
        "Add, then paste this into the JSON configuration field:"
    ),
    "clients.offer": "Also found {clients}. Register {name} there too? [y/N] ",
    "clients.offer_hint": "To register {name} there later: {command}",
    "install.help.check": "only start the server and call status; change nothing",
    "install.help.profile": "tools for this group: schema, explore (default) or analyst (adds run_select)",
    "install.help.lang": "language of the server and of this script: en or ru (default: from the system locale)",
    "install.help.name": "register a further database as pg-NAME next to pg (lowercase letters, digits, hyphens)",
    "install.bad_name": "{name!r} cannot be a server name: use lowercase letters, digits and hyphens, at most 30",
    "install.old_python": "pg-explorer-mcp needs Python {need} or newer, this is {have}",
    "install.backup": "backup of the old settings: {path}",
    "install.not_json": "{path} is not plain JSON (comments?). Merge this into it by hand:\n{snippet}",
    "install.registered": "registered MCP server {name!r} in {path}",
    "install.did_not_run": "the server did not run: {error}",
    "install.no_answer": "the server did not answer as expected:",
    "install.protocol": "protocol {version}",
    "install.next": "next: {client} extensions link {path}",
    "install.old_extension": (
        "{path} still holds the extension linked as pg-mcp before 0.8.0: if that command says it is installed"
        " already, delete the folder and run the command again"
    ),
    "install.restart": "then restart the agent so it starts the server with the new settings",
}

RU: dict[str, str] = {
    "install.help.import": (
        "перенести подключения к стендам из DBeaver, DataGrip или файла pg_service.conf в pg-explorer-mcp"
    ),
    "install.help.source": "откуда брать подключения: dbeaver, datagrip (и другие IDE JetBrains) или pg-service",
    "install.help.file": "файл pg_service.conf, который читать (для pg-service)",
    "install.help.workspace": "папка DBeaver с data-sources.json (по умолчанию — обычное место для этой ОС)",
    "install.help.project": (
        "для datagrip: ещё и этот проект JetBrains (читаются всегда: глобальные источники данных IDE "
        "и проекты DataGrip в ~/DataGripProjects)"
    ),
    "install.help.write": (
        "записать реестр, положить пароли в хранилище паролей и зарегистрировать pg-stands; без него — только показать"
    ),
    "install.help.password": (
        "положить пароль в хранилище паролей: для этой базы или, с --stand и --schema, для входа схемы стенда"
    ),
    "install.help.host": "хост базы; без него — PGHOST из оболочки",
    "install.help.port": "порт; без него — PGPORT из оболочки",
    "install.help.database": "база; без неё — PGDATABASE из оболочки; с --stand — база схемы, если её имя повторяется",
    "install.help.user": "роль; без неё — PGUSER из оболочки",
    "install.help.stand": "стенд из реестра: пароль для входа его схемы (--schema) на этом стенде",
    "install.help.schema": "схема стенда, для входа которой предназначен пароль",
    "install.help.move": ("взять пароль из файла паролей вместо ввода и убрать строки этого подключения оттуда"),
    "install.password_prompt": "Пароль для {login}: ",
    "install.password_again": "Ещё раз, для проверки: ",
    "install.password_differ": "введённые пароли не совпадают: ничего не записано",
    "install.password_empty": "пароль пуст: ничего не записано",
    "install.password_saved": "пароль для {login} лежит в хранилище паролей ({store})",
    "install.password_needs_terminal": "команда спрашивает пароль: запустите её в терминале, а не через агента",
    "install.password_login": (
        "назовите подключение: --host, --port, --database и --user либо --stand и --schema; "
        "или задайте PGHOST в оболочке"
    ),
    "install.locked": (
        "другая команда pg-explorer-mcp записывает эти файлы и не закончила за {seconds} с. "
        "Ничего не записано: повторите, когда она закончит."
    ),
    "install.no_store": (
        "на этой системе нет хранилища паролей, которое сервер умеет использовать: "
        "пароль может прийти только из PGPASSWORD"
    ),
    "install.nothing_to_move": "в файле паролей нет строки для {login}: переносить нечего",
    "install.pgpass_open": (
        "файл паролей {path} существует, но libpq игнорирует файл, который могут читать группа или "
        "остальные: chmod 600 {path} — и повторите перенос"
    ),
    "install.secret_tool_missing": (
        "Чтобы держать пароли в связке ключей рабочего стола, поставьте утилиту secret-tool: "
        "`sudo apt install libsecret-tools` (Debian, Ubuntu), `sudo dnf install libsecret` (Fedora, RHEL)."
    ),
    "install.password_moved": (
        "строк файла паролей перенесено в хранилище паролей: {count}; прежний файл сохранён как {backup}"
    ),
    "install.help.prune": "вместе с --write: заменить реестр, а не дополнять",
    "install.help.stand_pattern": (
        "регулярное выражение, которое находит стенд в папке, имени подключения или хосте (по умолчанию: {pattern}); "
        "подключение, где оно ничего не нашло, получает стендом своё имя"
    ),
    "install.description": "Регистрирует сервер pg-explorer-mcp в настройках агента и проверяет его.",
    "install.help.client": "агент или редактор, где зарегистрировать сервер (по умолчанию: gigacode)",
    "install.help.print": "напечатать запись и куда её положить, ничего не регистрируя",
    "clients.where_file": "для {client} добавьте это в {path}:",
    "clients.where_paste": (
        "{client} хранит серверы в настройках IDE: Settings | Tools | AI Assistant | Model Context Protocol (MCP) | "
        "Add, затем вставьте это в поле JSON configuration:"
    ),
    "clients.offer": "Найдены ещё {clients}. Зарегистрировать {name} и там? [y/N] ",
    "clients.offer_hint": "Чтобы зарегистрировать {name} там позже: {command}",
    "install.help.check": "только запустить сервер и вызвать status, ничего не меняя",
    "install.help.profile": "инструменты для группы: schema, explore (по умолчанию) или analyst (добавляет run_select)",
    "install.help.lang": "язык сервера и этого скрипта: en или ru (по умолчанию — по локали системы)",
    "install.help.name": (
        "зарегистрировать ещё одну базу как pg-ИМЯ рядом с pg (строчные латинские буквы, цифры, дефисы)"
    ),
    "install.bad_name": (
        "{name!r} не годится в имя сервера: нужны строчные латинские буквы, цифры и дефисы, до 30 знаков"
    ),
    "install.old_python": "pg-explorer-mcp нужен Python {need} или новее, а здесь {have}",
    "install.backup": "копия прежних настроек: {path}",
    "install.not_json": "{path} — не чистый JSON (комментарии?). Добавьте это в него вручную:\n{snippet}",
    "install.registered": "MCP-сервер {name!r} зарегистрирован в {path}",
    "install.did_not_run": "сервер не запустился: {error}",
    "install.no_answer": "сервер ответил не так, как ожидалось:",
    "install.protocol": "протокол {version}",
    "install.next": "дальше: {client} extensions link {path}",
    "install.old_extension": (
        "в {path} осталась запись расширения, подключённого как pg-mcp до 0.8.0: если команда ответит, что"
        " расширение уже установлено, удалите эту папку и выполните команду снова"
    ),
    "install.restart": "затем перезапустите агента, чтобы он запустил сервер с новыми настройками",
}
