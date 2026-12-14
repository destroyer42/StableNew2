"""Load one of StableNew's own ComfyUI nodes on CPU, with stand-ins for the comfy modules it uses (VIDEO-04)."""

from __future__ import annotations

import ast
import importlib.util
import sys
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

OWNED_NODES = Path(__file__).resolve().parents[2] / "comfy_nodes" / "stablenew"
ALLOWED_IMPORTS = {"__future__", "torch", "comfy"}


def imported_packages(path: Path) -> set[str]:
    """Every top-level package the file imports, inside functions too; a relative import reads as ``"."``."""

    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name.partition(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add("." if node.level else str(node.module).partition(".")[0])
    return found


def load_owned_node(
    path: Path,
    monkeypatch: pytest.MonkeyPatch,
    comfy: Mapping[str, Mapping[str, Any]] | None = None,
) -> ModuleType:
    """Import the node file; ``comfy`` maps module names ("comfy.utils") to the attributes the node needs.

    Only the named modules exist, so a node that reaches for anything else in ComfyUI fails its import here.
    """

    for name in [m for m in sys.modules if m.partition(".")[0] == "comfy"]:
        monkeypatch.delitem(sys.modules, name)
    for name, attributes in {"comfy": {}, **(comfy or {})}.items():
        stub = ModuleType(name)
        stub.__path__ = []  # type: ignore[attr-defined]
        stub.__dict__.update(attributes)
        monkeypatch.setitem(sys.modules, name, stub)
        parent, _, child = name.rpartition(".")
        if parent:
            monkeypatch.setattr(sys.modules[parent], child, stub, raising=False)
    spec = importlib.util.spec_from_file_location(f"owned_node_under_test_{path.stem}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
