"""Texts of the connection: failures, pools, settings.

Keys db — the first word of each key.
"""

from __future__ import annotations

EN: dict[str, str] = {
    # Connection settings and failures.
    "db.not_configured": "not configured: {error}",
    "db.settings_invalid": (
        "Connection settings are invalid: {error}. Fix the env block of the pg server entry in the agent settings."
    ),
    "db.no_os_user": (
        "PGUSER is not set and the OS user name is not available either: {error}. Set PGUSER to the role to log in as."
    ),
    "db.bad_sslmode": "PGSSLMODE={value!r} is not one of {choices}",
    "db.not_a_number": "{name}={value!r} is not a number",
    "db.port_range": "{name}={value!r} is not a port number from 1 to 65535",
    "db.ports_mismatch": (
        "PGPORT={value!r} lists {ports} ports for {hosts} hosts: give one port for all of them, or one for each"
    ),
    "db.every_host_failed": "None of the hosts let the login in. {failures}",
    "db.every_attempt_failed": "None of the ways of connecting to {where} let the login in. {failures}",
    "db.lost": "Lost the connection to {target}: {error}",
    "db.busy": "{target} is still running a statement of an earlier call that ran out of time; ask again.",
    "db.session_setup": "Connected, but could not set up a read-only session: {error}",
    "db.password_unset": "the server asks for a password and none is set",
    "db.password": (
        "Login as {user!r} failed: {detail}. Set the password with `{command}` in a terminal. "
        "Never paste it into the chat."
    ),
    "db.refused": (
        "Nothing accepts connections at {where}. Check PGHOST and PGPORT, and that the database is reachable "
        "from this machine (VPN?)."
    ),
    "db.unresolved": "Host {host!r} cannot be resolved. Check PGHOST.",
    "db.unencodable_setting": (
        "{name} holds a broken character that no encoding can send to the server (a lone surrogate). Check how "
        "that variable is set: a file saved in another encoding, a terminal with another code page."
    ),
    "db.unencodable_statement": (
        "PostgreSQL cannot receive the request: a name or a value in it is a broken character that no encoding "
        "can send (a lone surrogate). Check how it is written."
    ),
    "db.timeout": "Connecting to {where} timed out. The host may be behind a firewall or a VPN.",
    "db.unreachable": "{where} is unreachable from this machine: {error}. Connect the VPN and check PGHOST.",
    "db.dropped": (
        "{where} accepted the connection, then closed it during the login of {user!r} without saying why. "
        "Usually a wrong password or pg_hba.conf: set the password again with `{command}`, then ask the DBA."
    ),
    "db.no_database": "Database {database!r} does not exist at {where}. Check PGDATABASE.",
    "db.login_refused": (
        "The server refused the login for {user!r}: {detail}. Check the role and pg_hba.conf with the DBA."
    ),
    "db.tls": "TLS with {where} failed: {detail}. Check PGSSLMODE and PGSSLROOTCERT.",
    "db.cannot_connect": "Cannot connect to {target}: {detail}",
    "db.server_error": "{message} (SQLSTATE {code})",
    "db.server_hint": "{text}. Hint: {hint}",
}

RU: dict[str, str] = {
    "db.not_configured": "не настроено: {error}",
    "db.settings_invalid": (
        "Неверные настройки подключения: {error}. Исправьте блок env у сервера pg в настройках агента."
    ),
    "db.no_os_user": (
        "PGUSER не задан, а имя пользователя ОС узнать не удалось: {error}. Задайте PGUSER — роль для подключения."
    ),
    "db.bad_sslmode": "PGSSLMODE={value!r} — не один из вариантов: {choices}",
    "db.not_a_number": "{name}={value!r} — не число",
    "db.port_range": "{name}={value!r} — не номер порта от 1 до 65535",
    "db.ports_mismatch": (
        "PGPORT={value!r}: портов {ports}, а хостов {hosts}; укажите один порт для всех или по одному на хост"
    ),
    "db.every_host_failed": "Ни один из хостов не пустил. {failures}",
    "db.every_attempt_failed": "Ни один из способов подключения к {where} не пустил. {failures}",
    "db.lost": "Соединение с {target} потеряно: {error}",
    "db.busy": "{target} ещё выполняет запрос прошлого вызова, которому не хватило времени; спросите ещё раз.",
    "db.session_setup": "Подключение есть, но включить сессию только на чтение не удалось: {error}",
    "db.password_unset": "сервер просит пароль, а он не задан",
    "db.password": (
        "Вход под ролью {user!r} не удался: {detail}. Задайте пароль командой `{command}` в терминале. "
        "Никогда не вставляйте его в чат."
    ),
    "db.refused": (
        "По адресу {where} никто не принимает подключения. Проверьте PGHOST и PGPORT и доступна ли база "
        "с этой машины (нужен VPN?)."
    ),
    "db.unresolved": "Имя хоста {host!r} не находится в DNS. Проверьте PGHOST.",
    "db.unencodable_setting": (
        "В {name} есть повреждённый символ, который ни одна кодировка не отправит серверу (одиночный суррогат). "
        "Проверьте, откуда взята эта переменная: файл сохранён в другой кодировке, терминал с другой кодовой "
        "страницей."
    ),
    "db.unencodable_statement": (
        "PostgreSQL не получит запрос: в имени или значении есть повреждённый символ, который ни одна кодировка "
        "не отправит (одиночный суррогат). Проверьте, как он записан."
    ),
    "db.timeout": "Подключение к {where} не дождалось ответа. Возможно, хост закрыт файрволом или нужен VPN.",
    "db.unreachable": "{where} недоступен с этой машины: {error}. Подключите VPN и проверьте PGHOST.",
    "db.dropped": (
        "{where} принял подключение, но закрыл его при входе под ролью {user!r}, не объяснив причину. "
        "Обычно это неверный пароль или pg_hba.conf: задайте пароль заново командой `{command}`, потом спросите DBA."
    ),
    "db.no_database": "На {where} нет базы {database!r}. Проверьте PGDATABASE.",
    "db.login_refused": "Сервер не пустил роль {user!r}: {detail}. Проверьте роль и pg_hba.conf вместе с DBA.",
    "db.tls": "TLS-соединение с {where} не установилось: {detail}. Проверьте PGSSLMODE и PGSSLROOTCERT.",
    "db.cannot_connect": "Не удалось подключиться к {target}: {detail}",
    "db.server_error": "{message} (SQLSTATE {code})",
    "db.server_hint": "{text}. Подсказка: {hint}",
}
