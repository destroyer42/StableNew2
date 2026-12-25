"""``python -m tools.model_catalogue.export --source <private folder> --out <file>``

Reads the private catalogue folder (``data/*.json`` and ``analysis.md``), merges the two sources and writes one
``model_catalogue_v1`` file. Read-only on the source; prints row counts only (never figures).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from src.analytics import model_catalogue as mc
from tools.model_catalogue.merge import merge_all

_OURS_FILES = ("image_models", "video_models", "gateway_models", "features", "timings", "ratings")


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_source(folder: Path) -> tuple[dict[str, Any], dict[str, Any], str]:
    data = folder / "data"
    if not data.is_dir():
        data = folder
    ours: dict[str, Any] = {name: _read(data / f"{name}.json") for name in _OURS_FILES}
    facts = data / "qual_facts.json"
    store = (_read(facts) or {}) if facts.is_file() else {}
    ours["qual_facts"] = store.get("facts", [])
    ours["recorded_ratings"] = store.get("ratings", [])
    ours["recorded_features"] = store.get("features", [])
    for name in ("name_aliases", "matrix_features", "matrix_timings"):
        path = data / f"{name}.json"
        ours[name] = _read(path) if path.is_file() else {}
    theirs = _read(data / "duet_analysis.json")
    analysis = folder / "analysis.md"
    gaps = analysis.read_text(encoding="utf-8") if analysis.is_file() else ""
    return ours, theirs, gaps


def export(source: Path, out: Path) -> dict[str, Any]:
    ours, theirs, gaps = load_source(source)
    doc = merge_all(
        ours, theirs, gaps_markdown=gaps, generated_at=datetime.now().isoformat(timespec="seconds")
    )
    problems = mc.validate_catalogue(doc)
    if problems:
        raise SystemExit("The merged catalogue breaks its own contract: " + problems[0])
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(out)
    return doc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export the private model catalogue as model_catalogue_v1."
    )
    parser.add_argument("--source", required=True, type=Path, help="private catalogue folder")
    parser.add_argument(
        "--out", type=Path, default=None, help=f"output file (default {mc.DEFAULT_RELATIVE_PATH})"
    )
    args = parser.parse_args(argv)
    out = args.out if args.out is not None else mc.default_catalogue_path()
    try:
        doc = export(args.source, out)
    except (OSError, ValueError, KeyError) as exc:
        print(f"Export failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    counts = ", ".join(f"{key} {len(doc[key])}" for key in mc.LIST_KEYS)
    print(f"Wrote {out}\nRows: {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
