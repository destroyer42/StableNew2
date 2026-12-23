"""PHONE-MOTION PM-3: ``follow_motion``, "Follow a movement" for a picture or a clip (design section 5).

An item action for image **and** clip items. The settings are ``sections_follow.follow_set``; the engine is the Follow a
driving video picker's default and is never a setting. Compilation is the desktop's own: ``video.follow_clip`` prepares
the movement (Prepare Motion Source, and Align Motion for ``align=fit``) and fills the form the tab would submit, and
``build_phone_clip`` builds the job with the existing ``VideoWorkflowNjrBuilder``, which re-verifies the prepared or aligned
record and the library hash. There is no second runner; the jobs are admitted by ``admit_phone_records`` like any clip.

* **Time.** Preparation (hashes, FFmpeg, DWPose, and for a clip the decoded start picture) is CPU work of unmeasured
  length. It runs on one background slot (``prep_worker``): the request stays ``in_progress`` and is asked again, and the
  result is kept by its inputs, so Prepare and Confirm prepare once. Each compile still builds the job, which re-hashes
  every prepared file, so a movement or picture changed in between refuses (``source_changed``).
* **Consent.** The form carries ``experimental_opt_in`` and the phone warning surface: Queue on the summary that shows the
  experimental warning is the job's recorded opt-in (N1). A request made while the PC was away is that one tap too.
* **Lining up** never refuses (ALIGN-DEFAULT, N1). A fit that cannot be done, or a kept aligned preparation that no
  longer verifies, prepares the movement as it is: the summary says so with a warning and the job records
  ``failed_fallback``, ``stale_fallback`` or ``unsupported``. ``align=none`` is the owner's off switch (``off_by_user``).
* **Refusals** are closed codes on ``receipt.result.follow_motion`` (``code``, and sometimes a scrubbed ``why``); the
  phone words them.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from src.app.phone_control import engine_info, motion_harvest
from src.app.phone_control.clip_assembly import Clip, assemble, batch_descriptor, distinct, short
from src.app.phone_control.engine_info import engine_info_section
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    SectionSource,
)
from src.app.phone_control.prep_worker import PrepWorker
from src.app.phone_control.sections_engines import engine_catalog
from src.app.phone_control.sections_follow import (
    ACTION,
    ALIGN_LABELS,
    FEATURE,
    FRAME_AT,
    FRAME_LABELS,
    FRAME_LAST,
    KEY_JOIN_BLEND,
    KEY_POSE_CACHE,
    KEY_WHOLE_DRIVER,
    MAX_ID,
    VARY,
    follow_engine_section,
    follow_set,
)
from src.app.phone_control.validate import SEED_MAX, SettingError, validate_settings
from src.app.review_gateway_protocol import ActionInput, scrub_text
from src.app.site_media_files import SiteOutputError
from src.app.site_phone_continue import published_clip_job
from src.app.site_phone_video import build_phone_clip, build_phone_sequence
from src.pipeline.policy_warnings import PolicyWarning
from src.review.clip_frames import (
    PICK_AT,
    PICK_LAST,
    SOURCE_RECORDED,
    ClipFrameError,
    ClipStill,
    clip_still,
)
from src.video.follow_clip import (
    ALIGN_FIT,
    ALIGN_NONE,
    FollowEngine,
    FollowPrepared,
    FollowRefused,
    cached_engine,
    follow_engine,
    follow_form,
    pose_cache_offered,
    prepare_follow,
    prepare_follow_whole,
    ready_made_movement,
)
from src.video.motion_alignment_support import OUTCOME_ALIGNED, OUTCOME_STALE, fallback_warning
from src.video.motion_library.hashing import sha256_file
from src.video.motion_library.ready_made import is_ready_made, ready_made_assets
from src.video.motion_presets import (
    NO_PRESET_ID,
    NO_PRESET_LABEL,
    preset_by_id,
    preset_duration_seconds,
)
from src.video.pose_cache_default import pose_cache_default
from src.video.workflow_warnings import accepted_workflow_warnings

log = logging.getLogger(__name__)

_IMAGE_SUFFIXES: Final = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_VIDEO_SUFFIXES: Final = frozenset({".mp4", ".webm"})
_ID: Final = re.compile(rf"[A-Za-z0-9_.-]{{1,{MAX_ID}}}")
_SHA256: Final = re.compile(r"[0-9a-f]{64}")
_ENGINE_TTL_S: Final = 60.0
#: Finished preparations kept by their inputs (Prepare, then Confirm, asks again for the same ones).
KEEP: Final = 8
#: The closed reasons of ``result.follow_motion.code`` and the detail each is sent with.
_DETAILS: Final = {
    "engine_unavailable": "video_unavailable",
    "movement_missing": "choice_unavailable",
    "movement_changed": "source_changed",
    "prepare_failed": "compile_failed",
    "frame_failed": "compile_failed",
    "cancelled": "app_shutting_down",
}
_NOT_IN_A_NAME: Final = re.compile(r"[\\/\x00-\x1f\x7f-\x9f]+")
_ESTIMATE = "Takes about 7 minutes a clip on the GPU (an estimate)."
_STALE_WHY: Final = "The lined-up frames no longer matched what was prepared."


def _scrubbed(why: str) -> str:
    """A reason from the PC (a detector's, say) as the phone may show it: it never carries a path."""

    return " ".join(re.sub(r"[\\/]", " ", scrub_text(why, 300)).split())


def refusal(code: str, why: str = "") -> ActionRefused:
    """The refusal for a closed ``code``, with ``why`` scrubbed."""

    detail = _DETAILS.get(code, "compile_failed")
    result: dict[str, Any] = {} if code == "cancelled" else {"code": code}
    words = _scrubbed(why)
    if words and result:
        result["why"] = words
    return ActionRefused(detail, result=result or None)


@dataclass(frozen=True, slots=True)
class _Done:
    """What the worker answers: the start picture and the prepared movement."""

    still: ClipStill | None
    start: Path
    start_sha: str
    prepared: FollowPrepared


class _StaleAlignment(Exception):
    """The kept aligned preparation no longer verifies: the movement is prepared as it is instead (N1)."""


@dataclass(frozen=True, slots=True)
class _Ask:
    """One clip's checked request."""

    values: Mapping[str, Any]
    asset_id: str
    asset_sha: str
    align: str
    pick: str
    frame_s: float | None
    preset: str
    seconds: float | None
    explicit_seed: int | None
    #: The keys the phone itself sent (what the summary lists as changed).
    sent: frozenset[str] = frozenset()
    #: ANIM-LONG: follow the whole movement (in parts), the frames of blend across the joins, and the pose cache.
    whole: bool = False
    blend: int = 0
    cache: bool = False
    cache_default: bool = False


def _seeded(values: dict[str, Any], seed: int) -> tuple[int, int | None]:
    """``(the seed to run, the one the phone chose or None)``; ``keep`` and ``random`` are a new seed here."""

    asked = values.get("seed")
    if type(asked) is int:
        chosen = min(asked, SEED_MAX - 1)
        values["seed"] = chosen
        return chosen, chosen
    values.pop("seed", None)
    return seed, None


def _checked(
    engine: FollowEngine,
    asked: Mapping[str, Any],
    version: int | None,
    *,
    clip: bool,
    seed: int,
) -> tuple[_Ask, int, frozenset[str]]:
    found = follow_set(engine)
    try:
        outcome = validate_settings(found, asked, version)
    except SettingError as refused:
        raise ActionRefused(refused.code, settings=found) from refused
    values = dict(outcome.values)
    sent = frozenset(values)
    asset = str(values.get("motion_asset") or "")
    if not _ID.fullmatch(asset):
        raise refusal("movement_missing")
    sha = str(values.get("motion_sha256") or "")
    if sha and not _SHA256.fullmatch(sha):
        raise ActionRefused("setting_invalid")
    pick = str(values.get("frame") or FRAME_LAST)
    frame_s = values.get("frame_s")
    if not clip and ("frame" in values or "frame_s" in values):
        raise ActionRefused("setting_invalid")  # a picture has no frame to pick
    if (pick == FRAME_AT) != (frame_s is not None):
        raise ActionRefused("setting_invalid")
    align = str(values.get("align") or ALIGN_FIT)
    values["align"] = align
    preset = str(values.get("preset") or NO_PRESET_ID)
    chosen_seed, explicit = _seeded(values, seed)
    whole = values.get(KEY_WHOLE_DRIVER) is True
    blend = int(values.get(KEY_JOIN_BLEND) or 0)
    cache_default = pose_cache_offered(engine) and pose_cache_default()  # a choice sent wins
    cache = values.get(KEY_POSE_CACHE, cache_default) is True
    if blend and not whole:
        raise ActionRefused("setting_invalid")  # a blend belongs to the whole-movement clip
    seconds = values.get("duration_seconds")
    if whole and seconds is not None:
        raise ActionRefused("setting_invalid")  # the whole movement sets its own length
    if seconds is None and not whole:
        seconds = preset_duration_seconds(preset_by_id(preset))  # as the desktop's preset chip does
    ask = _Ask(
        values,
        asset,
        sha,
        align,
        pick,
        None if frame_s is None else float(frame_s),
        preset,
        None if seconds is None else float(seconds),
        explicit,
        sent,
        whole,
        blend,
        cache,
        cache_default,
    )
    return ask, chosen_seed, outcome.clamped


def _arms(options: ActionInput) -> tuple[str, list[dict[str, Any]]]:
    base = dict(options.settings)
    if options.variants is None:
        return "", [base]
    key, values = options.variants
    if key not in VARY:
        raise ActionRefused("setting_unknown")
    if base.get(KEY_WHOLE_DRIVER) is True:
        raise ActionRefused(
            "operation_unsupported"
        )  # a whole-movement clip is one job, not several arms
    if key == "motion_asset":
        base.pop("motion_sha256", None)  # one digest cannot vouch for several movements
    return key, [{**base, key: value} for value in values]


def _align_text(align: str) -> str:
    return ALIGN_LABELS.get(align, align)


class FollowHandler(ControlHandler):
    def __init__(self, worker: PrepWorker | None = None) -> None:
        self._lock = threading.Lock()
        self._worker = worker or PrepWorker("PhoneFollowPrep")
        self._done: OrderedDict[str, _Done] = OrderedDict()
        #: Inputs whose aligned preparation went stale, until their unaligned one is ready.
        self._stale: set[str] = set()
        self._engine_cache: tuple[Any, float, FollowEngine | None] | None = None

    # -- what the phone is told -----------------------------------------------------------------------------------

    def _engine(self, context: ControlContext) -> FollowEngine | None:
        # The catalog sections are built without the application's controller; the engine does not need it.
        video = context.video or _catalog_controller()
        now = time.monotonic()
        with self._lock:
            cached = self._engine_cache
        if cached is not None and cached[0] is video and now - cached[1] < _ENGINE_TTL_S:
            return cached[2]
        found = follow_engine(video)
        with self._lock:
            self._engine_cache = (video, now, found)
        return found

    def setting_sets(self, context: ControlContext) -> list[dict[str, Any]]:
        engine = self._engine(context)
        return [] if engine is None else [follow_set(engine)]

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        return (
            SectionSource(
                lambda: (follow_engine_section(self._engine(context)),),
                build_every=60.0,
                feature=FEATURE,
            ),
            # PHONE-ENGINE: what the engine sheet says about each engine (a gateway that lists ``engine_info``).
            SectionSource(
                lambda: (
                    engine_info_section(
                        engine_catalog(),
                        self._engine(context),
                        repository=context.repository,
                        records_path=context.records_path,
                    ),
                ),
                build_every=300.0,
                feature=engine_info.FEATURE,
            ),
        )

    # -- compile ----------------------------------------------------------------------------------------------------

    def compile_action(
        self,
        context: ControlContext,
        action: str,
        path: Path,
        digest: str,
        seeds: tuple[int, ...],
        options: ActionInput,
    ) -> CompiledAction:
        if action != ACTION or not seeds:
            raise ActionRefused("control_unavailable")
        if context.video is None or context.output_root is None:
            raise ActionRefused("video_unavailable")
        try:
            return self._compile(context, path, digest, seeds[0] % SEED_MAX, options)
        except ActionRefused:
            raise
        except FollowRefused as refused:
            raise refusal(refused.code, refused.why) from refused
        except ClipFrameError as failed:
            raise refusal("cancelled" if failed.code == "cancelled" else "frame_failed") from failed
        except SiteOutputError:
            raise  # a closed code already
        except (OSError, ValueError, RuntimeError, KeyError) as broken:
            raise ActionRefused("compile_failed") from broken

    def _compile(
        self, context: ControlContext, path: Path, digest: str, seed: int, options: ActionInput
    ) -> CompiledAction:
        engine = self._engine(context)
        if engine is None:
            raise refusal("engine_unavailable")
        suffix = path.suffix.lower()
        clip = suffix in _VIDEO_SUFFIXES
        if not clip and suffix not in _IMAGE_SUFFIXES:
            raise ActionRefused("operation_unsupported")
        job = _clip_job(context, path) if clip else ""
        vary, wanted = _arms(options)
        batch_id = str(uuid.uuid4())
        clips: list[Clip] = []
        details: list[tuple[_Ask, _Done, str]] = []
        for position, asked in enumerate(wanted):
            ask, arm_seed, clamped = _checked(
                engine, asked, options.settings_version, clip=clip, seed=seed
            )
            done = self._prepared(context, engine, path, digest, clip, job, ask)
            name = self._name(context, done.prepared.binding["asset_id"], ask.asset_id)
            batch = batch_descriptor(vary, position, len(wanted), batch_id)
            try:
                built, require_current = self._build(context, engine, done, ask, arm_seed, batch)
            except _StaleAlignment:
                done = self._prepared(context, engine, path, digest, clip, job, ask)
                built, require_current = self._build(context, engine, done, ask, arm_seed, batch)
            clips.append(
                self._clip(
                    engine, ask, done, name, built, require_current, clamped, clip, digest, vary
                )
            )
            details.append((ask, done, name))
        distinct(clips)
        compiled = assemble(clips, vary, self._tail(details, vary, clip), title="Follow a movement")
        extra: dict[str, Any] = {}
        if clip:
            ask, done, _name = details[0]
            extra["source_clip"] = {
                "job_id": job,
                "sha256": digest,
                "frame": ask.pick,
                **({} if ask.frame_s is None else {"frame_s": ask.frame_s}),
            }
        return replace(compiled, provenance_extra=extra)

    # -- the heavy part, once per inputs --------------------------------------------------------------------------

    def _prepared(
        self,
        context: ControlContext,
        engine: FollowEngine,
        path: Path,
        digest: str,
        clip: bool,
        job: str,
        ask: _Ask,
    ) -> _Done:
        key = "|".join(
            (
                digest,
                ask.pick if clip else "",
                "" if ask.frame_s is None else f"{ask.frame_s:.6f}",
                ask.asset_id,
                ask.asset_sha,
                ask.align,
                "" if ask.seconds is None else f"{ask.seconds:.3f}",
                engine.workflow_id,
                engine.workflow_version,
                f"whole={ask.whole}:{ask.blend}:cache={ask.cache}",
            )
        )
        with self._lock:
            found = self._done.get(key)
            if found is not None:
                self._done.move_to_end(key)
            stale = key in self._stale
        if found is not None:
            return found
        video, root, repository = context.video, context.output_root, context.repository
        assert root is not None
        align = ALIGN_NONE if stale else ask.align

        def work(cancel: threading.Event) -> _Done:
            still: ClipStill | None = None
            start, start_sha = path, digest
            if clip:
                at = ask.pick == FRAME_AT
                fps = _clip_rate(video, path, cancel) if at else None
                still = clip_still(
                    root,
                    path,
                    pick=PICK_AT if at else PICK_LAST,
                    at_seconds=ask.frame_s,
                    fps=fps,
                    job_id=job,
                    repository=repository,
                    cancel=cancel,
                )
                start, start_sha = still.path, still.sha256
            asset_id, asset_sha = ask.asset_id, ask.asset_sha
            if is_ready_made(
                asset_id
            ):  # drawn for this picture and length, then an ordinary library clip
                asset_id = ready_made_movement(
                    video, engine, asset_id, asset_sha, start, ask.seconds, cancel
                )
                asset_sha = ""
            if ask.whole:
                prepared = prepare_follow_whole(
                    video,
                    engine,
                    asset_id=asset_id,
                    asset_sha256=asset_sha,
                    start_picture=start,
                    align=align,
                    join_blend_frames=ask.blend,
                    use_cache=ask.cache,
                    cancel=cancel,
                )
                return _Done(still, start, start_sha, prepared)
            chosen = cached_engine(video, engine) if ask.cache else engine
            if chosen is None:
                raise FollowRefused("prepare_failed", "The pose cache is not available.")
            prepared = prepare_follow(
                video,
                chosen,
                asset_id=asset_id,
                asset_sha256=asset_sha,
                start_picture=start,
                seconds=ask.seconds,
                align=align,
                cancel=cancel,
            )
            if ask.cache:
                prepared = replace(prepared, engine=chosen)
            return _Done(still, start, start_sha, prepared)

        try:
            # StillWorking until it answers
            done: _Done = self._worker.run(f"{key}|stale" if stale else key, work)
        except FollowRefused:
            with self._lock:
                self._stale.discard(key)
            raise
        found_out = done.prepared
        if stale:
            found_out = replace(
                found_out, align=ask.align, outcome=OUTCOME_STALE, outcome_reason=_STALE_WHY
            )
        done = replace(
            done, prepared=replace(found_out, outcome_reason=_scrubbed(found_out.outcome_reason))
        )
        with self._lock:
            self._done[key] = done
            self._stale.discard(key)
            while len(self._done) > KEEP:
                self._done.popitem(last=False)
        return done

    def _forget(self, done: _Done) -> list[str]:
        with self._lock:
            keys = [key for key, item in self._done.items() if item is done]
            for key in keys:
                del self._done[key]
        return keys

    # -- the job ----------------------------------------------------------------------------------------------------

    def _name(self, context: ControlContext, asset_id: str, asked: str) -> str:
        if is_ready_made(asked):
            return next(item.display_name for item in ready_made_assets() if item.asset_id == asked)
        try:
            asset = context.video.motion_library().get(asset_id)
        except Exception as error:  # noqa: BLE001 - only the name is missing
            log.debug("A movement's name could not be read (%s)", type(error).__name__)
            return "Movement"
        words = "" if asset is None else _NOT_IN_A_NAME.sub(" ", scrub_text(asset.display_name, 80))
        return " ".join(words.split()) or "Movement"

    def _build(
        self,
        context: ControlContext,
        engine: FollowEngine,
        done: _Done,
        ask: _Ask,
        seed: int,
        batch: dict[str, Any] | None,
    ) -> tuple[Any, Any]:
        prepared = done.prepared
        engine = (
            prepared.engine or engine
        )  # ANIM-LONG: the pose-cache version when it was asked for
        self._library_still_holds(context, ask, prepared)
        form = follow_form(
            engine,
            prepared,
            prompt=str(ask.values.get("prompt") or ""),
            preset_id=ask.preset,
            seed=seed,
            smooth=bool(ask.values.get("smooth", True)),
            requested_seconds=ask.seconds,
            pinned=frozenset(
                name for key, name in (("seed", "seed"), ("smooth", "smooth")) if key in ask.values
            ),
        )
        assert context.output_root is not None
        try:
            if prepared.whole is not None:
                return build_phone_sequence(
                    context.output_root,
                    done.start,
                    done.start_sha,
                    prepared.whole,
                    form,
                    driver_path=prepared.movement_path,
                    prepared=prepared.segment_records or {},
                )
            return build_phone_clip(
                context.output_root,
                done.start,
                done.start_sha,
                engine.spec,
                form,
                batch=batch,
            )
        except SiteOutputError as error:
            # What was prepared no longer verifies: prepare it again next time.
            keys = self._forget(done)
            _movement_unchanged(prepared)
            if prepared.outcome != OUTCOME_ALIGNED or str(error) != "video_preview_failed":
                raise
            with self._lock:
                self._stale.update(keys)
            raise _StaleAlignment() from error

    def _library_still_holds(
        self, context: ControlContext, ask: _Ask, prepared: FollowPrepared
    ) -> None:
        try:
            asset = context.video.motion_library().get(prepared.binding["asset_id"])
        except Exception as error:  # noqa: BLE001 - treated as gone
            raise FollowRefused("movement_missing") from error
        if asset is None:
            raise FollowRefused("movement_missing")
        if asset.sha256 != prepared.binding["sha256"]:
            raise FollowRefused("movement_changed")

    def _clip(
        self,
        engine: FollowEngine,
        ask: _Ask,
        done: _Done,
        name: str,
        built: Any,
        require_current: Any,
        clamped: frozenset[str],
        clip: bool,
        digest: str,
        vary: str,
    ) -> Clip:
        prepared = done.prepared
        engine = prepared.engine or engine
        values = {
            **ask.values,
            "motion_sha256": prepared.binding["sha256"],
        }
        shown: dict[str, str] = {"motion_asset": name}
        was: dict[str, tuple[str, str]] = {"motion_asset": ("", "")}
        for key, text, before in (
            ("align", _align_text(ask.align), _align_text(ALIGN_FIT)),
            ("frame", self._frame_text(ask), FRAME_LABELS[FRAME_LAST]),
            ("duration_seconds", f"{prepared.used_seconds:.1f} s", "Whole movement"),
            ("preset", _preset_text(ask.preset), NO_PRESET_LABEL),
            ("seed", str(values.get("seed", "")), "new"),
            ("smooth", "on" if values.get("smooth", True) else "off", "on"),
            (KEY_WHOLE_DRIVER, "on" if ask.whole else "off", "off"),
            (KEY_JOIN_BLEND, f"{ask.blend} frames", "0 frames"),
            (KEY_POSE_CACHE, "on" if ask.cache else "off", "on" if ask.cache_default else "off"),
            ("prompt", short(values.get("prompt", "")), ""),
        ):
            plain = key == "align" and ask.align == ALIGN_FIT and vary != "align"
            if key in ask.sent and not plain:  # the default way of lining up is not a change
                shown[key], was[key] = text, (before, "clamped" if key in clamped else "")
        opted = engine.record.get("experimental")
        warnings = accepted_workflow_warnings(engine.spec, opted_in=True) if opted else ()
        form_prompt = built.njr.config["video_workflow"].get("prompt", "")
        derived = str(((prepared.record or {}).get("derived") or {}).get("sha256") or "")
        identity = (
            ACTION,
            engine.workflow_id,
            engine.workflow_version,
            str(prepared.frames),
            ask.asset_id,
            str(prepared.binding["sha256"]),
            ask.align,
            str(form_prompt),
            "" if ask.explicit_seed is None else str(ask.explicit_seed),
            ask.preset,
            str(bool(ask.values.get("smooth", True))),
            done.start_sha,
            derived,
            digest if clip else "",
            f"whole={ask.whole}:{ask.blend}:cache={ask.cache}",
            prepared.outcome,
        )
        return Clip(
            built.njr,
            require_current,
            identity,
            values,
            shown,
            was,
            (*warnings, *_fit_warnings(prepared), *_long_warnings(prepared, ask)),
            "",
            f"{engine.label} {engine.workflow_version}: a {prepared.used_seconds:.1f} s "
            f"clip following “{name}”"
            + (f", in {len(prepared.whole.segments)} parts." if prepared.whole else "."),
        )

    def _frame_text(self, ask: _Ask) -> str:
        if ask.pick == FRAME_AT and ask.frame_s is not None:
            return f"Frame at {ask.frame_s:.2f} s"
        return FRAME_LABELS[FRAME_LAST]

    def _tail(self, details: list[tuple[_Ask, _Done, str]], vary: str, clip: bool) -> list[str]:
        """The summary lines every clip of the request shares; what differs by the varied setting is left to
        ``Varies:``."""

        ask, done, name = details[0]
        prepared = done.prepared
        lines: list[str] = []
        if clip:
            lines.append(_start_line(ask, done))
        else:
            lines.append("Starts from this picture.")
        if vary != "motion_asset":
            lines.append(_movement_line(prepared, name))
            if vary != "align":
                lines.append(_fit_line(prepared))
        words = " ".join(str(ask.values.get("prompt") or "").split())
        lines.append(
            f"Appearance words: “{short(words)}”"
            if words
            else "Appearance words: the default (the same subject and background as the picture)."
        )
        lines.append(_estimate(prepared))
        if prepared.whole is not None:
            lines.append(_whole_line(prepared, ask))
        if ask.cache:
            lines.append("Pose cache on: about 32 GB of free RAM is used.")
        return lines


@lru_cache(maxsize=1)
def _catalog_controller() -> Any:
    from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
    from src.controller.video_workflow_controller import VideoWorkflowController

    return VideoWorkflowController(
        app_controller=None, workflow_registry=DefaultWorkflowRegistryPort()
    )


def _clip_job(context: ControlContext, path: Path) -> str:
    """The job that made a published clip, or ``""``: following needs no settings of it, only a record of where it
    came from."""

    try:
        return published_clip_job(context.repository, path)
    except (SiteOutputError, OSError, ValueError) as error:
        log.debug("A followed clip's job is unknown (%s)", type(error).__name__)
        return ""


def _clip_rate(video: Any, path: Path, cancel: threading.Event) -> float | None:
    try:
        facts = getattr(video.inspect_driving_video(path, cancel), "facts", None)
    except Exception as error:  # noqa: BLE001 - a frame at a time is then found without half a frame of room
        log.debug("A clip's frame rate is unknown (%s)", type(error).__name__)
        return None
    rate = getattr(facts, "reported_fps", None)
    return float(rate) if isinstance(rate, int | float) and rate > 0 else None


def _movement_unchanged(prepared: FollowPrepared) -> None:
    """Raise ``movement_missing`` or ``movement_changed`` when the movement's file is not what was prepared."""

    try:
        found = sha256_file(prepared.movement_path)
    except OSError as error:
        raise FollowRefused("movement_missing") from error
    if found != prepared.binding["sha256"]:
        raise FollowRefused("movement_changed")


def _preset_text(preset_id: str) -> str:
    found = preset_by_id(preset_id)
    return NO_PRESET_LABEL if found is None else found.label


def _start_line(ask: _Ask, done: _Done) -> str:
    still = done.still
    how = (
        ""
        if still is None or still.source == SOURCE_RECORDED
        else ", decoded from the published video"
    )
    if ask.pick == FRAME_AT and ask.frame_s is not None:
        return f"Starts from the frame at {ask.frame_s:.2f} s of the clip{how}."
    return f"Starts from the clip's last frame{how}."


def _estimate(prepared: FollowPrepared) -> str:
    if prepared.whole is None:
        return _ESTIMATE
    parts = len(prepared.whole.segments)
    return (
        f"{parts} parts: about {7 * parts} minutes on the GPU if each takes about 7 minutes "
        "(a guess; a long clip has not been timed)."
    )


def _whole_line(prepared: FollowPrepared, ask: _Ask) -> str:
    plan = prepared.whole
    assert plan is not None
    blend = (
        f" with a {ask.blend}-frame blend at each join" if ask.blend else ", joined with a hard cut"
    )
    return (
        f"Follows the whole movement: {plan.total_seconds:.1f} s in {len(plan.segments)} parts, "
        f"each started from the last frame of the one before and re-anchored on your picture{blend}."
    )


def _long_warnings(prepared: FollowPrepared, ask: _Ask) -> tuple[PolicyWarning, ...]:
    if prepared.whole is None or not prepared.whole.advisory:
        return ()
    return (PolicyWarning("follow_whole_long", "whole_driver", prepared.whole.advisory, ""),)


def _movement_line(prepared: FollowPrepared, name: str) -> str:
    used, whole = prepared.used_seconds, prepared.movement_seconds
    if whole is None:
        return f"Movement: {short(name)}, {used:.1f} s of it."
    if used < whole - 0.05:
        return f"Movement: {short(name)}. Uses the first {used:.1f} s of {whole:.1f} s."
    return f"Movement: {short(name)}. Uses all {whole:.1f} s."


def _fit_line(prepared: FollowPrepared) -> str:
    if prepared.align == ALIGN_NONE:
        return "Not lined up, as you chose: the movement keeps its own framing."
    if prepared.outcome not in ("", OUTCOME_ALIGNED):
        why = prepared.outcome_reason or "It could not be done."
        return f"Not lined up, so the movement keeps its own framing. {why}"
    line = prepared.fit_line or "Lined up."
    if prepared.mirror_closer:
        line += " Mirrored would be closer: do that on the PC."
    return line


def _fit_warnings(prepared: FollowPrepared) -> tuple[PolicyWarning, ...]:
    found: list[PolicyWarning] = []
    if prepared.align == ALIGN_FIT and prepared.outcome not in ("", OUTCOME_ALIGNED):
        warning = fallback_warning(prepared.outcome, prepared.outcome_reason)
        found.append(replace(warning, fix=""))  # the desktop's advice does not apply on the phone
    if prepared.faces:
        found.append(
            PolicyWarning(
                "follow_fit_less_exact",
                "alignment",
                "The lining up used faces, so it is less exact than one from body points.",
                "",
            )
        )
    for text in prepared.fit_warnings[:3]:
        words = " ".join(str(text).split())[:300]
        if words:
            found.append(PolicyWarning("follow_fit_note", "alignment", words, ""))
    return tuple(found)


#: Harvest and Follow share one background slot, so the CPU work of the two never overlaps.
HANDLER = FollowHandler(motion_harvest.HANDLER.worker)

__all__ = ["ACTION", "HANDLER", "KEEP", "FollowHandler", "refusal"]
