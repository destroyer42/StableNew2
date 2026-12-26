"""Bytes of one batch file to a ``BatchFile``, or ``BatchRejected``. Every key is known and every string bounded."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from src.app.batch_inbox import schema as s
from src.app.batch_inbox.paths import is_device_name, resolve_source_path
from src.app.batch_inbox.reasons import BatchRejected, RejectReason
from src.assets.lora_library import imported_helpers
from src.assets.wan_helper_lora_pins import WAN_HELPER_LORAS
from src.learning.sitting_outcomes import OutcomeNotRecorded, check_supports

_Roots = Sequence[str | os.PathLike[str]]


def _invalid(detail: str) -> BatchRejected:
    return BatchRejected(RejectReason.FIELD_INVALID, detail)


def _object(value: Any, where: str, keys: tuple[Sequence[str], Sequence[str]]) -> dict[str, Any]:
    required, optional = keys
    if not isinstance(value, dict):
        raise _invalid(f"{where} must be an object")
    unknown = sorted(set(value) - set(required) - set(optional))
    if unknown:
        raise BatchRejected(RejectReason.UNKNOWN_KEY, f"{where} has the unknown key {unknown[0]!r}")
    missing = [key for key in required if key not in value]
    if missing:
        raise BatchRejected(RejectReason.FIELD_MISSING, f"{where} needs {missing[0]!r}")
    return value


def _text(
    value: Any, where: str, limit: int, *, blank_ok: bool = False, multiline: bool = False
) -> str:
    if not isinstance(value, str):
        raise _invalid(f"{where} must be a string")
    if len(value) > limit:
        raise BatchRejected(RejectReason.STRING_TOO_LONG, f"{where} is over {limit} characters")
    if not blank_ok and not value.strip():
        raise _invalid(f"{where} is empty")
    for char in value:
        category = unicodedata.category(char)
        if category == "Cs" or (category == "Cc" and not (multiline and char in "\n\r\t")):
            raise _invalid(f"{where} has a control character")
    return value


def _matching(value: Any, where: str, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise _invalid(f"{where} is not in the allowed form")
    return value


def _choice(value: Any, where: str, choices: Sequence[str]) -> str:
    if not isinstance(value, str) or value not in choices:
        raise _invalid(f"{where} must be one of {', '.join(choices)}")
    return value


def _whole(value: Any, where: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise _invalid(f"{where} must be a whole number from {low} to {high}")
    return value


def _number(value: Any, where: str, low: float, high: float) -> float:
    if type(value) not in (int, float) or not low <= value <= high:
        raise _invalid(f"{where} must be a number from {low} to {high}")
    return float(value)


def _list(value: Any, where: str, limit: int) -> list[Any]:
    if not isinstance(value, list) or len(value) > limit:
        raise _invalid(f"{where} must be a list of at most {limit}")
    return value


def _unique_matching(
    value: Any, where: str, limit: int, pattern: re.Pattern[str]
) -> tuple[str, ...]:
    items = tuple(_matching(item, where, pattern) for item in _list(value, where, limit))
    if len(set(items)) != len(items):
        raise _invalid(f"{where} lists an entry twice")
    return items


def _path(value: Any, where: str, roots: _Roots) -> str:
    return str(resolve_source_path(_text(value, where, s.MAX_PATH), roots))


def _eval_suite_run(value: dict[str, Any], roots: _Roots) -> s.EvalSuiteRunIntent:
    filters = {
        name: _unique_matching(value[name], name, s.MAX_FILTER_IDS, s.EVAL_ID_PATTERN)
        for name in ("cases", "arms")
        if name in value
    }
    # An empty filter is refused: it reads as "none of them" to a writer and "all of them" to a planner.
    for name, items in filters.items():
        if not items:
            raise _invalid(f"{name} is empty; leave it out to run all")
    return s.EvalSuiteRunIntent(
        suite=_path(value["suite"], "suite", roots),
        suite_digest=_matching(value["suite_digest"], "suite_digest", s.DIGEST_PATTERN),
        cases=filters.get("cases", ()),
        arms=filters.get("arms", ()),
    )


def _helper_slot(slot: Any, where: str) -> dict[str, Any]:
    item = _object(slot, where, s.LORA_HELPER_KEYS)
    known = [helper.helper_id for helper in (*WAN_HELPER_LORAS, *imported_helpers())]
    helper = _choice(item["helper"], f"{where}.helper", known)
    checked: dict[str, Any] = {"helper": helper}
    for half in ("high", "low"):
        if half in item:
            strength = _number(item[half], f"{where}.{half}", 0, s.HELPER_STRENGTH_MAX)
            if 0 < strength < s.HELPER_STRENGTH_MIN:
                raise _invalid(
                    f"{where}.{half} must be 0 (not used) or from {s.HELPER_STRENGTH_MIN:g} to {s.HELPER_STRENGTH_MAX:g}"
                )
            checked[half] = strength
    if checked.keys() >= {"high", "low"} and not (checked["high"] or checked["low"]):
        raise _invalid(f"{where} has both strengths at 0; leave the helper out instead")
    return checked


def _loras(value: Any) -> tuple[dict[str, Any], ...]:
    """Wan helper slots, built-in or imported (``helper``, ``high``, ``low``).

    The builder repeats these checks and adds the workflow's own (does it take helpers): this refuses a malformed
    list before any planning.
    """

    slots = _list(value, "loras", s.MAX_HELPER_SLOTS)
    if not slots:
        raise _invalid("loras is empty; leave it out for none")
    checked = tuple(_helper_slot(slot, f"loras[{i}]") for i, slot in enumerate(slots))
    ids = [slot["helper"] for slot in checked]
    if len(set(ids)) != len(ids):
        raise _invalid("loras names a helper twice")
    for half in ("high", "low"):
        if sum(slot.get(half, 0.0) for slot in checked) > s.HELPER_COMBINED_MAX + 1e-9:
            raise _invalid(
                f"loras: the {half}-noise strengths add to more than {s.HELPER_COMBINED_MAX:g}"
            )
    return checked


def _seedvr2(value: Any) -> dict[str, Any]:
    item = _object(value, "seedvr2", s.SEEDVR2_KEYS)
    enabled = item.get("enabled", True)
    if type(enabled) is not bool:
        raise _invalid("seedvr2.enabled must be true or false")
    factor = item.get("factor", s.SEEDVR2_FACTOR)
    if type(factor) is not int or factor != s.SEEDVR2_FACTOR:
        raise _invalid(f"seedvr2.factor must be {s.SEEDVR2_FACTOR}: SeedVR2 here upscales 2x only")
    return {"enabled": enabled, "factor": factor}


def _smooth(value: Any) -> bool | dict[str, Any]:
    if type(value) is bool:
        return value
    if not isinstance(value, dict):
        raise _invalid("smooth must be true, false or an object with method and factor")
    item = _object(value, "smooth", s.SMOOTH_KEYS)
    checked: dict[str, Any] = {}
    if "method" in item:
        checked["method"] = _choice(item["method"], "smooth.method", s.SMOOTH_METHODS)
    if "factor" in item:
        factor = item["factor"]
        if type(factor) is not int or factor not in s.SMOOTH_FACTORS:
            raise _invalid("smooth.factor must be 2 or 4")
        checked["factor"] = factor
    return checked


def _video_fields(value: Any, roots: _Roots) -> dict[str, Any]:
    fields = _object(value, "fields", ((), s.VIDEO_FIELD_KEYS))
    checked: dict[str, Any] = {}
    for name, item in fields.items():
        if name == "prompt":
            checked[name] = _text(item, name, s.MAX_PROMPT, multiline=True)
        elif name == "negative_prompt":
            checked[name] = _text(item, name, s.MAX_NEGATIVE_PROMPT, blank_ok=True, multiline=True)
        elif name == "seed":
            checked[name] = _whole(item, name, 0, s.MAX_VIDEO_SEED)
        elif name == "frames":
            checked[name] = _whole(item, name, 1, s.MAX_FRAMES)
        elif name == "camera_strength":
            checked[name] = _number(item, name, 0, 1)
        elif name == "driver_lead_in_s":
            checked[name] = _number(item, name, 0, s.MAX_LEAD_IN_S)
        elif name == "smooth":
            checked[name] = _smooth(item)
        elif name == "loras":
            checked[name] = _loras(item)
        elif name == "seedvr2":
            checked[name] = _seedvr2(item)
        elif name in (s.CONTINUE_FIELD, "end_anchor_path", "pose_video_path"):
            checked[name] = _path(item, name, roots)
        elif name == "mid_anchor_paths":
            checked[name] = tuple(
                _path(entry, name, roots) for entry in _list(item, name, s.MAX_ANCHORS)
            )
        else:
            checked[name] = _matching(item, name, s.CHOICE_PATTERN)
    return checked


def _video_workflow(value: dict[str, Any], roots: _Roots) -> s.VideoWorkflowIntent:
    workflow = _matching(value["workflow"], "workflow", s.CATALOG_ID_PATTERN)
    intent = s.VideoWorkflowIntent(
        workflow=workflow,
        version=_matching(value["version"], "version", s.VERSION_PATTERN),
        fields=_video_fields(value.get("fields", {}), roots),
        sources=tuple(
            _path(entry, "sources", roots)
            for entry in _list(value.get("sources", []), "sources", s.MAX_SOURCES)
        ),
    )
    if s.CONTINUE_FIELD in intent.fields:
        _check_continuation(intent)
    return intent


def _check_continuation(intent: s.VideoWorkflowIntent) -> None:
    """Continue starts from the clip's own frame and settings: no picture, and nothing it could not apply."""

    if intent.sources:
        raise _invalid("continue_from takes no sources: it starts from the clip's own frame")
    extra = sorted(set(intent.fields) - set(s.CONTINUE_FIELD_KEYS))
    if extra:
        raise _invalid(f"continue_from cannot go with {extra[0]!r}")
    if isinstance(intent.fields.get("smooth"), Mapping):
        raise _invalid("continue_from takes smooth as true or false only")


def _mask(value: Any, roots: _Roots) -> s.MaskEdit:
    item = _object(value, "mask", s.MASK_KEYS)
    extra: dict[str, Any] = {}
    if "denoise" in item:
        extra["denoise"] = _number(item["denoise"], "mask.denoise", s.MIN_DENOISE, s.MAX_DENOISE)
    if "blur" in item:
        extra["blur"] = _whole(item["blur"], "mask.blur", 0, s.MAX_MASK_BLUR)
    if "padding" in item:
        extra["padding"] = _whole(item["padding"], "mask.padding", 0, s.MAX_MASK_PADDING)
    return s.MaskEdit(path=_path(item["path"], "mask.path", roots), **extra)


def _outpaint(value: Any) -> s.OutpaintEdit:
    item = _object(value, "outpaint", s.OUTPAINT_KEYS)
    extra: dict[str, Any] = {}
    for side in ("left", "right", "top", "bottom"):
        if side in item:
            extra[side] = _whole(item[side], f"outpaint.{side}", 0, s.MAX_OUTPAINT)
            if extra[side] % s.OUTPAINT_STEP:
                raise _invalid(f"outpaint.{side} must be a multiple of {s.OUTPAINT_STEP}")
    if not any(extra.values()):
        raise _invalid("outpaint adds nothing; give at least one side")
    if "denoise" in item:
        extra["denoise"] = _number(
            item["denoise"], "outpaint.denoise", s.MIN_DENOISE, s.MAX_DENOISE
        )
    if "blur" in item:
        extra["blur"] = _whole(item["blur"], "outpaint.blur", 0, s.MAX_MASK_BLUR)
    return s.OutpaintEdit(**extra)


def _controlnet(value: Any, roots: _Roots) -> s.ControlNetUnit:
    item = _object(value, "controlnet", s.CONTROLNET_KEYS)
    model = _text(item["model"], "controlnet.model", s.MAX_CONTROLNET_MODEL)
    if "/" in model or "\\" in model:
        raise _invalid("controlnet.model is a file name, not a path")
    extra: dict[str, float] = {}
    if "weight" in item:
        extra["weight"] = _number(
            item["weight"], "controlnet.weight", s.MIN_CONTROLNET_WEIGHT, s.MAX_CONTROLNET_WEIGHT
        )
    for name in ("guidance_start", "guidance_end"):
        if name in item:
            extra[name] = _number(item[name], f"controlnet.{name}", 0, 1)
    if extra.get("guidance_start", 0.0) >= extra.get("guidance_end", 1.0):
        raise _invalid("controlnet.guidance_start must be below guidance_end")
    return s.ControlNetUnit(
        modality=_choice(item["modality"], "controlnet.modality", s.CONTROLNET_MODALITIES),
        model=model,
        map=_path(item["map"], "controlnet.map", roots),
        **extra,
    )


def _image_edit(value: dict[str, Any], roots: _Roots) -> dict[str, Any]:
    """The one edit block of an ``image_recipe``, checked against the keys that cannot go with it."""

    named = [key for key in s.IMAGE_EDIT_KEYS if key in value]
    if not named:
        return {}
    if len(named) > 1:
        raise _invalid(f"{' and '.join(named)} cannot go together")
    key = named[0]
    if key == "controlnet":
        if "source" in value:
            raise _invalid("controlnet is txt2img: it takes no source")
        return {key: _controlnet(value[key], roots)}
    if "source" not in value:
        raise BatchRejected(RejectReason.FIELD_MISSING, f"{key} needs 'source'")
    if "width" in value:
        raise _invalid(f"{key} takes its size from the source; leave out width and height")
    return {key: _mask(value[key], roots) if key == "mask" else _outpaint(value[key])}


def _image_recipe(value: dict[str, Any], roots: _Roots) -> s.ImageRecipeIntent:
    if ("width" in value) != ("height" in value):
        raise _invalid("width and height go together")
    extra: dict[str, Any] = {}
    if "negative_prompt" in value:
        extra["negative_prompt"] = _text(
            value["negative_prompt"],
            "negative_prompt",
            s.MAX_NEGATIVE_PROMPT,
            blank_ok=True,
            multiline=True,
        )
    if "seed" in value:
        extra["seed"] = _whole(value["seed"], "seed", 0, s.MAX_IMAGE_SEED)
    for side in ("width", "height"):
        if side in value:
            extra[side] = _whole(value[side], side, s.MIN_SIDE, s.MAX_SIDE)
    if "source" in value:
        extra["source"] = _path(value["source"], "source", roots)
    recipe = _text(value["recipe"], "recipe", s.MAX_RECIPE_NAME)
    if "/" in recipe or "\\" in recipe:
        raise _invalid("recipe is a name or id, not a path")
    if "face_pass" in value:
        if type(value["face_pass"]) is not bool:
            raise _invalid("face_pass must be true or false")
        if value["face_pass"] and "source" in value:
            raise _invalid("face_pass is for new pictures: it takes no source")
        extra["face_pass"] = value["face_pass"]
    extra.update(_image_edit(value, roots))
    return s.ImageRecipeIntent(
        recipe=recipe,
        revision=_whole(value["revision"], "revision", 1, s.MAX_REVISION),
        prompt=_text(value["prompt"], "prompt", s.MAX_PROMPT, multiline=True),
        **extra,
    )


_INTENT_PARSERS: Mapping[str, Callable[[dict[str, Any], _Roots], s.Intent]] = {
    s.INTENT_EVAL_SUITE_RUN: _eval_suite_run,
    s.INTENT_VIDEO_WORKFLOW: _video_workflow,
    s.INTENT_IMAGE_RECIPE: _image_recipe,
}


def _intent(value: Any, roots: _Roots) -> s.Intent:
    if not isinstance(value, dict):
        raise _invalid("an intent must be an object")
    kind = value.get("kind")
    if not isinstance(kind, str) or kind not in _INTENT_PARSERS:
        raise BatchRejected(RejectReason.INTENT_KIND_UNKNOWN, f"unknown intent kind {kind!r:.80}")
    return _INTENT_PARSERS[kind](_object(value, kind, s.INTENT_KEYS[kind]), roots)


def _intents(value: Any, roots: _Roots) -> tuple[s.Intent, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= s.MAX_INTENTS:
        raise BatchRejected(
            RejectReason.INTENT_COUNT_INVALID, f"a batch holds 1 to {s.MAX_INTENTS} intents"
        )
    intents: list[s.Intent] = []
    for index, item in enumerate(value):
        try:
            intents.append(_intent(item, roots))
        except BatchRejected as exc:
            raise BatchRejected(exc.reason, exc.detail, intent_index=index) from exc
    return tuple(intents)


def _authorization(value: Any, plan_digest: str) -> s.Authorization:
    try:
        item = _object(value, "authorization", s.AUTHORIZATION_KEYS)
        authorization = s.Authorization(
            kind=_choice(item["kind"], "authorization.kind", s.AUTHORIZATION_KINDS),
            reference=_text(item["reference"], "authorization.reference", s.MAX_REFERENCE),
        )
    except BatchRejected as exc:
        if exc.reason is not RejectReason.FIELD_INVALID:
            raise
        raise BatchRejected(RejectReason.AUTHORIZATION_INVALID, exc.detail) from exc
    if authorization.kind == s.OWNER_PLAN and not plan_digest:
        raise BatchRejected(
            RejectReason.AUTHORIZATION_INVALID, "owner_plan names the plan by plan_digest"
        )
    return authorization


def _review(value: Any) -> s.Review:
    item = _object(value, "review", s.REVIEW_KEYS)
    kind = _choice(item["kind"], "review.kind", s.REVIEW_KINDS)
    if kind != "rating":
        if "sitting" in item:
            raise _invalid("only a rating review has a sitting")
        return s.Review(kind)
    return s.Review(kind, _choice(item.get("sitting"), "review.sitting", s.SITTING_KINDS))


def _supports(value: Any) -> str:
    text = _text(value, "supports", s.MAX_CAPABILITY, blank_ok=True)
    try:
        return check_supports(text)
    except OutcomeNotRecorded as exc:
        raise _invalid("supports names profile:NAME@REV or workflow:ID@VERSION") from exc


def check_batch_id(value: Any) -> str:
    """``[a-z0-9][a-z0-9._-]{0,63}``, and not a Windows device name (the id is a file name)."""

    if (
        not isinstance(value, str)
        or not s.BATCH_ID_PATTERN.fullmatch(value)
        or is_device_name(value)
    ):
        raise BatchRejected(RejectReason.BATCH_ID_INVALID, f"batch_id {value!r:.80} is not allowed")
    return value


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("a key is repeated in one object")
    return result


def _finite(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("a number is not finite")
    return number


def _decode(data: bytes) -> Mapping[str, Any]:
    if len(data) > s.MAX_FILE_BYTES:
        raise BatchRejected(RejectReason.FILE_TOO_LARGE, "a batch file is at most 1 MiB")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BatchRejected(RejectReason.ENCODING_INVALID, "a batch file is UTF-8") from exc
    try:
        value = json.loads(
            text, object_pairs_hook=_unique_pairs, parse_constant=_finite, parse_float=_finite
        )
    except (ValueError, RecursionError) as exc:
        raise BatchRejected(RejectReason.JSON_INVALID, str(exc)) from exc
    if not isinstance(value, dict):
        raise BatchRejected(RejectReason.JSON_INVALID, "a batch file is one JSON object")
    return value


def canonical_digest(value: Mapping[str, Any]) -> str:
    """Identity of a file's content, whatever its spacing and key order."""

    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def content_digest(data: bytes) -> str | None:
    """The identity of a file's content without judging it, or ``None`` when it is not a JSON object."""

    try:
        return canonical_digest(_decode(data))
    except (ValueError, RecursionError):  # BatchRejected is a ValueError
        return None


def parse_batch_bytes(
    data: bytes, *, source_roots: Iterable[str | os.PathLike[str]]
) -> s.BatchFile:
    """Check one batch file. With no ``source_roots`` every path is refused."""

    value = _decode(data)
    # The version is judged first, so a newer major says so rather than naming its first new key.
    if value.get("schema") != s.SCHEMA:
        raise BatchRejected(RejectReason.SCHEMA_UNSUPPORTED, f"schema must be {s.SCHEMA}")
    _object(value, "the batch", s.HEADER_KEYS)
    batch_id = check_batch_id(value["batch_id"])
    plan_digest = ""
    if "plan_digest" in value:
        plan_digest = _matching(value["plan_digest"], "plan_digest", s.DIGEST_PATTERN)
    review = _review(value["review"])
    capability = value.get("capability")
    if capability is not None:
        capability = _text(capability, "capability", s.MAX_CAPABILITY)
        if review.kind != "rating":
            raise BatchRejected(
                RejectReason.CAPABILITY_WITHOUT_RATING, "a capability needs a rating review"
            )
    header: dict[str, Any] = {
        "batch_id": batch_id,
        "label": _text(value["label"], "label", s.MAX_LABEL),
        "reason": _text(value["reason"], "reason", s.MAX_REASON),
        "created_by": _text(value["created_by"], "created_by", s.MAX_LABEL),
        "authorization": _authorization(value["authorization"], plan_digest),
        "review": review,
        "plan_digest": plan_digest,
        "accepted_warnings": _unique_matching(
            value.get("accepted_warnings", []),
            "accepted_warnings",
            s.MAX_WARNINGS,
            s.WARNING_CODE_PATTERN,
        ),
        "supports": _supports(value.get("supports", "")),
        "capability": capability,
    }
    intents = _intents(value["intents"], tuple(source_roots))
    # Last: by now every string is known to encode.
    return s.BatchFile(digest=canonical_digest(value), intents=intents, **header)
