"""The catalog sections the PC publishes (design 5.1): what the phone may choose, one bounded document a part.

P0a publishes ``settings``: every rework's descriptors, plus each package's sets. The other sections come from their
package's handler (``section_sources``). A section is sent when its body changes, again every ten minutes so a rebuilt
gateway gets it back, and only to a gateway that lists ``catalog_sections``. No path crosses.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

from src.app.phone_control import (
    ai_looks,
    character_pictures,
    characters,
    clip_rated,
    face_match,
    picture_loras,
    registry,
    sections_analytics,
    sections_backends,
    sections_models,
)
from src.app.phone_control.plan import ControlContext, ControlHandler, Section, SectionSource
from src.app.review_gateway_protocol import (
    BATCH_ACTIONS,
    CLIP_BATCH_ACTIONS,
    MAX_LANE_ITEMS,
    SCHEMA_VERSION,
    SECTION_NAME,
    TWEAK_BATCH_ACTIONS,
    encode_json,
    utc_now,
    utc_text,
)
from src.app.review_gateway_settings import SETTINGS, descriptors
from src.pipeline.card_settings import HIRES_MODEL_KEY
from src.utils import LogContext, log_with_ctx, part_times
from src.utils import review_gateway_flags as gateway_flags

log = logging.getLogger(__name__)

#: PHONE-BATCH PB-3a: the gateway part that takes ``params.batch`` on a fix (its health feature).
BATCH_FEATURE = gateway_flags.PHONE_BATCH
#: PHONE-BATCH PB-3b: the gateway part that also takes ``prompt_edit`` in the ``batch`` member's actions.
TWEAK_FEATURE = gateway_flags.BATCH_TWEAK
#: BATCH-CONTINUE: the gateway part that also takes ``continue_clip`` and ``rerun_clip`` in the ``batch`` member's actions.
CLIPS_FEATURE = gateway_flags.BATCH_CLIPS
#: A transport bound per document (the gateway's JSON limit is 64 KiB).
MAX_SECTION_BYTES = 60 * 1024
RESEND_SECONDS = 600.0
#: A source that takes this long to build is worth a warning: it runs beside the Tk thread and holds it up.
SLOW_BUILD_SECONDS = 2.0
_ENVELOPE_ROOM = 512


def envelope(section: Section, published_at: datetime) -> dict[str, Any]:
    """The ``catalog_section`` payload; ``revision`` is the SHA-256 of the canonical body."""

    body = dict(section.body)
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": section.name,
        "revision": hashlib.sha256(canonical.encode()).hexdigest(),
        "published_at": utc_text(published_at),
        "truncated": section.truncated,
        "body": body,
    }


def _plain_choices(entry: dict[str, Any]) -> dict[str, Any]:
    """A choice whose name looks like a path is left out rather than refusing the whole section."""

    if "choices" not in entry:
        return entry
    kept = []
    for choice in entry["choices"]:
        words = (choice,) if isinstance(choice, str) else (choice["id"], choice["label"])
        if not any("/" in word or "\\" in word for word in words):
            kept.append(choice)
    return {**entry, "choices": kept}


def _fitted(sets: list[dict[str, Any]]) -> Section:
    """Within the limit: the hires model list (the checkpoints a second time) is halved first, then the longest choice
    lists, then sets go from the end."""

    truncated = False
    limit = MAX_SECTION_BYTES - _ENVELOPE_ROOM
    while sets and len(encode_json({"sets": sets})) > limit:
        truncated = True
        listed = [
            entry
            for found in sets
            for entry in found["settings"]
            if len(entry.get("choices", ())) > 1
        ]
        second = [entry for entry in listed if entry["key"] == HIRES_MODEL_KEY]
        lists = [entry["choices"] for entry in second or listed]
        longest: list[Any] = max(lists, key=len, default=[])
        if len(longest) > 1:
            del longest[len(longest) // 2 :]
        else:
            sets.pop()
    return Section("settings", {"sets": sets}, truncated)


def settings_section(
    context: ControlContext,
    samplers: Callable[[], Sequence[str]],
    *,
    handlers: Sequence[ControlHandler] | None = None,
    batch: bool = False,
    tweak: bool = False,
    clips: bool = False,
) -> Section:
    """Every descriptor set, without values: what a setting is now depends on the item, which only the PC reads.

    ``batch`` (PHONE-BATCH PB-3a, ``phone_batch``): for a gateway that takes ``params.batch``; the section then says
    which actions this PC fixes many pictures with, and how many at once. ``tweak`` (PB-3b, ``batch_tweak``): it also
    names ``prompt_edit``, Tweak prompt for many pictures. ``clips`` (BATCH-CONTINUE, ``batch_clips``): it also names
    ``continue_clip`` and ``rerun_clip``, Continue and Again with changes for many clips.
    """

    listed = tuple(samplers())
    sets: list[dict[str, Any]] = []
    for action in SETTINGS:
        found = descriptors(action, samplers=listed)
        if found is not None:
            sets.append({"target": action, **found})
    for handler in registry.handlers() if handlers is None else handlers:
        sets.extend(handler.setting_sets(context))
    sets = [
        {**found, "settings": [_plain_choices(dict(entry)) for entry in found["settings"]]}
        for found in sets
    ]
    fitted = _fitted(sets)
    if not batch:
        return fitted
    body = {
        **fitted.body,
        "batch": {
            "max_items": MAX_LANE_ITEMS,
            "actions": sorted(
                BATCH_ACTIONS
                | (TWEAK_BATCH_ACTIONS if tweak else frozenset())
                | (CLIP_BATCH_ACTIONS if clips else frozenset())
            ),
        },
    }
    return Section("settings", body, fitted.truncated)


def section_sources(
    context: ControlContext,
    samplers: Callable[[], Sequence[str]],
    *,
    handlers: Sequence[ControlHandler] | None = None,
) -> tuple[SectionSource, ...]:
    found = registry.handlers() if handlers is None else tuple(handlers)
    # One ``settings`` section for each gateway: with the batch member for one that lists ``phone_batch``, else without.
    plain = SectionSource(
        lambda: (settings_section(context, samplers, handlers=found),), without=BATCH_FEATURE
    )
    batched = SectionSource(
        lambda: (settings_section(context, samplers, handlers=found, batch=True),),
        feature=BATCH_FEATURE,
        without=TWEAK_FEATURE,
    )
    tweaked = SectionSource(  # PB-3b: a gateway that also lists ``batch_tweak`` takes ``prompt_edit`` in it
        lambda: (settings_section(context, samplers, handlers=found, batch=True, tweak=True),),
        feature=TWEAK_FEATURE,
        without=CLIPS_FEATURE,
    )
    clipped = (
        SectionSource(  # BATCH-CONTINUE: ``batch_clips`` adds ``continue_clip`` and ``rerun_clip``
            lambda: (
                settings_section(
                    context, samplers, handlers=found, batch=True, tweak=True, clips=True
                ),
            ),
            feature=CLIPS_FEATURE,
        )
    )
    return (
        plain,
        batched,
        tweaked,
        clipped,
        *ai_looks.section_sources(context, MAX_SECTION_BYTES - _ENVELOPE_ROOM),
        *clip_rated.section_sources(context, MAX_SECTION_BYTES - _ENVELOPE_ROOM),
        *face_match.section_sources(context, MAX_SECTION_BYTES - _ENVELOPE_ROOM),
        # CHAR-TRAIN-2B and CTW-1: the characters, their steps and the coach's walkthrough.
        *characters.section_sources(context, MAX_SECTION_BYTES - _ENVELOPE_ROOM),
        # CHAR-TRAIN-3B1: the plan and batches of each character's training pictures.
        *character_pictures.section_sources(context, MAX_SECTION_BYTES - _ENVELOPE_ROOM),
        # REFPACK-MOTION-LIB: each character's start picture (a gateway that lists ``character_starts``).
        SectionSource(
            lambda: (
                characters.character_starts_section(
                    mode=getattr(
                        getattr(context.app, "app_state", None), "content_visibility_mode", None
                    ),
                ),
            ),
            build_every=30.0,
            feature=characters.STARTS_FEATURE,
        ),
        *sections_analytics.section_sources(MAX_SECTION_BYTES - _ENVELOPE_ROOM),
        *sections_models.section_sources(context, MAX_SECTION_BYTES - _ENVELOPE_ROOM),
        *sections_backends.section_sources(context),  # BACKEND-STATUS-PHONE
        *picture_loras.section_sources(context),  # PHONE-LORA-PICKER
        *(source for handler in found for source in handler.section_sources(context)),
    )


class SectionPublisher:
    """Sends each section when it changed or is due again. Called by the sync worker; ``now`` is monotonic."""

    def __init__(
        self,
        sources: Sequence[SectionSource],
        *,
        clock: Callable[[], datetime] = utc_now,
        timer: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sources = tuple(sources)
        self._clock = clock
        self._timer = timer
        self.forget()

    def forget(self) -> None:
        """After a failed cycle: everything is sent again."""

        self._built: dict[int, float] = {}
        self._sent: dict[str, tuple[str, bool, float]] = {}

    def step(self, client: Any, now: float, cancel: Any = None) -> None:
        """``cancel`` (an ``Event``) is the sync worker's stop: once it is set no further source is built and the
        one just built is not sent; both are due again at the next start."""

        for index, source in enumerate(self._sources):
            if cancel is not None and cancel.is_set():
                return
            features = getattr(client, "features", ())
            if (source.feature and source.feature not in features) or (
                source.without and source.without in features
            ):
                continue
            early = source.due is not None and source.due()
            if not early and now - self._built.get(index, float("-inf")) < source.build_every:
                continue
            self._built[index] = now
            started = self._timer()
            sections: tuple[Section, ...] = ()
            with part_times.collect() as parts:
                try:
                    sections = tuple(source.build())
                except Exception as error:  # noqa: BLE001 - the phone's choices never stop its decisions
                    log.warning(
                        "A phone catalog section could not be built (%s)", type(error).__name__
                    )
            self._note_slow(source, sections, self._timer() - started, parts)
            if cancel is not None and cancel.is_set():
                # Built while the app was closing: its reads were refused, so its lists may be empty. Not sent,
                # and due again at once at the next start.
                self._built.pop(index, None)
                return
            for section in sections:
                self._send(client, section, now)

    @staticmethod
    def _note_slow(
        source: SectionSource,
        sections: Sequence[Section],
        seconds: float,
        parts: Mapping[str, float],
    ) -> None:
        if seconds < SLOW_BUILD_SECONDS:
            return
        # Named by what it built (``packs``, ``lanes``); a source that failed, by the module that made it.
        name = sections[0].name.partition("/")[0] if sections else source.build.__module__
        log_with_ctx(
            log,
            logging.WARNING,
            "PHONE_SECTION_SLOW | A phone catalog section source took a long time to build",
            ctx=LogContext(subsystem="phone_sections"),
            extra_fields={
                "event": "phone_section_slow",
                "section_source": name,
                "seconds": round(seconds, 1),
                # PC-LEARNED-PARSE: the parts the source named, so the log says which one is slow.
                **(
                    {"parts": {name: round(took, 1) for name, took in parts.items()}}
                    if parts
                    else {}
                ),
            },
        )

    def _send(self, client: Any, section: Section, now: float) -> None:
        # A package's section is checked here, so a wrong one is left out instead of stopping every sync cycle.
        try:
            if not SECTION_NAME.fullmatch(section.name):
                raise ValueError("invalid_section_name")
            payload = envelope(section, self._clock())
            size = len(encode_json(payload))
        except (TypeError, ValueError) as error:
            log.warning("A phone catalog section was not sent (%s)", type(error).__name__)
            return
        sent = self._sent.get(section.name)
        revision = (payload["revision"], section.truncated)
        if sent is not None and sent[:2] == revision and now - sent[2] < RESEND_SECONDS:
            return
        if size > MAX_SECTION_BYTES:
            log.warning("A phone catalog section is over its size limit and was not sent")
            return
        if client.send_catalog_section(section.name, payload):
            self._sent[section.name] = (*revision, now)


__all__ = [
    "MAX_SECTION_BYTES",
    "SLOW_BUILD_SECONDS",
    "SectionPublisher",
    "envelope",
    "section_sources",
    "settings_section",
]
