"""LORA-ID-08: the face pass may keep the picture's character LoRA.

ADetailer regenerates the face from its own prompt, so without the LoRA tag it pulls the face back to the checkpoint's
face. This opt-in (default off) copies the main prompt's ``<lora:name:weight>`` tags onto the face pass prompt and
lowers the face denoise to ``FACE_DENOISE`` unless the job names its own. Pure functions; the executor calls them.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from src.prompting.lora_syntax import compile_tag

#: The config key (pack/job ``adetailer`` section, stage extra, phone setting).
KEY: Final = "adetailer_keep_character_lora"
#: Face pass denoise when the opt-in is on and nothing set one.
FACE_DENOISE: Final = 0.3
#: The provenance metadata key.
PROVENANCE_KEY: Final = "adetailer_keep_character_lora"

#: Set by the stage runner (never authored): the main prompt, whose tags the face prompt takes.
MAIN_PROMPT_KEY: Final = "adetailer_main_prompt"

_TAG = compile_tag(("lora",))


def keep_character_lora(config: Mapping[str, Any] | None) -> bool:
    """True only for an explicit boolean-like yes; absent or anything else is off."""

    value = (config or {}).get(KEY)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return value is True or value == 1


def _norm(tag: str) -> str:
    return "".join(tag.split()).lower()


def character_lora_tags(main_prompt: str) -> list[str]:
    """The ``<lora:...>`` tags of the main prompt, in order, each once."""

    seen: set[str] = set()
    found: list[str] = []
    for match in _TAG.finditer(main_prompt or ""):
        text = match.group(0)
        key = _norm(text)
        if key not in seen:
            seen.add(key)
            found.append(text)
    return found


def with_character_lora(face_prompt: str, main_prompt: str) -> str:
    """``face_prompt`` with the main prompt's LoRA tags appended (those it does not already carry)."""

    present = {_norm(match.group(0)) for match in _TAG.finditer(face_prompt or "")}
    missing = [tag for tag in character_lora_tags(main_prompt) if _norm(tag) not in present]
    if not missing:
        return face_prompt
    base = (face_prompt or "").rstrip()
    return f"{base}, {' '.join(missing)}" if base else " ".join(missing)


def stage_prompt(config: dict[str, Any], face_prompt: str, main_prompt: str | None) -> str:
    """Stage runner: the prompt run_adetailer gets (the face prompt, else the main one). When the opt-in is on the main
    prompt is also remembered in ``config``, since the face prompt replaces it and its tags are read later."""

    if keep_character_lora(config):
        config[MAIN_PROMPT_KEY] = main_prompt or ""
    return face_prompt if face_prompt else (main_prompt or "")


def apply_to_face_pass(
    config: dict[str, Any], face_prompt: str, main_prompt: str
) -> tuple[dict[str, Any], str]:
    """Executor: the face prompt with the main prompt's tags and a 0.3 denoise when none is set; unchanged when off
    or on Z-Image (its face prompt may not carry adapter tokens)."""

    if not keep_character_lora(config):
        return config, face_prompt
    from src.image_backends.comfy_zimage_profile import ZImageComfyProfile
    from src.image_backends.exact_model_profile import resolve_model_profile
    from src.image_backends.forge_zimage_profile import ZImageProfile

    profile = resolve_model_profile(config.get("backend_options"))
    if isinstance(profile, ZImageProfile | ZImageComfyProfile):
        return config, face_prompt
    face_prompt = with_character_lora(face_prompt, config.get(MAIN_PROMPT_KEY) or main_prompt)
    if config.get("adetailer_denoise") in (None, ""):
        # Set before the stage policy, which would otherwise auto-fill its own low denoise.
        config = {**config, "adetailer_denoise": FACE_DENOISE}
    return config, face_prompt
