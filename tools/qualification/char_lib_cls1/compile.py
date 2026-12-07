"""Compile the screen's 60 jobs through the product path, check each, and describe them (no GPU, no network).

SDXL arms (A0 to A3) are a native PromptPack per arm, one row per picture, compiled by ``PromptPackNormalizedJobBuilder`` (the
compiler Preview and Add to Queue use) with the CL-0 identity units and the OpenPose unit declared on each row. The Klein arm
(A4) is a Review "single reference edit" compiled by ``ReprocessJobBuilder``. Nothing here is a second compiler: the harness
owns a private workspace (its own pack folder, OpenPose folder, identity-reference folder and snapshot folder) so the screen
never reads or writes the owner's Settings, library or state, and the global prompt policy is frozen off exactly as the
product freezes a policy into a job.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.qualification.char_lib_cls1 import plan as plan_mod
from tools.qualification.char_lib_cls1 import poses as poses_mod

SDXL, KLEIN = "sdxl", "klein"
PACK_PREFIX = "cls1-"
SDXL_STAGES = ["txt2img", "adetailer"]
KLEIN_STAGES = ["img2img"]


class CompileRefused(Exception):
    """A job does not compile to what the plan says; ``problems`` says each one. Nothing is run."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


@dataclass(frozen=True)
class Workspace:
    """The harness's private folders (everything the compile reads or writes lives under ``root``)."""

    root: Path

    @property
    def settings_dir(self) -> Path:
        return self.root / "settings"

    @property
    def packs_dir(self) -> Path:
        return self.root / "packs"

    @property
    def webui_root(self) -> Path:
        return self.root / "webui"

    @property
    def pose_library(self) -> Path:
        return self.webui_root / "models" / "OpenPose"

    @property
    def identity_root(self) -> Path:
        return self.root / "identity_references"

    @property
    def snapshot_root(self) -> Path:
        return self.root / "snapshots"

    def reference_path(self, character_id: str) -> Path:
        return self.identity_root / plan_mod.reference_name(character_id)

    def arm_dir(self, arm: str) -> Path:
        return self.root / "arms" / arm


def prepare_workspace(
    plan: Mapping[str, Any],
    root: Path,
    *,
    label_file: Path | None,
    search_dirs: Iterable[Path],
) -> Workspace:
    """Create the private folders, copy the pinned references, draw the pose maps and check their geometry advisories."""

    workspace = Workspace(Path(root))
    for folder in (workspace.root, workspace.packs_dir, workspace.settings_dir):
        folder.mkdir(parents=True, exist_ok=True)
    plan_mod.prepare_references(plan, workspace.identity_root, label_file, search_dirs)
    size = [plan["recipe"]["width"], plan["recipe"]["height"]]
    files = poses_mod.write_pose_library(plan["poses"], size, workspace.pose_library)
    found = poses_mod.advisories(workspace.pose_library, files, size)
    if found:
        raise CompileRefused(
            [f"pose map {name}: {', '.join(codes)}" for name, codes in sorted(found.items())]
        )
    return workspace


# ------------------------------------------------------------------ SDXL arms (PromptPack)


def _unit(
    spec: Mapping[str, Any], asset: str, *, modality: str, model: str, preprocessor: str | None
) -> dict[str, Any]:
    from src.conditioning.controlnet import UNIT_CONTRACT
    from src.conditioning.openpose import new_declaration

    declared: dict[str, Any] = {
        **new_declaration(asset, model=model),
        "contract": UNIT_CONTRACT,
        "modality": modality,
        "weight": float(spec["weight"]),
        "guidance_start": float(spec["guidance_start"]),
        "guidance_end": float(spec["guidance_end"]),
    }
    if preprocessor is not None:
        declared["preprocessor"] = preprocessor
    return declared


def units_for(plan: Mapping[str, Any], arm: str, job: plan_mod.Job) -> list[dict[str, Any]]:
    """The row's ordered ``controlnet.v1`` units: the identity unit(s) first, then the pose map (as the CL-0 tests order them)."""

    spec = plan["arms"][arm]
    reference = plan_mod.reference_name(job.character)
    declared = [
        _unit(
            unit,
            reference,
            modality=unit["modality"],
            model=unit["model"],
            preprocessor=unit["preprocessor"],
        )
        for unit in spec["identity_units"]
    ]
    if spec["pose"]:
        pose_file = plan["poses"][plan_mod.case_of(plan, job.case)["pose"]]["file"]
        declared.append(
            _unit(
                plan["pose_unit"],
                pose_file,
                modality="openpose",
                model=plan["pose_unit"]["model"],
                preprocessor=None,
            )
        )
    return declared


def pack_document(plan: Mapping[str, Any], arm: str, output_dir: Path) -> dict[str, Any]:
    """The arm's native PromptPack: 12 rows (one per picture) and the pack's saved settings (the recipe and ADetailer)."""

    from src.conditioning.controlnet import CONTRACT
    from src.promptpacks.storage import CURRENT_PROMPTPACK_SCHEMA_VERSION

    recipe = plan["recipe"]
    slots = []
    for index, job in enumerate(plan_mod.jobs_of(plan, arm)):
        slot: dict[str, Any] = {
            "index": index,
            "text": plan_mod.sdxl_prompt(plan, job),
            "negative": "",
            "positive_embeddings": [],
            "negative_embeddings": [],
            "loras": [],
        }
        units = units_for(plan, arm, job)
        if units:
            slot["controlnet_units"] = {"contract": CONTRACT, "units": units}
        slots.append(slot)
    preset = {
        "pipeline": {
            "txt2img_enabled": True,
            "img2img_enabled": False,
            "adetailer_enabled": True,
            "upscale_enabled": False,
            "images_per_prompt": 1,
            "loop_count": 1,
            "loop_type": "pipeline",
            "variant_mode": "standard",
            "output_dir": str(output_dir),
        },
        "txt2img": {
            "model": plan["checkpoint"],
            "vae": recipe["vae"],
            "steps": recipe["steps"],
            "cfg_scale": plan_mod.cfg_scale_of(plan, arm),
            "sampler_name": recipe["sampler_name"],
            "scheduler": recipe["scheduler"],
            "width": recipe["width"],
            "height": recipe["height"],
            "clip_skip": recipe["clip_skip"],
            "batch_size": recipe["batch_size"],
            "enable_hr": recipe["enable_hr"],
            "negative_prompt": plan["negative_prompt"],
        },
        "adetailer": dict(plan["adetailer"]),
        "randomization": {"enabled": False},
        "aesthetic": {"enabled": False},
    }
    return {
        "schema_version": CURRENT_PROMPTPACK_SCHEMA_VERSION,
        "pack_data": {
            "name": f"{PACK_PREFIX}{arm}",
            "slots": slots,
            "matrix": {"enabled": False, "mode": "fanout", "limit": 8, "slots": []},
        },
        "preset_data": preset,
    }


def _id_source(ids: Sequence[str]) -> Callable[[], str]:
    counter = itertools.count()
    return lambda: ids[next(counter)]


def _real_header_probe() -> Callable[[str], Any]:
    """The checkpoint-family evidence the app uses: a header-only read of the owner's real checkpoint (no backend)."""

    def probe(name: str) -> Any:
        from src.assets import AssetRegistry

        inspection = AssetRegistry().inspect_named_checkpoint(name)
        return inspection.compatibility if inspection is not None else None

    return probe


def compile_sdxl_arm(
    plan: Mapping[str, Any],
    workspace: Workspace,
    arm: str,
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

    jobs = plan_mod.jobs_of(plan, arm)
    pack_id = f"{PACK_PREFIX}{arm}"
    workspace.packs_dir.mkdir(parents=True, exist_ok=True)
    (workspace.packs_dir / f"{pack_id}.json").write_text(
        json.dumps(pack_document(plan, arm, output_dir), indent=1), encoding="utf-8"
    )
    # One header-only read of the real checkpoint is the family evidence for the whole compile (the app's persisted registry
    # snapshot is not consulted, so a dry run from any checkout compiles the same record).
    probe = header_probe or _real_header_probe()
    manager = ConfigManager(
        presets_dir=workspace.root / "presets",
        packs_dir=workspace.packs_dir,
        global_prompt_dir=workspace.root / "global_prompt",
        settings_dir=workspace.settings_dir,
    )
    builder = PromptPackNormalizedJobBuilder(
        config_manager=manager,
        job_builder=JobBuilderV2(time_fn=lambda: 1.0, id_fn=_id_source([j.job_id for j in jobs])),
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
            # The seed of this picture and the global prompt policy frozen OFF (the product freezes a policy into every job;
            # the screen's words are the plan's, never the owner's current Global Positive/Negative).
            config_snapshot=apply_global_prompt_policy(
                {"txt2img": {"seed": job.seed}},
                positive_enabled=False,
                positive_text="",
                negative_enabled=False,
                negative_text="",
            ),
            stage_flags={"txt2img": True, "adetailer": True},
            randomizer_metadata={"enabled": False},
            pack_row_index=index,
        )
        for index, job in enumerate(jobs)
    ]
    records = builder.build_jobs(entries)
    if len(records) != len(jobs):
        raise CompileRefused([f"{arm}: {len(records)} records compiled for {len(jobs)} pictures"])
    return list(zip(jobs, records, strict=True))


# ------------------------------------------------------------------ Klein arm (Review single-reference edit)


def compile_klein_arm(
    plan: Mapping[str, Any], workspace: Workspace, arm: str, *, output_dir: Path
) -> list[tuple[plan_mod.Job, Any]]:
    from src.image_backends.forge_klein_profile import KLEIN_EDIT_METADATA_KEY, latest_klein_profile
    from src.pipeline.reprocess_builder import ReprocessJobBuilder, ReprocessSourceItem

    model = latest_klein_profile().transformer.filename
    compiled = []
    for job in plan_mod.jobs_of(plan, arm):
        item = ReprocessSourceItem(
            input_image_path=str(workspace.reference_path(job.character)),
            prompt=plan_mod.klein_prompt(plan, job),
            negative_prompt="",
            model=model,
            metadata={KLEIN_EDIT_METADATA_KEY: True},
        )
        result = ReprocessJobBuilder(id_fn=lambda job=job: job.job_id).build_grouped_reprocess_jobs(
            items=[item],
            stages=list(KLEIN_STAGES),
            pack_name="CharLibScreen",
            source="reprocess",
            output_dir=str(output_dir),
        )
        if len(result.jobs) != 1:
            raise CompileRefused([f"{job.job_id}: {len(result.jobs)} records compiled, not one"])
        compiled.append((job, result.jobs[0]))
    return compiled


def compile_arm(
    plan: Mapping[str, Any],
    workspace: Workspace,
    arm: str,
    *,
    family_lookup: Callable[[str], Any] | None = None,
    header_probe: Callable[[str], Any] | None = None,
    output_dir: Path | None = None,
) -> list[tuple[plan_mod.Job, Any]]:
    """One arm's records, checked against the plan (``verify_record``). Raises ``CompileRefused`` on any difference.

    ``output_dir`` is where the pictures are written (default: the arm's own ``output`` folder); a retry names its own folder.
    It is not part of the compiled intent.
    """

    output_dir = output_dir if output_dir is not None else workspace.arm_dir(arm) / "output"
    if plan["arms"][arm]["backend"] == KLEIN:
        pairs = compile_klein_arm(plan, workspace, arm, output_dir=output_dir)
    else:
        pairs = compile_sdxl_arm(
            plan,
            workspace,
            arm,
            output_dir=output_dir,
            family_lookup=family_lookup,
            header_probe=header_probe,
        )
    problems: list[str] = []
    for job, record in pairs:
        problems += verify_record(plan, workspace, job, record)
    if problems:
        raise CompileRefused(problems)
    return pairs


# ------------------------------------------------------------------ checks


def _frozen_units(record: Any) -> list[dict[str, Any]]:
    from src.pipeline.njr_core_v26 import thaw_json

    raw = record.config.get("controlnet_units")
    return list(thaw_json(raw).get("units", [])) if raw else []


def expected_units(
    plan: Mapping[str, Any], workspace: Workspace, job: plan_mod.Job
) -> list[dict[str, Any]]:
    """What the frozen units of ``job`` must be: modality, model, preprocessor, weights and the pinned picture bytes."""

    spec = plan["arms"][job.arm]
    character = plan_mod.character_of(plan, job.character)
    expected = [
        {
            "modality": unit["modality"],
            "model": unit["model"],
            "preprocessor": unit["preprocessor"],
            "weight": float(unit["weight"]),
            "guidance_start": float(unit["guidance_start"]),
            "guidance_end": float(unit["guidance_end"]),
            "asset": plan_mod.reference_name(job.character),
            "asset_sha256": character["original_sha256"],
        }
        for unit in spec["identity_units"]
    ]
    if spec["pose"]:
        pose = plan["poses"][plan_mod.case_of(plan, job.case)["pose"]]
        pose_unit = plan["pose_unit"]
        expected.append(
            {
                "modality": "openpose",
                "model": pose_unit["model"],
                "preprocessor": "None",
                "weight": float(pose_unit["weight"]),
                "guidance_start": float(pose_unit["guidance_start"]),
                "guidance_end": float(pose_unit["guidance_end"]),
                "asset": pose["file"],
                "asset_sha256": plan_mod.file_sha256(workspace.pose_library / pose["file"]),
            }
        )
    return expected


def verify_record(
    plan: Mapping[str, Any], workspace: Workspace, job: plan_mod.Job, record: Any
) -> list[str]:
    """Every way ``record`` differs from the plan's intent for ``job`` (empty: the record is what the owner approved)."""

    from src.image_backends.operation_compatibility import assess_njr, require_njr_operation
    from src.pipeline.image_admission import require_image_admission
    from src.pipeline.njr_core_v26 import thaw_json

    problems: list[str] = []
    label = job.job_id

    def expect(what: str, actual: Any, wanted: Any) -> None:
        if actual != wanted:
            problems.append(f"{label}: {what} is {actual!r}, the plan says {wanted!r}")

    recipe = plan["recipe"]
    spec = plan["arms"][job.arm]
    expect("job id", record.job_id, job.job_id)
    backend = thaw_json(record.backend_options).get("image", {}).get("backend_id")
    expect("backend", backend, "forge_webui")
    if spec["backend"] == KLEIN:
        from src.image_backends.forge_klein_profile import latest_klein_profile

        expect("stage chain", list(record.stage_chain_labels), KLEIN_STAGES)
        expect(
            "checkpoint", record.config.get("model"), latest_klein_profile().transformer.filename
        )
        expect("positive prompt", record.positive_prompt, plan_mod.klein_prompt(plan, job))
        expect("negative prompt", record.negative_prompt, "")
        expect("size", [record.width, record.height], [recipe["width"], recipe["height"]])
        expect(
            "source picture",
            [Path(p).name for p in record.input_image_paths],
            [Path(plan_mod.reference_name(job.character)).name],
        )
    else:
        expect("stage chain", list(record.stage_chain_labels), SDXL_STAGES)
        expect("checkpoint", record.config.get("model"), plan["checkpoint"])
        expect("positive prompt", record.positive_prompt, plan_mod.sdxl_prompt(plan, job))
        expect("negative prompt", record.negative_prompt, plan["negative_prompt"])
        expect("size", [record.width, record.height], [recipe["width"], recipe["height"]])
        expect("seed", record.seed, job.seed)
        expect("steps", record.steps, recipe["steps"])
        expect("cfg scale", record.cfg_scale, plan_mod.cfg_scale_of(plan, job.arm))
        expect("sampler", record.sampler_name, recipe["sampler_name"])
        expect("scheduler", record.scheduler, recipe["scheduler"])
        expect("clip skip", record.clip_skip, recipe["clip_skip"])
        adetailer = thaw_json(record.config.get("adetailer") or {})
        for key, wanted in plan["adetailer"].items():
            expect(f"adetailer {key}", adetailer.get(key), wanted)
        wanted_units = expected_units(plan, workspace, job)
        frozen = _frozen_units(record)
        if len(frozen) != len(wanted_units):
            problems.append(
                f"{label}: {len(frozen)} ControlNet unit(s) frozen, the plan says {len(wanted_units)}"
            )
        for position, (unit, want) in enumerate(zip(frozen, wanted_units, strict=False), start=1):
            got = {key: unit.get(key) for key in want}
            if got != want:
                problems.append(
                    f"{label}: ControlNet unit {position} is {got}, the plan says {want}"
                )
    try:
        if not assess_njr(record).ready:
            problems.append(f"{label}: operation compatibility refuses the record")
        require_njr_operation(record)
        require_image_admission(record)
    except (
        Exception
    ) as error:  # an admission refusal is a finding of this check, not a crash of the harness
        problems.append(f"{label}: admission refuses the record: {type(error).__name__}: {error}")
    return problems


# ------------------------------------------------------------------ digests and the printable plan


def intent_row(
    plan: Mapping[str, Any], workspace: Workspace, job: plan_mod.Job, record: Any
) -> dict[str, Any]:
    """The path-free intent of one compiled job (what its digest covers)."""

    spec = plan["arms"][job.arm]
    row: dict[str, Any] = {
        "job_id": job.job_id,
        "arm": job.arm,
        "character": job.character,
        "case": job.case,
        "seed": job.seed if spec["backend"] == SDXL else None,
        "stages": list(record.stage_chain_labels),
        "model": record.config.get("model"),
        "size": [record.width, record.height],
        "positive_prompt": record.positive_prompt,
        "negative_prompt": record.negative_prompt,
    }
    if spec["backend"] == SDXL:
        frozen = _frozen_units(record)
        row["units"] = [
            {
                key: unit.get(key)
                for key in ("modality", "model", "preprocessor", "weight", "asset_sha256")
            }
            for unit in frozen
        ]
        if plan_mod.is_check(plan) or "cfg_scale" in spec:
            # What a variant changes (its CFG and the guidance window of each unit) is part of its intent. The screen's own
            # rows do not carry these keys, so its digests are what they were.
            row["cfg_scale"] = record.cfg_scale
            for shown, unit in zip(row["units"], frozen, strict=True):
                shown["guidance_start"] = unit.get("guidance_start")
                shown["guidance_end"] = unit.get("guidance_end")
        row["adetailer"] = dict(sorted(dict(record.config.get("adetailer") or {}).items()))
    else:
        row["source_sha256"] = plan_mod.character_of(plan, job.character)["original_sha256"]
    return row


def intent_digest(rows: Sequence[Mapping[str, Any]]) -> str:
    body = json.dumps(list(rows), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def describe(
    plan: Mapping[str, Any],
    workspace: Workspace,
    arm: str,
    pairs: Sequence[tuple[plan_mod.Job, Any]],
) -> list[dict[str, Any]]:
    """The printable rows of one arm: job, seed, stages, units and the warnings the record carries."""

    from src.pipeline.policy_warnings import pending_warnings

    rows = []
    for job, record in pairs:
        row = intent_row(plan, workspace, job, record)
        row["units_summary"] = [
            f"{u['modality']}:{u['model']}@{u['weight']}"
            + (
                f" (guidance {u['guidance_start']} to {u['guidance_end']})"
                if "guidance_end" in u
                else ""
            )
            for u in row.get("units", [])
        ]
        row["expected_warnings"] = [w.code for w in pending_warnings(record)]
        rows.append(row)
    return rows
