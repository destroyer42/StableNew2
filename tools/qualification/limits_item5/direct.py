"""The guarded direct runner for the arms the idle-GPU inbox cannot carry.

Three arms cannot go through the inbox: LTX-2.5 (a per-job licence attestation that the inbox refuses by design), the pinned-
memory arm (the catalog requires ``--disable-pinned-memory`` and the backend refuses a launch without it) and the TI2V keep-warm
trial (the policy lives in the catalog). This runner is built the way ``ident_screen``'s is: it refuses unless the plan digest
matches, refuses while StableNew, a Forge or a ComfyUI listens, writes a *submitted-once* marker before an arm's first run so an
arm is never repeated by accident, stops the whole run on a device-loss message, and never starts, closes or kills anything it
did not start. The thing that actually runs one job is an injected ``Executor``; the live one is ``live.LiveExecutor``. A run
of it is a GPU run and follows the GPU rule in AGENTS.md section 5.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from src.utils.atomic_io import atomic_write_json
from tools.qualification.char_lib_cls1.run import DEVICE_LOSS, Guards, RunRefused, port_open
from tools.qualification.limits_item5 import plan as plan_mod

COMFY_PORT = 8188
RESULTS_FILE = "direct_results.json"
MARKER_DIR = "direct_submitted"


class RunStopped(Exception):
    """The run stopped (a device-loss message); the rows so far are kept."""


class Executor(Protocol):
    def run(self, arm: str, spec: Mapping[str, Any], run: plan_mod.Run) -> Mapping[str, Any]:
        """Run one job and return ``status``, ``wall_seconds``, ``peak_vram_mib``, ``peak_ram_mib`` and ``error``."""

    def check_ready(self, arm: str, spec: Mapping[str, Any]) -> None:
        """Raise ``RunRefused`` if the arm cannot start."""

    def finish_arm(self) -> None:
        """Stop what the executor started for the arm it last ran."""


def _comfy_listening() -> bool:
    return port_open("127.0.0.1", COMFY_PORT)


@dataclass
class DirectOutcome:
    rows: list[dict[str, Any]] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    stopped: str = ""

    @property
    def complete(self) -> bool:
        return (
            not self.skipped
            and not self.stopped
            and all(r["status"] == "completed" for r in self.rows)
        )


def _marker(workdir: Path, arm: str) -> Path:
    return workdir / MARKER_DIR / f"{arm}.json"


def _device_lost(error: str) -> bool:
    return any(marker in error.lower() for marker in DEVICE_LOSS)


def run_direct(
    plan: Mapping[str, Any],
    *,
    expected_digest: str,
    workdir: Path,
    executor: Executor,
    guards: Guards | None = None,
    comfy_listening: Callable[[], bool] = _comfy_listening,
    arms: Sequence[str] = (),
    attested: bool = False,
) -> DirectOutcome:
    """Run the direct arms in plan order. Raises ``RunRefused`` before anything starts; otherwise returns what happened."""

    digest = plan_mod.plan_digest(plan)
    if expected_digest != digest:
        raise RunRefused(f"--plan-digest {expected_digest!r} is not this plan's digest {digest}")
    (guards or Guards()).check()
    if comfy_listening():
        raise RunRefused(
            f"something listens on port {COMFY_PORT} (a ComfyUI that is not this harness's). "
            "It is never adopted or killed; stop it yourself. Nothing was started."
        )
    chosen = [a for a in plan_mod.arms_of(plan, plan_mod.ROUTE_DIRECT) if not arms or a in arms]
    for arm in chosen:
        if _marker(workdir, arm).exists():
            raise RunRefused(
                f"arm {arm} was already submitted ({_marker(workdir, arm)}); "
                "a direct arm runs once. Nothing was started."
            )
    outcome = DirectOutcome()
    ready: list[str] = []
    for arm in chosen:
        spec = plan["arms"][arm]
        reason = plan_mod.unbound_reason(plan, arm) or (
            "needs --attest-ltx-licence (the operator's per-job attestation)"
            if spec.get("requires_attestation") and not attested
            else None
        )
        if reason:
            outcome.skipped[arm] = reason
            continue
        executor.check_ready(arm, spec)
        ready.append(arm)
    for arm in ready:
        spec = plan["arms"][arm]
        atomic_write_json(_marker(workdir, arm), {"arm": arm, "plan_digest": digest}, indent=2)
        try:
            for run in plan_mod.runs_of(plan, arm):
                outcome.rows.append(_one(arm, spec, run, executor))
                atomic_write_json(workdir / RESULTS_FILE, outcome.rows, indent=2)
                if _device_lost(outcome.rows[-1]["error"]):
                    raise RunStopped(f"device loss during {run.label}")
        except RunStopped as stop:
            outcome.stopped = str(stop)
        finally:
            try:
                executor.finish_arm()
            except Exception as exc:  # noqa: BLE001 - a runtime that will not stop ends the run
                outcome.stopped = outcome.stopped or f"teardown of {arm} failed: {exc}"
        if outcome.stopped:
            break
    return outcome


def _one(
    arm: str, spec: Mapping[str, Any], run: plan_mod.Run, executor: Executor
) -> dict[str, Any]:
    base = {"arm": arm, "run": run.label, "role": run.role, "job_id": run.label}
    try:
        result = dict(executor.run(arm, spec, run))
    except RunRefused:
        raise
    except Exception as exc:  # a run failing is data; the rest of the plan decides what to do
        result = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    return {
        **base,
        "status": str(result.get("status") or "failed"),
        "wall_seconds": result.get("wall_seconds"),
        "peak_vram_mib": result.get("peak_vram_mib"),
        "peak_ram_mib": result.get("peak_ram_mib"),
        "error": str(result.get("error") or ""),
    }
