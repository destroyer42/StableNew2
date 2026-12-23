"""Policy warnings (N1 "warn, don't block"): typed, surface-neutral records of a policy status.

A governance, qualification or recognition status on something the operator can select (an experimental
video workflow, an unqualified checkpoint) is a warning, not a refusal (``AGENTS.md`` section 2). Every
surface (the Tk Preview and Queue summary, the inline Queue notice, the phone summary) renders the same
``PolicyWarning`` records, so nothing here imports Tk or formats for one toolkit.

When the operator selects Queue on a summary that showed warnings, the accepted warnings are frozen into the
job's provenance (``provenance.metadata["accepted_warnings"]``). The record carries no timestamp, so building the
same job twice stays deterministic; the repository already records when the job was admitted.

Real blocks (missing or changed files, an operation the backend cannot perform, process ownership, device-loss
quarantine, host or device limits) are never ``PolicyWarning`` values; they stay refusals.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

CONTRACT = "policy_warning/1"
ACCEPTED_WARNINGS_KEY = "accepted_warnings"
#: N1b: warnings a compiler attached to an NJR for Preview (``provenance.metadata["policy_warnings"]``). Queue moves
#: them to ``accepted_warnings``; they never decide whether a job runs.
PENDING_WARNINGS_KEY = "policy_warnings"
SURFACE_DESKTOP = "desktop"
SURFACE_PHONE = "phone"
#: IDLE-GPU-100 OD-5: a warning a batch file declared under an owner-approved plan, or the owner approved for that batch.
SURFACE_BATCH_INBOX = "batch_inbox"
KNOWN_SURFACES = frozenset({SURFACE_DESKTOP, SURFACE_PHONE, SURFACE_BATCH_INBOX})

#: An experimental Comfy video workflow (not production-promoted). Its acceptance is the job's opt-in.
CODE_VIDEO_EXPERIMENTAL = "video_experimental_workflow"
#: A video workflow whose model licence restricts what may be generated with it (declared by its catalog entry).
CODE_VIDEO_LICENCE_RESTRICTION = "video_licence_restriction"
#: VID-FRAME: the video workflow's closest size cuts away more of the source picture than the workflow allows.
CODE_VIDEO_SOURCE_CROPPED = "video_source_cropped"
#: VID-FINISH: the optional SeedVR2 upscale is experimental. Its acceptance is the job's opt-in.
CODE_VIDEO_UPSCALE_EXPERIMENTAL = "video_upscale_experimental"
#: SMOOTH-DEFAULT: smoothing was asked for and this PC (or this workflow) cannot do it; the clip runs unsmoothed.
CODE_VIDEO_SMOOTHING_UNAVAILABLE = "video_smoothing_unavailable"
#: VIDEO-13A: an opt-in finishing pass (RelayVSR, FILM, Deflicker) that ran here on a few clips only.
CODE_VIDEO_FINISHING_EXPERIMENTAL = "video_finishing_experimental"
#: V1 end frame: the end image is cut to the start image's size and loses more than the workflow allows.
CODE_VIDEO_END_FRAME_CROPPED = "video_end_frame_cropped"
#: ALIGN-DEFAULT: lining the movement up with the picture failed or was out of date; the job runs unaligned.
CODE_VIDEO_ALIGNMENT_FALLBACK = "video_alignment_fallback"
#: LIMITS-VIDEO: a published workflow version whose resource policy says ``not_qualified``; it queues and runs.
CODE_VIDEO_NOT_QUALIFIED = "video_not_qualified"
#: A checkpoint StableNew has no qualified profile for (for example a FLUX layout without a profile).
CODE_IMAGE_MODEL_UNQUALIFIED = "image_model_unqualified"
#: MOVED-MODEL-HASH: an SDXL checkpoint whose current file has no verified hash, so only general settings can be matched.
CODE_IMAGE_MODEL_HASH_MISSING = "image_model_hash_missing"
#: N1b: an SDXL-only feature on a checkpoint the registry could not classify (``src/image_backends/sdxl_target.py``).
CODE_IMAGE_MODEL_FAMILY_UNVERIFIED = "image_model_family_unverified"
#: A mode a qualified profile admits but no run of it has been rated yet (Z-Image img2img, LIM-IMAGE item 3).
CODE_IMAGE_MODE_UNQUALIFIED = "image_mode_unqualified"
#: IDEO-CAPTION: a plain-text Ideogram 4 prompt is wrapped into an automatic (unqualified) caption.
CODE_IMAGE_AUTOMATIC_CAPTION = "image_automatic_caption"
#: LIMITS-IMAGE: a size or setting a qualified profile admits but no run of it has been checked.
CODE_IMAGE_SETTING_UNTESTED = "image_setting_untested"
#: CN-UX: a ControlNet map's canvas shape differs from the job's image size, so the figure will shrink, be cropped or stretched.
CODE_CONTROLNET_GEOMETRY = "controlnet_map_geometry"
#: CN-UX: only some slots of a pack declare ControlNet conditioning; the others run without it.
CODE_CONTROLNET_PARTIAL_SLOTS = "controlnet_partial_slots"


@dataclass(frozen=True)
class PolicyWarning:
    """One warning: what it is about, why it is shown and what makes it work."""

    code: str
    subject: str
    title: str
    why: str
    fix: str = ""
    source_gate: str = ""

    def __post_init__(self) -> None:
        if not str(self.code).strip() or not str(self.subject).strip():
            raise ValueError("A policy warning needs a code and a subject")

    @property
    def key(self) -> tuple[str, str]:
        return (self.code, self.subject)

    def text(self) -> str:
        """Plain operator text: the title, why, then the fix. Any surface may lay these out differently."""

        parts = [self.title.strip(), self.why.strip(), self.fix.strip()]
        return " ".join(part for part in parts if part)

    def as_dict(self) -> dict[str, str]:
        return {
            "contract": CONTRACT,
            "code": self.code,
            "subject": self.subject,
            "title": self.title,
            "why": self.why,
            "fix": self.fix,
            "source_gate": self.source_gate,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> PolicyWarning:
        return cls(
            code=str(value.get("code") or ""),
            subject=str(value.get("subject") or ""),
            title=str(value.get("title") or ""),
            why=str(value.get("why") or ""),
            fix=str(value.get("fix") or ""),
            source_gate=str(value.get("source_gate") or ""),
        )


def acceptance_record(warning: PolicyWarning, *, surface: str) -> dict[str, str]:
    """The durable record of one accepted warning (the warning plus the surface it was accepted on)."""

    if surface not in KNOWN_SURFACES:
        raise ValueError(f"Unknown warning surface '{surface}'")
    return {**warning.as_dict(), "surface": surface}


def accepted_warning_records(metadata: Mapping[str, Any] | None) -> tuple[dict[str, Any], ...]:
    raw = (metadata or {}).get(ACCEPTED_WARNINGS_KEY)
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(dict(item) for item in raw if isinstance(item, Mapping))


def accepted_warning_keys(metadata: Mapping[str, Any] | None) -> frozenset[tuple[str, str]]:
    return frozenset(
        (str(item.get("code") or ""), str(item.get("subject") or ""))
        for item in accepted_warning_records(metadata)
    )


def is_accepted(metadata: Mapping[str, Any] | None, code: str, subject: str) -> bool:
    return (code, subject) in accepted_warning_keys(metadata)


def merge_accepted_warnings(
    metadata: Mapping[str, Any] | None,
    warnings: Iterable[PolicyWarning],
    *,
    surface: str,
) -> dict[str, Any]:
    """A copy of ``metadata`` with ``warnings`` added to its accepted list (one record per code and subject)."""

    merged = dict(metadata or {})
    records = list(accepted_warning_records(merged))
    seen = {(str(item.get("code") or ""), str(item.get("subject") or "")) for item in records}
    for warning in warnings:
        if warning.key in seen:
            continue
        seen.add(warning.key)
        records.append(acceptance_record(warning, surface=surface))
    if records:
        merged[ACCEPTED_WARNINGS_KEY] = records
    return merged


def with_accepted_warnings(record: Any, warnings: Iterable[PolicyWarning], *, surface: str) -> Any:
    """Return ``record`` (a ``NormalizedJobRecord``) re-frozen with ``warnings`` accepted in its provenance.

    The same record is returned unchanged when there is nothing new to accept, so an ordinary job keeps its
    exact identity.
    """

    pending = [
        item for item in warnings if item.key not in accepted_warning_keys(record.extra_metadata)
    ]
    if not pending:
        return record
    metadata = merge_accepted_warnings(record.extra_metadata, pending, surface=surface)
    return with_provenance_metadata(record, metadata)


def with_provenance_metadata(record: Any, metadata: Mapping[str, Any]) -> Any:
    """``record`` re-frozen with new provenance metadata only; the job's identity and plan are unchanged.

    The one re-freeze of a Preview-built record before ``submit_njrs``: N1/N1b warnings and the N5 batch identity
    (``pack_model_batch_service.stamp_batch``) both go through it.
    """

    return replace(record, provenance=replace(record.provenance, metadata=metadata))


def pending_warnings(record: Any) -> tuple[PolicyWarning, ...]:
    """The warnings a compiler attached to ``record`` for Preview (N1b), as ``PolicyWarning`` values."""

    raw = (getattr(record, "extra_metadata", None) or {}).get(PENDING_WARNINGS_KEY)
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(PolicyWarning.from_dict(item) for item in raw if isinstance(item, Mapping))


def with_pending_warnings(record: Any, warnings: Iterable[PolicyWarning]) -> Any:
    """``record`` re-frozen with ``warnings`` attached for Preview (N1b); unchanged when there are none."""

    items = list(warnings)
    if not items:
        return record
    metadata = dict(record.extra_metadata or {})
    records = [
        dict(item) for item in metadata.get(PENDING_WARNINGS_KEY) or () if isinstance(item, Mapping)
    ]
    seen = {(str(item.get("code") or ""), str(item.get("subject") or "")) for item in records}
    records.extend(item.as_dict() for item in items if item.key not in seen)
    metadata[PENDING_WARNINGS_KEY] = records
    return with_provenance_metadata(record, metadata)


def unaccepted(
    metadata: Mapping[str, Any] | None, warnings: Iterable[PolicyWarning]
) -> tuple[PolicyWarning, ...]:
    keys = accepted_warning_keys(metadata)
    return tuple(item for item in warnings if item.key not in keys)


__all__ = [
    "ACCEPTED_WARNINGS_KEY",
    "CODE_CONTROLNET_GEOMETRY",
    "CODE_CONTROLNET_PARTIAL_SLOTS",
    "CODE_IMAGE_AUTOMATIC_CAPTION",
    "CODE_IMAGE_MODE_UNQUALIFIED",
    "CODE_IMAGE_MODEL_FAMILY_UNVERIFIED",
    "CODE_IMAGE_MODEL_UNQUALIFIED",
    "CODE_IMAGE_SETTING_UNTESTED",
    "CODE_VIDEO_EXPERIMENTAL",
    "CODE_VIDEO_FINISHING_EXPERIMENTAL",
    "CODE_VIDEO_LICENCE_RESTRICTION",
    "CODE_VIDEO_SOURCE_CROPPED",
    "CODE_VIDEO_UPSCALE_EXPERIMENTAL",
    "CONTRACT",
    "KNOWN_SURFACES",
    "PENDING_WARNINGS_KEY",
    "SURFACE_BATCH_INBOX",
    "SURFACE_DESKTOP",
    "SURFACE_PHONE",
    "PolicyWarning",
    "acceptance_record",
    "accepted_warning_keys",
    "accepted_warning_records",
    "is_accepted",
    "merge_accepted_warnings",
    "pending_warnings",
    "unaccepted",
    "with_accepted_warnings",
    "with_pending_warnings",
    "with_provenance_metadata",
]
