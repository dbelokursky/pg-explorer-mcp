"""Two READMEs, English and Russian, each kept whole by hand: this keeps their shape the same."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import release

ENGLISH = release.ROOT / "README.md"
RUSSIAN = release.ROOT / "README.ru.md"


def numbered(path: Path, pattern: str) -> int:
    return len(re.findall(pattern, path.read_text(encoding="utf-8"), flags=re.MULTILINE))


@pytest.mark.parametrize(
    ("pattern", "what"),
    [
        (r"^- \[[^\]]+\]\(#[^)]+\)$", "sections of the table of contents"),
        (r"^## .+$", "sections"),
        (r"^### .+$", "subsections"),
    ],
)
def test_both_readmes_have_as_many(pattern: str, what: str) -> None:
    """The Russian contents went without its diagnostics entry for a release: nothing compared the two."""
    assert numbered(ENGLISH, pattern) == numbered(RUSSIAN, pattern), what


def sections(path: Path) -> list[str]:
    return re.findall(r"^## (.+)$", path.read_text(encoding="utf-8"), flags=re.MULTILINE)


def listed(path: Path) -> list[str]:
    return re.findall(r"^- \[([^\]]+)\]\(#[^)]+\)$", path.read_text(encoding="utf-8"), flags=re.MULTILINE)


@pytest.mark.parametrize(
    ("path", "unlisted"), [(ENGLISH, {"Contents", "License"}), (RUSSIAN, {"Содержание", "Лицензия"})]
)
def test_every_section_is_in_the_contents(path: Path, unlisted: set[str]) -> None:
    """Glossary and Saved queries went without a contents entry: the counts agreed, the lists did not."""
    missing = [name for name in sections(path) if name not in unlisted and name not in listed(path)]
    assert missing == [], missing
