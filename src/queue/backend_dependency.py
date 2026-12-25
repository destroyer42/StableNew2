# Subsystem: Queue
# Role: Pure, immutable classification of which runtime a queued job needs (PR-QUEUE-WEBUI-171).

"""Classify a queued job's runtime dependency from its frozen executable identity.

The answer is derived only from the immutable NJR (workload kind, enabled stages, explicit backend identity). It
never consults model names, GUI labels, the currently configured default backend, the filesystem or the network, and
it never mutates or recompiles a historical record. Work whose dependency cannot be established is
``unresolved_dependency`` and is held together with WebUI work, so a missing field can never bypass a required hold.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any

from src.image_backends.image_backend_types import (
    A1111_IMAGE_BACKEND_ID,
    COMFY_IMAGE_BACKEND_ID,
    DIFFUSERS_IMAGE_BACKEND_ID,
    FORGE_IMAGE_BACKEND_ID,
    resolve_image_backend_id,
)
from src.queue.serial_attempt import VIDEO_TARGET, chosen_worker, picture_bound, worker_of

_WEBUI_IMAGE_BACKENDS = frozenset({A1111_IMAGE_BACKEND_ID, FORGE_IMAGE_BACKEND_ID})
#: Image backends proven to run without the WebUI: frozen id -> (the stages it can execute, reason code). Each declares a
#: non-WebUI ``runtime_family`` and owns its runtime (StableNew's ComfyUI, or a contained worker process), so the runner
#: makes no WebUI request for it. SDXL, Klein, Qwen-Image and Ideogram 4.6 on ComfyUI are all stamped ``comfyui``;
#: Ideogram 4 is stamped ``diffusers``. An id that is not listed here stays unresolved, so it stays held.
_INDEPENDENT_IMAGE_BACKENDS: Mapping[str, tuple[frozenset[str], str]] = {
    # The frozen id covers the whole job: the runner sends every stage to ComfyUI or refuses the job, never to Forge.
    # A new picture, picture to picture, and the face and hand pass (its detectors run in StableNew on the CPU).
    # ComfyUI has no upscale stage.
    COMFY_IMAGE_BACKEND_ID: (frozenset({"txt2img", "img2img", "adetailer"}), "comfy_image"),
    DIFFUSERS_IMAGE_BACKEND_ID: (frozenset({"txt2img"}), "diffusers_image"),
}
_IMAGE_STAGES = frozenset({"txt2img", "img2img", "adetailer", "upscale"})
_VIDEO_EXECUTION_KEY = "video_execution"
SVD_NATIVE_BACKEND_ID = "svd_native"
COMFY_BACKEND_ID = "comfy"
MOVIE_ASSEMBLY_STAGE = "movie_assembly"
#: Stage types proven to execute without the GPU (PR-QUEUE-GPU-180). An entry requires a frozen-identity proof of
#: independence, never an inference from a missing field. ``movie_assembly`` (PR-VID-ASM-332) is the stage type itself:
#: its only handler runs FFmpeg on existing files with a software encoder (any other codec is refused by the frozen
#: spec, ``SOFTWARE_VIDEO_CODECS``) and never loads a model or a GPU runtime.
#: Every other stage an NJR can carry (image, generative video, training) uses the GPU, so a GPU device-loss
#: quarantine holds it.
_GPU_FREE_STAGES: frozenset[str] = frozenset({MOVIE_ASSEMBLY_STAGE})


class BackendDependency(str, Enum):
    REQUIRES_WEBUI = "requires_webui"
    INDEPENDENT_VIDEO = "independent_video"
    INDEPENDENT_IMAGE = "independent_image"
    #: Its worker is the Mac: no engine, model or graphics card of this PC has a part in it (FARM-2B).
    NOT_ON_THIS_PC = "not_on_this_pc"
    UNRESOLVED = "unresolved_dependency"


_INDEPENDENT = frozenset(
    {
        BackendDependency.INDEPENDENT_VIDEO,
        BackendDependency.INDEPENDENT_IMAGE,
        BackendDependency.NOT_ON_THIS_PC,
    }
)


@dataclass(frozen=True, slots=True)
class DependencyAssessment:
    dependency: BackendDependency
    #: Stable, content-free reason code.
    reason: str
    #: Every enabled stage is proven GPU-free. An ``INDEPENDENT_*`` job is independent of the WebUI, not of the GPU.
    gpu_free: bool = False
    #: The frozen WebUI-family image backend identity (``forge_webui`` / ``a1111_webui``) a ``REQUIRES_WEBUI`` image
    #: job executes on, from its record only. Empty for every other kind of work.
    webui_backend_id: str = ""

    @property
    def held_by_webui_outage(self) -> bool:
        """Whether an unavailable WebUI must keep this job queued (everything not proven independent)."""

        return self.dependency not in _INDEPENDENT

    @property
    def held_by_gpu_loss(self) -> bool:
        """Whether a loss of this PC's GPU must keep this job queued (all its work that is not proven GPU-free)."""

        return not self.gpu_free and self.dependency is not BackendDependency.NOT_ON_THIS_PC


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _video_block(config: Mapping[str, Any], stage: str) -> Mapping[str, Any]:
    return _mapping(_mapping(config.get(stage)).get(_VIDEO_EXECUTION_KEY))


def classify_frozen_identity(
    workload_kind: Any,
    enabled_stages: list[str],
    config: Mapping[str, Any],
    backend_options: Mapping[str, Any],
) -> DependencyAssessment:
    assessment = _classify_dependency(workload_kind, enabled_stages, config, backend_options)
    stages = set(enabled_stages)
    if stages and stages <= _GPU_FREE_STAGES:
        return replace(assessment, gpu_free=True)
    return assessment


def _classify_dependency(
    workload_kind: Any,
    enabled_stages: list[str],
    config: Mapping[str, Any],
    backend_options: Mapping[str, Any],
) -> DependencyAssessment:
    kind = str(getattr(workload_kind, "value", workload_kind) or "").strip().lower()
    stages = set(enabled_stages)
    unresolved = BackendDependency.UNRESOLVED
    if not kind or not stages:
        return DependencyAssessment(unresolved, "missing_workload_identity")
    if kind == "image":
        if not stages <= _IMAGE_STAGES:
            return DependencyAssessment(unresolved, "unsupported_image_stages")
        # Historical records without an explicit identity resolve exactly as they do at execution (A1111).
        backend_id = resolve_image_backend_id(backend_options)
        if backend_id in _WEBUI_IMAGE_BACKENDS:
            return DependencyAssessment(
                BackendDependency.REQUIRES_WEBUI, "webui_image_backend", webui_backend_id=backend_id
            )
        independent = _INDEPENDENT_IMAGE_BACKENDS.get(backend_id)
        if independent is None:
            return DependencyAssessment(unresolved, "unknown_image_backend")
        supported_stages, reason = independent
        if not stages <= supported_stages:
            return DependencyAssessment(unresolved, "unsupported_image_backend_stages")
        return DependencyAssessment(BackendDependency.INDEPENDENT_IMAGE, reason)
    if kind == "video":
        if "animatediff" in stages:
            # AnimateDiff execution is retired (refused at run time); a historical enabled stage is still never
            # assumed independent, so it is held like any other WebUI-dependent job until it is refused.
            return DependencyAssessment(
                BackendDependency.REQUIRES_WEBUI
                if stages == {"animatediff"}
                else unresolved,
                "animatediff_via_webui" if stages == {"animatediff"} else "mixed_video_stages",
            )
        if stages == {MOVIE_ASSEMBLY_STAGE}:
            # CPU-only FFmpeg assembly of existing outputs: needs neither the WebUI nor (above) the GPU.
            return DependencyAssessment(BackendDependency.INDEPENDENT_VIDEO, "movie_assembly")
        if stages == {"svd_native"}:
            backend = str(_video_block(config, "svd_native").get("backend_id") or "").strip()
            if not backend or backend == SVD_NATIVE_BACKEND_ID:
                return DependencyAssessment(BackendDependency.INDEPENDENT_VIDEO, "svd_native")
            return DependencyAssessment(unresolved, "svd_native_backend_unresolved")
        if stages == {"video_workflow"}:
            backend = str(_video_block(config, "video_workflow").get("backend_id") or "").strip()
            contract = _mapping(_video_block(config, "video_workflow").get("admission_contract"))
            if backend == COMFY_BACKEND_ID and _mapping(contract.get("target_policy")).get("mode") == "synthetic_fixture":
                return DependencyAssessment(BackendDependency.INDEPENDENT_VIDEO, "serial_fixture")
            if backend == COMFY_BACKEND_ID:
                return DependencyAssessment(BackendDependency.INDEPENDENT_VIDEO, "comfy_video_workflow")
            return DependencyAssessment(unresolved, "video_workflow_backend_unresolved")
        return DependencyAssessment(unresolved, "mixed_video_stages")
    # Training and anything unknown: no independence is assumed.
    return DependencyAssessment(unresolved, f"unverified_workload_{kind}")


def classify_record(record: Any) -> DependencyAssessment:
    """Classify an immutable ``NormalizedJobRecord`` without touching it."""

    if worker_of(record) == "mac":
        # Decided by the job's frozen worker alone, before its stages: the video pilot's look like this PC's.
        pilot = chosen_worker(record) == VIDEO_TARGET
        return DependencyAssessment(
            BackendDependency.NOT_ON_THIS_PC, "serial_video" if pilot else "serial_picture"
        )
    if picture_bound(record):
        # Nobody can read its worker. It is never taken for the Mac's, so this PC's graphics card holds still hold it.
        return DependencyAssessment(BackendDependency.INDEPENDENT_IMAGE, "serial_picture")
    workload = getattr(record, "workload", None)
    stages = [
        str(getattr(stage, "stage_type", "") or "")
        for stage in getattr(record, "stages", ()) or ()
        if getattr(stage, "enabled", False)
    ]
    return classify_frozen_identity(
        getattr(record, "workload_kind", None),
        stages,
        _mapping(getattr(workload, "config", None)),
        _mapping(getattr(workload, "backend_options", None)),
    )


def classify_snapshot(snapshot: Any) -> DependencyAssessment:
    """Classify a persisted NJR snapshot dict (``to_dict`` shape) when no record object is available."""

    data = _mapping(snapshot)
    data = _mapping(data.get("normalized_job")) or data
    workload = _mapping(data.get("workload"))
    stages = [
        str(_mapping(stage).get("stage_type") or "")
        for stage in data.get("stages") or ()
        if _mapping(stage).get("enabled", False)
    ]
    return classify_frozen_identity(
        data.get("workload_kind"),
        stages,
        _mapping(workload.get("config") or data.get("config")),
        _mapping(workload.get("backend_options") or data.get("backend_options")),
    )


def classify_job(job: Any) -> DependencyAssessment:
    """Classify a queue ``Job`` from its frozen NJR (record first, then persisted snapshot)."""

    record = getattr(job, "_normalized_record", None)
    if record is not None:
        return classify_record(record)
    snapshot = getattr(job, "snapshot", None)
    if isinstance(snapshot, Mapping) and snapshot:
        return classify_snapshot(snapshot)
    return DependencyAssessment(BackendDependency.UNRESOLVED, "no_frozen_record")


__all__ = [
    "BackendDependency",
    "DependencyAssessment",
    "classify_frozen_identity",
    "classify_job",
    "classify_record",
    "classify_snapshot",
]
