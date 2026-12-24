"""The owner's frozen consent for one Mac picture, and the binder that reads it back.

Consent is part of the immutable job. It names this job, the approval it was given under, the approved
checkpoint and the hash of the file the job's model name meant on this PC. The binder uses the stored
job only, so a send, a restart and a recovery all rebuild the same request.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.pipeline.njr_core_v26 import NormalizedJobRecord
from src.pipeline.policy_warnings import (
    PolicyWarning,
    accepted_warning_keys,
    with_accepted_warnings,
    with_provenance_metadata,
)
from src.queue.serial_attempt import (
    CHOICE_KEY,
    CONSENT_KEY,
    IMAGE_TARGET,
    chosen_worker,
    read_choice,
    worker_choice,
)
from src.services.mac_image_request import (
    MacCheckpoint,
    MacImageRefusal,
    MacImageRequest,
    compile_mac_image,
)
from src.utils.njr_identity import snapshot_envelope
from src.video.serial_mac_forward import MacApproval
from src.video.serial_result_contract import canonical_bytes, sha256

#: The one model this route may use. The two names are the same published file.
CHECKPOINT_SHA256 = "6a35a7855770ae9820a3c931d4964c3817b6d9e3c6f9c4dabb5b3a94e5643b80"
CHECKPOINT_FILES = ("realvisxlV50_v50Bakedvae.safetensors", "RealVisXL_V5.0_fp16.safetensors")

WARNING = PolicyWarning(
    "serial_mac_picture",
    IMAGE_TARGET,
    "Mac picture, not yet tested on the Mac.",
    "Queue sends this one picture to the Mac once. The PC does not render it if the Mac fails.",
    "The queue waits until the Mac's result is known. Close or Cancel cannot recall a sent picture. "
    "StableNew cannot see the Mac's free memory or its other AI programs: close those first.",
)
#: Said at Queue for a copy or replay of a job that names the Mac. It is refused, never run on this PC.
MAC_COPY_REFUSED = (
    "This job was approved for one send to the Mac. A copy or replay does not keep that choice. Queue it "
    "again from the Mac summary, or build it again for this PC."
)
_FIELDS = frozenset(
    {
        "target",
        "surface",
        "job_id",
        "approval_sha256",
        "checkpoint_file",
        "checkpoint_sha256",
        "selected_sha256",
    }
)


@dataclass(frozen=True, slots=True)
class MacImageApproval:
    """The owner's pins for the picture helper. ``pins.sampler_sha256`` is that helper's own SHA-256."""

    pins: MacApproval
    checkpoint: MacCheckpoint

    def __post_init__(self) -> None:
        if type(self.pins) is not MacApproval or type(self.checkpoint) is not MacCheckpoint:
            raise MacImageRefusal("The Mac picture route has no complete approval")
        _require_pinned(self.checkpoint)


def _require_pinned(checkpoint: MacCheckpoint) -> None:
    if checkpoint.sha256 != CHECKPOINT_SHA256 or checkpoint.file not in CHECKPOINT_FILES:
        raise MacImageRefusal("This is not the checkpoint approved for the Mac")


def consent(approval: MacImageApproval, job_id: str) -> dict[str, str]:
    """The only consent this approval accepts for this job."""
    return {
        "target": IMAGE_TARGET,
        "surface": "desktop",
        "job_id": job_id,
        "approval_sha256": sha256(canonical_bytes(asdict(approval))),
        "checkpoint_file": approval.checkpoint.file,
        "checkpoint_sha256": approval.checkpoint.sha256,
        "selected_sha256": approval.checkpoint.sha256,
    }


def consented(record: NormalizedJobRecord, approval: MacImageApproval) -> bool:
    metadata = record.extra_metadata
    return (
        chosen_worker(record) == IMAGE_TARGET
        and metadata.get(CONSENT_KEY) == consent(approval, record.job_id)
        and WARNING.key in accepted_warning_keys(metadata)
    )


def _pinned_family(_model: str) -> CompatibilityProfile:
    """The approved hash settles the family, so a stored job never depends on today's model scan."""
    return CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())


def bind_mac_image(snapshot: Mapping[str, Any], job_id: str, attempt_id: str) -> MacImageRequest:
    """The exact request for one stored, consented job. The picture route's ``bind_fixture``."""
    try:
        metadata = snapshot["normalized_job"]["provenance"]["metadata"]
        found = metadata[CONSENT_KEY]
        if (
            read_choice(metadata, job_id) != IMAGE_TARGET
            or not isinstance(found, Mapping)
            or set(found) != _FIELDS
            or found["target"] != IMAGE_TARGET
            or found["job_id"] != job_id
        ):
            raise MacImageRefusal("The job holds no consent for this Mac picture")
        checkpoint = MacCheckpoint(found["checkpoint_file"], found["checkpoint_sha256"])
        selected = found["selected_sha256"]
    except (KeyError, TypeError) as exc:
        raise MacImageRefusal("The job holds no consent for this Mac picture") from exc
    _require_pinned(checkpoint)
    return compile_mac_image(
        snapshot,
        job_id=job_id,
        attempt_id=attempt_id,
        checkpoint=checkpoint,
        selected_sha256=selected,
        enabled=True,
        family_lookup=_pinned_family,
    )


def require_mac_image_admission(record: NormalizedJobRecord, *, serial: bool) -> None:
    """Queue-time check of the exact request."""
    if serial is not True:
        raise ValueError(MAC_COPY_REFUSED)
    bind_mac_image(snapshot_envelope(record.job_id, record.to_dict()), record.job_id, "admit")


@dataclass(frozen=True, slots=True)
class MacImagePreview:
    """What the owner confirms. Only Queue on this exact preview admits the job."""

    record: NormalizedJobRecord
    checkpoint_file: str

    def summary(self) -> str:
        job = self.record
        return "\n".join(
            (
                f"Mac picture · {self.checkpoint_file} · {job.width}×{job.height} · seed {job.seed}",
                job.positive_prompt,
                "Negative prompt — " + job.negative_prompt,
                WARNING.text(),
            )
        )


def build_mac_image_preview(
    record: NormalizedJobRecord,
    approval: MacImageApproval,
    model_sha256: Callable[[str], str | None],
) -> MacImagePreview:
    """Freeze the consent into a candidate and prove that the exact request can be built from it."""
    if chosen_worker(record):
        raise MacImageRefusal("This job already carries a Mac consent")
    selected = model_sha256(str(record.base_model or ""))
    if selected is None:
        raise MacImageRefusal(
            "StableNew has no checked SHA-256 for this job's model. Scan the model folders, then try again."
        )
    if selected != approval.checkpoint.sha256:
        raise MacImageRefusal("The job's model is not the checkpoint approved for the Mac")
    frozen = with_accepted_warnings(record, (WARNING,), surface="desktop")
    frozen = with_provenance_metadata(
        frozen,
        {
            **frozen.extra_metadata,
            CONSENT_KEY: consent(approval, record.job_id),
            CHOICE_KEY: worker_choice(IMAGE_TARGET, record.job_id),
        },
    )
    require_mac_image_admission(frozen, serial=True)
    return MacImagePreview(frozen, approval.checkpoint.file)


def registry_sha256(model_name: str) -> str | None:
    """The cached hash of the one local file this name means. Never hashes; a stale hash is ``None``."""
    from src.assets import AssetRegistry

    registry = AssetRegistry()
    path = registry.locate_checkpoint(model_name)
    return None if path is None else registry.verified_sha256(path)
