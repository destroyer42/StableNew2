"""The study: eight people-free prompts, one seed each, and the same job on two backends.

Both arms are text-to-image NJRs compiled by the CLI compiler. The Forge arm is the qualified Forge Klein file; its
compile policy fills the locked recipe. The Comfy arm is the opt-in Comfy profile, which has no compile policy, so the
locked recipe (4 steps, CFG 1, Euler, Beta) is written into its config here. Nothing in this module touches a GPU.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.image_backends.comfy_klein_profile import KLEIN_COMFY_MODEL_NAME, KLEIN_COMFY_PROFILE_V1
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.job_models_v2 import NormalizedJobRecord, OutputPlan
from src.pipeline.njr_compiler import NjrDraft, PolicyState, compile_njr

STUDY_ID = "klein-comfy"
FORGE = "forge"
COMFY = "comfy"
ARMS = (FORGE, COMFY)
#: Comfy is not worse when it wins or ties this many of the pairs.
PASS_AT = 6
#: Rough wall time per arm in GPU minutes, runtime start and model load included (a planning figure, not a limit).
ESTIMATED_MINUTES = {FORGE: 5, COMFY: 5}

_NO_GLOBALS = {"apply_global_negative_txt2img": False, "apply_global_positive_txt2img": False}


@dataclass(frozen=True)
class Entry:
    entry_id: str
    prompt: str
    seed: int
    width: int
    height: int


#: No people anywhere: objects, rooms, landscapes, food and text on a sign. Sizes are the two qualified geometries.
ENTRIES: tuple[Entry, ...] = (
    Entry(
        "object",
        "a brass pocket watch lying on a dark wooden table, soft window light, macro photograph",
        1101,
        1024,
        1024,
    ),
    Entry(
        "room",
        "a cozy reading room with a green velvet armchair, a tall bookshelf and a warm lamp, evening light",
        1102,
        768,
        1024,
    ),
    Entry(
        "landscape",
        "a mountain lake at sunrise with mist over the water and pine forest on the shore",
        1103,
        1024,
        1024,
    ),
    Entry(
        "food",
        "a rustic bowl of ramen with a soft egg, scallions and steam, shallow depth of field",
        1104,
        1024,
        1024,
    ),
    Entry(
        "sign",
        'a weathered hand-painted wooden sign that reads "OPEN LATE" hanging above a shop door',
        1105,
        768,
        1024,
    ),
    Entry(
        "street",
        "an empty cobblestone alley after rain, glowing shop windows and reflections, cinematic",
        1106,
        768,
        1024,
    ),
    Entry(
        "still_life",
        "a still life of three ripe pears and a ceramic jug on a linen cloth, oil painting style",
        1107,
        1024,
        1024,
    ),
    Entry(
        "machine",
        "a vintage red motorcycle parked in a sunlit garage, dust in the air, detailed photograph",
        1108,
        1024,
        1024,
    ),
)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def phase_dir(root: Path, arm: str) -> Path:
    return root / "runs" / arm


def arm_config(arm: str, entry: Entry) -> dict[str, Any]:
    """The CLI config of one job. The two arms differ only in model and backend (and the explicit Comfy recipe)."""

    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}")
    section: dict[str, Any] = {
        "seed": entry.seed,
        "width": entry.width,
        "height": entry.height,
        "batch_size": 1,
        "n_iter": 1,
    }
    if arm == FORGE:
        section["model"] = KLEIN_PROFILE_V1.transformer.filename
        backend = "forge_webui"
    else:
        profile = KLEIN_COMFY_PROFILE_V1
        section.update(
            model=KLEIN_COMFY_MODEL_NAME,
            steps=profile.steps,
            cfg_scale=profile.cfg_scale,
            sampler_name=profile.sampler,
            scheduler=profile.scheduler,
        )
        backend = "comfyui"
    return {
        "txt2img": section,
        "pipeline": {"txt2img_enabled": True},
        "prompt_optimizer": {"enabled": False},
        "backend_options": {"image": {"backend_id": backend}},
        **_NO_GLOBALS,
    }


def compile_record(
    entry: Entry, config: dict[str, Any], run_name: str, output_dir: Path
) -> NormalizedJobRecord:
    """One immutable text-to-image NJR whose output plan points at ``output_dir``."""

    compiled = build_cli_njr(prompt=entry.prompt, config=config, batch_size=1, run_name=run_name)
    record = compile_njr(
        NjrDraft(
            job_id=compiled.job_id,
            workload_kind=compiled.workload_kind,
            source=compiled.source,
            workload=compiled.workload,
            stages=compiled.stages,
            output_plan=OutputPlan(
                base_output_dir=str(output_dir),
                filename_template=compiled.output_plan.filename_template,
            ),
            provenance=compiled.provenance,
            policy_state=PolicyState.EFFECTIVE,
            requested_config=config,
        )
    )
    stages = [stage.stage_type for stage in record.stage_chain if stage.enabled]
    if stages != ["txt2img"]:
        raise ValueError(f"job {record.job_id} compiled stages {stages}, not txt2img alone")
    return record


def build_records(arm: str, root: Path) -> list[NormalizedJobRecord]:
    """One immutable NJR per entry, with the arm's output folder in its output plan."""

    output_dir = phase_dir(root, arm) / "output"
    return [
        compile_record(
            entry, arm_config(arm, entry), f"{STUDY_ID}-{arm}-{entry.entry_id}", output_dir
        )
        for entry in ENTRIES
    ]


def plan_digest(records: Sequence[NormalizedJobRecord]) -> str:
    """What the operator approves: every job's id and full intent, output location included."""

    body = [record.to_dict() for record in records]
    return sha256_text(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str))


def job_rows(arm: str, records: Sequence[NormalizedJobRecord]) -> list[dict[str, Any]]:
    return [
        {"job_id": record.job_id, "arm": arm, "entry_id": entry.entry_id, "seed": entry.seed}
        for record, entry in zip(records, ENTRIES, strict=True)
    ]


def plan(root: Path) -> dict[str, Any]:
    """The whole plan: per-arm digests, job counts and the planning estimate. Nothing is written or run."""

    arms = {}
    for arm in ARMS:
        records = build_records(arm, root)
        arms[arm] = {
            "jobs": len(records),
            "plan_sha256": plan_digest(records),
            "estimated_gpu_minutes": ESTIMATED_MINUTES[arm],
        }
    return {
        "study": STUDY_ID,
        "root": str(root),
        "entries": [entry.entry_id for entry in ENTRIES],
        "total_jobs": sum(a["jobs"] for a in arms.values()),
        "estimated_gpu_minutes": sum(a["estimated_gpu_minutes"] for a in arms.values()),
        "arms": arms,
    }
