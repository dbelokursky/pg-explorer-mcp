"""All texts, merged from one file per domain; i18n.py deals them out.

A domain is the first word of a key: "health.scope" lives in health.py, "install.help" in install.py.
A new text goes to the file of its domain, in both EN and RU; tests/test_i18n.py holds the two equal.
"""

from __future__ import annotations

from . import arguments, common, compare, db, exports, glossary, health, imports, install, passwords, sql, stands, tools

EN: dict[str, str] = {}
RU: dict[str, str] = {}

for _domain in (
    arguments,
    common,
    compare,
    db,
    exports,
    glossary,
    health,
    imports,
    install,
    passwords,
    sql,
    stands,
    tools,
):
    EN.update(_domain.EN)
    RU.update(_domain.RU)
