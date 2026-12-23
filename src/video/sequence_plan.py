"""The typed, frozen plan of a multi-segment video job (PR-VID-SEQ-330-CORE).

One immutable NJR carries one ``SequencePlan`` under its video stage config's ``sequence_metadata``. The plan is
built and validated once, at admission (``src/video/sequence_admission.py``), and every value a segment needs is
concrete in it: the seed, the frame count, the backend workflow identity, the prompts and, for an authored anchor,
the image's hash. Nothing is chosen at run time, so a replay or a resume sees exactly what was queued.

The plan carries its own canonical digest (``plan_digest``). A plan whose content no longer matches its digest is not
loadable, so a resume, a replay and the runner can all prove they are executing what was admitted.

This module is pure data and arithmetic: no file access, queue, GUI or backend. ``SequencePlan.validate`` lists every
structural reason a plan cannot run; the backend-specific rules (legal frame counts, supported workflows) live with the
admission code that can see the workflow registry.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from src.utils import shared_ranges as ranges

SEQUENCE_PLAN_SCHEMA: Final = "stablenew.video_sequence_plan.v1"
#: The frozen execution policy a plan was admitted under (overlap semantics, anchor rules, assembly path). A runner
#: that does not know the version refuses the plan rather than executing it under different rules.
SEQUENCE_POLICY_VERSION: Final = "stablenew.video_sequence_policy.v1"
#: Policy v2 (PR-VID-STORY-380): a storyboard take. The plan carries its ``StoryboardPlanLink``; an optional lead-in
#: (the exact frame the take continues from) makes segment 0 overlap that handoff frame by one. v1 plans are untouched.
SEQUENCE_POLICY_VERSION_V2: Final = "stablenew.video_sequence_policy.v2"
SEQUENCE_POLICIES: Final = (SEQUENCE_POLICY_VERSION, SEQUENCE_POLICY_VERSION_V2)
#: The parent of a take that starts from the storyboard's root (no lead-in).
ROOT_PARENT: Final = "root"

#: Segments one job may run, and the total generation budget (12 segments at the 81-frame Wan maximum).
MAX_SEQUENCE_SEGMENTS: Final = 12
MAX_SEQUENCE_TOTAL_FRAMES: Final = 972
MIN_SEQUENCE_SEGMENTS: Final = 1

STAGE_VIDEO_WORKFLOW: Final = "video_workflow"
STAGE_SVD_NATIVE: Final = "svd_native"
SEQUENCE_STAGES: Final = (STAGE_VIDEO_WORKFLOW, STAGE_SVD_NATIVE)
#: The backend each sequence stage runs on.
BACKEND_COMFY: Final = "comfy"
BACKEND_SVD_NATIVE: Final = "svd_native"
BACKEND_FOR_STAGE: Final = {
    STAGE_VIDEO_WORKFLOW: BACKEND_COMFY,
    STAGE_SVD_NATIVE: BACKEND_SVD_NATIVE,
}

#: Segment 0 starts from the job's own frozen source image.
ANCHOR_SOURCE: Final = "source"
#: A later segment starts from the exact last frame of the segment before it.
ANCHOR_CARRY: Final = "carry_last_frame"
#: A later segment starts from an authored image, hashed at admission and re-verified before dispatch.
ANCHOR_PROVIDED: Final = "provided"
ANCHOR_POLICIES: Final = (ANCHOR_SOURCE, ANCHOR_CARRY, ANCHOR_PROVIDED)

#: Leading frames dropped from a later segment when its intent does not say: a carried anchor's first generated frame
#: re-renders the anchor itself; an authored anchor is not part of the previous segment, so nothing repeats.
DEFAULT_OVERLAP_CARRY: Final = 1
DEFAULT_OVERLAP_PROVIDED: Final = 0

#: Anchors are images; a video file (or anything else) is refused rather than "decoded for you".
ANCHOR_IMAGE_SUFFIXES: Final = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})

#: Opt-in tone matching of later segments to the first frame of segment 0.
COLOR_ALGORITHM: Final = "per_channel_histogram_lut.v1"
COLOR_REFERENCE: Final = "segment0_first_frame"

MIN_FPS: Final = 1
MAX_FPS: Final = 120
MAX_SEED_WORKFLOW: Final = ranges.MAX_VIDEO_SEED
MAX_SEED_SVD: Final = ranges.MAX_IMAGE_SEED

#: VUX-9c: the one declared frame-rate join.  A segment made at a lower rate is interpolated with RIFE x4, then the frame
#: nearest in time to each output frame is taken; without RIFE the nearest native frame is taken (it judders).  An
#: output frame that falls exactly on a native frame is always that native frame, so the hand-off frame is kept exactly.
FPS_CONVERSION_RIFE_X4_NEAREST: Final = "rife_x4_nearest"
FPS_CONVERSIONS: Final = (FPS_CONVERSION_RIFE_X4_NEAREST,)
#: The RIFE factor of the join; the plan's rate is at most this many times a segment's own rate.
FPS_CONVERSION_FACTOR: Final = 4
#: VUX-9c: the longest dissolve from the hand-off frame into the next segment (one second at 24 fps).
MAX_SEAM_BLEND_FRAMES: Final = 24

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CLIP_NAME = re.compile(r"[^A-Za-z0-9._-]+")

SEGMENT_KEYS: Final = frozenset(
    {
        "index",
        "seed",
        "frame_count",
        "workflow_id",
        "workflow_version",
        "prompt",
        "negative_prompt",
        "anchor_policy",
        "anchor_path",
        "anchor_sha256",
        "overlap_frames",
        "driver",
        "fps",
        "seam_blend_frames",
        "helper_loras",
        "ltx_loras",
        "camera_join",
    }
)
#: VUX-9b: a driven segment's frozen driver (absent from a segment without one, so older digests are unchanged).
DRIVER_KEYS: Final = frozenset(
    {"pose_path", "pose_sha256", "window_start", "window_end", "prepared_motion_source", "controls"}
)
ASSEMBLY_KEYS: Final = frozenset({"enabled", "clip_name", "quality", "codec", "fps_conversion"})
COLOR_KEYS: Final = frozenset({"enabled", "algorithm", "reference"})
SOURCE_KEYS: Final = frozenset({"path", "sha256"})
#: STORY-MIX: the original picture as it is uploaded (``path``, ``sha256``) and the file it was cut from.
IDENTITY_KEYS: Final = frozenset({"path", "sha256", "original_path", "original_sha256"})
PLAN_KEYS: Final = frozenset(
    {
        "schema",
        "policy_version",
        "plan_digest",
        "sequence_id",
        "stage",
        "backend",
        "model_id",
        "experimental_opt_in",
        "fps",
        "segments",
        "assembly",
        "color_match",
        "source",
        "continuity",
        "plan_origin",
        "target_width",
        "target_height",
        "storyboard",
        "identity",
    }
)
LEAD_IN_KEYS: Final = frozenset(
    {"manifest_path", "manifest_sha256", "frame_count", "handoff_path", "handoff_sha256"}
)
STORYBOARD_LINK_KEYS: Final = frozenset(
    {"storyboard_id", "parent_id", "take_ids", "handoff_index", "lead_in"}
)


class SequencePlanError(ValueError):
    """A plan (or the intent it is built from) is malformed; the message is written for the operator."""


def _unknown(kind: str, data: Mapping[str, Any], allowed: frozenset[str]) -> None:
    extra = sorted(set(data) - allowed)
    if extra:
        raise SequencePlanError(
            f"unknown {kind} field(s) {', '.join(repr(key) for key in extra)}; "
            f"only {', '.join(sorted(allowed))} may be set"
        )


def sanitize_clip_name(name: Any) -> str:
    cleaned = _CLIP_NAME.sub("_", str(name or "").strip()).strip("._-")
    return cleaned[:80] or "sequence"


def default_overlap(anchor_policy: str, position: int) -> int:
    """The overlap an intent that does not state one gets (segment 0 has nothing before it)."""

    if position == 0:
        return 0
    return DEFAULT_OVERLAP_CARRY if anchor_policy == ANCHOR_CARRY else DEFAULT_OVERLAP_PROVIDED


def _optional_text(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _optional_mapping(value: Any, *, kind: str) -> dict[str, Any] | None:
    if value is None or value == {}:
        return None
    if not isinstance(value, Mapping):
        raise SequencePlanError(f"the sequence {kind} must be a mapping")
    frozen: dict[str, Any] = json.loads(json.dumps(dict(value), sort_keys=True, default=str))
    return frozen


@dataclass(frozen=True, slots=True)
class SegmentDriver:
    """The driving video one driven segment follows, frozen at admission (VUX-9b).

    ``pose_path``/``pose_sha256`` are the clip the graph reads: the prepared clip when there is a preparation record,
    else the driver itself.  ``window_start``/``window_end`` (end exclusive) place the segment on the driven timeline
    of the two-shot plan (``src/video/two_shot_plan.py``); the clip holds exactly those frames, so a window that does
    not start at 0 needs a prepared clip.  ``controls`` are the segment's frozen operator controls."""

    pose_path: str
    pose_sha256: str
    window_start: int
    window_end: int
    prepared_motion_source: Mapping[str, Any] | None = None
    controls: Mapping[str, Any] | None = None

    @property
    def frames(self) -> int:
        return self.window_end - self.window_start

    def to_dict(self) -> dict[str, Any]:
        return {
            "pose_path": self.pose_path,
            "pose_sha256": self.pose_sha256,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "prepared_motion_source": None
            if self.prepared_motion_source is None
            else _frozen_json(self.prepared_motion_source),
            "controls": None if self.controls is None else _frozen_json(self.controls),
        }

    @classmethod
    def from_dict(cls, data: Any) -> SegmentDriver:
        if not isinstance(data, Mapping):
            raise SequencePlanError("a segment driver must be a mapping")
        _unknown("segment driver", data, DRIVER_KEYS)
        prepared, controls = data.get("prepared_motion_source"), data.get("controls")
        for name, value in (("prepared_motion_source", prepared), ("controls", controls)):
            if value is not None and not isinstance(value, Mapping):
                raise SequencePlanError(f"the segment driver {name} must be a mapping")
        try:
            return cls(
                pose_path=str(data["pose_path"] or ""),
                pose_sha256=str(data["pose_sha256"] or ""),
                window_start=_strict_int(data["window_start"]),
                window_end=_strict_int(data["window_end"]),
                prepared_motion_source=None if prepared is None else _frozen_json(prepared),
                controls=None if controls is None else _frozen_json(controls),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise SequencePlanError(f"a segment driver is malformed: {exc}") from exc

    def problems(self, label: str, frame_count: int) -> list[str]:
        """Every structural reason this driver cannot drive a ``frame_count``-frame segment (no file access)."""

        errors: list[str] = []
        if not self.pose_path.strip():
            errors.append(f"{label} driver names no driving video")
        if not _SHA256.match(self.pose_sha256):
            errors.append(f"{label} driver has no recorded SHA-256")
        if self.window_start < 0 or self.window_end <= self.window_start:
            errors.append(
                f"{label} driver window {self.window_start}-{self.window_end} is empty or starts before 0"
            )
        elif self.frames != frame_count:
            errors.append(
                f"{label} driver window holds {self.frames} frames but the segment generates {frame_count}"
            )
        prepared = self.prepared_motion_source
        if prepared is None:
            if self.window_start:
                errors.append(
                    f"{label} driver window starts at frame {self.window_start}, which needs a prepared clip "
                    "(a driving video is followed from its first frame)"
                )
        else:
            derived = prepared.get("derived")
            derived = derived if isinstance(derived, Mapping) else {}
            if (str(derived.get("path") or ""), str(derived.get("sha256") or "")) != (
                self.pose_path,
                self.pose_sha256,
            ):
                errors.append(f"{label} driver is not the prepared clip its record describes")
        return errors


def _strict_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"expected a whole number, got {value!r}")
    return value


def _plain(value: Any) -> Any:
    """``value`` with every nested mapping a dict and every sequence a list (an NJR's frozen maps included)."""

    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _frozen_json(value: Mapping[str, Any]) -> dict[str, Any]:
    frozen: dict[str, Any] = json.loads(json.dumps(_plain(value), sort_keys=True, default=str))
    return frozen


def _lora_records(value: Any, name: str = "helper_loras") -> tuple[Mapping[str, Any], ...] | None:
    """A segment's frozen helper block, deep-copied (``None``: the segment states none)."""

    if value is None:
        return None
    if (
        not isinstance(value, (list, tuple))
        or not value
        or not all(isinstance(slot, Mapping) for slot in value)
    ):
        raise ValueError(f"a segment's {name} must be a non-empty list of frozen slots")
    return tuple(_frozen_json(slot) for slot in value)


def strict_switch(value: Any, *, name: str) -> bool:
    """A JSON true or false; anything else (``1``, ``"false"``) is refused rather than guessed at."""

    if not isinstance(value, bool):
        raise SequencePlanError(f"{name} must be true or false, got {value!r}")
    return value


@dataclass(frozen=True, slots=True)
class SegmentSpec:
    """Everything one segment needs, concrete."""

    index: int
    seed: int
    frame_count: int
    anchor_policy: str
    workflow_id: str | None = None
    workflow_version: str | None = None
    prompt: str = ""
    negative_prompt: str = ""
    anchor_path: str | None = None
    anchor_sha256: str | None = None
    #: Leading frames dropped from this segment in the assembled movie (they re-render the anchor frame).
    overlap_frames: int = 0
    #: VUX-9b: the driving video this segment follows; ``None`` (and no key at all) for a prompt-only segment.
    driver: SegmentDriver | None = None
    #: VUX-9c: the rate this segment's workflow makes frames at, when it is not the plan's (``None``, and no key at
    #: all, when it is).  Assembly converts it to the plan's rate with the plan's declared ``fps_conversion``.
    fps: int | None = None
    #: VUX-9c: how many of this segment's first kept frames dissolve from the hand-off frame (the cut's frame before
    #: them).  0, and no key at all, is a hard cut as before.  The frame count is unchanged.
    seam_blend_frames: int = 0
    #: LIM-SEQ: the pinned helper LoRAs this segment's graph chains (``wan_helper_loras`` frozen records, each file's
    #: name, size and SHA-256 included).  ``None``, and no key at all, for a segment without them, so every older plan's
    #: digest stays byte-identical; a stored plan whose segments have none inherits the job's own record (CONT-1).
    helper_loras: tuple[Mapping[str, Any], ...] | None = None
    #: The LTX-2 LoRA record this segment's graph loads, by the same rules (``ltx25_loras``).
    ltx_loras: tuple[Mapping[str, Any], ...] | None = None
    #: JOIN-CAM-2: carry the camera of the cut before this segment into its first frames (``join_camera_step``).
    #: ``False``, and no key at all, for every other segment; an older build refuses a plan that has the key.
    camera_join: bool = False

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "index": self.index,
            "seed": self.seed,
            "frame_count": self.frame_count,
            "workflow_id": self.workflow_id,
            "workflow_version": self.workflow_version,
            "prompt": self.prompt,
            "negative_prompt": self.negative_prompt,
            "anchor_policy": self.anchor_policy,
            "anchor_path": self.anchor_path,
            "anchor_sha256": self.anchor_sha256,
            "overlap_frames": self.overlap_frames,
        }
        # Only a driven segment has the key, so every older plan's digest stays byte-identical.
        if self.driver is not None:
            data["driver"] = self.driver.to_dict()
        # VUX-9c: likewise only a segment at another rate, or with a seam blend, has these keys.
        if self.fps is not None:
            data["fps"] = self.fps
        if self.seam_blend_frames:
            data["seam_blend_frames"] = self.seam_blend_frames
        if self.helper_loras is not None:
            data["helper_loras"] = [_frozen_json(slot) for slot in self.helper_loras]
        if self.ltx_loras is not None:
            data["ltx_loras"] = [_frozen_json(slot) for slot in self.ltx_loras]
        if self.camera_join:
            data["camera_join"] = True
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SegmentSpec:
        if not isinstance(data, Mapping):
            raise SequencePlanError("a sequence segment must be a mapping")
        _unknown("segment", data, SEGMENT_KEYS)
        try:
            return cls(
                index=int(data["index"]),
                seed=int(data["seed"]),
                frame_count=int(data["frame_count"]),
                anchor_policy=str(data["anchor_policy"]),
                workflow_id=_optional_text(data.get("workflow_id")),
                workflow_version=_optional_text(data.get("workflow_version")),
                prompt=str(data.get("prompt") or ""),
                negative_prompt=str(data.get("negative_prompt") or ""),
                anchor_path=_optional_text(data.get("anchor_path")),
                anchor_sha256=_optional_text(data.get("anchor_sha256")),
                overlap_frames=int(data["overlap_frames"]),
                driver=None
                if data.get("driver") is None
                else SegmentDriver.from_dict(data["driver"]),
                fps=None if data.get("fps") is None else _strict_int(data["fps"]),
                seam_blend_frames=_strict_int(data.get("seam_blend_frames", 0)),
                helper_loras=_lora_records(data.get("helper_loras")),
                ltx_loras=_lora_records(data.get("ltx_loras"), "ltx_loras"),
                camera_join=strict_switch(data.get("camera_join", False), name="camera_join"),
            )
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, SequencePlanError):
                raise
            raise SequencePlanError(f"a sequence segment is malformed: {exc}") from exc


@dataclass(frozen=True, slots=True)
class SequenceAssembly:
    """The one movie assembled from the segments' frames inside this job (an ASM-332 frame sequence).

    The sequence joins segments with exact frame trims (cuts); a crossfade that overlaps segments is not offered, so a
    ``transition`` key is refused as an unknown field rather than silently ignored.  (A segment's ``seam_blend_frames``
    dissolves frames in place and keeps the count.)  ``fps_conversion`` (VUX-9c) is the declared frame-rate join that a
    segment at another rate needs; it is empty, and absent from the digest, otherwise."""

    enabled: bool = True
    clip_name: str = "sequence"
    quality: str = "balanced"
    codec: str = "libx264"
    fps_conversion: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "enabled": self.enabled,
            "clip_name": self.clip_name,
            "quality": self.quality,
            "codec": self.codec,
        }
        # Only a plan with a frame-rate join has the key, so every older plan's digest stays byte-identical.
        if self.fps_conversion:
            data["fps_conversion"] = self.fps_conversion
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SequenceAssembly:
        if not isinstance(data, Mapping):
            raise SequencePlanError("the sequence assembly must be a mapping")
        _unknown("assembly", data, ASSEMBLY_KEYS)
        conversion = str(data.get("fps_conversion") or "").strip()
        if conversion and conversion not in FPS_CONVERSIONS:
            raise SequencePlanError(
                f"unknown frame-rate conversion {conversion!r}; only {', '.join(FPS_CONVERSIONS)} is declared"
            )
        return cls(
            enabled=bool(data.get("enabled", True)),
            clip_name=sanitize_clip_name(data.get("clip_name") or "sequence"),
            quality=str(data.get("quality") or "balanced"),
            codec=str(data.get("codec") or "libx264"),
            fps_conversion=conversion,
        )


@dataclass(frozen=True, slots=True)
class SequenceColorMatch:
    """Opt-in tone matching of later segments' assembled frames to the first frame of segment 0 (off by default)."""

    enabled: bool = False
    algorithm: str = COLOR_ALGORITHM
    reference: str = COLOR_REFERENCE

    def to_dict(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "algorithm": self.algorithm, "reference": self.reference}

    @classmethod
    def from_value(cls, value: Any) -> SequenceColorMatch:
        """From an intent (``True``/``False`` or ``{"enabled": ...}``) or a frozen plan's mapping."""

        if isinstance(value, SequenceColorMatch):
            return value
        if value is None:
            return cls()
        if isinstance(value, bool):
            return cls(enabled=value)
        if not isinstance(value, Mapping):
            raise SequencePlanError("color_match must be true, false or a mapping")
        _unknown("color_match", value, COLOR_KEYS)
        match = cls(
            enabled=bool(value.get("enabled", False)),
            algorithm=str(value.get("algorithm") or COLOR_ALGORITHM),
            reference=str(value.get("reference") or COLOR_REFERENCE),
        )
        if match.algorithm != COLOR_ALGORITHM or match.reference != COLOR_REFERENCE:
            raise SequencePlanError(
                f"colour matching supports {COLOR_ALGORITHM} against {COLOR_REFERENCE} only"
            )
        return match


@dataclass(frozen=True, slots=True)
class StoryboardLeadIn:
    """The exact parent frames a storyboard take continues from: the cut manifest and its handoff frame."""

    manifest_path: str
    manifest_sha256: str
    #: K: the parent cut's frame count up to and including the handoff frame (the lead-in).
    frame_count: int
    handoff_path: str
    handoff_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_path": self.manifest_path,
            "manifest_sha256": self.manifest_sha256,
            "frame_count": self.frame_count,
            "handoff_path": self.handoff_path,
            "handoff_sha256": self.handoff_sha256,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StoryboardLeadIn:
        if not isinstance(data, Mapping):
            raise SequencePlanError("the storyboard lead-in must be a mapping")
        _unknown("storyboard lead-in", data, LEAD_IN_KEYS)
        try:
            return cls(
                manifest_path=str(data["manifest_path"]),
                manifest_sha256=str(data["manifest_sha256"]),
                frame_count=int(data["frame_count"]),
                handoff_path=str(data["handoff_path"]),
                handoff_sha256=str(data["handoff_sha256"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise SequencePlanError(f"the storyboard lead-in is malformed: {exc}") from exc


@dataclass(frozen=True, slots=True)
class StoryboardPlanLink:
    """Where a v2 plan's takes sit in the storyboard tree: its parent, one take id per segment and the lead-in."""

    storyboard_id: str
    #: A take id, or ``ROOT_PARENT`` when the takes start from the storyboard's root.
    parent_id: str
    #: One take id per segment, in segment order.
    take_ids: tuple[str, ...]
    #: The 0-based index of the handoff frame in the parent cut (``None`` without a lead-in).
    handoff_index: int | None
    lead_in: StoryboardLeadIn | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "storyboard_id": self.storyboard_id,
            "parent_id": self.parent_id,
            "take_ids": list(self.take_ids),
            "handoff_index": self.handoff_index,
            "lead_in": None if self.lead_in is None else self.lead_in.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StoryboardPlanLink:
        if not isinstance(data, Mapping):
            raise SequencePlanError("the storyboard link must be a mapping")
        _unknown("storyboard link", data, STORYBOARD_LINK_KEYS)
        raw_ids = data.get("take_ids")
        if not isinstance(raw_ids, (list, tuple)):
            raise SequencePlanError("the storyboard link take_ids must be a list")
        lead_in = data.get("lead_in")
        try:
            return cls(
                storyboard_id=str(data["storyboard_id"]),
                parent_id=str(data["parent_id"]),
                take_ids=tuple(str(item) for item in raw_ids),
                handoff_index=None
                if data.get("handoff_index") is None
                else int(data["handoff_index"]),
                lead_in=None if lead_in is None else StoryboardLeadIn.from_dict(lead_in),
            )
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, SequencePlanError):
                raise
            raise SequencePlanError(f"the storyboard link is malformed: {exc}") from exc


@dataclass(frozen=True, slots=True)
class SequencePlan:
    sequence_id: str
    stage: str
    #: The frame rate every segment plays at, and the assembled movie is encoded at.
    fps: int
    segments: tuple[SegmentSpec, ...]
    assembly: SequenceAssembly = SequenceAssembly()
    color_match: SequenceColorMatch = SequenceColorMatch()
    #: ``comfy`` or ``svd_native``: the one backend every segment runs on.
    backend: str = BACKEND_COMFY
    #: The native SVD model every segment uses (``None`` for a Comfy workflow, whose identity is per segment).
    model_id: str | None = None
    #: The job's own, recorded opt-in for experimental workflows (never a global switch).
    experimental_opt_in: bool = False
    #: Segment 0's frozen input: ``{"path", "sha256"}`` of the exact image the first segment starts from.
    source: Mapping[str, Any] | None = None
    #: Provenance carried unchanged from the admitting surface (continuity pack link, planning origin).
    continuity: Mapping[str, Any] | None = None
    plan_origin: Mapping[str, Any] | None = None
    #: The frozen pixel size of segment 0 (for a workflow stage), against which an authored anchor's shape is checked.
    target_width: int | None = None
    target_height: int | None = None
    policy_version: str = SEQUENCE_POLICY_VERSION
    schema: str = SEQUENCE_PLAN_SCHEMA
    #: The storyboard link of a v2 plan; ``None`` (and absent from the digest) for every v1 plan.
    storyboard: StoryboardPlanLink | None = None
    #: STORY-MIX: the picture a motion-driven take re-reads, ``IDENTITY_KEYS``: the Storyboard's original picture cut to
    #: the plan's size, and where it came from.  ``None``, and no key at all, when no segment reads one.
    identity: Mapping[str, Any] | None = None

    @property
    def total_frames(self) -> int:
        """Frames generated, each segment at its own rate (the generation budget counts these)."""

        return sum(segment.frame_count for segment in self.segments)

    def segment_fps(self, segment: SegmentSpec) -> int:
        """The rate ``segment``'s frames are made at (VUX-9c): its own, else the plan's."""

        return self.fps if segment.fps is None else segment.fps

    def output_frame_count(self, segment: SegmentSpec) -> int:
        """``segment``'s frames at the plan's rate, before its overlap is dropped (VUX-9c).

        Both ends are kept: its first and last native frames fall on the plan's frame grid (``validate`` checks it)."""

        native = self.segment_fps(segment)
        if native == self.fps:
            return segment.frame_count
        return (segment.frame_count - 1) * self.fps // native + 1

    @property
    def assembled_frames(self) -> int:
        """The movie's frames from the segments (a take's lead-in not counted): at the plan's rate, overlap dropped."""

        return sum(
            self.output_frame_count(segment) - segment.overlap_frames for segment in self.segments
        )

    @property
    def has_frame_rate_join(self) -> bool:
        """VUX-9c: any segment is made at another rate than the plan's."""

        return any(segment.fps is not None for segment in self.segments)

    @property
    def has_seam_blend(self) -> bool:
        """VUX-9c: any seam dissolves from its hand-off frame instead of cutting."""

        return any(segment.seam_blend_frames for segment in self.segments)

    def validate(self) -> list[str]:
        """Every structural reason this plan cannot run (empty when it can)."""

        errors: list[str] = []
        if self.schema != SEQUENCE_PLAN_SCHEMA:
            errors.append(f"unsupported sequence plan schema {self.schema!r}")
        if self.policy_version not in SEQUENCE_POLICIES:
            errors.append(f"unsupported sequence execution policy {self.policy_version!r}")
        if not self.sequence_id.strip():
            errors.append("sequence_id must not be empty")
        if self.stage not in SEQUENCE_STAGES:
            errors.append(f"stage must be one of {', '.join(SEQUENCE_STAGES)}, got {self.stage!r}")
        elif self.backend != BACKEND_FOR_STAGE[self.stage]:
            errors.append(
                f"a {self.stage} sequence runs on {BACKEND_FOR_STAGE[self.stage]}, not {self.backend!r}"
            )
        if not MIN_FPS <= self.fps <= MAX_FPS:
            errors.append(f"fps must be {MIN_FPS}-{MAX_FPS}, got {self.fps}")
        count = len(self.segments)
        if count < MIN_SEQUENCE_SEGMENTS:
            errors.append(f"a sequence needs at least {MIN_SEQUENCE_SEGMENTS} segment")
        if count > MAX_SEQUENCE_SEGMENTS:
            errors.append(
                f"{count} segments is more than the {MAX_SEQUENCE_SEGMENTS} one job may run"
            )
        if self.total_frames > MAX_SEQUENCE_TOTAL_FRAMES:
            errors.append(
                f"{self.total_frames} frames in total is more than the {MAX_SEQUENCE_TOTAL_FRAMES}-frame "
                "generation budget of one sequence job"
            )
        if self.assembly.enabled and not self.assembly.clip_name.strip():
            errors.append("the assembled clip name must not be empty")
        if self.source is not None:
            stray = set(self.source) - SOURCE_KEYS
            if (
                stray
                or not self.source.get("path")
                or not _SHA256.match(str(self.source.get("sha256") or ""))
            ):
                errors.append("the sequence source needs a path and a SHA-256")
        max_seed = MAX_SEED_SVD if self.stage == STAGE_SVD_NATIVE else MAX_SEED_WORKFLOW
        if self.identity is not None:
            errors.extend(self._validate_identity())
        if self.policy_version == SEQUENCE_POLICY_VERSION_V2:
            errors.extend(self._validate_storyboard())
        elif self.storyboard is not None:
            errors.append("only a v2 plan carries a storyboard link")
        for position, segment in enumerate(self.segments):
            errors.extend(self._validate_segment(position, segment, max_seed))
        errors.extend(self._validate_join())
        errors.extend(self._validate_helpers())
        return errors

    def _validate_join(self) -> list[str]:
        """VUX-9c: a segment at another rate needs the declared conversion, and every hand-off frame stays exact."""

        errors: list[str] = []
        conversion = self.assembly.fps_conversion
        mixed, blended = self.has_frame_rate_join, self.has_seam_blend
        if conversion and not mixed:
            errors.append(
                f"the plan declares the {conversion} frame-rate conversion, but every segment plays at "
                f"{self.fps} fps"
            )
        if blended and self.policy_version == SEQUENCE_POLICY_VERSION_V2:
            errors.append(
                "a storyboard take starts on its exact hand-off frame, so it is not blended"
            )
        if (mixed or blended) and not self.assembly.enabled:
            errors.append(
                "the frame-rate join and the seam blend happen when the movie is assembled, so it must be assembled"
            )
        for position, segment in enumerate(self.segments):
            errors.extend(self._segment_join_errors(position, segment, conversion))
        return errors

    def _segment_join_errors(
        self, position: int, segment: SegmentSpec, conversion: str
    ) -> list[str]:
        label = f"segment {position}"
        errors: list[str] = []
        native = segment.fps
        if native is not None:
            if self.stage != STAGE_VIDEO_WORKFLOW:
                errors.append(f"{label}: only a Comfy workflow segment plays at its own rate")
            elif not MIN_FPS <= native <= MAX_FPS or native == self.fps:
                errors.append(
                    f"{label} fps must be {MIN_FPS}-{MAX_FPS} and differ from the plan's {self.fps} "
                    f"(a segment at the plan's rate states none), got {native}"
                )
            elif not conversion:
                errors.append(
                    f"{label} plays at {native} fps but this sequence plays at {self.fps}, and the plan "
                    "declares no frame-rate conversion"
                )
            elif not self._convertible(native):
                errors.append(
                    f"{label} plays at {native} fps, which {conversion} cannot raise to {self.fps} fps "
                    f"(up to {FPS_CONVERSION_FACTOR}x, never down)"
                    if self.storyboard is None
                    else f"{label} plays at {native} fps, which {conversion} cannot turn into {self.fps} fps "
                    f"(at most {FPS_CONVERSION_FACTOR}x apart)"
                )
            elif (segment.frame_count - 1) * self.fps % native:
                errors.append(
                    f"{label}: the last of its {segment.frame_count} frames at {native} fps does not fall on a "
                    f"{self.fps} fps frame, so the hand-off frame would not be kept exactly"
                )
            elif segment.overlap_frames >= self.output_frame_count(segment):
                errors.append(
                    f"{label} overlap_frames ({segment.overlap_frames}) leaves no frame after conversion"
                )
        blend = segment.seam_blend_frames
        if blend < 0:
            errors.append(f"{label} seam_blend_frames must not be negative")
        elif blend:
            kept = self.output_frame_count(segment) - segment.overlap_frames
            if position == 0 or segment.anchor_policy != ANCHOR_CARRY:
                errors.append(
                    f"{label}: only a segment that carries the frame before it blends from it"
                )
            elif blend > MAX_SEAM_BLEND_FRAMES:
                errors.append(
                    f"{label} seam_blend_frames must be 0-{MAX_SEAM_BLEND_FRAMES}, got {blend}"
                )
            elif blend >= kept:
                errors.append(
                    f"{label} seam_blend_frames ({blend}) must be below the {kept} frames it keeps"
                )
        return errors

    def _convertible(self, native: int) -> bool:
        """The join raises a slower segment; a storyboard take's may also lower a faster one to its cut's rate."""

        if native < self.fps:
            return self.fps <= native * FPS_CONVERSION_FACTOR
        return self.storyboard is not None and native <= self.fps * FPS_CONVERSION_FACTOR

    def _validate_identity(self) -> list[str]:
        """STORY-MIX: only a storyboard take names its original picture, by path and SHA-256, prepared and original."""

        identity = dict(self.identity or {})
        if self.policy_version != SEQUENCE_POLICY_VERSION_V2:
            return ["only a storyboard take names the original picture its segments read"]
        if (
            set(identity) != IDENTITY_KEYS
            or not all(str(identity[key] or "").strip() for key in IDENTITY_KEYS)
            or not _SHA256.match(str(identity["sha256"]))
            or not _SHA256.match(str(identity["original_sha256"]))
        ):
            return ["the original picture needs its path and SHA-256, as prepared and as it was"]
        return []

    def _has_lead_in(self) -> bool:
        return (
            self.policy_version == SEQUENCE_POLICY_VERSION_V2
            and self.storyboard is not None
            and self.storyboard.lead_in is not None
        )

    def _validate_storyboard(self) -> list[str]:
        """The v2 rules: a complete link, one unique take per segment, assembled, no colour matching, exact handoff."""

        link = self.storyboard
        if link is None:
            return ["a v2 plan needs its storyboard link"]
        errors: list[str] = []
        if not link.storyboard_id.strip():
            errors.append("the storyboard link storyboard_id must not be empty")
        if not link.parent_id.strip():
            errors.append("the storyboard link parent_id must not be empty")
        if len(link.take_ids) != len(self.segments):
            errors.append(
                f"a v2 plan needs one take id per segment: {len(link.take_ids)} take id(s) "
                f"for {len(self.segments)} segment(s)"
            )
        if any(not take_id.strip() for take_id in link.take_ids):
            errors.append("take ids must not be empty")
        if len(set(link.take_ids)) != len(link.take_ids):
            errors.append("take ids must be unique")
        if not self.assembly.enabled:
            errors.append("a storyboard take is always assembled")
        if self.color_match.enabled:
            errors.append("colour matching is off for storyboard takes")
        lead_in = link.lead_in
        if lead_in is None:
            if link.handoff_index is not None:
                errors.append("without a lead-in the storyboard link handoff_index must be empty")
            return errors
        if lead_in.frame_count < 1:
            errors.append(f"the lead-in frame_count must be at least 1, got {lead_in.frame_count}")
        if not lead_in.manifest_path.strip() or not lead_in.handoff_path.strip():
            errors.append("the lead-in needs a manifest path and a handoff frame path")
        if not _SHA256.match(lead_in.manifest_sha256):
            errors.append("the lead-in manifest SHA-256 is malformed")
        if not _SHA256.match(lead_in.handoff_sha256):
            errors.append("the lead-in handoff SHA-256 is malformed")
        if link.handoff_index != lead_in.frame_count - 1:
            errors.append(
                f"the storyboard link handoff_index must be {lead_in.frame_count - 1} "
                f"(the lead-in's last frame), got {link.handoff_index}"
            )
        if not self._source_is_handoff(lead_in):
            errors.append(
                "segment 0 starts from the handoff frame: the sequence source must be exactly the "
                "lead-in's handoff path and SHA-256"
            )
        if self.segments and self.segments[0].overlap_frames != 1:
            errors.append(
                "segment 0 overlaps the handoff frame by 1 frame, "
                f"not {self.segments[0].overlap_frames}"
            )
        return errors

    def _source_is_handoff(self, lead_in: StoryboardLeadIn) -> bool:
        """The source is the handoff frame: hash exact, path compared as text (no file access)."""

        if self.source is None:
            return False
        if self.source.get("sha256") != lead_in.handoff_sha256:
            return False
        recorded = os.path.normcase(os.path.normpath(str(self.source.get("path") or "")))
        return recorded == os.path.normcase(os.path.normpath(lead_in.handoff_path))

    def _validate_segment(self, position: int, segment: SegmentSpec, max_seed: int) -> list[str]:
        label = f"segment {position}"
        errors: list[str] = []
        if segment.index != position:
            errors.append(
                f"{label} is numbered {segment.index}; segments must be numbered 0..N-1 in order"
            )
        if not 0 <= segment.seed <= max_seed:
            errors.append(
                f"{label} seed must be a concrete integer in 0..{max_seed}, got {segment.seed}"
            )
        if segment.frame_count < 1:
            errors.append(f"{label} frame_count must be at least 1, got {segment.frame_count}")
        if segment.anchor_policy not in ANCHOR_POLICIES:
            errors.append(f"{label} has an unknown anchor policy {segment.anchor_policy!r}")
        elif position == 0 and segment.anchor_policy != ANCHOR_SOURCE:
            errors.append("segment 0 starts from the job's source image (anchor policy 'source')")
        elif position > 0 and segment.anchor_policy == ANCHOR_SOURCE:
            errors.append(
                f"{label} cannot use the 'source' anchor; use carry_last_frame or provided"
            )
        if segment.anchor_policy == ANCHOR_PROVIDED:
            if not segment.anchor_path:
                errors.append(f"{label} names a provided anchor with no image path")
            elif Path(segment.anchor_path).suffix.lower() not in ANCHOR_IMAGE_SUFFIXES:
                errors.append(
                    f"{label} anchor {Path(segment.anchor_path).name} is not an image "
                    f"({', '.join(sorted(ANCHOR_IMAGE_SUFFIXES))}); a video file is never an anchor"
                )
            if not segment.anchor_sha256 or not _SHA256.match(segment.anchor_sha256):
                errors.append(f"{label} provided anchor has no recorded SHA-256")
        elif segment.anchor_path or segment.anchor_sha256:
            errors.append(f"{label} carries an anchor path or hash its anchor policy does not use")
        if segment.overlap_frames < 0:
            errors.append(f"{label} overlap_frames must not be negative")
        elif position == 0 and segment.overlap_frames and not self._has_lead_in():
            errors.append("segment 0 has nothing before it to overlap")
        elif segment.overlap_frames >= segment.frame_count:
            errors.append(
                f"{label} overlap_frames ({segment.overlap_frames}) must be below its frame_count "
                f"({segment.frame_count}) so playable frames remain"
            )
        if self.stage == STAGE_SVD_NATIVE and (
            segment.workflow_id
            or segment.workflow_version
            or segment.prompt
            or segment.negative_prompt
        ):
            errors.append(f"{label}: native SVD takes no workflow, prompt or negative prompt")
        if self.stage == STAGE_VIDEO_WORKFLOW and not (
            segment.workflow_id and segment.workflow_version
        ):
            errors.append(f"{label} must name its workflow id and exact version")
        if segment.driver is not None:
            if self.stage != STAGE_VIDEO_WORKFLOW:
                errors.append(f"{label}: only a Comfy workflow segment follows a driving video")
            errors.extend(segment.driver.problems(label, segment.frame_count))
        if segment.helper_loras is not None and self.stage != STAGE_VIDEO_WORKFLOW:
            errors.append(f"{label}: only a Comfy workflow segment takes helper LoRAs")
        if segment.ltx_loras is not None and self.stage != STAGE_VIDEO_WORKFLOW:
            errors.append(f"{label}: only a Comfy workflow segment takes an LTX LoRA")
        if segment.camera_join and (
            segment.driver is None
            or self.storyboard is None
            or (position == 0 and not self._has_lead_in())
        ):
            errors.append(
                f"{label}: only a motion-driven Storyboard take that follows earlier frames carries their camera on"
            )
        return errors

    def _validate_helpers(self) -> list[str]:
        return [
            *self._validate_block("helper_loras", "helper LoRAs are", "helper LoRA"),
            *self._validate_block("ltx_loras", "the LTX LoRA is", "LTX LoRA"),
        ]

    def _validate_block(self, name: str, subject: str, noun: str) -> list[str]:
        """LIM-SEQ: one helper block for the whole job, so a plan that names it names it on every segment alike.

        STORY-MIX: a storyboard chain may mix in shots that follow a driving clip; their engine takes no helpers."""

        blocks = [getattr(segment, name) for segment in self.segments]
        stated = [block for block in blocks if block is not None]
        if not stated:
            return []
        missing = [
            str(i)
            for i, segment in enumerate(self.segments)
            if getattr(segment, name) is None
            and (self.storyboard is None or segment.driver is None)
        ]
        if missing:
            return [
                f"{subject} frozen into every segment or none; segment(s) "
                f"{', '.join(missing)} state none"
            ]
        different = [
            str(i) for i, block in enumerate(blocks) if block is not None and block != stated[0]
        ]
        if different:
            return [
                f"every segment carries the same {noun} block; segment(s) "
                f"{', '.join(different)} differ from segment 0"
            ]
        return []

    @property
    def has_drivers(self) -> bool:
        """VUX-9b: any segment follows a driving video (each segment then states its own driver, or none)."""

        return any(segment.driver is not None for segment in self.segments)

    def _content(self) -> dict[str, Any]:
        content: dict[str, Any] = {
            "schema": self.schema,
            "policy_version": self.policy_version,
            "sequence_id": self.sequence_id,
            "stage": self.stage,
            "backend": self.backend,
            "model_id": self.model_id,
            "experimental_opt_in": self.experimental_opt_in,
            "fps": self.fps,
            "segments": [segment.to_dict() for segment in self.segments],
            "assembly": self.assembly.to_dict(),
            "color_match": self.color_match.to_dict(),
            "source": None if self.source is None else dict(self.source),
            "continuity": None if self.continuity is None else dict(self.continuity),
            "plan_origin": None if self.plan_origin is None else dict(self.plan_origin),
            "target_width": self.target_width,
            "target_height": self.target_height,
        }
        # Only a v2 plan has the key at all, so every v1 digest stays byte-identical to what it always was.
        if self.storyboard is not None:
            content["storyboard"] = self.storyboard.to_dict()
        if self.identity is not None:
            content["identity"] = dict(self.identity)
        return content

    def plan_sha256(self) -> str:
        """Canonical digest of the whole plan: any change to any segment, anchor or setting changes it."""

        canonical = json.dumps(
            self._content(), sort_keys=True, separators=(",", ":"), ensure_ascii=True
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {**self._content(), "plan_digest": self.plan_sha256()}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SequencePlan:
        """Rebuild a frozen plan; a malformed or altered one raises ``SequencePlanError`` (never a partial plan)."""

        if not isinstance(data, Mapping) or not data:
            raise SequencePlanError("the sequence plan is missing")
        _unknown("sequence plan", data, PLAN_KEYS)
        try:
            plan = cls(
                schema=str(data.get("schema") or ""),
                policy_version=str(data.get("policy_version") or ""),
                sequence_id=str(data["sequence_id"]),
                stage=str(data["stage"]),
                backend=str(data["backend"]),
                model_id=_optional_text(data.get("model_id")),
                experimental_opt_in=data.get("experimental_opt_in") is True,
                fps=int(data["fps"]),
                segments=tuple(SegmentSpec.from_dict(item) for item in data.get("segments") or ()),
                assembly=SequenceAssembly.from_dict(data.get("assembly") or {}),
                color_match=SequenceColorMatch.from_value(data.get("color_match")),
                source=_optional_mapping(data.get("source"), kind="source"),
                continuity=_optional_mapping(data.get("continuity"), kind="continuity"),
                plan_origin=_optional_mapping(data.get("plan_origin"), kind="plan origin"),
                target_width=None
                if data.get("target_width") is None
                else int(data["target_width"]),
                target_height=None
                if data.get("target_height") is None
                else int(data["target_height"]),
                storyboard=None
                if data.get("storyboard") is None
                else StoryboardPlanLink.from_dict(data["storyboard"]),
                identity=_optional_mapping(data.get("identity"), kind="original picture"),
            )
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, SequencePlanError):
                raise
            raise SequencePlanError(f"the sequence plan is malformed: {exc}") from exc
        if str(data.get("plan_digest") or "") != plan.plan_sha256():
            raise SequencePlanError(
                "the sequence plan does not match its recorded digest; it was altered after it was frozen"
            )
        return plan


__all__ = [
    "ANCHOR_CARRY",
    "ANCHOR_IMAGE_SUFFIXES",
    "ANCHOR_POLICIES",
    "ANCHOR_PROVIDED",
    "ANCHOR_SOURCE",
    "BACKEND_COMFY",
    "BACKEND_FOR_STAGE",
    "BACKEND_SVD_NATIVE",
    "COLOR_ALGORITHM",
    "COLOR_REFERENCE",
    "DEFAULT_OVERLAP_CARRY",
    "DEFAULT_OVERLAP_PROVIDED",
    "MAX_SEED_SVD",
    "MAX_SEED_WORKFLOW",
    "MAX_SEQUENCE_SEGMENTS",
    "MAX_SEQUENCE_TOTAL_FRAMES",
    "ROOT_PARENT",
    "SEQUENCE_PLAN_SCHEMA",
    "SEQUENCE_POLICIES",
    "SEQUENCE_POLICY_VERSION",
    "SEQUENCE_POLICY_VERSION_V2",
    "SEQUENCE_STAGES",
    "STAGE_SVD_NATIVE",
    "STAGE_VIDEO_WORKFLOW",
    "DRIVER_KEYS",
    "FPS_CONVERSIONS",
    "FPS_CONVERSION_FACTOR",
    "FPS_CONVERSION_RIFE_X4_NEAREST",
    "MAX_SEAM_BLEND_FRAMES",
    "SegmentDriver",
    "SegmentSpec",
    "SequenceAssembly",
    "SequenceColorMatch",
    "SequencePlan",
    "SequencePlanError",
    "StoryboardLeadIn",
    "StoryboardPlanLink",
    "default_overlap",
    "sanitize_clip_name",
    "strict_switch",
]
