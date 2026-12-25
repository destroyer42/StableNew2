"""The three blind sittings of the CONT-4 check, built from the collected clips.

* **pairs**: for each case where both arms made both hops, the two rating clips side by side (A or B at random), five
  questions (same person, anatomy, motion, artifacts, keep). 8 pairs x 5 = 40 answers.
* **single**: each of the 16 hop clips alone, two questions (same person, natural). 32 answers.
* **reach**: the first four cases' reach clips, arm against arm, two questions (motion, keep). 8 answers, described only.

Nothing the phone shows says which arm, engine or case a clip is: items are ``pNN`` / ``sNN`` / ``rNN``, files are
``<item>_A.mp4``, titles are "Continue check: ...". The key from item to arm and case stays in the sitting folder
(``pairwise_key.json`` and ``same_person_key.json``), never in a spec.

The rating clip of an arm and case is the 16 CONT-3 lead frames, then hop 1 from its second frame to that arm's own
hand-off frame, then hop 2 from its second frame; a reach clip is the 16 lead frames and the reach frames from the second.
The picture the owner compares with is the case's original crop.
"""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; its items are built by the cont3 study.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.app.review_gateway_ratings import default_rating_folder
from tools.qualification.cont3_svi_ref import sittings as base
from tools.qualification.cont3_svi_ref.sittings import (
    Encoder,
    SittingRefused,
    encode_frames,
    register,
)
from tools.qualification.cont4_anchor import plan as plan_mod

SEED = 404
PAIRS_TASK = "continue-check-pairs"
REACH_TASK = "continue-check-reach"
SINGLE_TASK = "continue-check-single"
PAIRS_TITLE = "Continue check: pairs"
REACH_TITLE = "Continue check: second pairs"
SINGLE_TITLE = "Continue check: single clips"
QUESTIONS = dict(base.QUESTIONS)
REACH_QUESTIONS = {"motion": QUESTIONS["motion"], "keep": QUESTIONS["keep"]}
SINGLE_INSTRUCTIONS = (
    "Play the clip and compare it with the picture. Answer each question: Yes, Partly or No."
)
_OPTIONS = [{"value": v, "label": label} for v, label in base.SAME_PERSON_VALUES]


def single_criteria(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The two single-clip questions, in the plan's own wording (the Yes / Partly / No tail is the option list)."""

    return [
        {
            "criterion_id": name,
            "label": str(text).removesuffix(" Yes / Partly / No").strip(),
            "type": "enum",
            "required": True,
            "options": _OPTIONS,
        }
        for name, text in plan["single_questions"].items()
    ]


def _frames(record: Mapping[str, Any], key: str) -> list[str] | None:
    job = record["jobs"].get(key)
    return list(job["frames"]) if job and job.get("ok") and job.get("frames") else None


def rating_frames(
    plan: Mapping[str, Any],
    evidence: Mapping[str, plan_mod.Evidence],
    phase1: Mapping[str, Any],
    phase2: Mapping[str, Any] | None,
    arm: str,
    case: str,
    stage: str,
) -> list[Path] | None:
    """The frames of one rating clip, or ``None`` when a clip it needs does not exist (the pair is then absent)."""

    lead = list(evidence[case].lead)
    if stage == "reach":
        reach = _frames(phase1, f"reach:{arm}:{case}")
        return None if reach is None else [*lead, *map(Path, reach[1:])]
    hop1 = _frames(phase1, f"hop1:{arm}:{case}")
    handoff = phase1.get("handoffs", {}).get(arm, {}).get(case)
    hop2 = _frames(phase2, f"hop2:{arm}:{case}") if phase2 else None
    if hop1 is None or handoff is None or hop2 is None:
        return None
    return [*lead, *map(Path, hop1[1 : int(handoff["index"]) + 1]), *map(Path, hop2[1:])]


def build_rating_clips(
    plan: Mapping[str, Any],
    evidence: Mapping[str, plan_mod.Evidence],
    phase1: Mapping[str, Any],
    phase2: Mapping[str, Any] | None,
    out_dir: Path,
    *,
    stage: str,
    encode: Encoder = encode_frames,
) -> dict[str, dict[str, Path]]:
    """``case -> {arm: clip}`` for the clips that exist; a case missing an arm's clip is left out of every pair."""

    out_dir.mkdir(parents=True, exist_ok=True)
    clips: dict[str, dict[str, Path]] = {}
    for case in evidence:
        for arm in plan_mod.ARMS:
            frames = rating_frames(plan, evidence, phase1, phase2, arm, case, stage)
            if frames is None:
                continue
            target = out_dir / f"{case}__{arm}.mp4"
            if not target.exists():
                encode(frames, target, plan["fps"])
            clips.setdefault(case, {})[arm] = target
    return clips


def _both(clips: Mapping[str, Mapping[str, Path]]) -> dict[str, dict[str, Path]]:
    return {case: dict(arms) for case, arms in clips.items() if set(plan_mod.ARMS) <= set(arms)}


def build_sittings(
    plan: Mapping[str, Any],
    evidence: Mapping[str, plan_mod.Evidence],
    phase1: Mapping[str, Any],
    phase2: Mapping[str, Any],
    work: Path,
    *,
    encode: Encoder = encode_frames,
) -> dict[str, Any]:
    """Build the three sittings under ``<work>/sittings`` (refuses to rebuild over one: it may hold answers)."""

    root = work / "sittings"
    for name in ("pairs", "reach", "single"):
        if (root / name).exists():
            raise SittingRefused(
                f"{root / name} exists; sittings are never rebuilt over their answers"
            )
    pictures = {case: item.crop for case, item in evidence.items()}
    hop = build_rating_clips(
        plan, evidence, phase1, phase2, work / "rating_clips" / "hop", stage="hop", encode=encode
    )
    reach = build_rating_clips(
        plan, evidence, phase1, None, work / "rating_clips" / "reach", stage="reach", encode=encode
    )
    result: dict[str, Any] = {}
    pairs = _both(hop)
    result["pairs"] = (
        {
            **base.build_pairs_sitting(
                pairs,
                pictures,
                "a",
                "b",
                root / "pairs",
                task_id=PAIRS_TASK,
                title=PAIRS_TITLE,
                seed=SEED,
            ),
            "count": len(pairs),
        }
        if pairs
        else {"count": 0}
    )
    reach_pairs = _both(reach)
    result["reach"] = (
        {
            **base.build_pairs_sitting(
                reach_pairs,
                pictures,
                "a",
                "b",
                root / "reach",
                task_id=REACH_TASK,
                title=REACH_TITLE,
                seed=SEED,
                questions=REACH_QUESTIONS,
            ),
            "count": len(reach_pairs),
        }
        if reach_pairs
        else {"count": 0}
    )
    if hop:
        result["single"] = base.build_same_person_sitting(
            hop,
            pictures,
            plan_mod.ARMS,
            root / "single",
            task_id=SINGLE_TASK,
            title=SINGLE_TITLE,
            seed=SEED,
            criteria=single_criteria(plan),
            instructions=SINGLE_INSTRUCTIONS,
        )
    else:
        result["single"] = {"items": 0}
    return result


def register_all(work: Path, rating_folder: Path | None = None) -> list[Path]:
    """Register each built sitting for the phone's To rate tab, in the folder the app reads (``default_rating_folder()``)."""

    folder = rating_folder if rating_folder is not None else default_rating_folder()
    registered = []
    for name in ("pairs", "single", "reach"):
        spec = work / "sittings" / name / "rating_set.json"
        if spec.is_file():
            registered.append(register(spec, folder))
    return registered


def read_spec(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


__all__: Sequence[str] = [
    "PAIRS_TASK",
    "REACH_TASK",
    "SINGLE_TASK",
    "SittingRefused",
    "build_rating_clips",
    "build_sittings",
    "rating_frames",
    "register_all",
    "single_criteria",
]
