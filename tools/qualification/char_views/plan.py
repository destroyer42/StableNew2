"""The fixed plan (characters, views, clips, pass rule). Nothing here touches a GPU or the app."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PLAN_FILE = Path(__file__).with_name("plan.json")
HOME = Path.home()


class Refused(Exception):
    """An input is missing or changed, or a step is out of order; nothing was written."""


def load_plan(path: Path = PLAN_FILE) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def digest(plan: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()


def opaque(text: str) -> str:
    return hashlib.sha256(f"char-views:{text}".encode()).hexdigest()


def pinned(entry_path: str, sha: str, root: Path = HOME) -> Path:
    path = root / entry_path
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise Refused(f"{path} is missing or is not the pinned picture")
    return path


@dataclass(frozen=True)
class Still:
    character: str
    view: str
    seed: int

    @property
    def key(self) -> str:
        return f"{self.character}_{self.view}_s{self.seed}"


def stills_of(plan: Mapping[str, Any]) -> list[Still]:
    return [
        Still(name, view, seed)
        for name, character in plan["characters"].items()
        for view in character["generate"]
        for seed in plan["stills"]["seeds"]
    ]


def still_prompt(plan: Mapping[str, Any], still: Still) -> str:
    stills, character = plan["stills"], plan["characters"][still.character]
    clothes = stills["body_clothes" if still.view == "full_body" else "head_clothes"]
    return stills["prompt"].format(
        hair=character["hair"],
        eyes=character["eyes"],
        view=stills["views"][still.view]["text"],
        clothes=clothes,
    )


@dataclass(frozen=True)
class Clip:
    character: str
    view: str
    action: str
    arm: str
    seed: int
    prompt: str

    @property
    def pair(self) -> str:
        return f"{self.character}_{self.view}_{self.action}"

    @property
    def key(self) -> str:
        return f"{self.pair}_{self.arm}"

    @property
    def start_view(self) -> str:
        return "front" if self.arm == "A" else self.view


def clips_of(plan: Mapping[str, Any], dropped: tuple[tuple[str, str], ...] = ()) -> list[Clip]:
    """The clips in run order: pairs shuffled by hash, and the arm that goes first alternating pair by pair.

    ``dropped`` is ``(character, view)`` with no approved still: both arms of those pairs are left out. A missing front
    still drops the whole character.
    """

    clips = plan["clips"]
    pairs = []
    for name in plan["characters"]:
        for view, view_words in clips["views"].items():
            if (name, view) in dropped or (name, "front") in dropped:
                continue
            for index, (action, action_words) in enumerate(clips["actions"].items()):
                words = clips["words"].format(view=view_words, action=action_words)
                seed = clips["seeds"][name][view][index]
                pairs.append([Clip(name, view, action, arm, seed, words) for arm in clips["arms"]])
    pairs.sort(key=lambda pair: opaque(pair[0].pair))
    return [c for n, pair in enumerate(pairs) for c in (pair if n % 2 == 0 else pair[::-1])]


def warmup_of(clips: list[Clip]) -> Clip:
    """Thrown away: a copy of the first clip with its own seed, so it is not served from the backend's cache."""

    first = clips[0]
    return Clip(
        first.character, first.view, first.action, "warmup", first.seed + 9000, first.prompt
    )


@dataclass(frozen=True)
class Result:
    passed: bool
    a_yes: int
    b_yes: int
    preferred_a: int
    preferred_b: int
    pairs: int
    by_view: dict[str, dict[str, int]]


def judge(plan: Mapping[str, Any], pairs: list[tuple[str, str, str, str]]) -> Result:
    """``pairs``: ``(view, A's same-person answer, B's, preferred arm "A"|"B"|"either"|"neither")`` per answered pair.

    The rule was fixed before the run. With a dropped view there are fewer than 12 pairs; the counts stay as they are.
    """

    rule = plan["pass_rule"]
    by_view: dict[str, dict[str, int]] = {}
    totals = {"a": 0, "b": 0, "pa": 0, "pb": 0}
    for view, a, b, preferred in pairs:
        row = by_view.setdefault(
            view, {"pairs": 0, "a_yes": 0, "b_yes": 0, "pref_a": 0, "pref_b": 0}
        )
        row["pairs"] += 1
        for name, value in (
            ("a", a == "yes"),
            ("b", b == "yes"),
            ("pa", preferred == "A"),
            ("pb", preferred == "B"),
        ):
            totals[name] += int(value)
        row["a_yes"] += a == "yes"
        row["b_yes"] += b == "yes"
        row["pref_a"] += preferred == "A"
        row["pref_b"] += preferred == "B"
    passed = (
        totals["b"] >= rule["b_yes_min"]
        and totals["b"] - totals["a"] >= rule["b_minus_a_yes_min"]
        and totals["pb"] > totals["pa"]
    )
    return Result(passed, totals["a"], totals["b"], totals["pa"], totals["pb"], len(pairs), by_view)
