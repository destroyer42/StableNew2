"""Draw the references, render the control maps, and compile the 24 jobs through the product path (no GPU, no network).

One native PromptPack per arm (eight rows each), compiled by ``PromptPackNormalizedJobBuilder`` with the ``controlnet.v1``
unit declared on each row (the arm without ControlNet has none, so no row of a pack lacks a unit and the "partial slots"
warning cannot appear). The harness owns a private workspace, so it never reads or writes the owner's Settings or library, and
the global prompt policy is frozen off exactly as the product freezes it into a job. Maps are pre-rendered with the app's own
providers and sent with preprocessor ``None``.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.qualification.cnet_sdxl import plan as plan_mod
from tools.qualification.cnet_sdxl import references

PACK_PREFIX = "cnq-"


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
    def references_dir(self) -> Path:
        return self.root / "references"

    @property
    def webui_root(self) -> Path:
        return self.root / "webui"

    @property
    def packs_dir(self) -> Path:
        return self.root / "packs"

    @property
    def settings_dir(self) -> Path:
        return self.root / "settings"

    @property
    def snapshot_root(self) -> Path:
        return self.root / "snapshots"

    @property
    def identity_root(self) -> Path:
        return self.root / "identity_references"

    @property
    def run_dir(self) -> Path:
        return self.root / "run"

    def reference_path(self, reference: str) -> Path:
        return self.references_dir / f"{reference}.png"


def prepare_workspace(root: Path) -> Workspace:
    """Create the private folders and draw the four reference scenes."""

    workspace = Workspace(Path(root))
    for folder in (
        workspace.root,
        workspace.packs_dir,
        workspace.settings_dir,
        workspace.identity_root,
    ):
        folder.mkdir(parents=True, exist_ok=True)
    for reference in plan_mod.REFERENCES:
        references.draw_reference(reference, workspace.reference_path(reference))
    return workspace


def _default_service() -> Any:
    from src.assets import AssetRegistry
    from src.conditioning.reference_map.service import ReferenceMapService

    return ReferenceMapService(registry_factory=AssetRegistry)


def make_maps(workspace: Workspace, service: Any | None = None) -> dict[tuple[str, str], Any]:
    """Render and save the Canny and Depth map of every reference into the workspace library; ``{(reference, control): SavedMap}``.

    ``service`` is the app's ``ReferenceMapService`` (providers injectable for tests). Saving is idempotent: the same map
    bytes are reused.
    """

    from src.conditioning.reference_map import library
    from src.conditioning.reference_map.contracts import MapRequest

    service = service or _default_service()
    saved: dict[tuple[str, str], Any] = {}
    for reference in plan_mod.REFERENCES:
        for control, (modality, _model) in plan_mod.CONTROLS.items():
            prepared = service.prepare(MapRequest(workspace.reference_path(reference), modality))
            saved[(reference, control)] = library.save_map(prepared, workspace.webui_root)
    return saved


def _unit(job: plan_mod.Job, asset: str) -> dict[str, Any]:
    from src.conditioning.controlnet import UNIT_CONTRACT
    from src.conditioning.openpose import new_declaration

    modality, model = plan_mod.CONTROLS[job.control]
    return {
        **new_declaration(asset, model=model),
        "contract": UNIT_CONTRACT,
        "modality": modality,
        "weight": float(job.weight or 0.0),
        "guidance_start": plan_mod.GUIDANCE_START,
        "guidance_end": plan_mod.GUIDANCE_END,
    }


def pack_document(
    arm: str, maps: Mapping[tuple[str, str], Any], output_dir: Path
) -> dict[str, Any]:
    """The arm's native PromptPack: one row per (reference, control)."""

    from src.conditioning.controlnet import CONTRACT
    from src.promptpacks.storage import CURRENT_PROMPTPACK_SCHEMA_VERSION

    recipe = plan_mod.RECIPE
    slots = []
    for index, job in enumerate(plan_mod.jobs([arm])):
        slot: dict[str, Any] = {
            "index": index,
            "text": job.prompt,
            "negative": "",
            "positive_embeddings": [],
            "negative_embeddings": [],
            "loras": [],
        }
        if job.weight is not None:
            asset = maps[(job.reference, job.control)].identity
            slot["controlnet_units"] = {"contract": CONTRACT, "units": [_unit(job, asset)]}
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
            "width": recipe["width"],
            "height": recipe["height"],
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
            "name": f"{PACK_PREFIX}{arm.lower()}",
            "slots": slots,
            "matrix": {"enabled": False, "mode": "fanout", "limit": 8, "slots": []},
        },
        "preset_data": preset,
    }


def _id_source(ids: Sequence[str]) -> Callable[[], str]:
    counter = itertools.count()
    return lambda: ids[next(counter)]


def _real_header_probe() -> Callable[[str], Any]:
    """The checkpoint-family evidence the app uses: a header-only read of the real checkpoint (no backend)."""

    def probe(name: str) -> Any:
        from src.assets import AssetRegistry

        inspection = AssetRegistry().inspect_named_checkpoint(name)
        return inspection.compatibility if inspection is not None else None

    return probe


def compile_arm(
    workspace: Workspace,
    arm: str,
    maps: Mapping[tuple[str, str], Any],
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

    jobs = plan_mod.jobs([arm])
    pack_id = f"{PACK_PREFIX}{arm.lower()}"
    workspace.packs_dir.mkdir(parents=True, exist_ok=True)
    (workspace.packs_dir / f"{pack_id}.json").write_text(
        json.dumps(pack_document(arm, maps, output_dir), indent=1), encoding="utf-8"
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
        for index, job in enumerate(jobs)
    ]
    records = builder.build_jobs(entries)
    if len(records) != len(jobs):
        raise CompileRefused([f"{arm}: {len(records)} records compiled for {len(jobs)} pictures"])
    return list(zip(jobs, records, strict=True))


def compile_all(
    workspace: Workspace,
    maps: Mapping[tuple[str, str], Any],
    *,
    output_dir: Path | None = None,
    family_lookup: Callable[[str], Any] | None = None,
    header_probe: Callable[[str], Any] | None = None,
) -> list[tuple[plan_mod.Job, Any]]:
    """All 24 records in run order (arms interleaved), each checked against the plan. Raises ``CompileRefused``."""

    output_dir = output_dir if output_dir is not None else workspace.run_dir / "output"
    by_id: dict[str, tuple[plan_mod.Job, Any]] = {}
    for arm in plan_mod.ARMS:
        for job, record in compile_arm(
            workspace,
            arm,
            maps,
            output_dir=output_dir,
            family_lookup=family_lookup,
            header_probe=header_probe,
        ):
            by_id[job.job_id] = (job, record)
    pairs = [by_id[job.job_id] for job in plan_mod.jobs()]
    problems: list[str] = []
    for job, record in pairs:
        problems += verify_record(job, record, maps)
    if problems:
        raise CompileRefused(problems)
    return pairs


# ------------------------------------------------------------------ checks


def _frozen_units(record: Any) -> list[dict[str, Any]]:
    from src.pipeline.njr_core_v26 import thaw_json

    raw = record.config.get("controlnet_units")
    return list(thaw_json(raw).get("units", [])) if raw else []


def expected_units(job: plan_mod.Job, maps: Mapping[tuple[str, str], Any]) -> list[dict[str, Any]]:
    if job.weight is None:
        return []
    modality, model = plan_mod.CONTROLS[job.control]
    saved = maps[(job.reference, job.control)]
    return [
        {
            "modality": modality,
            "model": model,
            "preprocessor": "None",
            "weight": float(job.weight),
            "guidance_start": plan_mod.GUIDANCE_START,
            "guidance_end": plan_mod.GUIDANCE_END,
            "asset": saved.identity,
            "asset_sha256": saved.sha256,
        }
    ]


def verify_record(job: plan_mod.Job, record: Any, maps: Mapping[tuple[str, str], Any]) -> list[str]:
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
    expect("size", [record.width, record.height], [recipe["width"], recipe["height"]])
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


# ------------------------------------------------------------------ digests and the printable plan


def intent_row(job: plan_mod.Job, record: Any) -> dict[str, Any]:
    """The path-free intent of one compiled job (what the approved digest covers)."""

    return {
        "job_id": job.job_id,
        "reference": job.reference,
        "control": job.control,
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
                    "modality",
                    "model",
                    "preprocessor",
                    "weight",
                    "guidance_start",
                    "guidance_end",
                    "asset_sha256",
                )
            }
            for unit in _frozen_units(record)
        ],
    }


def describe(pairs: Sequence[tuple[plan_mod.Job, Any]]) -> list[dict[str, Any]]:
    from src.pipeline.policy_warnings import pending_warnings

    rows = []
    for job, record in pairs:
        row = intent_row(job, record)
        row["units_summary"] = [f"{u['modality']}:{u['model']}@{u['weight']}" for u in row["units"]]
        row["expected_warnings"] = [w.code for w in pending_warnings(record)]
        rows.append(row)
    return rows


def approved_digest(pairs: Sequence[tuple[plan_mod.Job, Any]]) -> str:
    """The one digest ``--submit`` must be given: the static plan together with the compiled intent (map hashes included)."""

    rows = [intent_row(job, record) for job, record in pairs]
    return plan_mod.digest_of({"plan": plan_mod.plan_document(), "intent": rows})
