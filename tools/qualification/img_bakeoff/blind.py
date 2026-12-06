"""Blind rank sittings from a finished (or part-finished) run: one prompt and one seed per screen, every checkpoint's picture on it.

Reads ``plan.json`` and ``state.jsonl`` of a run folder plus the private prompt set (for the "What was asked" text and the
checklist), and writes, for each sitting, a folder holding exactly::

    ranking_items.json   {"schema": "stablenew.img-bakeoff.ranking-items/1", "items": [{"item_id": "s01", "title": "...",
                          "context": "...", "checklist": ["..."], "clips": [{"clip_id": "A", "path": "results/s01_A.png"}]}]}
    ranking_key.json     {"schema": "stablenew.img-bakeoff.ranking-key/1",
                          "items": {"s01": {"A": {"checkpoint": "...", "prompt_id": "S01", "seed": 123}}}}
    results/             the pictures, re-saved from their pixels (no PNG text, EXIF or file name), letters shuffled per screen

The phone builder of RG-RANK reads the first file for the phone and keeps the second on the PC. SFW and NSFW are separate
sittings of at most ``per_sitting`` screens. A picture that is a blocked card is a picture like any other; a job that was refused
or failed has no picture, so its clip is a plain placeholder card: it is a rateable result (reject), never a missing one. A screen
with a job still pending or of unknown state is not built (``allow_incomplete`` builds it anyway, those clips as placeholders).
"""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from tools.qualification.img_bakeoff import plan as plan_mod
from tools.qualification.img_bakeoff import state as state_mod

ITEMS_SCHEMA = "stablenew.img-bakeoff.ranking-items/1"
KEY_SCHEMA = "stablenew.img-bakeoff.ranking-key/1"
ITEMS_FILE, KEY_FILE = "ranking_items.json", "ranking_key.json"
BLIND_SEED = 20261207
MAX_CLIPS = 12
CLIP_IDS = "ABCDEFGHIJKL"
CHECKLIST_MAX = 120
#: Chunks whose pictures are plan cells; the pre-flight's own-seed pictures are never rated.
PRE_FLIGHT = plan_mod.PREFLIGHT_CHUNK


class SittingRefused(Exception):
    """The run does not hold what a sitting needs; nothing was written."""


@dataclass
class BuiltSitting:
    sitting_id: str
    folder: Path
    content: str
    screens: int
    prompts: list[str] = field(default_factory=list)


@dataclass
class BuildResult:
    sittings: list[BuiltSitting] = field(default_factory=list)
    #: ``(prompt id, seed index, why)`` for each screen not built.
    skipped: list[tuple[str, int, str]] = field(default_factory=list)


def strip_copy(source: Path, target: Path) -> None:
    """Copy the pixels only: no PNG text chunks, EXIF, ICC profile or file name that could say how the picture was made."""

    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as image:
        mode = image.mode if image.mode in ("RGB", "RGBA", "L") else "RGB"
        clean = Image.new(mode, image.size)
        clean.paste(image.convert(mode))
    clean.save(target, format="PNG", optimize=False)


def placeholder_card(
    target: Path, size: tuple[int, int], words: str = "No picture was made"
) -> None:
    """A flat grey card with one line of words: what a refused or failed job shows in its place."""

    target.parent.mkdir(parents=True, exist_ok=True)
    card = Image.new("RGB", size, (128, 128, 128))
    draw = ImageDraw.Draw(card)
    draw.text((size[0] // 8, size[1] // 2), words, fill=(235, 235, 235))
    card.save(target, format="PNG")


def clip_text(text: str, limit: int = CHECKLIST_MAX) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def shuffled(checkpoints: Sequence[str], *, shuffle_seed: int, scope: str) -> list[str]:
    """The checkpoints in a deterministic shuffled order for one screen: the same seed and scope give the same order."""

    rng = random.Random(
        int(hashlib.sha256(f"{shuffle_seed}:{scope}".encode()).hexdigest()[:16], 16)
    )
    order = sorted(checkpoints)
    rng.shuffle(order)
    return order


def load_run(run_dir: Path) -> tuple[dict[str, Any], str]:
    """``(plan document, digest)`` of a run folder."""

    path = Path(run_dir) / "plan.json"
    if not path.is_file():
        raise SittingRefused(f"{run_dir} holds no plan.json; run a chunk first")
    record = json.loads(path.read_text(encoding="utf-8"))
    return record["plan"], str(record["digest"])


def check_prompt_set(document: Mapping[str, Any], prompt_set: plan_mod.PromptSet) -> None:
    """The prompt set read now is the one the plan was made from (every spec hash matches)."""

    planned = {p["id"]: p["spec_sha256"] for p in document["prompt_set"]["prompts"]}
    now = {p.id: p.spec_sha256 for p in prompt_set.prompts}
    if planned != now:
        raise SittingRefused(
            "the prompt set is not the one this plan was made from (ids or spec hashes differ)"
        )


def build_sittings(
    run_dir: Path,
    prompt_set: plan_mod.PromptSet,
    *,
    seed_index: int = 1,
    prompt_ids: Sequence[str] = (),
    per_sitting: int = 10,
    shuffle_seed: int = BLIND_SEED,
    with_context: bool = True,
    allow_incomplete: bool = False,
    out_dir: Path | None = None,
) -> BuildResult:
    run_dir = Path(run_dir)
    document, digest = load_run(run_dir)
    check_prompt_set(document, prompt_set)
    if per_sitting < 1:
        raise SittingRefused("--per-sitting must be at least 1")
    state = state_mod.StateFile(run_dir / "state.jsonl").latest()
    out_dir = Path(out_dir) if out_dir else run_dir / "sittings"
    wanted = set(prompt_ids)
    unknown = wanted - {p.id for p in prompt_set.prompts}
    if unknown:
        raise SittingRefused(f"the prompt set has no prompt {', '.join(sorted(unknown))}")
    result = BuildResult()
    unstarted_optional = _unstarted_optional(document, digest, state)
    for content in ("SFW", "NSFW"):
        screens = []
        for prompt in prompt_set.of_content(content):
            if wanted and prompt.id not in wanted:
                continue
            cells = [
                row
                for row in document["jobs"]
                if row["prompt"] == prompt.id
                and row["seed_index"] == seed_index
                and row["chunk"] != PRE_FLIGHT
                and row["checkpoint"] not in unstarted_optional
            ]
            if not cells:
                result.skipped.append(
                    (prompt.id, seed_index, "the plan has no job for this prompt and seed")
                )
                continue
            if len(cells) > MAX_CLIPS:
                raise SittingRefused(
                    f"{prompt.id}: {len(cells)} pictures, the sitting format holds {MAX_CLIPS}"
                )
            lines = {
                row["checkpoint"]: state.get(
                    state_mod.job_key(digest, row["checkpoint"], row["prompt"], row["seed"]),
                    {"status": state_mod.PENDING},
                )
                for row in cells
            }
            waiting = sorted(
                c
                for c, line in lines.items()
                if line["status"] in (state_mod.PENDING, state_mod.RUNNING)
            )
            if waiting and not allow_incomplete:
                result.skipped.append(
                    (prompt.id, seed_index, f"not finished: {', '.join(waiting)}")
                )
                continue
            screens.append((prompt, cells, lines))
        for number, start in enumerate(range(0, len(screens), per_sitting), start=1):
            chunk = screens[start : start + per_sitting]
            sitting_id = f"bakeoff-{content.lower()}-s{seed_index}-{number}"
            result.sittings.append(
                _write_sitting(
                    out_dir / sitting_id,
                    sitting_id,
                    content,
                    chunk,
                    run_dir=run_dir,
                    shuffle_seed=shuffle_seed,
                    with_context=with_context,
                )
            )
    return result


def _unstarted_optional(
    document: Mapping[str, Any], digest: str, state: Mapping[str, Mapping[str, Any]]
) -> set[str]:
    """Optional arms (the Ideogram Quality preset) none of whose jobs has started: they are left off the screens, not waited for."""

    optional = {c["id"] for c in document["checkpoints"] if c["role"] == "quality"}
    started = {
        row["checkpoint"]
        for row in document["jobs"]
        if row["checkpoint"] in optional
        and state.get(
            state_mod.job_key(digest, row["checkpoint"], row["prompt"], row["seed"]), {}
        ).get("status", state_mod.PENDING)
        != state_mod.PENDING
    }
    return optional - started


def _write_sitting(
    folder: Path,
    sitting_id: str,
    content: str,
    screens: Sequence[
        tuple[plan_mod.Prompt, Sequence[Mapping[str, Any]], Mapping[str, Mapping[str, Any]]]
    ],
    *,
    run_dir: Path,
    shuffle_seed: int,
    with_context: bool,
) -> BuiltSitting:
    from src.utils.atomic_io import atomic_write_json

    items: list[dict[str, Any]] = []
    key: dict[str, dict[str, dict[str, Any]]] = {}
    for index, (prompt, cells, lines) in enumerate(screens, start=1):
        item_id = f"s{index:02d}"
        by_checkpoint = {row["checkpoint"]: row for row in cells}
        order = shuffled(
            list(by_checkpoint),
            shuffle_seed=shuffle_seed,
            scope=f"{sitting_id}:{prompt.id}:{cells[0]['seed_index']}",
        )
        clips, letters = [], {}
        for letter, checkpoint in zip(CLIP_IDS, order, strict=False):
            row, line = by_checkpoint[checkpoint], lines[checkpoint]
            relative = f"results/{item_id}_{letter}.png"
            source = line.get("output") if line["status"] in state_mod.HAS_PICTURE else None
            picture = (
                (run_dir / str(source))
                if source and not Path(str(source)).is_absolute()
                else Path(str(source or ""))
            )
            if source and picture.is_file():
                strip_copy(picture, folder / relative)
            else:
                placeholder_card(folder / relative, (int(row["width"]), int(row["height"])))
            clips.append({"clip_id": letter, "path": relative})
            letters[letter] = {
                "checkpoint": checkpoint,
                "prompt_id": prompt.id,
                "seed": int(row["seed"]),
            }
        items.append(
            {
                "item_id": item_id,
                "title": f"Screen {index} of {len(screens)}: {prompt.category}"[:120],
                "context": clip_text(prompt.spec.get("nl", ""), 2000) if with_context else "",
                "checklist": [clip_text(c) for c in prompt.checklist[:6]],
                "clips": clips,
            }
        )
        key[item_id] = letters
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write_json(folder / ITEMS_FILE, {"schema": ITEMS_SCHEMA, "items": items}, indent=1)
    atomic_write_json(folder / KEY_FILE, {"schema": KEY_SCHEMA, "items": key}, indent=1)
    return BuiltSitting(sitting_id, folder, content, len(items), [p.id for p, _c, _l in screens])


def read_key(folder: Path) -> dict[str, dict[str, dict[str, Any]]]:
    """``item id -> clip id -> {checkpoint, prompt_id, seed}`` of a built sitting."""

    data = json.loads((Path(folder) / KEY_FILE).read_text(encoding="utf-8"))
    if data.get("schema") != KEY_SCHEMA:
        raise SittingRefused(f"{folder / KEY_FILE} is not a {KEY_SCHEMA}")
    return data["items"]
