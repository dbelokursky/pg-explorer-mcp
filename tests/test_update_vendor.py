"""scripts/update_vendor.py: the vendored packages come from verified wheels, and the folder tells so."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import shutil
import zipfile
from pathlib import Path
from urllib.request import Request

import check_vendor
import pytest
import update_vendor

ROOT = Path(__file__).resolve().parents[1]


def wheel(name: str, version: str, files: dict[str, str], license_field: str = "MIT") -> tuple[bytes, str]:
    """A wheel as PyPI would ship a tiny package: RECORD with the hashes, METADATA with the license."""
    buffer = io.BytesIO()
    dist = f"{name}-{version}.dist-info"
    record = [
        f"{path},sha256={base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b'=').decode()},"
        f"{len(text.encode())}"
        for path, text in files.items()
    ]
    record.append(f"{dist}/RECORD,,")
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, text in files.items():
            archive.writestr(path, text)
        archive.writestr(
            f"{dist}/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\nLicense: {license_field}\n"
        )
        archive.writestr(f"{dist}/WHEEL", "Wheel-Version: 1.0\n")
        archive.writestr(f"{dist}/RECORD", "\n".join(record) + "\n")
    data = buffer.getvalue()
    return data, hashlib.sha256(data).hexdigest()


class PyPI:
    """What the two URLs of a release answer: its files and their bytes."""

    def __init__(self, name: str, version: str, data: bytes, digest: str, tagged: str = "py3-none-any") -> None:
        self.filename = f"{name}-{version}-{tagged}.whl"
        url = f"https://files.example/{self.filename}"
        self.urls = [
            {"packagetype": "bdist_wheel", "filename": self.filename, "digests": {"sha256": digest}, "url": url}
        ]
        self.info = {"name": name}
        self.data = data

    def __call__(self, url: str) -> bytes:
        if url.endswith("/json"):
            return json.dumps({"urls": self.urls, "info": self.info}).encode()
        return self.data


def test_a_wheel_is_verified_against_pypi_and_its_metadata_read() -> None:
    data, digest = wheel("demo", "1.0", {"demo/__init__.py": "x = 1\n"}, license_field="BSD-3-Clause")
    found = update_vendor.release("demo", "1.0", PyPI("demo", "1.0", data, digest))
    assert (found.filename, found.sha256, found.top, found.license) == (
        "demo-1.0-py3-none-any.whl",
        digest,
        ["demo", "demo-1.0.dist-info"],
        "BSD-3-Clause",
    )


def test_a_file_that_is_not_what_pypi_hashed_is_refused() -> None:
    data, _ = wheel("demo", "1.0", {"demo/__init__.py": "x = 1\n"})
    with pytest.raises(ValueError, match=r"SHA-256 .* is not PyPI's"):
        update_vendor.release("demo", "1.0", PyPI("demo", "1.0", data + b"x", "0" * 64))


def test_a_version_without_a_pure_wheel_is_refused() -> None:
    data, digest = wheel("demo", "1.0", {"demo/__init__.py": "x = 1\n"})
    compiled = PyPI("demo", "1.0", data, digest, tagged="cp39-cp39-macosx_11_0_arm64")
    with pytest.raises(ValueError, match=r"ships no pure-Python wheel: demo-1.0-cp39"):
        update_vendor.release("demo", "1.0", compiled)


def test_pins_replace_by_name_and_new_ones_follow() -> None:
    current = [("pg8000", "1.31.5"), ("python-dateutil", "2.9.0.post0")]
    assert update_vendor.with_pins(current, ["PG8000==1.31.6", "six==1.17.0"]) == [
        ("PG8000", "1.31.6"),
        ("python-dateutil", "2.9.0.post0"),
        ("six", "1.17.0"),
    ]
    with pytest.raises(ValueError, match="'six' is not name==version"):
        update_vendor.with_pins(current, ["six"])


def test_update_replaces_the_folder_the_manifest_and_the_readme(tmp_path_factory: pytest.TempPathFactory) -> None:
    vendor = tmp_path_factory.mktemp("vendor") / "_vendor"
    shutil.copytree(check_vendor.VENDOR, vendor, ignore=shutil.ignore_patterns("__pycache__"))
    # The manifest knows one package only: the others in the folder have left it, as a removed dependency would.
    (vendor / "requirements.txt").write_text("# the pins\ndemo==1.0\n", encoding="utf-8")
    data, digest = wheel("demo", "2.0", {"demo/__init__.py": "x = 2\n"})
    wheels, removed = update_vendor.update(vendor, ["demo==2.0"], PyPI("demo", "2.0", data, digest))
    assert [w.name for w in wheels] == ["demo"]
    assert "pg8000" in removed
    assert "six.py" in removed
    assert (vendor / "demo" / "__init__.py").read_text() == "x = 2\n"
    assert update_vendor.pins(vendor / "requirements.txt") == [("demo", "2.0")]
    readme = (vendor / "README.md").read_text(encoding="utf-8")
    assert "| demo | 2.0 | MIT | TODO: зачем |" in readme
    assert f"{digest}  demo-2.0-py3-none-any.whl" in readme
    assert "pg8000" not in readme.split("SHA-256")[1].split("```")[1]
    assert "| pg8000 |" not in readme
    assert check_vendor.problems(vendor) == []


class Answer:
    """What urlopen returns: bytes behind the context manager protocol fetch reads them through."""

    def __init__(self, data: bytes) -> None:
        self.data = data

    def __enter__(self) -> Answer:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self.data


class PyPIs:
    """urlopen for a PyPI that ships the given releases, by the package name of the JSON URL or by the wheel's name."""

    def __init__(self, *releases: PyPI) -> None:
        self.by_name = {update_vendor.canonical(release.info["name"]): release for release in releases}
        self.by_file = {release.filename: release for release in releases}
        self.asked: list[str] = []
        self.agents: list[str | None] = []

    def __call__(self, request: Request, timeout: int = 0) -> Answer:
        url = request.full_url
        self.asked.append(url)
        self.agents.append(request.get_header("User-agent"))
        self.timeout = timeout
        if url.endswith("/json"):
            release = self.by_name[update_vendor.canonical(url.split("/")[-3])]
        else:
            release = self.by_file[url.rsplit("/", 1)[-1]]
        return Answer(release(url))


def vendor_copy(tmp_path_factory: pytest.TempPathFactory, manifest: str) -> Path:
    """The vendored folder as it is, with the manifest replaced: what main() works on."""
    vendor = tmp_path_factory.mktemp("vendor") / "_vendor"
    shutil.copytree(update_vendor.VENDOR, vendor, ignore=shutil.ignore_patterns("__pycache__"))
    (vendor / "requirements.txt").write_text(manifest, encoding="utf-8")
    return vendor


def test_fetch_names_itself_and_returns_what_the_url_holds(monkeypatch: pytest.MonkeyPatch) -> None:
    data = b"the wheel"
    online = PyPIs(PyPI("demo", "1.0", data, "0" * 64))
    monkeypatch.setattr(update_vendor, "urlopen", online)
    assert json.loads(update_vendor.fetch("https://pypi.org/pypi/demo/1.0/json")) == {
        "urls": online.by_name["demo"].urls,
        "info": {"name": "demo"},
    }
    assert update_vendor.fetch("https://files.example/demo-1.0-py3-none-any.whl") == data
    assert (online.asked, online.agents, online.timeout) == (
        ["https://pypi.org/pypi/demo/1.0/json", "https://files.example/demo-1.0-py3-none-any.whl"],
        ["pg-explorer-mcp update_vendor"] * 2,
        60,
    )


def test_an_entry_that_is_neither_kept_nor_a_package_stops_the_update(tmp_path: Path) -> None:
    """Something of the user's in the folder is never removed by a guess: it is moved away by hand first."""
    data, digest = wheel("demo", "1.0", {"demo/__init__.py": "x = 1\n"})
    found = update_vendor.release("demo", "1.0", PyPI("demo", "1.0", data, digest))
    odd = tmp_path / "my notes.txt"
    odd.write_text("keep me", encoding="utf-8")
    with pytest.raises(ValueError, match=r"is neither kept nor a package: move it away first"):
        update_vendor.unpack(tmp_path, [found])
    assert odd.exists()


def test_a_wheel_that_writes_outside_the_folder_is_refused(tmp_path: Path) -> None:
    data, _ = wheel("demo", "1.0", {"demo/__init__.py": "x = 1\n", "../escape.py": "x = 1\n"})
    found = update_vendor.release("demo", "1.0", PyPI("demo", "1.0", data, hashlib.sha256(data).hexdigest()))
    with pytest.raises(ValueError, match=r"writes outside"):
        update_vendor.unpack(tmp_path, [found])
    assert not (tmp_path.parent / "escape.py").exists()


def test_a_directory_member_of_a_wheel_writes_no_file(tmp_path: Path) -> None:
    """A wheel lists its folders as members of their own; RECORD never does, and neither does the folder get one."""
    data, _ = wheel("demo", "1.0", {"demo/__init__.py": "x = 1\n"})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive, zipfile.ZipFile(io.BytesIO(data)) as source:
        archive.writestr("demo/", "")
        for member in source.infolist():
            archive.writestr(member, source.read(member))
    data = buffer.getvalue()
    found = update_vendor.release("demo", "1.0", PyPI("demo", "1.0", data, hashlib.sha256(data).hexdigest()))
    (tmp_path / "requirements.txt").write_text("demo==1.0\n", encoding="utf-8")
    assert update_vendor.unpack(tmp_path, [found]) == []
    assert sorted(path.name for path in tmp_path.iterdir()) == ["demo", "demo-1.0.dist-info", "requirements.txt"]
    assert check_vendor.problems(tmp_path) == []


def test_update_leaves_a_folder_without_a_readme_without_one(tmp_path_factory: pytest.TempPathFactory) -> None:
    vendor = vendor_copy(tmp_path_factory, "# the pins\ndemo==1.0\n")
    (vendor / "README.md").unlink()
    data, digest = wheel("demo", "1.0", {"demo/__init__.py": "x = 1\n"})
    update_vendor.update(vendor, [], PyPI("demo", "1.0", data, digest))
    assert not (vendor / "README.md").exists()
    assert update_vendor.pins(vendor / "requirements.txt") == [("demo", "1.0")]


def test_the_dry_run_says_what_each_pin_would_do_and_writes_nothing(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    vendor = vendor_copy(tmp_path_factory, "# the pins\ndemo==1.0\nkept==1.0\n")
    before = {path: path.read_text(encoding="utf-8") for path in vendor.iterdir() if path.is_file()}
    built = {
        ("demo", "2.0"): wheel("demo", "2.0", {"demo/__init__.py": "x = 2\n"}),
        ("kept", "1.0"): wheel("kept", "1.0", {"kept.py": "x = 1\n"}),
        ("fresh", "1.0"): wheel("fresh", "1.0", {"fresh.py": "x = 1\n"}),
    }
    online = PyPIs(*(PyPI(name, version, data, digest) for (name, version), (data, digest) in built.items()))
    digest_of = {f"{name}-{version}-py3-none-any.whl": digest for (name, version), (_, digest) in built.items()}
    monkeypatch.setattr(update_vendor, "urlopen", online)
    monkeypatch.setattr(update_vendor, "VENDOR", vendor)
    assert update_vendor.main(["--dry-run", "demo==2.0", "fresh==1.0"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split("  ")[0] for line in lines] == list(digest_of)
    assert [line.split("  ")[-1] for line in lines] == ["replaces 1.0", "unchanged", "new"]
    assert [line.split("  ")[1] for line in lines] == [digest[:12] for digest in digest_of.values()]
    assert {path: path.read_text(encoding="utf-8") for path in vendor.iterdir() if path.is_file()} == before
    assert not (vendor / "fresh.py").exists()


def test_main_says_what_it_removed_and_what_the_readme_still_owes(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    vendor = vendor_copy(tmp_path_factory, "# the pins\ndemo==1.0\n")
    data, digest = wheel("demo", "1.0", {"demo/__init__.py": "x = 1\n"})
    monkeypatch.setattr(update_vendor, "urlopen", PyPIs(PyPI("demo", "1.0", data, digest)))
    monkeypatch.setattr(update_vendor, "VENDOR", vendor)
    assert update_vendor.main([]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"demo-1.0-py3-none-any.whl  {digest[:12]}"
    assert "removed pg8000: no wheel brings it" in out
    assert "removed six.py: no wheel brings it" in out
    assert "a package new to the README got a TODO for its why: finish the table" in out
    assert out[-1] == f"{vendor} matches its wheels"
    assert "| demo | 1.0 | MIT | TODO: зачем |" in (vendor / "README.md").read_text(encoding="utf-8")
    # The TODO is answered by hand; the next run has nothing to remove and nothing left to owe.
    readme = vendor / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace("TODO: зачем", "the demo"), encoding="utf-8")
    assert update_vendor.main([]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"demo-1.0-py3-none-any.whl  {digest[:12]}",
        f"{vendor} matches its wheels",
    ]


def test_main_ends_with_the_problems_check_vendor_finds(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A wheel whose file is not what its RECORD hashed: unpacked all the same, and said so, with the exit code 1."""
    vendor = vendor_copy(tmp_path_factory, "# the pins\ndemo==1.0\n")
    data, _ = wheel("demo", "1.0", {"demo/__init__.py": "x = 1\n"})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive, zipfile.ZipFile(io.BytesIO(data)) as source:
        for member in source.infolist():
            archive.writestr(member, "x = 2\n" if member.filename == "demo/__init__.py" else source.read(member))
    data = buffer.getvalue()
    monkeypatch.setattr(update_vendor, "urlopen", PyPIs(PyPI("demo", "1.0", data, hashlib.sha256(data).hexdigest())))
    monkeypatch.setattr(update_vendor, "VENDOR", vendor)
    assert update_vendor.main([]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[-2:] == ["changed: demo/__init__.py", f"1 problem(s) in {vendor}"]


def test_main_says_why_it_could_not(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    vendor = vendor_copy(tmp_path_factory, "# the pins\ndemo==1.0\n")
    monkeypatch.setattr(update_vendor, "VENDOR", vendor)
    assert update_vendor.main(["six"]) == 1  # not a pin: nothing is asked of PyPI
    assert capsys.readouterr().err == "'six' is not name==version\n"
    empty = tmp_path_factory.mktemp("empty")
    monkeypatch.setattr(update_vendor, "VENDOR", empty)
    assert update_vendor.main([]) == 1  # no manifest at all
    assert "requirements.txt" in capsys.readouterr().err
