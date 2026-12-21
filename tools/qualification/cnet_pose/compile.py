"""Compile the pose jobs through the product path (no GPU, no network): ordered ControlNet units, the Pose / Body Position unit.

One native PromptPack per (arm, canvas size), compiled by ``PromptPackNormalizedJobBuilder`` with a ``controlnet.v1`` unit
(modality ``openpose``, preprocessor None, the saved map) on each ControlNet row, as the PC editor writes it. The no-ControlNet
arm has no unit. The harness owns a private workspace (its own copy of the maps under ``<root>/webui``), so it never reads or
writes the owner's Settings or library, and the global prompt policy is frozen off exactly as the product freezes it into a job.
"""

from __future__ import annotations

import json
import shutil
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from tools.qualification.cnet_pose import plan as plan_mod
from tools.qualification.cnet_sdxl.compile import (
    CompileRefused,
    Workspace,
    _id_source,
    _real_header_probe,
)

PACK_PREFIX = "cnp-"
__all__ = ["CompileRefused", "Workspace"]


def prepare_workspace(root: Path) -> Workspace:
    workspace = Workspace(Path(root))
    for folder in (
        workspace.root,
        workspace.packs_dir,
        workspace.settings_dir,
        workspace.identity_root,
    ):
        folder.mkdir(parents=True, exist_ok=True)
    return workspace


def stage_maps(
    workspace: Workspace, library_root: Path, entries: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """Copy each map into the workspace's private library under its identity; ``{map id: SimpleNamespace(identity, sha256)}``."""

    from src.conditioning.openpose import normalize_asset_identity
    from src.conditioning.openpose_library import library_root as library_folder

    target_root = library_folder(workspace.webui_root)
    assert target_root is not None
    staged: dict[str, Any] = {}
    for entry in entries:
        identity = normalize_asset_identity(entry["identity"])
        source = Path(library_root) / identity
        destination = target_root / identity
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        import hashlib

        digest = hashlib.sha256(destination.read_bytes()).hexdigest()
        if entry.get("sha256") and digest != entry["sha256"]:
            raise CompileRefused(
                [f"{entry['map_id']}: the library file no longer matches the index hash"]
            )
        staged[entry["map_id"]] = SimpleNamespace(identity=identity, sha256=digest)
    return staged


def _unit(job: plan_mod.Job, asset: str) -> dict[str, Any]:
    from src.conditioning.controlnet import UNIT_CONTRACT
    from src.conditioning.openpose import new_declaration

    return {
        **new_declaration(asset, model=job.model or ""),
        "contract": UNIT_CONTRACT,
        "modality": plan_mod.MODALITY,
        "weight": float(job.strength or 0.0),
        "guidance_start": plan_mod.GUIDANCE_START,
        "guidance_end": plan_mod.GUIDANCE_END,
    }


def pack_document(
    group: Sequence[plan_mod.Job], name: str, maps: Mapping[str, Any], output_dir: Path
) -> dict[str, Any]:
    from src.conditioning.controlnet import CONTRACT
    from src.promptpacks.storage import CURRENT_PROMPTPACK_SCHEMA_VERSION

    recipe = plan_mod.RECIPE
    width, height = group[0].size
    slots = []
    for index, job in enumerate(group):
        slot: dict[str, Any] = {
            "index": index,
            "text": job.prompt,
            "negative": "",
            "positive_embeddings": [],
            "negative_embeddings": [],
            "loras": [],
        }
        if job.strength is not None:
            slot["controlnet_units"] = {
                "contract": CONTRACT,
                "units": [_unit(job, maps[job.map_id].identity)],
            }
        slots.append(slot)
    preset = {
        "pipeline": {
            "txt2img_enabled": True,
            "img2img_enabled": False,
            "adetailer_enabled": False,
            "upscale_enabled": False,
            "images_per_prompt": 1,
            "loop_count": 1,
            "loop_type": "pipeline",
            "variant_mode": "standard",
            "output_dir": str(output_dir),
        },
        "txt2img": {
            "model": plan_mod.CHECKPOINT,
            "vae": recipe["vae"],
            "steps": recipe["steps"],
            "cfg_scale": recipe["cfg_scale"],
            "sampler_name": recipe["sampler_name"],
            "scheduler": recipe["scheduler"],
            "width": width,
            "height": height,
            "clip_skip": recipe["clip_skip"],
            "batch_size": recipe["batch_size"],
            "enable_hr": recipe["enable_hr"],
            "negative_prompt": plan_mod.NEGATIVE_PROMPT,
        },
        "randomization": {"enabled": False},
        "aesthetic": {"enabled": False},
    }
    return {
        "schema_version": CURRENT_PROMPTPACK_SCHEMA_VERSION,
        "pack_data": {
            "name": name,
            "slots": slots,
            "matrix": {"enabled": False, "mode": "fanout", "limit": 8, "slots": []},
        },
        "preset_data": preset,
    }


def groups(jobs: Sequence[plan_mod.Job]) -> dict[tuple[str, tuple[int, int]], list[plan_mod.Job]]:
    """The jobs by (arm, canvas size), each list in run order (a pack has one size and one arm)."""

    out: dict[tuple[str, tuple[int, int]], list[plan_mod.Job]] = defaultdict(list)
    for job in jobs:
        out[(job.arm, job.size)].append(job)
    return dict(out)


def compile_group(
    workspace: Workspace,
    arm: str,
    size: tuple[int, int],
    group: Sequence[plan_mod.Job],
    maps: Mapping[str, Any],
    *,
    output_dir: Path,
    family_lookup: Callable[[str], Any] | None = None,
    header_probe: Callable[[str], Any] | None = None,
) -> list[tuple[plan_mod.Job, Any]]:
    from src.contracts.models import PackJobEntry
    from src.pipeline.global_prompt_policy import apply_global_prompt_policy
    from src.pipeline.job_builder_v2 import JobBuilderV2
    from src.pipeline.openpose_compile import OpenPoseCompiler
    from src.pipeline.prompt_pack_job_builder import PromptPackNormalizedJobBuilder
    from src.utils.config import ConfigManager

    pack_id = f"{PACK_PREFIX}{arm}-{size[0]}x{size[1]}"
    workspace.packs_dir.mkdir(parents=True, exist_ok=True)
    (workspace.packs_dir / f"{pack_id}.json").write_text(
        json.dumps(pack_document(group, pack_id, maps, output_dir), indent=1), encoding="utf-8"
    )
    probe = header_probe or _real_header_probe()
    manager = ConfigManager(
        presets_dir=workspace.root / "presets",
        packs_dir=workspace.packs_dir,
        global_prompt_dir=workspace.root / "global_prompt",
        settings_dir=workspace.settings_dir,
    )
    builder = PromptPackNormalizedJobBuilder(
        config_manager=manager,
        job_builder=JobBuilderV2(time_fn=lambda: 1.0, id_fn=_id_source([j.job_id for j in group])),
        packs_dir=workspace.packs_dir,
        model_family_lookup=family_lookup or probe,
        openpose_compiler=OpenPoseCompiler(
            webui_root=workspace.webui_root,
            snapshot_root=workspace.snapshot_root,
            header_probe=probe,
            identity_root=workspace.identity_root,
        ),
    )
    entries = [
        PackJobEntry(
            pack_id=pack_id,
            pack_name=pack_id,
            config_snapshot=apply_global_prompt_policy(
                {"txt2img": {"seed": job.seed}},
                positive_enabled=False,
                positive_text="",
                negative_enabled=False,
                negative_text="",
            ),
            stage_flags={"txt2img": True},
            randomizer_metadata={"enabled": False},
            pack_row_index=index,
        )
        for index, job in enumerate(group)
    ]
    records = builder.build_jobs(entries)
    if len(records) != len(group):
        raise CompileRefused(
            [f"{pack_id}: {len(records)} records compiled for {len(group)} pictures"]
        )
    return list(zip(group, records, strict=True))


def compile_all(
    workspace: Workspace,
    jobs: Sequence[plan_mod.Job],
    maps: Mapping[str, Any],
    *,
    output_dir: Path | None = None,
    family_lookup: Callable[[str], Any] | None = None,
    header_probe: Callable[[str], Any] | None = None,
) -> list[tuple[plan_mod.Job, Any]]:
    """All records in run order, each checked against the plan. Raises ``CompileRefused``."""

    output_dir = output_dir if output_dir is not None else workspace.run_dir / "output"
    by_id: dict[str, tuple[plan_mod.Job, Any]] = {}
    for (arm, size), group in groups(jobs).items():
        for job, record in compile_group(
            workspace, arm, size, group, maps,
            output_dir=output_dir, family_lookup=family_lookup, header_probe=header_probe,
        ):  # fmt: skip
            by_id[job.job_id] = (job, record)
    pairs = [by_id[job.job_id] for job in jobs]
    problems: list[str] = []
    for job, record in pairs:
        problems += verify_record(job, record, maps)
    if problems:
        raise CompileRefused(problems)
    return pairs


def _frozen_units(record: Any) -> list[dict[str, Any]]:
    from src.pipeline.njr_core_v26 import thaw_json

    raw = record.config.get("controlnet_units")
    return list(thaw_json(raw).get("units", [])) if raw else []


def expected_units(job: plan_mod.Job, maps: Mapping[str, Any]) -> list[dict[str, Any]]:
    if job.strength is None:
        return []
    saved = maps[job.map_id]
    return [
        {
            "modality": plan_mod.MODALITY,
            "model": job.model,
            "preprocessor": "None",
            "weight": float(job.strength),
            "guidance_start": plan_mod.GUIDANCE_START,
            "guidance_end": plan_mod.GUIDANCE_END,
            "asset": saved.identity,
            "asset_sha256": saved.sha256,
        }
    ]


def verify_record(job: plan_mod.Job, record: Any, maps: Mapping[str, Any]) -> list[str]:
    """Every way ``record`` differs from the plan's intent for ``job`` (empty: the record is what was approved)."""

    from src.image_backends.operation_compatibility import assess_njr, require_njr_operation
    from src.pipeline.image_admission import require_image_admission
    from src.pipeline.njr_core_v26 import thaw_json

    problems: list[str] = []
    label = job.job_id

    def expect(what: str, actual: Any, wanted: Any) -> None:
        if actual != wanted:
            problems.append(f"{label}: {what} is {actual!r}, the plan says {wanted!r}")

    recipe = plan_mod.RECIPE
    expect("job id", record.job_id, job.job_id)
    backend = thaw_json(record.backend_options).get("image", {}).get("backend_id")
    expect("backend", backend, "forge_webui")
    expect("stage chain", list(record.stage_chain_labels), plan_mod.STAGES)
    expect("checkpoint", record.config.get("model"), plan_mod.CHECKPOINT)
    expect("positive prompt", record.positive_prompt, job.prompt)
    expect("negative prompt", record.negative_prompt, plan_mod.NEGATIVE_PROMPT)
    expect("size", [record.width, record.height], [job.width, job.height])
    expect("seed", record.seed, job.seed)
    expect("steps", record.steps, recipe["steps"])
    expect("cfg scale", record.cfg_scale, recipe["cfg_scale"])
    expect("sampler", record.sampler_name, recipe["sampler_name"])
    expect("scheduler", record.scheduler, recipe["scheduler"])
    expect("clip skip", record.clip_skip, recipe["clip_skip"])
    adetailer = thaw_json(record.config.get("adetailer") or {})
    if adetailer.get("enabled"):
        problems.append(f"{label}: ADetailer is enabled; the plan has none")
    wanted_units = expected_units(job, maps)
    frozen = _frozen_units(record)
    if len(frozen) != len(wanted_units):
        problems.append(
            f"{label}: {len(frozen)} ControlNet unit(s) frozen, the plan says {len(wanted_units)}"
        )
    for position, (unit, want) in enumerate(zip(frozen, wanted_units, strict=False), start=1):
        got = {key: unit.get(key) for key in want}
        if got != want:
            problems.append(f"{label}: ControlNet unit {position} is {got}, the plan says {want}")
    try:
        if not assess_njr(record).ready:
            problems.append(f"{label}: operation compatibility refuses the record")
        require_njr_operation(record)
        require_image_admission(record)
    except Exception as error:  # noqa: BLE001 - an admission refusal is a finding of this check, not a crash
        problems.append(f"{label}: admission refuses the record: {type(error).__name__}: {error}")
    return problems


def intent_row(job: plan_mod.Job, record: Any) -> dict[str, Any]:
    """The path-free intent of one compiled job (what the approved digest covers)."""

    return {
        "job_id": job.job_id,
        "map": job.map_id,
        "arm": job.arm,
        "seed": job.seed,
        "stages": list(record.stage_chain_labels),
        "model": record.config.get("model"),
        "size": [record.width, record.height],
        "steps": record.steps,
        "cfg_scale": record.cfg_scale,
        "positive_prompt": record.positive_prompt,
        "negative_prompt": record.negative_prompt,
        "units": [
            {
                key: unit.get(key)
                for key in (
                    "modality", "model", "preprocessor", "weight",
                    "guidance_start", "guidance_end", "asset_sha256",
                )
            }
            for unit in _frozen_units(record)
        ],
    }  # fmt: skip


def describe(pairs: Sequence[tuple[plan_mod.Job, Any]]) -> list[dict[str, Any]]:
    from src.pipeline.policy_warnings import pending_warnings

    rows = []
    for job, record in pairs:
        row = intent_row(job, record)
        row["warmup"] = job.warmup
        row["units_summary"] = [f"{u['modality']}:{u['model']}@{u['weight']}" for u in row["units"]]
        row["expected_warnings"] = [w.code for w in pending_warnings(record)]
        rows.append(row)
    return rows


def approved_digest(
    pairs: Sequence[tuple[plan_mod.Job, Any]], plan_document: Mapping[str, Any]
) -> str:
    """The one digest ``--submit`` must be given: the static plan with the compiled intent (map hashes included)."""

    rows = [intent_row(job, record) for job, record in pairs]
    return plan_mod.digest_of({"plan": plan_document, "intent": rows})
