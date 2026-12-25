"""MATRIX-M7: finished cells as blind To Rate sittings, and the owner's verdicts back to the cells.

``make_sittings`` takes the ``ran_pass`` cells of a run folder that no sitting covers yet.  Cells with the same feature and
medium are compared as A and B, a cell without a partner is judged alone.  Which cells meet, the side each gets and the
order of the items come from the plan digest and a seed.  The set that is registered holds only neutral ids, neutral file
names, the request text and the source picture a cell started from; which cell is which is in ``sitting_keys/<id>.json`` of the run folder, which no registered file
names.  Registration is the product's own, after its set checks (``register_checked``).

``read_verdicts`` appends one line per judged cell to ``verdicts.jsonl``, only for a completely answered sitting.
``owner_states`` applies the ledger's own usable-bar functions to them; nothing here writes the ledger.
"""

from __future__ import annotations

import hashlib
import random
import re
import shutil
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tools.matrix import jsonl
from tools.matrix.checks import RAN_PASS
from tools.matrix.intent import edit_pictures, pattern_png
from tools.matrix.rating_adapter import (
    MAX_ITEMS,
    SCHEMA,
    VERDICTS,
    OutcomeRefused,
    one_line,
    register_checked,
    sitting_outcome,
    validate_spec,
)
from tools.matrix.readback import RESULTS_FILE, latest_results, load_results
from tools.qualification.system840 import ledger
from tools.qualification.system840.record import RecordRefused, run_evidence
from tools.rating_inbox import write_sidecar

VERDICTS_FILE = "verdicts.jsonl"
SITTINGS_DIR = "sittings"
KEYS_DIR = "sitting_keys"
DEFAULT_SIZE = 20
RATED_BY = "owner"
_VIDEO = frozenset({".mp4", ".webm", ".mov", ".mkv", ".avi", ".gif"})
_COMMIT = re.compile(r"[0-9a-f]{7,40}")
_PAIR_HELP = (
    "A and B were made from the same request, in a mixed order. Judge each one, then say which is better. "
    "Pass: good. Keep: good enough to use. Fail: not usable."
)
_SINGLE_HELP = "Judge each one. Pass: good. Keep: good enough to use. Fail: not usable."


class SittingError(ValueError):
    """The request cannot be carried out; nothing was written."""


def runs_by_cell(run_dir: Path) -> dict[str, dict[str, Any]]:
    """The record the report shows for each cell: a later tier of the same cell replaces the earlier one."""

    rows = latest_results(load_results(run_dir / RESULTS_FILE))
    return {cell: dict(record) for (cell, _tier), record in rows.items()}


# -- out ------------------------------------------------------------------------------------------------------------


def _key_path(run_dir: Path, key: Mapping[str, Any]) -> Path:
    return run_dir / KEYS_DIR / f"{key['sitting_id']}.json"


def _keys(run_dir: Path) -> list[dict[str, Any]]:
    return [jsonl.read_json(p, dict) for p in sorted((run_dir / KEYS_DIR).glob("*.json"))]


def _read_set(run_dir: Path, sitting_id: str) -> dict[str, Any]:
    path = run_dir / SITTINGS_DIR / sitting_id / "rating_set.json"
    if not path.is_file():
        raise SittingError(f"{path} is missing, but its key is still there")
    return jsonl.read_json(path, dict)


def _request(cell: Mapping[str, Any]) -> str:
    """What was asked for, unless the words themselves name the model or the feature."""

    intent = cell.get("intent") or {}
    text = one_line(intent.get("prompt") or (intent.get("fields") or {}).get("prompt") or "", 1000)
    names = [
        cell.get("family"),
        cell.get("feature"),
        intent.get("workflow_id"),
        Path(str(intent.get("model") or "")).stem,
        (intent.get("lora") or {}).get("name"),
    ]
    return "" if any(n and str(n).lower() in text.lower() for n in names) else text


def _source_pictures() -> dict[str, bytes]:
    """By hash, the pictures a cell can start from: the matrix generates each of them, so they can be made again."""

    pictures = (pattern_png(), edit_pictures()["source"])
    return {hashlib.sha256(data).hexdigest(): data for data in pictures}


def _source_sha(cell: Mapping[str, Any]) -> str:
    """The hash of the picture an edit, image-to-image or image-to-video cell started from, else empty."""

    intent = cell.get("intent") or {}
    for block in (intent.get("edit"), intent.get("img2img"), intent):
        sha = str((block or {}).get("source_sha256") or "")
        if sha:
            return sha if sha in _source_pictures() else ""
    return ""


def _candidates(
    run_dir: Path, covered: set[str]
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    planned = {
        (c["cell"], c["tier"]): c for c in jsonl.read_json(run_dir / "cells.json", dict).values()
    }
    ready: list[dict[str, Any]] = []
    left_out: list[dict[str, str]] = []
    for name, record in sorted(runs_by_cell(run_dir).items()):
        why = ""
        job = str((record.get("job_ids") or [""])[0])
        path = str((record.get("artifacts") or [{}])[0].get("path") or "")
        if record.get("state") != RAN_PASS:
            why = f"its last run is {record.get('state')}"
        elif not job:
            why = "its result names no job"
        elif job in covered:
            why = "already in a sitting"
        elif not path or not Path(path).is_file():
            why = "its output file is gone"
        if why:
            left_out.append({"cell": name, "why": why})
            continue
        cell = planned.get((name, record["tier"]), {})
        source_sha = _source_sha(cell)
        ready.append(
            {
                "cell": name,
                "tier": record["tier"],
                "job_id": job,
                "source": path,
                "group": (
                    str(record.get("feature") or ""),
                    Path(path).suffix.lower() in _VIDEO,
                    source_sha,  # cells meet only when they started alike: a source never tells the sides apart
                ),
                "source_sha": source_sha,
                "request": _request(cell),
            }
        )
    return ready, left_out


def _question(criterion_id: str, label: str, options: Iterable[tuple[str, str]]) -> dict[str, Any]:
    return {
        "criterion_id": criterion_id,
        "label": label,
        "type": "enum",
        "required": True,
        "options": [{"value": value, "label": text} for value, text in options],
    }


def _criteria(paired: bool) -> list[dict[str, Any]]:
    answers = [(value, value.capitalize()) for value in VERDICTS]
    if not paired:
        return [_question("verdict_a", "Is it good enough?", answers)]
    return [
        _question("verdict_a", "Is A good enough?", answers),
        _question("verdict_b", "Is B good enough?", answers),
        _question("better", "Which is better?", [("A", "A"), ("B", "B"), ("tie", "Tie")]),
    ]


def _build(
    run_dir: Path, digest: str, seed: int, groups: Sequence[Sequence[dict[str, Any]]], title: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """One sitting and its key.  ``groups`` holds one or two cells per item, already in A, B order."""

    jobs = sorted(side["job_id"] for group in groups for side in group)
    # A hash: the id says nothing about the cells, and the same cells and seed always give the same one.
    seal = hashlib.sha256("|".join([digest, str(seed), *jobs]).encode()).hexdigest()[:12]
    sitting_id = f"blind-{seal}"
    paired = len(groups[0]) == 2
    items: list[dict[str, Any]] = []
    key: dict[str, dict[str, str]] = {}
    sides_of: dict[str, dict[str, dict[str, str]]] = {}
    references: dict[str, str] = {}
    for number, group in enumerate(groups, start=1):
        item_id = f"i{number:02d}"
        clips = []
        sides = {}
        for letter, side in zip("AB", group, strict=False):
            name = f"{item_id}-{letter}{Path(side['source']).suffix.lower()}"
            clips.append({"clip_id": letter, "label": letter, "path": name})
            sides[letter] = {k: side[k] for k in ("cell", "tier", "job_id", "source")}
        item: dict[str, Any] = {"item_id": item_id, "clips": clips}
        asked = {side["request"] for side in group}
        if len(asked) == 1 and "" not in asked:
            item["context"] = f"Asked for: {asked.pop()}"
        if group[0]["source_sha"]:
            item["reference"] = f"{item_id}-source.png"
            references[item["reference"]] = group[0]["source_sha"]
        items.append(item)
        sides_of[item_id] = sides
        key[item_id] = {letter: side["cell"] for letter, side in sides.items()}
    spec = {
        "schema": SCHEMA,
        "task_id": sitting_id,
        "title": title,
        "kind": "choice",
        "instructions": _PAIR_HELP if paired else _SINGLE_HELP,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "root": str(run_dir / SITTINGS_DIR / sitting_id),
        "criteria": _criteria(paired),
        "items": items,
        "result": {"adapter": "answer_file", "path": "answers.json"},
    }
    validate_spec(spec)
    return spec, {
        "sitting_id": sitting_id,
        "seed": seed,
        "registered": False,
        "key": key,
        "sides": sides_of,
        "references": references,
    }


def _plan_sittings(
    run_dir: Path, digest: str, seed: int, size: int, cells: Sequence[dict[str, Any]]
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    rng = random.Random(f"{digest}|{seed}")
    grouped: dict[tuple[str, bool, str], list[dict[str, Any]]] = {}
    for cell in cells:
        grouped.setdefault(cell["group"], []).append(cell)
    pairs: list[list[dict[str, Any]]] = []
    singles: list[list[dict[str, Any]]] = []
    for name in sorted(grouped):
        members = grouped[name]
        rng.shuffle(members)
        for start in range(0, len(members), 2):
            group = members[start : start + 2]
            (pairs if len(group) == 2 else singles).append(group)
    built = []
    for groups, what in ((pairs, "Blind comparison"), (singles, "Blind check")):
        rng.shuffle(groups)
        parts = [groups[start : start + size] for start in range(0, len(groups), size)]
        for number, part in enumerate(parts, start=1):
            title = what + (f", part {number} of {len(parts)}" if len(parts) > 1 else "")
            built.append(_build(run_dir, digest, seed, part, title))
    return built


def make_sittings(
    run_dir: Path,
    rating_folder: Path,
    *,
    seed: int = 0,
    size: int = DEFAULT_SIZE,
    dry_run: bool = False,
    near_identical: str = "",
) -> dict[str, Any]:
    """Register what is not registered yet.  Returns the sittings (as registered) and the cells left out."""

    if not 1 <= size <= MAX_ITEMS:
        raise SittingError(f"a sitting has 1 to {MAX_ITEMS} items, not {size}")
    run_dir = Path(run_dir).resolve()
    known = _keys(run_dir)
    covered = {
        side["job_id"]
        for key in known
        for sides in key["sides"].values()
        for side in sides.values()
    }
    digest = jsonl.read_json(run_dir / "plan.json", dict)["digest"]
    cells, left_out = _candidates(run_dir, covered)
    # A crash between the key and the registration leaves a set to finish.
    todo = [(_read_set(run_dir, k["sitting_id"]), k) for k in known if not k["registered"]]
    new = _plan_sittings(run_dir, digest, seed, size, cells)
    if not dry_run:
        for spec, key in new:
            root = Path(spec["root"])
            root.mkdir(parents=True, exist_ok=True)
            for item in spec["items"]:
                for clip in item["clips"]:
                    source = key["sides"][item["item_id"]][clip["clip_id"]]["source"]
                    shutil.copyfile(source, root / clip["path"])
            for name, sha in key["references"].items():
                (root / name).write_bytes(_source_pictures()[sha])
            jsonl.write_json(root / "rating_set.json", spec)
            jsonl.write_json(_key_path(run_dir, key), key)
        for spec, key in [*todo, *new]:
            # A pair whose two cells asked for different things has no one request to show.
            bare = any(not item.get("context") for item in spec["items"])
            register_checked(
                spec,
                rating_folder,
                on_purpose="none",
                no_prompt="some items have no single request behind them" if bare else "",
                near_identical=near_identical,
            )
            write_sidecar(
                rating_folder,
                spec["task_id"],
                key_file=_key_path(run_dir, key),
                package="MATRIX",
                score_command=f'python -m tools.matrix verdicts --run-dir "{run_dir}"',
            )
            jsonl.write_json(_key_path(run_dir, key), {**key, "registered": True})
    return {"sittings": [spec for spec, _key in [*todo, *new]], "left_out": left_out}


# -- back -----------------------------------------------------------------------------------------------------------


def load_verdicts(run_dir: Path) -> list[dict[str, Any]]:
    """The last line per sitting and job (a line is repeated only to add or correct the app's commit)."""

    needed = ("cell", "tier", "job_id", "sitting_id", "date")
    rows = jsonl.read_lines(
        run_dir / VERDICTS_FILE,
        lambda line: all(line.get(k) for k in needed) and line.get("verdict") in VERDICTS,
    )
    return list({(r["sitting_id"], r["job_id"]): r for r in rows}.values())


def _answers(run_dir: Path, sitting_id: str) -> tuple[dict[str, dict[str, str]], str]:
    """The answers of a completely answered sitting and their local date; ``OutcomeRefused`` for anything less."""

    spec = validate_spec(_read_set(run_dir, sitting_id))
    sitting_outcome(spec)  # the product's own test that every required answer is there and valid
    document = jsonl.read_json(spec.result_path("path"), dict)
    try:
        when = datetime.fromisoformat(str(document["answered_at"]))
    except (KeyError, ValueError):
        raise OutcomeRefused("the answer file does not say when it was answered") from None
    day = when.astimezone().date().isoformat()
    return {a["item_id"]: a["values"] for a in document["answers"]}, day


def read_verdicts(run_dir: Path, app_commit: str = "") -> dict[str, Any]:
    """Append the verdicts of every answered sitting.  Returns the lines added and why other sittings gave none."""

    if app_commit and not _COMMIT.fullmatch(app_commit):
        raise SittingError("--app-commit is the commit the app ran at: 7 to 40 of 0-9 and a-f")
    run_dir = Path(run_dir).resolve()
    known = {(v["sitting_id"], v["job_id"]): v for v in load_verdicts(run_dir)}
    records = _records_by_job(run_dir)
    lines: list[dict[str, Any]] = []
    waiting: dict[str, str] = {}
    for key in _keys(run_dir):
        sitting_id = key["sitting_id"]
        try:
            answers, day = _answers(run_dir, sitting_id)
        except OutcomeRefused as error:
            waiting[sitting_id] = str(error)
            continue
        for item_id, sides in key["sides"].items():
            values = answers[item_id]
            for letter, side in sides.items():
                old = known.get((sitting_id, side["job_id"]))
                recorded = records.get(str(side["job_id"]), {}).get("app_commit")
                commit = recorded or app_commit or (old or {}).get("app_commit", "")
                if old and old.get("app_commit", "") == commit:
                    continue
                line = {
                    **{k: side[k] for k in ("cell", "tier", "job_id")},
                    "sitting_id": sitting_id,
                    "item_id": item_id,
                    "date": day,
                    "verdict": values[f"verdict_{letter.lower()}"],
                    "rated_by": RATED_BY,
                    "app_commit": commit,
                }
                if len(sides) == 2:
                    better = values["better"]
                    line["compared_with"] = sides["B" if letter == "A" else "A"]["cell"]
                    line["comparison"] = (
                        "tie" if better == "tie" else "better" if better == letter else "worse"
                    )
                lines.append(line)
    for line in lines:
        jsonl.append_line(run_dir / VERDICTS_FILE, line)
    return {"added": lines, "waiting": waiting}


# -- the usable bar -------------------------------------------------------------------------------------------------


def _run_item(
    line: Mapping[str, Any], record: Mapping[str, Any] | None
) -> tuple[dict[str, Any] | None, str]:
    """The judged run as ledger evidence, or ``None`` and what is missing."""

    if record is None or record.get("state") != RAN_PASS:
        return None, "the judged run has no passing result"
    peaks = record.get("peaks")
    figures: dict[str, float] = {}
    missing = []
    for name, text in (("peak_vram_mib", "VRAM peak"), ("peak_ram_mib", "host RAM peak")):
        value = peaks.get(name) if isinstance(peaks, Mapping) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            figures[name] = round(value / 1024, 2)
        else:
            missing.append(text)
    if missing:
        return None, f"not recorded for the run: {' and '.join(missing)}"
    if not line.get("app_commit"):
        return None, "the app's commit for the run is not given (verdicts --app-commit)"
    try:
        item = run_evidence(
            claim=f"Matrix cell {line['cell']} ({line['tier']}) ran on the queue; machine-wide peaks",
            source=f"job:{line['job_id']}",
            exact_source=line["app_commit"],
            on=line["date"],
            vram_peak_gb=figures["peak_vram_mib"],
            ram_peak_gb=figures["peak_ram_mib"],
            applies_to={},
        )
    except RecordRefused as error:
        return None, str(error)
    return item, ""


def _records_by_job(run_dir: Path) -> dict[str, dict[str, Any]]:
    return {str(j): r for r in load_results(run_dir / RESULTS_FILE) for j in r.get("job_ids") or ()}


def _rating(line: Mapping[str, Any]) -> dict[str, Any]:
    kept = {k: line.get(k) for k in ("date", "verdict", "rated_by", "sitting_id")}
    return {"kind": "owner_rating", **kept}


def owner_states(run_dir: Path) -> dict[str, dict[str, Any]]:
    """Per judged cell: the deciding verdict, its sitting and date, and whether the cell meets the usable bar."""

    by_job = _records_by_job(run_dir)
    current = runs_by_cell(run_dir)
    by_cell: dict[str, list[dict[str, Any]]] = {}
    for line in load_verdicts(run_dir):
        by_cell.setdefault(line["cell"], []).append(line)
    states = {}
    for cell, lines in by_cell.items():
        newest = max(line["date"] for line in lines)
        deciding = [line for line in lines if line["date"] == newest]
        shown = next((x for x in deciding if x["verdict"] == "FAIL"), deciding[-1])
        validated, why = False, ""
        if not ledger.latest_rating_passes([_rating(x) for x in lines]):
            why = f"the owner's newest verdict is {shown['verdict']}"
        elif current.get(cell, {}).get("state") != RAN_PASS:
            why = "the cell's last run did not pass its checks"
        else:
            for line in deciding:
                item, why = _run_item(line, by_job.get(line["job_id"]))
                if item is not None and ledger.is_canonical_run(item):
                    shown, validated, why = line, True, ""
                    break
        states[cell] = {
            **{k: shown.get(k) for k in ("verdict", "sitting_id", "date", "job_id")},
            **{k: shown[k] for k in ("compared_with", "comparison") if k in shown},
            "validated": validated,
            "why": why,
        }
    return states


def ledger_lines(run_dir: Path) -> list[str]:
    """The ``system840`` commands a person may run for the judged cells that name a ledger row.  Nothing runs them."""

    ids = {
        (c["cell"], c["tier"]): c.get("ledger_ids") or ()
        for c in jsonl.read_json(run_dir / "cells.json", dict).values()
    }
    by_job = _records_by_job(run_dir)
    head = "python -m tools.qualification.system840"
    found = []
    for line in load_verdicts(run_dir):
        item, _why = _run_item(line, by_job.get(line["job_id"]))
        for row in ids.get((line["cell"], line["tier"]), ()):
            if item is not None:
                peaks = item["peaks"]
                found.append(
                    f'{head} record-run --capability "{row}" --claim "{item["claim"]}" --source "{item["source"]}" '
                    f"--exact-source {item['exact_source']} --date {item['date']} "
                    f"--vram-gb {peaks['vram_peak_gb']} --ram-peak-gb {peaks['ram_peak_gb']}"
                )
            found.append(
                f'{head} record-outcome --capability "{row}" --sitting {line["sitting_id"]} '
                f"--verdict {line['verdict']} --rated-by {line['rated_by']} --date {line['date']} "
                f'--claim "Blind matrix sitting: {line["cell"]} ({line["tier"]})"'
            )
    return found
