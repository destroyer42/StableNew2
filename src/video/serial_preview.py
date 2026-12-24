"""PC-only synthetic preview, frozen consent and request. No user file or prompt parameters."""

from __future__ import annotations

import tempfile
from base64 import b64decode
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.policy_warnings import PolicyWarning, with_accepted_warnings
from src.queue.serial_attempt import (
    CHOICE_KEY,
    CONSENT_KEY,
    VIDEO_TARGET,
    fixture_policy,
    worker_choice,
)
from src.utils.njr_identity import snapshot_envelope
from src.video.serial_attempt_binding import FIXTURE_WORKFLOW, bind_fixture
from src.video.serial_mac_forward import MacApproval
from src.video.serial_result_collector import _no_links
from src.video.serial_result_contract import canonical_bytes, sha256
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from src.video.workflow_warnings import accepted_workflow_warnings

TARGET = VIDEO_TARGET
CONSENT = CONSENT_KEY
# Exact registered monochrome PNG, independent of the platform image encoder.
PREPARED = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAeAAAANAAQAAAADbLIP/AAAASElEQVR4nO3BAQ0AAADCoPdPbQ43o"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA+DcZAAAFpTHXUAAAAAElFTkSuQmCC"
)
_WARNING = PolicyWarning(
    "serial_synthetic_mac",
    TARGET,
    "Unqualified Mac pilot.",
    "Queue sends the synthetic black PNG and registered graph to mac_pilot once.",
    "Windows retains the only slot until reconciliation. Close or Cancel cannot recall a submission.",
)


def consent(approval: MacApproval, job_id: str) -> dict[str, str]:
    return {
        "target": TARGET,
        "surface": "desktop",
        "job_id": job_id,
        "approval_sha256": sha256(canonical_bytes(asdict(approval))),
    }


@dataclass(frozen=True, slots=True)
class SerialPreview:
    record: NormalizedJobRecord
    warnings: tuple[PolicyWarning, ...]

    def summary(self) -> str:
        return "\n".join(
            (
                "Mac pilot · Wan 2.2 TI2V 5B 1.7.0 · 480×832 · 17 frames at 24 fps · seed 1219",
                self.record.positive_prompt,
                "Negative prompt — " + self.record.negative_prompt,
                "Windows validates the returned frames and publishes the video. No local fallback.",
                *(item.text() for item in self.warnings),
            )
        )


def build_preview(
    builder: VideoWorkflowNjrBuilder, root: Path, approval: MacApproval
) -> SerialPreview:
    """Prepare one candidate off the UI thread. Only Queue on this preview admits it."""
    if not root.is_absolute() or root.drive.startswith("\\\\"):
        raise ValueError("Local staging required")
    _no_links(root)
    root.mkdir(parents=True, exist_ok=True)
    source = Path(tempfile.mkdtemp(prefix="fixture-", dir=root)) / "prepared.png"
    with source.open("xb") as stream:
        stream.write(PREPARED)
    form = {
        "workflow_id": FIXTURE_WORKFLOW[0],
        "workflow_version": FIXTURE_WORKFLOW[1],
        "prompt": "A paper boat drifts slowly across a pond.",
        "negative_prompt": "camera shake",
        "seed": "1219",
        "frame_count": 17,
        "experimental_opt_in": True,
    }
    warnings = (*accepted_workflow_warnings(builder.spec_for(form), opted_in=True), _WARNING)
    # Keep the registered PNG encoding (the normal cover preparation re-encodes
    # even an exact-size black image). The 150D binding checks both byte hashes.
    frozen = builder.freeze_inputs(source, form)
    frozen = replace(
        frozen,
        prepared_source_path=str(source),
        prepared_source_sha256=frozen.source_sha256,
        source_preparation={
            **(frozen.source_preparation or {}),
            "prepared_image_path": str(source),
        },
    )
    data = builder.build_job(form, frozen).njr.to_dict()
    for stage in (data["workload"]["config"]["video_workflow"], data["stages"][0]["extra"]):
        stage["video_execution"]["admission_contract"]["target_policy"] = fixture_policy(TARGET)
    data["provenance"]["metadata"][CONSENT] = consent(approval, data["job_id"])
    data["provenance"]["metadata"][CHOICE_KEY] = worker_choice(TARGET, data["job_id"])
    record = with_accepted_warnings(
        NormalizedJobRecord.from_dict(data), warnings, surface="desktop"
    )
    bind_fixture(
        snapshot_envelope(record.job_id, record.to_dict()), record.job_id, "preview", TARGET
    )
    return SerialPreview(record, warnings)
