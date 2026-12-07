"""Run one arm on the canonical path, behind the guards that keep the screen off a busy PC.

``JobService.submit_njrs`` (one atomic batch) -> the arm's own SQLite queue -> the single-node runner -> ``PipelineRunner.
run_njr``. An arm is submitted once (``submitted.json`` is written first). Time, peak VRAM and the host-RAM low are recorded,
never a stop; the run stops only on an error, a crash, device loss or the job timeout. Nothing here closes, kills or restarts
anything: the guards only refuse, and the managed Forge is started and stopped only through ``WebUIProcessManager``.
Consecutive arms with the same requirements share one Forge (``ForgeSession``).
"""

from __future__ import annotations

import socket
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.char_lib_cls1 import plan as plan_mod
from tools.qualification.zimage_img2img.run import outcome

#: The single-instance port the app holds while it runs (``src/utils/single_instance.py``).
APP_PORT = 47631
JOB_TIMEOUT_SECONDS = 900.0
DEVICE_LOSS = (
    "device lost",
    "cuda error",
    "illegal memory access",
    "unspecified launch failure",
    "gpu is lost",
)


class RunRefused(Exception):
    """The run is refused before anything starts (the app or a Forge is up, the arm already ran, a digest differs)."""


def port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _default_app_running() -> bool:
    return port_open("127.0.0.1", APP_PORT)


def _default_forge_listening() -> str | None:
    """The managed Forge's endpoint when something already listens there (an app-owned or an unowned Forge), else ``None``."""

    from urllib.parse import urlparse

    from src.api.webui_process_manager import build_default_webui_process_config

    config = build_default_webui_process_config()
    if config is None:
        raise RunRefused("the managed Forge is not configured; nothing was started")
    endpoint = str(config.base_url).rstrip("/")
    parsed = urlparse(endpoint)
    return endpoint if port_open(parsed.hostname or "127.0.0.1", parsed.port or 80) else None


@dataclass
class Guards:
    """What must be quiet before the first runtime starts. Both probes are injectable (tests; no socket)."""

    app_running: Callable[[], bool] = _default_app_running
    forge_listening: Callable[[], str | None] = _default_forge_listening

    def check(self) -> None:
        if self.app_running():
            raise RunRefused(
                f"StableNew is running (port {APP_PORT}). Close it (normal close, empty queue), then run this again; "
                "nothing was started."
            )
        endpoint = self.forge_listening()
        if endpoint:
            raise RunRefused(
                f"something already listens at the managed Forge endpoint {endpoint} (an unowned Forge, or the app's). "
                "This harness never adopts or kills a runtime; stop it yourself first. Nothing was started."
            )


@dataclass
class ArmRun:
    arm: str
    rows: list[dict[str, Any]] = field(default_factory=list)
    complete: bool = False

    @property
    def device_lost(self) -> bool:
        return any(
            marker in str(row.get("error") or "").lower()
            for row in self.rows
            for marker in DEVICE_LOSS
        )


def run_arm(
    workspace: Any,
    arm: str,
    pairs: Sequence[tuple[plan_mod.Job, Any]],
    descriptions: Mapping[str, Mapping[str, Any]],
    *,
    plan_sha: str,
    intent_sha: str,
    size: Sequence[int],
    stack_factory: Callable[[Path, Path], Any],
    sampler: Any = None,
    timeout_seconds: float = JOB_TIMEOUT_SECONDS,
    folder: Path | None = None,
    forge: str | None = None,
) -> ArmRun:
    """Submit the arm's records once and wait for each. ``descriptions`` maps job id to its plan row.

    ``folder`` is where the run is kept (default: the arm's own folder). A retry of the pictures that did not complete names its
    own ``retry-<n>`` folder, so the first run's folder is never written again. ``forge`` (``"started"`` or ``"reused"``) is
    kept in ``results.json``: on a reused Forge the VRAM baseline may carry over from the arm before.
    """

    from src.controller.submission_policy_v26 import SubmissionPolicy
    from tools.acceptance.img_forge_100_acceptance import _await_terminal

    folder = folder if folder is not None else workspace.arm_dir(arm)
    marker = folder / "submitted.json"
    if marker.exists():
        raise FileExistsError(f"{folder} already holds a run; an arm is never submitted twice")
    folder.mkdir(parents=True, exist_ok=True)
    records = [record for _job, record in pairs]
    atomic_write_json(
        folder / "plan.json",
        {
            "plan_sha256": plan_sha,
            "intent_sha256": intent_sha,
            "jobs": [descriptions[job.job_id] for job, _record in pairs],
        },
        indent=1,
    )
    result = ArmRun(arm)
    document: dict[str, Any] = {"complete": False, "jobs": result.rows, "peaks": None}
    if forge is not None:
        document["forge"] = forge

    def save() -> None:
        atomic_write_json(folder / "results.json", document, indent=1)

    stack = stack_factory(folder / "state", folder / "output")
    try:
        if sampler is not None:
            sampler.__enter__()
        atomic_write_json(marker, {"job_ids": [r.job_id for r in records]}, indent=1)
        stack.service.submit_njrs(records, SubmissionPolicy(start_when_idle=True))
        for job, record in pairs:
            entry = _await_terminal(stack.repository, record.job_id, timeout_seconds)
            description = descriptions[job.job_id]
            result.rows.append({**description, **outcome(entry, size)})
            save()
        result.complete = document["complete"] = True
    finally:
        if sampler is not None:
            sampler.__exit__(None, None, None)
            peaks = getattr(sampler, "peaks", None)
            document["peaks"] = peaks.as_dict() if peaks is not None else None
        save()
        stack.service.stop()
        stack.repository.close()
    return result


def model_for(plan: Mapping[str, Any], arm: str) -> str:
    """The checkpoint Forge must list for ``arm``."""

    if plan["arms"][arm]["backend"] == "klein":
        from src.image_backends.forge_klein_profile import latest_klein_profile

        return latest_klein_profile().transformer.filename
    return str(plan["checkpoint"])


CHECKPOINT_WAIT_SECONDS = 120.0
CHECKPOINT_POLL_SECONDS = 3.0


def wait_for_checkpoint(
    list_models: Callable[[], Sequence[Mapping[str, Any]]],
    model: str,
    *,
    key: Callable[[str], Any],
    timeout: float = CHECKPOINT_WAIT_SECONDS,
    interval: float = CHECKPOINT_POLL_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Wait until Forge lists ``model``; raise once ``timeout`` passes without it.

    Forge answers its readiness probe (an empty model list counts) before it has listed the
    checkpoints, so a freshly restarted Forge is asked again rather than refused at once.
    """

    wanted = key(model)
    deadline = clock() + timeout
    last_error = ""
    while True:
        try:
            titles = [str(m.get("model_name") or m.get("title") or "") for m in list_models()]
        except Exception as exc:  # noqa: BLE001 - a still-booting Forge may refuse; ask again
            titles, last_error = [], f"; last error {type(exc).__name__}: {exc}"
        if wanted in {key(title) for title in titles}:
            return
        if clock() >= deadline:
            raise RuntimeError(
                f"the checkpoint {model!r} is not listed by Forge (waited {timeout:.0f} s{last_error})"
            )
        sleep(interval)


def _managed_runtime() -> Any:
    from tools.acceptance.img_forge_120_default_acceptance import DefaultManagedRuntime

    return DefaultManagedRuntime()  # refuses a configuration that is not managed Forge


class ForgeSession:
    """The one managed Forge this harness owns, kept while consecutive arms have the same requirements."""

    def __init__(self, runtime_factory: Callable[[], Any] = _managed_runtime) -> None:
        self._factory = runtime_factory
        self._runtime: Any = None
        self._requirements: Any = None

    def acquire(self, requirements: Any) -> str:
        """A running Forge for ``requirements``: ``"reused"``, or ``"started"`` after stopping any other."""

        if self._runtime is not None and self._requirements == requirements:
            return "reused"
        self.close()
        self._runtime, self._requirements = self._factory(), requirements
        try:
            self._runtime.start()  # holds the application lock, so the app must be closed
        except BaseException:
            self.close()
            raise
        return "started"

    def close(self) -> None:
        """Stop the owned Forge, if one was started."""

        runtime, self._runtime = self._runtime, None
        if runtime is not None:
            runtime.stop()

    def shutdown(self) -> str | None:
        """``close`` for the end of a run: why the stop failed, instead of raising over the run's record."""

        try:
            self.close()
        except Exception as exc:  # noqa: BLE001 - reported as a stopped run
            return f"{type(exc).__name__}: {exc}"
        return None


def execute_arm(
    plan: Mapping[str, Any],
    workspace: Any,
    arm: str,
    pairs: Sequence[tuple[plan_mod.Job, Any]],
    descriptions: Mapping[str, Mapping[str, Any]],
    *,
    plan_sha: str,
    intent_sha: str,
    folder: Path | None = None,
    forge: ForgeSession | None = None,
) -> ArmRun:
    """Run the arm on the managed Forge (the owned process only). Peaks are recorded, never a stop.

    Without ``forge`` the arm starts and stops its own Forge. With it, a Forge already running for the same backend kind and
    model is used and left running for the next arm; an error, a lost device or a picture that did not complete stops it.
    """

    from tools.acceptance.img_forge_120_default_acceptance import build_default_stack
    from tools.qualification.vid110.monitor import ResourceSampler

    model = model_for(plan, arm)
    # The launch command is the one managed configuration for every arm; backend kind and model are what differ.
    requirements = (str(plan["arms"][arm]["backend"]), model)
    session = forge if forge is not None else ForgeSession()
    folder = folder if folder is not None else workspace.arm_dir(arm)

    def stack_factory(state_dir: Path, output_dir: Path) -> Any:
        from src.utils.checkpoint_identity import checkpoint_key

        stack = build_default_stack(state_dir, output_dir)
        wait_for_checkpoint(stack.client.get_models, model, key=checkpoint_key)
        return stack

    keep = False
    try:
        state = session.acquire(requirements)
        result = run_arm(
            workspace,
            arm,
            pairs,
            descriptions,
            plan_sha=plan_sha,
            intent_sha=intent_sha,
            size=[plan["recipe"]["width"], plan["recipe"]["height"]],
            stack_factory=stack_factory,
            sampler=ResourceSampler(log_path=folder / "telemetry.csv"),
            folder=folder,
            forge=state,
        )
        keep = (
            forge is not None
            and not result.device_lost
            and all(row.get("status") == "completed" for row in result.rows)
        )
        return result
    finally:
        if not keep:
            session.close()
