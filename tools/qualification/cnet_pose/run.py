"""Run the pose jobs on the canonical path (the CL-S1 runner) on a managed Forge this harness starts itself.

Nothing new is invented here: ``JobService.submit_njrs`` -> the harness's own SQLite queue (``<root>/run/state/jobs.sqlite3``) ->
``PipelineRunner.run_njr``. Two modes, both through one ``execute``:

* closed (the default, as CNET-SDXL-QUAL): the guards refuse while the app runs or anything listens at the managed Forge's
  endpoint.
* held (``--held``, run under ``tools/queue_control.py hold``): the app runs but its queue is paused with nothing running, which
  this module checks with ``queue_control status`` before anything starts. The managed Forge starts and stops as a process of
  this harness (the app's single-instance lock is not taken because the app holds it); the guard that nothing listens at the
  Forge endpoint stays, so the harness never adopts the app's Forge and waits for it to stop on its own.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from tools.qualification.char_lib_cls1 import run as base
from tools.qualification.cnet_pose import plan as plan_mod

RunRefused = base.RunRefused
Guards = base.Guards
ForgeSession = base.ForgeSession
ArmRun = base.ArmRun
ARM_NAME = "cnp"
QUEUE_CONTROL = Path("C:/Users/rob/projects/StableNew-main/tools/queue_control.py")
CALLER = "cnet-pose-qual"
FORGE_QUIET_SECONDS = 600.0


def queue_status() -> dict[str, Any]:
    """The app's queue state as ``queue_control status --json`` reports it (``{}`` when it cannot be read)."""

    done = subprocess.run(  # noqa: S603 - a fixed script of the owner's checkout, no shell
        [sys.executable, str(QUEUE_CONTROL), "status", "--json", "--caller", CALLER],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    try:
        return dict(json.loads(done.stdout))
    except (ValueError, TypeError):
        return {}


def require_held(status: Mapping[str, Any]) -> None:
    """Refuse unless the app's queue is paused with nothing running (the state ``hold`` creates)."""

    if not status:
        raise RunRefused(
            "the app's queue state could not be read; --held runs only under queue_control hold"
        )
    if not status.get("paused"):
        raise RunRefused("the app's queue is not paused; --held runs only under queue_control hold")
    if status.get("running") not in (None, "", "none"):
        raise RunRefused(
            "a job is running in the app; --held waits for the hold to see an idle GPU"
        )


def held_guards(
    status: Callable[[], Mapping[str, Any]] = queue_status,
    forge_listening: Callable[[], str | None] = base._default_forge_listening,
    *,
    wait_seconds: float = FORGE_QUIET_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Any:
    """Guards for the held mode: the queue must be held, and the app's own Forge must have stopped (waited for, never killed)."""

    class HeldGuards(Guards):
        def check(self) -> None:
            require_held(status())
            deadline = clock() + wait_seconds
            while self.forge_listening():
                if clock() >= deadline:
                    raise RunRefused(
                        "something still listens at the managed Forge endpoint (the app's Forge); the harness never adopts or "
                        "stops it. Nothing was started."
                    )
                sleep(10.0)

    return HeldGuards(app_running=lambda: False, forge_listening=forge_listening)


def _held_runtime() -> Any:
    """The default managed Forge runtime without the single-instance lock (the running app holds it)."""

    from tools.acceptance.img_forge_120_default_acceptance import DefaultManagedRuntime

    class HeldRuntime(DefaultManagedRuntime):
        def start(self) -> dict[str, Any]:
            from src.api.healthcheck import wait_for_webui_ready
            from src.api.webui_process_manager import WebUIProcessManager

            timeout = float(self.config.startup_timeout_seconds)
            self.manager = WebUIProcessManager(self.config)
            began = time.monotonic()
            self.manager.start()  # refuses an occupied endpoint; never adopts or kills an external process
            if not wait_for_webui_ready(self.endpoint, timeout=timeout, poll_interval=1.0):
                raise RuntimeError("The managed runtime did not become ready")
            self.manager.mark_ready(source="startup")
            return {**self.observe(), "ready_seconds": round(time.monotonic() - began, 1)}

    return HeldRuntime()


def held_session() -> ForgeSession:
    return ForgeSession(runtime_factory=_held_runtime)


def execute(
    workspace: Any,
    pairs: Sequence[tuple[plan_mod.Job, Any]],
    descriptions: Mapping[str, Mapping[str, Any]],
    *,
    plan_sha: str,
    intent_sha: str,
    forge: ForgeSession | None = None,
    stack_builder: Callable[[Path, Path], Any] | None = None,
    sampler: Any = None,
) -> ArmRun:
    """Start the managed Forge, run every job once and stop the Forge again (an owned process only)."""

    from tools.acceptance.img_forge_120_default_acceptance import build_default_stack
    from tools.qualification.vid110.monitor import ResourceSampler

    folder = workspace.run_dir
    session = forge if forge is not None else ForgeSession()
    build = stack_builder or build_default_stack

    def stack_factory(state_dir: Path, output_dir: Path) -> Any:
        from src.utils.checkpoint_identity import checkpoint_key

        stack = build(state_dir, output_dir)
        base.wait_for_checkpoint(stack.client.get_models, plan_mod.CHECKPOINT, key=checkpoint_key)
        return stack

    try:
        state = session.acquire(("sdxl", plan_mod.CHECKPOINT))
        first = pairs[0][0]
        return base.run_arm(
            workspace,
            ARM_NAME,
            pairs,
            descriptions,
            plan_sha=plan_sha,
            intent_sha=intent_sha,
            size=[
                first.width,
                first.height,
            ],  # only the picture-size flag uses it; collect re-checks each size
            stack_factory=stack_factory,
            sampler=sampler or ResourceSampler(log_path=folder / "telemetry.csv"),
            folder=folder,
            forge=state,
        )
    finally:
        session.close()
