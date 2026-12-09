"""Texts of the import from other tools and its help.

Keys import — the first word of each key.
"""

from __future__ import annotations

EN: dict[str, str] = {
    "import.unreadable": "cannot read {path}: {error}",
    "import.bad_pattern": "the stand pattern {pattern!r} is not a regular expression: {error}",
    "import.duplicate": "the same stand, database and user as {other!r}: [{name}] is already taken",
    "import.no_host": "no host",
    "import.no_database": "no database",
    "import.no_user": "no user: pg-explorer-mcp reads a schema with the login of the same name",
    "import.no_stand": "no stand: the pattern matched nothing, and the name has no Latin letters to be one",
    "import.bad_name": "{part!r} cannot be a part of a section name (letters, digits, _ $ - only)",
    "import.ssh_tunnel": "through an SSH tunnel via {server}: pg-explorer-mcp opens no tunnels",
    "import.ssh_tunnel_unnamed": "through an SSH tunnel: pg-explorer-mcp opens no tunnels",
    "import.in_registry": "in the registry already: it reads this section from {path}",
    "import.client_certificate": "TLS with a client certificate or key, which the registry does not carry",
    "import.reading": "reading {source}",
    "import.preview_header": "{count} connections go into {registry}:",
    "import.preview_named": "stand from the connection name",
    "import.preview_no_password": "no saved password: put it in with `{command}`",
    "import.preview_passwords": "{count} passwords go into the password store ({where})",
    "import.passwords_stored": "{count} passwords are in the password store ({store})",
    "import.no_store": (
        "this system has no password store the server can use, so the passwords of the import would go "
        "nowhere: nothing was written"
    ),
    "import.passwords_not_stored": (
        "the passwords did not go into the password store ({error}), and the registry is as it was: nothing was written"
    ),
    "import.preview_skipped": "left out: {count}",
    "import.nothing": "nothing to import",
    "import.dry_run": (
        "This was a preview, nothing was written. Add --write to write the files and register pg-stands."
    ),
    "import.cannot_write": "cannot write {path}: {error}. Nothing was changed.",
    "import.cannot_place": "cannot replace {path}: {error}. It is left as it was.",
    "import.written": "written {path}",
    "import.written_backup": "written {path}; the old file is kept as {backup}",
    "import.no_dbeaver": (
        "DBeaver's connections were not found on this machine; pass --workspace with the folder that holds "
        "data-sources.json"
    ),
    "import.need_file": "pg-service needs the file to read: install.py import pg-service ~/.pg_service.conf",
    "import.no_datagrip": (
        "no data sources of DataGrip or another JetBrains IDE were found on this machine; pass --project with "
        "the folder of the project that has them"
    ),
    "import.found_dbeaver": "DBeaver connections found in {path}.",
    "import.found_datagrip": "Data sources of DataGrip or another JetBrains IDE found in {paths}.",
    "import.offer": "{where} Show what an import would bring into pg-explorer-mcp? [y/N] ",
    "import.offer_hint": "To import them, run:",
    "import.found": "{where} To see what an import would bring into pg-explorer-mcp: {command}",
}

RU: dict[str, str] = {
    "import.unreadable": "не удалось прочитать {path}: {error}",
    "import.bad_pattern": "шаблон стенда {pattern!r} — не регулярное выражение: {error}",
    "import.duplicate": "тот же стенд, база и пользователь, что у {other!r}: [{name}] уже занята",
    "import.no_host": "нет хоста",
    "import.no_database": "нет базы",
    "import.no_user": "нет пользователя: pg-explorer-mcp читает схему под одноимённой учёткой",
    "import.no_stand": "нет стенда: шаблон ничего не нашёл, а в имени нет латинских букв, чтобы стать им",
    "import.bad_name": "{part!r} не годится в имя секции (только буквы, цифры, _ $ -)",
    "import.ssh_tunnel": "через SSH-туннель на {server}: pg-explorer-mcp туннелей не поднимает",
    "import.ssh_tunnel_unnamed": "через SSH-туннель: pg-explorer-mcp туннелей не поднимает",
    "import.in_registry": "уже в реестре: секция читается из {path}",
    "import.client_certificate": "TLS с клиентским сертификатом или ключом: реестр их не переносит",
    "import.reading": "читаю {source}",
    "import.preview_header": "в {registry} попадут подключения: {count}",
    "import.preview_named": "стенд из имени подключения",
    "import.preview_no_password": "пароль не сохранён: положите его командой `{command}`",
    "import.preview_passwords": "в хранилище паролей ({where}) попадут пароли: {count}",
    "import.passwords_stored": "паролей в хранилище паролей ({store}): {count}",
    "import.no_store": (
        "на этой системе нет хранилища паролей, которое сервер умеет использовать: пароли импорта было бы "
        "некуда положить, ничего не записано"
    ),
    "import.passwords_not_stored": (
        "пароли не попали в хранилище паролей ({error}), реестр остался прежним: ничего не записано"
    ),
    "import.preview_skipped": "пропущено: {count}",
    "import.nothing": "импортировать нечего",
    "import.dry_run": (
        "Это был предпросмотр, ничего не записано. Добавьте --write, чтобы записать файлы и зарегистрировать pg-stands."
    ),
    "import.cannot_write": "не удалось записать {path}: {error}. Ничего не изменено.",
    "import.cannot_place": "не удалось заменить {path}: {error}. Файл остался прежним.",
    "import.written": "записан {path}",
    "import.written_backup": "записан {path}; прежний файл сохранён как {backup}",
    "import.no_dbeaver": (
        "подключения DBeaver на этой машине не найдены; передайте --workspace с папкой, где лежит data-sources.json"
    ),
    "import.need_file": "pg-service нужен файл: install.py import pg-service ~/.pg_service.conf",
    "import.no_datagrip": (
        "источники данных DataGrip и других IDE JetBrains на этой машине не найдены; передайте --project с папкой "
        "проекта, где они есть"
    ),
    "import.found_dbeaver": "Найдены подключения DBeaver в {path}.",
    "import.found_datagrip": "Найдены источники данных DataGrip и других IDE JetBrains в {paths}.",
    "import.offer": "{where} Показать, что импорт перенесёт в pg-explorer-mcp? [y/N] ",
    "import.offer_hint": "Чтобы перенести их, выполните:",
    "import.found": "{where} Посмотреть, что импорт перенесёт в pg-explorer-mcp: {command}",
}
