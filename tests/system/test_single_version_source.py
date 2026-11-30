"""``.stableNew_version.txt`` is the one place the product version is written."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import src

ROOT = Path(__file__).resolve().parents[2]
VERSION_FILE = ROOT / ".stableNew_version.txt"


def _version() -> str:
    return VERSION_FILE.read_text(encoding="utf-8").strip()


def test_version_file_is_a_plain_version_without_byte_order_mark() -> None:
    assert not VERSION_FILE.read_bytes().startswith(b"\xef\xbb\xbf")
    assert re.fullmatch(r"\d+\.\d+\.\d+", _version())


def test_package_reports_the_version_file() -> None:
    assert src.__version__ == _version()


def test_pyproject_takes_its_version_from_the_file() -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in config["project"]
    assert "version" in config["project"]["dynamic"]
    assert config["tool"]["setuptools"]["dynamic"]["version"] == {"file": [VERSION_FILE.name]}


def test_readme_points_at_the_file_instead_of_naming_a_version() -> None:
    line = next(
        line
        for line in (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
        if line.startswith("- Product version:")
    )
    assert VERSION_FILE.name in line
    assert not re.search(r"v?\d+\.\d+", line)
