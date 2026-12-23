"""REVIEW-LANES stage groups: one job's stage versions of one picture, reviewed together (design section 4.7).

A job that runs txt2img → ADetailer (→ upscale) writes one image per stage for each picture it makes. Those images are
one **group**: ordered by stage, the last is the **final** and the others are **earlier** versions. A job with one image
stage makes no group, so nothing changes for it.

Pure: everything is derived from an image's own embedded StableNew payload and the stage list of the job its embedded
job id names (the NJR snapshot), both read by the caller. No file name is used, so files named before NAME-INFO group
too.

The group key is the job id and the name of the job's first image in the chain (``stage_history``), not the job id
alone: a job with ``batch_size`` above one makes several pictures, each its own group. It is sent as the first 16 hex
of a SHA-256, so no job id or name leaves the PC.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.pipeline.output_naming import stage_id

#: The stages that write an image of their own; video stages make no stage group.
IMAGE_STAGES = ("txt2img", "img2img", "adetailer", "upscale")
#: The schema bounds ``order`` and ``of`` to 2..4 members.
MAX_MEMBERS = 4
FINAL = "final"
EARLIER = "earlier"
#: Owner setting (D4): earlier versions go to the phone paired with the final, or never ("Final only").
PAIR_THEM = "pair"
FINAL_ONLY = "final_only"
STAGE_VERSION_MODES = (PAIR_THEM, FINAL_ONLY)
#: Decision ``pair.role`` values (sync schema ``stage_pair``).
CHOSEN = "chosen"
SUPERSEDED = "superseded"
BOTH = "both"
NEITHER = "neither"


@dataclass(frozen=True)
class PairRef:
    """The stage group a decision belongs to (16 hex) and the member's part in it."""

    group: str
    role: str


@dataclass(frozen=True)
class StageMember:
    """One image's place in its group: the manifest ``stage_group`` object, plus its own stage (PC only)."""

    group: str
    order: int
    of: int
    stage_path: str
    stage: str

    @property
    def role(self) -> str:
        return FINAL if self.order == self.of else EARLIER

    def manifest(self) -> dict[str, Any]:
        """The manifest's ``stage_group`` (``$defs.stage_group``)."""

        return {
            "group": self.group,
            "order": self.order,
            "of": self.of,
            "role": self.role,
            "stage_path": self.stage_path,
        }


def group_id(job_id: str, root_name: str = "") -> str:
    """The opaque group key: the first 16 hex of the SHA-256 of the job id and the chain's first image name."""

    return hashlib.sha256(f"{job_id}\n{root_name}".encode()).hexdigest()[:16]


def job_image_stages(stage_types: Iterable[Any]) -> tuple[str, ...]:
    """The image-writing stages of a job, in order, from its enabled NJR stage types."""

    found = (stage_id(name) for name in stage_types)
    return tuple(stage for stage in found if stage in IMAGE_STAGES)


def enabled_stage_types(job: Mapping[str, Any]) -> list[str]:
    """The enabled stage types of a stored NJR snapshot (the ``normalized_job`` envelope or the bare record)."""

    record = job.get("normalized_job")
    record = record if isinstance(record, Mapping) else job
    stages = record.get("stages")
    listed = stages if isinstance(stages, (list, tuple)) else []
    return [
        str(stage.get("stage_type") or "")
        for stage in listed
        if isinstance(stage, Mapping) and stage.get("enabled", True)
    ]


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def recorded_job_id(payload: Mapping[str, Any]) -> str:
    """The job id an image's embedded payload names (``""`` when none)."""

    manifest = _mapping(payload.get("stage_manifest"))
    return str(payload.get("job_id") or manifest.get("job_id") or "").strip()


def member_of(payload: Mapping[str, Any], job_stages: Sequence[str]) -> StageMember | None:
    """The image's place in its job's stage group, or ``None`` when it is in none.

    ``payload`` is the image's embedded StableNew metadata; ``job_stages`` the image stages of the job its job id
    names (``job_image_stages``). ``None`` for a job with one image stage, an image whose stage the job does not list,
    and a chain whose recorded history does not match the job's stages (nothing is guessed).
    """

    job_id = recorded_job_id(payload)
    stages = tuple(job_stages)
    if not job_id or not 2 <= len(stages) <= MAX_MEMBERS or len(set(stages)) != len(stages):
        return None
    manifest = _mapping(payload.get("stage_manifest"))
    own = stage_id(payload.get("stage") or manifest.get("stage"))
    if own not in stages:
        return None
    order = stages.index(own) + 1
    history = payload.get("stage_history")
    entries = [_mapping(entry) for entry in history] if isinstance(history, list) else []
    earlier = entries[len(entries) - (order - 1) :] if order > 1 else []
    if len(earlier) != order - 1:
        return None
    if tuple(stage_id(entry.get("stage")) for entry in earlier) != stages[: order - 1]:
        return None
    root = earlier[0] if earlier else manifest
    root_name = str(root.get("name") or "")
    if not root_name:
        return None
    return StageMember(
        group=group_id(job_id, root_name),
        order=order,
        of=len(stages),
        stage_path="+".join(stages),
        stage=own,
    )


__all__ = [
    "BOTH",
    "CHOSEN",
    "EARLIER",
    "FINAL",
    "FINAL_ONLY",
    "IMAGE_STAGES",
    "MAX_MEMBERS",
    "NEITHER",
    "PAIR_THEM",
    "STAGE_VERSION_MODES",
    "PairRef",
    "SUPERSEDED",
    "StageMember",
    "enabled_stage_types",
    "group_id",
    "job_image_stages",
    "member_of",
    "recorded_job_id",
]
