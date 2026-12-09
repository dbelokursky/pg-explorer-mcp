"""Two READMEs, English and Russian, each kept whole by hand: this keeps their shape the same, and their sample
answers equal to what the server says."""

from __future__ import annotations

import json
import re
from pathlib import Path

import demo
import pytest
import release

from pg_explorer_mcp import i18n
from pg_explorer_mcp.i18n import t
from pg_explorer_mcp.sqlguard import SqlRejectedError, check_read_only

ENGLISH = release.ROOT / "README.md"
RUSSIAN = release.ROOT / "README.ru.md"
# The sentence that introduces the sample errors, and the language the README is in.
HINTS = {ENGLISH: ("An error is a hint as well", "en"), RUSSIAN: ("Ошибка — тоже подсказка", "ru")}
DELETE = "DELETE FROM shop.orders WHERE status = 'cancelled'"  # the query of the samples, the README's and the log's


def refusal() -> str:
    """What the server answers to the DELETE of the samples, in the language spoken now."""
    with pytest.raises(SqlRejectedError) as refused:
        check_read_only(DELETE)
    return str(refused.value)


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


def hint_lines(path: Path) -> list[str]:
    """The lines of the text block that follows the sentence about errors being hints."""
    after = path.read_text(encoding="utf-8").split(HINTS[path][0], 1)[1]
    return after.split("```text\n", 1)[1].split("```", 1)[0].strip("\n").splitlines()


@pytest.mark.parametrize("path", [ENGLISH, RUSSIAN])
def test_the_sample_errors_are_what_the_server_says(path: Path) -> None:
    """The DELETE sample showed the text of 0.7.0 two releases later: the samples are real answers, so each is
    compared with the text the server gives in the README's language."""
    no_column, delete, not_found = hint_lines(path)
    with i18n.speaking(HINTS[path][1]):
        assert delete == refusal()
        columns = "id, customer_id, status, created_at"
        assert no_column == t("error.no_column", name="total", relation="shop.orders", columns=columns)
        assert not_found == t("error.not_found", name="salaries", where=t("error.in_schema", schema="hr"))


@pytest.mark.parametrize("path", [ENGLISH, RUSSIAN])
def test_the_refused_line_of_the_query_log_sample_holds_the_real_refusal(path: Path) -> None:
    """The message the log keeps is the refusal itself; the sample in both READMEs is of an English server."""
    lines = re.findall(r"^\{.*\"refused\".*\}$", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["arguments"]["query"] == DELETE
    with i18n.speaking("en"):
        assert entry["message"] == refusal()


def test_the_demo_commands_are_the_ones_demo_py_prints() -> None:
    """The third command of the demo block registered the server in GigaCode CLI while the quick start names
    Qwen Code, and scripts/demo.py printed a line of the password file instead of the password command
    (ADR 0012): both READMEs carry the commands demo.py prints for the database and the role of the block."""
    printed = demo.next_steps("localhost", 5432, "pg_mcp_demo", "mcp_demo_agent")
    commands = [
        line.strip().replace(str(release.ROOT / "install.py"), "install.py")
        for line in printed
        if line.startswith("  ")
    ]
    assert commands == [
        "python3 install.py password --host localhost --database pg_mcp_demo --user mcp_demo_agent",
        "PGDATABASE=pg_mcp_demo PGUSER=mcp_demo_agent python3 install.py --client qwen --profile analyst",
    ]
    for path in (ENGLISH, RUSSIAN):
        block = path.read_text(encoding="utf-8").split("python3 scripts/demo.py ", 1)[1].split("```", 1)[0]
        lines = ["python3 scripts/demo.py " + block.splitlines()[0], *block.splitlines()[1:]]
        without_comments = [line.split("   #")[0].rstrip() for line in lines if line.strip()]
        assert without_comments == ["python3 scripts/demo.py", *commands]
