"""The picture plan: a fixed framing and head-angle mix, the edit prompts and the training captions."""

from __future__ import annotations

import hashlib
import random
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tools.qualification.ident_score.score import BUCKETS, MAX_REFERENCES

SCHEMA = "stablenew.lora_dataset.plan/1"
FRAMING_SHARE = {"close_up": 0.20, "waist_up": 0.50, "body": 0.30}
# Head angle inside each framing. The floors are three-quarter 25% and side 15%.
YAW_SHARE = {"front": 0.55, "three_quarter": 0.30, "side": 0.15}
YAW_FLOOR = {"three_quarter": 0.25, "side": 0.15}
FRAMING_WORDS = {
    "close_up": ("close-up portrait",),
    "waist_up": ("head-and-shoulders portrait", "waist-up shot"),
    "body": ("three-quarter body shot", "full body shot"),
}
VIEW_WORDS = {"front": "front view", "three_quarter": "three-quarter view", "side": "side view"}
LISTS = ("outfits", "settings", "lights", "expressions")
ITEM_KEYS = {
    "outfits": "clothes",
    "settings": "setting",
    "lights": "light",
    "expressions": "expression",
}
TRAITS = ("eye_colour", "hair_colour", "hair_length", "build")
VALUE_CAP = 0.25
CLASS_WORDS = ("woman", "man")
# Words a caption must never carry: what is fixed about the person belongs to the trigger.
_BANNED = re.compile(
    r"\b(face|faces|facial|eye|eyes|eyed|eyebrows?|lashes|eyelashes|lips?|mouth|mouthed|nose|"
    r"cheeks?|cheekbones?|chin|jaw|jawline|forehead|skin|freckles?|complexion|"
    r"hair|haired|hairstyle|haircut|blonde?|brunette|redhead|auburn|ginger-haired|bangs|fringe|"
    r"ponytail|braids?|braided|bun|bald|beard|mustache|"
    r"build|slim|slender|curvy|petite|muscular|physique|figure|skinny|chubby)\b",
    re.IGNORECASE,
)


class PlanRefused(ValueError):
    """The spec or a caption cannot be used; the message says why."""


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_caption(caption: str) -> str:
    found = sorted({match.group(0).lower() for match in _BANNED.finditer(caption)})
    if found:
        raise PlanRefused(f"caption has face, eye, hair or build words {found}: {caption}")
    return caption


def caption_for(spec: Mapping[str, Any], item: Mapping[str, Any], bucket: str) -> str:
    """``<trigger> <class word>, view, framing, expression, clothes, setting, light`` for the measured angle."""
    parts = (
        VIEW_WORDS[bucket],
        item["framing_words"],
        item["expression"],
        item["clothes"],
        item["setting"],
        item["light"],
    )
    tail = check_caption(", ".join(str(part) for part in parts))
    return f"{spec['trigger']} {spec['class_word']}, {tail}"


def prompt_for(spec: Mapping[str, Any], item: Mapping[str, Any]) -> str:
    """The edit prompt: the fixed traits in words every time, then what varies for this picture."""
    traits = spec["traits"]
    view = VIEW_WORDS[item["bucket"]]
    if item["bucket"] != "front":
        view += f", head turned to the {item['side']}"
    return (
        f"Photo of the same adult {spec['class_word']} as in the reference picture, with "
        f"{traits['eye_colour']} eyes, {traits['hair_length']} {traits['hair_colour']} hair and a "
        f"{traits['build']} build. {item['framing_words'].capitalize()}, {view}, "
        f"{item['expression']}, {item['clothes']}, {item['setting']}, {item['light']}."
    )


def split(total: int, shares: Mapping[str, float]) -> dict[str, int]:
    """Whole numbers summing to ``total`` by largest remainder."""
    exact = {key: total * share for key, share in shares.items()}
    counts = {key: int(value) for key, value in exact.items()}
    order = sorted(shares, key=lambda key: (counts[key] - exact[key], list(shares).index(key)))
    for key in order[: total - sum(counts.values())]:
        counts[key] += 1
    return counts


def cell_quotas(total: int) -> dict[tuple[str, str], int]:
    """How many of ``total`` pictures each (framing, head angle) pair gets, never under an angle floor."""
    quotas: dict[tuple[str, str], int] = {}
    for framing, count in split(total, FRAMING_SHARE).items():
        yaws = split(count, YAW_SHARE)
        quotas.update({(framing, bucket): yaws[bucket] for bucket in BUCKETS})
    for bucket, floor in YAW_FLOOR.items():
        # Small framings round down; move front pictures until the whole set meets the floor.
        for framing in ("waist_up", "body", "close_up"):
            have = sum(n for (_, b), n in quotas.items() if b == bucket)
            if have >= total * floor or not quotas[(framing, "front")]:
                continue
            quotas[(framing, "front")] -= 1
            quotas[(framing, bucket)] += 1
    return quotas


def _require_spec(spec: Mapping[str, Any]) -> int:
    for key in ("trigger", "class_word", "count", "references", "traits", *LISTS):
        if not spec.get(key):
            raise PlanRefused(f"spec is missing {key}")
    if not re.fullmatch(r"[A-Za-z0-9_]+", str(spec["trigger"])):
        raise PlanRefused("trigger must be one word of letters, digits or _")
    if spec["class_word"] not in CLASS_WORDS:
        raise PlanRefused(f"class_word must be one of {CLASS_WORDS} (adult characters only)")
    missing = [name for name in TRAITS if not spec["traits"].get(name)]
    if missing:
        raise PlanRefused(f"traits are missing {missing}")
    if not 1 <= len(spec["references"]) <= MAX_REFERENCES:
        raise PlanRefused(f"need 1 to {MAX_REFERENCES} approved reference pictures")
    count = spec["count"]
    if not isinstance(count, int) or count < 10:
        raise PlanRefused("count must be a whole number of at least 10")
    total = 2 * count
    cap = int(total * VALUE_CAP)
    for name in LISTS:
        values = list(spec[name])
        if len(set(values)) != len(values):
            raise PlanRefused(f"{name} has a repeated value")
        if len(values) * cap < total:
            raise PlanRefused(f"{name} needs more values: none may be over 25% of the set")
    return total


def build_plan(spec: Mapping[str, Any], *, root: Path = Path("."), seed: int = 0) -> dict[str, Any]:
    """Twice ``spec['count']`` pictures, so the cull can drop half. Every edit starts from a reference."""
    total = _require_spec(spec)
    references: list[dict[str, str]] = []
    for name in spec["references"]:
        path = root / name
        if not path.is_file():
            raise PlanRefused(f"reference not found: {path}")
        references.append({"path": path.resolve().as_posix(), "sha256": file_sha256(path)})
    rng = random.Random(seed)
    cells = [cell for cell, n in cell_quotas(total).items() for _ in range(n)]
    columns: dict[str, list[str]] = {}
    for name in LISTS:
        values = list(spec[name])
        column = [values[i % len(values)] for i in range(total)]
        rng.shuffle(column)
        columns[ITEM_KEYS[name]] = column
    items: list[dict[str, Any]] = []
    for index, (framing, bucket) in enumerate(cells):
        words = FRAMING_WORDS[framing]
        item: dict[str, Any] = {
            "id": f"p{index + 1:03d}",
            "framing": framing,
            "framing_words": words[index % len(words)],
            "bucket": bucket,
            "side": "left" if index % 2 else "right",
            **{key: column[index] for key, column in columns.items()},
            "reference": references[index % len(references)],
            "seed": seed + index,
        }
        item["prompt"] = prompt_for(spec, item)
        item["caption"] = caption_for(spec, item, bucket)
        items.append(item)
    return {
        "schema": SCHEMA,
        "trigger": spec["trigger"],
        "class_word": spec["class_word"],
        "count": spec["count"],
        "seed": seed,
        "references": references,
        "items": items,
    }
