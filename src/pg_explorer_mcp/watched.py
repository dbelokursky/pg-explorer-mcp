"""Files of the user's folder in the pg_service.conf format, read again when they change on disk.

The stands registry (ADR 0006), the glossary (ADR 0010) and the saved queries (ADR 0011) are read the
same way: a list of paths, remembered by the mtime and size of what was read, so that a change is noticed
without reading; and read with the same patience: a missing file is the usual case, an unreadable one is a
warning in the words of its reader. What the sections mean stays with the reader.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from .i18n import t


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
