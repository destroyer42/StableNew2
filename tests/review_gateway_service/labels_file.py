"""PHONE-UX-01: the phone app's labels file, read from Python without running JavaScript.

``static/core/labels.js`` keeps its object literal as strict JSON between two marker comments. The service tests
check it and the phone tests take their wording from it.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

STATIC_DIR = Path(__file__).resolve().parents[2] / "services/review_gateway/review_gateway/static"
LABELS_JS = STATIC_DIR / "core/labels.js"
BEGIN, END = "/* labels:begin */", "/* labels:end */"


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    repeated = sorted({key for key in keys if keys.count(key) > 1})
    if repeated:
        raise ValueError(f"labels.js has a key twice: {', '.join(repeated)}")
    return dict(pairs)


def parse(source: str) -> dict[str, Any]:
    block = source.split(BEGIN, 1)[1].split(END, 1)[0]
    return json.loads(block, object_pairs_hook=_no_duplicates)


@lru_cache(maxsize=1)
def labels() -> dict[str, Any]:
    return parse(LABELS_JS.read_text(encoding="utf-8"))


def label(key: str, **values: object) -> str:
    """The wording at a dotted key, with each ``{name}`` filled in, as ``t()`` does in the page."""

    node: Any = labels()
    for part in key.split("."):
        node = node[part]
    for name, value in values.items():
        node = node.replace("{" + name + "}", str(value))
    return node
