"""PHONE-UX-01: the phone app's labels file, read from Python without running JavaScript.

``static/core/labels.js`` joins one file per area (``static/core/labels/<area>.js``); each keeps its object as strict
JSON between two marker comments. The service tests check them and the phone tests take their wording from them.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

STATIC_DIR = Path(__file__).resolve().parents[2] / "services/review_gateway/review_gateway/static"
LABELS_JS = STATIC_DIR / "core/labels.js"
AREA_DIR = STATIC_DIR / "core/labels"
BEGIN, END = "/* labels:begin */", "/* labels:end */"


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    repeated = sorted({key for key in keys if keys.count(key) > 1})
    if repeated:
        raise ValueError(f"a labels file has a key twice: {', '.join(repeated)}")
    return dict(pairs)


def parse(source: str) -> dict[str, Any]:
    block = source.split(BEGIN, 1)[1].split(END, 1)[0]
    return json.loads(block, object_pairs_hook=_no_duplicates)


def areas() -> list[str]:
    """The area files' names (their top-level keys), in the order ``labels.js`` joins them."""

    return re.findall(
        r'import \{ \w+ \} from "\./labels/(\w+)\.js";', LABELS_JS.read_text(encoding="utf-8")
    )


@lru_cache(maxsize=1)
def labels() -> dict[str, Any]:
    return {name: parse((AREA_DIR / f"{name}.js").read_text(encoding="utf-8")) for name in areas()}


def label(key: str, **values: object) -> str:
    """The wording at a dotted key, with each ``{name}`` filled in, as ``t()`` does in the page."""

    node: Any = labels()
    for part in key.split("."):
        node = node[part]
    for name, value in values.items():
        node = node.replace("{" + name + "}", str(value))
    return node
