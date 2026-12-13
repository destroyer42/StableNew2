"""The records of a Storyboard Continue: what is asked, previewed and queued (PR-VID-STORY-380).

Plain data shared by ``StoryboardSubmissionService`` and its callers; nothing here reads or writes anything.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from src.video.storyboard import timestamp
from src.video.storyboard_motion import MotionTake
from src.video.storyboard_tree import MAX_ROWS, StoryboardTree, StoryboardTreeError, Take
from src.video.video_workflow_intent import parse_seed_input

Mode = Literal["parallel", "sequential"]


@dataclass(frozen=True, slots=True)
class ContinueRow:
    prompt: str
    negative_prompt: str
    #: Blank or ``random`` is drawn at admission; a whole number is used as given.
    seed: str
    #: STORY-MIX: the driving clip of a motion-driven take; ``None`` is a prompt-driven one, as ever.
    motion: MotionTake | None = None


@dataclass(frozen=True, slots=True)
class ContinueRequest:
    storyboard_id: str
    expected_revision: int
    #: A take id, or ``ROOT_PARENT``.
    parent_id: str
    #: 0-based index of the handoff frame in the parent's cut; ``None`` only for an image root.
    handoff_index: int | None
    mode: Mode
    rows: tuple[ContinueRow, ...]
    experimental_opt_in: bool = False
    #: The operator's licence confirmation for this Continue (``src/video/licence_attestation.py``); never saved.
    licence_attestation: Mapping[str, Any] | None = None
    #: V1-6: each prompt-driven take's length; ``None`` inherits the root's. A motion-driven row names its own.
    frame_count: int | None = None
    #: V1-6: the provenance-only motion intent record of the takes (D5); admission never reads it.
    motion_intent: Mapping[str, Any] | None = None
    #: CONT-1: the helper LoRA slots the takes run with (a continued clip's own); empty: none; ``None``: left to the root's settings.
    helper_loras: tuple[Mapping[str, Any], ...] | None = None
    #: CONT-EDIT: the provenance record of how the hand-off frame was chosen (``handoff_frame.Handoff.record``).
    handoff: Mapping[str, Any] | None = None
    #: SMOOTH-DEFAULT: smoothing of the takes' cut; only an explicit ``False`` records an off.
    smooth: bool = True
    #: RECIPES-3: the clip recipe the form was filled from (id, revision, edited keys); provenance only.
    recipe: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ContinuePreview:
    jobs: int
    segments: int
    lead_in_frames: int
    #: The length of each take's cut (parallel) or of the chain's whole cut (sequential), lead-in included.
    total_cut_frames: int
    fps: int
    workflow_id: str
    workflow_version: str
    #: Each row's seed intent (``random`` where the row left it blank); nothing is drawn by a preview.
    seeds: tuple[str, ...]
    #: STORY-MIX: what to say before queueing (warn, never block): the opt-in a motion-driven take needs, and the like.
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ContinueResult:
    job_ids: tuple[str, ...]
    take_ids: tuple[str, ...]
    tree: StoryboardTree


def check_rows(request: ContinueRequest) -> tuple[ContinueRow, ...]:
    """The rows of a Continue, or why they cannot be asked for."""

    rows = tuple(request.rows)
    if not 1 <= len(rows) <= MAX_ROWS:
        raise StoryboardTreeError(f"A Continue has 1 to {MAX_ROWS} rows, not {len(rows)}.")
    if request.mode not in ("parallel", "sequential"):
        raise StoryboardTreeError("A Continue is parallel or sequential.")
    for number, row in enumerate(rows, start=1):
        if not row.prompt.strip():
            raise StoryboardTreeError(f"Row {number} needs a positive prompt.")
        try:
            parse_seed_input(row.seed)
        except ValueError as exc:
            raise StoryboardTreeError(f"Row {number}: {exc}") from exc
    return rows


def draw_seeds(rows: tuple[ContinueRow, ...], draw: Callable[[], int]) -> tuple[str, ...]:
    """Blank or ``random`` rows draw a seed, redrawn until it differs from every other seed in the batch."""

    used = {row.seed.strip() for row in rows if row.seed.strip().lower() not in ("", "random")}
    seeds: list[str] = []
    for row in rows:
        text = row.seed.strip()
        if text.lower() in ("", "random"):
            text = str(draw())
            while text in used:
                text = str(draw())
            used.add(text)
        seeds.append(text)
    return tuple(seeds)


def pending_takes(
    request: ContinueRequest,
    rows: tuple[ContinueRow, ...],
    batch_id: str,
    new_id: Callable[[], str],
) -> tuple[Take, ...]:
    """The takes of a Continue as they are first recorded: no attempts yet."""

    now = timestamp()
    takes: list[Take] = []
    for position, row in enumerate(rows):
        chained = request.mode == "sequential" and position > 0
        takes.append(
            Take.from_dict(
                {
                    "take_id": new_id(),
                    "parent_id": takes[-1].take_id if chained else request.parent_id,
                    "handoff_index": None if chained else request.handoff_index,
                    "mode": request.mode,
                    "batch_id": batch_id,
                    "chain_position": position if request.mode == "sequential" else 0,
                    "segment_index": position if request.mode == "sequential" else 0,
                    "prompt": row.prompt,
                    "negative_prompt": row.negative_prompt,
                    "seed_intent": row.seed.strip(),
                    "attempts": [],
                    "replay_of": None,
                    "mark": "none",
                    "created_at": now,
                    **({} if row.motion is None else {"motion": row.motion.to_dict()}),
                }
            )
        )
    return tuple(takes)


__all__ = [
    "ContinuePreview",
    "ContinueRequest",
    "ContinueResult",
    "ContinueRow",
    "Mode",
    "check_rows",
    "draw_seeds",
    "pending_takes",
]
