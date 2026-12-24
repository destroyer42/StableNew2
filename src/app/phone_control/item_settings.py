"""MORE-INFO-2: the full prompt and settings behind a picture or clip.

``item_settings`` is a prepare-only, read-only control for the phone's More info about one item, whose file is
re-hashed first. The PC finds the job that made the item (a clip through its published record or run manifest, a
picture through its embedded metadata or run manifest), reads that job's NJR snapshot from the job repository, and
answers ``result.item_settings``: the prompts and the settings, each field bounded, plus a recipe proposal the phone
may offer to save with ``recipe_save``. Nothing is queued, written or changed; no GPU, no backend.

A clip answers its engine, scene and motion words, negative prompt, length, seed, helper LoRAs, start picture (the
file name only) and, for a sequence or storyboard take, each shot's words, newest first. A picture answers its
checkpoint, sampler, scheduler, steps, CFG, size, seed, denoise, LoRAs, stages, prompts and the global prompt parts
the job applied. Refusals are ``choice_unavailable`` with ``result.item_settings = {code}`` (``no_job``: no job on
this PC made it; ``no_settings``: the job records none) and the phone shows the shorter panel it always had.

Why on demand, not published with every item: prompts run to thousands of characters and a take has several shots, so
publishing them would grow every item record and review list for a panel opened on few items; and the NJR in the job
repository stays the one record of how an item was made (a published copy would be a second, stale one).

Bounds: prompts 4,000 characters, negatives 2,000, motion words 300, each shot 2,000 (at most 8 shots), names 120,
sources 200; at most 4 helpers, 8 LoRAs and 8 stages; numbers are range-checked and a value out of range is left out;
paths are reduced to their file name. The schema's ``control_result_item_settings`` holds the same bounds.

Compatibility: the gateway lists the health feature ``item_settings``; the PC then sets
``review_lists.body.item_settings`` (only where it can also read frames); the phone asks only when that flag is set and
the device has the ``queue`` grant. An older PC or gateway, or a read-only device, shows More info unchanged.
"""

from __future__ import annotations

import logging
import math
import os
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.app.phone_control import clip_ltx_lora, clips
from src.app.phone_control.item_files import HASH_LIMIT
from src.app.phone_control.plan import ActionRefused, CompiledAction, ControlContext, ControlHandler
from src.app.review_gateway_protocol import ControlRequest
from src.app.site_library_reconcile import key_for
from src.app.site_media_files import SiteOutputError, checked_digest
from src.review.clip_frames import FRAMES_FOLDER, STILLS_FOLDER
from src.utils import shared_ranges as ranges
from src.video.ltx25_loras import LTX_LORAS_KEY

log = logging.getLogger(__name__)

CONTROL = "item_settings"
#: The bounds of the answer; the schema's ``control_result_item_settings`` holds the same.
PROMPT_MAX = ranges.MAX_PROMPT
NEGATIVE_MAX = ranges.MAX_NEGATIVE_PROMPT
MOTION_MAX = 1000
SHOT_MAX = 2000
MAX_SHOTS = 8
MAX_HELPERS = 4
MAX_LORAS = 8
MAX_STAGES = 8
NAME_MAX = 120
SOURCE_MAX = 200
NOTE_MAX = 500
CODES = frozenset({"no_job", "no_settings"})

_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_VIDEO_SUFFIXES = frozenset({".mp4", ".webm", ".mov", ".mkv", ".gif"})
_UNREADABLE = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError)
_SEED = re.compile(r"[0-9]{1,19}")
#: A sampler the Video Workflow stage records only as a placeholder: its steps and CFG mean nothing.
_PLACEHOLDER_SAMPLER = "workflow"
_GENERATING = ("txt2img", "img2img")


def refusal(code: str) -> ActionRefused:
    return ActionRefused("choice_unavailable", result={"code": code if code in CODES else "no_job"})


# -- bounded values ------------------------------------------------------------------------------------------------


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _listed(value: Any) -> Sequence[Any]:
    return value if isinstance(value, (list, tuple)) else ()


def _text(value: Any, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _int(value: Any, low: int = 0, high: int = 100_000_000) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    number = int(value)
    return number if low <= number <= high and number == value else None


def _number(value: Any, low: float = 0.0, high: float = 1_000_000.0) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return round(float(value), 4) if low <= value <= high else None


def _put(found: dict[str, Any], key: str, value: Any) -> None:
    if value not in (None, "", [], {}):
        found[key] = value


def _file_name(value: Any) -> str:
    """The last part of a recorded path, on either separator: never the folders, which name the PC's drives."""

    text = value.strip() if isinstance(value, str) else ""
    return re.split(r"[\\/]", text)[-1][:SOURCE_MAX] if text else ""


# -- the job -------------------------------------------------------------------------------------------------------


def job_of(repository: Any, job_id: str) -> Mapping[str, Any]:
    """The NJR snapshot of ``job_id`` (read only), or ``{}``."""

    if not job_id or repository is None:
        return {}
    try:
        snapshot = _mapping(getattr(repository.get_job(job_id), "snapshot", None))
    except _UNREADABLE:
        log.debug("Item settings could not read a job snapshot")
        return {}
    return _mapping(snapshot.get("normalized_job")) or snapshot


def find_job(repository: Any, path: Path, clip: bool) -> str:
    """The id of the job that made the item at ``path``, or ``""``."""

    from src.review.output_info import recorded_clip_job

    try:
        if clip:
            from src.review.clip_job import clip_source_job

            return clip_source_job(path, repository=repository)
        from src.pipeline.output_naming import recorded_naming
        from src.utils.image_metadata import extract_embedded_metadata

        read = extract_embedded_metadata(path)
        payload = _mapping(read.payload) if read.status == "ok" else {}
        return recorded_naming(payload).job_id or recorded_clip_job(path)
    except _UNREADABLE:
        log.debug("Item settings could not find the item's job")
        return ""


def _seed(repository: Any, path: Path, clip: bool) -> str:
    from src.review.output_info import OutputDescriber

    try:
        text = str(
            OutputDescriber(repository)
            .describe(path, kind="video" if clip else "image")
            .get("seed")
            or ""
        )
    except _UNREADABLE:
        return ""
    return text if _SEED.fullmatch(text) else ""


def _enabled(job: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [
        _mapping(stage)
        for stage in _listed(job.get("stages"))
        if isinstance(stage, Mapping) and stage.get("enabled", True) and stage.get("stage_type")
    ]


# -- a clip ----------------------------------------------------------------------------------------------------------


def _helpers(frozen: Any) -> list[dict[str, Any]]:
    found = []
    for slot in _listed(frozen)[:MAX_HELPERS]:
        slot = _mapping(slot)
        name = _text(slot.get("helper"), NAME_MAX)
        if not name:
            continue
        entry: dict[str, Any] = {"name": name}
        for half in ("high", "low"):
            _put(entry, half, _number(slot.get(half), -10.0, 10.0))
        found.append(entry)
    return found


def _shots(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    segments = [
        _mapping(item) for item in _listed(plan.get("segments")) if isinstance(item, Mapping)
    ]
    if len(segments) < 2 and not plan.get("storyboard"):
        return []
    numbered: list[tuple[int, str]] = []
    for position, segment in enumerate(segments):
        index = _int(segment.get("index"), 0, 10_000)
        words = _text(segment.get("prompt"), SHOT_MAX)
        if words:
            numbered.append((position if index is None else index, words))
    numbered.sort(key=lambda shot: shot[0], reverse=True)  # newest first
    return [{"index": index, "prompt": words} for index, words in numbered[:MAX_SHOTS]]


def clip_settings(job: Mapping[str, Any]) -> dict[str, Any]:
    """The bounded answer for one clip's job; ``{}`` when it records no video stage."""

    from src.video.motion_intent import split_composed_prompt

    stages = _enabled(job)
    stage = next(
        (item for item in stages if item.get("stage_type") in ("video_workflow", "svd_native")),
        None,
    )
    if stage is None:
        return {}
    extra = _mapping(stage.get("extra"))
    metadata = _mapping(_mapping(job.get("provenance")).get("metadata"))
    video = _mapping(metadata.get("video_workflow"))
    intent = _mapping(video.get("motion_intent"))
    recorded_phrase = _text(intent.get("motion_phrase"), MOTION_MAX)
    composed = extra.get("prompt") if isinstance(extra.get("prompt"), str) else stage.get("prompt")
    prompt, motion = split_composed_prompt(
        composed if isinstance(composed, str) else "", recorded_phrase
    )
    found: dict[str, Any] = {"kind": "clip"}
    _put(found, "engine", _text(video.get("display_name"), NAME_MAX))
    _put(found, "workflow", _text(extra.get("workflow_id") or video.get("workflow_id"), NAME_MAX))
    _put(
        found, "version", _text(extra.get("workflow_version") or video.get("workflow_version"), 40)
    )
    _put(found, "prompt", prompt[:PROMPT_MAX])
    _put(found, "motion", motion[:MOTION_MAX])
    negative = (
        extra.get("negative_prompt") if "negative_prompt" in extra else stage.get("negative_prompt")
    )
    _put(found, "negative", _text(negative, NEGATIVE_MAX))
    frames = _int(extra.get("frame_count") or video.get("frame_count"), 1)
    fps = _number(extra.get("fps") or video.get("fps"), 0.001, 1000.0)
    _put(found, "frames", frames)
    _put(found, "fps", fps)
    seconds = (
        round(frames / fps, 2) if frames and fps else _number(video.get("approximate_seconds"))
    )
    _put(found, "seconds", seconds)
    _put(found, "helpers", _helpers(extra.get("helper_loras") or video.get("helper_loras")))
    frozen_lora = _listed(extra.get(LTX_LORAS_KEY) or video.get(LTX_LORAS_KEY))
    _put(found, "ltx_lora", _ltx_lora(frozen_lora))
    preparation = _mapping(extra.get("source_preparation"))
    inputs = _listed(job.get("input_image_paths"))
    _put(
        found,
        "source",
        _file_name(preparation.get("original_source_path") or (inputs[0] if inputs else "")),
    )
    if str(stage.get("sampler_name") or "") != _PLACEHOLDER_SAMPLER:
        _put(found, "steps", _int(stage.get("steps"), 1, 1000))
        _put(found, "cfg", _number(stage.get("cfg_scale"), 0.0, 100.0))
    _put(found, "shots", _shots(_mapping(extra.get("sequence_metadata"))))
    preset = _text(_mapping(intent.get("preset")).get("id"), 64)
    _put(
        found,
        "recipe",
        _clip_recipe(
            found, preset, bool(_mapping(extra.get("interpolation")).get("enabled")), frozen_lora
        ),
    )
    return found


def _ltx_lora(frozen: Sequence[Any]) -> dict[str, Any]:
    slot = _mapping(frozen[0]) if frozen else {}
    name = _text(slot.get("name"), NAME_MAX)
    if not name:
        return {}
    entry: dict[str, Any] = {"name": name}
    _put(entry, "strength", _number(slot.get("strength"), -10.0, 10.0))
    return entry


def _clip_recipe(
    found: dict[str, Any], preset: str, smooth: bool, frozen_lora: Sequence[Any]
) -> dict[str, Any] | None:
    """A Make a clip recipe of this clip's own choices, checked as ``recipe_save`` checks one; ``None`` if it fails."""

    from src.app.clip_recipe_library import check_against
    from src.app.phone_control import recipe_forms
    from src.app.phone_control.validate import SettingError

    if not found.get("workflow") or found.get("shots"):
        return None  # a sequence's shots are not one clip's settings
    values: dict[str, Any] = {"workflow_id": found["workflow"], "smooth": smooth}
    if found.get("seconds"):
        values["duration_seconds"] = round(float(found["seconds"]), 1)
    if preset:
        values["preset"] = preset
    for key, name in (("motion", "motion"), ("prompt", "prompt"), ("negative", "negative")):
        if found.get(name):
            values[key] = found[name]
    for slot, helper in enumerate(found.get("helpers", ())[:2], 1):
        values[f"helper_{slot}"] = helper["name"]
        for half in ("high", "low"):
            if half in helper:
                values[f"helper_{slot}_{half}"] = helper[half]
    try:
        form = recipe_forms.clip_form("make_video")
        if form is None:
            return None
        keys = {setting["key"] for setting in form["settings"]}
        if "ltx_lora" in found:
            lora, note = recipe_forms.clip_ltx_lora_values(frozen_lora, str(found["workflow"]))
            lora.pop(clip_ltx_lora.HASH_KEY, None)  # the PC's own, never the phone's
            values.update(lora)
            if note:
                found["ltx_lora"]["note"] = note[:NOTE_MAX]
        if set(values) - keys:
            return None
        check_against(form, values)
        recipe_forms.check_helpers("make_video", values)
    except (SettingError, ActionRefused, *_UNREADABLE):
        log.debug("A clip's settings make no recipe this PC can save")
        return None
    return {"for": "make_video", "values": values}


# -- a picture -------------------------------------------------------------------------------------------------------


def _loras(provenance: Mapping[str, Any]) -> list[dict[str, Any]]:
    found = []
    for tag in _listed(provenance.get("lora_tags"))[:MAX_LORAS]:
        tag = _mapping(tag)
        name = _text(tag.get("name"), NAME_MAX)
        if name:
            entry: dict[str, Any] = {"name": name}
            _put(entry, "weight", _number(tag.get("weight"), -10.0, 10.0))
            found.append(entry)
    return found


def _applied(pipeline: Mapping[str, Any], half: str) -> bool:
    return any(
        pipeline.get(f"apply_global_{half}_{stage}") is True for stage in ("txt2img", "img2img")
    )


def image_settings(job: Mapping[str, Any]) -> dict[str, Any]:
    """The bounded answer for one picture's job; ``{}`` when it records no generating stage."""

    from src.utils.checkpoint_identity import checkpoint_stem
    from src.utils.reused_model import model_choice_of, reused_model

    stages = _enabled(job)
    made = next((item for item in stages if item.get("stage_type") in _GENERATING), None)
    if made is None:
        return {}
    workload = _mapping(job.get("workload"))
    config = _mapping(workload.get("config"))
    provenance = _mapping(job.get("provenance"))
    found: dict[str, Any] = {"kind": "image"}
    model = made.get("model") or config.get("model")
    if isinstance(model, str):
        model = reused_model(model, model_choice_of(provenance.get("metadata")))
    _put(found, "model", _text(checkpoint_stem(model) if isinstance(model, str) else "", NAME_MAX))
    _put(found, "sampler", _text(made.get("sampler_name") or config.get("sampler"), 80))
    _put(found, "scheduler", _text(made.get("scheduler") or config.get("scheduler"), 80))
    _put(found, "steps", _int(made.get("steps") or config.get("steps"), 1, 1000))
    _put(found, "cfg", _number(made.get("cfg_scale") or config.get("cfg_scale"), 0.0, 100.0))
    _put(found, "width", _int(config.get("width"), 1, 65536))
    _put(found, "height", _int(config.get("height"), 1, 65536))
    img2img = next((item for item in stages if item.get("stage_type") == "img2img"), None)
    if img2img is not None:
        _put(found, "denoise", _number(img2img.get("denoising_strength"), 0.0, 1.0))
    _put(found, "loras", _loras(provenance))
    names = [_text(item.get("stage_type"), 40) for item in stages]
    _put(found, "stages", list(dict.fromkeys(name for name in names if name))[:MAX_STAGES])
    _put(
        found, "prompt", _text(workload.get("positive_prompt") or config.get("prompt"), PROMPT_MAX)
    )
    _put(
        found,
        "negative",
        _text(workload.get("negative_prompt") or config.get("negative_prompt"), NEGATIVE_MAX),
    )
    pipeline = _mapping(config.get("pipeline"))
    if _applied(pipeline, "positive"):
        _put(found, "global_prompt", _text(config.get("global_positive_prompt"), NEGATIVE_MAX))
    if _applied(pipeline, "negative"):
        _put(found, "global_negative", _text(config.get("global_negative_prompt"), NEGATIVE_MAX))
    values: dict[str, Any] = {"mode": "regenerate"}
    for key, name in (("positive", "prompt"), ("negative", "negative")):
        if name in found:
            values[key] = found[name]
    # Edit prompt's own bounds: a value outside them is left for the picture's own settings.
    if ranges.MIN_STEPS <= found.get("steps", 0) <= ranges.MAX_STEPS:
        values["steps"] = found["steps"]
    if ranges.MIN_CFG <= found.get("cfg", -1) <= ranges.MAX_CFG:
        values["cfg"] = found["cfg"]
    if "positive" in values:
        # Saved with the picture as its item, so the PC adds the model; Edit prompt holds a 4,000-character prompt.
        found["recipe"] = {"for": "prompt_edit", "values": values}
    return found


# -- the control ---------------------------------------------------------------------------------------------------


def _published_picture(ledger: Any, root: Path, value: str) -> tuple[str, str] | None:
    """``(library_id, sha256)`` of the published picture the file at ``value`` is, matched by its bytes; a file that is
    gone, by where it was."""

    source = Path(os.path.abspath(value))
    try:
        key = key_for(source.relative_to(os.path.abspath(root)).as_posix())
    except ValueError:
        key = ""
    digest, known = "", None
    try:
        if source.is_file():
            with source.open("rb") as stream:
                digest = checked_digest(stream, size_limit=HASH_LIMIT)
            known = ledger.sent_image(digest)
        if known is None and key and (row := ledger.published(key)) is not None:
            if not digest or ledger.file_digest(key, row["sha256"]) == digest:
                known = key, str(row["sha256"])
        row = ledger.published(known[0]) if known else None
    except (OSError, SiteOutputError, sqlite3.Error):
        log.debug("Item settings could not match a clip's start picture")
        return None
    if known is None or row is None or row["state"] != "published" or row["sha256"] != known[1]:
        return None
    return known if row["kind"] == "image" else None


def start_picture(ledger: Any, root: Path | None, job: Mapping[str, Any]) -> dict[str, Any]:
    """CLIP-OPEN-SOURCE: ``start_item`` (ids only, never a path) and ``start_kind`` for the picture this clip's job
    started from; ``{}`` when the gateway was never sent it. A job that started from a prepared crop, which is not
    published, is answered with the picture the crop was made from."""

    if ledger is None or root is None:
        return {}
    stage = next(
        (s for s in _enabled(job) if s.get("stage_type") in ("video_workflow", "svd_native")), {}
    )
    preparation = _mapping(_mapping(stage.get("extra")).get("source_preparation"))
    inputs = _listed(job.get("input_image_paths"))
    first = str(inputs[0]) if inputs else ""
    original = str(preparation.get("original_source_path") or "")
    for value in (first, original):
        if value and (known := _published_picture(ledger, root, value)):
            frame = {FRAMES_FOLDER, STILLS_FOLDER} & set(Path(original or first).parts)
            return {
                "start_item": {"library_id": known[0], "sha256": known[1]},
                "start_kind": "frame" if frame else "picture",
            }
    return {}


def item_settings(
    repository: Any, path: Path, start_from: tuple[Any, Path | None] | None = None
) -> dict[str, Any]:
    """The answer for the item at ``path``. Raises ``ActionRefused`` (``no_job``, ``no_settings``)."""

    clip = path.suffix.lower() in _VIDEO_SUFFIXES
    job_id = find_job(repository, path, clip)
    job = job_of(repository, job_id)
    if not job:
        raise refusal("no_job")
    found = clip_settings(job) if clip else image_settings(job)
    if not found:
        raise refusal("no_settings")
    _put(found, "seed", _seed(repository, path, clip))
    if clip and start_from:
        found.update(start_picture(*start_from, job))
    return found


class ItemSettingsHandler(ControlHandler):
    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        if context.repository is None or item is None:
            raise ActionRefused("control_unavailable")
        if request.settings or request.recipe is not None or request.suggestion:
            raise ActionRefused("setting_unknown")
        path, digest = item
        suffix = path.suffix.lower()
        if suffix not in _IMAGE_SUFFIXES and suffix not in _VIDEO_SUFFIXES:
            raise ActionRefused("operation_unsupported")
        asked = request.params.get("start_picture") is True
        found = item_settings(
            context.repository,
            path,
            (context.ledger, context.output_root) if asked else None,
        )
        if request.params.get("again") is True and suffix in _VIDEO_SUFFIXES:
            if (again := clips.again_choices(context, path)) is not None:
                found["again"] = again  # PHONE-REDO-ENGINE
        what = "clip" if found["kind"] == "clip" else "picture"
        return CompiledAction(
            (),
            (f"The prompt and settings this {what} was made with.", "Nothing is queued."),
            (),
            (CONTROL, digest),
            reprocess=False,
            kind="followup",
            title="Full settings",
            queue_position="none",
            result=found,
        )


HANDLER = ItemSettingsHandler()

__all__ = ["CONTROL", "HANDLER", "clip_settings", "image_settings", "item_settings"]
