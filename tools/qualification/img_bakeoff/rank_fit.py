"""Plackett-Luce strengths from blind rank screens, fitted by the MM algorithm in numpy (design section 6).

A screen is one prompt: a strict order of some checkpoints and an unordered bottom tier (rejected or blocked pictures) that all
sit below the last ordered one. Each checkpoint also plays :data:`PRIOR` of a win and of a loss against a phantom of strength 1,
so a checkpoint that is always last (or always first) keeps a finite strength. Strengths are natural-log values with 0 at the
mean of the checkpoints once the strongest and weakest are set aside (one that is always last would otherwise move everyone's
zero). Intervals are a bootstrap over prompts, resampled within each content class.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

PRIOR = 0.1
RESAMPLES = 2000
BOOTSTRAP_SEED = 20261208


@dataclass(frozen=True)
class Screen:
    """One rated prompt: ``order`` best first, ``bottom`` the unordered tier below it."""

    prompt: str
    content: str
    order: tuple[str, ...]
    bottom: tuple[str, ...] = ()

    @property
    def clips(self) -> tuple[str, ...]:
        return self.order + self.bottom

    def without(self, names: set[str]) -> Screen:
        return Screen(
            self.prompt,
            self.content,
            tuple(c for c in self.order if c not in names),
            tuple(c for c in self.bottom if c not in names),
        )

    def places(self) -> dict[str, float]:
        """``checkpoint -> place``, 1 best; the bottom tier shares the places left over."""

        found = {name: float(place) for place, name in enumerate(self.order, start=1)}
        shared = (len(self.order) + 1 + len(self.clips)) / 2
        found.update(dict.fromkeys(self.bottom, shared))
        return found


def _stages(screens: Sequence[Screen], items: Sequence[str]) -> tuple[np.ndarray, ...]:
    """Choice stages as ``(who was left, who was chosen, which screen)`` plus each screen's members."""

    index = {name: i for i, name in enumerate(items)}
    left_rows, chosen_rows, owner = [], [], []
    members = np.zeros((len(screens), len(items)))
    for number, screen in enumerate(screens):
        left = np.zeros(len(items))
        for name in screen.clips:
            left[index[name]] = members[number, index[name]] = 1
        for name in screen.order:
            if left.sum() < 2:
                break
            chosen = np.zeros(len(items))
            chosen[index[name]] = 1
            left_rows.append(left.copy())
            chosen_rows.append(chosen)
            owner.append(number)
            left[index[name]] = 0
    shape = (0, len(items))
    return (
        np.array(left_rows) if left_rows else np.zeros(shape),
        np.array(chosen_rows) if chosen_rows else np.zeros(shape),
        np.array(owner, dtype=int),
        members,
    )


def _mm(
    left: np.ndarray, chosen: np.ndarray, counts: np.ndarray, prior: float, max_iterations: int
) -> np.ndarray:
    """``counts`` is ``(replicates, stages)``; returns log strengths ``(replicates, items)``."""

    wins = counts @ chosen + prior
    strength = np.ones_like(wins)
    for _ in range(max_iterations):
        exposure = (counts / (strength @ left.T)) @ left + 2 * prior / (strength + 1)
        updated = wins / exposure
        moved = float(np.abs(np.log(updated / strength)).max())
        strength = updated
        if moved < 1e-7:
            break
    return np.log(strength)


def _centre(logs: np.ndarray, present: np.ndarray) -> np.ndarray:
    """NaN for a checkpoint on none of a replicate's screens; 0 at the trimmed mean of the others."""

    shown = np.where(present, logs, np.nan)
    ordered = np.sort(shown, axis=1)  # NaN sorts last
    count = present.sum(axis=1, keepdims=True) * np.ones_like(shown, dtype=int)
    place = np.arange(shown.shape[1])
    trim = (count >= 4).astype(int)
    kept = np.where((place >= trim) & (place < count - trim), ordered, np.nan)
    return shown - np.nanmean(kept, axis=1, keepdims=True)


def fit(
    screens: Sequence[Screen],
    *,
    resamples: int = RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
    prior: float = PRIOR,
    max_iterations: int = 3000,
) -> dict[str, Any]:
    """``{"items": [...best first], "rows": {name: {...}}, "draws": array}`` for these screens (empty when there are none)."""

    items = sorted({name for screen in screens for name in screen.clips})
    if not items:
        return {"items": [], "rows": {}, "draws": np.zeros((0, 0)), "index": {}}
    left, chosen, owner, members = _stages(screens, items)
    point = _centre(
        _mm(left, chosen, np.ones((1, len(owner))), prior, max_iterations),
        members.sum(axis=0, keepdims=True) > 0,
    )[0]
    rng = np.random.default_rng(seed)
    times = np.zeros((resamples, len(screens)))
    for content in sorted({s.content for s in screens}):
        mine = np.array([i for i, s in enumerate(screens) if s.content == content])
        picks = rng.integers(0, len(mine), size=(resamples, len(mine)))
        for column in range(len(mine)):
            times[:, mine[column]] = (picks == column).sum(axis=1)
    draws = _centre(_mm(left, chosen, times[:, owner], prior, max_iterations), times @ members > 0)
    places: dict[str, list[float]] = {name: [] for name in items}
    wins = dict.fromkeys(items, 0)
    for screen in screens:
        for name, place in screen.places().items():
            places[name].append(place)
        if screen.order:
            wins[screen.order[0]] += 1
    rows = {}
    for number, name in enumerate(items):
        low, high = np.nanpercentile(draws[:, number], [2.5, 97.5])
        rows[name] = {
            "strength": float(point[number]),
            "low": float(low),
            "high": float(high),
            "mean_place": float(np.mean(places[name])),
            "wins": wins[name],
            "screens": len(places[name]),
        }
    ordered = sorted(items, key=lambda name: (-rows[name]["strength"], name))
    return {
        "items": ordered,
        "rows": rows,
        "draws": draws,
        "index": {name: i for i, name in enumerate(items)},
    }


def probability_above(result: dict[str, Any], first: str, second: str) -> float:
    """Share of bootstrap replicates holding both where ``first`` is stronger than ``second``."""

    a = result["draws"][:, result["index"][first]]
    b = result["draws"][:, result["index"][second]]
    both = ~(np.isnan(a) | np.isnan(b))
    return float((a[both] > b[both]).mean()) if both.any() else float("nan")


def unresolved_pairs(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Neighbours in the fitted order whose bootstrap intervals overlap."""

    found = []
    for upper, lower in zip(result["items"], result["items"][1:], strict=False):
        a, b = result["rows"][upper], result["rows"][lower]
        if a["low"] <= b["high"] and b["low"] <= a["high"]:
            found.append(
                {
                    "upper": upper,
                    "lower": lower,
                    "probability": probability_above(result, upper, lower),
                }
            )
    return found
