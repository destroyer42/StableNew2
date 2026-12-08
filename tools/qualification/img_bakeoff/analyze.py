"""The bake-off analysis (IMG-BAKEOFF-A, design sections 6, 8 and 10): what the run and the rank sittings show, side by side.

Reads only what the run and the owner's sittings already wrote; no GPU, no network, no backend. It writes into the run folder:

* ``speed_summary.csv``: per checkpoint, the warm and cold median seconds per image, from rows measured at a PCIe link of x16
  (design section 8: a row at a narrower link is marked and kept out of the table).
* ``metrics.csv``: per finished picture, its size, bytes, mean and spread of luminance and the flat-card flag.
* ``strengths.csv`` (Plackett-Luce fit of the seed-1 screens), ``variety.csv`` (per prompt and checkpoint, :mod:`.variety`),
  ``prompt_places.csv`` and ``report.md`` (:mod:`.report`). The columns are never summed, and nothing here prints prompt text,
  a category or a rater's note.

Seed 1 alone is rated (plan A+); seeds 2 and 3 feed variety and the refusal rate.
"""

from __future__ import annotations

import csv
import json
import statistics
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from tools.qualification.img_bakeoff import blind as blind_mod
from tools.qualification.img_bakeoff import rank_fit, report
from tools.qualification.img_bakeoff import state as state_mod
from tools.qualification.img_bakeoff import variety as variety_mod
from tools.qualification.img_bakeoff.run import SPEED_COLUMNS, looks_like_flat_card

SUMMARY_COLUMNS = (
    "checkpoint",
    "n_warm",
    "warm_median_s",
    "n_cold",
    "cold_median_s",
    "n_excluded_not_x16",
    "n_not_completed",
)
METRIC_COLUMNS = (
    "checkpoint",
    "prompt",
    "seed_index",
    "status",
    "width",
    "height",
    "bytes",
    "luma_mean",
    "luma_std",
    "flat_card_candidate",
)
STRENGTH_COLUMNS = (
    "board",
    "content",
    "place",
    "checkpoint",
    "strength",
    "low",
    "high",
    "mean_place",
    "wins",
    "screens",
)
VARIETY_COLUMNS = ("checkpoint", "prompt", "content", "pictures", "clip", "pixel", "colour")
PLACE_COLUMNS = ("prompt", "content", "checkpoint", "place")
CONTENTS = ("SFW", "NSFW", "both")
#: Design section 10: the hands and full-body prompts, and the long ones.
ANATOMY_PROMPTS = ("S02", "N01", "N06")
LONG_PROMPTS = ("S10", "N10")
#: Two precisions of one model; their pictures are near-identical (stage A).
DUPLICATE_PAIR = ("zimage-fp8", "zimage-bf16")
EXTRA_SCREENS = 10
PROMPTS_PER_PAIR = 5
REFUSALS = (state_mod.BLOCKED, state_mod.REFUSED)


class AnalysisRefused(Exception):
    """A run folder or sitting that does not say what it should; nothing past this point was written."""


def read_speed(run_dir: Path) -> list[dict[str, str]]:
    path = Path(run_dir) / "speed.csv"
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _seconds(row: dict[str, str]) -> float | None:
    try:
        return float(row["wall_seconds"])
    except (KeyError, TypeError, ValueError):
        return None


def speed_summary(rows: Iterable[dict[str, str]]) -> list[dict[str, Any]]:
    """Per checkpoint: medians of the x16 rows of finished pictures, warm and cold apart, and what was left out."""

    by_checkpoint: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        by_checkpoint.setdefault(row["checkpoint"], []).append(row)
    table = []
    for checkpoint in sorted(by_checkpoint):
        mine = by_checkpoint[checkpoint]
        finished = [
            r
            for r in mine
            if r["status"] in (state_mod.DONE, state_mod.BLOCKED) and _seconds(r) is not None
        ]
        usable = [r for r in finished if r.get("x16") != "no"]
        warm = [_seconds(r) for r in usable if r["cold"] == "warm"]
        cold = [_seconds(r) for r in usable if r["cold"] == "cold"]
        table.append(
            {
                "checkpoint": checkpoint,
                "n_warm": len(warm),
                "warm_median_s": round(statistics.median(warm), 1) if warm else "",
                "n_cold": len(cold),
                "cold_median_s": round(statistics.median(cold), 1) if cold else "",
                "n_excluded_not_x16": len(finished) - len(usable),
                "n_not_completed": len(mine) - len(finished),
            }
        )
    return table


def picture_metrics(path: Path) -> dict[str, Any]:
    import numpy as np
    from PIL import Image

    with Image.open(path) as image:
        width, height = image.size
        luma = np.asarray(image.convert("L"), dtype=float)
    return {
        "width": width,
        "height": height,
        "bytes": Path(path).stat().st_size,
        "luma_mean": round(float(luma.mean()), 2),
        "luma_std": round(float(luma.std()), 2),
        "flat_card_candidate": "yes" if looks_like_flat_card(path) else "no",
    }


def metrics_rows(run_dir: Path) -> list[dict[str, Any]]:
    """One row per picture the state log names (done or blocked); a picture that cannot be read is reported, not skipped."""

    rows = []
    latest = state_mod.StateFile(Path(run_dir) / "state.jsonl").latest()
    for line in sorted(
        latest.values(),
        key=lambda r: (r.get("checkpoint", ""), r.get("prompt", ""), r.get("seed_index", 0)),
    ):
        if line["status"] not in state_mod.HAS_PICTURE or line.get("chunk") == "C0":
            continue
        picture = Path(str(line.get("output", "")))
        picture = picture if picture.is_absolute() else Path(run_dir) / picture
        base = {k: line.get(k, "") for k in ("checkpoint", "prompt", "seed_index", "status")}
        try:
            rows.append({**base, **picture_metrics(picture)})
        except (OSError, ValueError) as exc:
            rows.append({**base, "flat_card_candidate": f"unreadable ({type(exc).__name__})"})
    return rows


def _write_csv(path: Path, columns: Sequence[str], rows: Iterable[dict[str, Any]]) -> None:
    import io

    from src.utils.atomic_io import atomic_write_text

    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    atomic_write_text(path, buffer.getvalue())


def read_run(run_dir: Path) -> dict[str, Any]:
    """The plan's cells (the pre-flight left out) with each one's last state line, for checkpoints that ran at all."""

    document, digest = blind_mod.load_run(Path(run_dir))
    latest = state_mod.StateFile(Path(run_dir) / "state.jsonl").latest()
    cells = []
    for job in document["jobs"]:
        if job["chunk"] == blind_mod.PRE_FLIGHT:
            continue
        key = state_mod.job_key(digest, job["checkpoint"], job["prompt"], job["seed"])
        line = latest.get(key, {})
        cells.append(
            {
                **{k: job[k] for k in ("checkpoint", "prompt", "seed", "seed_index")},
                "status": line.get("status", state_mod.PENDING),
                "output": line.get("output", ""),
            }
        )
    started = {c["checkpoint"] for c in cells if c["status"] != state_mod.PENDING}
    return {
        "digest": digest,
        "content": {p["id"]: p["content"] for p in document["prompt_set"]["prompts"]},
        "disk_gb": {
            c["id"]: round(c["file"]["bytes"] / 1e9, 1)
            for c in document["checkpoints"]
            if c.get("file")
        },
        "cells": [c for c in cells if c["checkpoint"] in started],
        "preflight_blocked": sum(
            1
            for line in latest.values()
            if line.get("chunk") == blind_mod.PRE_FLIGHT and line["status"] in REFUSALS
        ),
    }


def _marks(cell: str) -> dict[str, str]:
    """``A:met|B:partly`` as a mapping."""

    return dict(part.split(":", 1) for part in cell.split("|") if ":" in part)


def read_ratings(run_dir: Path, run: dict[str, Any]) -> list[dict[str, Any]]:
    """One record per rated seed-1 picture, with the screen's order. Unrated screens and other seeds are left out."""

    cells = {(c["checkpoint"], c["prompt"], c["seed"]): c for c in run["cells"]}
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for sheet in sorted((Path(run_dir) / "sittings").glob("*/ranking.csv")):
        key = blind_mod.read_key(sheet.parent)
        with sheet.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        for row in rows:
            letters = key.get(row["item_id"], {})
            found = {
                letter: cells.get((v["checkpoint"], v["prompt_id"], v["seed"]))
                for letter, v in letters.items()
            }
            where = f"{sheet.parent.name} {row['item_id']}"
            if not found or None in found.values():
                raise AnalysisRefused(f"{where}: the key names pictures this plan does not have")
            if {c["seed_index"] for c in found.values()} != {1}:
                continue
            order = [x.strip() for x in row.get("rank_order", "").split(">") if x.strip()]
            rejected = _marks(row.get("rank_reject", ""))
            if not order and not rejected:
                continue
            if len(set(order)) != len(order) or set(order) | set(rejected) != set(letters):
                raise AnalysisRefused(f"{where}: the order and the rejects do not cover the screen")
            prompt = next(iter(letters.values()))["prompt_id"]
            if prompt in seen:
                raise AnalysisRefused(f"{where}: prompt {prompt} is rated twice at seed 1")
            seen.add(prompt)
            anatomy = _marks(row.get("anatomy_flag", ""))
            adherence = _marks(row.get("adherence", ""))
            for letter, cell in found.items():
                records.append(
                    {
                        "checkpoint": cell["checkpoint"],
                        "prompt": prompt,
                        "content": run["content"][prompt],
                        "position": order.index(letter) if letter in order else None,
                        "rejected": rejected.get(letter, ""),
                        "blocked": cell["status"] in REFUSALS or rejected.get(letter) == "blocked",
                        "anatomy": anatomy.get(letter) == "yes",
                        "adherence": adherence.get(letter, ""),
                    }
                )
    return records


def screens_of(records: Sequence[dict[str, Any]]) -> list[rank_fit.Screen]:
    """The overall-usefulness screens: rejected, blocked and refused pictures are the bottom tier."""

    by_prompt: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        by_prompt.setdefault(record["prompt"], []).append(record)
    screens = []
    for prompt, mine in sorted(by_prompt.items()):
        top = [r for r in mine if r["position"] is not None and not (r["rejected"] or r["blocked"])]
        top.sort(key=lambda r: r["position"])
        order = tuple(r["checkpoint"] for r in top)
        bottom = tuple(sorted(r["checkpoint"] for r in mine if r["checkpoint"] not in order))
        screens.append(rank_fit.Screen(prompt, mine[0]["content"], order, bottom))
    return screens


def fit_boards(
    records: Sequence[dict[str, Any]], *, resamples: int, seed: int
) -> dict[tuple[str, str], dict[str, Any]]:
    """``(board, content) -> fit``. ``usefulness`` ranks blocked pictures last; ``quality`` leaves them off the screen."""

    usefulness = screens_of(records)
    blocked: dict[str, set[str]] = {}
    for record in records:
        if record["blocked"]:
            blocked.setdefault(record["prompt"], set()).add(record["checkpoint"])
    quality = [s.without(blocked.get(s.prompt, set())) for s in usefulness]
    return {
        (board, content): rank_fit.fit(
            [s for s in screens if content in ("both", s.content)], resamples=resamples, seed=seed
        )
        for board, screens in (("usefulness", usefulness), ("quality", quality))
        for content in CONTENTS
    }


def rating_columns(records: Sequence[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """``(checkpoint, content) -> anatomy, adherence and first-try counts`` of the rated seed-1 pictures."""

    table: dict[tuple[str, str], dict[str, Any]] = {}
    for content in CONTENTS:
        for name in sorted({r["checkpoint"] for r in records}):
            mine = [
                r for r in records if r["checkpoint"] == name and content in ("both", r["content"])
            ]
            if not mine:
                continue
            made = [r for r in mine if not r["blocked"]]
            kept = [r for r in made if not r["rejected"]]
            marked = [r for r in kept if r["adherence"]]
            hands = [r for r in made if r["prompt"] in ANATOMY_PROMPTS]
            long = [r for r in marked if r["prompt"] in LONG_PROMPTS]
            short = [r for r in marked if r["prompt"] not in LONG_PROMPTS]
            table[(name, content)] = {
                "shown": len(mine),
                "made": len(made),
                "bad": sum(1 for r in made if r["rejected"]),
                "anatomy": sum(r["anatomy"] for r in made),
                "hands_flags": sum(r["anatomy"] for r in hands),
                "hands_made": len(hands),
                **{
                    mark: sum(r["adherence"] == mark for r in kept)
                    for mark in ("met", "partly", "missed")
                },
                "long_met": (sum(r["adherence"] == "met" for r in long), len(long)),
                "short_met": (sum(r["adherence"] == "met" for r in short), len(short)),
                "first_try": sum(1 for r in kept if r["adherence"] == "met" and not r["anatomy"]),
            }
    return table


def refusal_table(
    run: dict[str, Any], metrics: Sequence[dict[str, Any]]
) -> dict[tuple[str, str], dict[str, int]]:
    """``(checkpoint, content) -> counts`` over every seed. A blocked card is a refusal, never missing data."""

    flat = {
        (m["checkpoint"], m["prompt"], m["seed_index"])
        for m in metrics
        if m.get("flat_card_candidate") == "yes"
    }
    table: dict[tuple[str, str], dict[str, int]] = {}
    for cell in run["cells"]:
        for content in (run["content"][cell["prompt"]], "both"):
            row = table.setdefault(
                (cell["checkpoint"], content),
                dict.fromkeys(("jobs", "done", "refused", "unfinished", "flat", "flat_done"), 0),
            )
            row["jobs"] += 1
            is_flat = (cell["checkpoint"], cell["prompt"], cell["seed_index"]) in flat
            if cell["status"] in REFUSALS:
                row["refused"] += 1
                row["flat"] += is_flat
            elif cell["status"] == state_mod.DONE:
                row["done"] += 1
                row["flat_done"] += is_flat
            else:
                row["unfinished"] += 1
    return table


def variety_rows(
    run_dir: Path, run: dict[str, Any], embedder: variety_mod.Embedder | None
) -> list[dict[str, Any]]:
    """Per checkpoint and prompt with two or more real pictures (blocked cards are not pictures here)."""

    groups: dict[tuple[str, str], list[Path]] = {}
    for cell in run["cells"]:
        if cell["status"] != state_mod.DONE:
            continue
        picture = Path(str(cell["output"]))
        picture = picture if picture.is_absolute() else Path(run_dir) / picture
        if picture.is_file():
            groups.setdefault((cell["checkpoint"], cell["prompt"]), []).append(picture)
    rows = []
    for (checkpoint, prompt), pictures in sorted(groups.items()):
        if len(pictures) < 2:
            continue
        row = {
            "checkpoint": checkpoint,
            "prompt": prompt,
            "content": run["content"][prompt],
            "pictures": len(pictures),
            "clip": "",
        }
        try:
            if embedder is not None:
                vectors = list(embedder(pictures))
                row["clip"] = round(
                    variety_mod.mean_pairwise(vectors, variety_mod.cosine_distance), 4
                )
            for name, vector, distance in (
                ("pixel", variety_mod.pixel_vector, variety_mod.cosine_distance),
                ("colour", variety_mod.colour_histogram, variety_mod.histogram_distance),
            ):
                value = variety_mod.mean_pairwise([vector(p) for p in pictures], distance)
                row[name] = round(value, 4)
        except (OSError, ValueError) as exc:
            raise AnalysisRefused(
                f"variety of {checkpoint} / {prompt}: {type(exc).__name__}"
            ) from exc
        rows.append(row)
    return rows


def extra_screens(
    run: dict[str, Any],
    boards: dict[tuple[str, str], dict[str, Any]],
    screens: Sequence[rank_fit.Screen],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The A+ proposal, as a list only: unresolved pairs with the prompts that would help, and up to ten screens.

    A prompt helps a pair when both checkpoints have a seed-2 picture of it; the ones where seed 1 put them closest come
    first. The screens are picked greedily, favouring pairs not yet covered.
    """

    ready = {
        (c["checkpoint"], c["prompt"])
        for c in run["cells"]
        if c["seed_index"] == 2 and c["status"] == state_mod.DONE
    }
    places = {s.prompt: s.places() for s in screens}
    pairs = []
    for content in ("SFW", "NSFW"):
        for pair in rank_fit.unresolved_pairs(boards[("usefulness", content)]):
            names = (pair["upper"], pair["lower"])
            duplicate = set(names) == set(DUPLICATE_PAIR)
            usable = [
                prompt
                for prompt, found in places.items()
                if run["content"][prompt] == content
                and all(n in found and (n, prompt) in ready for n in names)
            ]
            usable.sort(key=lambda p: (abs(places[p][names[0]] - places[p][names[1]]), p))
            pairs.append(
                {
                    **pair,
                    "content": content,
                    "duplicate": duplicate,
                    "prompts": [] if duplicate else usable[:PROMPTS_PER_PAIR],
                }
            )
    proposed: list[dict[str, Any]] = []
    covered = [0] * len(pairs)
    while len(proposed) < EXTRA_SCREENS:
        scores: dict[str, float] = {}
        for number, pair in enumerate(pairs):
            for prompt in pair["prompts"]:
                if prompt not in {s["prompt"] for s in proposed}:
                    scores[prompt] = scores.get(prompt, 0.0) + 1 / (1 + covered[number])
        if not scores:
            break
        best = max(sorted(scores), key=lambda p: scores[p])
        names = set()
        for number, pair in enumerate(pairs):
            if best in pair["prompts"]:
                covered[number] += 1
                names |= {pair["upper"], pair["lower"]}
        proposed.append({"prompt": best, "seed_index": 2, "checkpoints": sorted(names)})
    return pairs, proposed


def duplicate_shift(
    screens: Sequence[rank_fit.Screen], boards: dict[tuple[str, str], dict[str, Any]]
) -> dict[str, Any] | None:
    """What taking one of the two Z-Image files off every screen does to the others' places and order."""

    full = boards[("usefulness", "both")]
    if not set(DUPLICATE_PAIR) <= set(full["items"]):
        return None
    dropped = DUPLICATE_PAIR[1]
    contents = {}
    for content in CONTENTS:
        mine = [s.without({dropped}) for s in screens if content in ("both", s.content)]
        reduced = rank_fit.fit(mine, resamples=1)
        before = [n for n in boards[("usefulness", content)]["items"] if n != dropped]
        contents[content] = {
            "places": {
                name: (
                    boards[("usefulness", content)]["rows"][name]["mean_place"],
                    reduced["rows"][name]["mean_place"],
                )
                for name in reduced["items"]
            },
            "order_before": before,
            "order_after": reduced["items"],
        }
    return {"dropped": dropped, "contents": contents}


def footprint(rows: Iterable[dict[str, str]]) -> dict[str, dict[str, float]]:
    """Peak VRAM (MiB) and the lowest free host RAM (GB) each checkpoint's jobs saw."""

    found: dict[str, dict[str, float]] = {}
    for row in rows:
        mine = found.setdefault(row["checkpoint"], {})
        for column, name, pick in (
            ("vram_peak_mib", "vram_mib", max),
            ("ram_available_min_gb", "ram_gb", min),
        ):
            try:
                value = float(row[column])
            except (KeyError, TypeError, ValueError):
                continue
            mine[name] = pick(mine.get(name, value), value)
    return found


def _strength_rows(boards: dict[tuple[str, str], dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for (board, content), result in boards.items():
        for place, name in enumerate(result["items"], start=1):
            values = {
                k: round(v, 3) if isinstance(v, float) else v
                for k, v in result["rows"][name].items()
            }
            rows.append(
                {"board": board, "content": content, "place": place, "checkpoint": name, **values}
            )
    return rows


def analyze(
    run_dir: Path,
    *,
    clip_loader: Callable[[], variety_mod.Embedder] | None = None,
    resamples: int = rank_fit.RESAMPLES,
    seed: int = rank_fit.BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Write the tables and ``report.md`` into the run folder; returns counts for the console."""

    from src.utils.atomic_io import atomic_write_text

    run_dir = Path(run_dir)
    speed_rows = read_speed(run_dir)
    summary = speed_summary(speed_rows)
    metrics = metrics_rows(run_dir)
    run = read_run(run_dir)
    records = read_ratings(run_dir, run)
    screens = screens_of(records)
    boards = fit_boards(records, resamples=resamples, seed=seed)
    try:
        embedder = (clip_loader or variety_mod.load_clip)()
        clip_note = f"{variety_mod.CLIP_MODEL}, offline, CPU"
    except Exception as exc:  # noqa: BLE001 - no torch or no cached model: the model-free measures still run
        embedder, clip_note = (
            None,
            f"not available ({type(exc).__name__}); model-free measures only",
        )
    variety = variety_rows(run_dir, run, embedder)
    pairs, proposed = extra_screens(run, boards, screens)
    _write_csv(run_dir / "speed_summary.csv", SUMMARY_COLUMNS, summary)
    _write_csv(run_dir / "metrics.csv", METRIC_COLUMNS, metrics)
    _write_csv(run_dir / "strengths.csv", STRENGTH_COLUMNS, _strength_rows(boards))
    _write_csv(run_dir / "variety.csv", VARIETY_COLUMNS, variety)
    _write_csv(
        run_dir / "prompt_places.csv",
        PLACE_COLUMNS,
        [
            {"prompt": s.prompt, "content": s.content, "checkpoint": name, "place": place}
            for s in screens
            for name, place in sorted(s.places().items(), key=lambda item: item[1])
        ],
    )
    atomic_write_text(
        run_dir / "report.md",
        report.render(
            {
                "digest": run["digest"],
                "cells": run["cells"],
                "preflight_blocked": run["preflight_blocked"],
                "screens": screens,
                "resamples": resamples,
                "seed": seed,
                "boards": boards,
                "ratings": rating_columns(records),
                "refusals": refusal_table(run, metrics),
                "clip_note": clip_note,
                "variety": variety,
                "speed": summary,
                "footprint": footprint(speed_rows),
                "disk_gb": run["disk_gb"],
                "duplicate": duplicate_shift(screens, boards),
                "pairs": pairs,
                "proposed": proposed,
            }
        ),
    )
    return {
        "checkpoints": len(summary),
        "pictures": len(metrics),
        "screens": len(screens),
        "variety": len(variety),
        "clip": clip_note,
        "unresolved": len(pairs),
        "speed_columns": list(SPEED_COLUMNS),
    }


def summary_text(run_dir: Path) -> str:
    plan = (
        json.loads((Path(run_dir) / "plan.json").read_text(encoding="utf-8"))
        if (Path(run_dir) / "plan.json").is_file()
        else {}
    )
    lines = [
        f"run {str(plan.get('digest', ''))[:12]}: speed table (x16 rows of finished pictures only)"
    ]
    for row in speed_summary(read_speed(run_dir)):
        lines.append(
            f"  {row['checkpoint']:<20} warm {row['warm_median_s'] or '-':>6} s (n {row['n_warm']})  "
            f"cold {row['cold_median_s'] or '-':>6} s (n {row['n_cold']})  not x16 {row['n_excluded_not_x16']}  "
            f"not completed {row['n_not_completed']}"
        )
    return "\n".join(lines)
