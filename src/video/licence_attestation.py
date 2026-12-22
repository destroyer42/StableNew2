"""The standing licence acceptance for LTX-2.5 (owner decision 2026-12-21; first asked per job, 2026-11-28).

LTX-2.5's license includes a use policy that bans sexually explicit content. The owner accepted that once, for every
job: no surface asks or warns at Queue. The acceptance is recorded here, in one place, and the job builder freezes it
into each LTX-2.5 job's provenance (``provenance.metadata["licence_attestation"]``), which Replay keeps and the clip
manifest copies. Jobs queued under the earlier per-job confirmation keep their own record. Keeping explicit requests
off the engine is ``src/video/ltx25_content_guard.py``'s job, not this record's.

Declared here by workflow id, outside the catalog specs, so that a published spec stays unchanged and every version of
the workflow is covered.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.video.workflow_catalog_ltx25_flf import LTX25_ATTESTED_IDS

#: The NJR provenance key, the manifest key and the arm field an older phone page still sends.
ATTESTATION_KEY = "licence_attestation"

#: The day the owner accepted the sentence below, once, for every LTX-2.5 job. Change it with the version.
LTX25_ACCEPTED_ON = "2026-12-21"
#: Opens with the title of the workflow's licence warning (owner wording, 2026-11-28), so a user reads one statement.
LTX25_ATTESTATION_TEXT = (
    "LTX-2.5: explicit content may violate its license. I confirm this source and prompt are not "
    "sexually explicit."
)
#: Change this with any change to the text: a surface that showed an older sentence must show the new one.
LTX25_ATTESTATION_VERSION = "ltx25-non-explicit-1"


@dataclass(frozen=True)
class LicenceAttestation:
    """The sentence that was accepted, and its version."""

    version: str
    text: str


_DECLARED: Mapping[str, LicenceAttestation] = dict.fromkeys(
    LTX25_ATTESTED_IDS, LicenceAttestation(LTX25_ATTESTATION_VERSION, LTX25_ATTESTATION_TEXT)
)


def declared_attestation(*workflow_ids: Any) -> LicenceAttestation | None:
    """The acceptance a job running these workflows runs under, or ``None``."""

    return next((_DECLARED[str(item)] for item in workflow_ids if str(item) in _DECLARED), None)


def workflow_ids_of(record: Any) -> tuple[str, ...]:
    """Every video workflow an NJR runs: its own, and each sequence segment's."""

    # Imported here: the resolver imports the backend, which imports this module.
    from src.video.video_execution_resolver import effective_workflow_identity

    config = getattr(record, "config", None)
    stage = config.get("video_workflow") if isinstance(config, Mapping) else None
    if not isinstance(stage, Mapping):
        return ()
    plan = stage.get("sequence_metadata")
    segments = plan.get("segments") if isinstance(plan, Mapping) else None
    ids = [effective_workflow_identity(stage)[0]]
    ids += [item.get("workflow_id") for item in segments or () if isinstance(item, Mapping)]
    return tuple(str(item) for item in ids if item)


def recorded_attestation(metadata: Any) -> dict[str, Any] | None:
    """The complete record in a job's provenance metadata, or ``None``."""

    value = metadata.get(ATTESTATION_KEY) if isinstance(metadata, Mapping) else None
    if not (
        isinstance(value, Mapping)
        and value.get("attested") is True
        and value.get("text_version")
        and value.get("attested_at")
    ):
        return None
    return dict(value)


def standing_record(*workflow_ids: Any) -> dict[str, Any] | None:
    """The record a new job running these workflows carries, or ``None`` when none of them needs an acceptance."""

    declared = declared_attestation(*workflow_ids)
    if declared is None:
        return None
    return {
        "attested": True,
        "text_version": declared.version,
        "attested_at": LTX25_ACCEPTED_ON,
        "basis": "standing",
    }


__all__ = [
    "ATTESTATION_KEY",
    "LTX25_ACCEPTED_ON",
    "LTX25_ATTESTATION_TEXT",
    "LTX25_ATTESTATION_VERSION",
    "LicenceAttestation",
    "declared_attestation",
    "recorded_attestation",
    "standing_record",
    "workflow_ids_of",
]
