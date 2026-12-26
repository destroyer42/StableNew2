"""PHONE-CONTROL P4 (CTL-CLIPS): the clip lab. Settings on ``make_video`` and ``continue_clip``, the ``rerun_clip``
action ("Again with changes") and 2 to 4 variants differing in one setting.

The phone sends intents under the shared keys of ``src/video/make_modes.py``; this module validates them and builds the
form the desktop would submit, for the existing Video Workflow NJR builder:

* **make_video**: the Prompt-only motion form, from the same suggestion, preset and motion-intent functions the tab
  uses, so equal values give the desktop's job (``tests/gui_v2/test_phone_clip_parity.py``);
* **rerun_clip**: V1's tweak vocabulary on the finished clip's own intent (``src/video/motion_rerun.py``);
* **continue_clip**: V1-6's continuation, with a length; CONT-EDIT adds its prompts and hand-off frame
  (``continue_sets``).

The settings and their check are ``clip_sets``, the summary and grouping ``clip_assembly``; the Wan2.2 helper LoRA
choice of the three sheets is ``clip_helpers``.

Variants are compiled together, share the seed, are admitted by one call and carry one named batch, so the phone's
inbox shows them as one group. Nothing here admits or queues. Worker-safe; never Tk.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from src.app.phone_control import (
    clip_again,
    clip_camera,
    clip_end,
    clip_files,
    clip_helpers,
    clip_ltx_lora,
    clip_times,
    continue_motion,
)
from src.app.phone_control.clip_assembly import (
    GROUP_NAME,
    Clip,
    again_group_name,
    assemble,
    batch_descriptor,
    distinct,
    group_descriptor,
    short,
)
from src.app.phone_control.clip_sets import (
    LABELS,
    SETTINGS_VERSION,
    TICK,
    TICK_VERSION,
    arms,
    checked,
    length_entry,
    make_video_set,
    preset_label,
    published_sets,
    rerun_set,
)
from src.app.phone_control.continue_sets import WORD_LIMITS, ContinueAsk, continue_set
from src.app.phone_control.descriptors import setting_set
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.phone_control.sections_engines import (
    BATCH_FEATURE,
    ITEM_MOTION_FEATURE,
    LTX_LORA_FEATURE,
    Engine,
    EngineCatalog,
    engine_catalog,
    engines_section,
)
from src.app.phone_control.storyboards import _branch
from src.app.phone_control.validate import SettingError, validate_settings
from src.app.review_gateway_protocol import ActionInput, ActionRequest, scrub_text
from src.app.site_media_files import SiteOutputError
from src.app.site_phone_continue import (
    ContinueNeedsPrompt,
    ToPicture,
    compile_continuation,
    phone_storyboard_service,
    published_clip_job,
)
from src.app.site_phone_video import build_phone_clip, gateway_make_video
from src.controller.continue_clip import (
    branched_take,
    find_clip_in_storyboards,
    inspect_continuation,
)
from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.controller.take_again import TAKE_CHANGE_KEYS, TakeAgainRefused, take_change
from src.gui.view_contracts.video_control_copy import settings_title
from src.pipeline.policy_warnings import SURFACE_PHONE, PolicyWarning
from src.state.output_routing import OUTPUT_ROUTE_REPROCESS
from src.video.clip_setting_sources import (
    FORM,
    SUGGESTED,
    UNUSED,
    SourceLine,
    clip_sources,
)
from src.video.driver_intent import DEFAULT_BETWEEN_PROMPT
from src.video.finishing_controls import (
    DEFAULT_DEFLICKER,
    DEFAULT_SMOOTH_FACTOR,
    DEFAULT_SMOOTH_METHOD,
    DEFAULT_UPSCALE,
    DIRECTION_AUTO,
    DIRECTION_CHOICES,
    KNOB_KEYS,
    NUMBER_KNOB_DEFAULTS,
    SMOOTH_FACTOR_CHOICES,
    SMOOTH_METHOD_CHOICES,
    UPSCALE_CHOICES,
    controls_form_fields,
)
from src.video.handoff_frame import DEFAULT_PICK, PICK_AT, HandoffError
from src.video.ltx25_loras import LTX_LORAS_KEY, ltx_lora_slots
from src.video.motion_intent import (
    MOTION_INTENT_FIELD,
    LengthPolicy,
    choice_for_frames,
    compose_prompt,
    frames_for_duration,
    length_policy,
    motion_intent_record,
)
from src.video.motion_presets import (
    FIELD_MOTION_PHRASE,
    INTENT_PROMPT_ONLY,
    NO_PRESET_ID,
    NO_PRESET_LABEL,
    intent_suggestions,
    preset_by_id,
    preset_is_modified,
)
from src.video.motion_rerun import (
    DRIVER_REUSE,
    DURATION_MAX_SECONDS,
    SEED_MAX,
    SEED_RANDOM,
    SEED_SAME,
    IntentSnapshot,
    RerunRefused,
    SequenceRefused,
    TweakError,
    apply_tweaks,
    driver_rerun_plan,
    load_snapshot,
    parse_tweaks,
    rerun_submission_form,
    sha256_verifier,
)
from src.video.rife_runtime import find_rife_executable
from src.video.scene_prompt_clean import clip_scene_from_picture_prompt, terms_of
from src.video.sequence_plan import ROOT_PARENT
from src.video.video_workflow_intent import WARNING_SURFACE_FIELD
from src.video.wan_helper_loras import HELPER_LORAS_KEY, helper_slots
from src.video.workflow_frame_count import frame_count_policy
from src.video.workflow_tasks import (
    FIELD_ENGINE,
    FIELD_LENGTH,
    FIELD_MOTION,
    FIELD_NEGATIVE,
    FIELD_SEED,
    FIELD_SMOOTH,
    TASK_ANIMATE,
    TASK_BETWEEN,
    choose_workflow,
    reconcile,
    suggest_settings,
)
from src.video.workflow_warnings import accepted_workflow_warnings, end_frame_crop_warning

_IMAGE_SUFFIXES: Final = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_VIDEO_SUFFIXES: Final = frozenset({".mp4", ".webm"})
#: UXM-05: what a clip to an end picture has no use for, as the check names it.
ENDING_TITLES: Final = {
    "preset": LABELS["preset"],
    "motion": settings_title(FIELD_MOTION_PHRASE),
}


# -- Make Video --------------------------------------------------------------------------------------------------------


def _animate_form(
    records: Sequence[Mapping[str, Any]],
    engine: Engine,
    values: Mapping[str, Any],
    seed: int,
    prompt: str,
    end: Path | None = None,
    cut_seconds: float | None = None,
) -> tuple[dict[str, Any], int, list[SourceLine]]:
    """``(the form the tab would submit, its frames, what decided each setting)``.

    The same suggestions, preset overlay, pins and motion-intent record as ``VideoWorkflowTabFrameV2``: a value the
    phone set is the operator's own, anything else is what the engine or the preset suggests. With ``end`` it is the
    form of the PC's "Start & end image", which has no preset and no motion words.
    ``cut_seconds``: the length the phone asked for, when the engine's limits changed it.
    """

    record, policy = engine.record, engine.policy
    task = TASK_ANIMATE if end is None else TASK_BETWEEN
    preset_id = str(values.get("preset") or NO_PRESET_ID)
    suggestions = suggest_settings(task, record, rife_available=find_rife_executable() is not None)
    overlay, _notes = intent_suggestions(task, preset_id, record)
    suggestions.update(overlay)
    pinned = {
        field
        for key, field in (
            ("workflow_id", FIELD_ENGINE),
            ("motion", FIELD_MOTION_PHRASE),
            ("smooth", FIELD_SMOOTH),
        )
        if key in values
    }
    if isinstance(values.get("seed"), int):
        pinned.add(FIELD_SEED)
    suggested = suggestions.get(FIELD_LENGTH)
    frames = int(suggested.value) if suggested is not None else policy.default
    requested: float | None = None
    if "duration_seconds" in values:
        asked = float(values["duration_seconds"])
        chosen = frames_for_duration(asked, policy).frames
        if chosen != frames:  # the length it would have had anyway is not an edit
            frames, requested = chosen, asked
            pinned.add(FIELD_LENGTH)
    filled, _clamped = reconcile({FIELD_LENGTH: frames}, pinned, suggestions, record)
    phrase = str(values["motion"] if "motion" in values else filled.get(FIELD_MOTION_PHRASE, ""))
    smooth = bool(values.get("smooth", True))  # SMOOTH-DEFAULT: only an explicit off turns it off
    basis = {field: item.reason for field, item in suggestions.items()}
    automatic = choose_workflow(task, records)
    if automatic is not None and automatic.workflow_id == engine.workflow_id:
        basis[FIELD_ENGINE] = automatic.reason
        if (
            end is not None
        ):  # the phone must name the engine to end on a picture; the PC's own pick is no edit
            pinned.discard(FIELD_ENGINE)
    basis = {field: "Your choice." if field in pinned else why for field, why in basis.items()}
    if FIELD_ENGINE in pinned or FIELD_ENGINE not in basis:
        basis[FIELD_ENGINE] = "Your choice."
    if end is not None and not prompt:  # the PC form's own default for an empty box
        prompt = DEFAULT_BETWEEN_PROMPT
        basis["prompt"] = "The prompt box was empty: the default was sent."
    preset = preset_by_id(preset_id)
    modified = preset is not None and preset_is_modified(
        preset,
        INTENT_PROMPT_ONLY,
        record,
        {FIELD_LENGTH: frames, FIELD_MOTION_PHRASE: phrase},
    )
    form: dict[str, Any] = {
        "workflow_id": engine.workflow_id,
        "workflow_version": engine.spec.workflow_version,
        "end_anchor_path": "" if end is None else str(end),
        "mid_anchor_paths": [],
        "prompt": compose_prompt(prompt, phrase),
        "negative_prompt": str(values.get("negative") or ""),
        "camera_intent": {"preset": "none", "strength": 0.35},
        "controlnet": {
            "model": "depth",
            "weight": 1.0,
            "guidance_start": 0.0,
            "guidance_end": 1.0,
        },
        "depth_input": {"mode": "none", "path": ""},
        "output_route": OUTPUT_ROUTE_REPROCESS,
        "frame_count": frames,
        "seed": str(seed),
        MOTION_INTENT_FIELD: motion_intent_record(
            intent=task,
            preset=preset,
            preset_modified=modified,
            motion_phrase=phrase,
            duration=choice_for_frames(frames, policy, requested),
            basis=basis,
        ),
        # N1: a Queue on a summary that shows the experimental warning is this job's opt-in.
        "experimental_opt_in": bool(record.get("experimental")),
        WARNING_SURFACE_FIELD: SURFACE_PHONE,
    }
    visible = record.get("form_visibility") or {}
    if visible.get("motion_profile") and FIELD_MOTION in filled:
        form["motion_profile"] = filled[FIELD_MOTION]
    # VIDEO-13-CONTROLS: the PC tab builds these two keys through the same function; a default writes what it wrote before.
    try:
        form.update(
            controls_form_fields(
                smooth=smooth,
                smooth_method=values.get("smooth_method", DEFAULT_SMOOTH_METHOD),
                smooth_factor=values.get("smooth_factor", DEFAULT_SMOOTH_FACTOR),
                upscale=values.get("upscale", DEFAULT_UPSCALE),
                deflicker=bool(values.get("deflicker", DEFAULT_DEFLICKER)),
                knobs={key: values.get(key) for key in KNOB_KEYS if key in values},
            )
        )
    except (
        ValueError
    ) as error:  # validate_settings keeps these in range; a refusal here is the job's own words
        raise ActionRefused("setting_invalid") from error
    held = {
        FIELD_LENGTH: frames,
        FIELD_MOTION_PHRASE: phrase,
        FIELD_SMOOTH: smooth,
        FIELD_SEED: seed,
        FIELD_NEGATIVE: form["negative_prompt"],
    }
    own, ruled, kept = set(pinned), set[str](), None
    if form["negative_prompt"]:
        own.add(FIELD_NEGATIVE)
    if cut_seconds is not None:
        own.add(FIELD_LENGTH)
        ruled.add(FIELD_LENGTH)
        kept = f"{cut_seconds:g} s"
    chosen_engine = FORM if FIELD_ENGINE in pinned else SUGGESTED
    sources = [
        SourceLine("Engine", chosen_engine, f"Engine: {basis[FIELD_ENGINE]}"),
        *clip_sources(suggestions, overlay, own, ruled, kept, settings_title, held),
    ]
    return form, frames, sources


def is_image(path: Path) -> bool:
    return path.suffix.lower() in _IMAGE_SUFFIXES


def default_engine(context: ControlContext, catalog: EngineCatalog) -> Engine:
    """The recommended engine, or ``video_unavailable`` when there is none or no output root to freeze sources in."""

    default = catalog.default
    if default is None or context.output_root is None:
        raise ActionRefused("video_unavailable")
    return default


def make_clip(
    context: ControlContext,
    catalog: EngineCatalog,
    default: Engine,
    path: Path,
    digest: str,
    seed: int,
    asked: Mapping[str, Any],
    version: int | None,
    *,
    text: str = "",
    batch: dict[str, Any] | None = None,
    vary: str = "",
) -> Clip:
    """One Make Video clip of the picture at ``path`` (already re-hashed as ``digest``) with the phone's ``asked``
    settings. Shared by Make a clip and Make clips (``clip_batch``), so equal values give the same job."""

    wanted = asked.get("workflow_id", default.workflow_id)
    engine = catalog.get(wanted) if isinstance(wanted, str) else None
    if engine is None:
        raise ActionRefused("setting_invalid")
    policy = engine.policy
    given = asked
    asked, end_pick = clip_end.split(asked)  # PHONE-END-PICTURE: a published picture, never a path
    ending = engine in catalog.ending
    if end_pick and not ending:
        raise clip_end.refused("make_video", SETTINGS_VERSION, clip_end.NO_END)
    end = end_sha = None
    if ending:
        end, end_sha = clip_end.resolve(
            context, end_pick, action="make_video", version=SETTINGS_VERSION
        )
    asked, slots = clip_helpers.split(asked)
    asked, ltx_slots = clip_ltx_lora.split(asked)  # VIDEO-LORA-LTX25-PHONE
    asked, file_picks = clip_files.split(
        asked
    )  # VIDEO-10A-PHONE: Motion Library picks, never paths
    asked, camera_picks = clip_camera.split(asked)  # UNI3C-MORE-MOVES
    values, clamped = checked(
        "make_video",
        make_video_set(
            (*catalog.engines, engine) if ending else catalog.engines,
            default.workflow_id,
            policy.seconds(policy.minimum),
            policy.seconds(policy.maximum),
        ),
        asked,
        version,
        engine.workflow_id,
    )
    clip_seed, explicit = seed, None
    if isinstance(values.get("seed"), int):
        clip_seed = explicit = min(values["seed"], SEED_MAX - 1)
        values["seed"] = explicit
    words = str(values.get("prompt") or text)
    prompt = words or ("" if ending else _image_prompt(context, path))
    if not prompt and not ending:
        raise ActionRefused("prompt_required")
    used = {k: v for k, v in values.items() if not (ending and k in ("preset", "motion"))}
    cut = None
    if "duration_seconds" in values and (
        "duration_seconds" in clamped
        or frames_for_duration(float(values["duration_seconds"]), policy).clamped
    ):
        cut = float(asked["duration_seconds"])
    form, frames, sources = _animate_form(
        catalog.records, engine, used, clip_seed, prompt, end, cut
    )
    helpers = (
        []
        if slots is None
        else clip_helpers.checked("make_video", engine.spec, slots, SETTINGS_VERSION)
    )
    if helpers:
        form[HELPER_LORAS_KEY] = helper_slots(helpers)  # the tab's own form field
    ltx = (
        []
        if ltx_slots is None
        else clip_ltx_lora.checked("make_video", engine.spec, ltx_slots, SETTINGS_VERSION)
    )
    if ltx:
        form[LTX_LORAS_KEY] = ltx  # the PC form's own key: frozen with the file's hash
    files = clip_files.resolve(context.video, engine.spec, file_picks)
    camera = clip_camera.controls("make_video", engine.spec, camera_picks, SETTINGS_VERSION)
    if files or camera:  # the PC form's own key: admission hashes each file, dispatch checks it
        form["operator_controls"] = {**files, **camera}
    assert context.output_root is not None  # default_engine
    built, require_current = build_phone_clip(
        context.output_root, path, digest, engine.spec, form, batch=batch, end_digest=end_sha
    )
    record = built.njr
    shown, was = _make_shown(default, engine, values, frames, clamped)
    _unread_negative(engine.spec, values, was)
    unread: dict[str, str] = {}
    if values.get("negative") and was.get("negative", ("", ""))[1] == "not_applied":
        unread[settings_title(FIELD_NEGATIVE)] = UNUSED
    if ending:
        for key in ("preset", "motion"):  # the PC's start and end form has neither
            if values.get(key) not in (None, "", NO_PRESET_ID):
                was[key] = (was[key][0], "not_applied")
                unread[ENDING_TITLES[key]] = "not used with an end picture"
        values["end_picture"] = shown["end_picture"] = clip_end.SHOWN
        was["end_picture"] = ("none", "")
    if helpers:
        values["helpers"] = shown["helpers"] = clip_helpers.text(helpers)
        was["helpers"] = (clip_helpers.NO_HELPER, "")
    if ltx:
        values["ltx_lora"] = shown["ltx_lora"] = clip_ltx_lora.text(ltx)
        was["ltx_lora"] = (clip_ltx_lora.NO_LORA, "")
    if camera:
        values["camera"] = shown["camera"] = clip_camera.text(camera)
        was["camera"] = ("none", "")
    clip_helpers.show_varied(vary, given, helpers, values, shown, was)
    identity = (
        "make_video",
        engine.workflow_id,
        engine.spec.workflow_version,
        str(frames),
        form["prompt"],
        str(bool(values.get("smooth", True))),
        str(values.get("preset") or NO_PRESET_ID),
        "" if explicit is None else str(explicit),
        digest,
        *(("end", end_sha) if end_sha else ()),
        *((str(helpers),) if helpers else ()),
        *(("ltx_lora", str(ltx)) if ltx else ()),
        *(("camera", clip_camera.text(camera)) if camera else ()),
        *(("negative", str(values["negative"])) if values.get("negative") else ()),
        *(
            (key, str(values[key]))
            for key in ("smooth_method", "smooth_factor", "upscale", "deflicker", *KNOB_KEYS)
            if key in values
        ),
    )
    opted = engine.record.get("experimental")
    return Clip(
        record,
        require_current,
        identity,
        values,
        shown,
        was,
        (
            *(accepted_workflow_warnings(engine.spec, opted_in=True) if opted else ()),
            *(_end_crop(engine.spec, record) if ending else ()),
        ),
        f"{engine.label}: a {frames}-frame clip from this image"
        f"{' to the end picture' if ending else ''}, "
        f"about {policy.seconds(frames):.1f} s at {policy.fps} fps.",
        engine.workflow_id,
        frames,
        policy.seconds(frames),
        [
            *(SourceLine(title, UNUSED, f"{title}: {why}") for title, why in unread.items()),
            *(line for line in sources if line.title not in unread),
        ],
    )


def _end_crop(spec: Any, record: Any) -> tuple[PolicyWarning, ...]:
    """The PC's own warning when much of the end picture is cut off to fit the start picture's shape."""

    end = record.extra_metadata["video_workflow"]["end_frame"]
    size, target = end["source_dimensions"], end["target_dimensions"]
    name = f"{spec.workflow_id}@{spec.workflow_version}"
    crop = end_frame_crop_warning(name, size["width"], size["height"], target)
    return () if crop is None else (crop,)


def _make_video(
    context: ControlContext,
    path: Path,
    digest: str,
    seed: int,
    options: ActionInput,
) -> CompiledAction:
    if path.suffix.lower() not in _IMAGE_SUFFIXES:
        raise ActionRefused("not_an_image")
    catalog = engine_catalog()
    default = default_engine(context, catalog)
    vary, wanted_arms = arms("make_video", options)
    batch_id = str(uuid.uuid4())
    text = " ".join(options.text.split())
    clips = [
        make_clip(
            context,
            catalog,
            default,
            path,
            digest,
            seed,
            asked,
            options.settings_version,
            text=text,
            batch=batch_descriptor(vary, position, len(wanted_arms), batch_id),
            vary=vary,
        )
        for position, asked in enumerate(wanted_arms)
    ]
    distinct(clips)
    tail = []
    if vary and vary != "workflow_id":
        tail.append(f"Engine: {catalog.of(*map(str, clips[0].identity[1:3])).label}")  # type: ignore[union-attr]
    if vary not in ("motion", "prompt"):
        tail.append(f"Motion prompt: “{_prompt_of(clips[0].record)}”")
    return assemble(clips, vary, tail)


def _unread_negative(spec: Any, values: Mapping[str, Any], was: dict[str, tuple[str, str]]) -> None:
    """RECIPES-2: a negative prompt the engine's graph does not read is said to be not applied."""

    if "negative" in values and "negative_prompt" not in spec.declared_input_names:
        was["negative"] = (was.get("negative", ("", ""))[0], "not_applied")


def _prompt_of(record: Any) -> str:
    return str(record.config["video_workflow"].get("prompt") or "")


def _make_shown(
    default: Engine,
    engine: Engine,
    values: Mapping[str, Any],
    frames: int,
    clamped: frozenset[str],
) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    policy = engine.policy
    shown: dict[str, str] = {}
    was: dict[str, tuple[str, str]] = {}
    for key, value in values.items():
        if key == "workflow_id":
            shown[key], was[key] = engine.label, (default.label, "")
        elif key == "duration_seconds":
            asked = frames_for_duration(float(value), policy)
            note = "clamped" if key in clamped or asked.clamped else ""
            shown[key] = f"{policy.seconds(frames):.1f} s"
            was[key] = (f"{policy.seconds(policy.default):.1f} s", note)
        elif key == "preset":
            shown[key], was[key] = preset_label(value), (NO_PRESET_LABEL, "")
        elif key == "seed":
            shown[key], was[key] = str(value), ("new", "")
        elif key == "smooth":
            shown[key], was[key] = "on" if value else "off", ("on", "")
        elif key in ("smooth_method", "smooth_factor", "upscale"):
            table = dict(
                {
                    "smooth_method": SMOOTH_METHOD_CHOICES,
                    "smooth_factor": SMOOTH_FACTOR_CHOICES,
                    "upscale": UPSCALE_CHOICES,
                }[key]
            )
            default_key = {
                "smooth_method": DEFAULT_SMOOTH_METHOD,
                "smooth_factor": DEFAULT_SMOOTH_FACTOR,
                "upscale": DEFAULT_UPSCALE,
            }[key]
            shown[key], was[key] = table.get(value, str(value)), (table[default_key], "")
        elif key == "deflicker":
            shown[key], was[key] = "on" if value else "off", ("off", "")
        elif key == "deflicker_direction":
            shown[key], was[key] = (
                dict(DIRECTION_CHOICES).get(value, str(value)),
                (
                    dict(DIRECTION_CHOICES)[DIRECTION_AUTO],
                    "",
                ),
            )
        elif key in NUMBER_KNOB_DEFAULTS:
            shown[key], was[key] = f"{value:g}", (f"{NUMBER_KNOB_DEFAULTS[key]:g}", "")
        elif key in ("motion", "prompt", "negative"):
            shown[key] = short(value)
            was[key] = ("", "clamped" if key in clamped else "")
    return shown, was


def _image_prompt(context: ControlContext, path: Path) -> str:
    """The picture's prompt as a clip scene: no ``<lora:>`` tags, weights, brackets, embedding names or global tail."""

    baseline = context.host.image_baseline(path)
    config = baseline.get("config")
    config = config if isinstance(config, Mapping) else {}
    drop = [
        *terms_of(str(config.get("global_positive_prompt") or "")),
        *terms_of(str(baseline.get("global_positive_prompt") or "")),
    ]
    for pair in baseline.get("positive_embeddings") or ():
        if isinstance(pair, (list, tuple)) and pair:
            drop.append(str(pair[0]))
        elif isinstance(pair, str):
            drop.append(pair)
    return clip_scene_from_picture_prompt(str(baseline.get("prompt") or ""), drop)


# -- Again with changes ------------------------------------------------------------------------------------------------


#: PHONE-AGAIN-RECIPE-REFUSED: what "Again with changes" tells the phone when it cannot make a clip again (the
#: sheet shows it instead of the generic "the backend cannot run this").
NOT_A_SINGLE_CLIP: Final = (
    "This clip is a Storyboard take, and Again with changes only remakes single clips. "
    "Use Continue clip to carry it on, or make a new clip from its picture."
)
NOT_WITH_END: Final = "A clip that ends on a picture follows no movement and takes no helper LoRAs."
NO_VARIANTS_ACROSS_CLIPS: Final = (
    "Variants of one setting are offered for one clip at a time, not across many clips."
)
DRIVER_NEEDS_PC: Final = (
    "This clip followed a movement video that has to be prepared again; do that on the PC."
)


def _again_refused(why: str) -> ActionRefused:
    """``operation_unsupported`` that says what is unsupported (the sheet's hint)."""

    return ActionRefused(
        "operation_unsupported",
        settings=setting_set(
            "rerun_clip", rerun_set(), version=SETTINGS_VERSION, action="rerun_clip", hint=why
        ),
    )


def _finished_clip(context: ControlContext, path: Path) -> IntentSnapshot:
    if path.suffix.lower() not in _VIDEO_SUFFIXES:
        raise ActionRefused("operation_unsupported")
    job_id = published_clip_job(context.repository, path)  # the lookup Continue clip uses
    try:
        return load_snapshot(context.repository, job_id)
    except SequenceRefused as refused:
        raise _again_refused(NOT_A_SINGLE_CLIP) from refused
    except RerunRefused as refused:
        raise _again_refused(" ".join(scrub_text(str(refused), 200).split())) from refused


def _rerun_seed(value: Any, drawn: int) -> tuple[int | str, int | None]:
    """``(the tweak, the seed the phone chose or None)``; nothing said is a new seed, as on the desktop."""

    if value is None or value == SEED_RANDOM:
        return drawn, None
    if value == "keep":
        return SEED_SAME, None
    if type(value) is not int or value < 0:
        raise ActionRefused("setting_invalid")
    found = min(value, SEED_MAX - 1)
    return found, found


#: PHONE-AGAIN-TAKES: what Again with changes can change on a Storyboard take (the rest needs a single clip).
TAKE_AGAIN_KEYS: Final = TAKE_CHANGE_KEYS
TAKE_AGAIN_LIMIT: Final = (
    "On a Storyboard take, Again with changes can change the prompt, motion words, negative prompt, length and seed; "
    "motion presets, motion steps, helper LoRAs and variants are for single clips."
)


def _again_take(
    context: ControlContext, path: Path, digest: str, seed: int, options: ActionInput
) -> CompiledAction | None:
    """Again with changes on a Storyboard take: the take's own prompts and settings, remade as one more take of the same
    shot from the same start frame (``branch_take``), never over the original.  ``None`` when the clip is no take."""

    root = context.output_root
    if root is None:
        return None
    jobs = context.app
    service = phone_storyboard_service(context.repository, root, lambda: jobs.job_service)
    found = find_clip_in_storyboards(service, published_clip_job(service.job_repository(), path))
    if found is None or found[1] == ROOT_PARENT:
        return None
    clip = inspect_continuation(service, published_clip_job(service.job_repository(), path))
    if options.variants is not None or options.batch is not None:
        raise _again_refused(TAKE_AGAIN_LIMIT)
    asked = dict(options.settings)
    rest, slots = clip_helpers.split({key: value for key, value in asked.items() if key != "seed"})
    if slots is not None or set(rest) - TAKE_AGAIN_KEYS:
        raise _again_refused(TAKE_AGAIN_LIMIT)
    values, _clamped = checked(
        "rerun_clip",
        [item for item in rerun_set() if item["key"] in TAKE_AGAIN_KEYS and item["key"] != "seed"],
        rest,
        options.settings_version,
        clip.workflow_id,
    )
    tree, take = branched_take(service, clip)
    try:
        made = take_change(clip, take, values)
    except TakeAgainRefused as refusal:
        raise _again_refused(str(refusal)) from refusal
    change: dict[str, Any] = made.as_dict()
    lines = list(made.lines)
    wanted = asked.get("seed")
    if wanted == "keep":
        change["seed"] = take.seed_intent or None
    elif wanted not in (None, SEED_RANDOM):
        change["seed"] = _rerun_seed(wanted, seed)[1]
    change["lines"] = lines
    change["again"] = True
    return _branch(service, path, digest, "", seed, context.video, change)


def again_choices(context: ControlContext, path: Path) -> dict[str, Any] | None:
    """PHONE-REDO-ENGINE: the engines and finishing Again with changes offers for this clip (``clip_again.choices``), or
    ``None`` where it cannot change them: a Storyboard take, a sequence, or a clip whose job or workflow is gone."""

    root = context.output_root
    if root is None:
        return None
    jobs = context.app
    try:
        service = phone_storyboard_service(context.repository, root, lambda: jobs.job_service)
        found = find_clip_in_storyboards(
            service, published_clip_job(service.job_repository(), path)
        )
        if found is not None and found[1] != ROOT_PARENT:
            return None
        parent = _finished_clip(context, path)
        spec = DefaultWorkflowRegistryPort().get(
            parent.workflow_id, parent.workflow_version or None
        )
    except (ActionRefused, KeyError):
        return None
    return clip_again.choices(parent, spec, engine_catalog().engines)


def _again_on(
    parent: IntentSnapshot,
    own_spec: Any,
    own_policy: LengthPolicy | None,
    picks: Mapping[str, Any],
    slots: Sequence[Mapping[str, Any]] | None,
    version: int | None,
) -> tuple[IntentSnapshot, Any, LengthPolicy | None, dict[str, Any]]:
    """``(the clip's intent with the picks, its spec, its length policy, the picks that change something)``."""

    catalog = engine_catalog()
    wanted, _clamped = checked(
        "rerun_clip", clip_again.entries(catalog.engines), picks, version, parent.workflow_id
    )
    base, spec, policy, label = parent, own_spec, own_policy, own_spec.display_name
    engine = catalog.get(str(wanted.get(clip_again.ENGINE_KEY) or ""))
    if engine is None or clip_again.is_own(parent, engine):
        wanted.pop(clip_again.ENGINE_KEY, None)
    else:
        helpers = parent.helper_loras if slots is None else slots
        if why := clip_again.why_not(parent, own_spec, engine, helpers):
            raise _again_refused(why)
        base, spec, policy = (
            clip_again.on_engine(parent, own_spec, engine),
            engine.spec,
            engine.policy,
        )
        label = engine.label
    before = clip_again.finishing_of(parent)
    wanted = {key: value for key, value in wanted.items() if before.get(key) != value}
    finishing = {key: value for key, value in wanted.items() if key in clip_again.FINISHING_KEYS}
    if finishing:
        try:
            base = clip_again.with_finishing(base, finishing)
        except ValueError as wrong:
            raise ActionRefused("setting_invalid") from wrong
    if wanted and (why := clip_again.frames_problem(base, spec, label)):
        raise _again_refused(why)
    return base, spec, policy, wanted


def _rerun_clip(
    context: ControlContext, path: Path, digest: str, seed: int, options: ActionInput
) -> CompiledAction:
    if path.suffix.lower() in _VIDEO_SUFFIXES:
        again = _again_take(context, path, digest, seed, options)
        if again is not None:
            return again
    parent = _finished_clip(context, path)
    if context.output_root is None:
        raise ActionRefused("video_unavailable")
    registry = DefaultWorkflowRegistryPort()
    try:
        own_spec = registry.get(parent.workflow_id, parent.workflow_version or None)
    except KeyError as missing:
        raise ActionRefused("video_unavailable") from missing
    own_policy = length_policy(frame_count_policy(own_spec))
    vary, wanted_arms = arms("rerun_clip", options, parent.helper_loras)
    group = (
        options.batch
    )  # BATCH-CONTINUE: this clip is one of the many a phone selection asked to make again
    if group is not None and vary:
        raise _again_refused(NO_VARIANTS_ACROSS_CLIPS)
    batch_id = group[0] if group else str(uuid.uuid4())
    clips: list[Clip] = []
    for position, asked in enumerate(wanted_arms):
        rest = {key: value for key, value in asked.items() if key != "seed"}
        rest, slots = clip_helpers.split(rest)
        rest, picks = clip_again.split(rest)  # PHONE-REDO-ENGINE: another engine, other finishing
        base, spec, policy = parent, own_spec, own_policy
        if picks:
            base, spec, policy, picks = _again_on(
                parent, own_spec, own_policy, picks, slots, options.settings_version
            )
        values, clamped = checked(
            "rerun_clip",
            [item for item in rerun_set() if item["key"] != "seed"],
            rest,
            options.settings_version,
            parent.workflow_id,
        )
        values = {key: value for key, value in values.items() if value is not False}
        negative = values.pop("negative", None)  # not a V1 tweak: it replaces the clip's own
        tweak, chosen = _rerun_seed(asked.get("seed"), seed)
        if "seed" in asked:
            values["seed"] = asked["seed"] if chosen is None else chosen
        try:
            tweaks = parse_tweaks({**values, "seed": tweak})
            tweaked, _notes = apply_tweaks(base, tweaks, policy)
            # The phone's choice, else the parent's own; either way the desktop's validator says whether it runs.
            helpers = clip_helpers.checked(
                "rerun_clip",
                spec,
                parent.helper_loras if slots is None else slots,
                SETTINGS_VERSION,
            )
            tweaked = replace(tweaked, helper_loras=tuple(helper_slots(helpers)))
            # The parent's own LTX LoRA: one that is gone, changed or not taken is refused with the reason.
            ltx = clip_ltx_lora.checked("rerun_clip", spec, parent.ltx_loras, SETTINGS_VERSION)
            tweaked = replace(tweaked, ltx_loras=tuple(ltx_lora_slots(ltx)))
            if negative:
                tweaked = replace(tweaked, negative_prompt=str(negative))
            driver = driver_rerun_plan(parent, tweaked.frame_count, verify=sha256_verifier)
            if driver is not None and driver.action != DRIVER_REUSE:
                # Preparing a driving video again is the desktop's job; so is saying why it cannot be.
                raise _again_refused(DRIVER_NEEDS_PC)
            form = rerun_submission_form(
                parent,
                tweaked,
                policy,
                driver=driver,
                experimental_opt_in=spec.is_experimental,
            )
        except TweakError as wrong:
            raise ActionRefused("setting_invalid") from wrong
        except RerunRefused as refused:
            raise _again_refused(" ".join(scrub_text(str(refused), 200).split())) from refused
        form[WARNING_SURFACE_FIELD] = SURFACE_PHONE
        source = Path(parent.source_image_path)
        built, require_current = build_phone_clip(
            context.output_root,
            source,
            None,
            spec,
            form,
            batch=(
                group_descriptor(again_group_name(group[2]), group[1], group[2], group[0])
                if group
                else batch_descriptor(vary, position, len(wanted_arms), batch_id)
            ),
        )
        record = built.njr
        if negative:
            values["negative"] = negative
        shown, was = _rerun_shown(parent, tweaked, values, policy, clamped)
        _unread_negative(spec, values, was)
        before = clip_again.finishing_of(parent)
        for key, value in picks.items():
            values[key] = value
            if key == clip_again.ENGINE_KEY:
                shown[key], was[key] = spec.display_name, (own_spec.display_name, "")
            else:
                old = clip_again.said(key, before.get(key))
                shown[key], was[key] = clip_again.said(key, value), (old, "")
        helper_text = clip_helpers.text(helpers)
        if slots is not None and helper_text != clip_helpers.text(parent.helper_loras):
            values["helpers"] = shown["helpers"] = helper_text
            was["helpers"] = (clip_helpers.text(parent.helper_loras), "")
        clip_helpers.show_varied(vary, asked, helpers, values, shown, was)
        length = (
            ""
            if built.frame_count is None or policy is None
            else f", {policy.seconds(built.frame_count):.1f} s"
        )
        same = tweak == SEED_SAME
        identity = (
            "rerun_clip",
            parent.job_id,
            str(built.frame_count),
            _prompt_of(record),
            str(
                sorted(dict(record.config["video_workflow"].get("operator_controls") or {}).items())
            ),
            "same" if same else "" if chosen is None else str(chosen),
            digest,
            *((str(helpers),) if helpers else ()),
            *(("ltx_lora", str(ltx)) if ltx else ()),
            *(("negative", str(negative)) if negative else ()),
            *((key, str(value)) for key, value in picks.items()),
        )
        clips.append(
            Clip(
                record,
                require_current,
                identity,
                values,
                shown,
                was,
                accepted_workflow_warnings(spec, opted_in=True) if spec.is_experimental else (),
                f"Makes this clip again: {spec.display_name}{length}, "
                f"{'the same' if same else 'a new' if chosen is None else 'your'} seed.",
            )
        )
    distinct(clips)
    tail = [] if vary in ("motion", "prompt") else [f"Prompt: “{_prompt_of(clips[0].record)}”"]
    kept = clips[0].record.config["video_workflow"].get(HELPER_LORAS_KEY)
    if (
        kept and "helpers" not in clips[0].shown and vary not in clip_helpers.VARIED_LABELS
    ):  # carried from the parent: say what runs
        tail.insert(0, f"Helpers: {clip_helpers.text(kept)}")
    if lora := clips[0].record.config["video_workflow"].get(LTX_LORAS_KEY):
        tail.insert(0, f"LoRA: {clip_ltx_lora.text(lora)}")
    return assemble(clips, vary, tail)


def _rerun_shown(
    parent: IntentSnapshot,
    tweaked: IntentSnapshot,
    values: Mapping[str, Any],
    policy: LengthPolicy | None,
    clamped: frozenset[str],
) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    shown: dict[str, str] = {}
    was: dict[str, tuple[str, str]] = {}
    for key, value in values.items():
        note = "clamped" if key in clamped else ""
        if key == "duration_seconds":
            if policy is None or tweaked.frame_count is None:
                shown[key], was[key] = f"{value:g} s", ("", "not_applied")
                continue
            if frames_for_duration(float(value), policy).clamped:
                note = "clamped"
            before = (
                "" if parent.frame_count is None else f"{policy.seconds(parent.frame_count):.1f} s"
            )
            shown[key], was[key] = f"{policy.seconds(tweaked.frame_count):.1f} s", (before, note)
        elif key == "preset":
            shown[key] = preset_label(value)
            was[key] = (preset_label(parent.preset_id), "")
        elif key == "seed":
            shown[key] = (
                "same" if value == "keep" else "new" if value == SEED_RANDOM else str(value)
            )
            was[key] = ("" if parent.seed is None else str(parent.seed), "")
        elif key in ("more_motion", "less_motion"):
            shown[key], was[key] = "one step", ("", "")
        elif key in ("motion", "prompt", "negative"):
            old = {
                "motion": parent.motion_phrase,
                "prompt": parent.prompt,
                "negative": parent.negative_prompt,
            }[key]
            shown[key], was[key] = short(value), (short(old), note)
    return shown, was


# -- Continue ----------------------------------------------------------------------------------------------------------


def _ends(options: ActionInput) -> bool:
    return bool(clip_end.split(dict(options.settings))[1])


def _to_picture(
    context: ControlContext, options: ActionInput, seconds: float | None, seed: int
) -> ToPicture:
    """PHONE-END-PICTURE: what makes the clip from the chosen frame to the end picture (the PC's "End on a picture...":
    a clip of its own, on a start and end image engine)."""

    catalog = engine_catalog()
    default = default_engine(context, catalog)
    asked = dict(options.settings)
    if not catalog.ending:
        raise ActionRefused("video_unavailable")
    wanted = asked.get("workflow_id", catalog.ending[0].workflow_id)
    if wanted not in {item.workflow_id for item in catalog.ending}:
        raise clip_end.refused("continue_clip", SETTINGS_VERSION, clip_end.NO_END)
    picked = clip_end.split(asked)[1]
    clip_end.resolve(context, picked, action="continue_clip", version=SETTINGS_VERSION)

    def make(frame: Path, digest: str, prompt: str, negative: str, own: float | None) -> Clip:
        length = own if seconds is None else seconds
        settings = {
            **picked,
            "workflow_id": wanted,
            **({} if length is None else {"duration_seconds": length}),
            **({"negative": negative} if negative else {}),
        }
        return make_clip(
            context, catalog, default, frame, digest, seed, settings, SETTINGS_VERSION, text=prompt
        )

    return make


def _continue_ask(
    options: ActionInput,
) -> tuple[ContinueAsk, float | None, frozenset[str], continue_motion.MotionAsk | None]:
    """``(the words, hand-off and helpers asked, the length in seconds, the keys moved to a bound, the movement of a
    motion-driven take or None)``."""

    requested, slots = clip_helpers.split(clip_end.split(dict(options.settings))[0])
    requested.pop("workflow_id", None) if _ends(options) else None
    # Taken out before the check: an emptied motion box means something, and the generic check drops empty text.
    words = {name: requested.pop(name) for name in WORD_LIMITS if name in requested}
    found = continue_set(length_entry(0.5, DURATION_MAX_SECONDS), version=SETTINGS_VERSION)
    try:
        motion = continue_motion.take_ask(requested)
        outcome = validate_settings(found, requested, options.settings_version)
    except SettingError as refused:
        raise ActionRefused(refused.code) from refused
    pick = str(outcome.values.get("frame", DEFAULT_PICK))
    at = outcome.values.get("frame_s") if pick == PICK_AT else None
    ask = ContinueAsk(words, pick, None if at is None else float(at), slots)
    return ask, outcome.values.get("duration_seconds"), outcome.clamped, motion


def _continue_clip(
    context: ControlContext, path: Path, digest: str, seed: int, options: ActionInput
) -> CompiledAction:
    if path.suffix.lower() not in _VIDEO_SUFFIXES:
        raise ActionRefused("operation_unsupported")
    if options.variants is not None:
        raise ActionRefused("operation_unsupported")  # a continuation is one Storyboard take
    root = context.output_root
    if root is None:
        raise ActionRefused("video_unavailable")

    def shown(
        own: Mapping[str, str] | None = None,
        hint: str = "",
        offer: Sequence[dict[str, Any]] = (),
    ) -> dict[str, Any]:
        length = length_entry(0.5, DURATION_MAX_SECONDS)
        return continue_set(length, version=SETTINGS_VERSION, own=own, hint=hint, offer=offer)

    def told(refusal: continue_motion.MotionRefused) -> ActionRefused:
        return ActionRefused(refusal.detail, settings=shown(hint=refusal.why))

    try:
        ask, seconds, clamped, motion = _continue_ask(options)
    except continue_motion.MotionRefused as refusal:
        raise told(refusal) from refusal
    onto = None
    if _ends(options):
        if options.batch is not None:
            raise clip_end.refused("continue_clip", SETTINGS_VERSION, clip_end.ONE_CLIP)
        if motion is not None or ask.helpers is not None:
            raise ActionRefused("operation_unsupported", settings=shown(hint=NOT_WITH_END))
        onto = _to_picture(context, options, seconds, seed)
    jobs = context.app
    service = phone_storyboard_service(context.repository, root, lambda: jobs.job_service)
    try:
        done = compile_continuation(
            service,
            root,
            path,
            digest,
            " ".join(options.text.split()),
            seed,
            video=gateway_make_video,
            seconds=seconds,
            ask=ask,
            motion=motion,
            library=context.video,
            onto=onto,
        )
    except ContinueNeedsPrompt as empty:
        asking = shown(empty.own, offer=empty.offer)
        raise ActionRefused("prompt_required", settings=asking) from empty
    except continue_motion.MotionRefused as refusal:
        raise told(refusal) from refusal
    except HandoffError as unplaced:
        raise ActionRefused("setting_invalid", settings=shown(hint=str(unplaced))) from unplaced
    except SettingError as refused:
        raise ActionRefused(refused.code) from refused
    changes: tuple[Mapping[str, str], ...] = done.changes
    values: dict[str, Any] = dict(done.values)
    if seconds is not None and done.length:
        note = "clamped" if "duration_seconds" in clamped or done.length_clamped else ""
        change = {
            "key": "duration_seconds",
            "label": LABELS["duration_seconds"],
            "from": done.length_before,
            "to": done.length,
            **({"note": note} if note else {}),
        }
        changes, values = (*changes, change), {**values, "duration_seconds": seconds}
    elif seconds is not None:
        raise ActionRefused("setting_invalid")  # this engine has one length
    lines = (*done.lines, "The clip comes back to the inbox when it is published.")
    common: dict[str, Any] = {
        "reprocess": False,
        "kind": "video",
        "changes": changes,
        "settings": values,
        "settings_version": SETTINGS_VERSION,
        "adjustable": shown(done.own, offer=done.offer),
    }
    if (make := done.build) is not None:

        def build(admit: Any) -> list[str]:
            try:
                return make(admit)
            except continue_motion.MotionRefused as refusal:  # found when its window is cut
                raise told(refusal) from refusal

        return CompiledAction((), lines, done.warnings, done.identity, build=build, **common)
    return CompiledAction(
        tuple(done.video.records),
        lines,
        done.warnings,
        done.identity,
        require_current=done.video.require_current,
        **common,
    )


# -- the handler -------------------------------------------------------------------------------------------------------


class ClipHandler(ControlHandler):
    def ready(self, context: ControlContext, request: Any | ActionRequest | None) -> bool:
        return True  # clips need no list from a backend; what is gone on arrival is refused then

    def setting_sets(self, context: ControlContext) -> list[dict[str, Any]]:
        return published_sets()

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        # One ``engines`` section for each gateway: without helpers, with them, (PB-2) with Make clips as well, and
        # (PHONE-BATCH-MOTION) with a motion line for each picture.
        helpers, batch = clip_helpers.HELPERS_FEATURE, BATCH_FEATURE
        lines, ltx, end = ITEM_MOTION_FEATURE, LTX_LORA_FEATURE, clip_end.END_FEATURE
        times = clip_times.TIMES_FEATURE

        def latest() -> Section:  # everything the newest gateway takes, less the times
            return engines_section(
                helpers=True, batch=True, item_motion=True, ltx_lora=True, end_picture=True
            )

        return (
            SectionSource(lambda: (engines_section(),), build_every=60.0, without=helpers),
            SectionSource(
                lambda: (engines_section(helpers=True),),
                build_every=60.0,
                feature=helpers,
                without=batch,
            ),
            SectionSource(
                lambda: (engines_section(helpers=True, batch=True),),
                build_every=60.0,
                feature=batch,
                without=lines,
            ),
            SectionSource(
                lambda: (engines_section(helpers=True, batch=True, item_motion=True),),
                build_every=60.0,
                feature=lines,
                without=ltx,
            ),
            SectionSource(  # VIDEO-LORA-LTX25-PHONE: the LTX LoRA choice
                lambda: (
                    engines_section(helpers=True, batch=True, item_motion=True, ltx_lora=True),
                ),
                build_every=60.0,
                feature=ltx,
                without=end,
            ),
            SectionSource(  # PHONE-END-PICTURE: the start and end image engines too
                lambda: (latest(),),
                build_every=60.0,
                feature=end,
                without=times,
            ),
            SectionSource(  # CLIP-LENGTH-COST: the expected time of each length
                lambda: (clip_times.with_times(latest(), context),),
                build_every=60.0,
                feature=times,
            ),
        )

    def compile_action(
        self,
        context: ControlContext,
        action: str,
        path: Path,
        digest: str,
        seeds: tuple[int, ...],
        options: ActionInput,
    ) -> CompiledAction:
        if not seeds:
            raise ActionRefused("compile_failed")
        seed = seeds[0] % SEED_MAX
        compilers = {
            "make_video": _make_video,
            "rerun_clip": _rerun_clip,
            "continue_clip": _continue_clip,
        }
        compile_with = compilers.get(action)
        if compile_with is None:
            raise ActionRefused("control_unavailable")
        try:
            return compile_with(context, path, digest, seed, options)
        except ActionRefused:
            raise
        except SiteOutputError:
            raise  # a closed code already
        except (OSError, ValueError, RuntimeError, KeyError) as broken:
            raise ActionRefused("compile_failed") from broken


HANDLER = ClipHandler()

__all__ = [
    "GROUP_NAME",
    "HANDLER",
    "LABELS",
    "SETTINGS_VERSION",
    "TICK",
    "TICK_VERSION",
    "ClipHandler",
]
