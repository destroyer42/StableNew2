"""PHONE-CONTROL P4: the video engines a phone may choose, and the ``engines`` catalog section (design 5.1).

Which engines they are comes from the Make-mode table the desktop shares (``src/video/make_modes.py``, VUX-1): the
Prompt-only motion mode's engines, kept to those the phone can fill (an image, words, a seed, a size and a length).
Engines that need a driving video are not offered, nor are retired ones. No path crosses. PHONE-END-PICTURE: a gateway
that lists ``clip_end_picture`` also gets the PC's start and end image engines, marked ``end_picture``.

PHONE-HELPERS: for a gateway that lists ``clip_helpers`` the section also says which engines take Wan2.2 helper LoRAs
and publishes their catalog (``clip_helpers.catalog``); an older gateway's schema would refuse those members.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, TypeVar

from src.app.phone_control import clip_camera, clip_end, clip_files, clip_helpers, clip_ltx_lora
from src.app.phone_control.plan import Section
from src.app.site_phone_video import phone_end_specs, phone_file_specs, phone_specs
from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.controller.video_workflow_controller import VideoWorkflowController
from src.utils import review_gateway_flags as gateway_flags
from src.utils import shared_ranges as ranges
from src.utils.picker_order import in_picker_order
from src.video import camera_guide
from src.video.ltx25_loras import accepts_ltx_loras
from src.video.make_modes import build_mode_catalog, mode_engine, phone_supports
from src.video.motion_intent import LengthPolicy, duration_options, length_policy
from src.video.motion_presets import PRESETS
from src.video.video_workflow_intent import negative_prompt_has_no_effect
from src.video.wan_helper_loras import accepts_helper_loras, default_helper_slots
from src.video.workflow_contracts import WorkflowSpec
from src.video.workflow_picker import recommended_workflow_id
from src.video.workflow_tasks import (
    TASK_ANIMATE,
    TASK_BETWEEN,
    choose_workflow,
    eligible_workflows,
)

#: The gateway part that takes the ``clip_batch`` control, and how many pictures one Make clips takes (OD-B1).
BATCH_FEATURE = gateway_flags.CLIP_BATCH
#: The gateway part that takes a motion line for each picture of a ``clip_batch`` (PHONE-BATCH-MOTION).
ITEM_MOTION_FEATURE = gateway_flags.CLIP_MOTION
LTX_LORA_FEATURE = gateway_flags.CLIP_LTX_LORA
MAX_BATCH_ITEMS = ranges.MAX_PHONE_ACTION_ITEMS
#: The section's transport bounds, not quotas.
MAX_ENGINES = 16
_MAX_WARNINGS = 6


@dataclass(frozen=True)
class Engine:
    """One engine a phone clip may run: its catalog record, spec, length policy and the section's entry."""

    workflow_id: str
    record: Mapping[str, Any]
    spec: WorkflowSpec
    policy: LengthPolicy
    entry: Mapping[str, Any]

    @property
    def label(self) -> str:
        return str(self.entry["label"])

    @property
    def key(self) -> str:
        """What the phone picks by: the workflow id, or ``<id>--<version>`` for an experimental version that shares its id
        with the default one (VIDEO-10A-PHONE-2)."""

        return str(self.entry["id"])


@dataclass(frozen=True)
class EngineCatalog:
    #: Every installed record, as the desktop picker reads them (the automatic engine choice is made from all).
    records: tuple[Mapping[str, Any], ...]
    #: The engines a phone may choose, the recommended one first.
    engines: tuple[Engine, ...]
    #: PHONE-END-PICTURE: the engines that go from the start picture to a chosen end picture. Kept apart: nothing that
    #: makes a clip from one picture alone may offer them.
    ending: tuple[Engine, ...] = ()

    def get(self, key: str) -> Engine | None:
        """The engine the phone picked by ``key`` (an id, or ``<id>--<version>``); a plain id is the default version."""

        return next((item for item in (*self.engines, *self.ending) if item.key == key), None)

    def of(self, workflow_id: str, version: str) -> Engine | None:
        """The engine a compiled clip ran: a job carries the workflow id and version, never the phone's key."""

        return self.get(version_key(workflow_id, version)) or self.get(workflow_id)

    @property
    def default(self) -> Engine | None:
        return next((item for item in self.engines if item.entry["recommended"]), None)


def _label(text: Any) -> str:
    return " ".join(str(text).replace("\\", " ").replace("/", " ").split())[:80]


def _length(policy: LengthPolicy) -> dict[str, Any]:
    presets = duration_options(policy)
    return {
        "min_s": policy.seconds(policy.minimum),
        "max_s": policy.seconds(policy.maximum),
        "default_s": policy.seconds(policy.default),
        "default_frames": policy.default,
        "fps": policy.fps,
        "presets_s": [policy.seconds(item.frames) for item in presets],
        "presets_frames": [item.frames for item in presets],
    }


#: Between the workflow id and the version in an engine's key. Not ``@``: the contract's id pattern is
#: ``[A-Za-z0-9_.-]``, so this key crosses every gateway unchanged (no schema change).
VERSION_SEPARATOR = "--"


def version_key(workflow_id: str, version: str) -> str:
    return f"{workflow_id}{VERSION_SEPARATOR}{version}"


def _entry(
    offered: Mapping[str, Any],
    record: Mapping[str, Any],
    policy: LengthPolicy,
    recommended: str,
    *,
    key: str = "",
) -> dict[str, Any]:
    workflow_id = str(offered["workflow_id"])
    warnings = [
        " ".join(str(item.get("title") or "").split())[:200]
        for item in record.get("policy_warnings") or ()
    ]
    return {
        "id": key or workflow_id,
        "label": _label(offered["label"]),
        "approved": bool(offered["approved"]),
        "experimental": bool(offered["experimental"]),
        # Offered only once "Show experimental" is on (N13); never decided by the phone.
        "needs_show_experimental": bool(offered["needs_show_experimental"]),
        "recommended": not key and workflow_id == recommended,
        # LTX-2.5's licence is accepted once (licence_attestation.py): no tick. The fact stays in "warnings".
        "attest": None,
        "warnings": [item for item in warnings if item][:_MAX_WARNINGS],
        "length": _length(policy),
        "supports": list(phone_supports(record)),
        "motion_presets": [
            {"id": preset.preset_id, "version": preset.version, "label": preset.label}
            for preset in PRESETS
        ],
    }


#: In ``engines[].supports``: the engine samples at CFG 1, so its negative box does nothing.
NO_NEGATIVE_TOKEN = "no_negative"


_Item = TypeVar("_Item")


def _group(entry: Mapping[str, Any]) -> tuple[bool, bool, bool]:
    return not entry["recommended"], not entry["approved"], bool(entry["needs_show_experimental"])


def _shown(
    items: Sequence[_Item], entry: Callable[[_Item], Mapping[str, Any]], *, grouped: bool = True
) -> list[_Item]:
    """The first one stays first (what a form starts on); the rest by name, inside their groups when ``grouped``."""

    rest = in_picker_order(items[1:], key=lambda item: entry(item)["label"])
    if grouped:
        rest.sort(key=lambda item: _group(entry(item)))
    return [*items[:1], *rest]


def shown_engines(engines: Sequence[Engine]) -> list[Engine]:
    """``engines`` (already cut) as a picker lists them."""

    return _shown(engines, lambda item: item.entry)


def _build(registry: Any) -> EngineCatalog:
    controller = VideoWorkflowController(app_controller=None, workflow_registry=registry)
    records = tuple(controller.list_workflow_specs())
    by_id = {str(record["workflow_id"]): record for record in records}
    modes = build_mode_catalog(records).to_dict()["modes"]
    recommended = recommended_workflow_id(records)

    def offered(task: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = next(m for m in modes if m["task_id"] == task)["engines"]
        return found

    engines = _engines(offered(TASK_ANIMATE), phone_specs(registry), by_id, recommended)
    ending = _engines(offered(TASK_BETWEEN), phone_end_specs(registry), by_id, "")
    first = choose_workflow(TASK_BETWEEN, records)  # the PC's own choice for this task comes first
    ending.sort(key=lambda item: first is None or item.workflow_id != first.workflow_id)
    engines.extend(_version_engines(controller, phone_file_specs(registry), engines))
    engines.sort(key=lambda found: _group(found.entry))
    return EngineCatalog(records, tuple(engines[:MAX_ENGINES]), tuple(ending))


def _engines(
    offered: Sequence[Mapping[str, Any]],
    fillable: Mapping[tuple[str, str], WorkflowSpec],
    by_id: Mapping[str, Mapping[str, Any]],
    recommended: str,
) -> list[Engine]:
    engines: list[Engine] = []
    for item in offered:
        spec = fillable.get((item["workflow_id"], item["workflow_version"]))
        record = by_id.get(item["workflow_id"])
        policy = None if record is None else length_policy(record.get("frame_count"))
        if spec is None or record is None or policy is None:
            continue
        entry = _entry(item, record, policy, recommended)
        engines.append(Engine(item["workflow_id"], record, spec, policy, entry))
    return engines


def _version_engines(
    controller: VideoWorkflowController,
    fillable: Mapping[tuple[str, str], WorkflowSpec],
    engines: list[Engine],
) -> list[Engine]:
    """VIDEO-10A-PHONE-2: an experimental version the picker never lists because its workflow id has a default version
    and takes video files (A14B 1.12.0 Time-to-Move) gets its own entry, keyed ``<id>--<version>``. It is shown only where the phone shows
    experimental engines (``needs_show_experimental``), labelled as the PC labels it, and never recommended."""

    shown = {item.workflow_id: item for item in engines}
    extra: list[Engine] = []
    for (workflow_id, version), spec in sorted(fillable.items()):
        base = shown.get(workflow_id)
        if base is None or version == base.spec.workflow_version or not spec.is_experimental:
            continue
        record = controller.workflow_record(workflow_id, version)
        policy = length_policy(record.get("frame_count"))
        if policy is None or not eligible_workflows(TASK_ANIMATE, [record]):
            continue
        offered = mode_engine(record)
        entry = _entry(
            {
                "workflow_id": workflow_id,
                "label": offered.label,
                "approved": False,
                "experimental": True,
                "needs_show_experimental": True,  # version-picker only on the PC: behind the same opt-in
            },
            record,
            policy,
            "",
            key=version_key(workflow_id, version),
        )
        extra.append(Engine(workflow_id, record, spec, policy, entry))
    return extra


@lru_cache(maxsize=1)
def _default_catalog() -> EngineCatalog:
    return _build(DefaultWorkflowRegistryPort())


def engine_catalog(registry: Any = None) -> EngineCatalog:
    """The engines of ``registry``; the installed catalog (which does not change while the app runs) is read once."""

    return _default_catalog() if registry is None else _build(registry)


def engines_section(
    registry: Any = None,
    *,
    helpers: bool = False,
    batch: bool = False,
    item_motion: bool = False,
    ltx_lora: bool = False,
    end_picture: bool = False,
) -> Section:
    """``helpers``: for a gateway that takes the helper LoRA members. ``batch`` (PHONE-BATCH PB-2, ``clip_batch``): for
    a gateway that takes the ``clip_batch`` control; the section then says this PC makes clips of many pictures.
    ``ltx_lora`` (VIDEO-LORA-LTX25-PHONE, ``clip_ltx_lora``): for a gateway that takes the LTX LoRA members.
    ``end_picture`` (PHONE-END-PICTURE, ``clip_end_picture``): for a page that asks for the end picture."""

    catalog = engine_catalog(registry)
    entries = [dict(item.entry) for item in catalog.engines]
    found = clip_helpers.catalog([item.spec for item in catalog.engines]) if helpers else None
    body: dict[str, Any] = {"engines": entries}
    for entry, item in zip(entries, catalog.engines, strict=True):
        if negative_prompt_has_no_effect(item.record):  # said in the existing list, no new member
            entry["supports"] = [*entry["supports"], NO_NEGATIVE_TOKEN]
        if clip_files.file_controls(
            item.spec
        ):  # VIDEO-10A-PHONE: said in the existing list, no new member
            entry["supports"] = [*entry["supports"], clip_files.SUPPORTS_TOKEN]
        if camera_guide.declared(item.spec):  # UNI3C-MORE-MOVES: the same list, no new member
            entry["supports"] = [*entry["supports"], clip_camera.SUPPORTS_TOKEN]
    if found is not None:
        for entry, item in zip(entries, catalog.engines, strict=True):
            entry["helpers"] = accepts_helper_loras(item.spec)
            if entry[
                "helpers"
            ]:  # VARY-HELPERS: said in an existing list, so no new contract member
                entry["supports"] = [*entry["supports"], clip_helpers.VARY_TOKEN]
                if default_helper_slots(item.spec):
                    entry["supports"] = [*entry["supports"], clip_helpers.DEFAULT_TOKEN]
        body["helper_loras"] = found
    if ltx_lora:
        lora = clip_ltx_lora.catalog([item.spec for item in catalog.engines])
        if lora is not None:
            for entry, item in zip(entries, catalog.engines, strict=True):
                entry["ltx_lora"] = accepts_ltx_loras(item.spec)
            body["ltx_lora"] = lora
    if batch:
        body["batch"] = {"max_items": MAX_BATCH_ITEMS}
        if item_motion:  # PHONE-BATCH-MOTION: this PC takes a motion line for each picture
            body["batch"]["item_motion"] = True
    body["engines"] = entries = _shown(entries, lambda item: item)
    if end_picture:  # said in the existing lists, no new member; last, so the one-picture engines keep their places
        room = MAX_ENGINES - len(entries)
        ending = catalog.ending[: max(0, room)]
        for item in _shown(ending, lambda item: item.entry, grouped=False):
            entry = {**item.entry, "supports": [*item.entry["supports"], clip_end.SUPPORTS_TOKEN]}
            if negative_prompt_has_no_effect(item.record):
                entry["supports"].append(NO_NEGATIVE_TOKEN)
            if helpers:
                entry["helpers"] = False
            if ltx_lora:
                entry["ltx_lora"] = False
            entries.append(entry)
    return Section("engines", body)


__all__ = [
    "BATCH_FEATURE",
    "ITEM_MOTION_FEATURE",
    "LTX_LORA_FEATURE",
    "MAX_BATCH_ITEMS",
    "MAX_ENGINES",
    "Engine",
    "EngineCatalog",
    "engine_catalog",
    "engines_section",
    "shown_engines",
    "version_key",
]
