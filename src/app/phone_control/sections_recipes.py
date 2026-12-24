"""The ``recipes`` catalog section (PHONE-CONTROL P5, design 5.1 and 6): the PC's saved recipes, for the phone.

A recipe is a Custom generation profile (an image recipe, bound to one model, the desktop model picker's own) or a clip
recipe kept beside them (``generation_profiles.video_recipes``). Each entry is in the phone's terms: ``values`` are
the setting keys of the form it was saved for (``target``), and ``applies`` names every form it can fill. A profile
saved on the desktop is offered for the forms that share its Base Generation settings. No path crosses: a model is
named by the last part of its checkpoint name.

RECIPES-2: a gateway with the ``recipe_editor`` feature gets the list in the owner's order and in pages
(``recipes``, then ``recipes/<n>``), so recipes with long prompts all fit.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PureWindowsPath
from typing import Any

from src.app.phone_control.plan import Section
from src.app.review_gateway_protocol import encode_json
from src.generation_profiles.contract import KIND_CUSTOM, GenerationProfile
from src.generation_profiles.recipe_order import load_order, ordered
from src.generation_profiles.video_recipes import VideoRecipe
from src.utils import review_gateway_flags as gateway_flags
from src.video.ltx25_loras import LTX_LORA_RECIPE_SHA

MAX_RECIPES = 200
MAX_SECTION_BYTES = 60 * 1024 - 512
#: A technical bound on the documents of one list.
MAX_PAGES = 40
#: The gateway part that takes the order, the pages and the ``recipe_forms`` section.
EDITOR_FEATURE = gateway_flags.RECIPE_EDITOR
#: The forms that take the same settings, so a recipe saved on one fills the others. ``txt2img`` is the desktop's
#: Base Generation (profiles saved in the model picker).
GROUPS: tuple[tuple[str, ...], ...] = (
    ("another_model", "aspect_ratio", "prompt_edit_rework"),
    ("fix_face",),
    ("fix_hands",),
    ("fix_both",),
    ("txt2img", "prompt_edit", "run_pack"),
    ("make_video", "rerun_clip"),
    ("continue_clip",),
)
#: The forms whose recipe makes a new picture (the others work on an existing one).
NEW_PICTURE_TARGETS = frozenset({"txt2img", "prompt_edit", "run_pack"})
CLIP_TARGETS = frozenset({"make_video", "rerun_clip", "continue_clip"})
#: A phone setting key and the profile setting that holds it (the rest go in the profile's ``phone_values``).
PROFILE_KEYS: Mapping[str, str] = {
    "sampler": "sampler_name",
    "scheduler": "scheduler",
    "steps": "steps",
    "cfg": "cfg_scale",
    "width": "width",
    "height": "height",
    "vae": "vae",
}
#: The forms whose keys mean the Base Generation settings above (an ADetailer pass's do not).
PROFILE_TARGETS = frozenset(
    {"another_model", "aspect_ratio", "prompt_edit_rework", "txt2img", "prompt_edit", "run_pack"}
)
DESKTOP_TARGET = "txt2img"
#: What a phone screen calls each form.
LABELS: Mapping[str, str] = {
    "another_model": "Rework",
    "aspect_ratio": "Make it larger",
    "prompt_edit_rework": "Edit prompt (rework)",
    "fix_face": "Fix face",
    "fix_hands": "Fix hands",
    "fix_both": "Fix face and hands",
    "txt2img": "New pictures",
    "prompt_edit": "Edit prompt",
    "run_pack": "Run a pack",
    "make_video": "Make a clip",
    "rerun_clip": "Again with changes",
    "continue_clip": "Continue clip",
}


def applies(target: str) -> list[str]:
    return list(next((group for group in GROUPS if target in group), (target,)))


def _printable(text: str) -> str:
    return "".join(char if char.isprintable() else " " for char in str(text))


def model_label(name: str) -> str:
    """A checkpoint as the phone compares it: before any ``[hash]``, the last part of the name only."""

    return _printable(PureWindowsPath(str(name or "").split(" [", 1)[0].strip()).name)[:200]


def _plain(text: str) -> str:
    """A label the section's schema takes whatever a desktop profile was named: one line, no path separator."""

    return " ".join(_printable(text).replace("/", " ").replace("\\", " ").split())[:60]


def profile_values(profile: GenerationProfile) -> dict[str, Any]:
    """A profile's values in the phone's keys: its settings, then what only the phone keeps."""

    by_setting = {setting: key for key, setting in PROFILE_KEYS.items()}
    found = {by_setting[key]: value for key, value in profile.settings.items() if key in by_setting}
    found.update(profile.phone_values)
    return found


def image_entry(profile: GenerationProfile) -> dict[str, Any]:
    provenance = profile.provenance
    phone = provenance.get("surface") == "phone"
    target = str(provenance.get("for") or DESKTOP_TARGET) if phone else DESKTOP_TARGET
    version = provenance.get("settings_version")
    found: dict[str, Any] = {
        "id": profile.profile_id,
        "revision": profile.revision,
        "name": _plain(profile.name) or "Recipe",
        "kind": "image",
        "target": target,
        "applies": applies(target),
        "values": profile_values(profile),
        "settings_version": version if type(version) is int and version >= 1 else 1,
        "updated_at": str(profile.created_at)[:40],
        "source": "phone" if phone else "desktop",
    }
    label = model_label(profile.model.display_name or profile.model.model_key)
    if label:
        found["model_label"] = label
    return found


def clip_entry(recipe: VideoRecipe) -> dict[str, Any]:
    return {
        "id": recipe.recipe_id,
        "revision": recipe.revision,
        "name": _plain(recipe.name) or "Recipe",
        "kind": "clip",
        "target": recipe.target,
        "applies": applies(recipe.target),
        # The LoRA file's hash is the PC's own: the phone would draw it as a setting.
        "values": {k: v for k, v in recipe.values.items() if k != LTX_LORA_RECIPE_SHA},
        "settings_version": recipe.settings_version,
        "updated_at": str(recipe.created_at)[:40],
        "source": "phone" if recipe.provenance.get("surface") == "phone" else "desktop",
    }


def _entries(service: Any) -> list[dict[str, Any]]:
    """Every recipe the phone is offered, newest first."""

    entries = [image_entry(profile) for profile in service.store.list_latest(KIND_CUSTOM)]
    entries += [clip_entry(recipe) for recipe in service.video_recipes.list_latest()]
    entries = [entry for entry in entries if entry["target"] in LABELS]
    entries.sort(key=_newest, reverse=True)
    return entries


def _newest(entry: Mapping[str, Any]) -> tuple[str, str]:
    return entry["updated_at"], entry["id"]


def recipe_ids(service: Any) -> frozenset[str]:
    return frozenset(entry["id"] for entry in _entries(service))


def display_ids(service: Any, order: Any) -> tuple[str, ...]:
    """Every recipe the phone is offered, pictures and clips, in the order it shows them (RC-1: the stored order's
    slots are what a phone or desktop reorder permutes)."""

    return tuple(
        entry["id"]
        for entry in ordered(
            _entries(service), order.order, ident=lambda entry: entry["id"], newest=_newest
        )
    )


#: The pages last built for each profile directory, with what they were built from (RC-0). A revision file never
#: changes, so the ids and newest revision numbers of both kinds, and the order's revision, say when they are stale.
_PAGES: dict[str, tuple[tuple[Any, ...], tuple[Section, ...]]] = {}


def _built_from(service: Any, order_revision: int) -> tuple[Any, ...]:
    clips = service.video_recipes.scan()
    images = service.store.scan(KIND_CUSTOM)
    return (order_revision, tuple(sorted(clips.items())), tuple(sorted(images.items())))


def recipe_pages(service: Any) -> tuple[Section, ...]:
    """The list in the owner's order, in pages within the section's bounds; the page that names them goes last.

    Unchanged since the last build (the same recipes at the same revisions, the same order), it is the same pages:
    only the directory names are read (RC-0).
    """

    order = load_order(service.store)
    key = str(service.store.root)
    built_from = _built_from(service, order.revision)
    cached = _PAGES.get(key)
    if cached is not None and cached[0] == built_from:
        return cached[1]
    pages = _recipe_pages(service, order)
    if len(_PAGES) > 16 and key not in _PAGES:
        _PAGES.pop(next(iter(_PAGES)), None)
    _PAGES[key] = (built_from, pages)
    return pages


def _recipe_pages(service: Any, order: Any) -> tuple[Section, ...]:
    entries = ordered(
        _entries(service), order.order, ident=lambda entry: entry["id"], newest=_newest
    )
    truncated = len(entries) > MAX_RECIPES
    pages: list[list[dict[str, Any]]] = [[]]

    def fits(page: list[dict[str, Any]]) -> bool:
        body = {"recipes": page, "order_revision": order.revision, "pages": MAX_PAGES}
        return len(encode_json(body)) <= MAX_SECTION_BYTES

    for entry in entries[:MAX_RECIPES]:
        if fits([*pages[-1], entry]):
            pages[-1].append(entry)
        elif not fits([entry]) or len(pages) == MAX_PAGES:
            truncated = True  # larger than a document, or past the last page
        else:
            pages.append([entry])
    first = {"recipes": pages[0], "order_revision": order.revision, "pages": len(pages)}
    rest = (Section(f"recipes/{n}", {"recipes": page}) for n, page in enumerate(pages[1:], 1))
    return (*rest, Section("recipes", first, truncated))


def forms_section(sets: list[dict[str, Any]]) -> Section:
    """``recipe_forms``: the sets the editor draws, as many as one document holds (the clips' first)."""

    kept = list(sets)
    while kept and len(encode_json({"forms": kept})) > MAX_SECTION_BYTES:
        kept.pop()
    return Section("recipe_forms", {"forms": kept}, len(kept) < len(sets))


def recipes_section(service: Any) -> Section:
    """For a gateway without the editor: newest first, within one section's bounds (the oldest go first)."""

    entries = _entries(service)
    truncated = len(entries) > MAX_RECIPES
    del entries[MAX_RECIPES:]
    while entries and len(encode_json({"recipes": entries})) > MAX_SECTION_BYTES:
        truncated = True
        entries.pop()
    return Section("recipes", {"recipes": entries}, truncated)


__all__ = [
    "CLIP_TARGETS",
    "DESKTOP_TARGET",
    "GROUPS",
    "LABELS",
    "EDITOR_FEATURE",
    "MAX_RECIPES",
    "PROFILE_KEYS",
    "PROFILE_TARGETS",
    "applies",
    "clip_entry",
    "forms_section",
    "image_entry",
    "model_label",
    "profile_values",
    "recipe_ids",
    "recipe_pages",
    "recipes_section",
]
