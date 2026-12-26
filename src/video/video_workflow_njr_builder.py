"""The single Video Workflow NJR construction path (PR-VID-194).

Both a normal Video Workflow submission and every arm of a one-variable experiment build their
immutable NJR here, so the two can never drift apart.  Construction has two steps:

1. ``freeze_inputs`` validates the form and freezes everything that must be identical for the
   lifetime of one admission: the concrete seed, the driving-video path and SHA-256, the declared
   source preparation and the source content hash.
2. ``build_job`` turns the form plus those frozen inputs into one immutable NJR.

Nothing here executes anything, builds a backend payload or touches the queue; the compiler binds
the frozen intent to the graph and ``JobService`` owns admission.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.controller.ports.runtime_ports import WorkflowRegistryPort
from src.pipeline.history_variation_marker import VARIATION_KEY
from src.pipeline.job_models_v2 import LearningJobContext, NormalizedJobRecord
from src.pipeline.njr_core_v26 import SourceDescriptor, SourceKind
from src.pipeline.policy_warnings import (
    SURFACE_DESKTOP,
    PolicyWarning,
    merge_accepted_warnings,
)
from src.pipeline.reprocess_builder import ReprocessJobBuilder
from src.state.output_routing import (
    OUTPUT_ROUTE_MOVIE_CLIPS,
    OUTPUT_ROUTE_REPROCESS,
    OUTPUT_ROUTE_TESTING,
)
from src.video import camera_guide
from src.video.clip_finishing import (
    FINISHING_KEY,
    UPSCALE_RELAYVSR,
    check_against_clip,
    frozen_finishing,
    normalize_finishing,
)
from src.video.clip_recipe_apply import RECIPE_FIELD, normalize_recipe_record
from src.video.comfy_finishing_passes import (
    DEFLICKER_PASS,
    FILM_METHOD,
    FILM_PASS,
    RELAYVSR_PASS,
    RELAYVSR_SCALE,
    FinishingPass,
    configured_pass_issues,
    frozen_pass,
    pass_refusal,
    pass_warning,
    requested_passes,
)
from src.video.continuity_models import normalize_continuity_link
from src.video.depth_map_resolver import local_depth_model_dir, missing_depth_model_message
from src.video.frames_out import frames_output_fps
from src.video.licence_attestation import ATTESTATION_KEY, standing_record
from src.video.ltx25_loras import LTX_LORAS_KEY, resolve_ltx_loras
from src.video.motion_alignment_preparation import (
    is_aligned_record,
    validate_aligned_record,
    verify_aligned_source_binding,
)
from src.video.motion_alignment_support import (
    FALLBACK_OUTCOMES,
    OUTCOME_FIELD,
    alignment_outcome,
    alignment_support,
    fallback_warning,
)
from src.video.motion_intent import MOTION_INTENT_FIELD, normalize_motion_intent_record
from src.video.motion_rerun import RERUN_LINEAGE_FIELD, normalize_rerun_lineage, variation_marker
from src.video.motion_source_plan import motion_source_contract
from src.video.motion_source_preparation import validate_prepared_record, verify_driver_length
from src.video.rife_runtime import default_rife_multiplier, find_rife_executable
from src.video.seedvr2_upscale import (
    UPSCALE_PASS_ID,
    configured_upscale_issues,
    frozen_upscale,
    upscale_refusal,
    upscale_size_issue,
    upscale_warning,
)
from src.video.setting_block import SettingBlock
from src.video.video_admission_contract import freeze_video_contract
from src.video.video_execution_resolver import VIDEO_EXECUTION_KEY
from src.video.video_form_fields import unknown_field_error
from src.video.video_interpolation import (
    SMOOTH_SCOPE_NEW_SEGMENTS,
    normalize_interpolation_request,
)
from src.video.video_workflow_intent import (
    EXPERIMENTAL_OPT_IN_FIELD,
    WARNING_SURFACE_FIELD,
    build_video_execution_block,
    capability_errors,
    default_negative_prompt,
    mid_anchor_list,
    parse_seed_input,
)
from src.video.wan_helper_loras import (
    HELPER_LORAS_KEY,
    check_sequence_helpers,
    resolve_helper_loras,
)
from src.video.workflow_catalog_animate2_frames import form_with_frames_version
from src.video.workflow_controls import resolve_operator_controls
from src.video.workflow_frame_count import (
    approximate_seconds,
    frame_count_policy,
    parse_frame_count,
)
from src.video.workflow_graph_experiments import freeze_graph_pin
from src.video.workflow_input_integrity import (
    requires_exact_motion,
    verify_exact_motion,
    workflow_identity,
)
from src.video.workflow_source_preparation import (
    discarded_fraction,
    passthrough_declared_workflow_source,
    prepare_declared_workflow_source,
)
from src.video.workflow_warnings import (
    accepted_workflow_warnings,
    end_frame_crop_warning,
    length_not_run_warning,
    smoothing_unavailable_warning,
    source_crop_warning,
    source_size_warning,
)

_DRIVING_VIDEO_SUFFIXES = {".mp4", ".webm", ".mov", ".mkv"}
# Optional form key: the record ``prepare_motion_source`` returned (PR-VID-MOTION-210).  Absent
# means the clip is used exactly as it always was.
PREPARED_MOTION_SOURCE_FIELD = "prepared_motion_source"
# Optional form key set by an operator surface whose preparation is running, failed, was cancelled
# or is out of date: its text is refused as-is, so a job never silently falls back to the
# unprepared clip the operator meant to replace.
MOTION_SOURCE_BLOCKED_FIELD = "motion_source_preparation_blocked"
# Optional form key set when the driving clip was handed over from the Motion Library
# (PR-VID-MOTION-LIB-353): ``{"asset_id", "sha256"}``.  It is provenance only; the builder refuses the job
# unless the hash equals the clip it just froze, so a swapped file can never carry a library identity.
MOTION_LIBRARY_ASSET_FIELD = "motion_library_asset"
_DEFAULT_OUTPUT_ROUTES = (
    OUTPUT_ROUTE_REPROCESS,
    OUTPUT_ROUTE_MOVIE_CLIPS,
    OUTPUT_ROUTE_TESTING,
)
_VALID_DEPTH_INPUT_MODES = {"none", "auto", "upload"}
_VALID_CAMERA_PRESETS = {
    "none",
    "dolly_in",
    "dolly_out",
    "truck_left",
    "truck_right",
    "orbit_left",
    "orbit_right",
    "tilt_up",
    "tilt_down",
}


HASH_CHUNK_BYTES = 1024 * 1024

#: The names each nested form block is read by (:class:`SettingBlock`).
CAMERA_INTENT_SETTINGS = ("preset", "strength")
CONTROLNET_SETTINGS = ("model", "weight", "guidance_start", "guidance_end")
DEPTH_INPUT_SETTINGS = ("mode", "path", "upload_path")


def sha256_file(path: str | Path) -> str:
    """Standard SHA-256 of a file, read in bounded chunks (a driving video can be large)."""

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def embedded_picture_job_id(path: str | Path) -> str:
    """The ``stablenew:job_id`` a picture file carries, or ``""`` (LEARN-PAIR P1b; never raises).

    Read beside the source hash at freeze time so a clip records which job wrote the exact bytes it was made from. It
    is the file's own claim, not a trusted hand-off: it never becomes ``source_job_id`` or the job's parent."""

    from src.utils.image_metadata import ImageMetadataContractV26, read_image_metadata

    try:
        found = read_image_metadata(Path(path)).get(ImageMetadataContractV26.KEY_JOB_ID)
    except Exception:  # noqa: BLE001 - provenance only: an unreadable picture records no id, never refuses the clip
        return ""
    return found.strip()[:200] if isinstance(found, str) else ""


def _mapping_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _parse_float(
    value: Any,
    *,
    field_name: str,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a number") from exc
    if minimum is not None and parsed < minimum:
        raise ValueError(f"{field_name} must be >= {minimum}")
    if maximum is not None and parsed > maximum:
        raise ValueError(f"{field_name} must be <= {maximum}")
    return parsed


def _normalize_camera_intent(form_data: Mapping[str, Any]) -> dict[str, Any]:
    payload = SettingBlock(form_data.get("camera_intent"), CAMERA_INTENT_SETTINGS)
    preset = (
        str(payload.get("preset") or form_data.get("camera_preset") or "none").strip().lower()
        or "none"
    )
    if preset not in _VALID_CAMERA_PRESETS:
        allowed = ", ".join(sorted(_VALID_CAMERA_PRESETS))
        raise ValueError(f"camera_intent.preset must be one of: {allowed}")
    strength_value = payload.get("strength", form_data.get("camera_strength", 0.35))
    strength = _parse_float(
        strength_value, field_name="camera_intent.strength", minimum=0.0, maximum=1.0
    )
    return {"preset": preset, "strength": strength}


def _normalize_controlnet(form_data: Mapping[str, Any]) -> dict[str, Any]:
    payload = SettingBlock(form_data.get("controlnet"), CONTROLNET_SETTINGS)
    model = (
        str(payload.get("model") or form_data.get("controlnet_model") or "depth").strip() or "depth"
    )
    weight = _parse_float(
        payload.get("weight", form_data.get("controlnet_weight", 1.0)),
        field_name="controlnet.weight",
        minimum=0.0,
    )
    guidance_start = _parse_float(
        payload.get("guidance_start", form_data.get("controlnet_guidance_start", 0.0)),
        field_name="controlnet.guidance_start",
        minimum=0.0,
        maximum=1.0,
    )
    guidance_end = _parse_float(
        payload.get("guidance_end", form_data.get("controlnet_guidance_end", 1.0)),
        field_name="controlnet.guidance_end",
        minimum=0.0,
        maximum=1.0,
    )
    if guidance_end < guidance_start:
        raise ValueError("controlnet.guidance_end must be >= controlnet.guidance_start")
    return {
        "model": model,
        "weight": weight,
        "guidance_start": guidance_start,
        "guidance_end": guidance_end,
    }


def _normalize_depth_input(form_data: Mapping[str, Any]) -> dict[str, Any]:
    payload = SettingBlock(form_data.get("depth_input"), DEPTH_INPUT_SETTINGS)
    mode = (
        str(payload.get("mode") or form_data.get("depth_mode") or "none").strip().lower() or "none"
    )
    if mode not in _VALID_DEPTH_INPUT_MODES:
        allowed = ", ".join(sorted(_VALID_DEPTH_INPUT_MODES))
        raise ValueError(f"depth_input.mode must be one of: {allowed}")
    path = str(
        payload.get("path") or payload.get("upload_path") or form_data.get("depth_path") or ""
    ).strip()
    return {"mode": mode, "path": path}


def _continuity_form_supplied(form_data: Mapping[str, Any]) -> bool:
    for key in (
        "continuity_link",
        "continuity_pack",
        "continuity_pack_id",
        "continuity_pack_name",
        "continuity_pack_summary",
    ):
        if form_data.get(key) not in (None, "", [], {}):
            return True
    return False


def _build_continuity_link(form_data: Mapping[str, Any]) -> dict[str, Any] | None:
    for key in ("continuity_link", "continuity_pack"):
        link = normalize_continuity_link(form_data.get(key))
        if link:
            return link

    pack_id = str(form_data.get("continuity_pack_id") or "").strip()
    pack_name = str(form_data.get("continuity_pack_name") or "").strip()
    raw_summary = form_data.get("continuity_pack_summary")
    summary = dict(raw_summary) if isinstance(raw_summary, Mapping) else {}
    if pack_name and "display_name" not in summary:
        summary["display_name"] = pack_name
    candidate_pack_id = pack_id or str(summary.get("pack_id") or "").strip()
    if not candidate_pack_id:
        return None
    payload: dict[str, Any] = {"pack_id": candidate_pack_id}
    if summary:
        summary.setdefault("pack_id", candidate_pack_id)
        payload["pack_summary"] = summary
    return normalize_continuity_link(payload)


@dataclass(frozen=True)
class FrozenVideoInputs:
    """Inputs frozen once per admission and shared by every NJR built from them."""

    source_image_path: str
    source_sha256: str
    seed: int | None
    driving_video: Mapping[str, str] | None  # {"path", "sha256"}
    source_preparation: Mapping[str, Any] | None
    prepared_source_path: str
    prepared_source_sha256: str
    # (label, path, sha256) of file-backed end/mid anchors and an uploaded depth map the workflow
    # actually uses.  Evidence only: re-hashed by ``verify_unchanged``, never stored in the NJR.
    shared_files: tuple[tuple[str, str, str], ...] = ()
    motion_source_preparation: Mapping[str, Any] | None = None
    library_asset: Mapping[str, Any] | None = None
    #: V1 end frame: the end image prepared to this source's target size (original and prepared path and hash).
    end_frame: Mapping[str, Any] | None = None
    #: LEARN-PAIR P1b: the job id embedded in the source picture when it was hashed ("" when it carries none).
    picture_job_id: str = ""


@dataclass(frozen=True)
class SharedFrozenInputs:
    """Inputs that do not depend on the source image, frozen once and shared by a whole batch."""

    driving_video: Mapping[str, str] | None  # {"path", "sha256"}; the prepared clip when prepared
    files: tuple[tuple[str, str, str], ...]  # (label, path, sha256)
    motion_source_preparation: Mapping[str, Any] | None = None
    library_asset: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class VideoWorkflowBuild:
    """One immutable NJR plus the admission-time values the operator surface reports."""

    njr: NormalizedJobRecord
    seed: int | None
    frame_count: int | None
    source_preparation: Mapping[str, Any]


class VideoWorkflowNjrBuilder:
    """Validates Video Workflow form data and builds its immutable NJR."""

    def __init__(
        self,
        *,
        workflow_registry: WorkflowRegistryPort,
        output_dir_provider: Callable[[], Any],
    ) -> None:
        self._workflow_registry = workflow_registry
        self._output_dir_provider = output_dir_provider

    def _output_dir(self) -> str:
        return str(self._output_dir_provider() or "output")

    def output_dir(self) -> str:
        """The StableNew output root a job (and its prepared sources) is built against."""

        return self._output_dir()

    @staticmethod
    def resolved_negative_prompt(spec: Any, form_data: Mapping[str, Any]) -> str:
        """The negative prompt a job built from ``form_data`` really carries: the form's, else the workflow's default."""

        return str(form_data.get("negative_prompt") or "").strip() or (
            default_negative_prompt(spec) if "negative_prompt" in spec.declared_input_names else ""
        )

    def spec_for(self, form_data: Mapping[str, Any]) -> Any:
        form_data = form_with_frames_version(form_data)
        workflow_id = str(form_data.get("workflow_id") or "").strip()
        workflow_version = str(form_data.get("workflow_version") or "").strip() or None
        return self._workflow_registry.get(workflow_id, workflow_version)

    # ------------------------------------------------------------------ validation

    @staticmethod
    def validate_source_image(path: str | Path) -> tuple[bool, str | None]:
        source = Path(path)
        if not source.exists() or not source.is_file():
            return False, f"Video workflow source image does not exist: {source}"
        return True, None

    def validate_form_data(
        self, form_data: Mapping[str, Any], *, prompt_per_segment: bool = False
    ) -> tuple[bool, str | None]:
        form_data = form_with_frames_version(form_data)
        workflow_id = str(form_data.get("workflow_id") or "").strip()
        if not workflow_id:
            return False, "Please select a video workflow."
        try:
            spec = self.spec_for(form_data)
        except Exception as exc:
            return False, str(exc)
        if unknown := unknown_field_error(spec, form_data):
            return False, unknown

        try:
            _normalize_camera_intent(form_data)
            _normalize_controlnet(form_data)
            depth_input = _normalize_depth_input(form_data)
            if "seed" in spec.declared_input_names:
                parse_seed_input(form_data.get("seed"))
                if requires_exact_motion(spec) and parse_seed_input(form_data.get("seed")) is None:
                    raise ValueError(
                        "Choose a concrete seed before Preview for this controlled-motion workflow."
                    )
            if frame_count_policy(spec) is not None:
                parse_frame_count(spec, form_data.get("frame_count"))
            resolve_operator_controls(spec, form_data)
            resolve_helper_loras(spec, form_data.get(HELPER_LORAS_KEY))
            resolve_ltx_loras(spec, form_data.get(LTX_LORAS_KEY))
        except ValueError as exc:
            return False, str(exc)

        # Required inputs, accepted controls and experimental opt-in all come from the spec.
        problems = capability_errors(spec, form_data, prompt_per_segment=prompt_per_segment)
        if problems:
            return False, problems[0]
        end_anchor_text = str(form_data.get("end_anchor_path") or "").strip()
        if end_anchor_text:
            end_anchor = Path(end_anchor_text)
            if not end_anchor.exists() or not end_anchor.is_file():
                return False, f"End anchor image does not exist: {end_anchor}"
        for candidate in mid_anchor_list(form_data.get("mid_anchor_paths")):
            path = Path(candidate)
            if not path.exists() or not path.is_file():
                return False, f"Mid anchor image does not exist: {path}"
        driving_text = str(form_data.get("pose_video_path") or "").strip()
        if driving_text:
            driving = Path(driving_text).expanduser()
            if not driving.exists() or not driving.is_file():
                return False, f"Driving video does not exist: {driving}"
            if driving.suffix.lower() not in _DRIVING_VIDEO_SUFFIXES:
                allowed = ", ".join(sorted(_DRIVING_VIDEO_SUFFIXES))
                return False, f"Driving video must be a video file ({allowed}): {driving}"
        if camera_guide.declared(spec) and camera_guide.depth_model_dir() is None:
            return False, camera_guide.missing_depth_message()
        input_bindings = getattr(spec, "input_bindings", ()) or ()
        requires_depth_input = any(
            getattr(binding, "source_field", None) == "stage_config.depth_input.resolved_path"
            for binding in input_bindings
        )
        if requires_depth_input and depth_input["mode"] == "none":
            return False, (
                "The selected conditioned workflow requires depth_input.mode to be 'auto' or 'upload'."
            )
        if (
            requires_depth_input
            and depth_input["mode"] == "auto"
            and local_depth_model_dir() is None
        ):
            return False, missing_depth_model_message()
        if depth_input["mode"] == "upload":
            depth_path = Path(depth_input["path"])
            if not depth_path.exists() or not depth_path.is_file():
                return False, f"Depth input image does not exist: {depth_path}"
        if _continuity_form_supplied(form_data) and _build_continuity_link(form_data) is None:
            return False, (
                "Continuity pack metadata requires a valid pack_id. Please provide continuity_pack_id or "
                "ensure continuity_pack_summary contains a pack_id."
            )
        return True, None

    def _require_valid(
        self,
        source_image_path: str | Path,
        form_data: Mapping[str, Any],
        *,
        prompt_per_segment: bool = False,
    ) -> None:
        valid, reason = self.validate_source_image(source_image_path)
        if not valid:
            raise ValueError(reason or "Video workflow source image is invalid")
        valid, reason = self.validate_form_data(form_data, prompt_per_segment=prompt_per_segment)
        if not valid:
            raise ValueError(reason or "Video workflow configuration is invalid")

    # ------------------------------------------------------------------ freezing

    def freeze_shared_inputs(self, form_data: Mapping[str, Any]) -> SharedFrozenInputs:
        """Freeze the source-independent inputs (driving video, anchors, uploaded depth map).

        Hashed once and reusable by every job of a batch, so a large shared clip is not re-read
        per source.  The caller validates the form first (``freeze_inputs`` does)."""

        spec = self.spec_for(form_data)
        declared_inputs = set(spec.declared_input_names)
        driving: dict[str, str] | None = None
        preparation: dict[str, Any] | None = None
        driving_text = str(form_data.get("pose_video_path") or "").strip()
        files: list[tuple[str, str, str]] = []
        blocked = str(form_data.get(MOTION_SOURCE_BLOCKED_FIELD) or "").strip()
        if blocked:
            raise ValueError(blocked)
        prepared = form_data.get(PREPARED_MOTION_SOURCE_FIELD)
        verify_exact_motion(
            spec, prepared, frame_count=form_data.get("frame_count"), original_path=driving_text
        )
        if prepared:
            # An optional, explicit preparation: every byte is re-verified now, and the derived
            # clip (what actually runs) is frozen together with the record of where it came from.
            if "pose_video" not in declared_inputs or not driving_text:
                raise ValueError(
                    "A prepared motion source needs a workflow that takes a driving video and "
                    "the driving video it was prepared from."
                )
            contract = motion_source_contract(spec, form_data.get("frame_count"))
            if is_aligned_record(prepared):
                # PR-VID-MOTION-420: only a workflow whose own resize is the verified identity at the
                # frozen target size takes an aligned clip; the clip is also bound to one source image.
                support = alignment_support(spec)
                if not support.supported:
                    raise ValueError(support.reason)
                preparation = validate_aligned_record(
                    prepared, original_path=driving_text, contract=contract, hash_file=sha256_file
                )
            else:
                preparation = validate_prepared_record(
                    prepared, original_path=driving_text, contract=contract, hash_file=sha256_file
                )
            derived, original = preparation["derived"], preparation["original"]
            driving = {"path": str(derived["path"]), "sha256": str(derived["sha256"])}
            files.append(("original driving video", str(original["path"]), str(original["sha256"])))
        # VUX-6: what a short driver does is part of the prepared frames; never queued as another mode.
        verify_driver_length(spec, form_data, preparation)
        if driving is None and "pose_video" in declared_inputs and driving_text:
            # Frozen by path and content hash: the source file is only ever read (staged by the
            # backend as a copy), and provenance records exactly which clip drove the motion.
            driving_path = Path(driving_text).expanduser().resolve()
            driving = {"path": str(driving_path), "sha256": sha256_file(driving_path)}

        def add(label: str, raw_path: str) -> None:
            path = Path(raw_path).expanduser()
            try:
                files.append((label, str(path), sha256_file(path)))
            except OSError as exc:
                raise ValueError(f"The {label} is not readable: {path}") from exc

        end_anchor_text = str(form_data.get("end_anchor_path") or "").strip()
        if "end_anchor" in declared_inputs and end_anchor_text:
            add("end anchor", end_anchor_text)
        if "mid_anchors" in declared_inputs:
            for position, candidate in enumerate(
                mid_anchor_list(form_data.get("mid_anchor_paths"))
            ):
                add(f"mid anchor {position + 1}", candidate)
        if any(name in declared_inputs for name in ("depth_map", "controlnet_model")):
            depth_input = _normalize_depth_input(form_data)
            if depth_input["mode"] == "upload" and depth_input["path"]:
                add("depth map", depth_input["path"])
        library_asset = self._frozen_library_asset(
            form_data.get(MOTION_LIBRARY_ASSET_FIELD), driving, preparation
        )
        return SharedFrozenInputs(
            driving_video=driving,
            files=tuple(files),
            motion_source_preparation=preparation,
            library_asset=library_asset,
        )

    @staticmethod
    def _frozen_library_asset(
        binding: Any, driving: Mapping[str, str] | None, preparation: Mapping[str, Any] | None
    ) -> dict[str, Any] | None:
        """The Motion Library identity of the *original* clip, or a refusal when it is not that clip."""

        if not binding:
            return None
        original_sha = (
            str(preparation["original"]["sha256"])
            if preparation
            else str((driving or {}).get("sha256") or "")
        )
        asset_id = str(binding.get("asset_id") or "") if isinstance(binding, Mapping) else ""
        claimed = str(binding.get("sha256") or "") if isinstance(binding, Mapping) else ""
        if not asset_id or not original_sha or claimed != original_sha:
            raise ValueError(
                "The driving video no longer matches the Motion Library clip it was chosen from. "
                "Choose the clip from the library again."
            )
        frozen: dict[str, Any] = {"asset_id": asset_id, "sha256": original_sha}
        derived = binding.get("derived_from") if isinstance(binding, Mapping) else None
        if isinstance(derived, Mapping):
            # PR-VID-MOTION-400: a harvested asset names the original it was cut from.  Provenance only, a fixed
            # set of plain values; it is never read back as an input to generation.
            original = str(derived.get("original_sha256") or "")
            start, end = derived.get("start_frame"), derived.get("end_frame")
            if (
                len(original) == 64
                and isinstance(start, int)
                and isinstance(end, int)
                and not isinstance(start, bool)
                and not isinstance(end, bool)
            ):
                frozen["derived_from"] = {
                    "original_sha256": original,
                    "start_frame": start,
                    "end_frame": end,
                    "cadence": str(derived.get("cadence") or "")[:20],
                }
        return frozen

    def freeze_inputs(
        self,
        source_image_path: str | Path,
        form_data: Mapping[str, Any],
        *,
        shared: SharedFrozenInputs | None = None,
        prompt_per_segment: bool = False,
        exact_source: bool = False,
    ) -> FrozenVideoInputs:
        """Validate, then freeze the admission-scoped inputs (a random seed becomes concrete).

        ``shared`` lets a batch reuse one hash of the source-independent inputs for every source;
        omitted, they are frozen here exactly as a single submission always did.
        ``prompt_per_segment`` is set only by sequence admission (see ``capability_errors``).
        ``exact_source`` is set only for a storyboard take's handoff frame: when the workflow
        declares a preparation policy the frame is recorded as is (it must already be the target
        size) instead of being cover-cropped and re-saved."""

        self._require_valid(source_image_path, form_data, prompt_per_segment=prompt_per_segment)
        spec = self.spec_for(form_data)
        declared_inputs = set(spec.declared_input_names)
        if shared is None:
            shared = self.freeze_shared_inputs(form_data)

        prepared_source_path = str(Path(source_image_path).expanduser())
        source_preparation: dict[str, Any] | None = None
        preparation_policy = (getattr(spec, "backend_defaults", None) or {}).get(
            "source_preparation"
        )
        if isinstance(preparation_policy, Mapping):
            if exact_source:
                prepared = passthrough_declared_workflow_source(
                    source_path=source_image_path, policy=preparation_policy
                )
            else:
                prepared = prepare_declared_workflow_source(
                    source_path=source_image_path,
                    output_root=self._output_dir(),
                    policy=preparation_policy,
                )
            source_preparation = prepared.to_stage_config()
            prepared_source_path = prepared.prepared_image_path

        seed: int | None = None
        if "seed" in declared_inputs:
            # Recorded in the immutable job so a replay reproduces the same sampler seed.
            seed = parse_seed_input(form_data.get("seed"))
            if seed is None:
                seed = secrets.randbelow(2**31)
        source_sha256 = sha256_file(source_image_path)
        prepared_source_sha256 = sha256_file(prepared_source_path)
        if is_aligned_record(shared.motion_source_preparation):
            # An aligned clip is specific to one source image: bind it to this one or refuse the job.
            verify_aligned_source_binding(
                shared.motion_source_preparation or {},
                source_image_path=source_image_path,
                prepared_source_sha256=prepared_source_sha256,
                prepared_dimensions=(source_preparation or {}).get("prepared_dimensions") or {},
                hash_file=lambda _path: source_sha256,
            )
        end_frame = self._prepare_end_frame(spec, form_data, source_preparation)
        picture_job_id = embedded_picture_job_id(source_image_path)
        return FrozenVideoInputs(
            source_image_path=str(Path(source_image_path).expanduser()),
            source_sha256=source_sha256,
            seed=seed,
            driving_video=shared.driving_video,
            source_preparation=source_preparation,
            prepared_source_path=prepared_source_path,
            prepared_source_sha256=prepared_source_sha256,
            shared_files=shared.files,
            motion_source_preparation=shared.motion_source_preparation,
            library_asset=shared.library_asset,
            end_frame=end_frame,
            picture_job_id=picture_job_id,
        )

    def _prepare_end_frame(
        self, spec: Any, form_data: Mapping[str, Any], source_preparation: Mapping[str, Any] | None
    ) -> dict[str, Any] | None:
        """V1 end frame: a spec that declares it gets the end image prepared to the start image's target size, with
        the same transform as the start image, so the graph's own resize is the identity for both."""

        defaults = getattr(spec, "backend_defaults", None) or {}
        end_text = str(form_data.get("end_anchor_path") or "").strip()
        if (
            defaults.get("end_frame_preparation") != "match_source"
            or not end_text
            or not source_preparation
        ):
            return None
        target = dict(source_preparation["target_dimensions"])
        policy = {
            "resize_policy": defaults["source_preparation"]["resize_policy"],
            "portrait_target": target,
            "landscape_target": target,
            "square_orientation": "portrait",
        }
        original = Path(end_text).expanduser()
        prepared = prepare_declared_workflow_source(
            source_path=original, output_root=self._output_dir(), policy=policy
        )
        return {
            "original_path": str(original),
            "original_sha256": sha256_file(original),
            "prepared_path": prepared.prepared_image_path,
            "prepared_sha256": sha256_file(prepared.prepared_image_path),
            "source_dimensions": dict(prepared.source_dimensions),
            "target_dimensions": target,
        }

    def prepare_original_picture(
        self, original: Mapping[str, str], target: tuple[int, int]
    ) -> dict[str, str]:
        """STORY-MIX: a storyboard's original picture at a take's size, with the transform a first frame gets.

        ``original`` is ``{"path", "sha256"}``; a picture that is no longer that file is refused."""

        size = {"width": int(target[0]), "height": int(target[1])}
        path = Path(original["path"]).expanduser()
        self._verify_files([("storyboard's original picture", str(path), original["sha256"])])
        prepared = prepare_declared_workflow_source(
            source_path=path,
            output_root=self._output_dir(),
            policy={
                "resize_policy": "cover_resize_center_crop",
                "portrait_target": size,
                "landscape_target": size,
                "square_orientation": "portrait",
            },
        )
        return {
            "path": prepared.prepared_image_path,
            "sha256": sha256_file(prepared.prepared_image_path),
            "original_path": str(path),
            "original_sha256": str(original["sha256"]),
        }

    @staticmethod
    def _verify_files(checks: list[tuple[str, str, str]]) -> None:
        for label, path, expected in checks:
            try:
                actual = sha256_file(path)
            except OSError as exc:
                raise ValueError(f"The {label} is no longer readable: {path}") from exc
            if actual != expected:
                raise ValueError(f"The {label} changed after it was frozen: {path}")

    @staticmethod
    def _shared_checks(
        driving_video: Mapping[str, str] | None, files: tuple[tuple[str, str, str], ...]
    ) -> list[tuple[str, str, str]]:
        checks = list(files)
        if driving_video is not None:
            checks.insert(0, ("driving video", driving_video["path"], driving_video["sha256"]))
        return checks

    @staticmethod
    def verify_unchanged(frozen: FrozenVideoInputs, *, include_shared: bool = True) -> None:
        """Refuse when a frozen input's bytes changed since it was frozen.

        ``include_shared=False`` checks only this source's own files; a batch verifies the shared
        inputs once (``verify_shared_unchanged``) instead of once per job."""

        checks = [
            ("source image", frozen.source_image_path, frozen.source_sha256),
            ("prepared source image", frozen.prepared_source_path, frozen.prepared_source_sha256),
        ]
        if frozen.end_frame:
            checks.extend(
                (
                    f"{side} end image",
                    frozen.end_frame[f"{side}_path"],
                    frozen.end_frame[f"{side}_sha256"],
                )
                for side in ("original", "prepared")
            )
        if include_shared:
            checks.extend(
                VideoWorkflowNjrBuilder._shared_checks(frozen.driving_video, frozen.shared_files)
            )
        VideoWorkflowNjrBuilder._verify_files(checks)

    @staticmethod
    def verify_shared_unchanged(shared: SharedFrozenInputs) -> None:
        VideoWorkflowNjrBuilder._verify_files(
            VideoWorkflowNjrBuilder._shared_checks(shared.driving_video, shared.files)
        )

    # ------------------------------------------------------------------ finishing

    def _freeze_finishing(
        self,
        spec: Any,
        form_data: Mapping[str, Any],
        *,
        seed: int | None,
        frame_count: int | None,
        interpolation: Mapping[str, Any] | None,
        sequence: bool,
    ) -> dict[str, Any] | None:
        """VID-FINISH: the optional loop, trim and upscale, refused here when the clip cannot satisfy them."""

        request = normalize_finishing(form_data.get(FINISHING_KEY))
        if request is None:
            return None
        if sequence:
            raise ValueError(
                "Loop, trim, upscale and deflicker apply to single clips. Turn them off to queue a sequence. Nothing was queued."
            )
        frozen: dict[str, Any] = dict(frozen_finishing(request))
        length = frame_count_policy(spec)
        if frame_count is not None and length is not None:
            multiplier = int((interpolation or {}).get("multiplier") or 1)
            check_against_clip(
                request, fps=int(length["fps"]) * multiplier, frame_count=frame_count * multiplier
            )
        if request.upscale and request.upscale_method == UPSCALE_RELAYVSR:
            self._require_pass(spec, RELAYVSR_PASS)
            extra = {} if request.upscale_detail is None else {"detail": request.upscale_detail}
            frozen["upscale"] = frozen_pass(
                RELAYVSR_PASS, scale=RELAYVSR_SCALE, seed=int(seed or 0), **extra
            )
        elif request.upscale:
            if frames_output_fps(spec) is None:
                raise ValueError(
                    f"The SeedVR2 upscale needs a workflow that saves its frames; '{spec.display_name}' "
                    f"{spec.workflow_version} does not. Nothing was queued."
                )
            # A clip outside the upscale's memory estimate is warned about at Queue (see build_job), not refused.
            issues = configured_upscale_issues()
            if issues:
                raise ValueError(f"{upscale_refusal(issues)} Nothing was queued.")
            frozen["upscale"] = frozen_upscale(seed=seed or 0)
        if request.deflicker:
            self._require_pass(spec, DEFLICKER_PASS)
            frozen["deflicker"] = frozen_pass(DEFLICKER_PASS, **dict(request.deflicker_knobs))
        return frozen

    def _require_pass(self, spec: Any, finishing_pass: FinishingPass) -> None:
        """VIDEO-13A: a Comfy finishing pass needs saved frames, its node and its model file."""

        if frames_output_fps(spec) is None:
            raise ValueError(
                f"The {finishing_pass.title} needs a workflow that saves its frames; '{spec.display_name}' "
                f"{spec.workflow_version} does not. Nothing was queued."
            )
        issues = configured_pass_issues(finishing_pass)
        if issues:
            raise ValueError(f"{pass_refusal(finishing_pass, issues)} Nothing was queued.")

    # ------------------------------------------------------------------ building

    def _other_shot_specs(self, spec: Any, plan: Mapping[str, Any]) -> list[Any]:
        """STORY-MIX: the workflows a mixed storyboard chain runs besides its first shot's, once each."""

        seen = {(spec.workflow_id, spec.workflow_version)}
        others: list[Any] = []
        for segment in plan.get("segments") or ():
            key = (str(segment.get("workflow_id")), str(segment.get("workflow_version")))
            if key not in seen:
                seen.add(key)
                others.append(self._workflow_registry.get(*key))
        return others

    def build_job(
        self,
        form_data: Mapping[str, Any],
        frozen: FrozenVideoInputs,
        *,
        learning_context: LearningJobContext | None = None,
        batch: Mapping[str, Any] | None = None,
        lineage: Mapping[str, Any] | None = None,
        sequence_plan: Mapping[str, Any] | None = None,
        lead_in_smoothed: Mapping[str, Any] | None = None,
    ) -> VideoWorkflowBuild:
        """Build one immutable NJR.

        ``batch`` (a ``stablenew.batch.v1`` descriptor) and ``lineage`` (trustworthy source
        job/artifact ids) are additive provenance supplied by a multi-source submission; omitted,
        the job is exactly what it always was."""

        form_data = form_with_frames_version(form_data)
        # A sequence plan was frozen by ``freeze_sequence_plan``, which already refused any segment
        # without its own (or an inherited) prompt, so the form-level prompt is not required again.
        self._require_valid(
            frozen.source_image_path,
            form_data,
            prompt_per_segment=sequence_plan is not None,
        )
        spec = self.spec_for(form_data)
        workflow_id = str(form_data.get("workflow_id") or "").strip()
        end_anchor_text = str(form_data.get("end_anchor_path") or "").strip()
        end_anchor_path = str(Path(end_anchor_text).expanduser()) if end_anchor_text else ""
        mid_anchor_paths = mid_anchor_list(form_data.get("mid_anchor_paths"))

        output_route = (
            str(form_data.get("output_route") or OUTPUT_ROUTE_REPROCESS).strip()
            or OUTPUT_ROUTE_REPROCESS
        )
        if output_route not in _DEFAULT_OUTPUT_ROUTES:
            output_route = OUTPUT_ROUTE_REPROCESS

        prompt = str(form_data.get("prompt") or "").strip()
        negative_prompt = self.resolved_negative_prompt(spec, form_data)
        form_with_defaults = {**form_data, "negative_prompt": negative_prompt}
        motion_profile = str(form_data.get("motion_profile") or "").strip()
        camera_intent = _normalize_camera_intent(form_data)
        controlnet = _normalize_controlnet(form_data)
        depth_input = _normalize_depth_input(form_data)
        output_dir = self._output_dir()
        continuity_link = _build_continuity_link(form_data)

        workflow_config: dict[str, Any] = {
            "enabled": True,
            "workflow_id": workflow_id,
            "workflow_version": spec.workflow_version,
            "backend_id": spec.backend_id,
            "prompt": prompt,
            "negative_prompt": negative_prompt,
            # Neutral, explicit execution intent (PR-VID-120 contract); the historical
            # stage-owned bridge is not needed for work compiled here.
            VIDEO_EXECUTION_KEY: build_video_execution_block(
                spec, {**form_with_defaults, "camera_intent": camera_intent}
            ),
        }
        declared_inputs = set(spec.declared_input_names)
        if "end_anchor" in declared_inputs:
            workflow_config["end_anchor_path"] = end_anchor_path
        if frozen.end_frame:
            # The prepared end image is what runs; its hash is verified again at dispatch.
            workflow_config["end_anchor_path"] = str(frozen.end_frame["prepared_path"])
            workflow_config["end_anchor_sha256"] = str(frozen.end_frame["prepared_sha256"])
        if "mid_anchors" in declared_inputs:
            workflow_config["mid_anchor_paths"] = mid_anchor_paths
        if "motion_profile" in declared_inputs:
            workflow_config["motion_profile"] = motion_profile
        if "camera_preset" in declared_inputs:
            workflow_config["camera_intent"] = camera_intent
        if any(name in declared_inputs for name in ("depth_map", "controlnet_model")):
            workflow_config["controlnet"] = controlnet
            workflow_config["depth_input"] = depth_input
        driving_provenance = dict(frozen.driving_video) if frozen.driving_video else None
        if driving_provenance is not None:
            workflow_config["pose_video_path"] = driving_provenance["path"]
            workflow_config["pose_video_sha256"] = driving_provenance["sha256"]
        preparation_record = (
            dict(frozen.motion_source_preparation) if frozen.motion_source_preparation else None
        )
        if preparation_record is not None:
            workflow_config["motion_source_preparation"] = preparation_record
        source_preparation = dict(frozen.source_preparation) if frozen.source_preparation else None
        if source_preparation is not None:
            workflow_config["source_preparation"] = source_preparation
        if requires_exact_motion(spec):
            self.verify_unchanged(frozen)
            workflow_config["reference_identity"] = {
                "original_path": frozen.source_image_path,
                "original_sha256": frozen.source_sha256,
                "prepared_path": frozen.prepared_source_path,
                "prepared_sha256": frozen.prepared_source_sha256,
            }
            workflow_config["workflow_identity"] = workflow_identity(spec)

        config: dict[str, Any] = {
            "video_workflow": workflow_config,
            "pipeline": {
                "output_route": output_route,
                "video_workflow_enabled": True,
            },
        }
        frozen_seed = frozen.seed if "seed" in declared_inputs else None
        if frozen_seed is not None:
            workflow_config["seed"] = frozen_seed
        frozen_frame_count: int | None = None
        length_policy = frame_count_policy(spec)
        if length_policy is not None:
            # Frozen at admission so the queued job, its artifact and any replay agree on length.
            frozen_frame_count = parse_frame_count(spec, form_data.get("frame_count"))
            workflow_config["frame_count"] = frozen_frame_count
            workflow_config["fps"] = length_policy["fps"]
        # Declared workflow controls (e.g. Animate-2 motion prompt / pose strength) are frozen
        # here, like seed and length; the compiler binds them to the exact graph inputs.
        frozen_controls = resolve_operator_controls(spec, form_data)
        if frozen_controls is not None:
            workflow_config["operator_controls"] = frozen_controls
        # WAN-LORA: the pinned helper LoRAs, frozen with their file identity.  Absent, the job is unchanged.
        helpers = resolve_helper_loras(spec, form_data.get(HELPER_LORAS_KEY))
        if helpers is not None:
            if sequence_plan is not None:
                check_sequence_helpers(sequence_plan, helpers)
            workflow_config[HELPER_LORAS_KEY] = helpers
        # VIDEO-LORA-LTX25: the chosen LTX-2 LoRA, frozen with its file's hash.  Absent, the job is unchanged.
        ltx_loras = resolve_ltx_loras(spec, form_data.get(LTX_LORAS_KEY))
        if ltx_loras is not None:
            if sequence_plan is not None:
                check_sequence_helpers(sequence_plan, ltx_loras, LTX_LORAS_KEY, "LTX LoRAs")
            workflow_config[LTX_LORAS_KEY] = ltx_loras
        # Optional RIFE smoothing of the finished clip (PR-VID-SMOOTH-302). An unsupported factor is refused here;
        # a missing runtime or frame rate only warns (the clip is then kept unsmoothed). Frozen as resolved values so
        # the queued job and any replay smooth the same way.
        # VID-FRAME: a sequence smooths its assembled cut (``cut_interpolation``), never a segment's clip.
        interpolation_key = "interpolation" if sequence_plan is None else "cut_interpolation"
        smoothing = normalize_interpolation_request(form_data.get(interpolation_key))
        frozen_interpolation: dict[str, Any] | None = None
        smoothing_warning: PolicyWarning | None = None
        subject = f"{spec.workflow_id}@{spec.workflow_version}"
        film = smoothing is not None and smoothing.method == FILM_METHOD
        if film:
            if sequence_plan is not None:
                raise ValueError(
                    "FILM interpolation applies to single clips. Choose RIFE for a sequence. Nothing was queued."
                )
            self._require_pass(spec, FILM_PASS)
        if smoothing is not None and not (
            frames_output_fps(spec) or (length_policy or {}).get("fps")
        ):
            smoothing_warning = smoothing_unavailable_warning(subject, rife_found=True)
            smoothing = None  # the rate RIFE would multiply is unknown: run without it
        if film and smoothing is not None:
            frozen_interpolation = {
                "enabled": True,
                "method": FILM_METHOD,
                "multiplier": smoothing.multiplier
                or default_rife_multiplier(frames_output_fps(spec) or 0),
                **frozen_pass(FILM_PASS),
            }
            workflow_config[interpolation_key] = frozen_interpolation
        elif smoothing is not None:
            resolved_executable = find_rife_executable(smoothing.executable_path)
            if resolved_executable is None:
                smoothing_warning = smoothing_unavailable_warning(subject, rife_found=False)
            source_fps = (length_policy or {}).get("fps")
            if sequence_plan is not None and sequence_plan.get("storyboard"):
                source_fps = sequence_plan["fps"]  # STORY-MIX: the cut's rate, not the first shot's
            frozen_interpolation = {
                "enabled": True,
                "multiplier": smoothing.multiplier
                or (default_rife_multiplier(source_fps) if source_fps else None),
                "executable_path": None
                if resolved_executable is None
                else str(resolved_executable),
                "model_dir": smoothing.model_dir,
            }
            if sequence_plan is not None and (sequence_plan.get("storyboard") or {}).get("lead_in"):
                # CONT-SMOOTH: a Continue take smooths only what it made; frozen so older jobs replay as queued.
                frozen_interpolation["scope"] = SMOOTH_SCOPE_NEW_SEGMENTS
                if lead_in_smoothed:
                    # The parent take's own smoothed movie, so the executor can reuse its frames for the lead-in.
                    frozen_interpolation["lead_in_smoothed"] = dict(lead_in_smoothed)
            workflow_config[interpolation_key] = frozen_interpolation
        finishing = self._freeze_finishing(
            spec,
            form_data,
            seed=frozen_seed,
            frame_count=frozen_frame_count,
            interpolation=frozen_interpolation,
            sequence=sequence_plan is not None,
        )
        if finishing is not None:
            workflow_config[FINISHING_KEY] = finishing
        if sequence_plan is not None:
            # One NJR, N sequential segments (PR-VID-SEQ-330-CORE): the plan was frozen at admission and the
            # runner executes it inside this single job.
            workflow_config["sequence_metadata"] = dict(sequence_plan)
        if continuity_link:
            config["metadata"] = {"continuity": dict(continuity_link)}

        extra_metadata = {
            "video_workflow": {
                "workflow_id": workflow_id,
                "workflow_version": spec.workflow_version,
                "display_name": spec.display_name,
                "backend_id": spec.backend_id,
                "governance_state": spec.governance_state,
                "experimental_opt_in": config["video_workflow"][VIDEO_EXECUTION_KEY][
                    EXPERIMENTAL_OPT_IN_FIELD
                ],
                "output_route": output_route,
            }
        }
        if "camera_intent" in workflow_config:
            extra_metadata["video_workflow"]["camera_intent"] = camera_intent
        if "controlnet" in workflow_config:
            extra_metadata["video_workflow"]["controlnet"] = controlnet
            extra_metadata["video_workflow"]["depth_input"] = depth_input
        if source_preparation:
            extra_metadata["video_workflow"]["source_preparation"] = dict(source_preparation)
            # VID-FRAME: how much of the source the chosen size cuts away (absent: the whole picture).
            source_size = source_preparation["source_dimensions"]
            target_size = source_preparation["target_dimensions"]
            cut = discarded_fraction(
                (source_size["width"], source_size["height"]),
                (target_size["width"], target_size["height"]),
            )
            if round(cut, 4) > 0:
                extra_metadata["video_workflow"]["source_crop_fraction"] = round(cut, 4)
        if frozen.end_frame:
            extra_metadata["video_workflow"]["end_frame"] = dict(frozen.end_frame)
        if frozen_seed is not None:
            extra_metadata["video_workflow"]["seed"] = frozen_seed
        if frozen_interpolation is not None:
            extra_metadata["video_workflow"]["interpolation"] = dict(frozen_interpolation)
        if frozen_controls is not None:
            extra_metadata["video_workflow"]["operator_controls"] = dict(frozen_controls)
        if helpers is not None:
            extra_metadata["video_workflow"][HELPER_LORAS_KEY] = deepcopy(helpers)
        if ltx_loras is not None:
            extra_metadata["video_workflow"][LTX_LORAS_KEY] = deepcopy(ltx_loras)
        if finishing is not None:
            extra_metadata["video_workflow"][FINISHING_KEY] = dict(finishing)
        if driving_provenance is not None:
            extra_metadata["video_workflow"]["pose_video"] = dict(driving_provenance)
        if frozen.library_asset:
            extra_metadata["video_workflow"]["motion_library_asset"] = dict(frozen.library_asset)
        if preparation_record is not None:
            extra_metadata["video_workflow"]["motion_source_preparation"] = {
                side: {key: preparation_record[side].get(key) for key in ("path", "sha256")}
                for side in ("original", "derived")
            } | {"settings": dict(preparation_record["settings"])}
            if is_aligned_record(preparation_record):
                align = preparation_record["alignment"]
                extra_metadata["video_workflow"]["motion_source_preparation"]["alignment"] = {
                    key: align.get(key)
                    for key in (
                        "transform_sha256",
                        "scale",
                        "translate_x",
                        "translate_y",
                        "mirror",
                        "temporal_plan_sha256",
                    )
                }
        alignment_result: dict[str, str] | None = None
        if driving_provenance is not None or preparation_record is not None:
            # ALIGN-DEFAULT: every job with a driving video says whether it was lined up, and if not, why.
            alignment_result = alignment_outcome(
                spec,
                preparation_record is not None and is_aligned_record(preparation_record),
                form_data.get(OUTCOME_FIELD),
            )
            extra_metadata["video_workflow"]["motion_alignment"] = alignment_result
        if frozen_frame_count is not None and length_policy is not None:
            extra_metadata["video_workflow"].update(
                frame_count=frozen_frame_count,
                fps=length_policy["fps"],
                approximate_seconds=approximate_seconds(frozen_frame_count, length_policy["fps"]),
            )
        # V1 (D5): the applied motion preset and the basis of each automatic choice, as provenance only. Admission and
        # replay never read it; the frozen length above is the one it records.
        intent_record = normalize_motion_intent_record(
            form_data.get(MOTION_INTENT_FIELD),
            frame_count=frozen_frame_count,
            fps=None if length_policy is None else length_policy["fps"],
        )
        if intent_record is not None:
            extra_metadata["video_workflow"][MOTION_INTENT_FIELD] = intent_record
        recipe_record = normalize_recipe_record(
            form_data.get(RECIPE_FIELD)
        )  # RECIPES-3: provenance only
        if recipe_record is not None:
            extra_metadata["video_workflow"][RECIPE_FIELD] = recipe_record
        if sequence_plan is not None:
            extra_metadata["video_workflow"]["sequence"] = {
                "sequence_id": sequence_plan.get("sequence_id"),
                "segments": len(sequence_plan.get("segments") or ()),
            }
        if continuity_link:
            extra_metadata["continuity_link"] = dict(continuity_link)
        acceptance = standing_record(
            workflow_id,
            *(
                segment.get("workflow_id")
                for segment in (sequence_plan or {}).get("segments") or ()
            ),
        )
        if acceptance is not None:
            extra_metadata[ATTESTATION_KEY] = acceptance
        # N1: the operator's Queue on a summary that showed these warnings accepts them.
        accepted = list(
            accepted_workflow_warnings(
                spec, opted_in=extra_metadata["video_workflow"]["experimental_opt_in"] is True
            )
        )
        if sequence_plan is not None and sequence_plan.get("storyboard"):
            for other in self._other_shot_specs(spec, sequence_plan):
                accepted.extend(accepted_workflow_warnings(other, opted_in=True))
        size = (source_preparation or {}).get("source_dimensions")
        if size:
            crop = source_crop_warning(spec, size["width"], size["height"])
            if crop is not None:
                accepted.append(crop)
            not_run = source_size_warning(spec, size["width"], size["height"])
            if not_run is not None:
                accepted.append(
                    not_run
                )  # LIM-VIDEO: a size not yet run on this workflow warns and runs
        if frozen.end_frame:
            end_size = frozen.end_frame["source_dimensions"]
            end_crop = end_frame_crop_warning(
                f"{spec.workflow_id}@{spec.workflow_version}",
                end_size["width"],
                end_size["height"],
                frozen.end_frame["target_dimensions"],
            )
            if end_crop is not None:
                accepted.append(end_crop)
        lengths = [frozen_frame_count or 0]
        lengths += [
            int(item.get("frame_count") or 0)
            for item in (sequence_plan or {}).get("segments") or ()
        ]
        too_long = length_not_run_warning(spec, max(lengths))
        if too_long is not None:
            accepted.append(too_long)
        if smoothing_warning is not None:
            accepted.append(smoothing_warning)
        if alignment_result is not None and alignment_result["outcome"] in FALLBACK_OUTCOMES:
            accepted.append(fallback_warning(**alignment_result))
        for finishing_pass, _block in requested_passes(
            {"finishing": finishing, "interpolation": frozen_interpolation}
        ):
            accepted.append(pass_warning(finishing_pass))
        if (finishing or {}).get("upscale", {}).get("pass_id") == UPSCALE_PASS_ID:
            # Warn, don't block (owner, 2026-11-28): a clip outside the memory estimate is said so, then queued.
            target = dict((source_preparation or {}).get("target_dimensions") or {})
            size_issue = upscale_size_issue(
                int(target.get("width") or 0),
                int(target.get("height") or 0),
                frozen_frame_count or 0,
            )
            accepted.append(upscale_warning(size_issue))
        if accepted:
            surface = str(form_data.get(WARNING_SURFACE_FIELD) or SURFACE_DESKTOP)
            extra_metadata = merge_accepted_warnings(extra_metadata, accepted, surface=surface)
        trusted_lineage = {
            key: str((lineage or {}).get(key) or "").strip()
            for key in ("source_job_id", "source_artifact_id")
        }
        if batch is not None:
            extra_metadata["batch"] = dict(batch)
        if sequence_plan is None or batch is not None or any(trusted_lineage.values()):
            # Every clip made from one picture records the picture's identity (LEARN-PAIR P1b: single clips too, not
            # only batches and hand-offs), so which picture a clip came from stays provable after the file moves.
            # Additive provenance: admission never reads it, and a stored job replays exactly as it was frozen.
            # A sequence keeps its own record (its source is not one picture), as before.
            identity: dict[str, Any] = {
                "original_path": frozen.source_image_path,
                "original_sha256": frozen.source_sha256,
                "prepared_path": frozen.prepared_source_path,
                "prepared_sha256": frozen.prepared_source_sha256,
                "preparation_policy": str((source_preparation or {}).get("policy") or "none"),
            }
            if frozen.picture_job_id:
                # The file's own claim, kept apart from ``source_job_id``: it invents no lineage or parent.
                identity["picture_job_id"] = frozen.picture_job_id
            parent_job = trusted_lineage["source_job_id"]
            parent_artifact = trusted_lineage["source_artifact_id"]
            if parent_job:
                identity["source_job_id"] = parent_job
                extra_metadata["parent_job_id"] = parent_job
            if parent_artifact:
                identity["source_artifact_id"] = parent_artifact
                extra_metadata["parent_artifact_id"] = parent_artifact
            extra_metadata["video_workflow"]["source_identity"] = identity
        # V1-2: a re-run with tweaks is a new NJR built here like any other, whose source is HISTORY_REPLAY lineage to
        # the finished job it came from, with a content-free variation marker (the edited field names only).
        rerun = normalize_rerun_lineage(form_data.get(RERUN_LINEAGE_FIELD))
        rerun_source: SourceDescriptor | None = None
        if rerun is not None:
            extra_metadata["parent_job_id"] = rerun["parent_job_id"]
            rerun_source = SourceDescriptor(
                kind=SourceKind.HISTORY_REPLAY,
                display_name="Video Workflow",
                parent_job_id=rerun["parent_job_id"],
                metadata={
                    "original_source_kind": rerun["original_source_kind"],
                    VARIATION_KEY: variation_marker(rerun),
                },
            )

        freeze_video_contract(
            workflow_config, extra_metadata["video_workflow"].get("source_identity") or {}
        )
        freeze_graph_pin(
            workflow_config, extra_metadata["video_workflow"].get("source_identity") or {}
        )
        njr = ReprocessJobBuilder().build_reprocess_job(
            input_image_paths=[frozen.prepared_source_path],
            stages=["video_workflow"],
            config=config,
            output_dir=output_dir,
            prompt=prompt,
            negative_prompt=negative_prompt,
            pack_name="Video Workflow",
            source="video_workflow",
            extra_metadata=extra_metadata,
            learning_context=learning_context,
            source_descriptor=rerun_source,
        )
        return VideoWorkflowBuild(
            njr=njr,
            seed=frozen_seed,
            frame_count=frozen_frame_count,
            source_preparation=source_preparation or {},
        )


__all__ = [
    "HASH_CHUNK_BYTES",
    "MOTION_SOURCE_BLOCKED_FIELD",
    "PREPARED_MOTION_SOURCE_FIELD",
    "FrozenVideoInputs",
    "SharedFrozenInputs",
    "VideoWorkflowBuild",
    "VideoWorkflowNjrBuilder",
    "sha256_file",
]
