"""The live executor of the direct runner: one owned ComfyUI per arm, jobs through the app's canonical queue path.

``VideoWorkflowController -> NJR -> JobService -> PipelineRunner -> ComfyWorkflowVideoBackend``, in a scratch workspace under
``<workdir>/direct/<arm>``. Peaks are the queue runner's own ``resource_peaks``, as for the inbox arms. The two trial overrides
live only here: ``runtime_policy`` is merged into a private copy of the workflow registry, and ``launch.remove_flags`` is taken
out of the argv at process creation (the catalog and the app are unchanged). Only the ComfyUI this executor's manager launched
is ever stopped.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from tools.qualification.char_lib_cls1.run import RunRefused
from tools.qualification.limits_item5 import plan as plan_mod
from tools.qualification.limits_item5.results import _number, _peaks

PINNED_LOG_LINE = "Enabled pinned memory"


class LaunchArgs:
    """A ``ManagedProcess`` factory that drops the arm's ``remove_flags`` and records the argv really launched."""

    def __init__(self, remove: tuple[str, ...], factory: Callable[..., Any]) -> None:
        self.remove = remove
        self.factory = factory
        self.argv: tuple[str, ...] = ()

    def __call__(self, command: list[str], **kwargs: Any) -> Any:
        self.argv = tuple(part for part in command if part not in self.remove)
        return self.factory(list(self.argv), **kwargs)


def trial_manager(
    config: Any, remove: tuple[str, ...], factory: Callable[..., Any] | None = None
) -> Any:
    """A ``ComfyProcessManager`` whose child lacks ``remove``.

    The backend still sees the catalog's required flags as verified (that is the trial's override), while
    ``running_command`` is the real argv, which the attention-profile check compares with the server's own."""

    from src.utils.managed_process import ManagedProcess
    from src.video.comfy_process_manager import ComfyProcessManager

    launch = LaunchArgs(remove, factory or ManagedProcess)

    class _TrialManager(ComfyProcessManager):
        @property
        def running_command(self) -> tuple[str, ...]:
            return launch.argv if self.is_running() else ()

    return _TrialManager(config, process_factory=launch)


def trial_registry(spec: Mapping[str, Any]) -> Any:
    """The built-in workflow registry, with the arm's ``runtime_policy`` merged into its one workflow version."""

    from src.video.workflow_registry import WorkflowRegistry, build_builtin_workflow_specs

    wanted = (spec["workflow"], spec["version"])
    override = dict(spec.get("runtime_policy") or {})
    registry = WorkflowRegistry()
    for item in build_builtin_workflow_specs():
        if override and item.registry_key == wanted:
            defaults = dict(item.backend_defaults)
            defaults["runtime_policy"] = {**dict(defaults.get("runtime_policy") or {}), **override}
            item = replace(item, backend_defaults=defaults)
        registry.register(item)
    return registry


def submit_job(
    job_service: Any,
    output_dir: Path,
    spec: Mapping[str, Any],
    seed: int,
    source: str,
    *,
    attested: bool,
) -> str:
    """Queue one clip the way the batch inbox's form does, plus the licence confirmation where the arm needs it."""

    from src.controller.video_workflow_controller import VideoWorkflowController
    from src.video.licence_attestation import (
        ATTESTATION_KEY,
        attestation_record,
        declared_attestation,
    )

    fields = dict(spec["fields"])
    form: dict[str, Any] = {
        "workflow_id": spec["workflow"],
        "workflow_version": spec["version"],
        "experimental_opt_in": True,
        "prompt": fields.pop("prompt"),
        "frame_count": fields.pop("frames"),
        "seed": seed,
        **fields,
    }
    if spec.get("requires_attestation"):
        declared = declared_attestation(spec["workflow"])
        if not attested or declared is None:
            raise RunRefused(
                "this arm needs the operator's licence attestation (--attest-ltx-licence)"
            )
        form[ATTESTATION_KEY] = attestation_record(declared)
    app = SimpleNamespace(job_service=job_service, output_dir=str(output_dir))
    return VideoWorkflowController(app_controller=app).submit_video_workflow_job(
        source_image_path=Path(source), form_data=form
    )


def launch_config(arm_dir: Path) -> Any:
    """The operator's configured ComfyUI launch, with this arm's own log and autostart on. ``None`` when unconfigured."""

    from src.video.comfy_process_manager import build_default_comfy_process_config

    config = build_default_comfy_process_config()
    if config is None:
        return None
    return replace(config, autostart_enabled=True, log_path=arm_dir / "comfy.log")


class ArmStack:
    """One arm's scratch queue, runner and owned ComfyUI."""

    def __init__(self, arm_dir: Path, spec: Mapping[str, Any], config: Any) -> None:
        from src.queue.resource_peaks import ResourcePeakObserver
        from src.services.runtime_warm_hold import get_runtime_warm_hold
        from src.video.comfy_workflow_backend import ComfyWorkflowVideoBackend
        from src.video.video_backend_registry import VideoBackendRegistry
        from tools.acceptance import vid190_queue_recycling_acceptance as harness

        self.log_path = Path(config.log_path)
        self.output_dir = arm_dir / "output"
        self.warm_hold = get_runtime_warm_hold()
        self.manager = trial_manager(config, tuple(spec.get("launch", {}).get("remove_flags", ())))
        backends = VideoBackendRegistry()
        backends.register(
            ComfyWorkflowVideoBackend(
                workflow_registry=trial_registry(spec),
                process_manager=self.manager,
                base_url=config.base_url or "http://127.0.0.1:8188",
            )
        )
        self._harness = harness
        self._stack = harness._Stack()
        harness._build_stack(self._stack, arm_dir, video_backend_registry=backends)
        self.job_service = self._stack.service
        self.job_service.runner.set_resource_observer(ResourcePeakObserver())

    def run(self, job_id: str) -> dict[str, Any]:
        self.job_service.runner.run_once(self._stack.queue.get_job(job_id))
        done = self._stack.repository.get_job(job_id)
        if done is None:
            return {"status": "missing", "error": "the job is not in the repository", "result": {}}
        return {
            "status": done.status.value,
            "error": str(done.error_message or ""),
            "result": done.result or {},
        }

    def owned_pid(self) -> int | None:
        return self.manager.pid if self.manager.owns_process and self.manager.is_running() else None

    def log_text(self) -> str:
        return "".join(
            path.read_text(encoding="utf-8", errors="replace")
            for path in self.log_path.parent.glob(f"{self.log_path.name}*")
        )

    def close(self) -> None:
        """End the warm hold, stop the owned ComfyUI and close the scratch queue; raise if any of that failed."""

        errors: list[str] = []
        try:
            self.warm_hold.end(reason="limits-item5 arm finished")
            if self.manager.owns_process and not self.manager.stop():
                errors.append(f"the owned ComfyUI (pid {self.manager.pid}) did not stop")
        except Exception as exc:  # noqa: BLE001 - the queue is still closed below
            errors.append(f"{type(exc).__name__}: {exc}")
        errors += self._harness._teardown(self._stack)[1]
        if errors:
            raise RuntimeError("; ".join(errors))


class LiveExecutor:
    """Runs a direct arm's jobs on the real GPU. One ``ArmStack`` per arm, so cold then warm share the process."""

    def __init__(
        self,
        plan: Mapping[str, Any],
        *,
        workdir: Path,
        attested: bool = False,
        stack_factory: Callable[[Path, Mapping[str, Any], Any], Any] = ArmStack,
        config_factory: Callable[[Path], Any] = launch_config,
        submit: Callable[..., str] = submit_job,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.sources = dict(plan["bindings"]["sources"])
        self.workdir = Path(workdir)
        self.attested = attested
        self._stack_factory = stack_factory
        self._config_factory = config_factory
        self._submit = submit
        self._clock = clock
        self._stack: Any = None
        self._arm = ""
        self._cold_pid: int | None = None

    def check_ready(self, arm: str, spec: Mapping[str, Any]) -> None:
        """What would stop the arm before it starts, so a refusal never leaves a submitted-once marker."""

        source = self.sources.get(spec["source"], "")
        if not Path(source).is_file():
            raise RunRefused(
                f"arm {arm}: the source picture {source!r} is not a file; nothing was started"
            )
        config = self._config_factory(self.workdir / "direct" / arm)
        if config is None or not config.command:
            raise RunRefused(
                f"arm {arm}: no managed ComfyUI launch command is configured; nothing was started"
            )

    def run(self, arm: str, spec: Mapping[str, Any], run: plan_mod.Run) -> Mapping[str, Any]:
        if self._arm != arm:
            self.finish_arm()
            arm_dir = self.workdir / "direct" / arm
            arm_dir.mkdir(parents=True, exist_ok=True)
            self._stack = self._stack_factory(arm_dir, spec, self._config_factory(arm_dir))
            self._arm, self._cold_pid = arm, None
        stack = self._stack
        job_id = self._submit(
            stack.job_service,
            stack.output_dir,
            spec,
            run.seed,
            self.sources[spec["source"]],
            attested=self.attested,
        )
        started = self._clock()
        done = stack.run(job_id)
        wall = round(self._clock() - started, 1)
        peaks = _peaks(done["result"])
        status, error = done["status"], done["error"]
        problem = self._trial_problem(spec, run, stack) if status == "completed" else ""
        if problem:
            status, error = "failed", problem
        return {
            "status": status,
            "wall_seconds": wall,
            "peak_vram_mib": _number(peaks.get("peak_vram_mib")),
            "peak_ram_mib": _number(peaks.get("peak_ram_mib")),
            "error": error,
        }

    def _trial_problem(self, spec: Mapping[str, Any], run: plan_mod.Run, stack: Any) -> str:
        """Why a completed job did not measure what the arm is for, or ``""``."""

        if spec.get("launch", {}).get("remove_flags") and PINNED_LOG_LINE not in stack.log_text():
            return f"not measured: the ComfyUI log lacks {PINNED_LOG_LINE!r}"
        if spec.get("runtime_policy", {}).get("keep_warm_between_jobs_seconds"):
            pid = stack.owned_pid()
            if run.role == "cold":
                self._cold_pid = pid
            if pid is None or pid != self._cold_pid:
                return "not measured: the ComfyUI process was not kept warm between the runs"
        return ""

    def finish_arm(self) -> None:
        """Stop what this executor launched for the current arm. A no-op when there is none."""

        stack, self._stack, self._arm = self._stack, None, ""
        if stack is not None:
            stack.close()
