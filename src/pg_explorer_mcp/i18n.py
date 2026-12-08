"""English and Russian texts for everything the model and the user read.

The server picks a language once at start-up and every message goes through
t(), or plural() for counted things. JSON-RPC protocol errors and the log stay
in English: clients act on error codes, and logs are for whoever runs the server.
"""

from __future__ import annotations

import locale
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar

from . import texts

LANGUAGES = ("en", "ru")
DEFAULT_LANGUAGE = "en"
# The order Python's gettext reads them in; the first one that is set decides.
LOCALE_VARIABLES = ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")
# CLDR plural categories for whole numbers: "1 row, 2 rows" and "1 строка, 2 строки, 5 строк".
PLURAL_FORMS = {"en": ("one", "other"), "ru": ("one", "few", "many")}

_language: ContextVar[str] = ContextVar("pg_mcp_language", default=DEFAULT_LANGUAGE)


def language_from_env(env: Mapping[str, str], system_locale: str | None = None) -> tuple[str, str | None]:
    """The language to speak, and the PG_EXPLORER_MCP_LANG value it had to ignore, if any.

    PG_EXPLORER_MCP_LANG decides when it is set. Otherwise the locale variables do and,
    when none is set (as on Windows), the locale the system reports.
    """
    explicit = env.get("PG_EXPLORER_MCP_LANG", "").strip()
    if explicit:
        code = re.split(r"[-_.@]", explicit.lower(), maxsplit=1)[0]
        return (code, None) if code in LANGUAGES else (DEFAULT_LANGUAGE, explicit)
    name = next((env[name] for name in LOCALE_VARIABLES if env.get(name, "").strip()), system_locale)
    return ("ru" if name and name.strip().lower().startswith("ru") else DEFAULT_LANGUAGE), None


def system_locale() -> str | None:
    """The locale the system gives this process: "ru_RU" on Linux and macOS, "Russian_Russia" on Windows."""
    try:
        return locale.getlocale()[0]
    except ValueError:  # macOS may report LC_CTYPE=UTF-8, which the locale module cannot parse
        return None


def use(language: str) -> None:
    """Speak this language from now on, in the current context."""
    _check(language)
    _language.set(language)


@contextmanager
def speaking(language: str) -> Iterator[None]:
    """Speak this language inside the block, then return to the previous one."""
    _check(language)
    token = _language.set(language)
    try:
        yield
    finally:
        _language.reset(token)


def current() -> str:
    """The language the server speaks in this context."""
    return _language.get()


def localized(texts: Mapping[str, str]) -> str:
    """The text in the language the server speaks, or in the other one when it is missing; "" when there is none.

    A glossary entry and a saved query hold a text per language; which one the model reads is decided here.
    """
    spoken = current()
    for language in (spoken, *(language for language in LANGUAGES if language != spoken)):
        if texts.get(language):
            return texts[language]
    return ""


def t(key: str, **params: object) -> str:
    """The text for key in the current language, with its {placeholders} filled in."""
    return CATALOG[_language.get()][key].format(**params)


def plural(key: str, count: int, **params: object) -> str:
    """t() for a counted thing: picks key.one, key.few, key.many or key.other by count; {count} is filled in."""
    return t(f"{key}.{_plural_form(_language.get(), count)}", count=count, **params)


def number(value: float) -> str:
    """A number with at most one decimal, written the local way: 1.2 in English, 1,2 in Russian."""
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return text.replace(".", t("number.decimal"))


def _check(language: str) -> None:
    if language not in LANGUAGES:
        raise ValueError(f"unsupported language {language!r}; expected one of {', '.join(LANGUAGES)}")


def _plural_form(language: str, count: int) -> str:
    if language == "ru":
        if count % 10 == 1 and count % 100 != 11:
            return "one"  # 1, 21, 101
        if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
            return "few"  # 2-4, 22-24, but not 12-14
        return "many"  # 0, 5-20, 25-30, 111
    return "one" if count == 1 else "other"


# The texts live in one file per domain (texts/); these three names stay what every module imports.
EN: dict[str, str] = texts.EN
RU: dict[str, str] = texts.RU
CATALOG: dict[str, dict[str, str]] = {"en": EN, "ru": RU}
