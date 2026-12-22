"""Embedded generation metadata: read it, and compare it with the intent.

Lifted from: ``src/utils/image_metadata.py`` (the one reader and payload decoder the product itself uses),
``tools/qualification/system840/evidence.py`` style "what was recorded must match what was asked" and the
``tools/qualification/cnet_sdxl/collect.py`` rule that evidence comes from the file, not from the plan.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from tools.matrix.checks.media import is_image

STAGE_NAMES = ("txt2img", "img2img", "hires", "adetailer", "upscale")
_LORA_TAG = re.compile(r"<lora:([^:>]+)", re.IGNORECASE)


def load_payload(path: Path, context: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """``(payload, "")`` or ``(None, reason)``. ``context["metadata"]`` (an already-read payload) wins."""

    given = context.get("metadata")
    if isinstance(given, Mapping):
        return (dict(given), "") if given else (None, "metadata is empty")
    try:
        if is_image(path):
            from src.utils.image_metadata import extract_embedded_metadata

            result = extract_embedded_metadata(path)
        else:
            from src.utils.image_metadata import decode_payload
            from src.video.container_metadata import read_video_container_metadata

            result = decode_payload(read_video_container_metadata(path))
    except Exception as exc:
        return None, f"metadata cannot be read: {type(exc).__name__}: {exc}"
    if result.payload is None:
        extra = f" ({result.error})" if result.error else ""
        return None, f"no readable StableNew metadata in the file: {result.status}{extra}"
    return result.payload, ""


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def generation_of(payload: Mapping[str, Any]) -> dict[str, Any]:
    gen = _dict(payload.get("generation"))
    if gen:
        return gen
    return _dict(_dict(payload.get("stage_manifest")).get("config"))


def stages_seen(payload: Mapping[str, Any]) -> set[str]:
    """Stage names the payload gives evidence of: its stage, a stage list, and config sections that are filled in."""

    seen: set[str] = set()
    manifest = _dict(payload.get("stage_manifest"))
    for value in (payload.get("stage"), manifest.get("stage")):
        if isinstance(value, str) and value:
            seen.add(value.lower())
    for key in ("stages", "stage_chain"):
        items = payload.get(key)
        if isinstance(items, Iterable) and not isinstance(items, (str, bytes, Mapping)):
            for item in items:
                name = item.get("stage") if isinstance(item, Mapping) else item
                if isinstance(name, str) and name:
                    seen.add(name.lower())
    for config in (_dict(payload.get("config")), _dict(manifest.get("config"))):
        for name in STAGE_NAMES:
            if config.get(name):
                seen.add(name)
    gen = generation_of(payload)
    if gen.get("enable_hr") or gen.get("hires_fix"):
        seen.add("hires")
    return seen


def intent_problems(payload: Mapping[str, Any], intent: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    gen = generation_of(payload)
    seen = stages_seen(payload)
    # A clip's metadata has no generation section: its prompt is at the top level.
    if not str(gen.get("prompt") or payload.get("prompt") or "").strip():
        problems.append("the recorded prompt is empty")
    mode = intent.get("mode")
    workflow = intent.get("workflow_id")
    if workflow and payload.get("workflow_id") != workflow:
        problems.append(
            f"intent is workflow {workflow} but the metadata records {payload.get('workflow_id')}"
        )
    if mode == "img2img" and "img2img" not in seen and gen.get("denoising_strength") is None:
        problems.append("intent is img2img but the metadata records no img2img stage")
    if mode == "txt2img" and seen and "txt2img" not in seen and seen <= {"img2img"}:
        problems.append("intent is txt2img but the metadata records only an img2img stage")
    if intent.get("negative_prompt") is True and not str(gen.get("negative_prompt") or "").strip():
        problems.append("intent has a negative prompt but none is recorded")
    for flag in ("hires", "adetailer", "upscale"):
        if intent.get(flag) is True and flag not in seen:
            problems.append(f"intent has {flag} but the metadata records no {flag} stage")
    return problems


def lora_names(payload: Mapping[str, Any]) -> set[str]:
    names: set[str] = set()

    def take(value: Any) -> None:
        if isinstance(value, str) and value:
            names.add(Path(value).stem.lower())
        elif isinstance(value, Mapping):
            for key in ("name", "lora_name", "path", "file", "helper"):
                if value.get(key):
                    take(value[key])
                    return
            for key in value:  # {"name": weight} form
                take(str(key))
        elif isinstance(value, Iterable):
            for item in value:
                take(item)

    sections = [
        payload,
        generation_of(payload),
        _dict(payload.get("config")),
        _dict(_dict(payload.get("stage_manifest")).get("config")),
    ]
    for section in sections:
        for key in ("loras", "lora", "lora_names", "lora_stack", "helper_loras"):
            if key in section:
                take(section[key])
        for sub in section.values():
            if isinstance(sub, dict):
                for key in ("loras", "lora_names", "lora_stack"):
                    if key in sub:
                        take(sub[key])
    for prompt in (generation_of(payload).get("prompt"), payload.get("prompt")):
        if isinstance(prompt, str):
            names.update(m.strip().lower() for m in _LORA_TAG.findall(prompt))
    names.discard("")
    return names
