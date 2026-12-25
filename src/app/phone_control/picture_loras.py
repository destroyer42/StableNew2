"""PHONE-LORA-PICKER: the LoRAs a phone may pick for a picture, and the check of those it asked for.

The ``picture_loras`` section lists, for each checkpoint, the LoRAs the PC picker's menu lists for it: the same scan,
the same ``menu_loras`` and the same weight range, so phone and PC cannot disagree. The phone writes a pick into the
prompt as the ordinary ``<lora:name:weight>`` tag, so nothing new crosses and the job is the one a typed tag makes.

``check`` refuses, before anything is queued and in plain words, a tag the phone added or changed whose LoRA is gone or
does not fit the job's own checkpoint. It decides nothing itself: the fit is ``project_adapter``, the count and weight
rules are the ones the backend refuses by. Tags the picture or pack already had are left as they were.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from operator import itemgetter
from typing import Any, Final

from src.app.phone_control.plan import ControlContext, Section, SectionSource
from src.app.review_gateway_protocol import encode_json
from src.generation_profiles.lora_lookup import DESK
from src.image_backends.forge_klein_lora import LoraTag, extract_lora_tags
from src.utils import review_gateway_flags as gateway_flags
from src.utils.picker_order import in_picker_order

log = logging.getLogger(__name__)

FEATURE: Final = gateway_flags.PICTURE_LORAS
SECTION: Final = "picture_loras"
STEP: Final = 0.05
DEFAULT_WEIGHT: Final = 0.8
MAX_CHECKPOINTS: Final = 200
NAME_CHARS: Final = 120
#: A scan reads every LoRA's sidecar, so one is used for a while; a file that has gone is noticed at once.
SCAN_SECONDS: Final = 60.0
BUILD_SECONDS: Final = 300.0
#: What ``menu_loras`` ends its line with: a button only the PC has.
_PC_ONLY: Final = " Browse shows each one and why."
_READ_ERRORS = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    LookupError,
    AttributeError,
    RuntimeError,
    ImportError,
)


@dataclass(frozen=True)
class Inventory:
    resources: Mapping[str, Any]  # name -> LoRAResource
    snapshot: Any  # AssetRegistrySnapshot


_LOCK = threading.Lock()
_LAST: list[tuple[float, Inventory]] = []
_LABELS: list[int] = [0]  # ``DESK.changes`` when ``_LAST`` was read: a new label ends it at once


def _scan() -> Inventory:
    from src.utils.lora_scanner import get_lora_scanner

    scanner = get_lora_scanner()
    found = scanner.scan_loras(read_only=True)
    return Inventory(dict(found), scanner.registry.snapshot)


def inventory(*, fresh: bool = False) -> Inventory | None:
    """The PC's LoRAs as its picker reads them, or None when they cannot be read (then nothing is known)."""

    with _LOCK:
        now = time.monotonic()
        labels = DESK.changes
        if _LAST and not fresh and labels == _LABELS[0] and now - _LAST[0][0] < SCAN_SECONDS:
            return _LAST[0][1]
        try:
            found = _scan()
        except _READ_ERRORS as error:
            log.debug("The LoRA list could not be read (%s)", type(error).__name__)
            return None
        _LAST[:] = [(now, found)]
        _LABELS[0] = labels
        return found


def _resolve(name: str) -> Any:
    from src.app.phone_control.pack_fit import _resolve as resolve

    return resolve(name)


# -- the list ------------------------------------------------------------------------------------------------------


def _sendable(name: str) -> bool:
    """Whether a tag with this name survives the phone's prompt check (``validate.plain_words``) as it is."""

    return (
        0 < len(name) <= NAME_CHARS
        and name == " ".join(name.split())
        and ".." not in name
        and not any(char in '\\/<>:"' or not char.isprintable() for char in name)
    )


def _bounds(family: str) -> tuple[float, float]:
    from src.image_backends.lora_weight_range import lora_weight_range

    low, high = lora_weight_range(family)
    return (STEP if low == 0 else float(low)), float(high)  # 0 is the general range's excluded end


def loras_body(
    models: Mapping[str, str],
    found: Inventory,
    *,
    mode: str = "nsfw",
    resolve: Any = None,
    limit: int = 59 * 1024,
) -> tuple[dict[str, Any], bool]:
    """``({loras, checkpoints, groups, ...}, truncated)`` for ``models`` (checkpoint choice id -> name).

    Checkpoints with the same answer share a group; a group's ``fits`` are places in ``loras``."""

    from src.app.phone_control.run_pack import _file_label
    from src.gui_v2.lora_browser import menu_loras, target_profile, visible_resource

    visible = [item for item in found.resources.values() if visible_resource(item, mode)]
    listed = [item for item in visible if _sendable(item.name)]
    names = [item.name for item in listed]
    places = {name: place for place, name in enumerate(names)}
    groups: list[dict[str, Any]] = []
    checkpoints: list[dict[str, Any]] = []
    for choice, model in list(models.items())[:MAX_CHECKPOINTS]:
        try:
            policy = (resolve or _resolve)(model)
            fitting, note = menu_loras(listed, policy, target_profile(found.snapshot, model))
        except _READ_ERRORS as error:  # a checkpoint that cannot be read is not offered a list
            log.debug("No LoRA list for a checkpoint (%s)", type(error).__name__)
            continue
        family = str(policy.family or "")
        low, high = _bounds(family)
        group: dict[str, Any] = {
            "label": str(policy.display_name or family or "this checkpoint")[:60],
            "family": family[:32],
            "minimum": low,
            "maximum": high,
            "fits": [places[name] for name in fitting],
            "note": note.removesuffix(_PC_ONLY)[:300],
        }
        if group not in groups:
            groups.append(group)
        checkpoints.append({"id": choice, "name": _file_label(model), "group": groups.index(group)})
    body = {
        "loras": names,
        "not_listed": len(visible) - len(names),
        "step": STEP,
        "default": DEFAULT_WEIGHT,
        "checkpoints": checkpoints,
        "groups": groups,
    }
    truncated = False
    while names and len(encode_json(body)) > limit:
        truncated = True
        del names[-max(1, len(names) // 20) :]
        body["not_listed"] = len(visible) - len(names)
        for group in groups:
            group["fits"] = [place for place in group["fits"] if place < len(names)]
    # Cut first, as listed; then the names in the pickers' order, and each group's places moved with them.
    order = in_picker_order(range(len(names)), key=names.__getitem__)
    moved = {old: new for new, old in enumerate(order)}
    body["loras"] = [names[place] for place in order]
    for group in groups:
        group["fits"] = sorted(moved[place] for place in group["fits"])
    body["checkpoints"] = in_picker_order(checkpoints, key=itemgetter("name"))
    return body, truncated


def _sections(context: ControlContext) -> tuple[Section, ...]:
    from src.app.phone_control.pack_settings import resources_of
    from src.app.phone_control.run_pack import _named
    from src.assets.hidden_checkpoints import is_hidden

    found = inventory(fresh=True) if context.host is not None else None
    if found is None:
        return ()
    models = {
        choice: name
        for choice, name in _named(resources_of(context), "model").items()
        if not is_hidden(name)
    }
    state = getattr(context.app, "app_state", None)
    mode = str(getattr(state, "content_visibility_mode", None) or "nsfw")
    return (Section(SECTION, *loras_body(models, found, mode=mode)),)


def section_sources(context: ControlContext) -> tuple[SectionSource, ...]:
    seen = [-1]

    def build() -> tuple[Section, ...]:
        seen[0] = DESK.changes
        return _sections(context)

    return (
        SectionSource(build, BUILD_SECONDS, due=lambda: DESK.changes != seen[0], feature=FEATURE),
    )


# -- the check -----------------------------------------------------------------------------------------------------


def _key(tag: LoraTag) -> tuple[str, float]:
    return tag.name.casefold(), tag.weight


def added_tags(changed: Iterable[tuple[str | None, str | None]]) -> tuple[LoraTag, ...]:
    """The LoRA tags in the new words of ``(new, old)`` that the old words do not have."""

    found: dict[tuple[str, float], LoraTag] = {}
    for new, old in changed:
        had = {_key(tag) for tag in extract_lora_tags(old or "")[0]}
        for tag in extract_lora_tags(new or "")[0]:
            if _key(tag) not in had:
                found.setdefault(_key(tag), tag)
    return tuple(found.values())


def _located(name: str) -> tuple[Any | None, Inventory | None]:
    """``(the LoRA as the PC knows it, the inventory)``; the folders are read again before it is called gone."""

    found = None
    for fresh in (False, True):
        found = inventory(fresh=fresh)
        if found is None:
            return None, None
        wanted = name.casefold()
        resource = next(
            (item for key, item in found.resources.items() if key.casefold() == wanted), None
        )
        if resource is not None and resource.path.is_file():
            return resource, found
    return None, found


def problem(tags: Sequence[LoraTag], jobs: Iterable[tuple[str, str]], resolve: Any = None) -> str:
    """Why ``tags`` cannot run in ``jobs`` (``(checkpoint, prompt)``), or "" when they can or nothing is known."""

    from src.gui_v2.lora_browser import ResourceLoraResolver, project_adapter, target_profile
    from src.image_backends.model_policy import FAMILY_SDXL
    from src.image_backends.model_policy_lora import assess_lora_selection
    from src.image_backends.sdxl_lora_fit import check_sdxl_loras

    resources: dict[str, Any] = {}
    found: Inventory | None = None
    for tag in tags:
        resource, found = _located(tag.name)
        if found is None:
            return ""  # unread is not gone: the backend checks it again before the job runs
        if resource is None:
            return f"The LoRA {tag.name} is not on this PC now. Remove it or pick another."
        resources[tag.name] = resource
    if found is None:
        return ""
    for model, prompt in dict.fromkeys(jobs):
        try:
            policy = (resolve or _resolve)(model)
        except _READ_ERRORS as error:
            log.debug("No policy to check a LoRA against (%s)", type(error).__name__)
            continue
        target = target_profile(found.snapshot, model)
        for name, resource in resources.items():
            fit = project_adapter(resource, policy, target)
            if fit.unfit:
                why = f" {fit.reason}." if fit.reason else ""
                return f"The LoRA {name} does not fit {policy.display_name}.{why}"
        every = [(tag.name, tag.weight) for tag in extract_lora_tags(prompt)[0]]
        blocking = assess_lora_selection(
            policy, every, ResourceLoraResolver({**found.resources, **resources})
        ).blocking
        if blocking:
            return blocking
        if policy.family == FAMILY_SDXL:
            problems = check_sdxl_loras(prompt, resolver=None, model_name=model).problems
            if problems:
                return f"{problems[0][:1].upper()}{problems[0][1:]}."
    return ""


def check(
    action: str,
    version: int,
    changed: Iterable[tuple[str | None, str | None]],
    records: Iterable[Any],
) -> None:
    """Refuse (``setting_invalid`` with the reason) a LoRA the phone added that is gone or does not fit."""

    from src.app.phone_control.clip_helpers import refusal

    tags = added_tags(changed)
    if not tags:
        return
    jobs = [(str(job.base_model or ""), str(job.positive_prompt or "")) for job in records]
    why = problem(tags, jobs)
    if why:
        raise refusal(action, why, version)


def check_run(
    pack: Any,
    edits: Mapping[int, tuple[str | None, str | None, bool]],
    slots: Any,
    version: int,
    records: Iterable[Any],
) -> None:
    """``check`` for a pack run: each edited row against its own words, and the variations typed for it."""

    from src.app.phone_control.sections_packs import row_words

    changed: list[tuple[str | None, str | None]] = [
        (words[0], row_words(pack.rows[number - 1])[0]) for number, words in edits.items()
    ]
    for slot in slots or ():
        changed += [(str(value), "") for value in slot.get("values") or ()]
    check("run_pack", version, changed, records)


__all__ = [
    "FEATURE",
    "Inventory",
    "added_tags",
    "check",
    "check_run",
    "inventory",
    "loras_body",
    "problem",
    "section_sources",
]
