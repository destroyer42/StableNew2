"""The words of a pack run from the phone: each chosen row as the run's model gets it (PMF-5), then the words the owner
changed for this run only."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from src.app.phone_control import pack_settings
from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.sections_packs import LIMITS, Pack, plain, row_words
from src.app.phone_control.validate import SettingError, plain_words
from src.promptpacks.model_sections import FAMILY_NAMES, apply_row_section


def for_model(
    pack: Pack, rows: tuple[int, ...], run_model: Callable[[], str]
) -> tuple[Pack, str, str]:
    """``(the pack with each row as the run's model gets it, that model's family, the summary's line)``. The model is
    looked up only when a chosen row has own words for some model; otherwise the pack stays as it is."""

    if not any(pack.rows[row - 1].model_sections for row in rows):
        return pack, "", ""
    from src.app.phone_control.pack_fit import _resolve

    model = run_model()
    try:
        family = str(_resolve(model).family or "") if model else ""
    except pack_settings.READ_ERRORS:
        family = ""
    if not family:
        return pack, "", ""
    applied = [apply_row_section(row, family) for row in pack.rows]
    own = sum(1 for row in rows if {"text", "negative"} & set(applied[row - 1][1]))
    name = FAMILY_NAMES.get(family, family)
    line = f"Uses the pack's own words for {name} in {own} row{'s' if own != 1 else ''}."
    return replace(pack, rows=tuple(row for row, _ in applied)), family, line if own else ""


def row_edits(
    raw: Any, rows: tuple[int, ...], pack: Pack
) -> dict[int, tuple[str | None, str | None, bool]]:
    """``{row: (positive, negative, cut)}`` for the rows whose words differ from the pack's (``None``: as authored)."""

    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ActionRefused("setting_invalid")
    found: dict[int, tuple[str | None, str | None, bool]] = {}
    for name, words in raw.items():
        if not (isinstance(name, str) and name.isdigit()) or int(name) not in rows:
            raise ActionRefused("setting_invalid")
        if not isinstance(words, dict) or not words.keys() <= set(LIMITS):
            raise ActionRefused("setting_invalid")
        number = int(name)
        authored = dict(zip(LIMITS, row_words(pack.rows[number - 1]), strict=True))
        edited: dict[str, str | None] = {}
        cut = False
        for part, limit in LIMITS.items():
            sent = words.get(part)
            if sent is None or plain(text_of(sent)) == authored[part][:limit].rstrip():
                edited[part] = None
                continue
            try:
                text, was_cut = plain_words(sent, limit)
            except SettingError as error:
                raise ActionRefused(error.code) from error
            cut = cut or was_cut
            edited[part] = text
        if edited["positive"] == "":
            raise ActionRefused("prompt_required")
        if edited["positive"] is not None or edited["negative"] is not None:
            found[number] = (edited["positive"], edited["negative"], cut)
    return found


def text_of(value: Any) -> str:
    if not isinstance(value, str):
        raise ActionRefused("setting_invalid")
    return value


__all__ = ["for_model", "row_edits", "text_of"]
