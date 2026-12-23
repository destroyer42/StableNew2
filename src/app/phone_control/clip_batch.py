"""PHONE-BATCH PB-2: the ``clip_batch`` control, Make clips.

One clip sheet for up to 50 pictures: the phone names the pictures and one ``make_video`` setting set, and the PC makes
one canonical clip job for each, admitted together as one phone request through ``admit_phone_records`` into
``JobService.submit_njrs`` (no second queue or runner). Each clip is compiled by the same code as Make a clip
(``clips.make_clip``), so equal values give a picture the same job; what differs is the new seed each picture gets
(unless the phone typed one), its own recorded prompt (unless the phone typed one) and the batch descriptor that makes
the jobs one Video Workflow batch in History and one group in the phone's inbox.

* An item that cannot be made is **skipped** and named with its reason; the others queue. A setting that is wrong for
  the whole request, or every item skipped, refuses the whole request and queues nothing.
* PHONE-BATCH-MOTION: ``item_motion`` may give a picture its own motion words. It takes the place of the shared
  ``motion`` for that picture only; a picture without a line is made with the shared settings, unchanged.
* The skipped list is part of the compiled identity, so a confirm whose list differs from the prepare's answers
  ``summary_changed`` with the new summary.
* Per-picture crop warnings are folded into one, because the summary shows at most eight warnings and Queue records
  every compiled warning as accepted.
* The time estimate (``clip_estimate``) and the queue length travel in ``result``, not in the summary lines, so a
  changed median never forces a second confirm.

Nothing here admits or queues. Worker-safe; never Tk.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from src.app.phone_control import clip_end, clip_estimate, clip_helpers
from src.app.phone_control.clip_assembly import Clip, assemble, group_descriptor, short
from src.app.phone_control.clip_sets import SETTINGS_VERSION, preset_label
from src.app.phone_control.clips import default_engine, is_image, make_clip
from src.app.phone_control.item_files import resolve_item
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    closed_detail,
)
from src.app.phone_control.sections_engines import MAX_BATCH_ITEMS, engine_catalog
from src.app.phone_control.validate import SettingError, plain_words
from src.app.review_gateway_protocol import ControlRequest
from src.app.site_media_files import SiteOutputError
from src.pipeline.policy_warnings import (
    CODE_VIDEO_SOURCE_CROPPED,
    PolicyWarning,
    accepted_warning_records,
)
from src.queue.job_model import JobStatus
from src.video.motion_presets import NO_PRESET_ID
from src.video.motion_rerun import SEED_MAX
from src.video.workflow_catalog_wan_a14b import WAN_A14B_MAX_CROP_FRACTION

#: One picture's own motion line: the gateway schema (``item_motion[].motion``) still says 300.
ITEM_MOTION_MAX: Final = 300
CONTROL: Final = "clip_batch"
#: One item that cannot be made is skipped; any other refusal is about the whole request.
ITEM_DETAILS: Final = frozenset(
    {
        "choice_unavailable",
        "source_changed",
        "not_an_image",
        "prompt_required",
        "no_change",
        "compile_failed",
    }
)
#: How the summary says why an item was skipped: ``(one, several)``.
_WHY: Final[Mapping[str, tuple[str, str]]] = {
    "choice_unavailable": ("is not on the PC any more", "are not on the PC any more"),
    "source_changed": (
        "changed on the PC after it was published",
        "changed on the PC after they were published",
    ),
    "not_an_image": ("is not a picture", "are not pictures"),
    "prompt_required": ("has no recorded prompt", "have no recorded prompt"),
    "no_change": ("is the same picture as another one", "are the same picture as another one"),
    "compile_failed": ("could not be prepared", "could not be prepared"),
}
_SKIPPED_LIMIT: Final = MAX_BATCH_ITEMS


def _pictures(request: ControlRequest) -> list[tuple[str, str]]:
    listed = request.target.get("items")
    if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_BATCH_ITEMS:
        raise ActionRefused("operation_unsupported")
    found = [(str(one.get("library_id") or ""), str(one.get("sha256") or "")) for one in listed]
    if len(set(found)) != len(found):
        raise ActionRefused("operation_unsupported")
    return found


def _own_lines(
    request: ControlRequest, pictures: list[tuple[str, str]]
) -> dict[tuple[str, str], str]:
    """The motion words of the pictures that have their own, by ``(library_id, sha256)``. One bad line refuses the
    whole request, and words are never cut."""

    listed = request.params.get("item_motion", [])
    if not isinstance(listed, list) or len(listed) > MAX_BATCH_ITEMS:
        raise ActionRefused("setting_invalid")
    named, found = set(pictures), {}
    for one in listed:
        if not isinstance(one, Mapping) or set(one) != {"library_id", "sha256", "motion"}:
            raise ActionRefused("setting_invalid")
        picture = (str(one["library_id"]), str(one["sha256"]))
        if picture not in named or picture in found:
            raise ActionRefused("setting_invalid")
        try:
            words, cut = plain_words(one["motion"], ITEM_MOTION_MAX)
        except SettingError as refused:
            raise ActionRefused(refused.code) from refused
        if cut:
            raise ActionRefused("setting_invalid")
        found[picture] = words
    return {picture: words for picture, words in found.items() if words}  # empty: the shared words


def _motion_line(settings: Mapping[str, Any], own: int, count: int) -> str:
    """What the summary says about motion words: ``own`` of the ``count`` clips have their own."""

    words = settings.get("motion")
    if not own:
        return f"Motion words: “{words}”." if words else ""
    if own == count:
        return "Motion words: each picture has its own."
    if words:
        others = f"use “{words}”"
    elif str(settings.get("preset") or NO_PRESET_ID) != NO_PRESET_ID:
        others = "use the preset's"
    else:
        others = "have none"
    have = "has its own" if own == 1 else "have their own"
    return f"Motion words: {own} of {count} pictures {have}; the others {others}."


def _fold_warnings(clips: list[Clip]) -> tuple[PolicyWarning, ...]:
    """Every distinct warning once; the pictures that will be cropped become one warning that says how many."""

    shown: dict[tuple[str, str], PolicyWarning] = {}
    cropped: list[PolicyWarning] = []
    for clip in clips:
        for warning in clip.warnings:
            shown.setdefault(warning.key, warning)
        for record in accepted_warning_records(clip.record.extra_metadata):
            warning = PolicyWarning.from_dict(record)
            if warning.code == CODE_VIDEO_SOURCE_CROPPED:
                cropped.append(warning)
            else:
                shown.setdefault(warning.key, warning)
    if cropped:
        many = len(cropped)
        first = cropped[0]
        folded = PolicyWarning(
            code=first.code,
            # The job's own subject, so that the summary and every job name the same warning.
            subject=first.subject,
            title=(
                f"{many} picture{'s' if many != 1 else ''} will be cropped by more than "
                f"{WAN_A14B_MAX_CROP_FRACTION:.0%}."
            ),
            why="Each is cut to the closest size this engine offers, which has a different shape.",
            fix="Queue runs them with the crop. To keep a whole picture, first crop or pad it.",
            source_gate=first.source_gate,
        )
        shown[folded.key] = folded
    return tuple(shown.values())


def _skipped_line(skipped: list[dict[str, str]]) -> str:
    counts: dict[str, int] = {}
    for one in skipped:
        counts[one["detail"]] = counts.get(one["detail"], 0) + 1
    parts = [f"{count} {_WHY[detail][0 if count == 1 else 1]}" for detail, count in counts.items()]
    return "Skipped: " + "; ".join(parts) + "."


def _queued_ahead(context: ControlContext) -> int | None:
    try:
        return int(context.repository.count({JobStatus.QUEUED, JobStatus.RUNNING}))
    except Exception:  # noqa: BLE001 - only a line of the summary is missing
        return None


class ClipBatchHandler(ControlHandler):
    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Any,
    ) -> CompiledAction:
        if context.ledger is None or context.output_root is None:
            raise ActionRefused("control_unavailable")
        pictures = _pictures(request)
        lines = _own_lines(request, pictures)
        own: dict[int, tuple[str, str]] = {}  # clip number: (library_id, words) of its own words
        catalog = engine_catalog()
        default = default_engine(context, catalog)
        settings: dict[str, Any] = dict(request.settings)
        engine = catalog.get(str(settings.get("workflow_id", default.workflow_id)))
        if engine is None:
            raise ActionRefused("setting_invalid")
        if engine in catalog.ending or clip_end.split(settings)[1]:
            raise clip_end.refused("make_video", SETTINGS_VERSION, clip_end.ONE_CLIP)
        preset = str(settings.get("preset") or NO_PRESET_ID)
        name = (
            f"Clips: {engine.label if preset == NO_PRESET_ID else preset_label(preset)}"
            f" · {len(pictures)} pictures"
        )
        batch_id = str(uuid.uuid4())
        root = Path(context.output_root)
        clips: list[Clip] = []
        skipped: list[dict[str, str]] = []
        seen: set[str] = set()
        for position, (library_id, sha256) in enumerate(pictures):
            try:
                path, digest = resolve_item(context.ledger, root, library_id, sha256)
                if not is_image(path):
                    raise ActionRefused("not_an_image")
                if digest in seen:
                    raise ActionRefused("no_change")  # two library ids for the same bytes: one clip
                words = lines.get((library_id, sha256))
                clips.append(
                    make_clip(
                        context,
                        catalog,
                        default,
                        path,
                        digest,
                        seeds() % SEED_MAX,
                        {**settings, "motion": words} if words else dict(settings),
                        request.settings_version,
                        batch=group_descriptor(name, position, len(pictures), batch_id),
                    )
                )
                seen.add(digest)
                if words:
                    own[len(clips) - 1] = (library_id, words)
            except ActionRefused as refused:
                if refused.detail not in ITEM_DETAILS:
                    raise
                skipped.append(
                    {"library_id": library_id, "sha256": sha256, "detail": refused.detail}
                )
            except (SiteOutputError, OSError, ValueError, RuntimeError, KeyError) as broken:
                detail = closed_detail(broken)
                skipped.append(
                    {
                        "library_id": library_id,
                        "sha256": sha256,
                        "detail": detail if detail in ITEM_DETAILS else "compile_failed",
                    }
                )
        outcome: dict[str, Any] = {
            "item_count": len(pictures),
            "queued_count": len(clips),
            "skipped": skipped[:_SKIPPED_LIMIT],
        }
        outcome["batch_id"] = batch_id  # PB-5: so the phone can cancel the batch's waiting jobs
        if not clips:
            # Nothing to queue: the reason of the first skipped item, and the list, so the phone can say which.
            raise ActionRefused(skipped[0]["detail"], result=outcome)
        return self._summary(context, request, clips, own, skipped, outcome)

    @staticmethod
    def _summary(
        context: ControlContext,
        request: ControlRequest,
        clips: list[Clip],
        own: Mapping[int, tuple[str, str]],
        skipped: list[dict[str, str]],
        outcome: dict[str, Any],
    ) -> CompiledAction:
        count, selected = len(clips), outcome["item_count"]
        first = clips[0]
        settings = dict(request.settings)
        engine = engine_catalog().of(*map(str, first.identity[1:3]))
        label = engine.label if engine is not None else first.workflow_id
        preset = str(settings.get("preset") or NO_PRESET_ID)
        head = [label, f"{first.seconds:.1f} s"]
        if preset != NO_PRESET_ID:
            head.append(preset_label(preset))
        typed = bool(settings.get("prompt"))
        seed = settings.get("seed")
        how = [
            f"The same prompt for all {selected} pictures"
            if typed
            else "Each picture's own prompt",
            f"seed {seed} for all" if isinstance(seed, int) else "new seed each",
            f"smoothing {'off' if settings.get('smooth') is False else 'on'}",
        ]
        motion = _motion_line(settings, len(own), count)
        helpers = [key for key in settings if key in clip_helpers.KEYS]
        lines = [
            f"{' · '.join(head)}.",
            f"{' · '.join(how)}.",
            *([motion] if motion else []),
            *(["Helper LoRAs as chosen."] if helpers else []),
            *([_skipped_line(skipped)] if skipped else []),
            "The clips arrive as one group.",
        ]
        compiled = assemble(clips, "", (), title=f"Make {count} clip{'s' if count != 1 else ''}")
        estimate = clip_estimate.batch_seconds(
            context.repository, [(clip.workflow_id, clip.frames) for clip in clips]
        )
        ahead = _queued_ahead(context)
        outcome = {
            **outcome,
            **({} if estimate is None else {"estimate_s": estimate}),
            **({} if ahead is None else {"queued_ahead": ahead}),
        }
        identity = (
            *compiled.identity,
            "batch",
            str(selected),
            *(f"{one['library_id']}={one['detail']}" for one in skipped),
            *(f"motion:{library_id}={words}" for library_id, words in own.values()),
        )
        asked = dict(compiled.settings)
        if own:  # one picture's words are not the setting of the whole request (it is recorded on every job)
            asked.pop("motion", None)
            plain = next((clip for number, clip in enumerate(clips) if number not in own), None)
            if plain is not None and "motion" in plain.values:
                asked["motion"] = plain.values["motion"]
        return replace(
            compiled,
            lines=tuple(short(line) for line in lines),
            warnings=_fold_warnings(clips),
            identity=identity,
            settings=asked,
            result=outcome,
        )


HANDLER = ClipBatchHandler()

__all__ = ["CONTROL", "HANDLER", "ITEM_DETAILS", "ClipBatchHandler"]
