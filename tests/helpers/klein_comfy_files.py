"""Klein's three files in temporary ComfyUI model folders, one byte each; the size the check expects is one byte too."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from src.image_backends import comfy_klein_graphs as graphs
from src.image_backends.comfy_klein_profile import LATEST_KLEIN_COMFY_PROFILE


def install_klein_files(monkeypatch: pytest.MonkeyPatch, root: Path) -> dict[str, Path]:
    """Put the files in place; returns their paths by role."""

    files: dict[str, Path] = {}
    for asset in LATEST_KLEIN_COMFY_PROFILE.assets:
        path = root / asset.folder / asset.filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        files[asset.role] = path
    folders = {asset.folder: [root / asset.folder] for asset in LATEST_KLEIN_COMFY_PROFILE.assets}
    check = graphs._check_asset

    def check_small(asset: Any, *args: Any) -> Any:
        return check(replace(asset, size=1), *args)

    monkeypatch.setattr(graphs, "comfy_model_folders", lambda: folders)
    monkeypatch.setattr(graphs, "_check_asset", check_small)
    return files
