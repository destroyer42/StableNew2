"""The training folder of a character's kept pictures (CHAR-TRAIN-3B2): asked for, written, checked and marked.

A press only writes the wish into the run (``asked``). The background pass writes the folder, checks it and marks it
``ready`` or ``not_ready``. After a stop in between the wish is still there and is done again in a new folder, so no
older folder is ever written over. At 50 kept in the right mix the app asks for the first full export by itself.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.characters.dataset.export import export_dataset, verify_dataset
from src.characters.dataset.plan import PlanRefused
from src.characters.picture_rows import KEEPS_EARLY, KEEPS_NEEDED, count, items_of
from src.characters.picture_set import PictureSet, picture_set
from src.characters.step_runs import StepRefused, StepRun, StepRunStore

ASKED, READY, NOT_READY = "asked", "ready", "not_ready"
#: One of five kept pictures is held out: 40 to train and 10 to test at 50 kept.
HELD_OUT_PART = 5
FOLDER = "exports"
_SHOWN = 5


def _ids(now: PictureSet) -> list[str]:
    return [item["id"] for item in now.kept]


def _set(run: StepRun) -> PictureSet:
    return picture_set(run.inputs.plan, run.rows)


def _asked(run: StepRun) -> Mapping[str, Any] | None:
    return next((one for one in run.exports if one["state"] == ASKED), None)


def due(run: StepRun) -> bool:
    """A folder is asked for, or the set reached its goal and has had no full export yet."""

    if _asked(run) is not None:
        return True
    if count(run.rows).kept < KEEPS_NEEDED or any(not one["early"] for one in run.exports):
        return False
    return _set(run).ready


def require_files(run: StepRun) -> None:
    gone = [key for key in _ids(_set(run)) if not Path(run.rows[key]["file"]).is_file()]
    if gone:
        raise StepRefused(f"These kept pictures are gone from the disk: {', '.join(gone)}.")


def ask(runs: StepRunStore, run: StepRun) -> StepRun:
    """Write the wish into the run. Refused when there is one already, or when nothing changed since the last folder."""

    def change(stored: StepRun) -> Sequence[Mapping[str, Any]]:
        if _asked(stored) is not None:
            raise StepRefused("The training folder is being made already.")
        now = _set(stored)
        may, text = offer(stored, now)
        if not may:
            raise StepRefused(text or f"A training folder needs {KEEPS_EARLY} kept pictures.")
        entry = {
            "id": f"export-{len(stored.exports) + 1:04d}",
            "state": ASKED,
            "early": not now.ready,
            "pictures": _ids(now),
            "warnings": list(now.warnings),
        }
        return [*stored.exports, entry]

    return runs.change_exports(run.character_id, run.step, run.run_id, change)


def write(runs: StepRunStore, home: Path, run: StepRun) -> StepRun:
    """Write and check the folder that is asked for. Only the background pass calls this, one at a time."""

    if _asked(run) is None:
        run = ask(runs, run)
    entry = _asked(run)
    assert entry is not None
    root = home / "steps" / run.step / run.run_id / FOLDER
    folder, again = root / entry["id"], 1
    while folder.exists():  # left by a stop
        again += 1
        folder = root / f"{entry['id']}-{again}"
    done: dict[str, Any] = {"folder": folder.name, "state": NOT_READY, "problem": ""}
    try:
        manifest = _write(run, entry, folder)
        done["held_out"] = len(manifest["held_out"])
        verify_dataset(folder)
        done["state"] = READY
    except (PlanRefused, StepRefused) as error:
        done["problem"] = str(error).replace(str(folder), "the folder")
    except OSError as error:
        done["problem"] = f"The folder could not be written ({error.strerror or 'disk error'})."

    def change(stored: StepRun) -> Sequence[Mapping[str, Any]]:
        return [{**one, **done} if one["id"] == entry["id"] else one for one in stored.exports]

    return runs.change_exports(run.character_id, run.step, run.run_id, change)


def _write(run: StepRun, entry: Mapping[str, Any], folder: Path) -> dict[str, Any]:
    require_files(run)
    items = {item["id"]: item for item in items_of(run.inputs.plan["items"], run.rows)}
    chosen = [items[key] for key in entry["pictures"]]
    rows = {item["id"]: run.rows[item["id"]] for item in chosen}
    culled = {
        "kept": [
            {**{key: item[key] for key in ("id", "framing", "bucket")}, "score": row.get("score")}
            for item, row in zip(chosen, rows.values(), strict=True)
        ],
        "balance_problems": entry["warnings"],
        "thresholds": {},  # the owner kept these; no score did
        "picture_sha256": {key: row["sha256"] for key, row in rows.items()},
    }
    return export_dataset(
        {**run.inputs.plan, "items": list(items.values())},
        culled,
        {key: Path(row["file"]) for key, row in rows.items()},
        folder,
        held_out=len(chosen) // HELD_OUT_PART,
        allow_unbalanced=True,
        jobs={key: str(row["job"]) for key, row in rows.items()},
    )


def newest_ready(home: Path, run: StepRun) -> Path | None:
    for one in reversed(run.exports):
        if one["state"] == READY:
            return home / "steps" / run.step / run.run_id / FOLDER / str(one["folder"])
    return None


# ------------------------------------------------------------------ the words of both screens


def offer(run: StepRun, now: PictureSet) -> tuple[bool, str]:
    """Whether a folder can be asked for now, and what the button does or why there is none."""

    kept = len(now.kept)
    if kept < KEEPS_EARLY:
        return False, f"From {KEEPS_EARLY} kept pictures you can make the training folder early."
    if _asked(run) is not None:
        return False, "The training folder is being made and checked."
    last = run.exports[-1] if run.exports else None
    if last and last["state"] == READY and last["pictures"] == _ids(now):
        return False, ""
    held = kept // HELD_OUT_PART
    text = (
        f"Copies the {kept} kept pictures with their captions to a new folder and checks it: {kept - held} to train "
        f"and {held} held out for the test. The pictures themselves stay as they are."
    )
    if kept < KEEPS_NEEDED:
        text += (
            f" This is early: {KEEPS_NEEDED} are better. With fewer pictures the LoRA is weaker and copies more of "
            "the clothes and places."
        )
    elif not now.ready:
        text += " The mix is not right yet: the LoRA will be weaker at the framing that is short."
    return True, text


def shown(run: StepRun) -> list[dict[str, str]]:
    """The newest folders first. The name is the folder's; no path."""

    lines = []
    for one in list(reversed(run.exports))[:_SHOWN]:
        kept = len(one["pictures"])
        early = ", early" if one["early"] else ""
        name = str(one.get("folder") or one["id"])
        if one["state"] == ASKED:
            text = f"{name}: being made from {kept} pictures{early}."
        elif one["state"] == READY:
            held = int(one["held_out"])
            text = f"{name}: ready and checked{early}. {kept - held} pictures to train, {held} held out."
        else:
            text = f"{name}: not ready{early}. {one['problem']}"[:400]
        lines.append({"id": str(one["id"]), "state": str(one["state"]), "text": text})
    return lines


__all__ = [
    "ASKED",
    "NOT_READY",
    "READY",
    "ask",
    "due",
    "newest_ready",
    "offer",
    "require_files",
    "shown",
    "write",
]
