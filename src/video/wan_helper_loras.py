"""Up to two helper LoRAs, pinned or imported, on the Wan2.2 I2V-A14B 4-step graphs (WAN-LORA).

An additive option, declared beside the catalog specs so every published version stays byte-identical: a job without
helpers compiles exactly the graph it always did.  A slot is ``{"helper": id, "high": strength, "low": strength}``;
0 means that half is not used.  The choice is validated and frozen (with each file's name, size and SHA-256) at
admission, validated again by the compiler, and the files ComfyUI would serve are hashed before dispatch.  Anything
outside the policy is refused with a reason; nothing is dropped or clamped.

V64-LORA-LIBRARY: the operator's imported LoRAs (``src.assets.lora_library``) stand beside the built-in pins in the same
shape and under the same rules; their file is also looked at whenever the choice is validated.

Per expert the chain is: base expert, lightx2v 4-step LoRA (fixed at 1.0), helper 1, helper 2, then whatever consumed
the speed LoRA.  For plain LoRAs ComfyUI adds the weight deltas, so the order does not change the result.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any, Final

from src.assets.lora_library import (
    LoraLibraryError,
    file_problem,
    imported_helpers,
    is_imported_id,
)
from src.assets.wan_helper_lora_pins import WAN_HELPER_LORAS, WanHelperFile, WanHelperLora
from src.video.comfy_dependency_probe import unlisted_lora_names
from src.video.motion_source_preparation import sha256_file
from src.video.workflow_catalog_comfy_048 import COMFY_048_VERSIONS
from src.video.workflow_catalog_wan_a14b import (
    WAN_A14B_CK_LAUNCH_ID,
    WAN_A14B_CK_LIMITS_VERSION,
    WAN_A14B_FLF_FULL_PICTURE_VERSION,
    WAN_A14B_FLF_ID,
    WAN_A14B_FLF_LIMITS_VERSION,
    WAN_A14B_FLF_VERSION,
    WAN_A14B_FULL_PICTURE_CK_VERSION,
    WAN_A14B_FULL_PICTURE_ID,
    WAN_A14B_FULL_PICTURE_LIMITS_VERSION,
    WAN_A14B_FULL_PICTURE_STANDARD_ID,
    WAN_A14B_HIGH_LORA,
    WAN_A14B_ID,
    WAN_A14B_LIMITS_VERSION,
    WAN_A14B_LOW_LORA,
    WAN_A14B_STANDARD_LIMITS_VERSION,
    WAN_A14B_VERSION,
)
from src.video.workflow_frame_count import frame_count_policy

#: The clip length the default helper pair goes with (VIDEO-DEFAULT-81-HELPERS).
DEFAULT_HELPER_FRAMES: Final = 81
#: The form key a submission carries its slots under, and the stage-config / metadata key they are frozen as.
HELPER_LORAS_KEY: Final = "helper_loras"
MAX_HELPER_SLOTS: Final = 2
HELPER_STRENGTH_MIN: Final = 0.2
HELPER_STRENGTH_MAX: Final = 1.0
#: Per expert: the two slots' strengths together.
HELPER_COMBINED_MAX: Final = 1.5
HALVES: Final = ("high", "low")
_SPEED_LORA: Final = {"high": WAN_A14B_HIGH_LORA, "low": WAN_A14B_LOW_LORA}
#: Helper loader node ids, apart from every id the A14B templates use.
_NODE_BASE: Final = {"high": 100, "low": 200}
_LOADER: Final = "LoraLoaderModelOnly"
#: The two-expert lightx2v graphs that take helpers.  The speed arms and the SVI workflow do not.
_BASE_HELPER_WORKFLOWS: Final = frozenset(
    {
        (WAN_A14B_ID, WAN_A14B_VERSION),
        (WAN_A14B_CK_LAUNCH_ID, WAN_A14B_VERSION),
        (WAN_A14B_FULL_PICTURE_ID, WAN_A14B_VERSION),
        (WAN_A14B_FULL_PICTURE_ID, WAN_A14B_FULL_PICTURE_CK_VERSION),
        (WAN_A14B_FULL_PICTURE_STANDARD_ID, WAN_A14B_VERSION),
        (WAN_A14B_FLF_ID, WAN_A14B_FLF_VERSION),
        (WAN_A14B_FLF_ID, WAN_A14B_FLF_FULL_PICTURE_VERSION),
        # LIMITS-VIDEO: the longer-clip revisions run the same graphs.
        (WAN_A14B_ID, WAN_A14B_LIMITS_VERSION),
        (WAN_A14B_CK_LAUNCH_ID, WAN_A14B_CK_LIMITS_VERSION),
        (WAN_A14B_FULL_PICTURE_ID, WAN_A14B_FULL_PICTURE_LIMITS_VERSION),
        (WAN_A14B_FULL_PICTURE_STANDARD_ID, WAN_A14B_STANDARD_LIMITS_VERSION),
        (WAN_A14B_FLF_ID, WAN_A14B_FLF_LIMITS_VERSION),
    }
)
#: VIDEO-01-HELPERS: a ComfyUI v0.48.2 copy takes helpers exactly when the version it copies does.
HELPER_WORKFLOWS: Final = _BASE_HELPER_WORKFLOWS | {
    (workflow_id, version)
    for workflow_id, base, version in COMFY_048_VERSIONS
    if (workflow_id, base) in _BASE_HELPER_WORKFLOWS
}


def all_helpers() -> tuple[WanHelperLora, ...]:
    """The built-in helpers, then the operator's imported ones."""

    return (*WAN_HELPER_LORAS, *imported_helpers())


def helper_by_id(helper_id: Any) -> WanHelperLora | None:
    return next((item for item in all_helpers() if item.helper_id == helper_id), None)


def _checked_helper(helper_id: Any) -> WanHelperLora:
    """The helper, refused when it is unknown or its imported file is missing or changed."""

    if is_imported_id(helper_id):
        try:
            problem = file_problem(helper_id)
        except LoraLibraryError as exc:
            problem = str(exc)
        if problem:
            raise ValueError(problem)
    helper = helper_by_id(helper_id)
    if helper is None:
        raise ValueError(f"'{helper_id}' is not a pinned helper LoRA.")
    return helper


def accepts_helper_loras(spec: Any) -> bool:
    identity = (getattr(spec, "workflow_id", None), getattr(spec, "workflow_version", None))
    return identity in HELPER_WORKFLOWS


def _starts_with_defaults(spec: Any) -> bool:
    # The desktop passes its picker record, which carries the length projection, not the spec's policy.
    frames = getattr(spec, "frame_count", None) or frame_count_policy(spec) or {}
    return accepts_helper_loras(spec) and frames.get("default") == DEFAULT_HELPER_FRAMES


def missing_default_files() -> tuple[str, ...]:
    """The default helpers' files no ComfyUI ``loras`` folder on this PC holds, by name and size.

    Cheap, for a form: the hash is checked before the job runs (``helper_file_issues``). Folders that cannot be read,
    or of which none exists, prove nothing, so then nothing counts as missing.
    """

    from src.video.ltx25_loras import loras_folders

    try:
        folders = [folder for folder in loras_folders(None, "Helper LoRA") if folder.is_dir()]
    except (OSError, ValueError):
        return ()
    if not folders:
        return ()

    def held(folder: Path, item: WanHelperFile) -> bool:
        try:
            return (folder / item.name).stat().st_size == item.size_bytes
        except OSError:
            return False

    files = [
        item
        for helper in WAN_HELPER_LORAS[:MAX_HELPER_SLOTS]
        for item in (helper.high, helper.low)
        if item is not None
    ]
    return tuple(item.name for item in files if not any(held(folder, item) for folder in folders))


def default_helper_slots(spec: Any) -> list[dict[str, Any]]:
    """What a NEW clip's helper slots start with, on the PC and the phone: the first two built-in helpers at their own
    strengths, on a workflow that takes helpers and starts at ``DEFAULT_HELPER_FRAMES``; else nothing. Nothing either
    while one of their files is not on this PC: such a clip would be refused after it is queued.

    The forms prefill it and the operator can change it. Nothing else applies it: a job, recipe or saved form that
    names no helper still has none.
    """

    if not _starts_with_defaults(spec) or missing_default_files():
        return []
    return [
        {"helper": item.helper_id, **dict.fromkeys(HALVES, item.default_strength)}
        for item in WAN_HELPER_LORAS[:MAX_HELPER_SLOTS]
    ]


def helper_lora_projection(spec: Any) -> dict[str, Any] | None:
    """What an operator form needs to offer the slots, or None for a workflow without them."""

    if not accepts_helper_loras(spec):
        return None
    return {
        "slots": MAX_HELPER_SLOTS,
        "minimum": HELPER_STRENGTH_MIN,
        "maximum": HELPER_STRENGTH_MAX,
        "combined_maximum": HELPER_COMBINED_MAX,
        "default_slots": default_helper_slots(spec),
        "missing_defaults": missing_default_files() if _starts_with_defaults(spec) else (),
        "helpers": [
            {
                "id": item.helper_id,
                "label": item.label,
                "default": item.default_strength,
                "halves": [half for half in HALVES if getattr(item, half) is not None],
            }
            for item in all_helpers()
        ],
    }


def _strength(helper: WanHelperLora, half: str, raw: Any) -> float:
    present = getattr(helper, half) is not None
    text = str(raw if raw is not None else "").strip()
    if not text:
        return helper.default_strength if present else 0.0
    try:
        value = float(text)
    except ValueError as exc:
        raise ValueError(f"{helper.label}: the {half}-noise strength must be a number.") from exc
    if value == 0:
        return 0.0
    if not present:
        raise ValueError(
            f"{helper.label} has no {half}-noise file; set its {half}-noise strength to 0."
        )
    if not math.isfinite(value) or not HELPER_STRENGTH_MIN <= value <= HELPER_STRENGTH_MAX:
        raise ValueError(
            f"{helper.label}: the {half}-noise strength must be 0 (not used) or between "
            f"{HELPER_STRENGTH_MIN:g} and {HELPER_STRENGTH_MAX:g}."
        )
    return value


def _file_record(item: WanHelperFile) -> dict[str, Any]:
    return {"name": item.name, "size_bytes": item.size_bytes, "sha256": item.sha256}


def resolve_helper_loras(spec: Any, raw: Any) -> list[dict[str, Any]] | None:
    """Validate the operator's slots and return the frozen record, or None when no helper was chosen."""

    if raw is None or raw == "" or (isinstance(raw, Sequence) and not len(raw)):
        return None
    name = str(getattr(spec, "display_name", None) or getattr(spec, "workflow_id", "workflow"))
    if not accepts_helper_loras(spec):
        raise ValueError(f"'{name}' does not take helper LoRAs.")
    if not isinstance(raw, (list, tuple)) or not all(isinstance(slot, Mapping) for slot in raw):
        raise ValueError("Helper LoRAs must be a list of slots.")
    if len(raw) > MAX_HELPER_SLOTS:
        raise ValueError(f"At most {MAX_HELPER_SLOTS} helper LoRAs can be added.")
    frozen: list[dict[str, Any]] = []
    totals = dict.fromkeys(HALVES, 0.0)
    for slot in raw:
        unknown = sorted(set(slot) - {"helper", "files", *HALVES})
        if unknown:
            raise ValueError(f"Unknown helper LoRA setting: {', '.join(unknown)}.")
        helper = _checked_helper(slot.get("helper"))
        if any(entry["helper"] == helper.helper_id for entry in frozen):
            raise ValueError(f"{helper.label} is chosen twice.")
        strengths = {half: _strength(helper, half, slot.get(half)) for half in HALVES}
        if not any(strengths.values()):
            raise ValueError(f"{helper.label} has both strengths at 0; remove it instead.")
        for half in HALVES:
            totals[half] += strengths[half]
        frozen.append(
            {
                "helper": helper.helper_id,
                **strengths,
                "files": {
                    half: _file_record(getattr(helper, half)) for half in HALVES if strengths[half]
                },
            }
        )
    for half, total in totals.items():
        if total > HELPER_COMBINED_MAX + 1e-9:
            raise ValueError(
                f"The helpers' {half}-noise strengths add to {total:g}; the limit is "
                f"{HELPER_COMBINED_MAX:g}."
            )
    return frozen


def verified_record(spec: Any, frozen: Any) -> list[dict[str, Any]]:
    """The frozen record of a queued job, refused if it no longer matches the pins it was made from."""

    resolved = resolve_helper_loras(spec, frozen) or []
    if [dict(slot) for slot in frozen or ()] != resolved:
        raise ValueError(
            "This job's helper LoRA record does not match the pinned files; make the clip again."
        )
    return resolved


def helper_slots(frozen: Any) -> list[dict[str, Any]]:
    """A frozen record back in the form's own terms (what a re-run restores)."""

    return [
        {"helper": slot.get("helper"), **{half: slot.get(half) for half in HALVES}}
        for slot in (frozen or ())
        if isinstance(slot, Mapping)
    ]


def carry_helper_loras(spec: Any, record: Any) -> tuple[list[dict[str, Any]], str]:
    """``(slots, why none)``: what a clip made from another keeps of its helpers on ``spec`` (CONT-1).

    Never a refusal: a workflow that cannot take them gets none and the reason, for the Preview to say."""

    slots = helper_slots(record)
    if not slots:
        return [], ""
    try:
        resolve_helper_loras(spec, slots)
    except ValueError as wrong:
        return [], str(wrong)
    return slots, ""


def check_sequence_helpers(
    plan: Mapping[str, Any], frozen: Any, key: str = "helper_loras", noun: str = "Helper LoRAs"
) -> None:
    """A job holds one helper record, chained into every segment's graph (LIM-SEQ).

    The plan must have frozen that same record into every segment (``freeze_sequence_plan`` does, and refuses a
    segment on an engine without helpers, naming it); a plan that does not carry it is refused, never queued with the
    helpers dropped.  (A Storyboard take stored by CONT-1 has the job's record only and is never built again: it
    replays from its stored plan, where each segment inherits that record.)

    STORY-MIX: a storyboard shot that follows a driving clip takes no helpers and states none; the others must."""

    segments = [
        segment
        for segment in plan.get("segments") or ()
        if not (
            plan.get("storyboard")
            and isinstance(segment, Mapping)
            and segment.get("driver")
            and not segment.get(key)
        )
    ]
    wanted = [dict(slot) for slot in frozen or ()]
    carried = [
        [dict(slot) for slot in segment.get(key) or ()]
        for segment in segments
        if isinstance(segment, Mapping)
    ]
    if not segments or any(block != wanted for block in carried) or len(carried) != len(segments):
        raise ValueError(
            f"{noun} in a sequence are frozen into every segment when the plan is made, and this plan does "
            "not carry them. Nothing was queued."
        )


def apply_helper_loras(spec: Any, graph: Mapping[str, Any], frozen: Any) -> dict[str, Any]:
    """The compiled graph with one stock ``LoraLoaderModelOnly`` per used half, chained after the speed LoRA."""

    record = verified_record(spec, frozen)
    result = deepcopy(dict(graph))
    for half in HALVES:
        used = [slot for slot in record if slot[half]]
        if not used:
            continue
        speed = [
            node_id
            for node_id, node in result.items()
            if node.get("class_type") == _LOADER
            and node.get("inputs", {}).get("lora_name") == _SPEED_LORA[half]
        ]
        if len(speed) != 1 or result[speed[0]]["inputs"].get("strength_model") != 1.0:
            raise ValueError(
                f"The graph has no single {half}-noise lightx2v LoRA at 1.0 to put helpers after."
            )
        consumers = [
            (node_id, key)
            for node_id, node in result.items()
            for key, value in node.get("inputs", {}).items()
            if value == [speed[0], 0]
        ]
        tail = speed[0]
        for position, slot in enumerate(used, start=1):
            node_id = str(_NODE_BASE[half] + position)
            if node_id in result:
                raise ValueError(f"Helper node id {node_id} is already used by the graph.")
            result[node_id] = {
                "class_type": _LOADER,
                "inputs": {
                    "model": [tail, 0],
                    "lora_name": slot["files"][half]["name"],
                    "strength_model": slot[half],
                },
            }
            tail = node_id
        for node_id, key in consumers:
            result[node_id]["inputs"][key] = [tail, 0]
    return result


def helper_file_issues(frozen: Any, folders: Sequence[Path]) -> tuple[str, ...]:
    """Why the files ComfyUI would serve are not the pinned ones (empty when they all are).

    Every same-named file in every configured LoRA folder must hold the pinned bytes, so whichever one ComfyUI picks
    is the pinned one."""

    issues: list[str] = []
    for slot in frozen or ():
        for item in slot.get("files", {}).values():
            filename = item["name"]
            found = list(dict.fromkeys(root / filename for root in folders))
            found = [path for path in found if path.is_file()]
            if not found:
                issues.append(
                    f"Helper LoRA missing: {filename} (put it in a ComfyUI 'loras' folder; no automatic download)."
                )
            for path in found:
                try:
                    if path.stat().st_size != item["size_bytes"]:
                        issues.append(f"Helper LoRA size differs from the pinned file: {path}")
                    elif sha256_file(path) != item["sha256"]:
                        issues.append(f"Helper LoRA SHA-256 differs from the pinned file: {path}")
                except OSError as exc:
                    issues.append(f"Helper LoRA could not be verified: {path}: {exc}")
    return tuple(issues)


def unlisted_helper_files(frozen: Any, object_info: Mapping[str, Any]) -> tuple[str, ...]:
    """Pinned file names the running ComfyUI does not offer to ``LoraLoaderModelOnly``."""

    if not frozen:
        return ()
    names = (item["name"] for slot in frozen for item in slot.get("files", {}).values())
    return unlisted_lora_names(names, object_info)


__all__ = [
    "HELPER_COMBINED_MAX",
    "HELPER_LORAS_KEY",
    "HELPER_STRENGTH_MAX",
    "HELPER_STRENGTH_MIN",
    "HELPER_WORKFLOWS",
    "MAX_HELPER_SLOTS",
    "accepts_helper_loras",
    "all_helpers",
    "apply_helper_loras",
    "carry_helper_loras",
    "check_sequence_helpers",
    "helper_by_id",
    "helper_file_issues",
    "helper_lora_projection",
    "helper_slots",
    "missing_default_files",
    "resolve_helper_loras",
    "unlisted_helper_files",
    "verified_record",
]
