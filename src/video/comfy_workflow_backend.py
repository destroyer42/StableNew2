"""Execute frozen Comfy video requests and collect artifacts, provenance, and runtime liveness evidence."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any

from src.api.http_transport import DispatchOutcomeUnknown, HttpTransportError
from src.controller.runtime_state import CancellationError
from src.pipeline.artifact_contract import (
    OUTPUT_ROLE_PRIMARY,
    OUTPUT_ROLE_RETAINED_SOURCE,
    artifact_manifest_payload,
)
from src.pipeline.secondary_motion_retirement import require_secondary_motion_block_disabled
from src.services.runtime_transition_service import (
    RUNTIME_COMFY,
    RuntimeTransitionCoordinator,
    RuntimeTransitionError,
)
from src.services.runtime_warm_hold import RuntimeWarmHold, WarmHoldClaim, get_runtime_warm_hold
from src.utils.atomic_io import atomic_write_json
from src.utils.memory_warnings import append_memory_warning
from src.utils.settings_storage import SETTINGS_FILENAME, resolve_settings_dir
from src.utils.thread_registry import get_thread_registry
from src.video.clip_finishing import (
    FINISHING_KEY,
    UPSCALE_SEEDVR2,
    finish_video_file,
    normalize_finishing,
)
from src.video.comfy_api_client import ComfyApiClient
from src.video.comfy_dependency_probe import ComfyDependencyProbe, missing_dependency_message
from src.video.comfy_finishing_passes import (
    DEFLICKER_PASS,
    FILM_METHOD,
    FILM_PASS,
    RELAYVSR_PASS,
    build_deflicker_prompt,
    build_film_prompt,
    build_relayvsr_prompt,
    pass_install_issues,
    pass_refusal,
    requested_node_refusal,
    requested_passes,
    require_frozen_pass,
)
from src.video.comfy_healthcheck import wait_for_comfy_ready
from src.video.comfy_process_manager import (
    ComfyLaunchFailed,
    ComfyProcessConfig,
    ComfyProcessExited,
    ComfyProcessManager,
    ComfyStartupError,
    build_default_comfy_process_config,
    get_global_comfy_process_manager,
)
from src.video.comfy_progress import (
    ComfyPhase,
    ComfyPromptProgress,
    progress_socket,
    prompt_progress,
)
from src.video.comfy_warm_family import claim_key
from src.video.container_metadata import write_video_container_metadata
from src.video.depth_map_resolver import DepthMapResolver
from src.video.frames_out import (
    FramesOutRecord,
    encode_frames_out,
    frames_output_fps,
    natural_frame_order,
)
from src.video.licence_attestation import ATTESTATION_KEY, recorded_attestation
from src.video.managed_comfy_runtime import (
    missing_required_flags,
    plan_comfy_launch,
    verify_a14b_launch_args,
    workflow_launch_requirements,
)
from src.video.motion_alignment_preparation import verify_aligned_dispatch
from src.video.owned_comfy_nodes import OWNED_NODE_KIND
from src.video.runtime_version_check import runtime_version_warning
from src.video.seedvr2_upscale import (
    HISTORY_TIMEOUT_SECONDS as UPSCALE_HISTORY_TIMEOUT_SECONDS,
)
from src.video.seedvr2_upscale import (
    WORK_DIR_SUFFIX as UPSCALE_WORK_DIR_SUFFIX,
)
from src.video.seedvr2_upscale import (
    build_upscale_prompt,
    encode_lossless_input,
    require_frozen_upscale,
    upscale_install_issues,
    upscale_node_issues,
    upscale_readiness_spec,
    upscale_refusal,
    upscale_size_issue,
    upscale_size_warning_text,
)
from src.video.svd_errors import SVDExportError, SVDPostprocessError
from src.video.video_artifact_helpers import build_video_artifact_bundle
from src.video.video_backend_types import (
    CONTROL_CAMERA_INTENT,
    CONTROL_CONTROL_VIDEO,
    CONTROL_END_ANCHOR,
    CONTROL_MID_ANCHORS,
    CONTROL_NEGATIVE_PROMPT,
    CONTROL_POSE_VIDEO,
    CONTROL_PROMPT_TEXT,
    CONTROL_SOURCE_IMAGE,
    CONTROL_START_ANCHOR,
    VIDEO_TASK_IMAGE_TO_VIDEO,
    VideoBackendCapabilities,
    VideoExecutionRequest,
    VideoExecutionResult,
)
from src.video.video_export import export_image_sequence_video
from src.video.video_interpolation import (
    VideoInterpolationRequest,
    VideoInterpolationResult,
    interpolate_frame_files,
    interpolate_video_file,
    normalize_interpolation_request,
)
from src.video.wan_helper_loras import (
    HELPER_LORAS_KEY,
    helper_file_issues,
    unlisted_helper_files,
    verified_record,
)
from src.video.workflow_asset_integrity import configured_asset_issues, model_folders
from src.video.workflow_catalog_wan_animate2 import is_cache_version
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_frame_count import (
    frame_count_policy,
    interpolation_source_fps,
    parse_frame_count,
)
from src.video.workflow_input_integrity import verify_exact_dispatch_inputs
from src.video.workflow_launch_attention import launch_attention
from src.video.workflow_readiness import WorkflowResourceReadiness, not_qualified_warning
from src.video.workflow_readiness import required_launch_flags as _required_launch_flags
from src.video.workflow_registry import WorkflowRegistry, build_default_workflow_registry

logger = logging.getLogger(__name__)


def shared_comfy_process_manager() -> ComfyProcessManager | None:
    """The single StableNew-managed ComfyUI owner for callers outside this backend (the still-image backend).

    Returns the registered global manager, or constructs one from the default launch configuration (which registers
    itself globally); ``None`` when no managed launch configuration exists. Keeping the construction here keeps
    ``ComfyProcessManager`` to one production construction site (P3-2 N1). This backend's own path is unchanged.
    """

    manager = get_global_comfy_process_manager()
    if manager is not None:
        return manager
    config = build_default_comfy_process_config()
    return ComfyProcessManager(config) if config is not None else None


def _release_owned_runtime_after_job(spec: Any) -> bool:
    policy = (getattr(spec, "backend_defaults", None) or {}).get("runtime_policy")
    return isinstance(policy, Mapping) and policy.get("release_owned_runtime_after_job") is True


def _keep_warm_seconds(spec: Any) -> float:
    """Idle grace (seconds) a release-after-job workflow keeps its owned runtime warm for the next job; 0 = none."""
    policy = (getattr(spec, "backend_defaults", None) or {}).get("runtime_policy")
    key = (getattr(spec, "workflow_id", ""), getattr(spec, "workflow_version", ""))
    if not isinstance(policy, Mapping) or is_cache_version(*key):  # cache slot = pose only
        return 0.0
    value = policy.get("keep_warm_between_jobs_seconds")
    number = value if isinstance(value, int | float) and not isinstance(value, bool) else 0
    return float(number) if number > 0 else 0.0


def _output_stem(request: VideoExecutionRequest) -> str:
    """NAME-INFO: the file stem the runner chose for this clip (``""`` for a direct backend call)."""

    return str((request.context_metadata or {}).get("output_stem") or "")


def _is_generated_output(descriptor: Mapping[str, Any]) -> bool:
    """Only files a workflow *produced* are artifacts.  Comfy also reports previews of inputs
    (for example ``LoadVideo`` echoes its source clip as ``type: input``) and temp previews;
    neither is a generated result."""

    return str(descriptor.get("type") or "output") == "output"


# (node class, input) pairs whose value is a local file the Comfy server must hold in its input
# directory.  The file is uploaded as a copy through the Comfy API; the source is never modified.
_UPLOADED_FILE_INPUTS = {("LoadImage", "image"), ("LoadVideo", "file")}


def _driving_video_provenance(stage_config: Mapping[str, Any]) -> dict[str, Any]:
    path = str(stage_config.get("pose_video_path") or "").strip()
    if not path:
        return {}
    record: dict[str, Any] = {
        "pose_video": {"path": path, "sha256": stage_config.get("pose_video_sha256")}
    }
    preparation = stage_config.get("motion_source_preparation")
    if isinstance(preparation, Mapping) and preparation:
        record["motion_source_preparation"] = dict(preparation)  # PR-VID-MOTION-210
    return record


def _file_sha256(path: Any) -> str | None:
    try:
        return hashlib.sha256(Path(str(path)).read_bytes()).hexdigest()
    except (OSError, TypeError, ValueError):
        return None


def _control_provenance(
    spec: Any, request: Any, stage_config: Mapping[str, Any]
) -> dict[str, Any]:
    """Frozen workflow controls plus one self-contained record a later Learning package can read.

    Emitted only for jobs that carry operator controls or a driving video (data-driven, not by
    workflow name).  It restates what the immutable job already froze -- nothing is re-derived.
    """

    controls = stage_config.get("operator_controls")
    driving = _driving_video_provenance(stage_config)
    if not controls and not driving:
        return {}
    identity = _mapping_dict((getattr(spec, "backend_defaults", None) or {}).get("provenance"))
    record: dict[str, Any] = {
        "workflow": {
            "workflow_id": spec.workflow_id,
            "workflow_version": spec.workflow_version,
            "pinned_revision": spec.pinned_revision,
            "qualified_graph_sha256": identity.get("qualified_graph_sha256"),
            "comfyui_version": identity.get("comfyui_version"),
            "comfyui_revision": identity.get("comfyui_revision"),
        },
        "source_image": {
            "path": str(request.input_image_path) if request.input_image_path else None,
            "sha256": _file_sha256(request.input_image_path) if request.input_image_path else None,
        },
        "prompt": request.prompt,
        "negative_prompt": request.negative_prompt,
        "seed": stage_config.get("seed"),
        "operator_controls": dict(controls) if isinstance(controls, Mapping) else {},
        **driving,
    }
    result: dict[str, Any] = {"control_record": record}
    if isinstance(controls, Mapping) and controls:
        result["operator_controls"] = dict(controls)
    return result


def _actual_runtime_identity(system_stats: Any) -> dict[str, str]:
    """What the serving ComfyUI itself reports about its own runtime (observed, not declared).

    Read from the ``/system_stats`` already fetched for resource readiness, so it costs no extra
    request; absent fields (a stub or older server) are simply omitted.  Recorded beside the
    workflow's declared qualification so a job's artifacts show which runtime actually produced them.
    ``required_frontend_version`` keeps the meaning of its source field: the frontend version the
    server declares it requires, not a measurement of the frontend actually serving the request.
    """

    system = _mapping_dict(system_stats.get("system")) if isinstance(system_stats, Mapping) else {}
    python_version = str(system.get("python_version") or "").split(" ", 1)[0]
    fields = {
        "comfyui_version": system.get("comfyui_version"),
        "python_version": python_version,
        "pytorch_version": system.get("pytorch_version"),
        "required_frontend_version": system.get("required_frontend_version"),
    }
    return {name: str(value) for name, value in fields.items() if value}


def _with_output_role(
    payload: Mapping[str, Any], path: Any, retained_paths: Sequence[str] | None
) -> Mapping[str, Any]:
    """``payload`` with this file's ``output_role`` when the job recorded retained outputs, else unchanged."""

    if not retained_paths:
        return payload
    retained = {Path(str(item)).resolve() for item in retained_paths}
    role = (
        OUTPUT_ROLE_RETAINED_SOURCE if Path(str(path)).resolve() in retained else OUTPUT_ROLE_PRIMARY
    )
    return {**payload, "output_role": role}


def _supersede_clip(outputs: Mapping[str, Any], clip: str) -> dict[str, Any]:
    """``clip`` becomes the authoritative output; the one it was made from is kept as retained."""

    return {
        **outputs,
        "retained_paths": [*(outputs.get("retained_paths") or ()), str(outputs["video_path"])],
        "primary_path": clip,
        "output_paths": [clip, *outputs["output_paths"]],
        "video_path": clip,
        "video_paths": [clip, *outputs["video_paths"]],
    }


def _expected_frame_count(stage_config: Mapping[str, Any]) -> int | None:
    """The frame count frozen at admission, when the job has one."""

    try:
        count = int(stage_config.get("frame_count") or 0)
    except (TypeError, ValueError):
        return None
    return count or None


def _length_provenance(spec: Any, stage_config: Mapping[str, Any]) -> dict[str, Any]:
    """Frozen frame count and declared FPS for a variable-length workflow (else empty)."""

    policy = frame_count_policy(spec)
    if policy is None or stage_config.get("frame_count") in (None, ""):
        return {}
    frame_count = int(stage_config["frame_count"])
    return {
        "frame_count": frame_count,
        "fps": policy["fps"],
        "approximate_seconds": round(frame_count / policy["fps"], 1),
    }


def _build_missing_runtime_message(base_url: str, reason: Exception | None = None) -> str:
    message = (
        "ComfyUI is not running and StableNew has no managed ComfyUI launch configuration. "
        f"Tried base URL '{base_url}'. In Engine Settings > Video runtime (ComfyUI), choose "
        "'Use managed install' (it writes comfy_command and comfy_workdir in "
        f"{resolve_settings_dir() / SETTINGS_FILENAME}) "
        "and restart StableNew, or start ComfyUI yourself at that URL before running the "
        "video_workflow stage."
    )
    if reason is not None:
        message = f"{message} Last probe error: {reason}"
    return message


def _dedupe_paths(values: list[str]) -> list[str]:
    seen: set[str] = set()
    deduped: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        deduped.append(text)
    return deduped


def _mapping_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _contains_locator(payload: Any, locator: str) -> bool:
    needle = str(locator or "").strip().lower()
    if not needle:
        return False
    if isinstance(payload, Mapping):
        for key, value in payload.items():
            if needle in str(key).lower() or _contains_locator(value, needle):
                return True
        return False
    if isinstance(payload, (list, tuple, set)):
        return any(_contains_locator(item, needle) for item in payload)
    return needle in str(payload).lower()


def _has_model_inventory(payload: Any) -> bool:
    if isinstance(payload, Mapping):
        for key, value in payload.items():
            normalized = str(key or "").strip().lower()
            if normalized in {"models", "checkpoints", "loras", "vae"}:
                return True
            if _has_model_inventory(value):
                return True
        return False
    if isinstance(payload, (list, tuple, set)):
        return any(_has_model_inventory(item) for item in payload)
    return False


# While a queued prompt is confirmed alive on the Comfy server, the backend reports bounded
# execution liveness at most this often.  It must stay well below the runner-stall watchdog
# interval (SystemWatchdogV2.RUNNER_STALL_S) and is only ever emitted inside the backend's own
# execution wait (`history_timeout`), so it can never suppress a stall past that bound.
_LIVENESS_REPORT_INTERVAL_S = 5.0
# VID-FINISH: how long the VRAM check before the upscale waits for ComfyUI to finish unloading.
UPSCALE_UNLOAD_WAIT_SECONDS = 30.0
UPSCALE_UNLOAD_POLL_SECONDS = 1.0


# A status poll (``GET /history/<id>``) that gets no answer (read timeout, connection dropped after sending) is not a
# failed job: ComfyUI's HTTP thread can stall for many seconds while it loads a model or decodes a long clip.  The wait
# retries such a poll with this short backoff until its own deadline; only that deadline, an execution error ComfyUI
# reports, or the owned ComfyUI process exiting fails the job.  Retries are logged at most once a minute.
_HISTORY_POLL_BACKOFF_S = (1.0, 2.0, 4.0, 8.0)
_HISTORY_POLL_RETRY_LOG_INTERVAL_S = 60.0


class HistoryPollRetry:
    """Spaces and logs the retries of status polls that got no answer (shared by the video and image Comfy waits)."""

    def __init__(self, label: str, prompt_id: str) -> None:
        self._label = label
        self._prompt_id = prompt_id
        self._last_log: float | None = None
        self.consecutive = 0
        self.total = 0
        self.last_error: BaseException | None = None

    def record(self, exc: BaseException, now: float) -> float:
        """Count one unanswered poll; return the backoff before the next one."""

        self.consecutive += 1
        self.total += 1
        self.last_error = exc
        if self._last_log is None or now - self._last_log >= _HISTORY_POLL_RETRY_LOG_INTERVAL_S:
            self._last_log = now
            logger.warning(
                "%s status poll for prompt %s got no answer (%s); retrying until the job's timeout "
                "(%d unanswered in a row, %d in all)",
                self._label, self._prompt_id, exc, self.consecutive, self.total,
            )
        return _HISTORY_POLL_BACKOFF_S[min(self.consecutive, len(_HISTORY_POLL_BACKOFF_S)) - 1]

    def answered(self) -> None:
        self.consecutive = 0

    def timeout_detail(self) -> str:
        if not self.total:
            return ""
        return f"; {self.total} status poll(s) got no answer, the last: {self.last_error}"


def _owned_comfy_exited(manager: Any) -> bool:
    """True only when StableNew launched the ComfyUI process and it is no longer running."""

    try:
        return bool(manager is not None and manager.owns_process and not manager.is_running())
    except Exception:  # noqa: BLE001 - an unreadable owner is not evidence that the process exited
        return False


def _queue_membership(queue: Any, prompt_id: str) -> str | None:
    """``"running"`` / ``"pending"`` when Comfy's ``/queue`` payload lists the prompt, else ``None``."""

    if not isinstance(queue, Mapping):
        return None
    for key, state in (("queue_running", "running"), ("queue_pending", "pending")):
        for item in queue.get(key) or ():
            if isinstance(item, (list, tuple)) and len(item) > 1 and str(item[1]) == prompt_id:
                return state
    return None


def _prompt_is_live(client: Any, prompt_id: str) -> bool:
    """True only when the Comfy server itself still lists the prompt as running or pending.

    A merely responsive endpoint is not evidence of execution: a prompt that is in neither the
    live queue nor the history is not alive, and an unreachable server raises or times out.
    """

    try:
        queue = client.get_queue()
    except Exception:
        return False
    return _queue_membership(queue, prompt_id) is not None


def _is_cancelled(cancel_token: Any) -> bool:
    checker = getattr(cancel_token, "is_cancelled", None)
    try:
        return bool(checker()) if callable(checker) else False
    except Exception:  # noqa: BLE001 - a broken token must not abort a healthy generation
        return False


def _raise_if_cancelled(cancel_token: Any, where: str) -> None:
    if _is_cancelled(cancel_token):
        raise CancellationError(f"Comfy workflow cancelled {where}")


def _add_memory_warning(exc: BaseException, warnings: Sequence[str], cancel_token: Any) -> None:
    """Warn, don't block: a job that ran after a low-memory warning and then failed names the warning.

    The exception keeps its type and traceback; only its message gains the warning, so a real
    out-of-memory error says what was low before the run. A cancellation is left as it is."""

    if isinstance(exc, CancellationError) or _is_cancelled(cancel_token):
        return
    append_memory_warning(exc, warnings)


def _upscale_size_warning(stage_config: Mapping[str, Any]) -> str | None:
    """VID-FINISH: a clip outside what the upscale's memory estimate covers is warned about, then upscaled."""

    target = _mapping_dict(
        _mapping_dict(stage_config.get("source_preparation")).get("target_dimensions")
    )
    issue = upscale_size_issue(
        int(target.get("width") or 0),
        int(target.get("height") or 0),
        _expected_frame_count(stage_config) or 0,
    )
    return upscale_size_warning_text(issue) if issue else None


def _history_entry_from_payload(
    payload: Mapping[str, Any], prompt_id: str
) -> dict[str, Any] | None:
    if "outputs" in payload:
        return dict(payload)
    prompt_key = str(prompt_id or "").strip()
    if prompt_key and prompt_key in payload and isinstance(payload[prompt_key], Mapping):
        return dict(payload[prompt_key])
    return None


def _history_ready(entry: Mapping[str, Any]) -> bool:
    outputs = entry.get("outputs")
    if isinstance(outputs, Mapping) and outputs:
        return True
    status = entry.get("status")
    if isinstance(status, Mapping):
        if status.get("completed") is True:
            return True
        status_str = str(status.get("status_str") or "").strip().lower()
        if status_str in {"success", "completed", "done"}:
            return True
    return False


def _history_failed(entry: Mapping[str, Any]) -> bool:
    status = entry.get("status")
    if not isinstance(status, Mapping):
        return False
    return str(status.get("status_str") or "").strip().lower() in {
        "error",
        "failed",
        "failure",
        "cancelled",
        "canceled",
        "interrupted",
    }


def _history_nonterminal(entry: Mapping[str, Any]) -> bool:
    """Only an explicit in-progress status is evidence of execution liveness."""

    status = entry.get("status")
    if not isinstance(status, Mapping) or status.get("completed") is not False:
        return False
    return str(status.get("status_str") or "").strip().lower() in {
        "running",
        "pending",
        "queued",
        "executing",
    }


def _history_failure_detail(entry: Mapping[str, Any]) -> str:
    """Keep Comfy's allocation/error diagnosis in the job failure, without dumping the graph or traceback."""

    status = entry.get("status")
    if not isinstance(status, Mapping):
        return ""
    messages = status.get("messages")
    if not isinstance(messages, (list, tuple)):
        return ""
    for message in messages:
        if not isinstance(message, (list, tuple)) or len(message) != 2:
            continue
        kind, detail = message
        if kind == "execution_error" and isinstance(detail, Mapping):
            return ": ".join(
                str(detail[key]).strip()
                for key in ("exception_type", "exception_message")
                if detail.get(key)
            )[:2000]
    return ""


#: Bindings that read segment 0's prepared source in a sequence: the SVI reference pad (VID-A14B-SVI-375) and the
#: whole-driver continuation's identity image (ANIM-LONG).
_SEQUENCE_SOURCE_BINDINGS = ("ref_pad_image", "identity_image")


def _sequence_ref_pad_hash(spec: Any, stage_config: Mapping[str, Any]) -> tuple[str, str] | None:
    """``(path, sha256)`` the reference pad or identity image must match before upload, when the job is a sequence.

    The pad (VID-A14B-SVI-375) and the identity image (ANIM-LONG) are segment 0's prepared source; a sequence plan
    records that file's SHA-256, so a later segment (or a resume) never uses an image that changed after admission.
    A single clip uses its own, runner-verified input.

    STORY-MIX: a storyboard take's plan names its original picture, and an identity image is that file or nothing:
    segment 0's source is the hand-off frame there, which would silently turn re-reading the original off."""

    if not any(
        binding.binding_name in _SEQUENCE_SOURCE_BINDINGS for binding in spec.input_bindings
    ):
        return None
    path = str(_mapping_dict(stage_config.get("source_preparation")).get("prepared_image_path") or "")
    plan = _mapping_dict(stage_config.get("sequence_metadata"))
    identity = _mapping_dict(plan.get("identity"))
    if identity and any(binding.binding_name == "identity_image" for binding in spec.input_bindings):
        if path != str(identity.get("path") or ""):
            raise ValueError(
                "This take re-reads the storyboard's original picture, but the job names another file for it."
            )
        return path, str(identity.get("sha256") or "")
    source = _mapping_dict(plan.get("source"))
    if not path or not source.get("sha256") or str(source.get("path") or "") != path:
        return None
    return path, str(source["sha256"])


def _aligned_subject_path(spec: Any, request: Any) -> Any:
    """The picture an aligned driver is compared with at dispatch: the job's reference image, or, for a continuation
    segment that re-anchors on the original picture (ANIM-LONG), that original (the carried frame is not the picture
    the alignment was made for)."""

    if any(binding.binding_name == "identity_image" for binding in spec.input_bindings):
        stage_config = request.stage_config or {}
        identity = _mapping_dict(stage_config.get("source_preparation")).get("prepared_image_path")
        if identity:
            return identity
    return request.input_image_path


class ComfyWorkflowVideoBackend:
    backend_id = "comfy"
    capabilities = VideoBackendCapabilities(
        backend_id=backend_id,
        stage_types=("video_workflow",),
        tasks=(VIDEO_TASK_IMAGE_TO_VIDEO,),
        controls=(
            CONTROL_SOURCE_IMAGE,
            CONTROL_PROMPT_TEXT,
            CONTROL_NEGATIVE_PROMPT,
            CONTROL_START_ANCHOR,
            CONTROL_END_ANCHOR,
            CONTROL_MID_ANCHORS,
            CONTROL_CONTROL_VIDEO,
            CONTROL_POSE_VIDEO,
            CONTROL_CAMERA_INTENT,
        ),
        required_controls=(CONTROL_SOURCE_IMAGE,),
    )

    def __init__(
        self,
        *,
        workflow_registry: WorkflowRegistry | None = None,
        compiler: WorkflowCompiler | None = None,
        client: ComfyApiClient | None = None,
        dependency_probe: ComfyDependencyProbe | None = None,
        depth_map_resolver: DepthMapResolver | None = None,
        process_manager: ComfyProcessManager | None = None,
        readiness: WorkflowResourceReadiness | None = None,
        transition: RuntimeTransitionCoordinator | None = None,
        warm_hold: RuntimeWarmHold | None = None,
        base_url: str = "http://127.0.0.1:8188",
        history_poll_interval: float = 0.5,
        history_timeout: float = 120.0,
    ) -> None:
        self._workflow_registry = workflow_registry or build_default_workflow_registry()
        self._compiler = compiler or WorkflowCompiler()
        self._client = client
        self._dependency_probe = dependency_probe
        self._depth_map_resolver = depth_map_resolver or DepthMapResolver()
        self._readiness = readiness or WorkflowResourceReadiness()
        self._transition = transition or RuntimeTransitionCoordinator()
        self._process_manager = process_manager
        self._managed_process_manager: ComfyProcessManager | None = None
        #: Pid of the owned Comfy process that served the previous segment of a sequence (``None`` outside one),
        #: and that segment's workflow id and version.
        self._sequence_warm_pid: int | None = None
        self._sequence_warm_key: tuple[str, str] | None = None
        #: The process-wide idle hold between consecutive jobs of one workflow (VID-WARM-373).
        self._warm_hold = warm_hold or get_runtime_warm_hold()
        self._base_url = str(base_url or "http://127.0.0.1:8188").rstrip("/")
        self._history_poll_interval = max(history_poll_interval, 0.1)
        self._history_timeout = max(history_timeout, 5.0)

    def validate_workflow(self, request: VideoExecutionRequest) -> None:
        """Fail before dispatch when the explicit workflow is unknown, not approved, or does not
        declare a requested control.  Never selects or substitutes a workflow."""

        stage_config = dict(request.stage_config or {})
        workflow_id = str(request.workflow_id or stage_config.get("workflow_id") or "").strip()
        if not workflow_id:
            raise ValueError("video workflow requests require an explicit workflow_id")
        version = str(request.workflow_version or stage_config.get("workflow_version") or "")
        spec = self._workflow_registry.get(
            workflow_id,
            version.strip() or None,
            allow_experimental=bool(request.experimental_opt_in),
        )
        missing = sorted(set(request.requested_controls) - set(spec.accepted_controls))
        if missing:
            raise ValueError(
                f"workflow '{spec.workflow_id}' v{spec.workflow_version} does not declare "
                f"requested controls {missing}"
            )

    def execute(self, pipeline: Any, request: VideoExecutionRequest) -> VideoExecutionResult | None:
        _raise_if_cancelled(request.cancel_token, "before backend initialization")
        stage_config = deepcopy(dict(request.stage_config or {}))
        request.stage_config = stage_config
        workflow_id = str(
            request.workflow_id or stage_config.get("workflow_id") or stage_config.get("id") or ""
        ).strip()
        workflow_version = (
            str(
                request.workflow_version
                or stage_config.get("workflow_version")
                or stage_config.get("version")
                or ""
            ).strip()
            or None
        )
        if not workflow_id:
            raise ValueError("video_workflow stage requires workflow_id")

        # Governance first: an unknown/disabled/un-opted-in workflow never starts a runtime.
        spec = self._workflow_registry.get(
            workflow_id, workflow_version, allow_experimental=bool(request.experimental_opt_in)
        )
        if spec.backend_id != self.backend_id:
            raise ValueError(
                f"Workflow '{spec.workflow_id}' is registered for backend '{spec.backend_id}', "
                f"not '{self.backend_id}'"
            )
        # Retired secondary motion (D8) is refused before any runtime is started or dispatched.
        verify_exact_dispatch_inputs(spec, request)
        verify_aligned_dispatch(request.stage_config or {}, _aligned_subject_path(spec, request))
        if spec.backend_defaults.get("asset_integrity"):
            manager = self._resolve_process_manager()
            config = getattr(manager, "config", None) if manager else build_default_comfy_process_config()
            issues = configured_asset_issues(spec, config)
            if issues:
                raise ValueError("; ".join(issues))
        # LIMITS-VIDEO: a not_qualified policy warns and runs; a later failure of this job names it.
        unqualified = not_qualified_warning(self._readiness.policy_for(spec))
        self._verify_helper_lora_files(spec, stage_config)
        require_secondary_motion_block_disabled(stage_config.get("secondary_motion"))
        # An illegal frozen length fails before any runtime is started or dispatched.
        if frame_count_policy(spec) is not None:
            parse_frame_count(spec, stage_config.get("frame_count"))
        # Requested RIFE smoothing is validated before anything starts: an unsupported factor or an unknown frame
        # rate fails here, not after the clip has been generated.  A missing runtime does not (warn and run).
        if normalize_interpolation_request(stage_config.get("interpolation")) is not None:
            interpolation_source_fps(spec, stage_config)
        # VID-FINISH: a bad loop/trim request, or a finishing pass that cannot run, also fails before anything starts.
        comfy_finishing = self._require_finishing(spec, stage_config)
        # VID-WARM-373: claim the hold before anything touches the runtime. A held process whose models and launch match
        # is reused (WARM-FAMILY-64); any other is released first, so the launch-flag check below judges a fresh launch.
        _raise_if_cancelled(request.cancel_token, "before claiming the runtime")
        warm_key = (str(spec.workflow_id), str(spec.workflow_version))
        claim = self._warm_hold.claim(
            runtime=RUNTIME_COMFY,
            key=claim_key(spec, self._warm_hold, self._workflow_registry),
            current_pid=self._owned_running_pid,
        )
        if claim.status != "none":
            logger.info("Workflow '%s' warm-hold claim: %s", spec.workflow_id, claim.to_dict())
        # VUX-9: a sequence segment whose launch (attention profile, required flags) the process the sequence holds
        # cannot serve releases it first, so the check below and the start judge a fresh launch for this segment.
        profile_switch = self._release_sequence_runtime_for_launch(spec) if request.hold_runtime else None

        # A declared launch requirement (e.g. the qualified pinned-memory-off policy) must be
        # provable from StableNew's own managed launch configuration before anything starts.
        try:
            self._verify_required_launch_flags(spec)
        except BaseException:
            if claim.warm and _release_owned_runtime_after_job(spec):
                self._release_owned_runtime()  # the claimed process is neither held nor used: release it
            raise

        # Low-memory and not-qualified warnings this job ran with; a later failure names them.
        memory_notes: list[str] = [unqualified] if unqualified else []
        if request.hold_runtime or not _release_owned_runtime_after_job(spec):
            # A sequence segment (hold_runtime) leaves the owned runtime warm for the next segment;
            # the sequence's own end-of-job release (release_for_sequence) is the only one.
            try:
                result = self._execute_on_runtime(
                    pipeline, request, spec, stage_config, workflow_id,
                    warm_claim=claim, memory_notes=memory_notes,
                )
            except Exception as exc:
                _add_memory_warning(exc, memory_notes, request.cancel_token)
                raise
            if request.hold_runtime:
                # Remember which owned process now holds the model, so the next segment is judged warm only if
                # it is still that very process.
                self._sequence_warm_pid = self._owned_running_pid()
                self._sequence_warm_key = warm_key
            if result is not None and profile_switch is not None:
                result.backend_metadata["runtime_profile_switch"] = dict(profile_switch)
                result.diagnostic_payload["runtime_profile_switch"] = dict(profile_switch)
            return result

        # Declared runtime policy: once this job has touched the managed runtime, release the
        # process StableNew owns on every exit path (success, failure, or interruption) so the
        # next queued job starts from a fresh runtime.  An external or unowned Comfy is never
        # stopped.  BaseException, so an interrupt cannot leave a resident runtime behind; the
        # original exception always propagates (its message names any low-memory warning).
        try:
            result = self._execute_on_runtime(
                pipeline, request, spec, stage_config, workflow_id,
                warm_claim=claim, memory_notes=memory_notes,
            )
        except BaseException as exc:
            _add_memory_warning(exc, memory_notes, request.cancel_token)
            self._release_owned_runtime()
            raise
        # VID-WARM-373: a workflow that declares an idle grace keeps the owned process warm after a successful
        # job instead of stopping it; the hold ends on the next claim, another runtime's preparation, or the grace.
        # VID-FINISH: a finishing pass leaves other models loaded, so its runtime is released, never held.
        release = (
            None if comfy_finishing else self._hold_owned_runtime(spec, warm_key)
        ) or self._release_owned_runtime()
        if result is not None:
            result.backend_metadata["runtime_release"] = dict(release)
            result.diagnostic_payload["runtime_release"] = dict(release)
            if claim.status != "none":
                result.backend_metadata["runtime_reuse"] = claim.to_dict()
                result.diagnostic_payload["runtime_reuse"] = claim.to_dict()
        return result

    def _verify_helper_lora_files(self, spec: Any, stage_config: Mapping[str, Any]) -> None:
        """WAN-LORA: the frozen helpers still match the pins, and so does every file ComfyUI could serve for them."""

        frozen = stage_config.get(HELPER_LORAS_KEY)
        if not frozen:
            return
        record = verified_record(spec, frozen)
        manager = self._resolve_process_manager()
        config = (
            getattr(manager, "config", None) if manager else build_default_comfy_process_config()
        )
        try:
            folders = model_folders(
                tuple(getattr(config, "command", ()) or ()),
                getattr(config, "working_dir", None),
                extra_kinds=("loras",),
            )["loras"]
        except (OSError, ValueError) as exc:
            raise ValueError(f"Helper LoRA files cannot be verified: {exc}") from exc
        issues = helper_file_issues(record, folders)
        if issues:
            raise ValueError("; ".join(issues))

    def _require_finishing(self, spec: Any, stage_config: Mapping[str, Any]) -> bool:
        """VID-FINISH pre-dispatch checks; says whether the job runs a second model on ComfyUI after the clip."""

        finishing = normalize_finishing(stage_config.get(FINISHING_KEY))
        if finishing is not None and finishing.edits:
            interpolation_source_fps(spec, stage_config)
        seedvr2 = bool(
            finishing is not None
            and finishing.upscale
            and finishing.upscale_method == UPSCALE_SEEDVR2
        )
        passes = requested_passes(stage_config)
        if not seedvr2 and not passes:
            return False
        if seedvr2:
            require_frozen_upscale(stage_config[FINISHING_KEY]["upscale"])
            if frames_output_fps(spec) is None:
                raise ValueError("The SeedVR2 upscale needs a workflow that saves its frames.")
            size_warning = _upscale_size_warning(stage_config)
            if size_warning:
                logger.warning(size_warning)  # warn, don't block: the upscale runs (owner, 2026-11-28)
        for finishing_pass, block in passes:
            require_frozen_pass(finishing_pass, block)
            if frames_output_fps(spec) is None:
                raise ValueError(
                    f"The {finishing_pass.title} needs a workflow that saves its frames."
                )
        manager = self._resolve_process_manager()
        config = (
            getattr(manager, "config", None) if manager else build_default_comfy_process_config()
        )
        if seedvr2:
            issues = upscale_install_issues(config)
            if issues:
                raise ValueError(upscale_refusal(issues))
        for finishing_pass, _block in passes:
            issues = pass_install_issues(finishing_pass, config)
            if issues:
                raise ValueError(pass_refusal(finishing_pass, issues))
        return True

    def _finish_clip(
        self,
        pipeline: Any,
        client: ComfyApiClient,
        request: VideoExecutionRequest,
        spec: Any,
        stage_config: Mapping[str, Any],
        resolved_outputs: dict[str, Any],
        frames_out_record: FramesOutRecord | None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Upscale, deflicker, smooth, then trim/loop the clip; return its outputs and what the manifest records.

        Each step makes a new file. The last one is the authoritative output; every earlier clip (the native one
        first) stays on disk and in the lists, recorded as retained, so it never reaches review, the phone gateway or
        Immich (owner decision 2026-11-26)."""

        smoothing = normalize_interpolation_request(stage_config.get("interpolation"))
        finishing = normalize_finishing(stage_config.get(FINISHING_KEY))
        upscaling = finishing is not None and finishing.upscale
        deflickering = finishing is not None and finishing.deflicker
        film = smoothing is not None and smoothing.method == FILM_METHOD
        records: dict[str, Any] = {}
        native = str(resolved_outputs.get("video_path") or "")
        if finishing is not None and not native:
            raise RuntimeError("The workflow made no video file to upscale, trim or loop.")
        stem = Path(native).stem if native else ""
        smooth_stem = stem
        output_dir = Path(request.output_dir)
        frames = list(resolved_outputs.get("frame_paths") or ())
        native_frames = list(frames)
        fps = 0
        work_dir: Path | None = None
        if upscaling or deflickering or film:
            fps = int(frames_output_fps(spec) or 0)
            work_dir = output_dir / f"{stem}{UPSCALE_WORK_DIR_SUFFIX}"

        def encode_passed_frames() -> dict[str, Any]:
            """The frames of the last pass become the clip (there is no smoothing to encode them)."""

            clip = export_image_sequence_video(
                image_paths=[Path(path) for path in frames],
                output_path=output_dir / f"{smooth_stem}.mp4",
                fps=fps,
                cancel_token=request.cancel_token,
                require_all_frames=True,
            )
            return _supersede_clip(resolved_outputs, str(clip))

        try:
            if upscaling:
                smooth_stem = f"{stem}_upscaled"
                frames, records["upscale"] = self._upscale_frames(
                    pipeline,
                    client,
                    request,
                    stage_config[FINISHING_KEY]["upscale"],
                    frames,
                    fps,
                    work_dir,
                )
            if deflickering:
                smooth_stem = f"{smooth_stem}_deflickered"
                frames, records["deflicker"] = self._deflicker_frames(
                    pipeline,
                    client,
                    request,
                    require_frozen_pass(DEFLICKER_PASS, stage_config[FINISHING_KEY]["deflicker"]),
                    frames,
                    fps,
                    work_dir,
                    # The clip before the upscale is the steadier guide; without one the node guides itself.
                    guide_frames=native_frames if upscaling else None,
                )
            if smoothing is None:
                if upscaling or deflickering:
                    resolved_outputs = encode_passed_frames()
            elif resolved_outputs.get("video_path"):
                try:
                    if film:
                        smoothed = self._film_frames(
                            pipeline,
                            client,
                            request,
                            smoothing,
                            frames,
                            fps,
                            work_dir,
                            output_dir / f"{smooth_stem}_smooth.mp4",
                        )
                    elif frames_out_record is not None:
                        smoothed = interpolate_frame_files(
                            frame_paths=frames,
                            output_dir=request.output_dir,
                            stem=smooth_stem,
                            source_fps=interpolation_source_fps(spec, stage_config),
                            request=smoothing,
                            cancel_token=request.cancel_token,
                        )
                    else:
                        smoothed = interpolate_video_file(
                            video_path=str(resolved_outputs["video_path"]),
                            output_dir=request.output_dir,
                            source_fps=interpolation_source_fps(spec, stage_config),
                            request=smoothing,
                            cancel_token=request.cancel_token,
                        )
                except CancellationError:
                    raise
                except Exception as exc:
                    # Warn and run: the generated clip is kept, unsmoothed, and the record says why. A ComfyUI pass
                    # can fail in more ways than the RIFE program, so FILM keeps the clip on any of them.
                    if not film and not isinstance(exc, (SVDPostprocessError, SVDExportError, OSError)):
                        raise
                    _raise_if_cancelled(request.cancel_token, "while the clip was smoothed")
                    reason = f"{type(exc).__name__}: {exc}"[:500]
                    logger.warning("The clip was not smoothed: %s", reason)
                    self._emit_memory_warning(
                        pipeline, request, (f"The clip was not smoothed. {reason}",)
                    )
                    records["interpolation_error"] = reason
                    if upscaling or deflickering:
                        resolved_outputs = encode_passed_frames()
                else:
                    resolved_outputs = _supersede_clip(resolved_outputs, smoothed.video_path)
                    records["interpolation"] = smoothed.to_dict()
                    if film:
                        records["interpolation"].update(
                            method=FILM_METHOD,
                            pass_id=FILM_PASS.pass_id,
                            pass_version=FILM_PASS.version,
                        )
                    fps = int(smoothed.output_fps)
        finally:
            if work_dir is not None:
                # A finishing model must not stay loaded, or the next job's VRAM check reads it as another
                # program's memory.
                self._unload_owned_models(client)
                shutil.rmtree(work_dir, ignore_errors=True)
        if finishing is not None and finishing.edits:
            _raise_if_cancelled(request.cancel_token, "before the clip was trimmed or looped")
            source = str(resolved_outputs["video_path"])
            finished = finish_video_file(
                video_path=source,
                output_path=output_dir / f"{Path(source).stem}_finished.mp4",
                fps=fps or interpolation_source_fps(spec, stage_config),
                request=finishing,
                cancel_token=request.cancel_token,
            )
            resolved_outputs = _supersede_clip(resolved_outputs, finished.video_path)
            records["finishing"] = finished.to_dict()
        if finishing is not None:
            records["native_video_path"] = native
        return resolved_outputs, records

    def _upscale_frames(
        self,
        pipeline: Any,
        client: ComfyApiClient,
        request: VideoExecutionRequest,
        upscale: Mapping[str, Any],
        frames: Sequence[str],
        fps: int,
        work_dir: Path,
    ) -> tuple[list[str], dict[str, Any]]:
        """The upscale pass on the same ComfyUI: lossless frames in, upscaled frames out (VID-FINISH).

        SeedVR2 unless the job froze RelayVSR (VIDEO-13A)."""

        relayvsr = upscale.get("pass_id") == RELAYVSR_PASS.pass_id
        if relayvsr:
            upscale = require_frozen_pass(RELAYVSR_PASS, upscale)
        else:
            upscale = require_frozen_upscale(upscale)
        label = RELAYVSR_PASS.title if relayvsr else "SeedVR2 upscale"
        token = request.cancel_token
        _raise_if_cancelled(token, "before the upscale")
        # The video workflow's models are still loaded, and Comfy counts almost none of them as PyTorch's
        # (VID-WARM-373), so they are unloaded first; the readiness warning then judges other programs' memory only.
        unloaded = self._unload_owned_models(client)
        deadline = time.monotonic() + (UPSCALE_UNLOAD_WAIT_SECONDS if unloaded else 0.0)
        while True:
            readiness = self._readiness.evaluate(
                upscale_readiness_spec(), system_stats=client.get_system_stats()
            )
            # Waiting for ComfyUI to free its models helps the upscale fit; below the threshold it then runs anyway.
            fits = readiness.ready and not readiness.vram_advisories
            if fits or time.monotonic() >= deadline:
                break
            _raise_if_cancelled(token, "while ComfyUI was unloading models")
            time.sleep(UPSCALE_UNLOAD_POLL_SECONDS)
        logger.info("%s resource readiness: %s", label, readiness.to_dict())
        if not readiness.ready:
            raise RuntimeError(f"The {label} is not resource-ready: {readiness.message}")
        # The size estimate is SeedVR2's alone.
        size_warning = None if relayvsr else _upscale_size_warning(request.stage_config or {})
        warnings = tuple(
            f"{label}: {text}" for text in (*readiness.memory_warnings, size_warning) if text
        )
        for text in warnings:
            logger.warning(text)
        self._emit_memory_warning(pipeline, request, warnings)

        def graph(video_name: str, _guide_name: str | None) -> dict[str, Any]:
            build = build_relayvsr_prompt if relayvsr else build_upscale_prompt
            return build(
                video_name,
                seed=int(upscale["seed"]),
                filename_prefix=f"stablenew/upscale_{request.job_id or 'clip'}",
            )

        try:
            upscaled, prompt_id = self._run_frame_pass(
                pipeline,
                client,
                request,
                what="upscale",
                frames=frames,
                fps=fps,
                work_dir=work_dir,
                build_graph=graph,
            )
        except Exception as exc:
            _add_memory_warning(exc, warnings, token)
            raise
        return upscaled, {
            **dict(upscale),
            "prompt_id": prompt_id,
            "frame_count": len(upscaled),
            "unloaded_models_first": unloaded,
            "resource_readiness": readiness.to_dict(),
            "memory_warnings": list(warnings),
        }

    def _deflicker_frames(
        self,
        pipeline: Any,
        client: ComfyApiClient,
        request: VideoExecutionRequest,
        block: Mapping[str, Any],
        frames: Sequence[str],
        fps: int,
        work_dir: Path,
        *,
        guide_frames: Sequence[str] | None,
    ) -> tuple[list[str], dict[str, Any]]:
        """VIDEO-13A: the Deflicker pass; as many frames out as in."""

        _raise_if_cancelled(request.cancel_token, "before the deflicker")
        self._unload_owned_models(client)
        deflickered, prompt_id = self._run_frame_pass(
            pipeline,
            client,
            request,
            what="deflicker",
            frames=frames,
            fps=fps,
            work_dir=work_dir / "deflicker",
            guide_frames=guide_frames,
            build_graph=lambda video_name, guide_name: build_deflicker_prompt(
                video_name,
                guide_name=guide_name,
                filename_prefix=f"stablenew/deflicker_{request.job_id or 'clip'}",
            ),
        )
        return deflickered, {
            **dict(block),
            "prompt_id": prompt_id,
            "frame_count": len(deflickered),
            "guided_by_source_frames": guide_frames is not None,
        }

    def _film_frames(
        self,
        pipeline: Any,
        client: ComfyApiClient,
        request: VideoExecutionRequest,
        smoothing: VideoInterpolationRequest,
        frames: Sequence[str],
        fps: int,
        work_dir: Path,
        output_path: Path,
    ) -> VideoInterpolationResult:
        """VIDEO-13A: FILM on ComfyUI in place of RIFE, with RIFE's frame count and rate."""

        _raise_if_cancelled(request.cancel_token, "before the interpolation")
        multiplier = int(smoothing.multiplier or 0)
        if multiplier < 2:
            raise ValueError("The job has no frozen interpolation multiplier.")
        self._unload_owned_models(client)
        smoothed, _prompt_id = self._run_frame_pass(
            pipeline,
            client,
            request,
            what="FILM interpolation",
            frames=frames,
            fps=fps,
            work_dir=work_dir / "film",
            expected=(len(frames) - 1) * multiplier + 1,
            build_graph=lambda video_name, _guide_name: build_film_prompt(
                video_name,
                multiplier=multiplier,
                filename_prefix=f"stablenew/film_{request.job_id or 'clip'}",
            ),
        )
        # FILM stops at the last source frame; holding it gives the clip the length trim and loop were checked against.
        smoothed = [*smoothed, *[smoothed[-1]] * (multiplier - 1)]
        clip = export_image_sequence_video(
            image_paths=[Path(path) for path in smoothed],
            output_path=output_path,
            fps=fps * multiplier,
            cancel_token=request.cancel_token,
            require_all_frames=True,
        )
        return VideoInterpolationResult(
            source_video_path=str(Path(frames[0]).parent),
            video_path=str(clip),
            input_frame_count=len(frames),
            output_frame_count=len(smoothed),
            input_fps=fps,
            output_fps=fps * multiplier,
            multiplier=multiplier,
            model=FILM_PASS.files[0].name,
        )

    def _run_frame_pass(
        self,
        pipeline: Any,
        client: ComfyApiClient,
        request: VideoExecutionRequest,
        *,
        what: str,
        frames: Sequence[str],
        fps: int,
        work_dir: Path,
        build_graph: Callable[[str, str | None], dict[str, Any]],
        guide_frames: Sequence[str] | None = None,
        expected: int | None = None,
    ) -> tuple[list[str], str]:
        """One finishing graph on the owned ComfyUI: a lossless clip in, its frames out, and the prompt id."""

        token = request.cancel_token
        tag = work_dir.name if what != "upscale" else "upscale"
        unique = request.job_id or uuid.uuid4().hex

        def upload(source_frames: Sequence[str], folder: Path, name: str) -> str:
            source = encode_lossless_input(
                source_frames, folder, fps=fps, name=name, cancel_token=token
            )
            return str(self._upload_image_for_load_image(client, str(source.resolve()), {}))

        uploaded = upload(frames, work_dir, f"stablenew_{tag}_{unique}")
        guide = (
            None
            if guide_frames is None
            else upload(guide_frames, work_dir / "guide", f"stablenew_{tag}_guide_{unique}")
        )
        graph = build_graph(uploaded, guide)
        client_id = str(request.job_id or f"stablenew-{uuid.uuid4().hex}")
        report = self._liveness_reporter(pipeline, request)
        with progress_socket(client, client_id, report) as stream:
            _raise_if_cancelled(token, f"before the {what} was queued")
            # Not retried, like the workflow's own prompt: an unknown dispatch may already be running.
            response = client.queue_prompt({"prompt": graph, "client_id": client_id})
            prompt_id = str(response.get("prompt_id") or "").strip()
            if not prompt_id:
                raise RuntimeError(f"Comfy queue response for the {what} did not include prompt_id")
            history = self._wait_for_history_entry(
                client,
                prompt_id=prompt_id,
                report_liveness=report,
                progress=prompt_progress(stream, prompt_id, graph),
                timeout=max(self._history_timeout, UPSCALE_HISTORY_TIMEOUT_SECONDS),
                cancel_token=token,
            )
        output_dir = work_dir / "output"
        history = self._localize_comfy_outputs(client, history, output_dir, cancel_token=token)
        outputs = self._resolve_output_paths(
            history_entry=history, compiled_outputs={"output_dir": str(output_dir)}
        )
        made = [str(path) for path in natural_frame_order(outputs["frame_paths"])]
        wanted = len(frames) if expected is None else expected
        if len(made) != wanted:
            raise RuntimeError(
                f"The {what} returned {len(made)} frames for {wanted}; the clip was not replaced."
            )
        return made, prompt_id

    def _unload_owned_models(self, client: ComfyApiClient) -> bool:
        """Ask the ComfyUI StableNew owns to unload its models; never one it does not own.  Best effort."""

        if self._owned_running_pid() is None:
            return False
        try:
            client.free_memory()
        except Exception as exc:  # noqa: BLE001 - the VRAM check that follows judges what is actually free
            logger.warning("Could not ask ComfyUI to unload its models: %s", exc)
            return False
        return True

    def _hold_owned_runtime(self, spec: Any, key: tuple[str, str]) -> dict[str, Any] | None:
        """Arm the warm hold for the owned process that just served ``spec``; ``None`` means release as usual."""

        seconds = _keep_warm_seconds(spec)
        if seconds <= 0:
            return None
        pid = self._owned_running_pid()
        if pid is None:
            return None  # nothing StableNew owns is running: there is nothing to keep warm

        def release_if_same_process() -> dict[str, Any]:
            if self._owned_running_pid() != pid:
                return {
                    "policy": "keep_warm_between_jobs",
                    "pid": pid,
                    "released": False,
                    "reason": "the held process is no longer the one StableNew owns",
                }
            return self._release_owned_runtime()

        held = self._warm_hold.hold(
            runtime=RUNTIME_COMFY, key=key, pid=pid, seconds=seconds, release=release_if_same_process
        )
        if not held.get("held"):
            logger.info("Warm hold not armed (%s); releasing as usual", held.get("reason"))
            return None
        return {
            "policy": "keep_warm_between_jobs",
            "ownership": "owned",
            "pid": pid,
            "released": False,
            "held": True,
            "idle_release_seconds": seconds,
        }

    def _execute_on_runtime(
        self,
        pipeline: Any,
        request: VideoExecutionRequest,
        spec: Any,
        stage_config: dict[str, Any],
        workflow_id: str,
        *,
        warm_claim: WarmHoldClaim | None = None,
        memory_notes: list[str] | None = None,
    ) -> VideoExecutionResult | None:
        # Release conflicting StableNew-owned runtime residency (owned A1111, cached SVD state)
        # before Comfy starts/serves; never touches an external runtime.  See PR-RUNTIME-100.
        token = request.cancel_token
        _raise_if_cancelled(token, "before the runtime transition")
        self._emit_phase(pipeline, request, "starting runtime")
        transition = self._transition.prepare_for(RUNTIME_COMFY)
        _raise_if_cancelled(token, "during the runtime transition")
        if not transition.ready:
            raise RuntimeTransitionError(transition)

        attention_profile = launch_attention(spec)
        runtime_base_url = self._ensure_runtime_ready(
            _required_launch_flags(spec),
            attention_profile=attention_profile,
            cancel_token=token,
        )
        _raise_if_cancelled(token, "during runtime startup")
        attention_manager = None
        if attention_profile is not None:
            attention_manager = self._resolve_process_manager()
            if attention_manager is None:
                raise ComfyStartupError("A Comfy Kitchen attention profile requires a StableNew-owned ComfyUI.")
            runtime_base_url = attention_manager.verified_a14b_endpoint(runtime_base_url)
            client = self._client or ComfyApiClient(base_url=runtime_base_url, direct=True)
        else:
            client = self._client or ComfyApiClient(base_url=runtime_base_url)

        self._emit_phase(pipeline, request, "probing")
        object_info = client.get_object_info()
        _raise_if_cancelled(token, "during the dependency request")
        probe = self._dependency_probe or ComfyDependencyProbe(client)
        if any(d.dependency_kind == OWNED_NODE_KIND for d in getattr(spec, "dependency_specs", ())):
            owner = self._resolve_process_manager()
            dependency_result = probe.probe_workflow(
                spec,
                object_info=object_info,
                launched_owned_nodes=owner.launched_owned_nodes if owner is not None else {},
            )
        else:
            dependency_result = probe.probe_workflow(spec, object_info=object_info)
        if not dependency_result.ready:
            raise RuntimeError(missing_dependency_message(spec, dependency_result))
        unlisted = unlisted_helper_files(stage_config.get(HELPER_LORAS_KEY), object_info)
        if unlisted:
            raise RuntimeError(
                f"ComfyUI does not offer the helper LoRA file(s): {', '.join(unlisted)}. "
                "Restart ComfyUI after adding them."
            )
        frozen_upscale_block = (stage_config.get(FINISHING_KEY) or {}).get("upscale")
        if (
            frozen_upscale_block is not None
            and frozen_upscale_block.get("pass_id") != RELAYVSR_PASS.pass_id
        ):
            node_issues = upscale_node_issues(object_info)
            if node_issues:
                raise RuntimeError(upscale_refusal(node_issues))
        finishing_refusal = requested_node_refusal(stage_config, object_info)
        if finishing_refusal:
            raise RuntimeError(finishing_refusal)

        # Bounded, observe-only resource readiness (workflows that declare a policy): a failing
        # check fails the job before anything is queued; nothing is stopped or restarted.
        readiness = None
        memory_warnings: tuple[str, ...] = ()  # warn, don't block: what this job runs anyway with
        actual_runtime: dict[str, str] = {}
        version_warning: str | None = None
        attention_evidence: dict[str, Any] | None = None
        if self._readiness.policy_for(spec) is not None:
            _raise_if_cancelled(token, "before resource readiness")
            system_stats = client.get_system_stats()
            _raise_if_cancelled(token, "during the resource request")
            if attention_profile is not None and attention_manager is not None:
                attention_evidence = attention_manager.verify_a14b_attention(
                    attention_profile, system_stats
                )
            actual_runtime = _actual_runtime_identity(system_stats)
            version_warning = runtime_version_warning(spec, actual_runtime.get("comfyui_version"))
            if version_warning:
                logger.warning(version_warning)
            warm_pid = self._sequence_warm_pid
            sequence_warm = bool(
                request.hold_runtime
                and warm_pid is not None
                and self._owned_running_pid() == warm_pid
            )
            # Check that the claimed warm process is still the owned process after startup and handoff.
            held_warm = bool(
                warm_claim is not None
                and warm_claim.warm
                and warm_claim.pid is not None
                and self._owned_running_pid() == warm_claim.pid
            )
            # The model the owned process already holds is not another program's memory (it counts almost none
            # of it as PyTorch's), so a verified same-model reuse skips the GPU check: a claimed hold or a sequence's own.
            readiness = self._readiness.evaluate(
                spec,
                system_stats=system_stats,
                warm_sequence=sequence_warm or held_warm,
                owned_warm_reuse=held_warm
                or (
                    sequence_warm
                    and self._holds_same_models(
                        spec, self._sequence_warm_key
                    )
                ),
            )
            # Record the measurements and memory warnings even if allocation or dispatch later fails.
            logger.info(
                "Workflow '%s' resource readiness: %s", spec.workflow_id, readiness.to_dict()
            )
            if not readiness.ready:  # no CUDA device or unreadable driver figures: not a number
                raise RuntimeError(
                    f"Workflow '{spec.workflow_id}' is not resource-ready: {readiness.message}"
                )
            # Warn, don't block (owner, 2026-11-28): low GPU memory or RAM is reported and the job runs.
            memory_warnings = readiness.memory_warnings
            for text in memory_warnings:
                logger.warning("Workflow '%s': %s", spec.workflow_id, text)
            if memory_notes is not None:
                memory_notes.extend(memory_warnings)  # execute() adds them to a later failure
            self._emit_memory_warning(pipeline, request, memory_warnings)

        _raise_if_cancelled(token, "after resource readiness")
        conditioning = self._resolve_conditioning_inputs(
            spec=spec,
            request=request,
            object_info=object_info,
        )

        _raise_if_cancelled(token, "after preparing conditioning")
        compiled = self._compiler.compile(spec, request)
        _raise_if_cancelled(token, "after compiling the workflow")
        queue_payload = self._build_queue_payload(
            compiled,
            request,
            client=client,
            object_info=object_info,
        )
        report = self._liveness_reporter(pipeline, request)
        # Opened before the prompt is queued so that no event is missed; display only (PR-VID-UX-315).
        with progress_socket(client, queue_payload.get("client_id"), report) as stream:
            # A job cancelled while it was still preparing must not dispatch anything.
            _raise_if_cancelled(request.cancel_token, "before the workflow was queued")
            if attention_manager is not None:
                if attention_evidence is None or self._owned_running_pid() != attention_evidence["pid"]:
                    raise ComfyStartupError("The verified attention-profile ComfyUI process changed before dispatch.")
                attention_manager.verified_a14b_endpoint(runtime_base_url)
            # Not retried: a DispatchOutcomeUnknown here means Comfy may already be running this prompt.
            try:
                queue_response = client.queue_prompt(queue_payload)
            except DispatchOutcomeUnknown:
                if _is_cancelled(token):
                    logger.warning("Comfy dispatch outcome is unknown during cancellation; no prompt ID was acknowledged")
                raise
            prompt_id = str(queue_response.get("prompt_id") or "").strip()
            if not prompt_id:
                raise RuntimeError("Comfy queue response did not include prompt_id")

            history_entry = self._wait_for_history_entry(
                client,
                prompt_id=prompt_id,
                report_liveness=report,
                progress=prompt_progress(stream, prompt_id, queue_payload.get("prompt") or {}),
                timeout=self._history_timeout_for(spec),
                cancel_token=request.cancel_token,
            )
        if str(spec.backend_defaults.get("output_transport") or "") == "comfy_view":
            history_entry = self._localize_comfy_outputs(
                client, history_entry, Path(request.output_dir), cancel_token=token,
                video_stem=_output_stem(request),
            )
        _raise_if_cancelled(token, "before finalizing workflow outputs")
        resolved_outputs = self._resolve_output_paths(
            history_entry=history_entry,
            compiled_outputs=compiled.compiled_outputs,
        )
        primary_path = resolved_outputs["primary_path"]
        output_paths = resolved_outputs["output_paths"]
        if not primary_path or not output_paths:
            raise RuntimeError(
                f"Workflow '{workflow_id}' completed without discoverable output artifacts"
            )

        frames_out_record: FramesOutRecord | None = None
        frames_fps = frames_output_fps(spec)
        if frames_fps is not None:
            # Comfy saved PNG frames; StableNew encodes the clip (PR-VID-WAN-324).
            _raise_if_cancelled(request.cancel_token, "before the frames were encoded")
            playback_frames = [
                str(path) for path in natural_frame_order(resolved_outputs["frame_paths"])
            ]
            frames_out_record = encode_frames_out(
                frame_paths=playback_frames,
                output_dir=request.output_dir,
                stem=_output_stem(request) or f"{spec.workflow_id}_{request.job_id or 'clip'}",
                fps=frames_fps,
                expected_frame_count=_expected_frame_count(stage_config),
                cancel_token=request.cancel_token,
            )
            resolved_outputs = {
                **resolved_outputs,
                "frame_paths": playback_frames,
                "thumbnail_path": playback_frames[0],
                "primary_path": frames_out_record.video_path,
                "output_paths": [frames_out_record.video_path],
                "video_path": frames_out_record.video_path,
                "video_paths": [frames_out_record.video_path],
            }
            primary_path = resolved_outputs["primary_path"]
            output_paths = resolved_outputs["output_paths"]

        resolved_outputs, finishing_records = self._finish_clip(
            pipeline,
            client,
            request,
            spec,
            stage_config,
            resolved_outputs,
            frames_out_record,
        )
        primary_path = resolved_outputs["primary_path"]
        output_paths = resolved_outputs["output_paths"]

        length_provenance = _length_provenance(spec, stage_config)
        runtime_policy = _mapping_dict(spec.backend_defaults.get("runtime_policy"))
        provenance_extra: dict[str, Any] = {
            **length_provenance,
            **_driving_video_provenance(stage_config),
            **_control_provenance(spec, request, stage_config),
        }
        provenance_extra.update(finishing_records)
        if stage_config.get(HELPER_LORAS_KEY):
            # Verified against the pins before dispatch; the compiled graph in the manifest shows the chain.
            provenance_extra[HELPER_LORAS_KEY] = deepcopy(stage_config[HELPER_LORAS_KEY])
        if frames_out_record is not None:
            provenance_extra["frames_out"] = frames_out_record.summary()
        if attention_evidence is not None:
            provenance_extra["comfy_attention"] = attention_evidence
        if runtime_policy:
            provenance_extra["runtime_policy"] = runtime_policy
        if actual_runtime:
            provenance_extra["actual_runtime"] = actual_runtime
        if version_warning:
            provenance_extra["runtime_version_warning"] = version_warning
        if memory_warnings:
            provenance_extra["memory_warnings"] = list(memory_warnings)
        # The operator's licence confirmation travels from the job's provenance into each clip's manifest.
        attestation = recorded_attestation(request.context_metadata.get("provenance"))
        if attestation:
            provenance_extra[ATTESTATION_KEY] = attestation
        manifest_path = self._write_manifest(
            request=request,
            prompt_id=prompt_id,
            spec=spec,
            compiled=compiled.to_dict(),
            dependency_probe=dependency_result.to_dict(),
            queue_response=queue_response,
            history_entry=history_entry,
            resolved_outputs=resolved_outputs,
            conditioning=conditioning,
            provenance_extra=provenance_extra,
            manifest_extra=(
                {"frames_out": frames_out_record.to_dict()}
                if frames_out_record is not None
                else None
            ),
        )
        metadata_payload = {
            "stage": request.stage_name,
            "backend_id": self.backend_id,
            "job_id": request.job_id,
            "run_id": Path(request.output_dir).name,
            "title": request.image_name
            or Path(str(resolved_outputs["primary_path"] or "video")).stem,
            "prompt": request.prompt,
            "negative_prompt": request.negative_prompt,
            "source_image_path": str(request.input_image_path)
            if request.input_image_path
            else None,
            "end_anchor_path": str(request.end_anchor_path) if request.end_anchor_path else None,
            "mid_anchor_paths": [str(path) for path in request.mid_anchor_paths or []],
            "motion_profile": request.motion_profile,
            "workflow_id": spec.workflow_id,
            "workflow_version": spec.workflow_version,
            "conditioning": dict(conditioning),
            "manifest_path": str(manifest_path),
            "output_paths": list(resolved_outputs["output_paths"]),
            "video_paths": list(resolved_outputs["video_paths"]),
            "gif_paths": list(resolved_outputs["gif_paths"]),
            "frame_path_count": len(resolved_outputs["frame_paths"]),
            "thumbnail_path": resolved_outputs["thumbnail_path"],
            "compiled_inputs": dict(compiled.compiled_inputs),
            "config": {
                "stage_config": stage_config,
                "compiled_inputs": dict(compiled.compiled_inputs),
                "compiled_outputs": dict(compiled.compiled_outputs),
                "compiler_metadata": dict(compiled.compiler_metadata),
            },
            "artifact": artifact_manifest_payload(
                stage=request.stage_name,
                image_or_output_path=primary_path,
                manifest_path=manifest_path,
                output_paths=output_paths,
                thumbnail_path=resolved_outputs["thumbnail_path"],
                input_image_path=request.input_image_path,
                artifact_type="video",
                retained_paths=resolved_outputs.get("retained_paths"),
            ),
        }
        source_preparation = _mapping_dict(stage_config.get("source_preparation"))
        if source_preparation:
            metadata_payload["source_preparation"] = source_preparation
        metadata_payload.update(provenance_extra)
        for candidate_path in [
            *resolved_outputs["video_paths"],
            *resolved_outputs["gif_paths"],
        ]:
            write_video_container_metadata(
                candidate_path,
                _with_output_role(
                    metadata_payload, candidate_path, resolved_outputs.get("retained_paths")
                ),
            )
        raw_result = {
            "path": primary_path,
            "output_path": primary_path,
            "output_paths": list(output_paths),
            "video_path": resolved_outputs["video_path"],
            "video_paths": list(resolved_outputs["video_paths"]),
            "gif_path": resolved_outputs["gif_path"],
            "gif_paths": list(resolved_outputs["gif_paths"]),
            "frame_paths": list(resolved_outputs["frame_paths"]),
            "frame_path_count": len(resolved_outputs["frame_paths"]),
            "thumbnail_path": resolved_outputs["thumbnail_path"],
            "manifest_path": str(manifest_path),
            "manifest_paths": [str(manifest_path)],
            "count": len(output_paths),
            "source_image_path": str(request.input_image_path)
            if request.input_image_path
            else None,
            "workflow_id": spec.workflow_id,
            "workflow_version": spec.workflow_version,
            "prompt_id": prompt_id,
            "dependency_probe": dependency_result.to_dict(),
            "compiled_workflow": compiled.to_dict(),
            "conditioning": dict(conditioning),
            "artifact": artifact_manifest_payload(
                stage=request.stage_name,
                image_or_output_path=primary_path,
                manifest_path=manifest_path,
                output_paths=output_paths,
                thumbnail_path=resolved_outputs["thumbnail_path"],
                input_image_path=request.input_image_path,
                artifact_type="video",
                retained_paths=resolved_outputs.get("retained_paths"),
            ),
            "handoff_bundle": build_video_artifact_bundle(
                stage=request.stage_name,
                backend_id=self.backend_id,
                primary_path=primary_path,
                output_paths=list(output_paths),
                video_paths=list(resolved_outputs["video_paths"]),
                gif_paths=list(resolved_outputs["gif_paths"]),
                frame_paths=list(resolved_outputs["frame_paths"]),
                manifest_path=str(manifest_path),
                manifest_paths=[str(manifest_path)],
                thumbnail_path=resolved_outputs["thumbnail_path"],
                source_image_path=str(request.input_image_path)
                if request.input_image_path
                else None,
            ),
        }
        if source_preparation:
            raw_result["source_preparation"] = source_preparation
        raw_result.update(provenance_extra)
        return VideoExecutionResult.from_stage_result(
            backend_id=self.backend_id,
            stage_name=request.stage_name,
            result=raw_result,
            backend_metadata={
                "backend_id": self.backend_id,
                "workflow_id": spec.workflow_id,
                "workflow_version": spec.workflow_version,
                "prompt_id": prompt_id,
                "compiled_inputs": dict(compiled.compiled_inputs),
                "compiled_outputs": dict(compiled.compiled_outputs),
                "conditioning": dict(conditioning),
                **provenance_extra,
            },
            diagnostic_payload={
                "queue_response": dict(queue_response),
                "dependency_probe": dependency_result.to_dict(),
                "resource_readiness": readiness.to_dict() if readiness is not None else None,
                "history_summary": {
                    "has_outputs": bool(history_entry.get("outputs")),
                    "prompt_id": prompt_id,
                },
            },
            replay_manifest_fragment={
                "backend_id": self.backend_id,
                "stage_name": request.stage_name,
                "workflow_id": spec.workflow_id,
                "workflow_version": spec.workflow_version,
                "prompt_id": prompt_id,
                "manifest_path": str(manifest_path),
                "dependency_snapshot": dict(compiled.dependency_snapshot),
                "compiled_inputs": dict(compiled.compiled_inputs),
                "conditioning": dict(conditioning),
                **length_provenance,
            },
        )

    def _resolve_conditioning_inputs(
        self,
        *,
        spec: Any,
        request: VideoExecutionRequest,
        object_info: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        stage_config = _mapping_dict(request.stage_config)
        camera_intent = _mapping_dict(stage_config.get("camera_intent"))
        controlnet = _mapping_dict(stage_config.get("controlnet"))
        depth_input = _mapping_dict(stage_config.get("depth_input"))

        requires_depth_map = any(
            binding.source_field == "stage_config.depth_input.resolved_path"
            for binding in spec.input_bindings
        )
        if not requires_depth_map:
            return {
                "camera_intent": camera_intent,
                "controlnet": controlnet,
                "depth_input": depth_input,
            }

        selected_controlnet_model = str(controlnet.get("model") or "depth").strip() or "depth"
        controlnet.setdefault("model", selected_controlnet_model)
        self._ensure_controlnet_model_available(
            spec=spec,
            controlnet_model=selected_controlnet_model,
            object_info=object_info,
        )
        depth_resolution = self._depth_map_resolver.resolve(
            source_image_path=request.input_image_path,
            depth_input=depth_input,
            output_dir=request.output_dir,
        )
        depth_input.update(depth_resolution.to_stage_config())
        stage_config["camera_intent"] = camera_intent
        stage_config["controlnet"] = controlnet
        stage_config["depth_input"] = depth_input
        request.stage_config = stage_config
        return {
            "camera_intent": camera_intent,
            "controlnet": controlnet,
            "depth_input": depth_input,
        }

    def _ensure_controlnet_model_available(
        self,
        *,
        spec: Any,
        controlnet_model: str,
        object_info: Mapping[str, Any] | None = None,
    ) -> None:
        payload = dict(object_info or {})
        if not payload or not _has_model_inventory(payload):
            return
        locator = str(controlnet_model or "").strip() or "depth"
        if _contains_locator(payload, locator):
            return
        raise RuntimeError(
            f"Workflow '{spec.workflow_id}' missing required Comfy ControlNet model/checkpoint '{locator}'. "
            "Install the required ControlNet model, refresh ComfyUI model inventory, and restart ComfyUI before running the conditioned video_workflow stage."
        )

    def release_for_sequence(self, workflows: Sequence[tuple[str, str]]) -> dict[str, Any]:
        """The one sequence-end release: stop the StableNew-owned runtime if any segment's workflow declares
        ``release_owned_runtime_after_job``, exactly as a single clip would have after each job.

        Goes through the existing ownership interface only (``_release_owned_runtime``): a runtime StableNew
        did not launch and still own is never stopped, and a workflow with no such policy leaves it running."""

        self._sequence_warm_pid = None  # the sequence is over: nothing is warm any more
        self._sequence_warm_key = None
        for workflow_id, version in dict.fromkeys(workflows):
            try:
                spec = self._workflow_registry.get(workflow_id, version, allow_experimental=True)
            except KeyError:
                continue
            if _release_owned_runtime_after_job(spec):
                return self._release_owned_runtime()
        return {"policy": "none_declared", "released": False}

    def _release_sequence_runtime_for_launch(self, spec: Any) -> dict[str, Any] | None:
        """Release the process this sequence holds when the next segment needs a launch it cannot serve.

        Only the very owned process that served this sequence's previous segment is released, through the one release
        authority (``_release_owned_runtime``); ``_ensure_runtime_ready`` then relaunches through the same manager with
        this segment's flags.  A segment the held process can serve keeps the warm reuse.  ``None``: nothing released."""

        warm_pid = self._sequence_warm_pid
        if warm_pid is None or self._owned_running_pid() != warm_pid:
            return None
        manager = self._resolve_process_manager()
        serves = getattr(manager, "serves_launch", None)
        if not callable(serves):
            return None
        profile = launch_attention(spec)
        if serves(required_flags=_required_launch_flags(spec), attention_profile=profile):
            return None
        held_profile = getattr(manager, "launch_attention_profile", None)
        held_key = self._sequence_warm_key
        release = self._release_owned_runtime()
        self._sequence_warm_pid = None
        self._sequence_warm_key = None
        record = {
            "reason": "launch_requirements_changed",
            "from_workflow": list(held_key) if held_key else None,
            "from_profile": held_profile,
            "to_profile": profile,
            "pid": warm_pid,
            "released": bool(release.get("released")),
            "release": dict(release),
        }
        logger.info("Workflow '%s' sequence runtime switch: %s", spec.workflow_id, record)
        return record

    def _holds_same_models(self, spec: Any, held_key: tuple[str, str] | None) -> bool:
        """Whether the process the sequence holds already has this segment's models resident.

        The same workflow id and version always does.  ANIM-LONG: a ``sequence_only`` continuation segment (a
        whole-driver clip's part after its first) also counts after another workflow of the same family when it loads
        the same model files and launches with the same attention profile, because the models are resident whichever
        graph runs next.  Any other workflow change is not a verified reuse, so its VRAM check still runs."""

        key = (str(spec.workflow_id), str(spec.workflow_version))
        if held_key is None:
            return False
        if tuple(held_key) == key:
            return True
        if spec.backend_defaults.get("sequence_only") is not True:
            return False  # only a whole-driver continuation segment may reuse another workflow's warm process
        try:
            held = self._workflow_registry.get(held_key[0], held_key[1], allow_experimental=True)
        except KeyError:
            return False

        def models(candidate: Any) -> frozenset[str]:
            return frozenset(
                dependency.locator
                for dependency in candidate.dependency_specs
                if dependency.dependency_kind == "model_file"
            )

        return (
            bool(models(spec))
            and models(spec) == models(held)
            and spec.backend_defaults.get("workflow_family")
            == held.backend_defaults.get("workflow_family")
            and launch_attention(spec) == launch_attention(held)
        )

    def _owned_running_pid(self) -> int | None:
        """The pid of the Comfy process StableNew launched and still owns, or ``None`` (external, stopped, unknown)."""

        manager = self._resolve_process_manager()
        try:
            if manager is not None and manager.owns_process and manager.is_running() and manager.pid:
                return int(manager.pid)
        except Exception:  # noqa: BLE001 - an unreadable manager means "not provably warm"
            return None
        return None

    def _resolve_process_manager(self) -> ComfyProcessManager | None:
        if self._process_manager is not None:
            return self._process_manager
        if self._managed_process_manager is None:
            # Keep the owner across release/relaunch cycles so the same manager keeps
            # serving transitions, shutdown and the next job's launch.
            self._managed_process_manager = get_global_comfy_process_manager()
        return self._managed_process_manager

    def _verify_required_launch_flags(self, spec: Any) -> None:
        """Refuse a known incompatible launch before runtime handoff or release."""

        manager = self._resolve_process_manager()
        config = getattr(manager, "config", None) if manager is not None else build_default_comfy_process_config()
        command = getattr(config, "command", ()) or ()
        required = workflow_launch_requirements(command, _required_launch_flags(spec))
        if not required and not getattr(config, "autostart_enabled", False):
            return
        running = getattr(manager, "running_command", ()) or ()
        profile = launch_attention(spec)
        if running:
            if profile is not None:
                try:
                    verify_a14b_launch_args(running, profile)
                except ValueError as exc:
                    raise ComfyStartupError(f"Workflow '{spec.workflow_id}': {exc}") from exc
            verified = getattr(manager, "verified_launch_flags", ()) or ()
            missing = missing_required_flags(verified, required)
            if missing:
                raise ComfyStartupError(
                    f"The running StableNew-owned ComfyUI lacks verified launch flags {' '.join(missing)}. "
                    "Wait for the current runtime to be released, then retry."
                )
            return
        if required and isinstance(config, ComfyProcessConfig) and not config.autostart_enabled:
            raise ComfyStartupError("This workflow requires a StableNew-owned ComfyUI, but automatic start is off.")
        try:
            plan_comfy_launch(
                command,
                getattr(config, "working_dir", None),
                required,
                attention_profile=profile,
            )
        except ValueError as exc:
            raise ComfyStartupError(f"Workflow '{spec.workflow_id}': {exc}") from exc

    def _release_owned_runtime(self) -> dict[str, Any]:
        """Stop the managed Comfy only when StableNew owns its process; report what happened.

        ``ComfyProcessManager.stop()`` is the only release authority.  A manager that does not own
        its process (an external or adopted-by-nobody runtime) is not even asked to stop.  Never
        raises: a release problem is reported, not allowed to mask the job's own outcome.
        """

        if get_thread_registry().is_shutdown_requested():
            return {"policy": "release_owned_runtime_after_job", "released": False, "deferred": "app_shutdown"}
        manager = self._resolve_process_manager()
        if manager is None:
            return {"policy": "release_owned_runtime_after_job", "ownership": "none", "released": False}
        try:
            owned = bool(manager.owns_process)
            pid = manager.pid
        except Exception as exc:  # noqa: BLE001 - an unreadable owner is never stopped
            return {
                "policy": "release_owned_runtime_after_job",
                "ownership": "unknown",
                "released": False,
                "error": f"{type(exc).__name__}: {exc}"[:300],
            }
        if not owned:
            return {
                "policy": "release_owned_runtime_after_job",
                "ownership": "not_owned",
                "released": False,
            }
        try:
            manager.stop()
            released = not bool(manager.is_running())
        except Exception as exc:  # noqa: BLE001 - report; never escalate to other processes
            return {
                "policy": "release_owned_runtime_after_job",
                "ownership": "owned",
                "pid": pid,
                "released": False,
                "error": f"{type(exc).__name__}: {exc}"[:300],
            }
        return {
            "policy": "release_owned_runtime_after_job",
            "ownership": "owned",
            "pid": pid,
            "released": released,
        }

    def _ensure_runtime_ready(
        self,
        required_flags: Sequence[str] = (),
        *,
        attention_profile: str | None = None,
        cancel_token: Any = None,
    ) -> str:
        options = {"cancel_token": cancel_token} if cancel_token is not None else {}
        manager = self._resolve_process_manager()
        if manager is None:
            if self._client is not None and not required_flags:
                wait_for_comfy_ready(self._base_url, timeout=15.0, poll_interval=0.5, **options)
                return self._base_url
            default_config = build_default_comfy_process_config()
            if default_config is not None:
                manager = ComfyProcessManager(default_config)
                self._managed_process_manager = manager
            elif required_flags:
                raise ComfyStartupError("A StableNew-managed ComfyUI launch command is required.")
            else:
                try:
                    wait_for_comfy_ready(self._base_url, timeout=15.0, poll_interval=0.5, **options)
                    return self._base_url
                except CancellationError:
                    raise
                except Exception as exc:
                    raise ComfyLaunchFailed(
                        _build_missing_runtime_message(self._base_url, exc)
                    ) from exc
        if manager is not None:
            config = getattr(manager, "config", None)
            base_url = str(getattr(config or getattr(manager, "_config", None), "base_url", "") or "").strip()
            if isinstance(config, ComfyProcessConfig) and not config.autostart_enabled and not manager.is_running():
                if required_flags:
                    raise ComfyStartupError("This workflow requires a StableNew-owned ComfyUI, but automatic start is off.")
                wait_for_comfy_ready(base_url or self._base_url, timeout=15.0, poll_interval=0.5, **options)
                return base_url or self._base_url
            launch_options: dict[str, Any] = dict(options) if isinstance(manager, ComfyProcessManager) else {}
            if required_flags:
                launch_options["required_flags"] = required_flags
            if attention_profile is not None:
                launch_options["attention_profile"] = attention_profile
            ready = manager.ensure_running(**launch_options)
            if not ready:
                raise ComfyLaunchFailed("Managed ComfyUI process failed to become healthy")
            return base_url or self._base_url
        wait_for_comfy_ready(self._base_url, timeout=15.0, poll_interval=0.5, **options)
        return self._base_url

    def _build_queue_payload(
        self,
        compiled: Any,
        request: VideoExecutionRequest,
        *,
        client: ComfyApiClient,
        object_info: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        backend_payload = dict(compiled.backend_payload or {})
        prompt_payload = backend_payload.get("prompt")
        if not isinstance(prompt_payload, Mapping) or not prompt_payload:
            raise RuntimeError(
                f"Workflow '{compiled.workflow_id}' compiled without a queueable Comfy prompt payload"
            )
        stage_config = request.stage_config or {}
        spec = self._workflow_registry.get(compiled.workflow_id, compiled.workflow_version,
                                          allow_experimental=bool(request.experimental_opt_in))
        verify_exact_dispatch_inputs(spec, request)
        verify_aligned_dispatch(request.stage_config or {}, _aligned_subject_path(spec, request))
        _raise_if_cancelled(request.cancel_token, "after verifying workflow inputs")
        if stage_config.get("pose_video_path"):
            self._verify_driving_video_source(
                stage_config["pose_video_path"],
                str(stage_config.get("pose_video_sha256") or ""),
            )
        input_hashes: dict[str, str | None] | None = {
            str(request.input_image_path): (stage_config.get("reference_identity") or {}).get("prepared_sha256"),
            str(stage_config.get("pose_video_path")): stage_config.get("pose_video_sha256"),
        } if spec.backend_defaults.get("motion_source_policy") else None
        end_sha = str(stage_config.get("end_anchor_sha256") or "")
        if end_sha and request.end_anchor_path:
            # V1 end frame: a changed prepared end image is refused at upload, like the driving clip.
            input_hashes = {**(input_hashes or {}), str(request.end_anchor_path): end_sha}
        ref_pad = _sequence_ref_pad_hash(spec, stage_config)
        if ref_pad is not None:
            input_hashes = {**(input_hashes or {}), ref_pad[0]: ref_pad[1]}
        prompt_payload = self._normalize_prompt_payload_for_comfy(
            prompt_payload,
            client=client,
            object_info=object_info,
            cancel_token=request.cancel_token,
            input_hashes=input_hashes,
        )
        extra_data = {
            "workflow_id": compiled.workflow_id,
            "workflow_version": compiled.workflow_version,
            "backend_id": compiled.backend_id,
            "compiled_inputs": dict(compiled.compiled_inputs),
            "compiled_outputs": dict(compiled.compiled_outputs),
            "compiler_metadata": dict(compiled.compiler_metadata),
        }
        return {
            "prompt": dict(prompt_payload),
            "client_id": str(request.job_id or f"stablenew-{uuid.uuid4().hex}"),
            "extra_data": extra_data,
        }

    def _normalize_prompt_payload_for_comfy(
        self,
        prompt_payload: Mapping[str, Any],
        *,
        client: ComfyApiClient,
        object_info: Mapping[str, Any] | None = None,
        input_hashes: Mapping[str, str | None] | None = None,
        cancel_token: Any = None,
    ) -> dict[str, Any]:
        prompt = deepcopy(dict(prompt_payload))
        info = dict(object_info or {})
        uploaded_cache: dict[str, str] = {}

        for node_id, node_payload in prompt.items():
            _raise_if_cancelled(cancel_token, "during graph preparation")
            if not isinstance(node_payload, Mapping):
                continue
            class_type = str(node_payload.get("class_type") or "").strip()
            inputs = node_payload.get("inputs")
            if not class_type or not isinstance(inputs, Mapping):
                continue

            schema = info.get(class_type) or {}
            schema_input = schema.get("input") if isinstance(schema, Mapping) else {}
            required = schema_input.get("required") if isinstance(schema_input, Mapping) else {}
            optional = schema_input.get("optional") if isinstance(schema_input, Mapping) else {}
            hidden = schema_input.get("hidden") if isinstance(schema_input, Mapping) else {}
            input_specs: dict[str, Any] = {}
            if isinstance(required, Mapping):
                input_specs.update(required)
            if isinstance(optional, Mapping):
                input_specs.update(optional)
            if isinstance(hidden, Mapping):
                input_specs.update(hidden)

            normalized_inputs = dict(inputs)
            for input_name, raw_value in inputs.items():
                if self._is_comfy_link_value(raw_value):
                    continue
                if (class_type, input_name) in _UPLOADED_FILE_INPUTS:
                    normalized_inputs[input_name] = self._upload_image_for_load_image(
                        client,
                        raw_value,
                        uploaded_cache,
                        expected_sha256=(input_hashes or {}).get(str(raw_value)),
                    )
                    _raise_if_cancelled(cancel_token, "during a workflow input upload")
                    continue
                declared_type = self._extract_declared_input_type(input_specs.get(input_name))
                normalized_inputs[input_name] = self._coerce_comfy_input_value(
                    raw_value, declared_type
                )
            prompt[node_id] = {
                **dict(node_payload),
                "inputs": normalized_inputs,
            }

        return prompt

    @staticmethod
    def _verify_driving_video_source(raw_value: Any, expected_sha256: str) -> None:
        """Reject a queued driving clip changed since admission before uploading it."""

        path = Path(str(raw_value or "")).expanduser()
        if not expected_sha256 or not path.is_file():
            raise ValueError("Driving video or its admission hash is missing at dispatch")
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != expected_sha256:
            raise ValueError(f"Driving video changed since queue admission: {path}")

    @staticmethod
    def _is_comfy_link_value(value: Any) -> bool:
        return (
            isinstance(value, list)
            and len(value) == 2
            and isinstance(value[0], str)
            and isinstance(value[1], int)
        )

    @staticmethod
    def _extract_declared_input_type(spec: Any) -> str:
        if isinstance(spec, list) and spec:
            first = spec[0]
            if isinstance(first, str):
                return first
            if isinstance(first, list):
                return "ENUM"
        if isinstance(spec, str):
            return spec
        return ""

    @staticmethod
    def _coerce_comfy_input_value(value: Any, declared_type: str) -> Any:
        if declared_type == "STRING":
            if isinstance(value, str):
                return value
            if isinstance(value, (list, dict)):
                return json.dumps(value)
            return "" if value is None else str(value)
        return value

    @staticmethod
    def _upload_image_for_load_image(
        client: ComfyApiClient,
        raw_value: Any,
        uploaded_cache: dict[str, str],
        *, expected_sha256: str | None = None,
    ) -> Any:
        path_text = str(raw_value or "").strip()
        if not path_text:
            return raw_value
        path = Path(path_text).expanduser()
        if not path.is_absolute():
            return path_text
        cache_key = str(path.resolve()) if path.exists() else str(path)
        if cache_key in uploaded_cache:
            return uploaded_cache[cache_key]
        uploaded = (client.upload_image(path, expected_sha256=expected_sha256)
                    if expected_sha256 else client.upload_image(path))
        name = str(uploaded.get("name") or path.name).strip()
        subfolder = str(uploaded.get("subfolder") or "").strip().strip("/\\")
        relative_name = f"{subfolder}/{name}" if subfolder else name
        uploaded_cache[cache_key] = relative_name
        return relative_name

    @staticmethod
    def _emit_memory_warning(
        pipeline: Any, request: VideoExecutionRequest, warnings: Sequence[str]
    ) -> None:
        """Show a low-memory warning on the job's status line once, before dispatch (best effort)."""

        emit = getattr(pipeline, "_emit_status_update", None)
        job_id = str(getattr(request, "job_id", "") or "").strip()
        if not warnings or not callable(emit) or not job_id:
            return
        try:
            emit(
                {
                    "job_id": job_id,
                    "current_stage": request.stage_name,
                    "stage_detail": "Warning, running anyway: " + " ".join(warnings),
                }
            )
        except Exception:  # noqa: BLE001 - observability must never stop the job
            logger.debug("Could not show the low-memory warning on the status line", exc_info=True)

    @staticmethod
    def _emit_phase(pipeline: Any, request: VideoExecutionRequest, phase: str) -> None:
        """Name a preparation phase on the job's status line (best effort)."""

        emit = getattr(pipeline, "_emit_status_update", None)
        job_id = str(getattr(request, "job_id", "") or "").strip()
        if not callable(emit) or not job_id:
            return
        try:
            emit(
                {
                    "job_id": job_id,
                    "current_stage": request.stage_name,
                    "stage_detail": phase,
                    "current_step": 0,
                    "total_steps": 0,
                    "eta_seconds": None,
                }
            )
        except Exception:  # noqa: BLE001 - observability must never stop the job
            logger.debug("Could not show the '%s' phase", phase, exc_info=True)

    @staticmethod
    def _liveness_reporter(
        pipeline: Any, request: VideoExecutionRequest
    ) -> Callable[..., None] | None:
        """Bind execution liveness to the runner-owned job through the existing runtime-status path.

        Only the elapsed time of a prompt the Comfy server confirms is still running is reported, as
        a change in the job's ``stage_detail``.  No percentage is invented.  When the progress socket
        is open its phase, sampling step and ETA are reported with it (PR-VID-UX-315).
        """

        emit = getattr(pipeline, "_emit_status_update", None)
        job_id = str(getattr(request, "job_id", "") or "").strip()
        if not callable(emit) or not job_id:
            return None

        report_failure_logged = False

        def _report(elapsed_s: float, phase: ComfyPhase | None = None) -> None:
            nonlocal report_failure_logged
            label = phase.label if phase is not None else None
            status: dict[str, Any] = {
                "job_id": job_id,
                "current_stage": request.stage_name,
                "stage_detail": f"{label or 'comfy executing'} ({int(elapsed_s)}s)",
            }
            if phase is not None:
                # Sent even when empty, so a dropped socket does not leave its step and ETA behind.
                status.update(
                    current_step=phase.step,
                    total_steps=phase.total,
                    eta_seconds=phase.eta_seconds,
                )
            # Best-effort observability: a failed status emit must never abort the generation wait.
            try:
                emit(status)
            except Exception:
                if not report_failure_logged:
                    report_failure_logged = True
                    logger.warning(
                        "Liveness status could not be reported for job %s", job_id,
                        exc_info=True,
                    )

        return _report

    def _history_timeout_for(self, spec: Any) -> float:
        """A workflow may declare a longer generation wait than the backend default (long
        generations would otherwise be abandoned while Comfy is still producing them)."""

        declared = (getattr(spec, "backend_defaults", None) or {}).get("history_timeout_seconds")
        try:
            return max(self._history_timeout, float(declared or 0))
        except (TypeError, ValueError):
            return self._history_timeout

    def _wait_for_history_entry(
        self,
        client: ComfyApiClient,
        *,
        prompt_id: str,
        report_liveness: Callable[..., None] | None = None,
        progress: ComfyPromptProgress | None = None,
        timeout: float | None = None,
        cancel_token: Any = None,
    ) -> dict[str, Any]:
        started = time.monotonic()
        bound = timeout if timeout is not None else self._history_timeout
        deadline = started + bound
        last_report: float | None = None
        phase_shown = False
        retry = HistoryPollRetry("Comfy workflow", prompt_id)

        def check_cancelled() -> None:
            if _is_cancelled(cancel_token):
                self._cancel_prompt(client, prompt_id)
                raise CancellationError(f"Comfy workflow cancelled (prompt_id '{prompt_id}')")

        def pause(seconds: float) -> None:
            delay = max(0.0, min(seconds, deadline - time.monotonic()))
            wait = getattr(cancel_token, "wait", None)
            if callable(wait):
                wait(delay)
            else:
                time.sleep(delay)

        check_cancelled()
        while time.monotonic() < deadline:
            try:
                payload = client.get_history(prompt_id)
            except DispatchOutcomeUnknown as exc:
                check_cancelled()
                if _owned_comfy_exited(self._resolve_process_manager()):
                    raise ComfyProcessExited(
                        f"ComfyUI exited while running prompt_id '{prompt_id}'"
                    ) from exc
                pause(retry.record(exc, time.monotonic()))
                check_cancelled()
                continue
            except HttpTransportError:
                check_cancelled()
                raise
            retry.answered()
            check_cancelled()
            entry = _history_entry_from_payload(dict(payload or {}), prompt_id)
            if entry is not None and _history_failed(entry):
                detail = _history_failure_detail(entry)
                raise RuntimeError(
                    f"Comfy workflow failed for prompt_id '{prompt_id}'"
                    + (f": {detail}" if detail else "")
                )
            if entry and _history_ready(entry):
                if phase_shown and report_liveness is not None:  # the outputs are fetched next; drop the sampling ETA
                    report_liveness(time.monotonic() - started, ComfyPhase("saving"))
                return entry
            # Drained on every poll; only what is shown: history above stays the authority.
            phase = progress.poll() if progress is not None else None
            now = time.monotonic()
            if (
                report_liveness is not None
                and (last_report is None or now - last_report >= _LIVENESS_REPORT_INTERVAL_S)
                and (
                    (entry is not None and _history_nonterminal(entry))
                    or _prompt_is_live(client, prompt_id)
                )
            ):
                last_report = now
                phase_shown = phase_shown or bool(phase and phase.label)
                report_liveness(now - started, phase)
            pause(self._history_poll_interval)
            check_cancelled()
        raise TimeoutError(
            f"Timed out after {bound:.0f} s waiting for Comfy workflow history for prompt_id "
            f"'{prompt_id}'" + retry.timeout_detail()
        )

    @staticmethod
    def _cancel_prompt(client: Any, prompt_id: str) -> None:
        """Best-effort, bounded stop of the one prompt this job queued; never raises.

        A running prompt is interrupted by id (so another client's prompt is never the target); a prompt still waiting
        in Comfy's queue is removed from it.  Anything else (finished, unknown) needs no action."""

        try:
            options = {"timeout": (0.5, 1.5)} if isinstance(client, ComfyApiClient) else {}
            state = _queue_membership(client.get_queue(**options), prompt_id)
            if state == "running":
                client.interrupt(prompt_id, **options)
            elif state == "pending":
                client.delete_from_queue([prompt_id], **options)
        except Exception as exc:  # noqa: BLE001 - cancellation must proceed even if Comfy is unreachable
            logger.warning("Could not ask Comfy to stop prompt %s: %s", prompt_id, exc)

    @staticmethod
    def _localize_comfy_outputs(
        client: ComfyApiClient, history_entry: Mapping[str, Any], output_dir: Path,
        *, cancel_token: Any = None, video_stem: str = "",
    ) -> dict[str, Any]:
        """Fetch Comfy-side outputs into the StableNew run directory (which stays the artifact
        authority) and point the history descriptors at the local copies. A clip is saved under ``video_stem``
        (NAME-INFO) when one is given; working frames keep Comfy's names."""

        localized = deepcopy(dict(history_entry))
        clips: dict[str, int] = {}
        outputs = localized.get("outputs")
        if not isinstance(outputs, dict):
            return localized
        for node_payload in outputs.values():
            if not isinstance(node_payload, dict):
                continue
            for key in ("gifs", "videos", "images"):
                descriptors = node_payload.get(key)
                if not isinstance(descriptors, list):
                    continue
                for descriptor in descriptors:
                    if not isinstance(descriptor, dict) or not descriptor.get("filename"):
                        continue
                    if not _is_generated_output(descriptor):
                        continue
                    _raise_if_cancelled(cancel_token, "before downloading workflow outputs")
                    name = str(descriptor["filename"])
                    options: dict[str, Any] = (
                        {"check_cancelled": lambda: _raise_if_cancelled(cancel_token, "during output download")}
                        if cancel_token is not None and isinstance(client, ComfyApiClient) else {}
                    )
                    target = Path(name).name
                    kind = Path(name).suffix.lower()
                    if video_stem and kind in {".mp4", ".webm", ".mov", ".mkv", ".gif"}:
                        clips[kind] = clips.get(kind, 0) + 1
                        extra = f"_{clips[kind]}" if clips[kind] > 1 else ""
                        target = f"{video_stem}{extra}{kind}"
                    local = client.download_view(
                        name,
                        output_dir / target,
                        subfolder=str(descriptor.get("subfolder") or ""),
                        file_type=str(descriptor.get("type") or "output"),
                        **options,
                    )
                    # Absolute, so a relative run directory is never joined onto itself.
                    descriptor["filename"] = str(Path(local).resolve())
                    descriptor["subfolder"] = ""
        return localized

    def _resolve_output_paths(
        self,
        *,
        history_entry: Mapping[str, Any],
        compiled_outputs: Mapping[str, Any],
    ) -> dict[str, Any]:
        output_dir = Path(str(compiled_outputs.get("output_dir") or "")).expanduser()
        filenames: list[str] = []
        outputs = history_entry.get("outputs")
        if isinstance(outputs, Mapping):
            for node_payload in outputs.values():
                if not isinstance(node_payload, Mapping):
                    continue
                for key in ("gifs", "videos", "images"):
                    descriptors = node_payload.get(key)
                    if not isinstance(descriptors, list):
                        continue
                    for descriptor in descriptors:
                        if not isinstance(descriptor, Mapping) or not _is_generated_output(
                            descriptor
                        ):
                            continue
                        resolved = self._resolve_descriptor_path(descriptor, output_dir)
                        if resolved:
                            filenames.append(resolved)

        discovered_paths = _dedupe_paths(filenames)
        if not discovered_paths and output_dir:
            output_name = str(compiled_outputs.get("output_name") or "").strip()
            if output_name:
                discovered_paths = _dedupe_paths(
                    [
                        str(path)
                        for path in sorted(output_dir.glob(f"{output_name}*"))
                        if path.is_file()
                    ]
                )

        video_paths = [
            path
            for path in discovered_paths
            if Path(path).suffix.lower() in {".mp4", ".mov", ".webm", ".mkv"}
        ]
        gif_paths = [path for path in discovered_paths if Path(path).suffix.lower() == ".gif"]
        frame_paths = [
            path
            for path in discovered_paths
            if Path(path).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
        ]
        output_paths = video_paths + gif_paths if (video_paths or gif_paths) else frame_paths
        primary_path = next(iter(video_paths or gif_paths or frame_paths or output_paths), None)
        thumbnail_path = next(iter(frame_paths), None)
        return {
            "primary_path": primary_path,
            "output_paths": output_paths,
            "video_path": next(iter(video_paths), None),
            "video_paths": video_paths,
            "gif_path": next(iter(gif_paths), None),
            "gif_paths": gif_paths,
            "frame_paths": frame_paths,
            "thumbnail_path": thumbnail_path,
        }

    def _resolve_descriptor_path(
        self,
        descriptor: Mapping[str, Any],
        output_dir: Path,
    ) -> str | None:
        filename = str(descriptor.get("filename") or "").strip()
        if not filename:
            return None
        candidate = Path(filename)
        if candidate.is_absolute():
            return str(candidate)
        subfolder = str(descriptor.get("subfolder") or "").strip()
        if output_dir:
            resolved = output_dir / subfolder / filename if subfolder else output_dir / filename
            return str(resolved)
        return str(candidate)

    def _write_manifest(
        self,
        *,
        request: VideoExecutionRequest,
        prompt_id: str,
        spec: Any,
        compiled: dict[str, Any],
        dependency_probe: dict[str, Any],
        queue_response: Mapping[str, Any],
        history_entry: Mapping[str, Any],
        resolved_outputs: Mapping[str, Any],
        conditioning: Mapping[str, Any],
        provenance_extra: Mapping[str, Any] | None = None,
        manifest_extra: Mapping[str, Any] | None = None,
    ) -> Path:
        output_dir = Path(request.output_dir)
        manifest_dir = output_dir / "manifests"
        manifest_dir.mkdir(parents=True, exist_ok=True)
        manifest_stem = Path(str(resolved_outputs["primary_path"])).stem
        manifest_path = manifest_dir / f"{manifest_stem}.json"
        payload = {
            "schema_version": "1.0",
            "backend_id": self.backend_id,
            "workflow_id": spec.workflow_id,
            "workflow_version": spec.workflow_version,
            "prompt_id": prompt_id,
            "source_image_path": str(request.input_image_path)
            if request.input_image_path
            else None,
            "start_anchor_path": str(request.input_image_path)
            if request.input_image_path
            else None,
            "end_anchor_path": str(request.end_anchor_path) if request.end_anchor_path else None,
            "mid_anchor_paths": [str(path) for path in request.mid_anchor_paths or []],
            "prompt": request.prompt,
            "negative_prompt": request.negative_prompt,
            "motion_profile": request.motion_profile,
            "conditioning": dict(conditioning),
            "output_paths": list(resolved_outputs["output_paths"]),
            "video_path": resolved_outputs["video_path"],
            "video_paths": list(resolved_outputs["video_paths"]),
            "gif_path": resolved_outputs["gif_path"],
            "gif_paths": list(resolved_outputs["gif_paths"]),
            "frame_paths": list(resolved_outputs["frame_paths"]),
            "frame_path_count": len(resolved_outputs["frame_paths"]),
            "thumbnail_path": resolved_outputs["thumbnail_path"],
            "manifest_paths": [str(manifest_path)],
            "count": len(resolved_outputs["output_paths"]),
            "compiled_workflow": compiled,
            "dependency_probe": dependency_probe,
            "queue_response": dict(queue_response),
            "history_entry": dict(history_entry),
            "artifact": artifact_manifest_payload(
                stage=request.stage_name,
                image_or_output_path=str(resolved_outputs["primary_path"]),
                manifest_path=manifest_path,
                output_paths=list(resolved_outputs["output_paths"]),
                thumbnail_path=resolved_outputs["thumbnail_path"],
                input_image_path=request.input_image_path,
                artifact_type="video",
                retained_paths=resolved_outputs.get("retained_paths"),
            ),
        }
        payload.update(dict(provenance_extra or {}))
        payload.update(dict(manifest_extra or {}))
        atomic_write_json(manifest_path, payload, indent=2, ensure_ascii=False)
        return manifest_path


__all__ = ["ComfyWorkflowVideoBackend"]
