"""The view model of the Analytics page: what each section shows, as plain data. No Tk, so the phone reuses it.

Every function takes a validated ``model_catalogue_v1`` document (see ``model_catalogue.py``) and returns rows the
toolkit just draws. Sorting and filtering live here, so the desktop and the phone agree.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from src.analytics import model_catalogue as mc

SECTIONS = ("Overview", "Image", "Video", "AI gateway", "Feature matrix", "Things to test", "Gaps")
AREA_OF_SECTION = {"Image": "image", "Video": "video", "AI gateway": "gateway"}
AREA_LABEL = {"image": "Image", "video": "Video", "gateway": "AI gateway"}

#: A letter and a word for every state, so the matrix never relies on colour alone.
STATE_LETTER = {
    "validated": "V",
    "tested": "T",
    "built": "B",
    "branch": "Br",
    "no": "–",
    "unknown": "?",
}
STATE_WORD = {
    "validated": "validated: a real run is recorded",
    "tested": "tested: automated tests only",
    "built": "built: code exists, nothing recorded",
    "branch": "on an unmerged branch",
    "no": "not supported or refused",
    "unknown": "not recorded either way",
}


def seconds_text(value: float | None) -> str:
    if value is None:
        return mc.NOT_MEASURED
    return f"{value:.1f} s" if value < 100 else f"{value:.0f} s"


# --- Words both pages show ---

TITLE = "Analytics: model catalogue"
BARS_NOTE = "Bars show seconds (blue warm, orange cold); a line shows the fastest and slowest run. Click a bar."
BAR_HINT = "Click a bar for its settings, date, host and source."
CELL_HINT = "Click a cell for its evidence."
ROW_HINT = "Click a row for its details."
TESTS_NOTE = "Cells outside sources call possible or likely, cheapest first. Click a heading to sort."
UNMATCHED_NOTE = "Names kept but not matched between the two sources:"
NO_BARS = "No timing figures for this selection."
NO_CELLS = "No feature cells for this selection."
#: At most this many unmeasured models are named under the bars.
NOT_MEASURED_SHOWN = 12


def status_text(doc: dict[str, Any]) -> str:
    return f"Model catalogue exported {doc.get('generated_at') or 'unknown time'}. Read-only."


def matrix_key() -> str:
    legend = "   ".join(f"{STATE_LETTER[s]} {s}" for s in mc.FEATURE_STATES)
    return f"Key: {legend}. {CELL_HINT}"


# --- Overview -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Overview:
    generated_at: str
    counts: dict[str, int]
    models_per_area: dict[str, int]
    feature_states: dict[str, int]
    fastest_warm: dict[str, str]  # area -> "model, 6.3 s, 48 GB host"
    unmatched: int
    headline: str


def overview(doc: dict[str, Any]) -> Overview:
    per_area = Counter(m["area"] for m in doc["models"])
    states = Counter(f["state"] for f in doc["features"])
    fastest: dict[
        str, str
    ] = {}  # known models only: an unmatched experiment arm is not a model's speed
    for area in mc.AREAS:
        warm = [
            t
            for t in doc["timings"]
            if t["area"] == area
            and t["warm_cold"] == "warm"
            and t["seconds"] is not None
            and t.get("model_id")
        ]
        if warm:
            best = min(warm, key=lambda t: t["seconds"])
            fastest[area] = (
                f"{best['model_name']}: {seconds_text(best['seconds'])} warm, {best['host']} host"
            )
    headline = (
        f"{len(doc['models'])} models, {len(doc['timings'])} timing rows, {len(doc['ratings'])} ratings, "
        f"{len(doc['features'])} feature cells, {len(doc['unmatched'])} names not matched between sources."
    )
    return Overview(
        generated_at=str(doc.get("generated_at") or ""),
        counts={k: len(doc[k]) for k in mc.LIST_KEYS},
        models_per_area={a: per_area.get(a, 0) for a in mc.AREAS},
        feature_states={s: states.get(s, 0) for s in mc.FEATURE_STATES},
        fastest_warm=fastest,
        unmatched=len(doc["unmatched"]),
        headline=headline,
    )


def overview_lines(doc: dict[str, Any]) -> list[str]:
    """The Overview section, line by line."""

    info = overview(doc)
    lines = [
        info.headline,
        "",
        "Models per area: "
        + ", ".join(f"{AREA_LABEL[a]} {n}" for a, n in info.models_per_area.items()),
        "",
        "Feature cells by state:",
    ]
    lines += [
        f"  {STATE_LETTER[s]}  {s}: {n}  ({STATE_WORD[s]})"
        for s, n in info.feature_states.items()
    ]
    lines += ["", "Fastest recorded warm run (one host RAM class each, never averaged):"]
    for area in mc.AREAS:
        lines.append(f"  {AREA_LABEL[area]}: {info.fastest_warm.get(area, mc.NOT_MEASURED)}")
    lines += [
        "",
        "Every row names its source. Where our own newer record and the attached page disagree, ours is "
        "shown and the other stays under 'also recorded'.",
    ]
    return lines


# --- Bars -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class BarRow:
    row_id: str
    label: str
    seconds: float
    low: float | None
    high: float | None
    warm_cold: str
    host: str
    details: tuple[str, ...]
    model_id: str = ""
    find: str = ""  # what the Find box looks in, in lower case


@dataclass(frozen=True)
class BarChart:
    bars: tuple[BarRow, ...]
    not_measured: tuple[str, ...]  # models of the area with no figure in the current filter
    max_seconds: float


def host_options(doc: dict[str, Any], area: str) -> list[str]:
    return sorted({t["host"] for t in doc["timings"] if t["area"] == area})


def bar_details(row: dict[str, Any]) -> tuple[str, ...]:
    lines = [f"{row['model_name']}: {row['stage']}".strip(": ")]
    if row.get("settings"):
        lines.append(f"Settings: {row['settings']}")
    lines.append(f"Date: {row.get('date') or 'not recorded'}")
    lines.append(f"Host: {row['host']} RAM, {row['warm_cold']}")
    lines.append(f"Source: {row['source'] or 'not recorded'} ({row['origin']})")
    for other in row.get("also_recorded") or []:
        lines.append(
            f"Also recorded ({other.get('origin', '')}): {seconds_text(other.get('seconds'))}"
            f" {other.get('stage', '')} {other.get('date', '')} - {other.get('source', '')}".rstrip()
        )
    return tuple(lines)


def bar_chart(
    doc: dict[str, Any], area: str, *, host: str = "", warm_cold: str = "", text: str = ""
) -> BarChart:
    needle = text.strip().lower()
    bars: list[BarRow] = []
    measured: set[str] = set()
    for t in doc["timings"]:
        if (
            t["area"] != area
            or (host and t["host"] != host)
            or (warm_cold and t["warm_cold"] != warm_cold)
        ):
            continue
        find = f"{t['model_name']} {t['stage']} {t['source']}".lower()
        if needle and needle not in find:
            continue
        if t["seconds"] is None:
            continue
        measured.add(str(t.get("model_id")))
        low = t.get("low") if t.get("low") is not None else None
        high = t.get("high") if t.get("high") is not None else None
        bars.append(
            BarRow(
                t["id"],
                f"{t['model_name']} - {t['stage']}"[:90],
                float(t["seconds"]),
                low,
                high,
                t["warm_cold"],
                t["host"],
                bar_details(t),
                str(t.get("model_id")),
                find,
            )
        )
    bars.sort(key=lambda b: (b.seconds, b.label))
    missing = tuple(
        m["name"] for m in doc["models"] if m["area"] == area and m["id"] not in measured
    )
    top = max([b.seconds for b in bars] + [b.high or 0.0 for b in bars] + [0.0])
    return BarChart(tuple(bars), missing, top)


# --- Tables ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    numeric: bool = False


@dataclass
class TableView:
    columns: tuple[Column, ...]
    rows: list[dict[str, Any]] = field(default_factory=list)
    sort_key: str = ""
    descending: bool = False


_TABLES: dict[str, tuple[tuple[Column, ...], str]] = {
    "models": (
        (
            Column("name", "Model"),
            Column("area", "Area"),
            Column("status", "Status"),
            Column("backend", "Runs on"),
            Column("summary_timing", "Timing"),
            Column("summary_rating", "Rating"),
            Column("origins", "Sources"),
        ),
        "models",
    ),
    "ratings": (
        (
            Column("model_name", "Model"),
            Column("area", "Area"),
            Column("measure", "Measure"),
            Column("result", "Result"),
            Column("score", "Score", True),
            Column("date", "Date"),
            Column("source", "Source"),
        ),
        "ratings",
    ),
    "timings": (
        (
            Column("model_name", "Model"),
            Column("stage", "Stage"),
            Column("seconds", "Seconds", True),
            Column("warm_cold", "Warm/cold"),
            Column("host", "Host RAM"),
            Column("date", "Date"),
            Column("source", "Source"),
        ),
        "timings",
    ),
    "tests": (
        (
            Column("model_name", "Model"),
            Column("feature", "Feature"),
            Column("outside", "Outside says"),
            Column("test_cost", "Test cost"),
            Column("cost_rank", "Cost rank", True),
            Column("experiment", "Experiment"),
            Column("how", "What a test needs"),
            Column("source", "Source"),
        ),
        "outside",
    ),
    "gaps": (
        (
            Column("kind", "Kind"),
            Column("text", "What is missing"),
            Column("origin", "From"),
            Column("source", "Source"),
        ),
        "gaps",
    ),
    "unmatched": (
        (
            Column("name", "Name"),
            Column("kind", "Kind"),
            Column("origin", "From"),
            Column("source", "Source"),
        ),
        "unmatched",
    ),
}


def _cell(value: Any, numeric: bool = False) -> str:
    if value is None or value == "":
        return mc.NOT_MEASURED if numeric else ""
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    if isinstance(value, float):
        return f"{value:.2f}" if abs(value) < 100 else f"{value:.0f}"
    return str(value)


def table_for(doc: dict[str, Any], name: str, *, area: str = "") -> TableView:
    columns, source = _TABLES[name]
    rows = []
    for rec in doc[source]:
        if area and rec.get("area") != area:
            continue
        row = {c.key: _cell(rec.get(c.key), c.numeric) for c in columns}
        row["_raw"] = rec  # sorting uses the raw number
        rows.append(row)
    return TableView(columns, rows)


def _sort_value(row: dict[str, Any], column: Column) -> tuple[int, Any]:
    raw = row["_raw"].get(column.key)
    if column.numeric:
        # figures first, in order; "Not measured" always last whichever way the sort runs (handled by caller)
        return (0, raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else (1, 0.0)
    return (0, str(row.get(column.key, "")).lower())


def query_table(
    view: TableView,
    *,
    text: str = "",
    filters: dict[str, str] | None = None,
    sort_key: str = "",
    descending: bool = False,
) -> TableView:
    """A new view: rows holding ``text`` anywhere, matching every ``filters`` column value, sorted by ``sort_key``."""

    needle = text.strip().lower()
    rows = list(view.rows)
    for key, wanted in (filters or {}).items():
        if wanted:
            rows = [r for r in rows if str(r.get(key, "")).lower() == wanted.lower()]
    if needle:
        rows = [
            r
            for r in rows
            if needle in " ".join(str(r.get(c.key, "")) for c in view.columns).lower()
        ]
    column = next((c for c in view.columns if c.key == sort_key), None)
    if column is not None:
        present = [r for r in rows if _sort_value(r, column)[0] == 0]
        absent = [r for r in rows if _sort_value(r, column)[0] != 0]
        present.sort(key=lambda r: _sort_value(r, column)[1], reverse=descending)
        rows = present + absent
    return TableView(view.columns, rows, sort_key, descending)


def column_values(view: TableView, key: str) -> list[str]:
    return sorted({str(r.get(key, "")) for r in view.rows if r.get(key, "")})


def tests_table(doc: dict[str, Any], *, area: str = "", cost: str = "") -> TableView:
    """Things to test: cells outside sources call possible or likely, cheapest first."""

    view = table_for(doc, "tests", area=area)
    view.rows = [r for r in view.rows if r["_raw"].get("outside") in ("possible", "likely")]
    if cost:
        view.rows = [r for r in view.rows if r["_raw"].get("test_cost") == cost]
    return query_table(view, sort_key="cost_rank")


# --- Feature matrix -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class MatrixCell:
    state: str
    letter: str
    word: str
    detail: str
    find: str = ""  # what the Find box looks in, in lower case


@dataclass(frozen=True)
class MatrixView:
    features: tuple[str, ...]
    models: tuple[str, ...]
    cells: dict[tuple[str, str], MatrixCell]  # (model, feature)


def matrix(doc: dict[str, Any], area: str, *, text: str = "") -> MatrixView:
    """One row per model: both sources' names for a model share the row of its catalogue name."""

    needle = text.strip().lower()
    names = {m["id"]: m["name"] for m in doc["models"]}
    cells: dict[tuple[str, str], MatrixCell] = {}
    models: list[str] = []
    features: list[str] = []
    for row in doc["features"]:
        if row["area"] != area:
            continue
        model, feature = names.get(row.get("model_id"), row["model_name"]), row["feature"]
        find = f"{model} {row['model_name']} {feature}".lower()
        if needle and needle not in find:
            continue
        if (model, feature) in cells:
            model = row["model_name"]  # two records of one model: keep both rather than hide one
        if model not in models:
            models.append(model)
        if feature not in features:
            features.append(feature)
        detail = [
            f"{model} / {feature}: {STATE_WORD[row['state']]}",
            f"Evidence: {row['evidence'] or 'none recorded'}",
        ]
        detail.append(f"Source: {row['source']} ({row['origin']})")
        for other in row.get("also_recorded") or []:
            detail.append(
                f"Also recorded ({other.get('origin', '')}): {other.get('state', '')} - {other.get('evidence', '')}"
            )
        cells[(model, feature)] = MatrixCell(
            row["state"], STATE_LETTER[row["state"]], row["state"], "\n".join(detail), find
        )
    return MatrixView(tuple(features), tuple(models), cells)
