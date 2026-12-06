"""The one mechanism behind the registry, the glossary and the saved queries: watched.py.

The three used to carry a copy each of the same stamps and the same patient reading; the readers' own
tests (test_stands, test_glossary, test_queries) go through their files, these go through the mechanism.
"""

from __future__ import annotations

from pathlib import Path

from pg_explorer_mcp.watched import WatchedFiles, stamp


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
