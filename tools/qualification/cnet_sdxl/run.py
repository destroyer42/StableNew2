"""Run the 24 jobs on the canonical path (the CL-S1 runner), on a managed Forge this harness starts itself.

Nothing new is invented here: ``JobService.submit_njrs`` -> the harness's own SQLite queue (``<root>/run/state/jobs.sqlite3``) ->
``PipelineRunner.run_njr``. The guards (``char_lib_cls1.run.Guards``) refuse while StableNew is running (its single-instance
port) or anything listens at the managed Forge's endpoint, so the app must be closed. The run is submitted once
(``submitted.json`` is written first) and a second ``--submit`` into the same folder is refused.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from tools.qualification.char_lib_cls1 import run as base
from tools.qualification.cnet_sdxl import plan as plan_mod

RunRefused = base.RunRefused
Guards = base.Guards
ForgeSession = base.ForgeSession
ArmRun = base.ArmRun
ARM_NAME = "cnq"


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
    """Start the managed Forge, run all jobs once and stop the Forge again (an owned process only)."""

    from tools.acceptance.img_forge_120_default_acceptance import build_default_stack
    from tools.qualification.vid110.monitor import ResourceSampler

    folder = workspace.run_dir
    session = forge if forge is not None else ForgeSession()
    build = stack_builder or build_default_stack
    recipe = plan_mod.RECIPE

    def stack_factory(state_dir: Path, output_dir: Path) -> Any:
        from src.utils.checkpoint_identity import checkpoint_key

        stack = build(state_dir, output_dir)
        base.wait_for_checkpoint(stack.client.get_models, plan_mod.CHECKPOINT, key=checkpoint_key)
        return stack

    try:
        state = session.acquire(("sdxl", plan_mod.CHECKPOINT))
        return base.run_arm(
            workspace,
            ARM_NAME,
            pairs,
            descriptions,
            plan_sha=plan_sha,
            intent_sha=intent_sha,
            size=[recipe["width"], recipe["height"]],
            stack_factory=stack_factory,
            sampler=sampler or ResourceSampler(log_path=folder / "telemetry.csv"),
            folder=folder,
            forge=state,
        )
    finally:
        session.close()
