"""Recorded test results (``data/qual_facts.json``, written by ``record.py``) and the feature matrix, as catalogue rows.

Pure functions; ``merge.py`` adds the model id and the row id.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

MATRIX_SOURCE = "feature matrix"
#: Recorded verdict -> (feature state, how the evidence starts).
_VERDICT = {
    "validated": ("validated", "Validated"),
    "refused": ("no", "Refused"),
    "failed": ("no", "Failed"),
    "not_shown": ("unknown", "Not shown"),
}
#: Matrix family -> (area, name). A family of several models says so: its cells are not one model's result.
_FAMILY = {
    "sdxl": ("image", "SDXL"),
    "flux1": ("image", "FLUX.1 family"),
    "z_image": ("image", "Z-Image family"),
    "ideogram4": ("image", "Ideogram 4"),
    "ideogram46": ("image", "Ideogram 4.6"),
    "flux2_klein": ("image", "FLUX.2 Klein family"),
    "qwen_image": ("image", "Qwen-Image family"),
    "wan22_a14b": ("video", "Wan 2.2 A14B family"),
    "wan22_5b": ("video", "Wan 2.2 5B family"),
    "wan_animate2": ("video", "Wan Animate 2 family"),
    "wan21": ("video", "Wan 2.1 family"),
    "ltx25": ("video", "LTX-2.5 family"),
}


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _dates(row: Mapping[str, Any]) -> str:
    dates = [str(d) for d in row.get("dates") or [] if d]
    return " to ".join(dict.fromkeys([dates[0], dates[-1]])) if dates else ""


def _extras(row: Mapping[str, Any]) -> list[str]:
    return [str(row[k]) for k in ("settings", "caveat") if row.get(k)]


def rating_rows(ours: Mapping[str, Any]) -> list[dict[str, Any]]:
    out = []
    for rec in _dicts(ours.get("recorded_ratings")):
        extra = ([f"{rec['n']} rated"] if rec.get("n") else []) + _extras(rec)
        result = str(rec.get("result") or "")
        score = rec.get("score")
        out.append(
            {
                "area": rec.get("domain"),
                "model_name": str(rec.get("model") or ""),
                "measure": str(rec.get("measure") or ""),
                "result": f"{result} ({'; '.join(extra)})" if extra else result,
                "score": float(score) if isinstance(score, (int, float)) else None,
                "date": _dates(rec),
                "origin": "ours",
                "source": str(rec.get("source") or ""),
            }
        )
    return out


def feature_rows(ours: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One row per model and feature: the newest result is shown, older ones go under ``also_recorded``."""

    shown: dict[tuple[str, str, str], dict[str, Any]] = {}
    recs = _dicts(ours.get("recorded_features"))
    for rec in sorted(recs, key=lambda r: str((r.get("dates") or [""])[-1]), reverse=True):
        state, word = _VERDICT.get(str(rec.get("verdict")), ("unknown", "Recorded"))
        parts = [f"{word}: {rec.get('evidence') or ''}", *_extras(rec), _dates(rec)]
        row = {
            "area": rec.get("domain"),
            "model_name": str(rec.get("model") or ""),
            "feature": str(rec.get("feature") or ""),
            "state": state,
            "evidence": "; ".join(p for p in parts if p),
            "origin": "ours",
            "source": str(rec.get("source") or ""),
            "also_recorded": [],
        }
        first = shown.setdefault((row["area"], row["model_name"], row["feature"]), row)
        if first is not row:
            first["also_recorded"].append(as_also(row))
    return list(shown.values())


def as_also(row: Mapping[str, Any]) -> dict[str, Any]:
    return {k: row[k] for k in ("state", "evidence", "origin", "source")}


def _cell_state(cell: Mapping[str, Any]) -> tuple[str, str]:
    reason = str(cell.get("reason") or "")
    verdict = cell.get("owner_verdict")
    if isinstance(verdict, Mapping) and verdict.get("verdict") == "FAIL":
        return "no", "The owner's verdict is fail"
    if cell.get("validated") is True:
        return "validated", "The run ledger or the owner's verdict validates it"
    if cell.get("check_state") == "ran_pass":
        return "tested", "Ran and passed its checks; not rated"
    if cell.get("check_state") == "ran_fail":
        return "no", "Ran and failed its checks"
    if cell.get("probe") == "refused":
        return "no", f"The app refuses it: {reason}"
    if cell.get("probe") == "runnable":
        return "built", "The app accepts the job; not run in the matrix yet"
    return "unknown", reason or "Not checked"


def matrix_feature_rows(ours: Mapping[str, Any]) -> list[dict[str, Any]]:
    matrix = ours.get("matrix_features")
    out = []
    for cell in _dicts(matrix.get("cells") if isinstance(matrix, Mapping) else None):
        family = str(cell.get("family") or "")
        area, name = _FAMILY.get(family, ("image", family))
        state, evidence = _cell_state(cell)
        out.append(
            {
                "area": area,
                "model_name": name,
                "feature": str(cell.get("feature") or ""),
                "state": state,
                "evidence": evidence,
                "origin": "ours",
                "source": MATRIX_SOURCE,
                "also_recorded": [],
            }
        )
    return out


def matrix_timing_rows(ours: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Whole-job times of matrix runs, shaped like own timing records.

    The run record names no RAM class and no warm or cold start, so both stay unknown."""

    matrix = ours.get("matrix_timings")
    runs = matrix.get("runs") if isinstance(matrix, Mapping) else None
    out = []
    for cell, run in sorted(runs.items()) if isinstance(runs, Mapping) else []:
        ms = run.get("duration_ms") if isinstance(run, Mapping) else None
        if not isinstance(ms, (int, float)) or isinstance(ms, bool) or ms <= 0:
            continue
        family, _, feature = str(cell).partition(".")
        area, name = _FAMILY.get(family, ("image", family))
        out.append(
            {
                "domain": area,
                "model": name,
                "workflow": f"matrix check: {feature}",
                "role": "unknown",
                "median_s": round(ms / 1000, 1),
                "n": 1,
                "caveat": f"tier {run.get('tier') or '?'}, {run.get('state') or '?'}",
                "source": MATRIX_SOURCE,
            }
        )
    return out
