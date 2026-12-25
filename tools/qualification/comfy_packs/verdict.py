"""One line per model family and feature: is there enough evidence for a row in ``PROVEN_ON_COMFYUI``?

The numbers come from the plan's ``rules``, which are part of its digest. Nothing here adds a row.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from tools.qualification.comfy_packs import plan as plan_mod
from tools.qualification.comfy_packs.plan import COMFY, FORGE

ENOUGH, NOT_ENOUGH, OPEN = "enough", "not enough", "open"
#: The features that need the pass to have redrawn something; every other face pass feature needs either.
_NEEDS = {"face_pass": ("face",), "hands_pass": ("hands",), "ad_hands": ("hands",)}


def _counts_for(stage: str, feature: str, checked: Mapping[str, Any]) -> bool:
    if stage != "adetailer" and feature != "adetailer":
        return True
    labels = _NEEDS.get(feature, ("face", "hands"))
    return any((checked.get("redrawn") or {}).get(label) for label in labels)


def _score(answers: Sequence[Mapping[str, Any]]) -> tuple[float, dict[str, int]]:
    """Forge's points (a "same" is half a point) and the broken pictures of each engine."""

    points, broken = 0.0, {FORGE: 0, COMFY: 0}
    for answer in answers:
        engines = answer["engines"]
        points += 0.5 if answer["better"] == "same" else engines[answer["better"]] == FORGE
        for side, engine in engines.items():
            broken[engine] += answer["broken"] in (side, "both")
    return points, broken


def judge(
    rules: Mapping[str, Any],
    row: tuple[str, str, str],
    pairs: Sequence[Mapping[str, Any]],
    checked: Mapping[str, Mapping[str, Any]],
    answers: Mapping[str, Mapping[str, Any]],
    not_rated: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """``pairs``: the planned pairs whose job uses the feature. ``not_rated``: good pairs no set was built from."""

    family, stage, feature = row
    # A pair with none of its embeddings installed compares nothing: it counts neither way.
    planned = len(pairs)
    pairs = [p for p in pairs if not checked[p["id"]].get("no_embedding")]
    fell_out = [p["id"] for p in pairs if not checked[p["id"]]["ok"]]
    good = [
        p
        for p in pairs
        if checked[p["id"]]["ok"]
        and p["id"] not in not_rated
        and _counts_for(stage, feature, checked[p["id"]])
    ]
    waiting = [p["id"] for p in pairs if checked[p["id"]]["waiting"]]
    unanswered = [p["id"] for p in good if p["id"] not in answers]
    given = [answers[p["id"]] for p in good if p["id"] in answers]
    points, broken = _score(given)
    models = len({p["models"][FORGE] for p in good})
    allowed_broken = -(-len(good) // rules["extra_broken_per_pairs"])
    against = []
    if len(good) < rules["min_pairs"]:
        against.append(f"only {len(good)} pairs count, {rules['min_pairs']} are needed")
    if models < rules["min_models"][family]:
        against.append(f"only {models} checkpoints, {rules['min_models'][family]} are needed")
    if len(fell_out) - len(waiting) > rules["machine_failures_share_at_most"] * len(pairs):
        against.append(f"{len(fell_out) - len(waiting)} of {len(pairs)} fell out at the checks")
    if not waiting and not unanswered:
        if points > rules["forge_share_at_most"] * len(good) + 1e-9:
            against.append(f"Forge has {points:g} of {len(good)} points")
        if broken[COMFY] - broken[FORGE] > allowed_broken:
            against.append(f"ComfyUI broke {broken[COMFY]} pictures and Forge {broken[FORGE]}")
    if waiting or unanswered:
        state = OPEN
        reason = f"{len(waiting)} pairs have not run and {len(unanswered)} are not answered"
        if against:
            reason += "; already against it: " + "; ".join(against)
    elif against:
        state, reason = NOT_ENOUGH, "; ".join(against)
    else:
        state = ENOUGH
        reason = (
            f"{len(good)} pairs on {models} checkpoints, Forge has {points:g} points, "
            f"broken: ComfyUI {broken[COMFY]}, Forge {broken[FORGE]}"
        )
    return {
        "family": family,
        "stage": stage,
        "feature": feature,
        "verdict": state,
        "reason": reason,
        "planned_pairs": planned,
        "pairs_left_out": planned - len(pairs),
        "pairs_that_count": len(good),
        "answered": len(given),
        "forge_points": points,
        "broken": broken,
    }


def verdict(
    plan: Mapping[str, Any],
    checked: Mapping[str, Any],
    answers: Sequence[Mapping[str, Any]],
    not_rated: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    from src.pipeline.image_engine_choice import SAME_STEP_ON_BOTH, ProvenFeature

    by_pair = {pair["pair"]: pair for pair in checked["pairs"]}
    answered = {answer["pair"]: answer for answer in answers}
    using: dict[tuple[str, str, str], list[Mapping[str, Any]]] = {}
    for pair in plan["pairs"]:
        for stage, feature in pair["features"]:
            using.setdefault((pair["family"], stage, feature), []).append(pair)
    rows = [
        judge(plan["rules"], row, pairs, by_pair, answered, not_rated)
        for row, pairs in sorted(using.items())
    ]
    for row in rows:
        named = ProvenFeature(row["family"], row["stage"], row["feature"])
        row["needs_no_row"] = named in SAME_STEP_ON_BOTH
    clear = {
        (r["family"], r["stage"], r["feature"])
        for r in rows
        if r["verdict"] == ENOUGH or r["needs_no_row"]
    }
    moving = sum(
        all((pair["family"], *feature) in clear for feature in pair["features"])
        for pair in plan["pairs"]
    )
    return {
        "plan_digest": plan_mod.plan_digest(plan),
        "rule": plan["rules"]["text"],
        "rows": rows,
        "packs_covered_by_the_enough_rows": moving,
        "packs_in_the_plan": len(plan["pairs"]),
        "pairs_rated": len(answered),
        "pairs_not_chosen": len(not_rated),
        "pairs_left_out": sum(bool(pair.get("no_embedding")) for pair in checked["pairs"]),
    }


def in_words(found: Mapping[str, Any]) -> list[str]:
    lines = [
        f"{found['pairs_rated']} pairs were rated; {found['pairs_not_chosen']} good pairs were not chosen for a set."
    ]
    if found["pairs_left_out"]:
        lines.append(
            f"{found['pairs_left_out']} pairs were left out: none of their embeddings is installed."
        )
    for row in found["rows"]:
        note = " (needs no row: StableNew does this step itself)" if row["needs_no_row"] else ""
        name = f"{row['family']} / {row['stage']} / {row['feature']}"
        lines.append(f"{name}: {row['verdict']}{note}. {row['reason']}.")
    lines.append(
        f"{found['packs_covered_by_the_enough_rows']} of {found['packs_in_the_plan']} packs in the plan use only "
        "features with enough evidence. No row was added to PROVEN_ON_COMFYUI."
    )
    return lines


__all__ = ["ENOUGH", "NOT_ENOUGH", "OPEN", "in_words", "judge", "verdict"]
