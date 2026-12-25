"""The ``model_catalogue_v1`` contract: one JSON file that describes the owner's models, timings, ratings and tests.

The file is private local data (git-ignored, ``state/analytics/``); this module holds only the shape, a validator and
a loader that never raises. No Tk: the phone page reads the same file through these functions.

Top level (all keys required; lists may be empty)::

    {"schema": "model_catalogue_v1", "version": 1, "generated_at": "<ISO time>",
     "sources": [{"id", "label"}],
     "models":   [{"id", "area", "name", "origins", "source", ...}],
     "timings":  [{"id", "area", "model_id", "model_name", "stage", "seconds", "low", "high", "warm_cold",
                    "host", "date", "settings", "origin", "source", "also_recorded": [...]}],
     "ratings":  [{"id", "area", "model_id", "model_name", "measure", "result", "score", "date", "origin", "source"}],
     "features": [{"id", "area", "model_id", "model_name", "feature", "state", "evidence", "origin", "source"}],
     "outside":  [{"id", "area", "model_id", "model_name", "feature", "outside", "test_cost", "how", "experiment",
                    "evidence", "origin", "source"}],
     "gaps":     [{"id", "kind", "text", "origin", "source"}],
     "unmatched":[{"origin", "kind", "name", "source"}]}

Rules every reader keeps: ``area`` is image, video or gateway; ``origin`` is ``ours`` (the app's own newer records) or
``theirs`` (the attached page); a row with no figure has ``seconds`` null and is shown as "Not measured"; hosts are
never averaged (``host`` is one RAM class per row); a figure from the other origin that disagrees sits under
``also_recorded`` of the row that is shown.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA = "model_catalogue_v1"
VERSION = 1

AREAS = ("image", "video", "gateway")
ORIGINS = ("ours", "theirs")
WARM_COLD = ("warm", "cold", "mixed", "unknown")
#: Feature states, strongest first. ``validated``: a real run is recorded; ``tested``: automated tests only;
#: ``built``: code exists; ``branch``: only on an unmerged branch; ``no``: unsupported or refused; ``unknown``.
FEATURE_STATES = ("validated", "tested", "built", "branch", "no", "unknown")
OUTSIDE_STATUSES = ("possible", "likely", "unsupported", "unknown", "n/a")
TEST_COSTS = ("settings only", "needs code", "needs download", "needs custom node", "n/a")
GAP_KINDS = ("not_measured", "stale_doc", "unmatched", "no_timing", "no_rating")

NOT_MEASURED = "Not measured"

#: Where the app keeps the exported file, relative to the repository root (``/state/`` is git-ignored).
DEFAULT_RELATIVE_PATH = Path("state") / "analytics" / "model_catalogue_v1.json"

LIST_KEYS = ("sources", "models", "timings", "ratings", "features", "outside", "gaps", "unmatched")
_ROW_KEYS: dict[str, tuple[str, ...]] = {
    "models": ("id", "area", "name", "origins", "source"),
    "timings": (
        "id",
        "area",
        "model_name",
        "stage",
        "seconds",
        "warm_cold",
        "host",
        "origin",
        "source",
    ),
    "ratings": ("id", "area", "model_name", "measure", "result", "origin", "source"),
    "features": ("id", "area", "model_name", "feature", "state", "origin", "source"),
    "outside": ("id", "area", "model_name", "feature", "outside", "test_cost", "origin", "source"),
    "gaps": ("id", "kind", "text", "origin", "source"),
    "unmatched": ("origin", "kind", "name", "source"),
}
_MAX_PROBLEMS = 20


def default_catalogue_path(repo_root: Path | None = None) -> Path:
    """``<repo>/state/analytics/model_catalogue_v1.json``; ``repo_root`` defaults to this checkout."""

    root = repo_root if repo_root is not None else Path(__file__).resolve().parents[2]
    return root / DEFAULT_RELATIVE_PATH


def empty_catalogue(generated_at: str = "") -> dict[str, Any]:
    doc: dict[str, Any] = {"schema": SCHEMA, "version": VERSION, "generated_at": generated_at}
    for key in LIST_KEYS:
        doc[key] = []
    return doc


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_catalogue(doc: Any) -> list[str]:
    """Every problem in ``doc`` as a short sentence; an empty list means the file follows the contract."""

    problems: list[str] = []
    if not isinstance(doc, dict):
        return ["The file is not a JSON object."]
    if doc.get("schema") != SCHEMA:
        problems.append(f"schema is {doc.get('schema')!r}, expected {SCHEMA!r}.")
    version = doc.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        problems.append("version is missing or not a whole number.")
    for key in LIST_KEYS:
        if not isinstance(doc.get(key), list):
            problems.append(f"{key} is missing or not a list.")
    if problems:
        return problems[:_MAX_PROBLEMS]
    seen: set[tuple[str, str]] = set()
    for key, required in _ROW_KEYS.items():
        for index, row in enumerate(doc[key]):
            where = f"{key}[{index}]"
            if not isinstance(row, dict):
                problems.append(f"{where} is not an object.")
                continue
            for field in required:
                if field not in row:
                    problems.append(f"{where} lacks {field}.")
            if "id" in row:
                ident = (key, str(row["id"]))
                if ident in seen:
                    problems.append(f"{where} repeats id {row['id']!r}.")
                seen.add(ident)
            problems.extend(_check_row(key, where, row))
            if len(problems) >= _MAX_PROBLEMS:
                return problems[:_MAX_PROBLEMS]
    return problems


def _check_row(key: str, where: str, row: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if "area" in _ROW_KEYS[key] and row.get("area") not in AREAS:
        out.append(f"{where} has area {row.get('area')!r}.")
    if "origin" in _ROW_KEYS[key] and row.get("origin") not in ORIGINS:
        out.append(f"{where} has origin {row.get('origin')!r}.")
    if key == "features" and row.get("state") not in FEATURE_STATES:
        out.append(f"{where} has state {row.get('state')!r}.")
    if key == "outside":
        if row.get("outside") not in OUTSIDE_STATUSES:
            out.append(f"{where} has outside status {row.get('outside')!r}.")
        if row.get("test_cost") not in TEST_COSTS:
            out.append(f"{where} has test cost {row.get('test_cost')!r}.")
    if key == "gaps" and row.get("kind") not in GAP_KINDS:
        out.append(f"{where} has kind {row.get('kind')!r}.")
    if key == "timings":
        if row.get("warm_cold") not in WARM_COLD:
            out.append(f"{where} has warm_cold {row.get('warm_cold')!r}.")
        for field in ("seconds", "low", "high"):
            if row.get(field) is not None and not _is_number(row[field]):
                out.append(f"{where} {field} is not a number or null.")
        also = row.get("also_recorded", [])
        if not isinstance(also, list):
            out.append(f"{where} also_recorded is not a list.")
    return out


@dataclass(frozen=True)
class LoadResult:
    """What reading the file gave. ``status``: ok, missing, broken or newer; ``doc`` only when ok."""

    status: str
    message: str
    doc: dict[str, Any] | None = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def how_to_create_message(path: Path) -> str:
    return (
        "No model catalogue yet. Set the folder with your model research files in Engine Settings, Paths, "
        '"Model catalogue folder", and the app keeps the catalogue up to date.\n'
        "Or create it once with: python -m tools.model_catalogue.export "
        f"--source <your private catalogue folder> --out {path}"
    )


def load_catalogue(path: Path) -> LoadResult:
    """Read and check the file. Never raises: every problem is a status and a plain message."""

    try:
        raw = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return LoadResult("missing", how_to_create_message(Path(path)))
    except (OSError, UnicodeDecodeError) as exc:
        return LoadResult(
            "broken",
            f"The catalogue file could not be read ({type(exc).__name__}). Create it again.",
        )
    try:
        doc = json.loads(raw)
    except ValueError:
        return LoadResult(
            "broken",
            "The catalogue file is not valid JSON. Create it again with the export command.",
        )
    if isinstance(doc, dict) and doc.get("schema") == SCHEMA:
        version = doc.get("version")
        if isinstance(version, int) and not isinstance(version, bool) and version > VERSION:
            return LoadResult(
                "newer",
                f"This catalogue is version {version}; this app reads version {VERSION}. Update the app.",
            )
    problems = validate_catalogue(doc)
    if problems:
        return LoadResult(
            "broken", "The catalogue file does not follow the contract: " + problems[0]
        )
    return LoadResult("ok", "", doc)
