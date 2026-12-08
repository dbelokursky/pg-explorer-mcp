"""Files of the user's folder in the pg_service.conf format, read again when they change on disk.

The stands registry (ADR 0006), the glossary (ADR 0010) and the saved queries (ADR 0011) are read the
same way: a list of paths, remembered by the mtime and size of what was read, so that a change is noticed
without reading; and read with the same patience: a missing file is the usual case, an unreadable one is a
warning in the words of its reader. What the sections mean stays with the reader.

WatchedFiles is that watching and that reading. WatchedCatalog is a catalog over them: the glossary and
the saved queries are two of it, each naming its environment variable, its default file and the text of
its warning, and making an item of a section of its own. The registry reads over WatchedFiles by its own
rules: two files, patterns, the copies the export wrote, and a re-read that returns a new registry.
"""

from __future__ import annotations

import sys
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar, Generic, TypeVar

from .i18n import t

T = TypeVar("T")  # what a section of the catalog makes: a glossary entry, a saved query
_C = TypeVar("_C", bound="WatchedCatalog[Any]")  # the catalog one of the class methods reads


def stamp(path: Path) -> tuple[int, int] | None:
    """What the file is on disk now: its mtime and size, None when there is no such file."""
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_mtime_ns, found.st_size


def user_home(env: Mapping[str, str]) -> Path:
    """The user's home as the system sees it: APPDATA on Windows when it is set, Path.home() everywhere else."""
    return Path(env["APPDATA"]) if sys.platform == "win32" and env.get("APPDATA") else Path.home()


def folder_file(env: Mapping[str, str], name: str, *, folder: str = "pg-explorer-mcp") -> Path:
    """A file in the folder of pg-explorer-mcp: stands.conf, glossary.conf, queries.conf; or of another tool."""
    hidden = "" if sys.platform == "win32" else "."
    return user_home(env) / f"{hidden}{folder}" / name


def parse_service_file(text: str) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Sections of a pg_service.conf file and the lines that could not be read."""
    sections: dict[str, dict[str, str]] = {}
    problems: list[str] = []
    current: dict[str, str] | None = None
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1].strip(), {})
        elif "=" in line and current is not None:
            key, _, value = line.partition("=")
            current[key.strip().lower()] = value.strip()
        else:
            problems.append(t("stands.line", number=number))
    return sections, problems


class WatchedFiles:
    """The files of one setting: which were looked at, and what they were when they were read."""

    def __init__(self, paths: Sequence[Path]) -> None:
        self.paths = list(paths)
        self.state: dict[str, tuple[int, int] | None] = {str(path): stamp(path) for path in self.paths}

    def changed(self) -> bool:
        """Whether a file changed since the reading the state remembers: a tool refreshes then, not on every call."""
        return {str(path): stamp(path) for path in self.paths} != self.state

    def texts(self, warnings: list[str], unreadable: str) -> list[tuple[Path, str]]:
        """Every file there is, with its text, in the order they were named.

        A file that is not there is skipped: the usual case. One that cannot be read adds a warning of the
        reader's, the text of the i18n key, with the path and the error.
        """
        found: list[tuple[Path, str]] = []
        for path in self.paths:
            try:
                text = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                continue  # no such file is the usual case
            except (OSError, UnicodeDecodeError) as exc:
                warnings.append(t(unreadable, path=path, error=exc))
                continue
            found.append((path, text))
        return found


class WatchedCatalog(ABC, Generic[T]):
    """A catalog whose file is in the pg_service.conf format, read again when it changes on disk.

    A subclass is a dataclass with the fields warnings and watched, and one more for its items; it names
    its environment variable, its default file and the text about a file that cannot be read, and makes
    an item of a section, or None when the section is not its own. The reading is here: from_env finds
    the files (the variable's, else the caller's, else the default one), _read reads them into a new
    catalog, and refresh substitutes what was read once a file changed. An unreadable file is a warning,
    never a failure.
    """

    VARIABLE: ClassVar[str]  # the environment variable naming the file; its file beats the files a caller passes
    FILE: ClassVar[str]  # the file in the folder of pg-explorer-mcp, when nothing else names one
    UNREADABLE: ClassVar[str]  # the i18n key of the warning about a file that cannot be read

    warnings: list[str]
    watched: WatchedFiles

    # A subclass is a dataclass whose __init__ takes watched= among its fields: that is how a reading starts.
    # Declared here for the class methods that build a catalog; the base itself is never built.
    def __init__(self, *, watched: WatchedFiles) -> None: ...

    @property
    def paths(self) -> list[Path]:
        """Every file looked at, present or not."""
        return self.watched.paths

    @classmethod
    def from_env(cls: type[_C], env: Mapping[str, str], files: list[Path] | None = None) -> _C:
        """The catalog the environment names; an unreadable file is a warning, never a failure."""
        variable = cls.VARIABLE
        paths = (
            [Path(env[variable]).expanduser()]
            if env.get(variable)
            else files
            if files is not None
            else [folder_file(env, cls.FILE)]
        )
        return cls._read(paths)

    @classmethod
    def _read(cls: type[_C], paths: list[Path]) -> _C:
        """The catalog as its files read now, in the order they were named."""
        catalog = cls(watched=WatchedFiles(paths))
        for _path, text in catalog.watched.texts(catalog.warnings, cls.UNREADABLE):
            sections, problems = parse_service_file(text)
            catalog.warnings.extend(problems)
            for name, options in sections.items():
                item = catalog.read_section(name, options)
                if item is not None:
                    catalog.items().append(item)
        return catalog

    def refresh(self) -> bool:
        """Re-read the files when one changed on disk; True when what they hold is new."""
        if not self.watched.changed():
            return False
        fresh = type(self)._read(self.paths)
        self.warnings, self.watched = fresh.warnings, fresh.watched
        self.items()[:] = fresh.items()
        return True

    @abstractmethod
    def items(self) -> list[T]:
        """The items the catalog holds: the list a reading fills and a refresh substitutes."""

    @abstractmethod
    def read_section(self, name: str, options: Mapping[str, str]) -> T | None:
        """The item a section describes, or None when the section is not the catalog's own."""
