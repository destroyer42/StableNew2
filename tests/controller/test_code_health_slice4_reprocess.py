"""CODE-HEALTH slice 4: the reprocess config and image baseline are pure builders beside ``ReprocessJobBuilder``."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from src.controller.app_controller import AppController
from src.pipeline import reprocess_config

_SRC = Path(__file__).resolve().parents[2] / "src"
# The learning controller has its own, separate baseline reader under the old name.
_OWN_COPY = "gui/controllers/learning_controller.py"


def test_the_controller_no_longer_has_the_private_builders() -> None:
    assert not hasattr(AppController, "_build_reprocess_config")
    assert not hasattr(AppController, "_extract_reprocess_baseline_from_image")


def test_no_source_file_calls_the_controllers_old_private_names() -> None:
    pattern = re.compile(r"_build_reprocess_config|_extract_reprocess_baseline_from_image")
    found = sorted(
        path.relative_to(_SRC).as_posix()
        for path in _SRC.rglob("*.py")
        if pattern.search(path.read_text(encoding="utf-8", errors="replace"))
    )
    assert found == [_OWN_COPY]
    assert "_build_reprocess_config" not in (_SRC / _OWN_COPY).read_text(encoding="utf-8")


def test_the_builders_import_no_controller_or_gui_code() -> None:
    tree = ast.parse(Path(reprocess_config.__file__).read_text(encoding="utf-8"))
    imported = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    imported |= {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert [
        name for name in imported if name.startswith(("src.controller", "src.gui", "tkinter"))
    ] == []


def test_the_pure_builder_needs_no_controller() -> None:
    logs: list[str] = []

    config = reprocess_config.build_reprocess_config(
        ["upscale"], current_stage_configs=None, selected_pack=lambda: None, log=logs.append
    )

    assert config["upscale"]["upscaler"] == "4xUltrasharp_4xUltrasharpV10"
    assert config["steps"] == 28
    assert logs == [
        "[reprocess] WARNING: No pack selected, using defaults",
        "[reprocess] Using pack config (override disabled)",
    ]


def test_an_unreadable_image_has_no_baseline_and_asks_for_no_parent(tmp_path: Path) -> None:
    asked: list[object] = []

    baseline = reprocess_config.extract_reprocess_baseline(
        tmp_path / "missing.png", parent_model=asked.append
    )

    assert baseline == {}
    assert asked == []
