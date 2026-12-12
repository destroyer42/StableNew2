"""Stage V-A: the one blind phone sitting of the 12 clips, and the reading of the owner's answers. No GPU.

The sitting is the CONT-3 same-person builder's (one clip and one source picture per item, neutral names, shuffled): the
picture is the character reference beside the clip's last frame, re-saved without metadata, and the clip is re-encoded from
the job's recorded frames. Three questions per item. Which frame source made a clip stays in ``same_person_key.json`` on
this PC.

The reading rule is a **proposal awaiting the owner** (the design's "at least 9 of 12 for the pick's frames" cannot be met
with 6 clips per source): the pick's end-Yes is at least 5 of 6 and not below the other source's.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image

from tools.qualification.cont3_svi_ref import sittings as base_sittings
from tools.qualification.ident_screen import clips_plan as plan_mod
from tools.qualification.ident_screen import sittings as stage1_sittings

TASK_ID = "ident-clips"
TITLE = "Identity clips"
SEED = 20261211
GAP = 16
INSTRUCTIONS = (
    "The picture shows the character on the left and this clip's last frame on the right. Play the whole clip, then answer. "
    "'At the end' compares the last frame with the character; 'throughout' is about every moment of the clip."
)
SAME = (("yes", "Yes"), ("partly", "Partly"), ("no", "No"))
KEEP = (("yes", "Yes"), ("no", "No"))
QUESTIONS = {
    "same_end": ("Same person at the end", SAME),
    "same_throughout": ("Same person throughout", SAME),
    "keep": ("Keep", KEEP),
}
SittingRefused = base_sittings.SittingRefused
register = base_sittings.register
encode_frames = base_sittings.encode_frames


def criteria() -> list[dict[str, Any]]:
    return [
        {
            "criterion_id": name,
            "label": label,
            "type": "enum",
            "required": True,
            "options": [{"value": value, "label": text} for value, text in options],
        }
        for name, (label, options) in QUESTIONS.items()
    ]


def side_by_side(reference: Path, last_frame: Path, target: Path) -> Path:
    """The reference (scaled to the frame's height) left of the last frame, as a new picture with no metadata."""

    with Image.open(last_frame) as frame_file:
        frame = frame_file.convert("RGB")
    with Image.open(reference) as reference_file:
        person = reference_file.convert("RGB")
    width = round(person.width * frame.height / person.height)
    person = person.resize((width, frame.height), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (width + GAP + frame.width, frame.height), (255, 255, 255))
    canvas.paste(person, (0, 0))
    canvas.paste(frame, (width + GAP, 0))
    target.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(target, format="PNG")
    return target


def build_sitting(
    plan: Mapping[str, Any],
    records: Mapping[str, Any],
    evidence: plan_mod.Evidence,
    work: Path,
    *,
    encode: base_sittings.Encoder = encode_frames,
) -> dict[str, Any]:
    """Build ``<work>/sitting`` from the collected clips; failed clips are left out and named in the result."""

    if records["plan_digest"] != plan_mod.plan_digest(plan):
        raise SittingRefused("the clips were collected for another plan digest")
    out_dir = work / "sitting"
    if out_dir.exists():
        raise SittingRefused(f"{out_dir} exists; sittings are never rebuilt over their answers")
    clips: dict[str, dict[str, Path]] = {}
    pictures: dict[str, Path] = {}
    left_out: list[str] = []
    for number, clip in enumerate(plan_mod.clips_of(plan), start=1):
        item = records["jobs"].get(clip.key)
        if not item or not item.get("ok") or not item.get("frames"):
            left_out.append(clip.key)
            continue
        frames = [Path(p) for p in item["frames"]]
        # numbered names: the movie takes its file name as its clip name, so no source goes into a file
        movie = work / "rating_clips" / f"clip_{number:02d}.mp4"
        if not movie.is_file():
            encode(frames, movie, int(plan["fps"]))
        clips[clip.key] = {clip.source: movie}
        pictures[clip.key] = side_by_side(
            evidence.references[clip.character],
            frames[-1],
            work / "rating_pictures" / f"clip_{number:02d}.png",
        )
    if not clips:
        raise SittingRefused("no clip was collected fine; there is nothing to rate")
    built = base_sittings.build_same_person_sitting(
        clips,
        pictures,
        plan["sources"],
        out_dir,
        task_id=TASK_ID,
        title=TITLE,
        seed=SEED,
        criteria=criteria(),
        instructions=INSTRUCTIONS,
    )
    return {**built, "left_out": left_out}


# ------------------------------------------------------------------ reading the answers


@dataclass
class SourceTally:
    """The owner's answers for one frame source's clips."""

    answered: int = 0
    end: dict[str, int] = field(default_factory=lambda: dict.fromkeys(("yes", "partly", "no"), 0))
    throughout: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(("yes", "partly", "no"), 0)
    )
    keep_yes: int = 0
    #: stage I "same person: Yes" among the first frames of the answered clips
    first_yes: int = 0

    @property
    def drift(self) -> int:
        """First-frame Yes minus end Yes."""

        return self.first_yes - self.end["yes"]


@dataclass
class Reading:
    outcome: str  # "holds", "does not hold" or "incomplete"
    tallies: dict[str, SourceTally]
    reason: str


def answers_of(work: Path) -> list[tuple[str, dict[str, str]]]:
    """``(clip key, values)`` of every answered item of the sitting."""

    key_file = work / "sitting" / "same_person_key.json"
    answers = work / "sitting" / "answers" / f"{TASK_ID}.json"
    if not key_file.is_file() or not answers.is_file():
        raise SittingRefused("the sitting is not built or not rated yet")
    key = json.loads(key_file.read_text(encoding="utf-8"))["key"]
    document = json.loads(answers.read_text(encoding="utf-8"))
    return [(key[a["item_id"]]["case_id"], dict(a["values"])) for a in document.get("answers", [])]


def first_frame_answers(run_dir: Path) -> dict[str, str]:
    """Stage I job id -> the owner's "same person" answer for that picture (read from the stage I sitting)."""

    rows, waiting = stage1_sittings.answered(run_dir / "sittings")
    if waiting:
        raise SittingRefused(f"the stage I answers are not under {run_dir / 'sittings'}")
    return {key["job_id"]: values.get("same_person", "") for key, values in rows}


def read_answers(
    plan: Mapping[str, Any],
    answers: Sequence[tuple[str, Mapping[str, str]]],
    first_frames: Mapping[str, str],
) -> Reading:
    """Per source: end-Yes, throughout-Yes, keep and drift; then the proposed rule."""

    clips = {clip.key: clip for clip in plan_mod.clips_of(plan)}
    tallies = {source: SourceTally() for source in plan["sources"]}
    seen: set[str] = set()
    for clip_key, values in answers:
        clip = clips[clip_key]
        if clip_key in seen or any(values.get(q) not in dict(QUESTIONS[q][1]) for q in QUESTIONS):
            continue
        if clip.frame_job_id not in first_frames:
            raise SittingRefused(f"stage I has no answer for the first frame {clip.frame_job_id}")
        seen.add(clip_key)
        tally = tallies[clip.source]
        tally.answered += 1
        tally.end[values["same_end"]] += 1
        tally.throughout[values["same_throughout"]] += 1
        tally.keep_yes += values["keep"] == "yes"
        tally.first_yes += first_frames[clip.frame_job_id] == "yes"
    rule = plan["reading"]
    pick, other = tallies[rule["pick"]], tallies[rule["other"]]
    short = [
        f"{source} {t.answered} of {rule['of']}"
        for source, t in tallies.items()
        if t.answered < rule["of"]
    ]
    if short:
        return Reading(
            "incomplete", tallies, f"not every clip is answered or completed ({', '.join(short)})"
        )
    held = pick.end["yes"] >= rule["end_yes_min"] and pick.end["yes"] >= other.end["yes"]
    detail = (
        f"{rule['pick']} end-Yes {pick.end['yes']} of {rule['of']} (needs {rule['end_yes_min']}), "
        f"{rule['other']} {other.end['yes']}"
    )
    consequence = rule["if_holds"] if held else rule["otherwise"]
    return Reading("holds" if held else "does not hold", tallies, f"{detail}: {consequence}")
