"""The one mechanism behind the registry, the glossary and the saved queries: watched.py.

The three used to carry a copy each of the same stamps and the same patient reading; the readers' own
tests (test_stands, test_glossary, test_queries) go through their files, these go through the mechanism:
the format, the watching, and WatchedCatalog, through the glossary.
"""

from __future__ import annotations

from pathlib import Path

from pg_explorer_mcp.glossary import Glossary
from pg_explorer_mcp.watched import WatchedFiles, parse_service_file, stamp


def test_a_file_that_did_not_change_is_not_read_again(tmp_path: Path) -> None:
    path, missing = tmp_path / "file.conf", tmp_path / "none.conf"
    watched = WatchedFiles([path, missing])
    assert watched.state == {str(path): None, str(missing): None}  # not there is a state too: the usual case
    assert not watched.changed()
    path.write_text("[a]\n", encoding="utf-8")
    assert watched.changed()  # a file that appeared is a change
    watched = WatchedFiles([path])
    assert not watched.changed()
    path.write_text("[a]\nhost=db\n", encoding="utf-8")
    assert watched.changed()  # and so is one that grew
    assert stamp(tmp_path / "none.conf") is None


def test_texts_skip_what_is_missing_and_warn_about_what_cannot_be_read(tmp_path: Path) -> None:
    present, broken, missing = tmp_path / "present.conf", tmp_path / "broken.conf", tmp_path / "none.conf"
    present.write_text("[a]\n", encoding="utf-8")
    broken.write_bytes(b"\xff\xfe\x00")  # not UTF-8, whatever the platform makes of it
    warnings: list[str] = []
    found = WatchedFiles([present, broken, missing]).texts(warnings, "glossary.unreadable")
    assert found == [(present, "[a]\n")]
    assert [str(broken) in warning for warning in warnings] == [True]  # in the reader's words, with the path


def test_sections_keys_and_values_of_a_service_file() -> None:
    text = "# psql services\n[dev1.orders.billing]\n Host = db \nOPTIONS=-c search_path=x\n\n[reports]\nport=1\n"
    assert parse_service_file(text) == (
        {"dev1.orders.billing": {"host": "db", "options": "-c search_path=x"}, "reports": {"port": "1"}},
        [],
    )


def test_lines_it_cannot_read_are_reported_by_number() -> None:
    found, problems = parse_service_file("host=orphan\n[dev1.orders.billing]\nhost=db\njust words\n")
    assert found == {"dev1.orders.billing": {"host": "db"}}
    assert problems == ["line 1 is neither [section] nor key=value", "line 4 is neither [section] nor key=value"]


class TestWatchedCatalog:
    """The reading the glossary and the saved queries share, through the glossary."""

    def test_the_variable_beats_the_files_a_caller_names(self, tmp_path: Path) -> None:
        named, given = tmp_path / "named.conf", tmp_path / "given.conf"
        named.write_text("[term one]\nen = One\n", encoding="utf-8")
        given.write_text("[term two]\nen = Two\n", encoding="utf-8")
        found = Glossary.from_env({"PG_EXPLORER_MCP_GLOSSARY_FILE": str(named)}, [given])
        assert found.paths == [named]
        assert [entry.name for entry in found.entries] == ["one"]

    def test_without_the_variable_the_files_a_caller_names_are_read(self, tmp_path: Path) -> None:
        given, missing = tmp_path / "given.conf", tmp_path / "missing.conf"
        given.write_text("[term two]\nen = Two\n", encoding="utf-8")
        found = Glossary.from_env({}, [given, missing])
        assert found.paths == [given, missing]  # every file looked at, present or not
        assert [entry.name for entry in found.entries] == ["two"]
        assert found.warnings == []

    def test_refresh_substitutes_what_was_read_once_a_file_changed(self, tmp_path: Path) -> None:
        path = tmp_path / "glossary.conf"
        path.write_text("[term one]\nen = One\n", encoding="utf-8")
        found = Glossary.from_env({}, [path])
        assert found.refresh() is False  # nothing changed since it was read
        path.write_text("[term two]\nru = Два\n", encoding="utf-8")  # another size, as Windows timestamps can tie
        assert found.refresh() is True
        assert [(entry.name, dict(entry.texts)) for entry in found.entries] == [("two", {"ru": "Два"})]
        path.unlink()
        path.mkdir()  # a folder where the file was cannot be read
        assert found.refresh() is True
        assert (found.entries, len(found.warnings)) == ([], 1)
        assert "cannot be read" in found.warnings[0]
