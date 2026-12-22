"""Curated research seeds; subtype records never attach by filename hints."""

from typing import Any

from src.generation_profiles.evidence_catalog import Claim, EvidenceCatalog, EvidenceRecord

REVIEWED = "2026-10-27"
HF = "https://huggingface.co/"

#: RealisMark_Plus "RealisMark_Pro" (Civitai model 248203, version 2471368), keyed by the file's SHA-256.
REALISMARK_PRO_SHA256 = "efd8a01548877a9545853bdede1354fde415fdcd3eaa0ff42e3f7e59d986ff8e"
REALISMARK_PRO_SOURCE = "https://civitai.com/api/v1/models/248203"
REALISMARK_PRO_SETTINGS = {
    "sampler_name": "LCM",
    "scheduler": "Karras",
    "steps": 12,
    "cfg_scale": 1.0,
}


def _realismark_pro() -> EvidenceRecord:
    """The author's recipe for this exact file: an LCM/Turbo LoRA is merged in, so 30 steps at CFG 7 burn it."""

    return EvidenceRecord(
        "realismark_pro_lcm",
        "checkpoint",
        "sdxl",
        "exact",
        tuple(
            Claim(
                field,
                value,
                "exact_publisher",
                REALISMARK_PRO_SOURCE,
                "2026-12-22",
                "Author's workflow, stored in the file and in the example pictures: LCM sampler, Karras, "
                "12 steps, CFG 1; the note there says 6-14 steps, CFG 1.0-1.3, 'lcm is the best option', "
                "karras, exponential or beta. The merge bakes in an LCM/Turbo LoRA at 1.3.",
                "high",
            )
            for field, value in REALISMARK_PRO_SETTINGS.items()
        ),
        sha256=REALISMARK_PRO_SHA256,
    )


#: Few-step checkpoints, keyed by the file's SHA-256: (key, family, sha256, source, settings, author's words).
#: Ordinary settings (30 steps, CFG 7) over-cook them; each gets its author's sampler, steps and CFG.
FEW_STEP_EXACT_RECIPES = (
    (
        "realvisxl_v50_lightning",
        "sdxl",
        "fabcadd9330dcc4f9702063428d40b9d4d07168d8acefc819b8d1d9db466b3ec",
        "https://civitai.com/api/v1/models/139562",
        {"sampler_name": "DPM++ SDE", "scheduler": "Karras", "steps": 5, "cfg_scale": 1.5},
        "Author (RealVisXL V5.0 Lightning, version 798204): 'Use Lightning models with DPM++ SDE Karras / "
        "DPM++ SDE sampler, 4-6 steps and CFG Scale 1-2'.",
    ),
    (
        "realistic_vision_v51_hyper",
        "sd1",
        "f47e942ad4c30d863ad7f53cb60145ffcd2118845dfa705ce8bd6b42e90c4a13",
        "https://civitai.com/api/v1/models/4201",
        {"sampler_name": "DPM++ SDE", "scheduler": "Karras", "steps": 6, "cfg_scale": 2.0},
        "Author (Realistic Vision V5.1 Hyper, version 501240): 'Sampler = DPM SDE++ Karras or another / "
        "4-6+ steps', 'CFG Scale = 1.5-2.0 (the lower the value, the more mutations, but the less contrast)'.",
    ),
)


def _few_step_exact_records() -> list[EvidenceRecord]:
    return [
        EvidenceRecord(
            key,
            "checkpoint",
            family,
            "exact",
            tuple(
                Claim(field, value, "exact_publisher", source, "2026-12-22", note, "high")
                for field, value in settings.items()
            ),
            sha256=sha256,
        )
        for key, family, sha256, source, settings, note in FEW_STEP_EXACT_RECIPES
    ]


#: DreamShaper XL "Lightning DPM++ SDE" (Civitai model 112902, version 354657), keyed by the file's SHA-256.
DREAMSHAPER_XL_LIGHTNING_SHA256 = "fdbe56354b8f876b736f24d3ad867ecd4140c019f57642ec8ddd878088d44f64"
DREAMSHAPER_XL_LIGHTNING_SOURCE = "https://civitai.com/api/v1/models/112902"
DREAMSHAPER_XL_LIGHTNING_SETTINGS = {
    "sampler_name": "DPM++ SDE",
    "scheduler": "Karras",
    "steps": 6,
    "cfg_scale": 2.0,
    "width": 1024,
    "height": 1024,
}


def _dreamshaper_xl_lightning() -> EvidenceRecord:
    """The author's recipe for this exact file; ordinary SDXL settings (30 steps, CFG 7) over-cook it."""

    return EvidenceRecord(
        "dreamshaper_xl_lightning_dpmpp_sde",
        "checkpoint",
        "sdxl",
        "exact",
        tuple(
            Claim(
                field,
                value,
                "exact_publisher",
                DREAMSHAPER_XL_LIGHTNING_SOURCE,
                "2026-12-22",
                "Author's version notes: CFG scale 2, around 3-6 sampling steps, DPM++ SDE Karras, first pass "
                "near 1024. Many steps or a high CFG burn the image (harsh, grainy skin).",
                "high",
            )
            for field, value in DREAMSHAPER_XL_LIGHTNING_SETTINGS.items()
        ),
        sha256=DREAMSHAPER_XL_LIGHTNING_SHA256,
    )


def _record(
    key: str,
    family: str,
    settings: dict[str, Any],
    source: str,
    *,
    scope: str = "variant",
    classification: str = "implementation",
    caveat: str = "Publisher example; Forge translation is unqualified.",
    technical: dict[str, Any] | None = None,
) -> EvidenceRecord:
    claims = [
        Claim(
            field,
            value,
            classification,
            source,
            REVIEWED,
            "Reviewed primary source; applies only to the named model lineage.",
            "high",
            caveat,
        )
        for field, value in {**settings, **(technical or {})}.items()
    ]
    return EvidenceRecord(
        key, "checkpoint", family, scope, tuple(claims), variant=key if scope == "variant" else ""
    )


#: FLUX.2 [klein] base 9B, FP8 (black-forest-labs/FLUX.2-klein-base-9b-fp8), keyed by the file's SHA-256.
KLEIN_BASE_9B_FP8_SHA256 = "a9f5028c24a7a96f4f45beb883aad287d9bccc246227a6803edc898ddda42cf4"
KLEIN_BASE_9B_SOURCE = HF + "black-forest-labs/FLUX.2-klein-base-9B"
#: The publisher's reference (50 steps, guidance 4.0, 1024x1024, Euler on the FLUX.2 schedule), in the names the
#: managed Forge uses: its ``Flux2`` scheduler is that schedule.
KLEIN_BASE_9B_SETTINGS = {
    "sampler_name": "Euler",
    "scheduler": "Flux2",
    "steps": 50,
    "cfg_scale": 4.0,
    "width": 1024,
    "height": 1024,
}


def _klein_base_9b_fp8() -> EvidenceRecord:
    """The undistilled 9B's own recipe; SDXL settings (DPM++ 2M, Karras, CFG 7) give ghosted, layered pictures."""

    return EvidenceRecord(
        "flux2_klein_base_9b_fp8",
        "checkpoint",
        "flux",
        "exact",
        tuple(
            Claim(
                field,
                value,
                "exact_publisher",
                KLEIN_BASE_9B_SOURCE,
                "2026-12-22",
                "Model card and the publisher's reference code: 50 steps, guidance 4.0 (real CFG; the base model is "
                "not distilled), 1024x1024, an Euler step on the FLUX.2 timestep schedule.",
                "high",
            )
            for field, value in KLEIN_BASE_9B_SETTINGS.items()
        ),
        sha256=KLEIN_BASE_9B_FP8_SHA256,
    )


def baseline_catalog() -> EvidenceCatalog:
    records = [
        _record(
            "sd1_reference",
            "sd1",
            {"sampler_name": "PLMS", "steps": 50, "cfg_scale": 7.5, "width": 512, "height": 512},
            "https://github.com/CompVis/stable-diffusion",
            technical={"text_encoders": ["CLIP ViT-L/14"]},
        ),
        _record(
            "sd2_base_512",
            "sd2",
            {},
            "https://github.com/Stability-AI/stablediffusion",
            technical={
                "restrictions": "SD2 512 baseline awaits live publisher-card verification; no inferred recipe."
            },
        ),
        _record(
            "sd2_768",
            "sd2",
            {},
            "https://github.com/Stability-AI/stablediffusion",
            technical={
                "restrictions": "SD2 768 subtype is separate; gated publisher card was unavailable during review."
            },
        ),
        _record(
            "sdxl",
            "sdxl",
            {"width": 1024, "height": 1024},
            HF + "stabilityai/stable-diffusion-xl-base-1.0",
            scope="family",
            classification="publisher_family",
            caveat="",
            technical={"text_encoders": ["OpenCLIP-ViT/G", "CLIP-ViT/L"]},
        ),
        _record(
            "sdxl_implementation",
            "sdxl",
            {"steps": 50, "cfg_scale": 5.0},
            HF + "docs/diffusers/api/pipelines/stable_diffusion/stable_diffusion_xl",
            scope="family",
        ),
        _record(
            "sdxl_forge_hypothesis",
            "sdxl",
            {"sampler_name": "Euler", "scheduler": "Automatic"},
            HF
            + "stabilityai/stable-diffusion-xl-base-1.0/blob/main/scheduler/scheduler_config.json",
            scope="family",
            classification="community",
            caveat="Native EulerDiscreteScheduler does not establish a Forge sampler/scheduler mapping.",
            technical={"native_scheduler": "EulerDiscreteScheduler"},
        ),
        _record(
            "sdxl_turbo",
            "sdxl",
            {"width": 512, "height": 512, "steps": 4, "cfg_scale": 0.0},
            HF + "stabilityai/sdxl-turbo",
            classification="exact_publisher",
            caveat="SDXL-Turbo only; 1-4 steps. Forge mapping and local executable support are unqualified.",
        ),
        _record(
            "flux1_dev",
            "flux",
            {"steps": 50, "cfg_scale": 3.5, "width": 1024, "height": 1024},
            HF + "black-forest-labs/FLUX.1-dev",
            technical={
                "context_length": 512,
                "restrictions": "Metadata only; not ordinary FLUX execution qualification.",
            },
        ),
        _record(
            "flux1_schnell",
            "flux",
            {"steps": 4, "cfg_scale": 0.0},
            HF + "black-forest-labs/FLUX.1-schnell",
        ),
        _record(
            "sd3_medium",
            "sd3",
            {"steps": 28, "cfg_scale": 7.0},
            HF + "stabilityai/stable-diffusion-3-medium-diffusers",
            technical={"text_encoders": ["CLIP ViT-L", "OpenCLIP ViT-G", "T5-XXL"]},
        ),
        _record(
            "sd35_medium",
            "sd3",
            {"steps": 40, "cfg_scale": 4.5},
            HF + "stabilityai/stable-diffusion-3.5-medium",
        ),
    ]
    for steps in (1, 2, 4, 8):
        records.append(
            _record(
                f"sdxl_lightning_{steps}step",
                "sdxl",
                {"steps": steps, "cfg_scale": 0.0, "width": 1024, "height": 1024},
                HF + "ByteDance/SDXL-Lightning",
                classification="exact_publisher",
                technical={
                    "native_scheduler": "Euler with trailing timesteps; ComfyUI Euler + sgm_uniform",
                    "restrictions": "Exact N-step identity and backend mapping required; 1-step is experimental.",
                },
            )
        )
    records.append(_dreamshaper_xl_lightning())
    records.append(_realismark_pro())
    records.extend(_few_step_exact_records())
    # These are projections of immutable executable authorities, never competing defaults.
    from src.generation_profiles.research import _klein, _zimage, _zimage_bf16

    for profile in (_klein(), _zimage(), _zimage_bf16()):
        records.append(
            _record(
                profile.model.key,
                profile.model.family,
                dict(profile.settings),
                "local:src/generation_profiles/research.py",
                classification="exact_stablenew",
                caveat="",
                technical={
                    "restrictions": "Exact immutable executable profile and its resource/qualification restrictions remain final."
                },
            )
        )
    records.append(_klein_base_9b_fp8())
    return EvidenceCatalog(tuple(records))
