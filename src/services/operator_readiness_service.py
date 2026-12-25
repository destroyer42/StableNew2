"""Read-only operator readiness projection built from existing authorities."""

from __future__ import annotations

import os
import sys
import sysconfig
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Protocol

from src.ai_assist.status import (
    STATE_INTEGRITY_FAILED,
    STATE_READY,
    AiAssistStatus,
)
from src.ai_assist.status import (
    read_status as read_ai_assist_status,
)
from src.pipeline.video import resolve_ffmpeg_executable
from src.promptpacks.paths import resolve_prompt_pack_dir
from src.queue.job_history_store import INTERRUPTED_RESTART_ACTION_REQUIRED
from src.video.svd_capabilities import SVDPreflight, get_svd_preflight
from src.video.svd_config import SVDConfig
from src.video.svd_models import get_default_svd_cache_dir

# StableNew's application/native-SVD runtime is standard-GIL CPython 3.14.x only (PR-PY314-100).
SUPPORTED_PYTHON_MINOR = (3, 14)


class ProductSupportState(str, Enum):
    """Product-policy classification; this is not an execution authorization."""

    SUPPORTED = "supported"
    ADVANCED_OR_UNVERIFIED = "advanced_or_unverified"
    DEFERRED = "deferred"


class OperatorReadinessState(str, Enum):
    READY = "ready"
    ACTION_REQUIRED = "action_required"
    OPTIONAL = "optional"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ProductSupportSurface:
    id: str
    display_name: str
    state: ProductSupportState
    summary: str
    source: str


@dataclass(frozen=True)
class OperatorReadinessRecord:
    id: str
    display_name: str
    state: OperatorReadinessState
    summary: str
    blocking_reasons: tuple[str, ...]
    operator_actions: tuple[str, ...]
    source: str


@dataclass(frozen=True)
class OperatorReadinessSnapshot:
    support_surfaces: tuple[ProductSupportSurface, ...]
    records: tuple[OperatorReadinessRecord, ...]

    def support_for(self, surface_id: str) -> ProductSupportSurface | None:
        return next(
            (surface for surface in self.support_surfaces if surface.id == surface_id), None
        )

    def record_for(self, record_id: str) -> OperatorReadinessRecord | None:
        return next((record for record in self.records if record.id == record_id), None)


class _WebUIConnectionAuthority(Protocol):
    def get_state(self) -> Any: ...


PathProbe = Callable[[Path], tuple[bool, str | None]]
SVDPreflightProvider = Callable[..., SVDPreflight]


def product_support_surfaces() -> tuple[ProductSupportSurface, ...]:
    """Return deterministic product policy for currently visible operator surfaces."""

    return (
        ProductSupportSurface(
            id="a1111_still_image",
            display_name="Still-image create-to-replay (Forge)",
            state=ProductSupportState.SUPPORTED,
            summary="Accepted queue-first still-image journey through canonical artifacts and replay.",
            source="PR-MVP-060 accepted product state",
        ),
        ProductSupportSurface(
            id="native_svd_xt",
            display_name="Native Diffusers SVD XT selected-image-to-video",
            state=ProductSupportState.SUPPORTED,
            summary="Accepted queue-first native SVD XT journey through canonical artifacts and replay.",
            source="PR-MVP-070 accepted product state",
        ),
        ProductSupportSurface(
            id="prompt",
            display_name="Prompt",
            state=ProductSupportState.SUPPORTED,
            summary="PromptPack authoring is part of the accepted still-image journey.",
            source="PR-MVP-060 accepted product state",
        ),
        ProductSupportSurface(
            id="pipeline",
            display_name="Pipeline",
            state=ProductSupportState.SUPPORTED,
            summary="The accepted queue-first image journey is projected through Pipeline.",
            source="PR-MVP-060 accepted product state",
        ),
        ProductSupportSurface(
            id="svd",
            display_name="SVD Img2Vid",
            state=ProductSupportState.SUPPORTED,
            summary="The accepted native SVD XT selected-image-to-video journey.",
            source="PR-MVP-070 accepted product state",
        ),
        ProductSupportSurface(
            id="learning",
            display_name="Learning",
            state=ProductSupportState.ADVANCED_OR_UNVERIFIED,
            summary="Visible surface without a separately accepted MVP operator journey.",
            source="Current roadmap and visible-tab inventory",
        ),
        ProductSupportSurface(
            id="review",
            display_name="Review",
            state=ProductSupportState.ADVANCED_OR_UNVERIFIED,
            summary="Visible surface without a separately accepted MVP operator journey.",
            source="Current roadmap and visible-tab inventory",
        ),
        ProductSupportSurface(
            id="photo_optimize",
            display_name="Photo Optimize",
            state=ProductSupportState.ADVANCED_OR_UNVERIFIED,
            summary="Visible surface without a separately accepted MVP operator journey.",
            source="Current roadmap and visible-tab inventory",
        ),
        ProductSupportSurface(
            id="movie_clips",
            display_name="Movie Clips",
            state=ProductSupportState.ADVANCED_OR_UNVERIFIED,
            summary="Visible surface without a separately accepted MVP operator journey.",
            source="Current roadmap and visible-tab inventory",
        ),
        ProductSupportSurface(
            id="character_training",
            display_name="Character Training",
            state=ProductSupportState.ADVANCED_OR_UNVERIFIED,
            summary="Visible surface without a separately accepted MVP operator journey.",
            source="Current roadmap and visible-tab inventory",
        ),
        ProductSupportSurface(
            id="video_workflow",
            display_name="Video Workflow",
            state=ProductSupportState.ADVANCED_OR_UNVERIFIED,
            summary="Visible surface without a separately accepted MVP operator journey.",
            source="Current roadmap and visible-tab inventory",
        ),
    )


class OperatorReadinessService:
    """Read existing runtime authorities without starting, repairing, or submitting work."""

    def __init__(
        self,
        *,
        repository: Any | None = None,
        webui_connection: _WebUIConnectionAuthority | None = None,
        prompt_pack_dir_provider: Callable[[], Path] = resolve_prompt_pack_dir,
        output_dir_provider: Callable[[], Path] | None = None,
        svd_config_provider: Callable[[], SVDConfig] | None = None,
        svd_preflight_provider: SVDPreflightProvider = get_svd_preflight,
        ffmpeg_resolver: Callable[[], Path | None] = resolve_ffmpeg_executable,
        path_probe: PathProbe | None = None,
        python_version_provider: Callable[[], tuple[int, int, int]] | None = None,
        free_threaded_provider: Callable[[], bool] | None = None,
        jit_enabled_provider: Callable[[], bool] | None = None,
        webui_outage_provider: Callable[[], dict[str, Any] | None] | None = None,
        gpu_loss_provider: Callable[[], dict[str, Any] | None] | None = None,
        comfy_command_provider: Callable[[], tuple[str, ...]] | None = None,
        ai_assist_status_provider: Callable[[], AiAssistStatus] | None = None,
    ) -> None:
        self._repository = repository
        self._ai_assist_status_provider = ai_assist_status_provider or read_ai_assist_status
        self._webui_outage_provider = webui_outage_provider
        self._gpu_loss_provider = gpu_loss_provider
        self._comfy_command_provider = comfy_command_provider or configured_comfy_command
        self._webui_connection = webui_connection
        self._prompt_pack_dir_provider = prompt_pack_dir_provider
        self._output_dir_provider = output_dir_provider or (lambda: Path("output"))
        self._svd_config_provider = svd_config_provider or _accepted_svd_baseline_config
        self._svd_preflight_provider = svd_preflight_provider
        self._ffmpeg_resolver = ffmpeg_resolver
        self._path_probe = path_probe or _probe_directory
        self._python_version_provider = python_version_provider or _current_python_version
        self._free_threaded_provider = free_threaded_provider or _is_free_threaded_build
        self._jit_enabled_provider = jit_enabled_provider or _is_jit_enabled

    def collect(self, *, source_image_path: str | Path | None = None) -> OperatorReadinessSnapshot:
        """Collect a side-effect-free projection of existing authority state."""

        preflight = self._svd_preflight_provider(
            self._svd_config_provider(), source_image_path=source_image_path
        )
        gpu_record = self._gpu_device_record()
        return OperatorReadinessSnapshot(
            support_surfaces=product_support_surfaces(),
            records=(
                # An active GPU device-loss quarantine is the most urgent condition: it is listed first.
                *((gpu_record,) if gpu_record is not None else ()),
                self._python_runtime_record(),
                self._repository_record(),
                self._path_record(
                    record_id="promptpack_storage",
                    display_name="PromptPack storage",
                    path=self._prompt_pack_dir_provider(),
                    source="PromptPack path resolver",
                ),
                self._path_record(
                    record_id="output_storage",
                    display_name="Output storage",
                    path=self._output_dir_provider(),
                    source="Configured output-path provider",
                ),
                self._webui_record(),
                self._svd_runtime_record(preflight),
                self._svd_source_record(preflight),
                self._ffmpeg_record(),
                self._comfy_video_record(),
                self._ai_assist_record(),
                self._recovery_record(),
            ),
        )

    def bind_webui_connection(self, webui_connection: _WebUIConnectionAuthority | None) -> None:
        """Rebind to the application's existing WebUI authority without probing it."""

        self._webui_connection = webui_connection

    def _python_runtime_record(self) -> OperatorReadinessRecord:
        version = self._python_version_provider()
        major, minor, patch = (int(value) for value in version[:3])
        detected = f"Python {major}.{minor}.{patch}"
        if (major, minor) == SUPPORTED_PYTHON_MINOR and self._free_threaded_provider():
            return _action_record(
                "python_runtime",
                "Python runtime",
                "StableNew requires the standard-GIL Python 3.14 build.",
                (f"Detected {detected} free-threaded build; the free-threaded build is unsupported.",),
                ("Launch StableNew with the standard (GIL) Python 3.14 build, then refresh readiness.",),
                "sysconfig.Py_GIL_DISABLED",
            )
        if (major, minor) == SUPPORTED_PYTHON_MINOR and self._jit_enabled_provider():
            return _action_record(
                "python_runtime",
                "Python runtime",
                "StableNew does not support the experimental Python JIT.",
                (f"Detected {detected} with the experimental JIT enabled (PYTHON_JIT).",),
                ("Unset PYTHON_JIT (or set it to 0) and relaunch StableNew, then refresh readiness.",),
                "sys._jit",
            )
        if (major, minor) == SUPPORTED_PYTHON_MINOR:
            return OperatorReadinessRecord(
                id="python_runtime",
                display_name="Python runtime",
                state=OperatorReadinessState.READY,
                summary=f"{detected} is the supported Python 3.14 runtime.",
                blocking_reasons=(),
                operator_actions=(),
                source="sys.version_info",
            )
        return _action_record(
            "python_runtime",
            "Python runtime",
            "StableNew requires Python 3.14.",
            (f"Detected {detected}; required Python 3.14.x.",),
            ("Launch StableNew with a Python 3.14 environment, then refresh readiness.",),
            "sys.version_info",
        )

    def _repository_record(self) -> OperatorReadinessRecord:
        if self._repository is None:
            return _unknown_record(
                "job_storage",
                "Job storage",
                "JobRepository was not supplied to the readiness projection.",
                "JobRepository / SQLite authority",
            )
        try:
            count = int(self._repository.count())
        except Exception as exc:
            return _action_record(
                "job_storage",
                "Job storage",
                "SQLite job storage could not be read.",
                (str(exc),),
                ("Review the JobRepository/SQLite diagnostics before submitting work.",),
                "JobRepository / SQLite authority",
            )
        return OperatorReadinessRecord(
            id="job_storage",
            display_name="Job storage",
            state=OperatorReadinessState.READY,
            summary=f"SQLite job storage is reachable ({count} persisted job{'s' if count != 1 else ''}).",
            blocking_reasons=(),
            operator_actions=(),
            source="JobRepository / SQLite authority",
        )

    def _path_record(
        self,
        *,
        record_id: str,
        display_name: str,
        path: str | Path,
        source: str,
    ) -> OperatorReadinessRecord:
        resolved = Path(path).expanduser().resolve(strict=False)
        ready, reason = self._path_probe(resolved)
        if ready:
            return OperatorReadinessRecord(
                id=record_id,
                display_name=display_name,
                state=OperatorReadinessState.READY,
                summary=f"{display_name} is readable and writable at '{resolved}'.",
                blocking_reasons=(),
                operator_actions=(),
                source=source,
            )
        detail = reason or f"'{resolved}' is unavailable."
        return _action_record(
            record_id,
            display_name,
            f"{display_name} is not ready at '{resolved}'.",
            (detail,),
            (f"Create or select a readable, writable {display_name.lower()} location.",),
            source,
        )

    def _gpu_device_record(self) -> OperatorReadinessRecord | None:
        """The GPU device-loss quarantine (PR-QUEUE-GPU-180), only while one is active.

        Independent of the WebUI record by design: a healthy WebUI endpoint is a different subject and never
        clears or softens a confirmed GPU loss.
        """

        provider = self._gpu_loss_provider
        if provider is None:
            return None
        try:
            gpu = provider()
        except Exception:
            return None
        if not isinstance(gpu, dict) or gpu.get("status") != "quarantined":
            return None
        trigger = gpu.get("trigger") if isinstance(gpu.get("trigger"), dict) else {}
        host = gpu.get("host_evidence") if isinstance(gpu.get("host_evidence"), dict) else {}
        refusal = gpu.get("last_release_refusal") if isinstance(gpu.get("last_release_refusal"), dict) else None
        reasons = [
            f"Incident {gpu.get('incident_id')}: {gpu.get('evidence_class')} "
            f"(host GPU query: {host.get('reason') or 'unavailable'}; "
            f"first failed job {trigger.get('job_id') or 'unknown'}, stage {trigger.get('stage') or 'unknown'}).",
            f"{int(gpu.get('held_gpu_jobs') or 0)} GPU job(s) are held in the queue, unchanged and in their "
            "original order. Previously failed jobs are not retried.",
            "Release requires positive host GPU evidence and your explicit confirmation; "
            "a reboot or a responsive WebUI alone does not release it.",
        ]
        if refusal is not None:
            reasons.append(f"Last release attempt was refused: {gpu_release_message(refusal)}")
        if gpu.get("persisted") is False:
            reasons.append("The quarantine could not be saved and will not survive an application restart.")
        return _action_record(
            "gpu_device",
            "GPU device",
            "GPU device loss was confirmed on this PC; its GPU jobs stay queued until the GPU has recovered and you confirm it.",
            tuple(reasons),
            tuple(str(step) for step in gpu.get("recovery_steps") or ()),
            "GpuLossCoordinator",
        )

    def _webui_outage(self) -> dict[str, Any] | None:
        """The queue's WebUI outage projection (PR-QUEUE-WEBUI-171), only while it is not healthy."""

        provider = self._webui_outage_provider
        if provider is None:
            return None
        try:
            snapshot = provider()
        except Exception:
            return None
        if isinstance(snapshot, dict) and snapshot.get("status") not in (None, "healthy"):
            return snapshot
        return None

    def _running_webui_jobs(self) -> int:
        """WebUI jobs the queue already claimed (RUNNING): a hold never governs them, so they are reported apart."""

        provider = self._webui_outage_provider
        try:
            snapshot = provider() if provider is not None else None
            return int(snapshot.get("running_webui_jobs") or 0) if isinstance(snapshot, dict) else 0
        except (AttributeError, TypeError, ValueError, RuntimeError):
            return 0

    def _webui_record(self) -> OperatorReadinessRecord:
        outage = self._webui_outage()
        running = self._running_webui_jobs()
        claimed = (
            f"{running} WebUI job(s) were claimed before the outage was confirmed and are still RUNNING, not held; "
            "each returns to the queue only if nothing was dispatched, otherwise it fails with its evidence."
        )
        if outage is not None and outage.get("start_not_needed") is True:
            return OperatorReadinessRecord(
                id="webui",
                display_name="Forge (WebUI)",
                state=OperatorReadinessState.OPTIONAL,
                summary=str(outage.get("message") or "Forge is off because no job needs it yet."),
                blocking_reasons=(),
                operator_actions=(),
                source="WebUIOutageCoordinator",
            )
        if outage is not None:
            held = int(outage.get("held_webui_jobs") or 0)
            independent = int(outage.get("independent_jobs_eligible") or 0)
            reasons = (
                str(outage.get("message") or "WebUI dispatch is held."),
                f"{held} WebUI job(s) held in the queue; {independent} independent job(s) still eligible.",
                *((claimed,) if running else ()),
                f"Recovery attempts: {int(outage.get('recovery_attempts') or 0)}; "
                f"last result: {outage.get('last_recovery_result') or 'none'}.",
            )
            # Only work that runs without the WebUI: never send the operator to start it.
            unneeded = not held and not running and "no waiting job needs it" in reasons[0]
            headline = (
                "WebUI is not ready, and no waiting job needs it."
                if unneeded
                else "WebUI dispatch is held. No queued job is held yet; the job already claimed is RUNNING and ends as its failure evidence decides."
                if running and not held
                else "WebUI jobs are held in the queue; they stay queued and run once WebUI is verified ready."
            )
            return _action_record(
                "webui",
                "Forge (WebUI)",
                headline,
                reasons,
                ()
                if unneeded
                else ("Use the existing WebUI Launch or Retry controls, then refresh readiness.",),
                "WebUIOutageCoordinator",
            )
        if self._webui_connection is None:
            return _unknown_record(
                "webui",
                "Forge (WebUI)",
                "WebUI connection authority was not supplied to the readiness projection.",
                "WebUIConnectionController",
            )
        state = _state_value(self._webui_connection.get_state())
        if state == "ready":
            return OperatorReadinessRecord(
                id="webui",
                display_name="Forge (WebUI)",
                state=OperatorReadinessState.READY,
                summary="WebUI connection authority reports READY.",
                blocking_reasons=(),
                operator_actions=(),
                source="WebUIConnectionController",
            )
        detail = getattr(self._webui_connection, "last_readiness_error", None)
        reason = str(detail or f"WebUI connection authority reports '{state or 'unknown'}'.")
        pending = (
            (
                f"{running} WebUI job(s) already claimed are RUNNING while WebUI is not ready; no hold is in force "
                "until the failure is classified, then each returns to the queue (only if nothing was dispatched) "
                "or fails with its evidence.",
            )
            if running
            else ()
        )
        return _action_record(
            "webui",
            "Forge (WebUI)",
            "WebUI is not ready for the supported still-image path.",
            (reason, *pending),
            ("Use the existing WebUI connection controls, then refresh readiness.",),
            "WebUIConnectionController",
        )

    def _svd_runtime_record(self, preflight: SVDPreflight) -> OperatorReadinessRecord:
        blockers = _svd_runtime_blockers(preflight)
        if not blockers:
            return OperatorReadinessRecord(
                id="native_svd_runtime",
                display_name="Native SVD XT runtime",
                state=OperatorReadinessState.READY,
                summary=preflight.core_summary,
                blocking_reasons=(),
                operator_actions=(),
                source="get_svd_preflight / SVDPreflight",
            )
        actions = [
            "Review Native SVD preflight details and correct the listed runtime prerequisite."
        ]
        if preflight.local_files_only and not preflight.model_cached:
            actions.insert(
                0, "Place the supported SVD XT model in the configured local cache, then refresh."
            )
        return _action_record(
            "native_svd_runtime",
            "Native SVD XT runtime",
            "Native SVD XT runtime is not ready.",
            blockers,
            tuple(actions),
            "get_svd_preflight / SVDPreflight",
        )

    def _svd_source_record(self, preflight: SVDPreflight) -> OperatorReadinessRecord:
        if preflight.source_image_path is None:
            return OperatorReadinessRecord(
                id="svd_source_image",
                display_name="SVD source image",
                state=OperatorReadinessState.OPTIONAL,
                summary="Select a source image when creating a native SVD XT job.",
                blocking_reasons=(),
                operator_actions=("Select a source image to submit a video job.",),
                source="get_svd_preflight / SVDPreflight",
            )
        if preflight.source_image_valid:
            return OperatorReadinessRecord(
                id="svd_source_image",
                display_name="SVD source image",
                state=OperatorReadinessState.READY,
                summary="Selected source image passed SVD admission.",
                blocking_reasons=(),
                operator_actions=(),
                source="get_svd_preflight / SVDPreflight",
            )
        blockers = tuple(
            reason
            for reason in preflight.blocking_reasons
            if reason.startswith("Invalid SVD source image:")
        )
        return _action_record(
            "svd_source_image",
            "SVD source image",
            "Selected source image is not admissible for SVD.",
            blockers or ("Selected source image did not pass SVD admission.",),
            ("Select a valid source image to submit a video job.",),
            "get_svd_preflight / SVDPreflight",
        )

    def _ffmpeg_record(self) -> OperatorReadinessRecord:
        executable = self._ffmpeg_resolver()
        if executable is not None:
            return OperatorReadinessRecord(
                id="ffmpeg",
                display_name="FFmpeg video export",
                state=OperatorReadinessState.READY,
                summary=f"FFmpeg executable resolves to '{executable}'.",
                blocking_reasons=(),
                operator_actions=(),
                source="resolve_ffmpeg_executable",
            )
        return _action_record(
            "ffmpeg",
            "FFmpeg video export",
            "FFmpeg executable could not be resolved for MP4 export.",
            ("No FFmpeg executable was found by the existing resolver.",),
            ("Configure STABLENEW_FFMPEG_PATH or install FFmpeg on PATH, then refresh.",),
            "resolve_ffmpeg_executable",
        )

    def _comfy_video_record(self) -> OperatorReadinessRecord:
        """Static view of the ComfyUI launch command; the per-workflow gates are on the Video Workflow tab.

        Never probes the endpoint, starts ComfyUI or reads a model: it only classifies the configured command."""

        command = self._comfy_command_provider()
        if not command:
            return OperatorReadinessRecord(
                id="comfy_video_runtime",
                display_name="ComfyUI video workflows",
                state=OperatorReadinessState.OPTIONAL,
                summary="No ComfyUI launch command is configured; Video Workflow jobs need one.",
                blocking_reasons=(),
                operator_actions=(
                    "Open Engine Settings > Video runtime (ComfyUI) and choose the managed install.",
                ),
                source="comfy launch configuration",
            )
        return OperatorReadinessRecord(
            id="comfy_video_runtime",
            display_name="ComfyUI video workflows",
            state=OperatorReadinessState.READY,
            summary=(
                "A ComfyUI launch command is configured. The launch flags, nodes, model files and "
                "resources each workflow needs are checked on the Video Workflow tab before you queue."
            ),
            blocking_reasons=(),
            operator_actions=(),
            source="comfy launch configuration",
        )

    def _ai_assist_record(self) -> OperatorReadinessRecord:
        """Static view of the optional Offline AI Assist installation. Never hashes, spawns or runs anything."""

        try:
            status = self._ai_assist_status_provider()
        except Exception as exc:  # noqa: BLE001 - a broken optional feature must not break the readiness window
            return _unknown_record(
                "ai_assist",
                "Offline AI Assist",
                f"The Offline AI Assist status could not be read ({type(exc).__name__}).",
                "AI assist installation status",
            )
        if status.remote_state:
            return self._remote_ai_assist_record(status)
        if status.state == STATE_READY:
            state = OperatorReadinessState.READY
        elif status.state == STATE_INTEGRITY_FAILED:
            state = OperatorReadinessState.ACTION_REQUIRED
        else:
            state = OperatorReadinessState.OPTIONAL
        egress = (
            "Outbound firewall restriction: attested by the operator, not verified by StableNew."
            if status.egress == "attested"
            else "Outbound firewall restriction: not attested."
        )
        last = f" Last request outcome: {status.last_outcome}." if status.last_outcome else ""
        return OperatorReadinessRecord(
            id="ai_assist",
            display_name="Offline AI Assist",
            state=state,
            summary=f"{status.summary} {egress}{last}",
            blocking_reasons=status.blockers if state is OperatorReadinessState.ACTION_REQUIRED else (),
            operator_actions=status.actions,
            source="AI assist installation status",
        )

    @staticmethod
    def _remote_ai_assist_record(status: AiAssistStatus) -> OperatorReadinessRecord:
        remote = status.remote_state
        summary = status.summary
        actions: tuple[str, ...]
        if remote in ("remote_ready", "remote_restored", "remote_running"):
            state = OperatorReadinessState.READY
            summary += " Remote Preview: unqualified model."
            actions = ()
        elif remote == "remote_untrusted":
            state = OperatorReadinessState.ACTION_REQUIRED
            actions = (
                "Verify the SSH tunnel, configured runtime and model digest, then reapprove Remote Preview.",
            )
        elif remote in ("remote_unavailable", "local_fallback") and status.local_fallback_ready:
            state = OperatorReadinessState.READY
            actions = ()
        elif remote in ("remote_unavailable", "remote_error"):
            state = OperatorReadinessState.ACTION_REQUIRED
            summary += " No eligible provider is ready."
            actions = ("Check the operator-managed SSH tunnel and local Preview prerequisites.",)
        else:
            state = OperatorReadinessState.OPTIONAL
            actions = ()
        return OperatorReadinessRecord(
            id="ai_assist",
            display_name="AI Assist",
            state=state,
            summary=summary,
            blocking_reasons=(summary,) if state is OperatorReadinessState.ACTION_REQUIRED else (),
            operator_actions=actions,
            source="AI Assist provider readiness",
        )

    def _recovery_record(self) -> OperatorReadinessRecord:
        if self._repository is None:
            return _unknown_record(
                "queue_recovery",
                "Persisted queue recovery",
                "JobRepository was not supplied to inspect persisted recovery metadata.",
                "JobRepository execution_metadata",
            )
        try:
            recovered = self._repository.count_jobs_with_last_control_action(
                "restart_interrupted_action_required"
            )
        except Exception as exc:
            return _unknown_record(
                "queue_recovery",
                "Persisted queue recovery",
                f"Persisted recovery metadata could not be read: {exc}",
                "JobRepository execution_metadata",
            )
        if recovered:
            summary = (
                f"{recovered} interrupted job"
                f"{' requires' if recovered == 1 else 's require'} operator review."
            )
            state = OperatorReadinessState.ACTION_REQUIRED
        else:
            summary = "No interrupted-restart action-required records are currently present."
            state = OperatorReadinessState.OPTIONAL
        return OperatorReadinessRecord(
            id="queue_recovery",
            display_name="Persisted queue recovery",
            state=state,
            summary=summary,
            blocking_reasons=(INTERRUPTED_RESTART_ACTION_REQUIRED,) if recovered else (),
            operator_actions=(
                "Inspect available artifacts/backend state, then use Replay Job intentionally.",
            )
            if recovered
            else (),
            source="JobRepository execution_metadata",
        )


_GPU_RELEASE_MESSAGES = {
    "released": "GPU jobs are released and will run in their original order.",
    "not_quarantined": "No GPU device-loss quarantine is active.",
    "operator_confirmation_required": "Explicit operator confirmation is required.",
    "incident_mismatch": "The quarantine changed since the confirmation was requested; review it and retry.",
    "no_positive_recovery_evidence": (
        "The GPU does not yet enumerate correctly on the host. Recover the GPU (a lost GPU needs a system "
        "reboot) and retry."
    ),
    "release_not_durable": "The release could not be saved; the quarantine stays in force.",
}


def gpu_release_message(result: dict[str, Any] | None) -> str:
    """Toolkit-neutral operator wording for a GPU quarantine release outcome (code -> sentence)."""

    code = str((result or {}).get("reason") or "")
    return _GPU_RELEASE_MESSAGES.get(code, "The release was not performed.")


def _accepted_svd_baseline_config() -> SVDConfig:
    """Return the accepted baseline only for read-only SVD preflight projection."""

    return SVDConfig.from_dict(
        {
            "preprocess": {"resize_mode": "center_crop"},
            "inference": {
                "num_frames": 14,
                "fps": 7,
                "motion_bucket_id": 48,
                "noise_aug_strength": 0.01,
                "decode_chunk_size": 2,
                "num_inference_steps": 25,
                "local_files_only": True,
                "cache_dir": str(get_default_svd_cache_dir()),
            },
            "output": {"output_format": "mp4", "save_frames": False, "save_preview_image": True},
        }
    )


def _is_free_threaded_build() -> bool:
    return bool(sysconfig.get_config_var("Py_GIL_DISABLED"))


def _is_jit_enabled() -> bool:
    jit = getattr(sys, "_jit", None)
    return bool(jit is not None and jit.is_enabled())


def _current_python_version() -> tuple[int, int, int]:
    version = sys.version_info
    return (int(version.major), int(version.minor), int(version.micro))


def _probe_directory(path: Path) -> tuple[bool, str | None]:
    if not path.exists():
        return False, f"Directory does not exist: '{path}'."
    if not path.is_dir():
        return False, f"Path is not a directory: '{path}'."
    if not os.access(path, os.R_OK):
        return False, f"Directory is not readable: '{path}'."
    if not os.access(path, os.W_OK):
        return False, f"Directory is not writable: '{path}'."
    return True, None


def _svd_runtime_blockers(preflight: SVDPreflight) -> tuple[str, ...]:
    if preflight.source_image_path is None:
        return tuple(
            reason for reason in preflight.blocking_reasons if reason != "Select a source image."
        )
    if preflight.source_image_valid is False:
        return tuple(
            reason
            for reason in preflight.blocking_reasons
            if not reason.startswith("Invalid SVD source image:")
        )
    return preflight.blocking_reasons


def _state_value(state: Any) -> str:
    value = getattr(state, "value", state)
    return str(value or "").strip().lower()


def configured_comfy_command(config_manager: Any = None) -> tuple[str, ...]:
    """The ComfyUI launch command in the given (or the default) settings; read-only."""

    from src.video.comfy_process_manager import build_default_comfy_process_config

    config = build_default_comfy_process_config(config_manager)
    return tuple(getattr(config, "command", None) or ())


def _action_record(
    record_id: str,
    display_name: str,
    summary: str,
    blockers: tuple[str, ...],
    actions: tuple[str, ...],
    source: str,
) -> OperatorReadinessRecord:
    return OperatorReadinessRecord(
        id=record_id,
        display_name=display_name,
        state=OperatorReadinessState.ACTION_REQUIRED,
        summary=summary,
        blocking_reasons=blockers,
        operator_actions=actions,
        source=source,
    )


def _unknown_record(
    record_id: str, display_name: str, summary: str, source: str
) -> OperatorReadinessRecord:
    return OperatorReadinessRecord(
        id=record_id,
        display_name=display_name,
        state=OperatorReadinessState.UNKNOWN,
        summary=summary,
        blocking_reasons=(),
        operator_actions=(),
        source=source,
    )


__all__ = [
    "OperatorReadinessRecord",
    "OperatorReadinessService",
    "OperatorReadinessSnapshot",
    "OperatorReadinessState",
    "ProductSupportState",
    "ProductSupportSurface",
    "gpu_release_message",
    "product_support_surfaces",
]
