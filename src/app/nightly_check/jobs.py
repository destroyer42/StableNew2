"""The six jobs of the nightly check, as immutable records built by the builders every other surface uses.

A name (model, LoRA, embedding) comes from ``names.json`` beside the check's state; an empty one is picked from what
is installed. A name that is not installed is that job's result, never a crash, and nothing is downloaded.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from typing import Any

#: Every nightly job id starts with this, so lists that hold the owner's own work can leave them out.
JOB_ID_PREFIX = "nightly-"
SEED = 20261225
SDXL_PROMPT = "portrait photograph of a 35 year old woman in a wool coat in a park, soft daylight"
PLAIN_PROMPT = "a ceramic teapot on a wooden table in a sunny kitchen"
NEGATIVE = "text, watermark"
CLIP_PROMPT = "steam rises slowly from a ceramic teapot, the camera holds still"

#: The setting names of ``names.json`` and what picks an empty one from the installed models.
NAME_PATTERNS: Mapping[str, str] = {
    "sdxl_forge_model": r"xl(?!.*(inpaint|refiner))",
    "sdxl_comfy_model": r"xl(?!.*(inpaint|refiner))",
    "klein_model": r"klein.*4b.*comfy",  # the ComfyUI entry: the job names that engine, and Forge's entry refuses it
    "zimage_model": r"z[_ -]?image",
    "lora": "",
    "embedding": "xl",
}
_SDXL = {"steps": 16, "cfg_scale": 5.5, "sampler_name": "DPM++ 2M", "scheduler": "Karras"}


class Missing(ValueError):
    """What a job needs is not installed or not chosen."""


@dataclass(frozen=True)
class Installed:
    """What this PC offers, asked when a job is built. ``None``: the list is not known yet."""

    models: Callable[[], Sequence[str] | None]
    loras: Callable[[], Sequence[str] | None]
    embeddings: Callable[[], Sequence[str] | None]


@dataclass(frozen=True)
class Step:
    """One queued job. A step with ``variant_of`` is made only to compare that job with."""

    key: str
    label: str
    build: Callable[[str], Any]
    size: tuple[int, int] | None = None
    variant_of: str = ""
    part: str = ""
    forge_off: bool = False


def pick(names: Mapping[str, str], key: str, offered: Sequence[str] | None, kind: str) -> str:
    """The chosen name for ``key``, or the first installed one that fits; ``Missing`` otherwise."""

    chosen = str(names.get(key) or "").strip()
    if offered is None:
        raise Missing(f"the list of {kind}s is not known yet")
    listed = sorted(offered, key=str.lower)
    if chosen:
        wanted = chosen.lower()
        for name in listed:
            if wanted in (name.lower(), PureWindowsPath(name).stem.lower()):
                return name
        raise Missing(f"the {kind} {chosen} is not installed")
    pattern = NAME_PATTERNS.get(key, "")
    for name in listed:
        if not pattern or re.search(pattern, name, re.IGNORECASE):
            return name
    raise Missing(f"no {kind} to use is installed")


def image_record(
    job_id: str,
    out: Path,
    *,
    model: str,
    prompt: str,
    negative: str = "",
    sampling: Mapping[str, Any] | None = None,
    face_pass: bool = False,
    engine: str = "",
) -> Any:
    from src.app.batch_inbox.recipe_carried import FACE_PASS_SECTION
    from src.pipeline.cli_njr_builder import build_cli_njr

    config: dict[str, object] = {
        "txt2img": {
            "model": model,
            "seed": SEED,
            "width": 1024,
            "height": 1024,
            "negative_prompt": negative,
            "batch_size": 1,
            "n_iter": 1,
            "enable_hr": False,
            "prompt_optimizer": {"enabled": False},
            **dict(sampling or {}),
        },
        "pipeline": {
            "img2img_enabled": False,
            "adetailer_enabled": face_pass,
            "upscale_enabled": False,
        },
    }
    if face_pass:
        config["adetailer"] = dict(FACE_PASS_SECTION)
    if engine:  # named, so that "Automatic" cannot move the job off the engine it is here to prove
        config["backend_options"] = {"image": {"backend_id": engine}}
    return build_cli_njr(
        prompt=prompt, config=config, batch_size=1, run_name=job_id, output_dir=str(out)
    )


def six_jobs(
    names: Mapping[str, str],
    installed: Installed,
    out: Path,
    clip_record: Callable[[str], Any],
) -> list[Step]:
    """The six jobs in the order they run, with the two extra pictures job 2 is compared with."""

    def checkpoint(key: str) -> str:
        return pick(names, key, installed.models(), "model")

    def plain(key: str, *, prompt: str = PLAIN_PROMPT, **options: Any) -> Callable[[str], Any]:
        return lambda job_id: image_record(
            job_id, out, model=checkpoint(key), prompt=prompt, **options
        )

    def sdxl_comfy(with_lora: bool, with_embedding: bool) -> Callable[[str], Any]:
        def build(job_id: str) -> Any:
            lora = pick(names, "lora", installed.loras(), "LoRA")
            embedding = pick(names, "embedding", installed.embeddings(), "embedding")
            prompt = SDXL_PROMPT
            if with_embedding:
                prompt = f"{prompt}, <embedding:{embedding}>"
            if with_lora:
                prompt = f"{prompt} <lora:{lora}:0.8>"
            return image_record(
                job_id,
                out,
                model=checkpoint("sdxl_comfy_model"),
                prompt=prompt,
                negative=NEGATIVE,
                sampling=_SDXL,
                face_pass=True,
                engine="comfyui",
            )

        return build

    size = (1024, 1024)
    comfy = "SDXL on ComfyUI"
    return [
        Step(
            "forge",
            "SDXL on Forge",
            plain("sdxl_forge_model", sampling=_SDXL, engine="forge_webui"),
            size,
        ),
        Step("comfy", comfy, sdxl_comfy(True, True), size),
        Step(
            "comfy-no-lora",
            comfy,
            sdxl_comfy(False, True),
            size,
            variant_of="comfy",
            part="LoRA",
        ),
        Step(
            "comfy-no-embedding",
            comfy,
            sdxl_comfy(True, False),
            size,
            variant_of="comfy",
            part="embedding",
        ),
        Step("klein", "Klein", plain("klein_model", negative=NEGATIVE, engine="comfyui"), size),
        Step("zimage", "Z-Image", plain("zimage_model", prompt=SDXL_PROMPT, face_pass=True), size),
        Step("wan", "Wan clip", clip_record),
        Step(
            "forge-off",
            "ComfyUI with Forge off",
            plain("sdxl_comfy_model", sampling=_SDXL, engine="comfyui"),
            size,
            forge_off=True,
        ),
    ]


def wan_clip_record(job_id: str, builder: Any, out: Path, names: Mapping[str, str]) -> Any:
    """A short Wan clip with one helper LoRA, preferring a helper whose file lies in a subfolder."""

    from PIL import Image, ImageDraw

    from src.app.batch_inbox.planning import video_form
    from src.pipeline.njr_compiler import NjrDerivation, derive_njr
    from src.video import wan_helper_loras as helpers

    offered = list(helpers.all_helpers())
    wanted = str(names.get("wan_helper") or "").strip()
    if wanted:
        offered = [item for item in offered if wanted in (item.helper_id, item.label)]
        if not offered:
            raise Missing(f"the Wan LoRA {wanted} is not installed")
    if not offered:
        raise Missing("no Wan LoRA to use is installed")

    def in_subfolder(item: Any) -> bool:
        files = (getattr(item, half) for half in helpers.HALVES)
        return any(len(PureWindowsPath(file.name).parts) > 1 for file in files if file is not None)

    helper = next((item for item in offered if in_subfolder(item)), offered[0])
    workflow, version = sorted(helpers.HELPER_WORKFLOWS)[0]
    source = out / "clip-start.png"
    if not source.is_file():
        out.mkdir(parents=True, exist_ok=True)
        picture = Image.new("RGB", (832, 480), (150, 170, 190))
        draw = ImageDraw.Draw(picture)
        draw.rectangle((0, 320, 832, 480), fill=(120, 85, 55))
        draw.ellipse((330, 190, 500, 340), fill=(225, 220, 205))
        picture.save(source)
    intent: Any = SimpleNamespace(
        workflow=workflow,
        version=version,
        fields={"prompt": CLIP_PROMPT, "seed": SEED, "loras": [{"helper": helper.helper_id}]},
    )
    form = video_form(intent)
    try:
        short = {**form, "frame_count": 33}
        built = builder.build_job(short, builder.freeze_inputs(source, short))
    except ValueError:  # this workflow version has its own fixed lengths
        built = builder.build_job(form, builder.freeze_inputs(source, form))
    return derive_njr(built.njr, NjrDerivation(job_id=job_id))
