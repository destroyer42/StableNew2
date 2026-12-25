"""MATRIX-M1: a complete, concrete intent for every runnable image cell, compiled offline through the product's builders.

No builder lives here.  A cell's intent becomes a normalized job record only through ``build_cli_njr`` (txt2img, hires,
ADetailer, upscale, negative prompt, LoRA tag) or ``ReprocessJobBuilder`` (img2img) -- see ``tools.matrix.product``.  A
product refusal is recorded in the product's own words; it is never worked round.  Nothing is queued, run or downloaded.
"""

from __future__ import annotations

import hashlib
import struct
import tempfile
import zlib
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from types import ModuleType
from typing import Any

from tools.matrix import product as default_product
from tools.matrix.canonical import sha256_of
from tools.matrix.inventory import Inventory
from tools.matrix.probe import RUNNABLE, CellResult
from tools.matrix.spec_loader import Spec
from tools.matrix.video_intent import compile_video_cell

INTENT_VERSION = 1
SEED = 1234
#: No people anywhere: a still life, so the prompt and any detector see no person.
PROMPT = "a still life of three ripe pears on a wooden table, soft window light, plain background"
NEGATIVE_PROMPT = "blurry, low quality, watermark, text"
LORA_WEIGHT = 0.7
HIRES = {
    "hr_scale": 1.5,
    "hr_upscaler": "Latent",
    "denoising_strength": 0.5,
    "hr_second_pass_steps": 10,
}
UPSCALE_FACTOR = 2.0
IMG2IMG_DENOISE = 0.45
SOURCE_SIZE = 256
#: The harness's own folder for its generated pictures, inside the output folder: the batch inbox takes sources only there.
SOURCE_FOLDER_NAME = "_matrix_sources"
#: Masked inpaint, outpaint and ControlNet (MATRIX-M6): generated pictures only.  Sides are multiples of 16, so no exact
#: profile grows the canvas, and an outpaint of ``OUTPAINT_SIDE`` on every side gives a 1024 x 1024 picture.
EDIT_FEATURES = ("inpaint", "outpaint", "controlnet")
EDIT_SOURCE_SIZE = 768
OUTPAINT_SIDE = 128
MAP_SIZE = 1024
MASK_BLOCK = {"denoise": 0.75, "blur": 4, "padding": 32}
OUTPAINT_BLOCK = {
    **dict.fromkeys(("left", "right", "top", "bottom"), OUTPAINT_SIDE),
    "denoise": 0.85,
    "blur": 8,
}
CONTROLNET_BLOCK = {
    "modality": "canny",
    "weight": 0.8,
    "guidance_start": 0.0,
    "guidance_end": 1.0,
}
#: txt2img isolates the bare mode, so it carries no negative prompt; every other image cell does.
NO_NEGATIVE = ("txt2img",)


def pattern_png(size: int = SOURCE_SIZE) -> bytes:
    """A generated test pattern (gradient plus checks) as PNG bytes; deterministic, never a real picture."""

    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            check = ((x // 32) + (y // 32)) % 2
            rows += bytes(((x * 255) // (size - 1), (y * 255) // (size - 1), 200 if check else 40))
    return _png(size, 2, bytes(rows))


def mask_png(size: int = EDIT_SOURCE_SIZE) -> bytes:
    """A grayscale mask: the middle third of each side is white (changes), the rest black (kept)."""

    a, b = size // 3, size - size // 3
    black = bytes(size + 1)
    white = bytes(a + 1) + b"\xff" * (b - a) + bytes(size - b)
    return _png(size, 0, b"".join(white if a <= y < b else black for y in range(size)))


def outline_png(size: int = MAP_SIZE) -> bytes:
    """A ready-made Canny map: the white outlines of three round fruits on a table edge, on black."""

    rows = [bytearray(size) for _ in range(size)]
    radius = size // 8
    for cx in (size // 4, size // 2, 3 * size // 4):
        cy = size // 2
        for dy in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                if (radius - 2) ** 2 <= dx * dx + dy * dy <= radius**2:
                    rows[cy + dy][cx + dx] = 255
    for y in range(size // 2 + radius + 4, size // 2 + radius + 6):
        rows[y] = bytearray(b"\xff" * size)
    grey = b"".join(b"\0" + bytes(value for value in row for _ in range(3)) for row in rows)
    return _png(size, 2, grey)


@lru_cache(maxsize=1)
def edit_pictures() -> Mapping[str, bytes]:
    """The generated pictures of the edit cells: ``source``, ``mask`` and ``map``."""

    return {"source": pattern_png(EDIT_SOURCE_SIZE), "mask": mask_png(), "map": outline_png()}


def picture_sha(role: str) -> str:
    return hashlib.sha256(edit_pictures()[role]).hexdigest()


def write_edit_pictures(directory: Path) -> dict[str, Path]:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    found: dict[str, Path] = {}
    for role, data in edit_pictures().items():
        found[role] = directory / f"matrix_{role}_{picture_sha(role)[:12]}.png"
        if not found[role].exists():
            found[role].write_bytes(data)
    return found


def _png(size: int, colour_type: int, rows: bytes) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return (
            struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", size, size, 8, colour_type, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


def default_source_dir() -> Path:
    """``<output folder>/_matrix_sources``, by the same saved setting the app reads (nothing is created)."""

    from src.review.archive import configured_output_root

    return configured_output_root() / SOURCE_FOLDER_NAME


def write_source_picture(directory: Path) -> tuple[Path, str]:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    data = pattern_png()
    digest = hashlib.sha256(data).hexdigest()
    path = directory / f"matrix_pattern_{digest[:12]}.png"
    if not path.exists():
        path.write_bytes(data)
    return path, digest


def _first(inv: Inventory, kind: str, family: str | None = None) -> str:
    names = sorted(a.name for a in inv.of_kind(kind, family))
    return names[0] if names else ""


def cell_intent(
    spec: Spec, cell: CellResult, inv: Inventory, defaults: Mapping[str, Any], source_sha: str
) -> dict[str, Any]:
    family = spec.family(cell.family)
    feature = cell.feature
    model = defaults["model"] or _first(inv, "checkpoint", family.get("checkpoint_family"))
    intent: dict[str, Any] = {
        "version": INTENT_VERSION,
        "cell": cell.cell,
        "mode": "img2img" if feature in ("img2img", "inpaint", "outpaint") else "txt2img",
        "model": model,
        "prompt": PROMPT,
        "negative_prompt": "" if feature in NO_NEGATIVE else NEGATIVE_PROMPT,
        "seed": SEED,
        "width": defaults["width"],
        "height": defaults["height"],
        "steps": defaults["steps"],
        "cfg_scale": defaults["cfg_scale"],
        "sampler": defaults["sampler"],
        "scheduler": defaults["scheduler"],
        "lora": None,
        "hires": None,
        "adetailer": None,
        "upscale": None,
        "img2img": None,
        "edit": None,
        "controlnet": None,
    }
    if feature == "lora":
        name = _first(inv, "lora", family.get("lora_family"))
        intent["lora"] = {"name": name, "weight": LORA_WEIGHT}
    elif feature == "hires":
        intent["hires"] = dict(HIRES)
    elif feature == "adetailer":
        intent["adetailer"] = {"model": _first(inv, "adetailer"), "confidence": 0.3}
    elif feature == "upscale":
        intent["upscale"] = {"upscaler": _first(inv, "upscaler"), "factor": UPSCALE_FACTOR}
    elif feature == "img2img":
        intent["img2img"] = {
            "denoise": IMG2IMG_DENOISE,
            "source": "test_pattern",
            "source_sha256": source_sha,
        }
    elif feature in ("inpaint", "outpaint"):
        size = EDIT_SOURCE_SIZE + (2 * OUTPAINT_SIDE if feature == "outpaint" else 0)
        intent.update(width=size, height=size)
        intent["edit"] = {
            "operation": feature,
            "source_sha256": picture_sha("source"),
            "mask_sha256": picture_sha("mask") if feature == "inpaint" else "",
            "settings": dict(MASK_BLOCK if feature == "inpaint" else OUTPAINT_BLOCK),
        }
    elif feature == "controlnet":
        intent.update(width=MAP_SIZE, height=MAP_SIZE)
        intent["controlnet"] = {
            **CONTROLNET_BLOCK,
            "model": _first(inv, "controlnet_canny", "sdxl"),
            "map_sha256": picture_sha("map"),
        }
    return intent


def edit_blocks(intent: Mapping[str, Any], pictures: Mapping[str, Path]) -> dict[str, Any]:
    """The inbox blocks (``source`` with ``mask`` or ``outpaint``, or ``controlnet``) of an edit cell; ``{}`` for others."""

    edit, unit = intent.get("edit"), intent.get("controlnet")
    if edit:
        source = {"source": str(pictures["source"])}
        if edit["operation"] == "inpaint":
            return {**source, "mask": {"path": str(pictures["mask"]), **edit["settings"]}}
        return {**source, "outpaint": dict(edit["settings"])}
    if unit:
        block = {k: v for k, v in unit.items() if k != "map_sha256"}
        return {"controlnet": {**block, "map": str(pictures["map"])}}
    return {}


def _prompt_text(intent: Mapping[str, Any]) -> str:
    lora = intent["lora"]
    tag = f" <lora:{lora['name'].rsplit('.', 1)[0]}:{lora['weight']}>" if lora else ""
    return intent["prompt"] + tag


def _txt2img_config(intent: Mapping[str, Any]) -> dict[str, Any]:
    txt2img: dict[str, Any] = {
        "model": intent["model"],
        "sampler_name": intent["sampler"],
        "scheduler": intent["scheduler"],
        "steps": intent["steps"],
        "cfg_scale": intent["cfg_scale"],
        "width": intent["width"],
        "height": intent["height"],
        "seed": intent["seed"],
        "negative_prompt": intent["negative_prompt"],
    }
    if intent["hires"]:
        txt2img.update(enable_hr=True, **intent["hires"])
    config: dict[str, Any] = {
        "txt2img": txt2img,
        "pipeline": {
            "img2img_enabled": False,
            "adetailer_enabled": bool(intent["adetailer"]),
            "upscale_enabled": bool(intent["upscale"]),
        },
    }
    if intent["adetailer"]:
        config["adetailer"] = {
            "enable_face_pass": True,
            "adetailer_model": intent["adetailer"]["model"],
            "adetailer_confidence": intent["adetailer"]["confidence"],
        }
    if intent["upscale"]:
        config["upscale"] = {
            "upscaler": intent["upscale"]["upscaler"],
            "upscale_factor": intent["upscale"]["factor"],
            "upscaling_resize": intent["upscale"]["factor"],
        }
    return config


def _img2img_config(intent: Mapping[str, Any]) -> dict[str, Any]:
    stage = {
        "model": intent["model"],
        "sampler_name": intent["sampler"],
        "scheduler": intent["scheduler"],
        "steps": intent["steps"],
        "cfg_scale": intent["cfg_scale"],
        "width": intent["width"],
        "height": intent["height"],
        "seed": intent["seed"],
        "denoising_strength": intent["img2img"]["denoise"],
    }
    return {"model": intent["model"], "seed": intent["seed"], "img2img": stage}


def _plain(value: Any) -> Any:
    """Plain JSON data from the product's frozen maps and tuples."""

    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def summarize_job(record: Any) -> dict[str, Any]:
    """What the built record carries, as plain data (the thing tests and the digest compare with the intent)."""

    stages = []
    for stage in record.stage_chain:
        extra = dict(stage.extra or {})
        stages.append(
            {
                "stage": stage.stage_type,
                "model": stage.model,
                "steps": stage.steps,
                "cfg_scale": stage.cfg_scale,
                "denoising_strength": stage.denoising_strength,
                "sampler": stage.sampler_name,
                "scheduler": stage.scheduler,
                "extra": {k: extra[k] for k in sorted(extra) if k not in ("seed",)},
            }
        )
    return _plain(
        {
            "positive_prompt": record.positive_prompt,
            "negative_prompt": record.negative_prompt,
            "seed": record.seed,
            "config": {k: v for k, v in sorted(dict(record.config).items()) if k != "pipeline"},
            "stages": stages,
            "lora_tags": [{"name": t.name, "weight": t.weight} for t in record.lora_tags],
            "input_images": [
                Path(str(p)).name for p in getattr(record, "input_image_paths", ()) or ()
            ],
        }
    )


def _bare_names(value: Any, folder: Path) -> Any:
    """``value`` with every path under ``folder`` cut to its file name, which carries the content hash: the same plan has
    the same digest wherever its frozen inputs were written."""

    if isinstance(value, dict):
        return {k: _bare_names(v, folder) for k, v in value.items()}
    if isinstance(value, list):
        return [_bare_names(v, folder) for v in value]
    if isinstance(value, str) and value.startswith(str(folder)):
        return Path(value).name
    return value


def product_changes(intent: Mapping[str, Any], job: Mapping[str, Any]) -> list[str]:
    """Intent fields the product's builder changed on its own (for example a locked recipe); reported, never undone."""

    changed: list[str] = []
    if job["negative_prompt"] != intent["negative_prompt"]:
        changed.append("negative_prompt")
    if not job["positive_prompt"].startswith(intent["prompt"]):
        changed.append("prompt")
    config = (
        job["config"].get("img2img", job["config"])
        if intent["mode"] == "img2img"
        else job["config"]
    )
    for key, field in (
        ("width", "width"),
        ("height", "height"),
        ("seed", "seed"),
        ("model", "model"),
    ):
        if config.get(key, job["config"].get(key)) != intent[field]:
            changed.append(field)
    return changed


def _edit_job(
    intent: Mapping[str, Any], pictures: Mapping[str, Path], scratch: Path, product: ModuleType
) -> Any:
    blocks = edit_blocks(intent, pictures)
    config = _txt2img_config(intent)
    if intent["controlnet"]:
        return product.build_controlnet_job(
            prompt=intent["prompt"],
            config=config,
            run_name=f"matrix-{intent['cell']}",
            unit=blocks["controlnet"],
            scratch=scratch,
        )
    settings = {k: v for k, v in config["txt2img"].items() if k not in ("model", "seed")}
    return product.build_edit_job(
        prompt=intent["prompt"],
        negative_prompt=intent["negative_prompt"],
        model=intent["model"],
        settings={k: v for k, v in settings.items() if k != "negative_prompt"},
        seed=intent["seed"],
        source=blocks["source"],
        mask=blocks.get("mask"),
        outpaint=blocks.get("outpaint"),
        output_dir="output",
        scratch=scratch,
    )


def compile_edit_cell(
    intent: Mapping[str, Any], product: ModuleType = default_product
) -> dict[str, Any]:
    """``compile_cell`` for a masked inpaint, outpaint or ControlNet cell.  Its pictures and frozen inputs go to a
    temporary folder."""

    with tempfile.TemporaryDirectory(prefix="matrix_edit_") as name:
        scratch = Path(name).resolve()
        try:
            record = _edit_job(intent, write_edit_pictures(scratch), scratch, product)
        except Exception as exc:  # the product's own refusal, quoted; never worked round
            text = f"{type(exc).__name__}: {exc}".replace(str(scratch), "")
            return {"intent": dict(intent), "refusal": text}
        job = _bare_names(summarize_job(record), scratch)
    return {
        "intent": dict(intent),
        "job": job,
        "job_digest": sha256_of(job),
        "product_changed": product_changes(intent, job),
    }


def compile_cell(
    intent: Mapping[str, Any], source_path: Path | None, product: ModuleType = default_product
) -> dict[str, Any]:
    """One result: ``{"intent", "job" | "refusal", "job_digest"}``.  A product error is the refusal, verbatim."""

    run_name = f"matrix-{intent['cell']}"
    try:
        if intent["mode"] == "img2img":
            if source_path is None:
                raise ValueError("no test-pattern source picture")
            record = product.build_img2img_job(
                source=str(source_path),
                prompt=intent["prompt"],
                negative_prompt=intent["negative_prompt"],
                model=intent["model"],
                config=_img2img_config(intent),
                output_dir="output",
            )
        else:
            record = product.build_txt2img_job(
                prompt=_prompt_text(intent), config=_txt2img_config(intent), run_name=run_name
            )
    except Exception as exc:  # the product's own refusal, quoted; never worked round
        return {"intent": dict(intent), "refusal": f"{type(exc).__name__}: {exc}"}
    job = summarize_job(record)
    return {
        "intent": dict(intent),
        "job": job,
        "job_digest": sha256_of(job),
        "product_changed": product_changes(intent, job),
    }


def build_intents(
    spec: Spec,
    results: Sequence[CellResult],
    inv: Inventory,
    *,
    source_dir: Path | None = None,
    product: ModuleType = default_product,
) -> list[dict[str, Any]]:
    """Compile every runnable cell, in plan order.  Offline; the only file kept is the test-pattern PNG.

    Video cells are built by ``tools.matrix.video_intent``; what that builder writes goes to a temporary folder.
    """

    runnable = [r for r in results if r.outcome == RUNNABLE]
    if not runnable:
        return []
    source_path, source_sha = write_source_picture(source_dir or default_source_dir())
    out: list[dict[str, Any]] = []
    cache: dict[str, Mapping[str, Any]] = {}
    for cell in runnable:
        family = spec.family(cell.family)
        if family["kind"] == "video":
            with tempfile.TemporaryDirectory(prefix="matrix_video_") as scratch:
                out.append(
                    compile_video_cell(cell, SEED, source_path, source_sha, Path(scratch), product)
                )
            continue
        if family["id"] not in cache:
            cache[family["id"]] = product.image_defaults(family["source"])
        intent = cell_intent(spec, cell, inv, cache[family["id"]], source_sha)
        if cell.feature in EDIT_FEATURES:
            out.append(compile_edit_cell(intent, product))
        else:
            out.append(compile_cell(intent, source_path, product))
    return out
