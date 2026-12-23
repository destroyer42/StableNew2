"""HELP-WIKI HW-1: the phone service serves the built help as page files, so the offline shell stores them too."""

from __future__ import annotations

from review_gateway.static_files import load_static


def test_the_site_holds_the_built_help() -> None:
    files = load_static().files

    assert {"help/index.js", "help/video.js", "core/helpinfo.js"} <= set(files)
    assert b'"video.deflicker"' in files["help/video.js"].body
