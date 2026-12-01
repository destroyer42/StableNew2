"""Compile the study's jobs into immutable NJRs and check them before anything is admitted.

Base pictures come from the CLI compiler (txt2img only). Fix arms come from ``ReprocessJobBuilder``, the compiler a
Review or phone fix uses. ``verify_arms`` is the Preview check of design section 6.1: every record is
``localized_only``, carries its frozen seed, and differs from its source's first arm only in the varied value.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.pipeline.adetailer_localized import LOCALIZED_ONLY, execution_mode
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.job_models_v2 import NormalizedJobRecord, OutputPlan
from src.pipeline.njr_compiler import NjrDraft, PolicyState, compile_njr
from src.pipeline.reprocess_builder import ReprocessJobBuilder, ReprocessSourceItem
from tools.qualification.adetailer_study.study import FACE_PASS, STUDY_ID, Study, sha256_text

BASE_SET = Path(__file__).with_name("base_set.json")
_NO_GLOBALS = {"apply_global_negative_txt2img": False, "apply_global_positive_txt2img": False}


@dataclass(frozen=True)
class Arm:
    """One fix job: a source and its settings. ``role`` is ``grid``, ``seed2`` (second seed) or ``repeat``."""

    source_id: str
    stage: str  # "a" or "b"
    denoise: float
    steps: int
    seed: int
    role: str = "grid"

    @property
    def job_id(self) -> str:
        suffix = "" if self.role == "grid" else f"-{self.role}"
        return f"{STUDY_ID}-{self.stage}-{self.source_id}-d{round(self.denoise * 100)}-t{self.steps}{suffix}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "source_id": self.source_id,
            "stage": self.stage,
            "denoise": self.denoise,
            "steps": self.steps,
            "seed": self.seed,
            "role": self.role,
        }


# -- base pictures --------------------------------------------------------------------------------------------------


def base_entries(batch: int, manifest: Path = BASE_SET) -> list[dict[str, Any]]:
    """The manifest's pictures of one batch: every prompt with every seed of that batch, in a fixed order."""

    data = json.loads(Path(manifest).read_text(encoding="utf-8"))
    seeds = data["batches"][str(batch)]
    return [
        {
            "entry_id": f"b{batch}-p{index:02d}-{seed}",
            "prompt": prompt,
            "negative": data["negative_prompt"],
            "seed": seed,
        }
        for seed in seeds
        for index, prompt in enumerate(data["prompts"], start=1)
    ]


def compile_base(
    study: Study, batch: int, output_dir: Path, manifest: Path = BASE_SET
) -> list[Any]:
    """The base set: txt2img with fixed seeds and ADetailer off."""

    settings = study.settings
    records = []
    for entry in base_entries(batch, manifest):
        section = {
            "model": settings["checkpoint"],
            "vae": settings["vae"],
            "steps": settings["base_steps"],
            "cfg_scale": settings["cfg_scale"],
            "sampler_name": settings["sampler"],
            "scheduler": settings["scheduler"],
            "seed": entry["seed"],
            "width": settings["width"],
            "height": settings["height"],
            "clip_skip": settings["clip_skip"],
            "negative_prompt": entry["negative"],
            "batch_size": 1,
            "n_iter": 1,
            "enable_hr": False,
            "prompt_optimizer": {"enabled": False},
            "global_positive_prompt": "",
            "global_negative_prompt": "",
            "global_prompt_policy_source": "frozen_njr",
        }
        pipeline = {
            "txt2img_enabled": True,
            "img2img_enabled": False,
            "adetailer_enabled": False,
            "upscale_enabled": False,
            **_NO_GLOBALS,
        }
        config = {"txt2img": section, "pipeline": pipeline, "prompt_optimizer": {"enabled": False}}
        compiled = build_cli_njr(
            prompt=entry["prompt"],
            config=config,
            batch_size=1,
            run_name=f"{STUDY_ID}-{entry['entry_id']}",
        )
        # The CLI compiler takes no output folder, so the same parts are assembled again with the study's one.
        records.append(
            compile_njr(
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
        )
    for record in records:
        stages = [stage.stage_type for stage in record.stage_chain if stage.enabled]
        if stages != ["txt2img"]:
            raise ValueError(
                f"base job {record.job_id} compiled stages {stages}, not txt2img alone"
            )
    return records


# -- fix arms -------------------------------------------------------------------------------------------------------


def compile_arm(study: Study, source: Mapping[str, Any], arm: Arm, output_dir: Path) -> Any:
    """A face-only ADetailer re-work of one source. Every ADetailer key is set, so none is filled from the prompt."""

    settings = study.settings
    sampler, scheduler = settings["sampler"], settings["scheduler"]
    section = {
        **FACE_PASS,
        "adetailer_denoise": arm.denoise,
        "adetailer_steps": arm.steps,
        "adetailer_cfg": settings["cfg_scale"],
        "adetailer_sampler": sampler,
        "adetailer_scheduler": scheduler,
        "sampler_name": sampler,
        "scheduler": scheduler,
    }
    item = ReprocessSourceItem(
        input_image_path=str(study.source_path(source)),
        prompt=str(source["prompt"]),
        negative_prompt=str(source["negative"]),
        model=settings["checkpoint"],
        vae=settings["vae"] or None,
        config={
            "adetailer": section,
            # The runner reads a frozen seed from ``txt2img.seed`` (Learning's frozen seed policy).
            "txt2img": {"seed": arm.seed, "clip_skip": settings["clip_skip"]},
            "pipeline": dict(_NO_GLOBALS),
        },
    )
    plan = ReprocessJobBuilder(id_fn=lambda: arm.job_id).build_grouped_reprocess_jobs(
        items=[item],
        stages=["adetailer"],
        pack_name="AdetailerStudy",
        source="reprocess",
        output_dir=str(output_dir),
    )
    return plan.jobs[0]


def requested_seed(record: NormalizedJobRecord) -> int | None:
    """The seed the runner will request for this record (``PipelineRunner._execute_image_backend``'s order)."""

    config = record.to_dict()["workload"]["config"]
    for value in (record.seed, (config.get("txt2img") or {}).get("seed"), config.get("seed")):
        if value is not None:
            return int(value)
    return None


def _leaves(node: Any, path: tuple[str, ...] = ()) -> dict[tuple[str, ...], Any]:
    if isinstance(node, Mapping) and node:
        return {
            k: v for key, item in node.items() for k, v in _leaves(item, (*path, str(key))).items()
        }
    if isinstance(node, list) and node:
        return {
            k: v for i, item in enumerate(node) for k, v in _leaves(item, (*path, str(i))).items()
        }
    return {path: node}


def _intent(record: NormalizedJobRecord) -> dict[str, Any]:
    """The record without its identity: job id, output location and batch labels."""

    data = json.loads(json.dumps(record.to_dict(), default=str))
    data.pop("job_id", None)
    data.pop("output_plan", None)
    return data


#: The record keys each varied arm field may change.
_VARIED_KEYS = {
    "denoise": ("denoising_strength", "adetailer_denoise"),
    "steps": ("steps", "adetailer_steps"),
    "seed": ("seed",),
}


def verify_arms(pairs: Sequence[tuple[Arm, NormalizedJobRecord]]) -> None:
    """Refuse the whole batch unless every record is localized, seeded and varies only what its arm says."""

    first: dict[str, tuple[Arm, dict[tuple[str, ...], Any]]] = {}
    for arm, record in pairs:
        stages = [stage for stage in record.stage_chain if stage.enabled]
        if [stage.stage_type for stage in stages] != ["adetailer"]:
            raise ValueError(f"{arm.job_id}: not an ADetailer-only job")
        stage = stages[0].to_dict()
        merged = {**stage, **(stage.get("extra") or {})}
        if execution_mode(merged) != LOCALIZED_ONLY:
            raise ValueError(f"{arm.job_id}: ADetailer would not run localized_only")
        if requested_seed(record) != arm.seed:
            raise ValueError(f"{arm.job_id}: the frozen seed is not in the record")
        if (merged.get("adetailer_denoise"), merged.get("adetailer_steps")) != (
            arm.denoise,
            arm.steps,
        ):
            raise ValueError(f"{arm.job_id}: the record does not carry the arm's values")
        leaves = _leaves(_intent(record))
        if arm.source_id not in first:
            first[arm.source_id] = (arm, leaves)
            continue
        reference, expected = first[arm.source_id]
        allowed = {
            key
            for field, keys in _VARIED_KEYS.items()
            if getattr(arm, field) != getattr(reference, field)
            for key in keys
        }
        differing = {
            path
            for path in leaves.keys() | expected.keys()
            if leaves.get(path) != expected.get(path)
        }
        stray = sorted(".".join(path) for path in differing if not path or path[-1] not in allowed)
        if stray:
            raise ValueError(f"{arm.job_id}: differs from {reference.job_id} in {stray}")


def plan_digest(records: Sequence[NormalizedJobRecord]) -> str:
    """What the operator approves: every job's id and full intent, output location included."""

    body = [record.to_dict() for record in records]
    return sha256_text(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str))
