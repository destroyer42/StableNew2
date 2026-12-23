"""Model sections of a native PromptPack (PACK-MODEL-FIRST PMF-3): one optional part per model family.

A row (slot) may hold ``model_sections`` with a family's own words, negative prompt, embeddings and LoRAs; the pack may
hold ``model_settings`` beside ``preset_data`` with the settings that differ for a family, and ``pack_data.written_for``
names the family the basic wording was written for (missing means SDXL). The schema version stays 1: every part is
optional and an older StableNew ignores it.

Rules (design section 5): a part that is there is used as typed; a missing part falls back to the basic wording; an
empty LoRA list means "no LoRAs" while a missing list means "the row's LoRAs"; an unknown family is kept in the file and
ignored, with a note; a family's settings never choose a checkpoint. Pure functions, except the backup helpers.
"""

from __future__ import annotations

import copy
import logging
import shutil
from collections.abc import Collection, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.image_backends.model_policy import (
    FAMILY_FLUX,
    FAMILY_FLUX1,
    FAMILY_FLUX2_KLEIN,
    FAMILY_IDEOGRAM4,
    FAMILY_QWEN_IMAGE,
    FAMILY_SDXL,
)
from src.pipeline.prompt_pack_parser import PackRow
from src.utils.embedding_prompt_utils import normalize_embedding_entries

logger = logging.getLogger(__name__)

SECTIONS_FIELD = "model_sections"
SETTINGS_FIELD = "model_settings"
WRITTEN_FOR_FIELD = "written_for"

#: The family names of the model policy table (``ModelPolicy.family``); Z-Image's exact profile reports ``z_image``.
FAMILY_Z_IMAGE = "z_image"
KNOWN_FAMILIES: frozenset[str] = frozenset(
    {
        FAMILY_SDXL,
        FAMILY_Z_IMAGE,
        FAMILY_FLUX2_KLEIN,
        FAMILY_FLUX1,
        FAMILY_FLUX,
        FAMILY_IDEOGRAM4,
        FAMILY_QWEN_IMAGE,
    }
)
#: Their names on the PC and the phone, in the order the editors list them.
FAMILY_NAMES: dict[str, str] = {
    FAMILY_SDXL: "SDXL",
    FAMILY_Z_IMAGE: "Z-Image",
    FAMILY_FLUX2_KLEIN: "FLUX.2 Klein",
    FAMILY_FLUX1: "FLUX.1",
    FAMILY_FLUX: "FLUX (other)",
    FAMILY_IDEOGRAM4: "Ideogram 4",
    FAMILY_QWEN_IMAGE: "Qwen-Image",
}
#: The parts one row section may hold. Anything else in a section is kept in the file and not compiled.
SECTION_PARTS: tuple[str, ...] = (
    "text",
    "negative",
    "loras",
    "positive_embeddings",
    "negative_embeddings",
)
#: Keys a family's settings may not set: the checkpoint is the run's choice, never the section's (rule 4).
_CHECKPOINT_KEYS: frozenset[str] = frozenset(
    {
        "model",
        "model_name",
        "sd_model",
        "sd_model_checkpoint",
        "base_model",
        "refiner_checkpoint",
        "refiner_model_name",
        "adetailer_checkpoint_model",
        "adetailer_checkpoint_selection",
    }
)
#: Backups sit beside the packs folder, never inside it, so a backup never shows up as a pack.
BACKUP_FOLDER_SUFFIX = "_section_backups"


def _is_known(family: str, *, where: str) -> bool:
    if family in KNOWN_FAMILIES:
        return True
    logger.info(
        "PromptPack %s names unknown model family %r; kept in the file and ignored", where, family
    )
    return False


def written_for(document: Mapping[str, Any]) -> str:
    """The family the basic wording was written for; missing or unknown means SDXL style."""

    pack_data = document.get("pack_data")
    value = pack_data.get(WRITTEN_FOR_FIELD) if isinstance(pack_data, Mapping) else None
    family = str(value or "").strip()
    return family if family in KNOWN_FAMILIES else FAMILY_SDXL


def may_have_section(family: str, basic: str, used: Collection[str] = ()) -> bool:
    """Whether an editor (the PC's or the phone's) offers own words for ``family``: a known family, but not the one the
    basic wording is for, nor the refused generic one, unless a row already has a section for it."""

    return family in KNOWN_FAMILIES and (family in used or family not in (basic, FAMILY_FLUX))


def document_has_sections(document: Mapping[str, Any]) -> bool:
    """True when any row holds a section or the pack holds settings for a family."""

    if isinstance(document.get(SETTINGS_FIELD), Mapping) and document[SETTINGS_FIELD]:
        return True
    pack_data = document.get("pack_data")
    slots = pack_data.get("slots", []) if isinstance(pack_data, Mapping) else []
    return any(isinstance(slot, Mapping) and slot.get(SECTIONS_FIELD) for slot in slots)


def model_settings_for(document: Mapping[str, Any], family: str | None) -> dict[str, Any] | None:
    """The pack's settings for ``family`` (only values that differ), without any checkpoint key; ``None`` if none."""

    raw = document.get(SETTINGS_FIELD)
    if not family or not isinstance(raw, Mapping):
        return None
    for name in raw:
        _is_known(str(name), where=SETTINGS_FIELD)
    settings = raw.get(family)
    if family not in KNOWN_FAMILIES or not isinstance(settings, Mapping) or not settings:
        return None
    return _without_checkpoint(settings)


def _without_checkpoint(settings: Mapping[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in settings.items():
        if key in _CHECKPOINT_KEYS:
            logger.warning("PromptPack model_settings may not choose a checkpoint; %r ignored", key)
            continue
        cleaned[key] = (
            _without_checkpoint(value) if isinstance(value, Mapping) else copy.deepcopy(value)
        )
    return cleaned


def merge_settings(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """``override`` over ``base``, nested sections merged key by key (the family's settings over ``preset_data``)."""

    merged = copy.deepcopy(dict(base))
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = merge_settings(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _loras(raw: Any) -> tuple[tuple[str, float], ...]:
    loras: list[tuple[str, float]] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            try:
                loras.append((str(item[0]), float(item[1])))
            except (TypeError, ValueError):
                continue
    return tuple(loras)


def _phrases(negative: str) -> tuple[str, ...]:
    return tuple(
        phrase.strip()
        for line in negative.splitlines()
        for phrase in line.split(",")
        if phrase.strip()
    )


def apply_row_section(row: PackRow, family: str | None) -> tuple[PackRow, tuple[str, ...]]:
    """The row as compiled for ``family``: each part the section holds replaces the basic one; the rest falls back.

    Returns the row and the names of the parts the section supplied (empty when the row has no section for it).
    """

    sections = getattr(row, "model_sections", None)
    if not family or not isinstance(sections, Mapping):
        return row, ()
    for name in sections:
        _is_known(str(name), where=SECTIONS_FIELD)
    section = sections.get(family)
    if family not in KNOWN_FAMILIES or not isinstance(section, Mapping):
        return row, ()
    changes: dict[str, Any] = {}
    used: list[str] = []
    if "text" in section:
        changes.update(quality_line=str(section.get("text") or "").strip(), subject_template="")
        used.append("text")
    if "negative" in section:
        changes["negative_phrases"] = _phrases(str(section.get("negative") or ""))
        used.append("negative")
    if "loras" in section:
        changes["lora_tags"] = _loras(section.get("loras"))
        used.append("loras")
    if "positive_embeddings" in section:
        changes["embeddings"] = tuple(
            normalize_embedding_entries(section.get("positive_embeddings"))
        )
        used.append("positive_embeddings")
    if "negative_embeddings" in section:
        changes["negative_embeddings"] = tuple(
            normalize_embedding_entries(section.get("negative_embeddings"))
        )
        used.append("negative_embeddings")
    return (replace(row, **changes) if changes else row), tuple(used)


def normalize_row_sections(raw: Any) -> dict[str, dict[str, Any]] | None:
    """A row's sections as saved: known parts per family, unknown families and parts kept verbatim; ``None`` if empty."""

    if not isinstance(raw, Mapping):
        return None
    sections: dict[str, dict[str, Any]] = {}
    for family, section in raw.items():
        if isinstance(section, Mapping) and section:
            sections[str(family)] = copy.deepcopy(dict(section))
    return sections or None


# ---- backup -------------------------------------------------------------------------------------------------------


def backup_path_for(pack_path: str | Path) -> Path:
    """Where the copy from before sections lives: a folder beside the packs folder, not inside it."""

    path = Path(pack_path)
    return path.parent.parent / f"{path.parent.name}{BACKUP_FOLDER_SUFFIX}" / path.name


def backup_before_first_section(
    pack_path: str | Path, on_disk: Mapping[str, Any] | None
) -> Path | None:
    """Copy the pack file before its first section is saved; an existing backup is never overwritten.

    ``on_disk`` is the document as it is on disk now (``None`` when there is no valid file). Returns the backup path
    when a copy was made.
    """

    path = Path(pack_path)
    if on_disk is None or not path.is_file() or document_has_sections(on_disk):
        return None
    target = backup_path_for(path)
    if target.exists():
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, target)
    logger.info("A PromptPack was backed up before its first model section")
    return target


def restore_before_sections(pack_path: str | Path) -> Path:
    """Bring back the version from before sections. The backup is kept so the restore can be repeated."""

    path = Path(pack_path)
    source = backup_path_for(path)
    if not source.is_file():
        raise FileNotFoundError(f"No backup from before sections for {path.name}")
    shutil.copy2(source, path)
    return path


__all__ = [
    "BACKUP_FOLDER_SUFFIX",
    "FAMILY_NAMES",
    "FAMILY_Z_IMAGE",
    "KNOWN_FAMILIES",
    "SECTIONS_FIELD",
    "SECTION_PARTS",
    "SETTINGS_FIELD",
    "WRITTEN_FOR_FIELD",
    "apply_row_section",
    "backup_before_first_section",
    "backup_path_for",
    "document_has_sections",
    "may_have_section",
    "merge_settings",
    "model_settings_for",
    "normalize_row_sections",
    "restore_before_sections",
    "written_for",
]
