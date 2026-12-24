"""What a character's kept pictures still lack, and what to make for it (CHAR-TRAIN-3B2). Nothing here touches a file.

Everything is worked out from the run's rows, so a restart changes nothing. The plan in the run's inputs stays as it was
made: a picture that is added, or asked for in other words after the owner's reject reasons, is kept in its row's
``item``. No score and no reason rejects a picture here; they only change what is asked for next.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from src.characters.dataset.cull import balance_problems, framing_problems
from src.characters.dataset.faces import BUCKETS
from src.characters.dataset.plan import (
    BODY_OUTFITS,
    FRAMING_WORDS,
    ITEM_KEYS,
    caption_for,
    cell_quotas,
    framing_shares,
    prompt_for,
    split,
)
from src.characters.picture_rows import (
    BATCH,
    FRAMING_LABELS,
    KEEPS_EARLY,
    KEEPS_NEEDED,
    KEPT,
    LEFT,
    REASONS,
    VIEW_LABELS,
    Row,
    count,
    in_state,
    items_of,
    state_of,
)

Item = Mapping[str, Any]
#: A keep rate outside these is not believed: a few answers can be all keeps or all rejects.
RATE_FLOOR, RATE_CEILING = 0.30, 0.90
#: A reason counts from this many rejects, and at most this many reasons steer at a time.
REASON_USES, REASONS_USED = 2, 2


@dataclass(frozen=True)
class Steer:
    """What one reject reason changes in the pictures asked for next."""

    said: str
    framings: tuple[str, ...] = tuple(FRAMING_LABELS)
    #: Added to the end of the edit prompt.
    words: str = ""
    #: Values not used, by the item's field; another value of the character's own lists takes their place.
    avoid: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: Fields that always take the value used least so far.
    fresh: tuple[str, ...] = ()


STEERING: dict[str, Steer] = {
    "bad_hands": Steer(
        "waist-up and body pictures ask for relaxed, lowered hands",
        ("waist_up", "body"),
        "Arms relaxed and lowered, hands at rest, not raised.",
    ),
    "face_off": Steer(
        "body pictures are three-quarter length instead of full length, so the face is larger",
        ("body",),
        avoid={"framing_words": ("full body shot",)},
    ),
    "blurry": Steer(
        "pictures ask for sharp focus and leave out evening and lamp light",
        words="Sharp focus, no motion blur.",
        avoid={"light": ("warm evening light", "warm indoor lamp light")},
    ),
    "odd_body": Steer(
        "body pictures ask for a simple standing pose",
        ("body",),
        "Standing upright in a simple, natural pose.",
    ),
    "duplicate": Steer(
        "pictures take the outfit and the place used least so far",
        fresh=("clothes", "setting"),
    ),
}


@dataclass(frozen=True)
class Gap:
    framing: str
    kept: int
    wanted: int

    @property
    def missing(self) -> int:
        return max(0, self.wanted - self.kept)


@dataclass(frozen=True)
class PictureSet:
    """The kept pictures of one run against the plan's mix."""

    kept: tuple[Item, ...]
    rejected: int
    gaps: tuple[Gap, ...]
    #: 50 kept and every framing within 5 points. It is a goal, not a lock.
    ready: bool
    #: What is not as planned, in plain words; it only warns.
    warnings: tuple[str, ...]

    @property
    def missing(self) -> int:
        return sum(gap.missing for gap in self.gaps)

    @property
    def rate(self) -> float:
        """How many of the next pictures will be kept, from this character's own answers."""

        rated = len(self.kept) + self.rejected
        return min(RATE_CEILING, max(RATE_FLOOR, len(self.kept) / rated)) if rated else 0.5

    @property
    def to_make(self) -> int:
        """How many pictures fill the gaps, rejects included; it may be more than one batch."""

        return sum(math.ceil(round(gap.missing / self.rate, 6)) for gap in self.gaps)


_FIELD_WORDS = {
    "clothes": "outfit",
    "setting": "place",
    "light": "light",
    "expression": "expression",
}


def _plain(problem: str) -> str:
    """A line of ``balance_problems`` in the words of the screens."""

    for key, label in FRAMING_LABELS.items():
        problem = problem.replace(f"{key} is not near", f"{label} pictures are not near")
    for key, label in VIEW_LABELS.items():
        problem = problem.replace(f"{key} is under", f"{label.capitalize()} views are under")
    for key, label in _FIELD_WORDS.items():
        problem = problem.replace(f"{key} over", f"One {label} is in over")
    return problem


def picture_set(plan: Mapping[str, Any], rows: Mapping[str, Row]) -> PictureSet:
    # Exact copies count once: the export leaves the second one out.
    kept, seen = [], set()
    for item in items_of(plan["items"], rows):
        row = rows.get(item["id"], {})
        if state_of(row) == KEPT and row.get("sha256") not in seen:
            seen.add(row.get("sha256"))
            kept.append(item)
    shares = framing_shares(plan)
    have = Counter(item["framing"] for item in kept)
    wanted = split(max(KEEPS_NEEDED, len(kept)), shares)
    return PictureSet(
        tuple(kept),
        count(rows).rejected,
        tuple(Gap(framing, have[framing], wanted[framing]) for framing in FRAMING_LABELS),
        len(kept) >= KEEPS_NEEDED and not framing_problems(kept, shares),
        tuple(_plain(line) for line in balance_problems(kept, 0, shares) if kept),
    )


# ------------------------------------------------------------------ what the reject reasons change


def reasons_used(rows: Mapping[str, Row]) -> list[tuple[str, int]]:
    """The most used reject reasons that change something, most used first."""

    uses = Counter(str(row.get("reason") or "") for row in rows.values() if row.get("verdict"))
    found = [(key, uses[key]) for key in STEERING if uses[key] >= REASON_USES]
    return sorted(found, key=lambda one: -one[1])[:REASONS_USED]


def steering_lines(rows: Mapping[str, Row]) -> list[str]:
    return [
        f'"{REASONS[key]}" was the reason {uses} times. From now on {STEERING[key].said}.'
        for key, uses in reasons_used(rows)
    ]


class _Values:
    """The lists a picture's outfit, place, light and expression come from, and how often each value is used."""

    def __init__(self, lists: Mapping[str, Sequence[str]], used: Sequence[Item]) -> None:
        self._lists = {ITEM_KEYS[name]: list(lists[name]) for name in ITEM_KEYS}
        self._used = Counter((key, item[key]) for item in used for key in ITEM_KEYS.values())

    def least(self, key: str, framing: str, avoid: Sequence[str] = ()) -> str:
        values = list(BODY_OUTFITS) if (key, framing) == ("clothes", "body") else self._lists[key]
        return min(
            [v for v in values if v not in avoid] or values, key=lambda v: self._used[key, v]
        )

    def take(self, item: Item, sign: int = 1) -> None:
        for key in ITEM_KEYS.values():
            self._used[key, item[key]] += sign


def _steered(
    item: Item, steers: Sequence[Steer], values: _Values, spec: Mapping[str, Any], *, new: bool
) -> Item:
    """The picture as it is asked for now; the same object when no reason changes it."""

    steers = [one for one in steers if item["framing"] in one.framings]
    if not steers and not new:
        return item
    changed = dict(item)
    if not new:
        values.take(item, -1)
    for steer in steers:
        for key, avoided in steer.avoid.items():
            if changed[key] not in avoided:
                continue
            if key == "framing_words":
                allowed = [w for w in FRAMING_WORDS[item["framing"]] if w not in avoided]
                changed[key] = allowed[0]
            else:
                changed[key] = values.least(key, item["framing"], avoided)
        for key in steer.fresh:
            changed[key] = values.least(key, item["framing"])
    values.take(changed)
    words = [prompt_for(spec, changed), *(steer.words for steer in steers if steer.words)]
    changed["prompt"] = " ".join(words)
    changed["caption"] = caption_for(spec, changed, changed["bucket"])
    return changed


# ------------------------------------------------------------------ the next pictures


def _used_items(items: Sequence[Item], rows: Mapping[str, Row]) -> list[Item]:
    return [item for item in items if rows.get(item["id"], {}).get("job")]


def next_items(
    plan: Mapping[str, Any],
    rows: Mapping[str, Row],
    lists: Mapping[str, Sequence[str]],
    spec: Mapping[str, Any],
) -> list[Item]:
    """The plan's next batch, as the reject reasons change it. ``spec`` has the trigger, class word and traits."""

    items = items_of(plan["items"], rows)
    values = _Values(lists, _used_items(items, rows))
    chosen = in_state(items, rows, LEFT)[:BATCH]
    for item in chosen:
        values.take(item)
    steers = [STEERING[key] for key, _uses in reasons_used(rows)]
    return [_steered(item, steers, values, spec, new=False) for item in chosen]


def may_fill(plan: Mapping[str, Any], rows: Mapping[str, Row]) -> bool:
    """Only when every picture made has its answer: what is missing is not known before that."""

    counts = count(rows)
    if counts.queued or counts.sorting or counts.unrated or not counts.kept + counts.rejected:
        return False
    now = picture_set(plan, rows)
    return not now.ready and now.missing > 0


def _cells(now: PictureSet, plan: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Framing and head angle of each picture to make: the framings by their gap, the angles by what they lack."""

    need = {gap.framing: math.ceil(round(gap.missing / now.rate, 6)) for gap in now.gaps}
    total = sum(need.values())
    if total > BATCH:
        need = split(BATCH, {framing: number / total for framing, number in need.items()})
    quotas = cell_quotas(max(KEEPS_NEEDED, len(now.kept)), framing_shares(plan))
    have = Counter((item["framing"], item["bucket"]) for item in now.kept)
    cells = []
    for framing, number in need.items():
        for _ in range(number):
            cell = max(
                ((framing, bucket) for bucket in BUCKETS), key=lambda one: quotas[one] - have[one]
            )
            have[cell] += 1
            cells.append(cell)
    return cells


def missing_items(
    plan: Mapping[str, Any],
    rows: Mapping[str, Row],
    lists: Mapping[str, Sequence[str]],
    spec: Mapping[str, Any],
) -> list[Item]:
    """The pictures that fill the gaps, at most one batch: rows of the plan that fit and are not made, then new ones.

    The same rows always give the same pictures, so what a screen showed is what is queued."""

    if not may_fill(plan, rows):
        return []
    items = items_of(plan["items"], rows)
    waiting = in_state(items, rows, LEFT)
    values = _Values(lists, _used_items(items, rows))
    steers = [STEERING[key] for key, _uses in reasons_used(rows)]
    chosen: list[Item] = []
    number = len(items)
    for cell in _cells(picture_set(plan, rows), plan):
        fits = next((item for item in waiting if (item["framing"], item["bucket"]) == cell), None)
        if fits is not None:
            waiting.remove(fits)
            values.take(fits)
            chosen.append(_steered(fits, steers, values, spec, new=False))
            continue
        framing, bucket = cell
        words = FRAMING_WORDS[framing]
        item = {
            "id": f"p{number + 1:03d}",
            "framing": framing,
            "framing_words": words[number % len(words)],
            "bucket": bucket,
            "side": "left" if number % 2 else "right",
            **{key: values.least(key, framing) for key in ITEM_KEYS.values()},
            "reference": plan["references"][number % len(plan["references"])],
            "seed": plan["seed"] + number,
        }
        number += 1
        chosen.append(_steered(item, steers, values, spec, new=True))
    return chosen


def missing_text(now: PictureSet, making: int) -> str:
    """How many pictures the press makes, and why that many."""

    rated = len(now.kept) + now.rejected
    real = len(now.kept) / rated if rated else 0.0
    text = f"Missing {now.missing}. You kept {len(now.kept)} of {rated} rated pictures ({real:.0%})"
    if abs(real - now.rate) > 0.005:
        limit = "at least" if real < now.rate else "at most"
        text += f"; the app counts on {limit} {now.rate:.0%}"
    text += f", so {now.to_make} pictures are needed to fill the gaps."
    if now.to_make > making:
        text += f" This makes the first {making}; the rest can follow when these are rated."
    return text


def set_lines(now: PictureSet) -> list[str]:
    """Where the set is against the goal. It warns and never blocks."""

    if now.ready:
        lines = [f"The set is ready: {len(now.kept)} kept, and the mix is right."]
    else:
        lines = [f"{len(now.kept)} of {KEEPS_NEEDED} kept."]
    if now.warnings and len(now.kept) >= KEEPS_EARLY:
        lines.append(f"Look at the mix: {'; '.join(now.warnings)}."[:400])
    return lines


__all__ = [
    "RATE_CEILING",
    "RATE_FLOOR",
    "STEERING",
    "Gap",
    "PictureSet",
    "Steer",
    "may_fill",
    "missing_items",
    "missing_text",
    "next_items",
    "picture_set",
    "reasons_used",
    "set_lines",
    "steering_lines",
]
