"""Merge the two private sources into one ``model_catalogue_v1`` document. Pure functions over loaded JSON.

``ours`` is the app owner's refreshed records (image_models.json, video_models.json, gateway_models.json,
features.json, timings.json, qual_facts.json, ratings.json); ``theirs`` is the attached page's data
(duet_analysis.json). Rules:

* Where both sources hold a figure for the same model, stage, warm or cold and host RAM class, ``ours`` is shown and
  ``theirs`` goes under ``also_recorded``. Another stage (a different size or an edit), warm/cold unknown, or another
  RAM class never pairs: both stay as rows.
* The same model and feature in both sources: ``ours`` state is shown, the other state is kept under ``also_recorded``.
* A name no rule matches, or a model only one source has, is kept and listed in ``unmatched``.
* A missing figure stays null ("Not measured"); nothing is estimated and no RAM class is averaged.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from src.analytics import model_catalogue as mc
from tools.model_catalogue.names import canonical_key, host_class, is_known, slug, warm_cold

OURS_LABEL = "ours: the app's own run records"
THEIRS_LABEL = "theirs: the attached catalogue page"


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _text_list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return [x if isinstance(x, str) else _brief(x) for x in value if x not in (None, "")]
    return [value if isinstance(value, str) else _brief(value)]


def _brief(value: Any) -> str:
    if isinstance(value, dict):
        parts = [
            f"{k}: {v}" for k, v in value.items() if isinstance(v, (str, int, float)) and v != ""
        ]
        return "; ".join(parts[:4])
    return str(value)


class _Ids:
    def __init__(self) -> None:
        self._n: dict[str, int] = {}

    def __call__(self, prefix: str) -> str:
        self._n[prefix] = self._n.get(prefix, 0) + 1
        return f"{prefix}-{self._n[prefix]}"


def _model_rows(ours: dict[str, Any], theirs: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per (origin, area, record) before pairing."""

    rows: list[dict[str, Any]] = []
    for area in mc.AREAS:
        for rec in ours.get(f"{area}_models", []) or []:
            name = str(rec.get("name") or rec.get("id") or "")
            ident = str(rec.get("id") or name)
            key = canonical_key(area, ident)
            if not is_known(key):
                key = canonical_key(area, name)
            pros, cons = _text_list(rec.get("pros")), _text_list(rec.get("cons"))
            rows.append(
                {
                    "origin": "ours",
                    "area": area,
                    "key": key,
                    "name": name,
                    "raw_id": ident,
                    "backend": str(
                        rec.get("runtime") or rec.get("backend") or rec.get("kind") or ""
                    ),
                    "status": str(rec.get("qualified") or rec.get("governance") or ""),
                    "licence": "",
                    "variant": "",
                    "summary_timing": "",
                    "summary_rating": "",
                    "pros": pros,
                    "cons": cons,
                    "limits": [t for t in _text_list(rec.get("limits")) if t][:6],
                    "notes": _text_list(rec.get("note_64gb")),
                    "source": str(rec.get("source") or "own model records"),
                }
            )
        for rec in theirs.get(f"{area}_models") or []:
            name = str(rec.get("model") or rec.get("id") or "")
            rows.append(
                {
                    "origin": "theirs",
                    "area": area,
                    "key": canonical_key(area, name),
                    "name": name,
                    "raw_id": str(rec.get("id") or name),
                    "backend": str(
                        rec.get("backend") or rec.get("runs") or rec.get("workflow") or ""
                    ),
                    "status": str(rec.get("status") or ""),
                    "licence": str(rec.get("licence") or ""),
                    "variant": str(
                        rec.get("variant") or rec.get("frames") or rec.get("purpose") or ""
                    ),
                    "summary_timing": str(rec.get("timing") or ""),
                    "summary_rating": str(rec.get("rating") or ""),
                    "pros": _text_list(rec.get("pros")),
                    "cons": _text_list(rec.get("cons")),
                    "limits": _text_list(rec.get("limits")),
                    "notes": [],
                    "source": str(rec.get("source") or "catalogue page"),
                }
            )
    return rows


def merge_models(
    ours: dict[str, Any], theirs: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[tuple[str, str, str], str]]:
    """Return the model rows and a lookup ``(origin, area, key) -> model id``."""

    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    lookup: dict[tuple[str, str, str], str] = {}
    models: list[dict[str, Any]] = []
    for row in _model_rows(ours, theirs):
        base = (row["area"], row["key"])
        target = by_key.get(base)
        if target is not None and row["origin"] in target["origins"]:
            # Two records of one source for one key: keep both, the later one on its own id.
            base = (row["area"], f"{row['key']}#{row['raw_id']}")
            target = None
        if target is None:
            if base[1].count("#"):
                ident = f"{row['area']}:{slug(row['raw_id'])}"
            elif is_known(row["key"]):
                ident = f"{row['area']}:{row['key']}"
            else:
                ident = f"{row['area']}:{row['origin']}-{slug(row['name'])}"
            target = {
                "id": ident,
                "area": row["area"],
                "name": row["name"],
                "variant": "",
                "backend": "",
                "status": "",
                "licence": "",
                "summary_timing": "",
                "summary_rating": "",
                "pros": [],
                "cons": [],
                "limits": [],
                "notes": [],
                "origins": [],
                "aliases": [],
                "sources": [],
            }
            by_key[base] = target
            models.append(target)
        _fold(target, row)
        lookup[(row["origin"], row["area"], row["key"])] = target["id"]
    for target in models:
        target["source"] = " | ".join(target.pop("sources"))
    return models, lookup


def _fold(target: dict[str, Any], row: dict[str, Any]) -> None:
    ours_row = row["origin"] == "ours"
    if row["origin"] not in target["origins"]:
        target["origins"].append(row["origin"])
    if row["name"] != target["name"] and row["name"] not in target["aliases"]:
        target["aliases"].append(row["name"])
    for field in ("backend", "status", "licence", "variant", "summary_timing", "summary_rating"):
        if row[field] and (ours_row or not target[field]):
            target[field] = row[field]
    for field in ("pros", "cons", "limits", "notes"):
        for item in row[field]:
            if item not in target[field]:
                target[field].append(item)
    target["sources"].append(f"{row['origin']}: {row['source']}")


def _resolve(
    lookup: dict[tuple[str, str, str], str], origin: str, area: str, name: str
) -> tuple[str | None, str]:
    key = canonical_key(area, name)
    # a model row of either source carries the same key, so any origin's row will do
    for o in (origin, "ours", "theirs"):
        found = lookup.get((o, area, key))
        if found:
            return found, key
    return None, key


def _stage_key(stage: str) -> str:
    """The stage without its warm/cold word and bracketed remark: ``txt2img, warm (bake-off)`` -> ``txt2img``."""

    text = re.sub(r"\([^)]*\)", " ", stage.lower())
    return slug(re.sub(r"\b(warm|cold)\b", " ", text))


def _date_text(dates: Any) -> str:
    if isinstance(dates, list):
        items = [str(d) for d in dates if d]
        if not items:
            return ""
        return items[0] if len(items) == 1 else f"{items[0]} to {items[-1]}"
    return str(dates or "")


def merge_timings(
    ours: dict[str, Any], theirs: dict[str, Any], lookup: dict[tuple[str, str, str], str], ids: _Ids
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    own_rows = list(ours.get("timings") or []) + list(ours.get("qual_facts") or [])
    for rec in own_rows:
        area = rec.get("domain") if rec.get("domain") in mc.AREAS else "image"
        name = str(rec.get("model") or "")
        model_id, key = _resolve(lookup, "ours", area, name)
        stage = str(rec.get("workflow") or rec.get("measure") or rec.get("role") or "")
        if rec.get("workflow") and rec.get("measure"):
            stage = f"{rec['workflow']}: {rec['measure']}"
        settings = []
        if rec.get("n"):
            settings.append(f"{rec['n']} runs")
        if rec.get("peak_vram_mib_median") not in (None, "", "not measured"):
            settings.append(f"peak VRAM {rec['peak_vram_mib_median']} MiB")
        if rec.get("caveat"):
            settings.append(str(rec["caveat"]))
        rows.append(
            {
                "area": area,
                "model_id": model_id,
                "model_name": name,
                "_key": key,
                "stage": stage,
                "seconds": _num(rec.get("median_s")),
                "low": _num(rec.get("min_s")),
                "high": _num(rec.get("max_s")),
                "warm_cold": warm_cold(str(rec.get("role") or "") + " " + stage),
                "host": host_class(str(rec.get("host_class") or "")),
                "date": _date_text(rec.get("dates")),
                "settings": "; ".join(settings),
                "origin": "ours",
                "source": str(rec.get("source") or ""),
                "also_recorded": [],
            }
        )
    theirs_rows: list[dict[str, Any]] = []
    for rec in theirs.get("timings") or []:
        area = rec.get("area") if rec.get("area") in mc.AREAS else "image"
        name = str(rec.get("model") or "")
        model_id, key = _resolve(lookup, "theirs", area, name)
        stage = str(rec.get("stage") or "")
        theirs_rows.append(
            {
                "area": area,
                "model_id": model_id,
                "model_name": name,
                "_key": key,
                "stage": stage,
                "seconds": _num(rec.get("seconds")),
                "low": _num(rec.get("low")),
                "high": _num(rec.get("high")),
                "warm_cold": warm_cold(stage),
                "host": host_class(str(rec.get("host") or "")),
                "date": str(rec.get("date") or ""),
                "settings": str(rec.get("detail") or ""),
                "origin": "theirs",
                "source": str(rec.get("source") or ""),
                "also_recorded": [],
            }
        )

    def group_of(row: dict[str, Any]) -> tuple[str, ...]:
        return (row["area"], row["_key"], row["warm_cold"], row["host"], _stage_key(row["stage"]))

    first_ours: dict[tuple[str, ...], dict[str, Any]] = {}
    for row in rows:
        if is_known(row["_key"]) and row["warm_cold"] != "unknown" and row["seconds"] is not None:
            first_ours.setdefault(group_of(row), row)
    for row in theirs_rows:
        shown = (
            first_ours.get(group_of(row))
            if is_known(row["_key"]) and row["warm_cold"] != "unknown"
            else None
        )
        if shown is None:
            rows.append(row)
        else:
            shown["also_recorded"].append(
                {
                    k: row[k]
                    for k in (
                        "seconds",
                        "low",
                        "high",
                        "stage",
                        "date",
                        "settings",
                        "origin",
                        "source",
                    )
                }
            )
    for row in rows:
        row.pop("_key", None)
        row["id"] = ids("timing")
    return rows


def _rating_rows(
    ours: dict[str, Any], theirs: dict[str, Any], lookup: dict[Any, str], ids: _Ids
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    ratings = ours.get("ratings") or {}
    for rec in (ratings.get("image_bakeoff") or []) if isinstance(ratings, dict) else []:
        name = str(rec.get("model") or "")
        model_id, _ = _resolve(lookup, "ours", "image", name)
        strength = _num(rec.get("strength"))
        out.append(
            {
                "area": "image",
                "model_id": model_id,
                "model_name": name,
                "measure": f"Bake-off {rec.get('board', '')}, {rec.get('content', '')} (Plackett-Luce)".replace(
                    ", ,", ","
                ),
                "result": f"{strength:+.2f}, place {rec.get('place')}"
                if strength is not None
                else mc.NOT_MEASURED,
                "score": strength,
                "date": "",
                "origin": "ours",
                "source": str(rec.get("source") or ""),
            }
        )
    for rec in theirs.get("ratings") or []:
        area = rec.get("area") if rec.get("area") in mc.AREAS else "image"
        name = str(rec.get("model") or "")
        model_id, _ = _resolve(lookup, "theirs", area, name)
        out.append(
            {
                "area": area,
                "model_id": model_id,
                "model_name": name,
                "measure": str(rec.get("measure") or ""),
                "result": str(rec.get("result") or "Not rated"),
                "score": _num(rec.get("score")),
                "date": str(rec.get("date") or ""),
                "origin": "theirs",
                "source": str(rec.get("source") or ""),
            }
        )
    for row in out:
        row["id"] = ids("rating")
    return out


def _own_feature_state(entry: dict[str, Any]) -> str:
    validated = str(entry.get("validated") or "").lower()
    implemented = str(entry.get("implemented") or "").lower()
    if validated.startswith("recorded physical run") and not implemented.startswith("unsupported"):
        return "validated"
    if implemented.startswith("unsupported") or implemented.startswith("no exact profile"):
        return "no"
    if implemented.startswith("supported"):
        match = re.match(r"\s*(\d+)\s+test", str(entry.get("tested") or ""))
        return "tested" if match and int(match.group(1)) > 0 else "built"
    return "unknown"


def _feature_norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def _feature_rows(
    ours: dict[str, Any], theirs: dict[str, Any], lookup: dict[Any, str], ids: _Ids
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    shown: dict[tuple[str, str, str], dict[str, Any]] = {}
    names = {}
    for area in ("image", "video"):
        for rec in ours.get(f"{area}_models", []) or []:
            names[(area, str(rec.get("id")))] = str(rec.get("name") or rec.get("id"))
    features = ours.get("features") or {}
    for area in ("image", "video"):
        for ident, feats in (
            (features.get(area) or {}) if isinstance(features, dict) else {}
        ).items():
            name = names.get((area, ident), ident)
            model_id, key = _resolve(lookup, "ours", area, ident)
            for feature, entry in feats.items():
                if not isinstance(entry, dict) or feature in (
                    "capability_tags",
                    "implemented",
                    "tested",
                    "validated",
                ):
                    continue
                row = {
                    "area": area,
                    "model_id": model_id,
                    "model_name": name,
                    "feature": str(feature),
                    "state": _own_feature_state(entry),
                    "evidence": "; ".join(
                        str(entry.get(k))
                        for k in ("implemented", "tested", "validated")
                        if entry.get(k)
                    ),
                    "origin": "ours",
                    "source": "own profile and test records",
                    "also_recorded": [],
                }
                out.append(row)
                shown[(area, key, _feature_norm(feature))] = row
    for rec in theirs.get("features") or []:
        area = rec.get("area") if rec.get("area") in mc.AREAS else "image"
        name = str(rec.get("model") or "")
        model_id, key = _resolve(lookup, "theirs", area, name)
        state = rec.get("state") if rec.get("state") in mc.FEATURE_STATES else "unknown"
        mine = (
            shown.get((area, key, _feature_norm(rec.get("feature", "")))) if is_known(key) else None
        )
        if mine is not None:
            mine["also_recorded"].append(
                {
                    "state": state,
                    "evidence": str(rec.get("evidence") or ""),
                    "origin": "theirs",
                    "source": "catalogue page",
                }
            )
            continue
        out.append(
            {
                "area": area,
                "model_id": model_id,
                "model_name": name,
                "feature": str(rec.get("feature") or ""),
                "state": state,
                "evidence": str(rec.get("evidence") or ""),
                "origin": "theirs",
                "source": "catalogue page",
                "also_recorded": [],
            }
        )
    for row in out:
        row["id"] = ids("feature")
    return out


def _outside_rows(
    theirs: dict[str, Any], lookup: dict[Any, str], ids: _Ids
) -> list[dict[str, Any]]:
    out = []
    for rec in theirs.get("outside") or []:
        area = rec.get("area") if rec.get("area") in mc.AREAS else "image"
        name = str(rec.get("model") or "")
        model_id, _ = _resolve(lookup, "theirs", area, name)
        status = rec.get("outside") if rec.get("outside") in mc.OUTSIDE_STATUSES else "unknown"
        cost = rec.get("test_cost") if rec.get("test_cost") in mc.TEST_COSTS else "n/a"
        out.append(
            {
                "id": ids("outside"),
                "area": area,
                "model_id": model_id,
                "model_name": name,
                "feature": str(rec.get("feature") or ""),
                "outside": status,
                "test_cost": cost,
                "cost_rank": rec.get("cost_rank")
                if isinstance(rec.get("cost_rank"), int)
                else None,
                "repo_state": str(rec.get("repo_state") or ""),
                "how": str(rec.get("how") or ""),
                "experiment": str(rec.get("experiment") or ""),
                "evidence": str(rec.get("evidence") or ""),
                "origin": "theirs",
                "source": "catalogue page: outside evidence",
            }
        )
    return out


def parse_gap_markdown(text: str) -> list[tuple[str, str]]:
    """Bullets under the ``## Gaps`` heading of analysis.md as ``(kind, text)``."""

    kind = "not_measured"
    inside = False
    found: list[tuple[str, str]] = []
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line.lower().startswith("## gaps")
            continue
        if not inside:
            continue
        if line.startswith("### "):
            kind = (
                "stale_doc"
                if "disagree" in line.lower() or "out-of-date" in line.lower()
                else "not_measured"
            )
        elif line.startswith("- "):
            found.append((kind, line[2:].strip()))
    return found


def merge_all(
    ours: dict[str, Any], theirs: dict[str, Any], *, gaps_markdown: str = "", generated_at: str = ""
) -> dict[str, Any]:
    ids = _Ids()
    doc = mc.empty_catalogue(generated_at)
    models, lookup = merge_models(ours, theirs)
    doc["sources"] = [{"id": "ours", "label": OURS_LABEL}, {"id": "theirs", "label": THEIRS_LABEL}]
    doc["models"] = models
    doc["timings"] = merge_timings(ours, theirs, lookup, ids)
    doc["ratings"] = _rating_rows(ours, theirs, lookup, ids)
    doc["features"] = _feature_rows(ours, theirs, lookup, ids)
    doc["outside"] = _outside_rows(theirs, lookup, ids)
    gaps = doc["gaps"]
    for kind, text in parse_gap_markdown(gaps_markdown):
        gaps.append(
            {
                "id": ids("gap"),
                "kind": kind,
                "text": text,
                "origin": "theirs",
                "source": "catalogue analysis notes",
            }
        )
    timed = {row["model_id"] for row in doc["timings"] if row["seconds"] is not None}
    rated = {row["model_id"] for row in doc["ratings"] if row["score"] is not None}
    for model in models:
        if model["id"] not in timed:
            gaps.append(
                {
                    "id": ids("gap"),
                    "kind": "no_timing",
                    "text": f"{model['name']}: no timing recorded ({mc.NOT_MEASURED}).",
                    "origin": model["origins"][0],
                    "source": model["source"],
                }
            )
        if model["id"] not in rated:
            gaps.append(
                {
                    "id": ids("gap"),
                    "kind": "no_rating",
                    "text": f"{model['name']}: not rated.",
                    "origin": model["origins"][0],
                    "source": model["source"],
                }
            )
    doc["unmatched"] = _unmatched(doc, models)
    for item in doc["unmatched"]:
        gaps.append(
            {
                "id": ids("gap"),
                "kind": "unmatched",
                "text": f"{item['name']}: {item['kind'].replace('_', ' ')}.",
                "origin": item["origin"],
                "source": item["source"],
            }
        )
    return doc


def _unmatched(doc: dict[str, Any], models: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
    seen: set[tuple[str, str, str]] = set()
    out: list[dict[str, str]] = []

    def add(origin: str, kind: str, name: str, source: str) -> None:
        if (origin, kind, name) not in seen:
            seen.add((origin, kind, name))
            out.append({"origin": origin, "kind": kind, "name": name, "source": source})

    for model in models:
        if len(model["origins"]) == 1:
            add(model["origins"][0], "model_in_one_source_only", model["name"], model["source"])
    for table in ("timings", "ratings", "features", "outside"):
        for row in doc[table]:
            if row["model_id"] is None:
                add(row["origin"], f"{table}_name_without_model", row["model_name"], row["source"])
    return out
