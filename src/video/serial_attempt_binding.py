"""Rebuild the registered synthetic payload for binding and one-shot dispatch."""

from __future__ import annotations

from typing import Any

from src.queue.serial_attempt import AttemptConflict, AttemptIdentity, fixture_policy
from src.utils.njr_identity import snapshot_fingerprint
from src.utils.snapshot_builder_v2 import normalized_job_from_snapshot
from src.video.serial_result_contract import canonical_bytes, sha256
from src.video.video_admission_contract import CONTRACT_KEY, _validated_admission
from src.video.video_graph_compatibility import compile_video_graph

# Exact synthetic 480x832 black PNG and the 100 golden node map (canonical JSON).
_FIXTURE = "f3e56a52e6ba837939e083da840955d546d7f4e915b5639a0a50a15f6b37eea3"
_GRAPH = "9db438b9ae3d7e93b2edf3bd60c72669f0dcf046f880389852ebb27f28c908b5"
FIXTURE_WORKFLOW = ("wan22_ti2v_5b_i2v_v1", "1.7.0")


def fixture_output_prefix(job_id: str, attempt_id: str) -> str:
    namespace = sha256(canonical_bytes([job_id, attempt_id]))
    return f"stablenew/wan22_{namespace}"


def bind_fixture(
    snapshot: dict[str, Any], job_id: str, attempt_id: str, target_id: str
) -> AttemptIdentity:
    return fixture_payload(snapshot, job_id, attempt_id, target_id)[0]


def fixture_payload(
    snapshot: dict[str, Any], job_id: str, attempt_id: str, target_id: str
) -> tuple[AttemptIdentity, bytes]:
    """Rebuild the exact registered graph and rehash inputs outside the SQLite write lock."""
    try:
        record = normalized_job_from_snapshot(snapshot)
        if (
            record is None
            or snapshot["job_id"] != job_id
            or record.job_id != job_id
            or len(record.stages) != 1
        ):
            raise AttemptConflict("Expected one explicitly targeted pilot job")
        request = _validated_admission(record, fixture_policy(target_id))
        if request is None or (request.workflow_id, request.workflow_version) != FIXTURE_WORKFLOW:
            raise AttemptConflict("Expected the admitted 5B pilot")
        # Only the detached, validated generation projection goes to the offline compiler.
        stage = request.stage_config
        contract = stage["video_execution"].pop(CONTRACT_KEY)
        if (
            type(contract["target_policy"]["version"]) is not int
            or contract["source"]["prepared_sha256"] != _FIXTURE
            or contract["source"]["original_sha256"] != _FIXTURE
            or contract["postprocessing"] != {"interpolation": None, "finishing": None}
            or stage["fps"] != 24
        ):
            raise AttemptConflict("Expected the exact synthetic pilot inputs")
        request.job_id = "matched-5b"
        graph = compile_video_graph(request, FIXTURE_WORKFLOW).backend_payload["prompt"]
        if graph["7"]["inputs"]["image"] != str(request.input_image_path):
            raise AttemptConflict("Unexpected compiled input")
        graph["7"]["inputs"]["image"] = "prepared.png"
        if sha256(canonical_bytes(graph)) != _GRAPH:
            raise AttemptConflict("Unexpected registered pilot graph")
        graph["11"]["inputs"]["filename_prefix"] = fixture_output_prefix(job_id, attempt_id)
        payload = canonical_bytes(graph)
        return AttemptIdentity(
            job_id,
            attempt_id,
            target_id,
            snapshot_fingerprint(snapshot),
            _FIXTURE,
            sha256(payload),
        ), payload
    except (AttributeError, KeyError, TypeError, ValueError, OSError, IndexError) as exc:
        raise AttemptConflict("Invalid frozen pilot admission or inputs") from exc
