"""scripts/update_vendor.py: the vendored packages come from verified wheels, and the folder tells so."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import shutil
import zipfile
from pathlib import Path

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
