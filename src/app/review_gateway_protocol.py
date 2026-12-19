"""Closed-list codec for the review gateway sync contract (RG-120, schema ``stablenew.review-gateway-sync.v1``).

Everything the gateway sends is untrusted. Each payload is checked field by field against the closed lists in
``docs/schemas/stablenew.review-gateway-sync.v1.json``: unknown keys, unknown kinds, unknown actions, wrong types and
anything path-shaped are refused. Items are named only by library id plus SHA-256 (RG-100 invariant 3).
PHONE-CONTROL adds ``control_request``: an item-less request about opaque ids, each control with a closed set of
members; what they mean is checked by the control's own handler.
REVIEW-LANES adds reason ids, a note, a lane and a stage pair to a decision, checked for shape only: what they mean
is ``src/review/review_lists.py``'s business, and an unknown id never refuses a record.
CLIP-REVIEW adds ``clip_review`` to a decision; its values are closed sets (``src/review/clip_review.py``), so an
unknown one refuses the record.

Pure functions and frozen records; no I/O, no logging of payload text.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.pipeline.output_naming import DESCRIPTIVE_NAME
from src.review.clip_review import ClipReview, parse_clip_review
from src.review.review_lists import ALBUM_ID, ENTRY_ID, MAX_ALBUM_NAME, MAX_NOTE, LaneRequest

SCHEMA_VERSION = "stablenew.review-gateway-sync.v1"
#: PHONE-FAST: the phone's review sections (the schema's ``item_source``).
ITEM_SOURCES = ("pipeline", "learning", "reprocess", "video", "testing", "other")

SHA256 = re.compile(r"[0-9a-f]{64}")
LIBRARY_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
RUN_ID = re.compile(r"[0-9]{8}_[0-9]{6}_[A-Za-z0-9._ -]{1,96}")
DEVICE_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9_-]{16,128}")
CODE_SALT = re.compile(r"[0-9a-f]{32}")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
GIT_SHA = re.compile(r"[0-9a-f]{40}")

RECORD_KINDS = frozenset({"decision", "action_request", "admin_request", "control_request"})
VERDICTS = frozenset({"keep", "delete", "hold"})
TAGS = frozenset({"face", "hands", "anatomy", "artifact", "prompt_miss", "needs_fix"})
#: REVIEW-LANES: which member of a stage pair a decision is about; ``superseded`` is only a Delete.
PAIR_ROLES = frozenset({"chosen", "superseded", "both", "neither"})
SUPERSEDED = "superseded"
#: A stage group id has the shape of an album id: 16 hex.
_GROUP_ID = ALBUM_ID
MAX_REASONS_PER_DECISION = 8
ACTIONS = frozenset(
    {
        "fix_face",
        "fix_hands",
        "fix_both",
        "more_like_this",
        "another_model",
        "aspect_ratio",
        "prompt_tweak",
        "make_video",
        "rerun_clip",
        "continue_clip",
        "prompt_edit",
        "follow_motion",
        "replay_job",
        "storyboard_from_image",
        "storyboard_from_clip",
        "branch_take",
    }
)
#: ``admin`` (LAUNCH-UPDATE-2, D2) is only ever put in an offer the desktop creates for remote update.
SCOPES = frozenset({"review", "queue", "admin"})
OUTCOMES = frozenset({"applied", "refused", "duplicate"})
CONTENT_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "video/mp4", "video/webm"})
IMMICH_STATUSES = frozenset({"uploaded", "duplicate", "failed"})

DIGEST_MISMATCH = "digest_mismatch"
UNKNOWN_ITEM = "unknown_item"
REVOKED_DEVICE = "revoked_device"
NOT_GRANTED = "not_granted"
INVALID_RECORD = "invalid_record"
FAVORITE_WITH_DELETE = "favorite_with_delete"
ARCHIVE_FAILED = "archive_failed"
ADMISSION_REFUSED = "admission_refused"
SUMMARY_CHANGED = "summary_changed"
ACTION_UNAVAILABLE = "action_unavailable"
PREPARE_REQUIRED = "prepare_required"
#: LANE-FREE: a hold for an item that already has a Keep or a Delete.
ALREADY_DECIDED = "already_decided"
#: LAUNCH-UPDATE reason codes, acknowledged to an admin phone (``src/app/live_update.py`` and the updater script),
#: plus ``request_expired`` and ``update_unavailable`` from the remote hand-off (``src/app/live_update_remote.py``).
UPDATE_REASONS = frozenset(
    {
        "invalid_request",
        "remote_update_disabled",
        "update_unavailable",
        "update_in_progress",
        "rate_limited",
        "request_expired",
        "wrong_branch",
        "wrong_upstream",
        "origin_mismatch",
        "dirty_checkout",
        "fetch_failed",
        "git_failed",
        "target_moved",
        "already_current",
        "not_fast_forward",
        "not_github_signed",
        "github_unavailable",
        "environment_drift",
        "queue_unavailable",
        "busy_timeout",
        "updater_failed",
        "updater_lost",
        "old_app_did_not_exit",
        "checkout_changed",
        "merge_failed",
        "rolled_back",
        "rollback_failed",
    }
)
ADMIN_ACTIONS = frozenset({"update_and_restart"})
UPDATE_STATUSES = frozenset({"applied", "refused", "already_current"})
UPDATE_HEALTH = frozenset({"confirmed", "unconfirmed", "exited"})
UPDATE_SOURCES = frozenset({"desktop", "remote"})
QUEUE_STATES = frozenset({"idle", "running", "paused", "held", "unknown"})
UPDATE_STATES = frozenset({"idle", "in_progress"})
UPDATE_PHASES = frozenset({"checking", "waiting_for_job", "restarting"})
MAX_STATUS_COUNT = 1_000_000
REASON_CODES = frozenset(
    {
        DIGEST_MISMATCH,
        UNKNOWN_ITEM,
        REVOKED_DEVICE,
        NOT_GRANTED,
        INVALID_RECORD,
        FAVORITE_WITH_DELETE,
        ARCHIVE_FAILED,
        ADMISSION_REFUSED,
        SUMMARY_CHANGED,
        ACTION_UNAVAILABLE,
        PREPARE_REQUIRED,
        ALREADY_DECIDED,
    }
    | UPDATE_REASONS
)

#: RG-140 slice 1.
SLICE_ONE_ACTIONS = frozenset({"fix_face", "fix_hands", "fix_both", "more_like_this"})
#: RG-140 slice 2.
SLICE_TWO_ACTIONS = frozenset({"another_model", "aspect_ratio", "prompt_tweak", "make_video"})
#: V1-6: actions on a video item (all the others take an image). Never offline: no ``queue`` step (RG-160).
CLIP_ACTIONS = frozenset({"continue_clip"})
#: PHONE-CONTROL: compiled by their package's handler (``phone_control.registry``), refused until it lands.
EXTENSION_ACTIONS = frozenset({"prompt_edit", "rerun_clip", "follow_motion", "replay_job"})
#: PHONE-STORYBOARD: make a Storyboard from a picture or a clip, or another take of a shot. Never offline either.
STORYBOARD_ACTIONS = frozenset({"storyboard_from_image", "storyboard_from_clip", "branch_take"})
PHONE_ACTIONS = (
    SLICE_ONE_ACTIONS | SLICE_TWO_ACTIONS | CLIP_ACTIONS | EXTENSION_ACTIONS | STORYBOARD_ACTIONS
)
#: PHONE-BATCH PB-3a: the actions whose requests may name the batch they belong to (``params.batch``).
BATCH_ACTIONS = frozenset({"fix_face", "fix_hands", "fix_both"})
#: PHONE-BATCH PB-3b: Tweak prompt for many pictures is ``prompt_edit`` with edits (``params.settings``) and a batch.
TWEAK_BATCH_ACTIONS = frozenset({"prompt_edit"})
#: BATCH-CONTINUE: Continue and Again with changes for many clips are ``continue_clip`` and ``rerun_clip`` with a batch.
CLIP_BATCH_ACTIONS = frozenset({"continue_clip", "rerun_clip"})
#: Actions whose prepare names one of the PC's options (``params.choice``); without one the PC lists them.
CHOICE_ACTIONS = frozenset({"another_model", "aspect_ratio"})
#: Actions whose prepare carries one line of the owner's words (``params.text``): required for ``prompt_tweak``.
TEXT_ACTIONS = frozenset({"prompt_tweak", "make_video", "continue_clip"}) | STORYBOARD_ACTIONS
CHOICE_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
#: Changed settings (``params.settings``): the codec checks shape and size only; which keys and values mean something
#: is decided by the PC's descriptor sets.
SETTING_KEY = re.compile(r"[a-z0-9_]{1,40}")
MAX_SETTINGS = 40
MAX_SETTING_TEXT = 4000
_SETTING_NUMBER_LIMIT = 10**18  # the schema's bound; far beyond any setting
_PLAIN_LINE = re.compile(r"[^\x00-\x1f\x7f]+")
MAX_TEXT = 200
MAX_CHOICES = 100
MAX_SETTINGS_VERSION = 1_000_000
RECIPE_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
SUGGESTION_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")

# -- PHONE-CONTROL (design 5.3) -------------------------------------------------------------------------------------
#: The members of each control's ``params`` beside the step and its prepare reference. One line a control: the owning
#: package changes only its own.
CONTROL_PARAMS: Mapping[str, frozenset[str]] = {
    "run_pack": frozenset(
        {
            "rows",
            "row_edits",
            "row_slots",
            "row_units",
            "settings",
            "settings_version",
            "recipe",
            "assist",
        }
    ),
    "recipe_save": frozenset(
        {"name", "for", "values", "settings_version", "item", "revision", "copy_of"}
    ),
    "recipe_delete": frozenset(),
    "recipe_order": frozenset({"order", "order_revision"}),
    "learning_experiment": frozenset({"variable", "values", "images_per_value", "card"}),
    "learning_proposal": frozenset(),
    "assist": frozenset({"ask", "for", "text", "row", "settings", "retry"}),
    "queue_op": frozenset({"op"}),
    "lane_op": frozenset({"op", "action", "settings", "settings_version", "recipe"}),
    # LEARN-PHONE-OPEN: ``experiment`` names the open experiment a rate, close or reopen is about.
    "learned": frozenset({"act", "revision", "decision", "experiment"}),
    "motion_harvest": frozenset({"first_s", "last_s", "name", "label"}),
    # CLIP-REVIEW CR-4: Frame. ``frame`` is ``last`` or ``at``; ``time_s`` is the paused time, with ``at`` only.
    "use_frame": frozenset({"frame", "time_s"}),
    # PHONE-BATCH PB-2: Make clips. No ``variants``: a batch has one setting set for N pictures.
    # PHONE-BATCH-MOTION: ``item_motion`` gives a picture its own motion words.
    "clip_batch": frozenset({"settings", "settings_version", "recipe", "item_motion"}),
    # MORE-INFO-2: More info's full prompt and settings; read only, prepare only.
    "item_settings": frozenset(),
    # REFPACK-POSE-SET: draw the pinned OpenPose set; ``bodies`` and ``angles`` are ids, ``size`` is [width, height].
    "pose_set": frozenset({"bodies", "angles", "size"}),
}
CONTROLS = frozenset(CONTROL_PARAMS)
#: What each control may be about (the member that names it; ``""`` is the empty target of a queue-wide op).
CONTROL_TARGETS: Mapping[str, frozenset[str]] = {
    "run_pack": frozenset({"pack"}),
    "recipe_save": frozenset({"recipe"}),
    "recipe_delete": frozenset({"recipe"}),
    "recipe_order": frozenset({"recipe"}),
    "learning_experiment": frozenset({"item"}),
    "learning_proposal": frozenset({"proposal"}),
    "assist": frozenset({"item", "pack"}),
    "queue_op": frozenset({"job", "batch", ""}),  # PB-5: ``batch``, the waiting jobs of a batch
    "lane_op": frozenset({"lane"}),
    "learned": frozenset({"proposal"}),
    "motion_harvest": frozenset({"item"}),
    "use_frame": frozenset({"item"}),
    "clip_batch": frozenset({"items"}),
    "item_settings": frozenset({"item"}),
    "pose_set": frozenset({""}),
}
#: REVIEW-LANES: the most items one ``lane_op`` names; PHONE-BATCH OD-B1: the most one batch action takes.
MAX_LANE_ITEMS = 50
#: The steps a control takes, where not all of them.
CONTROL_STEPS: Mapping[str, frozenset[str]] = {
    "assist": frozenset({"prepare"}),
    "queue_op": frozenset({"prepare", "confirm"}),
    "item_settings": frozenset({"prepare"}),
    "pose_set": frozenset({"prepare", "confirm"}),
}
#: Members a confirm may repeat beside its prepare reference.
CONTROL_CONFIRM_PARAMS: Mapping[str, frozenset[str]] = {
    "queue_op": frozenset({"op"}),
    "lane_op": frozenset({"op"}),
}
#: The catalog sections (design 5.1), each its own document. ``review_lists`` and ``lanes`` are REVIEW-LANES;
#: ``motion_prompts`` is MOTION-PROMPTS; ``learned`` is LEARN-LOOP LOOP-3; ``recipes/<n>`` and ``recipe_forms`` are
#: RECIPES-2; ``motions`` is PHONE-MOTION PM-2.
SECTION_NAME = re.compile(
    r"settings|engines|packs|recipes|learning|learned|queue|motion_prompts|motions|follow_engine|replay|engine_info|assist|refpack"
    r"|pose_set|ai_looks|pack/[0-9a-f]{16}(?:/[0-9]{1,3})?"
    r"|review_lists|lanes|lanes/[a-z][a-z0-9_]{1,31}/[0-9]{1,3}|recipes/[0-9]{1,3}|recipe_forms"
)
_PACK_ID = re.compile(r"[0-9a-f]{16}")
_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_BATCH_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
#: IG-5: an idle-GPU inbox batch's own id (``[a-z0-9][a-z0-9._-]{0,63}``), the target of ``queue_op`` ``hold`` and ``resume`` only.
_INBOX_BATCH_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
INBOX_QUEUE_OPS = frozenset({"hold", "resume"})
_MAX_ITEMS = 200
_MAX_DEPTH = 3
#: ``queue`` (RG-160) is the one step of a request made while the PC was away: compiled and admitted on arrival.
STEPS = frozenset({"prepare", "confirm", "queue"})
#: An answer that is not final yet: the record is neither recorded nor acknowledged and is asked again later.
IN_PROGRESS = "in_progress"
MAX_SEEDS = 8
#: BUG-CONTINUE-CLIP: why a video has no job to continue from. A gateway without the ``clip_refusals`` feature refuses
#: an acknowledgement that names one, so it is sent ``provenance_unverified`` instead.
CLIP_REFUSALS = frozenset({"clip_job_unfinished", "clip_job_unknown", "clip_not_generated"})
#: Why an action could not be prepared or admitted (``receipt.detail``): closed codes, never compiler text.
DETAILS = (
    CLIP_REFUSALS
    | frozenset(
        {
            "not_an_image",
            "source_changed",
            "provenance_unverified",
            "recipe_not_variable",
            "model_unavailable",
            "not_registered",  # PHONE-RERUN: the recorded model or workflow version is no longer registered
            "model_family_refused",
            "adetailer_unavailable",
            "detector_unavailable",
            "operation_unsupported",
            "not_a_take",
            "choice_unavailable",
            "no_change",
            "prompt_required",
            "setting_unknown",
            "setting_invalid",
            "attest_required",
            "settings_stale",
            "control_unavailable",
            "assist_unavailable",
            "size_unsupported",
            "video_unavailable",
            "app_busy",
            "app_shutting_down",
            "compile_failed",
        }
    )
)
#: ``none``: a control that queues nothing (saving a recipe, a queue operation).
QUEUE_POSITIONS = frozenset({"next", "last", "none"})
MAX_SUMMARY_LINES = 8
MAX_SUMMARY_WARNINGS = 8
#: As many as a request can change (``MAX_SETTINGS``), so the summary shows all that its revision fingerprints.
MAX_SUMMARY_CHANGES = 40
#: Why a change is not simply what was asked (PHONE-CONTROL 5.5).
CHANGE_NOTES = frozenset({"clamped", "policy_owned", "not_applied", "from_recipe", "from_ai"})
#: Technical transport bounds, not quotas: a summary counts what would be queued, a receipt lists the first ids.
MAX_SUMMARY_JOBS = 10_000
MAX_RECEIPT_JOBS = 64

MAX_PAGE_RECORDS = 500
MAX_ENROLLED_DEVICES = 50
MAX_PAGE_BYTES = 4 * 1024 * 1024
MAX_MEDIA_BYTES = 4294967296

#: PHONE-UX-28: one of each pair that is misread for the other (2/Z, 5/S, 8/B, 6/G, F/E), and no 0, 1, I, L, O or U.
#: 25 characters at 9 places are 3.8e12 codes; the 30 characters at 8 places before it were 6.6e11. The gateway reads a
#: typed Z, S, B, G or E as its twin (``store.normalize_code``), by this length: change both together.
PAIRING_ALPHABET = "23456789ACDFHJKMNPQRTVWXY"
PAIRING_CODE_LENGTH = 9
PAIRING_TTL_SECONDS = 300
PAIRING_MAX_ATTEMPTS = 5


class ProtocolError(ValueError):
    """A payload outside the contract. ``str(error)`` is a stable, content-free reason."""


def _fail() -> ProtocolError:
    return ProtocolError(INVALID_RECORD)


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    payload = dict(pairs)
    if len(payload) != len(pairs):
        raise ProtocolError(INVALID_RECORD)
    return payload


def parse_json(raw: bytes, *, limit: int = MAX_PAGE_BYTES) -> Any:
    """Decode a bounded JSON body; duplicate keys are a refusal, not "last one wins"."""

    if len(raw) > limit:
        raise ProtocolError("response_too_large")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise ProtocolError(INVALID_RECORD) from error


def encode_json(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode()


# -- field checks ---------------------------------------------------------------------------------------------------


def _object(
    value: Any, required: set[str], optional: set[str] | frozenset[str] = frozenset()
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail()
    keys = set(value)
    if not required <= keys or not keys <= required | optional:
        raise _fail()
    return value


def _text(value: Any, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise _fail()
    return value


def _bounded_text(value: Any, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise _fail()
    return value


def _bool(value: Any) -> bool:
    if type(value) is not bool:
        raise _fail()
    return value


def _choice(value: Any, choices: frozenset[str]) -> str:
    if not isinstance(value, str) or value not in choices:
        raise _fail()
    return value


def parse_uuid(value: Any) -> str:
    if not isinstance(value, str) or not _UUID.fullmatch(value):
        raise _fail()
    return str(uuid.UUID(value))


def parse_timestamp(value: Any) -> datetime:
    """RFC 3339 date-time with an explicit offset (``Z`` or ``+hh:mm``)."""

    if not isinstance(value, str) or not 20 <= len(value) <= 40 or "T" not in value:
        raise _fail()
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError as error:
        raise _fail() from error
    if parsed.tzinfo is None:
        raise _fail()
    return parsed.astimezone(UTC)


def utc_text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def utc_now() -> datetime:
    return datetime.now(UTC)


# -- gateway -> PC ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ItemRef:
    library_id: str
    sha256: str


@dataclass(frozen=True)
class PairRef:
    """REVIEW-LANES: the stage group a decision belongs to (16 hex) and the member's part in it."""

    group: str
    role: str


@dataclass(frozen=True)
class Decision:
    verdict: str
    favorite: bool
    tags: tuple[str, ...]
    #: REVIEW-LANES, all optional and untrusted.
    reasons: tuple[str, ...] = ()
    note: str = ""
    lane: LaneRequest | None = None
    lists_revision: str = ""
    pair: PairRef | None = None
    #: CLIP-REVIEW: how a finished clip was rated.
    clip_review: ClipReview | None = None


@dataclass(frozen=True)
class ActionRequest:
    """A phone action (RG-140): ``prepare`` asks for a summary, ``confirm`` admits what that summary showed.

    ``queue`` (RG-160) was made while the PC was away and is admitted on arrival.
    """

    action: str
    step: str = "prepare"
    count: int | None = None
    prepared_record: str = ""
    summary_revision: str = ""
    #: Slice 2, on prepare or queue only: an option id the PC listed (``CHOICE_ACTIONS``), and the owner's words
    #: (``TEXT_ACTIONS``). Untrusted: the text is one bounded line of plain text, used only as prompt text.
    choice: str = ""
    text: str = ""
    #: PHONE-REWORK-KNOBS, on prepare or queue only: ``(key, value)`` the owner changed.
    settings: tuple[tuple[str, Any], ...] = ()
    #: PHONE-CONTROL, likewise: the set version the phone drew, the recipe ``(id, revision)`` it applied, the one
    #: setting to vary with its values, and the AI suggestion the values came from.
    settings_version: int | None = None
    recipe: tuple[str, int] | None = None
    variants: tuple[str, tuple[Any, ...]] | None = None
    suggestion: str = ""
    #: PHONE-BATCH PB-3a: ``(batch id, this item's zero-based position, how many were selected)``.
    batch: tuple[str, int, int] | None = None


@dataclass(frozen=True)
class ActionInput:
    """What a prepare chose: an option id, the owner's words and changed settings. A confirm reuses the prepare's."""

    choice: str = ""
    text: str = ""
    settings: tuple[tuple[str, Any], ...] = ()
    settings_version: int | None = None
    recipe: tuple[str, int] | None = None
    variants: tuple[str, tuple[Any, ...]] | None = None
    suggestion: str = ""
    batch: tuple[str, int, int] | None = None

    @classmethod
    def of(cls, request: Any) -> ActionInput:
        return cls(
            getattr(request, "choice", ""),
            getattr(request, "text", "").strip(),
            request.settings,
            request.settings_version,
            request.recipe,
            getattr(request, "variants", None),
            request.suggestion,
            getattr(request, "batch", None),
        )


@dataclass(frozen=True)
class ControlRequest:
    """A PHONE-CONTROL request about opaque ids (design 5.3). ``params`` are the control's own members, bounded but
    not interpreted: its handler checks them."""

    control: str
    step: str
    target: Mapping[str, Any]
    params: Mapping[str, Any]
    prepared_record: str = ""
    summary_revision: str = ""
    settings: tuple[tuple[str, Any], ...] = ()
    settings_version: int | None = None
    recipe: tuple[str, int] | None = None
    suggestion: str = ""


@dataclass(frozen=True)
class OutboxRecord:
    record_id: str
    idempotency_key: str
    device_id: str
    created_at: datetime
    target: ItemRef
    kind: str
    decision: Decision | None
    action_request: ActionRequest | None


@dataclass(frozen=True)
class ControlRecord:
    """A ``control_request`` outbox record; ``target`` is set only when the control is about a library item."""

    record_id: str
    idempotency_key: str
    device_id: str
    created_at: datetime
    request: ControlRequest
    target: ItemRef | None = None
    kind: str = "control_request"


@dataclass(frozen=True)
class AdminRecord:
    """An ``admin_request`` (LAUNCH-UPDATE-2): no item target, only the ``origin/main`` commit the phone showed."""

    record_id: str
    idempotency_key: str
    device_id: str
    created_at: datetime
    action: str
    expected_sha: str
    kind: str = "admin_request"


@dataclass(frozen=True)
class EnrolledDevice:
    device_id: str
    offer_id: str
    label: str
    enrolled_at: datetime
    #: PHONE-CORE PP-1: ``None`` from a gateway that does not report it, or a phone that has asked for nothing yet.
    last_seen_at: datetime | None = None


@dataclass(frozen=True)
class OutboxPage:
    records: tuple[Any, ...]
    next_cursor: str | None
    enrolled_devices: tuple[EnrolledDevice, ...]


def _item_ref(value: Any) -> ItemRef:
    body = _object(value, {"library_id", "sha256"})
    return ItemRef(_text(body["library_id"], LIBRARY_ID), _text(body["sha256"], SHA256))


#: Also no unpaired surrogate: a section carrying one would be refused every cycle.
_ALBUM_NAME = re.compile(r"[^/\\\x00-\x1f\x7f\ud800-\udfff]+")


def _lane(value: Any) -> LaneRequest:
    body = _object(value, {"id"}, {"action", "album"})
    action = body.get("action")
    album_id = album_name = ""
    if "album" in body:
        album = body["album"]
        if isinstance(album, dict) and "id" in album:
            album_id = _text(_object(album, {"id"})["id"], ALBUM_ID)
        else:
            album_name = _text(_object(album, {"name"})["name"], _ALBUM_NAME)
            if len(album_name) > MAX_ALBUM_NAME:
                raise _fail()
    return LaneRequest(
        _text(body["id"], ENTRY_ID),
        "" if action is None else _choice(action, ACTIONS | {"desk"}),
        album_id,
        album_name,
    )


def _decision(value: Any) -> Decision:
    body = _object(
        value,
        {"verdict", "favorite"},
        {"tags", "reasons", "note", "lane", "lists_revision", "pair", "clip_review"},
    )
    tags_value = body.get("tags", [])
    if not isinstance(tags_value, list) or len(tags_value) > 6:
        raise _fail()
    tags = tuple(_choice(tag, TAGS) for tag in tags_value)
    reasons_value = body.get("reasons", [])
    if not isinstance(reasons_value, list) or len(reasons_value) > MAX_REASONS_PER_DECISION:
        raise _fail()
    reasons = tuple(_text(reason, ENTRY_ID) for reason in reasons_value)
    if len(set(tags)) != len(tags) or len(set(reasons)) != len(reasons):
        raise _fail()
    pair = None
    if "pair" in body:
        found = _object(body["pair"], {"group", "role"})
        pair = PairRef(_text(found["group"], _GROUP_ID), _choice(found["role"], PAIR_ROLES))
    clip_review = None
    if "clip_review" in body:
        try:
            clip_review = parse_clip_review(body["clip_review"])
        except ValueError as error:
            raise _fail() from error
    return Decision(
        _choice(body["verdict"], VERDICTS),
        _bool(body["favorite"]),
        tags,
        reasons,
        _bounded_text(body.get("note", ""), MAX_NOTE),
        _lane(body["lane"]) if "lane" in body else None,
        _text(body["lists_revision"], SHA256) if "lists_revision" in body else "",
        pair,
        clip_review,
    )


def _scalar(value: Any, text_limit: int = MAX_SETTING_TEXT) -> Any:
    """Text, a boolean or a finite number."""

    if (
        (isinstance(value, str) and len(value) <= text_limit)
        or type(value) is bool
        # Compared, never converted: an integer no float can hold is just over the bound, and NaN is under nothing.
        or (type(value) in (int, float) and abs(value) <= _SETTING_NUMBER_LIMIT)
    ):
        return value
    raise _fail()


def _settings(value: Any) -> tuple[tuple[str, Any], ...]:
    """A flat object of plain values. Anything nested or null is refused."""

    if not isinstance(value, dict) or len(value) > MAX_SETTINGS:
        raise _fail()
    return tuple((_text(key, SETTING_KEY), _scalar(value[key])) for key in sorted(value))


def _whole(value: Any, highest: int) -> int:
    if type(value) is not int or not 1 <= value <= highest:
        raise _fail()
    return value


def _references(params: Mapping[str, Any]) -> dict[str, Any]:
    """The members a request of either kind may carry about where its settings came from."""

    found: dict[str, Any] = {}
    if "settings" in params:
        found["settings"] = _settings(params["settings"])
    if "settings_version" in params:
        found["settings_version"] = _whole(params["settings_version"], MAX_SETTINGS_VERSION)
    if "recipe" in params:
        recipe = _object(params["recipe"], {"id", "revision"})
        found["recipe"] = (
            _text(recipe["id"], RECIPE_ID),
            _whole(recipe["revision"], MAX_SETTINGS_VERSION),
        )
    if "assist" in params:
        assist = _object(params["assist"], {"suggestion_id"})
        found["suggestion"] = _text(assist["suggestion_id"], SUGGESTION_ID)
    return found


def _batch_ref(value: Any) -> tuple[str, int, int]:
    """PB-3a: ``{id, index, count}``: a lower-case UUID, and a zero-based ``index`` inside ``count`` (1 to 50)."""

    body = _object(value, {"id", "index", "count"})
    count, index = body["count"], body["index"]
    if type(count) is not int or type(index) is not int:
        raise _fail()
    if not 1 <= count <= MAX_LANE_ITEMS or not 0 <= index < count:
        raise _fail()
    return parse_uuid(body["id"]), index, count


def _variants(value: Any) -> tuple[str, tuple[Any, ...]]:
    body = _object(value, {"key", "values"})
    values = body["values"]
    if not isinstance(values, list) or not 2 <= len(values) <= 4:
        raise _fail()
    return _text(body["key"], SETTING_KEY), tuple(_scalar(item, 400) for item in values)


def _plain(value: Any, depth: int = 0) -> Any:
    """A bounded JSON value of a control's own member."""

    if value is None:
        raise _fail()
    if isinstance(value, dict | list):
        if depth >= _MAX_DEPTH or len(value) > _MAX_ITEMS:
            raise _fail()
        if isinstance(value, list):
            return [_plain(item, depth + 1) for item in value]
        return {_text(key, SETTING_KEY): _plain(item, depth + 1) for key, item in value.items()}
    return _scalar(value)


def _control_target(control: str, value: Any) -> tuple[dict[str, Any], ItemRef | None]:
    if not isinstance(value, dict):
        raise _fail()
    kind = next((name for name in ("pack", "lane") if name in value), next(iter(value), ""))
    if kind not in CONTROL_TARGETS[control]:
        raise _fail()
    if not kind:
        return {}, None
    if kind in ("lane", "items"):  # ``items``: PB-2, many pictures and no lane
        body = _object(value, {"lane", "items"} if kind == "lane" else {"items"})
        if kind == "lane":
            _text(body["lane"], ENTRY_ID)
        items = body["items"]
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_LANE_ITEMS:
            raise _fail()
        if len({_item_ref(item) for item in items}) != len(items):
            raise _fail()
        return body, None  # many items: the control's handler resolves them
    if kind == "batch":  # PB-5: a batch's id, as the phone has it (a uuid, or the hex of one)
        body = _object(value, {"batch"})
        # ``_control_request`` holds every op but IG-5's hold and resume to ``_BATCH_ID`` once it has the op.
        return {
            "batch": _text(body["batch"], _BATCH_ID if control != "queue_op" else _INBOX_BATCH_ID)
        }, None
    if kind == "pack":
        body = _object(value, {"pack", "digest"})
        _text(body["pack"], _PACK_ID)
        _text(body["digest"], SHA256)
        return body, None
    body = _object(value, {kind})
    if kind == "item":
        return body, _item_ref(body["item"])
    named = body[kind]
    if kind == "job":
        _text(named, _JOB_ID)
    elif kind == "proposal" or named is not None or control == "recipe_delete":
        _text(named, RECIPE_ID)  # a recipe being saved for the first time has no id yet
    return body, None


def _control_request(value: Any) -> tuple[ControlRequest, ItemRef | None]:
    body = _object(value, {"control", "target", "params"})
    control = _choice(body["control"], CONTROLS)
    target, item = _control_target(control, body["target"])
    raw = body["params"]
    if not isinstance(raw, dict):
        raise _fail()
    step = _choice(raw.get("step"), CONTROL_STEPS.get(control, STEPS))
    named = {"prepared_record", "summary_revision"}
    if step == "confirm":
        params = _object(raw, {"step", *named}, CONTROL_CONFIRM_PARAMS.get(control, frozenset()))
    else:
        params = _object(raw, {"step"}, CONTROL_PARAMS[control])
    references = _references(params)
    typed = {"step", "settings", "settings_version", "recipe", "assist", *named}
    own = {key: _plain(item_value) for key, item_value in params.items() if key not in typed}
    if control == "queue_op" and "batch" in target and own.get("op") not in INBOX_QUEUE_OPS:
        _text(
            target["batch"], _BATCH_ID
        )  # a batch cancel keeps the id the phone has: a uuid, or the hex of one
    if step == "confirm":
        references.update(
            prepared_record=parse_uuid(params["prepared_record"]),
            summary_revision=_text(params["summary_revision"], SHA256),
        )
    return ControlRequest(control, step, target, own, **references), item


def _action_request(value: Any) -> ActionRequest:
    body = _object(value, {"action", "params"})
    action = _choice(body["action"], ACTIONS)
    added = {"settings", "settings_version", "recipe", "variants", "assist", "batch"}
    params = _object(
        body["params"],
        {"step"},
        {"count", "prepared_record", "summary_revision", "choice", "text"} | added,
    )
    step = _choice(params["step"], STEPS)
    asks = step != "confirm"  # a confirm only names its prepare
    choice = params.get("choice")
    text = params.get("text")
    if (choice is not None and (action not in CHOICE_ACTIONS or not asks)) or (
        text is not None and (action not in TEXT_ACTIONS or not asks)
    ):
        raise _fail()
    if action == "prompt_tweak" and asks and text is None:
        raise _fail()
    if step == "queue" and action in CLIP_ACTIONS | STORYBOARD_ACTIONS:
        raise _fail()  # V1-6: a continuation (and a Storyboard) is always shown before it is made
    if step == "queue" and action in CHOICE_ACTIONS and choice is None:
        raise _fail()  # nothing could list the options: the PC was away when it was made
    if text is not None and not (
        isinstance(text, str) and len(text) <= MAX_TEXT and _PLAIN_LINE.fullmatch(text)
    ):
        raise _fail()
    if added & params.keys() and not asks:
        raise _fail()
    references = _references(params)
    if "variants" in params:
        references["variants"] = _variants(params["variants"])
    if "batch" in params:
        if action not in BATCH_ACTIONS | TWEAK_BATCH_ACTIONS | CLIP_BATCH_ACTIONS:
            raise _fail()
        references["batch"] = _batch_ref(params["batch"])
    count = params.get("count")
    if count is not None and (
        action != "more_like_this"
        or not asks
        or type(count) is not int
        or not 1 <= count <= MAX_SEEDS
    ):
        raise _fail()
    if step == "confirm":
        if not {"prepared_record", "summary_revision"} <= params.keys():
            raise _fail()
        return ActionRequest(
            action,
            step,
            None,
            parse_uuid(params["prepared_record"]),
            _text(params["summary_revision"], SHA256),
        )
    if {"prepared_record", "summary_revision"} & params.keys():
        raise _fail()
    return ActionRequest(
        action,
        step,
        count,
        choice=_text(choice, CHOICE_ID) if choice is not None else "",
        text=text or "",
        **references,
    )


def record_id_of(value: Any) -> str | None:
    """The record id of a record that may be malformed, when it can be acknowledged at all."""

    if not isinstance(value, dict):
        return None
    try:
        return parse_uuid(value.get("record_id"))
    except ProtocolError:
        return None


def _admin_record(value: Any) -> AdminRecord:
    body = _object(
        value, {"record_id", "idempotency_key", "device_id", "created_at", "kind", "admin_request"}
    )
    request = _object(body["admin_request"], {"action", "expected_sha"})
    return AdminRecord(
        record_id=parse_uuid(body["record_id"]),
        idempotency_key=_text(body["idempotency_key"], IDEMPOTENCY_KEY),
        device_id=_text(body["device_id"], DEVICE_ID),
        created_at=parse_timestamp(body["created_at"]),
        action=_choice(request["action"], ADMIN_ACTIONS),
        expected_sha=_text(request["expected_sha"], GIT_SHA),
    )


def _control_record(value: Any) -> ControlRecord:
    body = _object(
        value,
        {"record_id", "idempotency_key", "device_id", "created_at", "kind", "control_request"},
    )
    request, item = _control_request(body["control_request"])
    return ControlRecord(
        record_id=parse_uuid(body["record_id"]),
        idempotency_key=_text(body["idempotency_key"], IDEMPOTENCY_KEY),
        device_id=_text(body["device_id"], DEVICE_ID),
        created_at=parse_timestamp(body["created_at"]),
        request=request,
        target=item,
    )


def parse_record(value: Any) -> OutboxRecord | AdminRecord | ControlRecord:
    if isinstance(value, dict) and value.get("kind") == "admin_request":
        return _admin_record(value)
    if isinstance(value, dict) and value.get("kind") == "control_request":
        return _control_record(value)
    body = _object(
        value,
        {"record_id", "idempotency_key", "device_id", "created_at", "target", "kind"},
        {"decision", "action_request"},
    )
    kind = _choice(body["kind"], RECORD_KINDS - {"admin_request", "control_request"})
    other = "action_request" if kind == "decision" else "decision"
    if kind not in body or other in body:
        raise _fail()
    return OutboxRecord(
        record_id=parse_uuid(body["record_id"]),
        idempotency_key=_text(body["idempotency_key"], IDEMPOTENCY_KEY),
        device_id=_text(body["device_id"], DEVICE_ID),
        created_at=parse_timestamp(body["created_at"]),
        target=_item_ref(body["target"]),
        kind=kind,
        decision=_decision(body["decision"]) if kind == "decision" else None,
        action_request=_action_request(body["action_request"])
        if kind == "action_request"
        else None,
    )


def _enrolled_device(value: Any) -> EnrolledDevice:
    body = _object(value, {"device_id", "offer_id", "enrolled_at"}, {"label", "last_seen_at"})
    seen = parse_timestamp(body["last_seen_at"]) if "last_seen_at" in body else None
    return EnrolledDevice(
        _text(body["device_id"], DEVICE_ID),
        parse_uuid(body["offer_id"]),
        _bounded_text(body.get("label", ""), 64),
        parse_timestamp(body["enrolled_at"]),
        seen,
    )


def parse_outbox_page(value: Any) -> OutboxPage:
    """Check the envelope strictly; records are returned raw so each is validated (and refused) on its own."""

    body = _object(
        value, {"schema_version", "type", "records"}, {"next_cursor", "enrolled_devices"}
    )
    if body["schema_version"] != SCHEMA_VERSION or body["type"] != "outbox_page":
        raise ProtocolError("schema_mismatch")
    records = body["records"]
    if not isinstance(records, list) or len(records) > MAX_PAGE_RECORDS:
        raise _fail()
    cursor = body.get("next_cursor")
    if cursor is not None:
        cursor = _bounded_text(cursor, 256)
    devices = body.get("enrolled_devices", [])
    if not isinstance(devices, list) or len(devices) > MAX_ENROLLED_DEVICES:
        raise _fail()
    return OutboxPage(tuple(records), cursor or None, tuple(_enrolled_device(d) for d in devices))


@dataclass(frozen=True)
class ImmichReceipt:
    record_id: str
    item: ItemRef
    status: str
    immich_asset_id: str
    album: str
    favorite: bool | None
    error_code: str
    at: datetime
    #: REVIEW-LANES: the Gallery album the asset was also added to (or, on a failure, refused for).
    lane_album: str = ""


def parse_immich_receipt(value: Any) -> ImmichReceipt:
    body = _object(
        value,
        {"schema_version", "type", "record_id", "item", "status", "at"},
        {"immich_asset_id", "album", "favorite", "error_code", "lane_album"},
    )
    if body["schema_version"] != SCHEMA_VERSION or body["type"] != "immich_receipt":
        raise _fail()
    return ImmichReceipt(
        record_id=parse_uuid(body["record_id"]),
        item=_item_ref(body["item"]),
        status=_choice(body["status"], IMMICH_STATUSES),
        immich_asset_id=_bounded_text(body.get("immich_asset_id", ""), 64),
        album=_bounded_text(body.get("album", ""), 200),
        favorite=_bool(body["favorite"]) if "favorite" in body else None,
        error_code=_bounded_text(body.get("error_code", ""), 64),
        at=parse_timestamp(body["at"]),
        lane_album=_bounded_text(body.get("lane_album", ""), MAX_ALBUM_NAME),
    )


# -- PC -> gateway ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class MediaVariant:
    sha256: str
    size: int
    content_type: str
    width: int = 0
    height: int = 0

    def payload(self) -> dict[str, Any]:
        if (
            not SHA256.fullmatch(self.sha256)
            or not 1 <= self.size <= MAX_MEDIA_BYTES
            or self.content_type not in CONTENT_TYPES
        ):
            raise ProtocolError("invalid_media")
        body: dict[str, Any] = {
            "sha256": self.sha256,
            "bytes": self.size,
            "content_type": self.content_type,
        }
        if 1 <= self.width <= 16384 and 1 <= self.height <= 16384:
            body.update(width=self.width, height=self.height)
        return body


def item_manifest(
    *,
    item: ItemRef,
    kind: str,
    run_id: str,
    created_at: datetime,
    media: Mapping[str, MediaVariant],
    duration_s: float | None = None,
    display: Mapping[str, Any] | None = None,
    batch: Mapping[str, Any] | None = None,
    parent: ItemRef | None = None,
    source: str = "",
    made_from: ItemRef | None = None,
    made_from_missing: bool = False,
    info: Mapping[str, Any] | None = None,
    stage_group: Mapping[str, Any] | None = None,
    clip_group: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a manifest; refuses anything the contract does not allow rather than trimming silently.

    ``batch`` (the job's N5 batch: ``batch_id``, ``name`` and optionally ``cell`` with ``pack`` and ``model``) is
    display and grouping text: it is bounded and scrubbed like ``display``, and left out when it has no valid id or
    no name, so an unreadable batch never holds an item back.
    """

    _text(item.library_id, LIBRARY_ID)
    _text(item.sha256, SHA256)
    if kind not in ("image", "video") or not RUN_ID.fullmatch(run_id):
        raise ProtocolError("invalid_manifest")
    if (
        not {"thumb_320", "original"}
        <= media.keys()
        <= {
            "thumb_320",
            "preview_1080",
            "mobile_video",
            "original",
        }
    ):
        raise ProtocolError("invalid_manifest")
    if media["original"].sha256 != item.sha256:
        raise ProtocolError("invalid_manifest")
    body: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "type": "item_manifest",
        "item": {"library_id": item.library_id, "sha256": item.sha256},
        "kind": kind,
        "run_id": run_id,
        "created_at": utc_text(created_at),
        "media": {name: variant.payload() for name, variant in media.items()},
    }
    if source:
        body["source"] = _source(source)
    if duration_s is not None and 0 <= duration_s <= 3600:
        body["duration_s"] = round(float(duration_s), 3)
    shown = _display(display or {})
    if shown:
        body["display"] = shown
    grouped = _batch(batch or {})
    if grouped:
        body["batch"] = grouped
    described = _info(info or {})
    if described:
        body["info"] = described
    if parent is not None:
        _text(parent.library_id, LIBRARY_ID)
        _text(parent.sha256, SHA256)
        body["parent"] = {"library_id": parent.library_id, "sha256": parent.sha256}
    elif made_from is not None:
        _text(made_from.library_id, LIBRARY_ID)
        _text(made_from.sha256, SHA256)
        body["input"] = {"library_id": made_from.library_id, "sha256": made_from.sha256}
    elif made_from_missing:
        body["input_missing"] = True
    if stage_group is not None:
        body["stage_group"] = checked_stage_group(stage_group)
    if clip_group is not None:
        body["clip_group"] = checked_clip_group(clip_group)
    return body


_STAGE_PATH = re.compile(r"[a-z0-9_]+(\+[a-z0-9_]+){0,7}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def checked_clip_group(value: Mapping[str, Any]) -> dict[str, Any]:
    """CLIP-REVIEW CR-3: a manifest ``clip_group`` (``$defs.clip_group``), refused rather than trimmed."""

    found = _object(value, {"group", "order", "of"}, {"varies"})
    order, total = found["order"], found["of"]
    if (
        type(order) is not int
        or type(total) is not int
        or not 2 <= total <= 6
        or not 1 <= order <= total
    ):
        raise ProtocolError("invalid_manifest")
    body: dict[str, Any] = {"group": _text(found["group"], _GROUP_ID), "order": order, "of": total}
    if "varies" in found:
        varies = found["varies"]
        if not isinstance(varies, str) or not 1 <= len(varies) <= 40 or _CONTROL.search(varies):
            raise ProtocolError("invalid_manifest")
        body["varies"] = varies
    return body


def checked_stage_group(value: Mapping[str, Any]) -> dict[str, Any]:
    """REVIEW-LANES: a manifest ``stage_group`` (``$defs.stage_group``), refused rather than trimmed."""

    found = _object(value, {"group", "order", "of", "role", "stage_path"})
    order, total = found.get("order"), found.get("of")
    if (
        set(found) != {"group", "order", "of", "role", "stage_path"}
        or type(order) is not int
        or type(total) is not int
        or not 1 <= order <= total
        or not 2 <= total <= 4
        or found["role"] != ("final" if order == total else "earlier")
        or not isinstance(found["stage_path"], str)
        or len(found["stage_path"]) > 80
        or not _STAGE_PATH.fullmatch(found["stage_path"])
    ):
        raise ProtocolError("invalid_manifest")
    return {
        "group": _text(found["group"], _GROUP_ID),
        "order": order,
        "of": total,
        "role": found["role"],
        "stage_path": found["stage_path"],
    }


def _batch(values: Mapping[str, Any]) -> dict[str, Any] | None:
    try:
        batch_id = parse_uuid(str(values.get("batch_id") or "").lower())
    except ProtocolError:
        return None
    name = scrub_text(values.get("name"), 120) if isinstance(values.get("name"), str) else ""
    if not name:
        return None
    body: dict[str, Any] = {"batch_id": batch_id, "name": name}
    cell = values.get("cell")
    if isinstance(cell, Mapping):
        shown = {
            key: scrub_text(cell[key], limit)  # a checkpoint path is reduced to its file name
            for key, limit in (("pack", 120), ("model", 200))
            if isinstance(cell.get(key), str) and cell[key].strip()
        }
        if shown:
            body["cell"] = shown
    return body


#: NAME-INFO: the closed list of ``info`` text fields and their bounds (the schema's ``item_info``).
_INFO_LIMITS = {
    "stage_path": 200,
    "model": 40,
    "model_name": 200,
    "pack": 120,
    "batch": 120,
    "phone_settings": 300,  # PHONE-REWORK-KNOBS: what the phone changed for this rework
}


def _info(values: Mapping[str, Any]) -> dict[str, Any]:
    """What "More info" shows: bounded text with paths reduced to their last part; anything else is left out."""

    shown: dict[str, Any] = {}
    for key, limit in _INFO_LIMITS.items():
        value = values.get(key)
        if isinstance(value, str) and (text := scrub_text(value, limit)):
            shown[key] = text
    for key in ("prompt_number", "variant"):
        number = values.get(key)
        if type(number) is int and 1 <= number <= 9999:
            shown[key] = number
    seed = values.get("seed")
    if isinstance(seed, str) and re.fullmatch(r"[0-9]{1,19}", seed):
        shown["seed"] = seed
    name = values.get("file_name")
    if isinstance(name, str) and DESCRIPTIVE_NAME.fullmatch(name):
        shown["file_name"] = name
    if helpers := _info_helpers(values.get("helpers")):
        shown["helpers"] = helpers
    made = values.get("made_at")
    if isinstance(made, str):
        try:
            shown["made_at"] = utc_text(parse_timestamp(made))
        except ProtocolError:
            pass
    return shown


_HELPER_ID = re.compile(r"[a-z0-9._-]{1,40}")
_MAX_INFO_HELPERS = 4


def _info_helpers(value: Any) -> list[dict[str, Any]]:
    """PHONE-HELPERS: ``info.helpers``; a slot that is not an id with two strengths from 0 to 1 is left out."""

    shown = []
    for slot in value[:_MAX_INFO_HELPERS] if isinstance(value, list) else ():
        if not isinstance(slot, Mapping):
            continue
        helper, high, low = slot.get("id"), slot.get("high"), slot.get("low")
        if (
            isinstance(helper, str)
            and _HELPER_ID.fullmatch(helper)
            and _is_strength(high)
            and _is_strength(low)
        ):
            shown.append({"id": helper, "high": high, "low": low})
    return shown


def _is_strength(value: Any) -> bool:
    return type(value) in (int, float) and 0 <= value <= 1


_DISPLAY_LIMITS = {"model": 200, "prompt_excerpt": 512, "job_id": 64, "workflow": 120}


def _display(values: Mapping[str, Any]) -> dict[str, Any]:
    shown: dict[str, Any] = {}
    for key, limit in _DISPLAY_LIMITS.items():
        value = values.get(key)
        if isinstance(value, str) and value.strip():
            shown[key] = value.strip()[:limit]
    seed = values.get("seed")
    if type(seed) is int and -(2**63) <= seed < 2**63:
        shown["seed"] = seed
    return shown


def acknowledgement(
    record_id: str,
    outcome: str,
    *,
    reason_code: str = "",
    receipt: Mapping[str, Any] | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    if outcome not in OUTCOMES or (reason_code and reason_code not in REASON_CODES):
        raise ProtocolError("invalid_acknowledgement")
    if outcome == "refused" and not reason_code:
        raise ProtocolError("invalid_acknowledgement")
    body: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "type": "acknowledgement",
        "record_id": parse_uuid(record_id),
        "outcome": outcome,
        "acknowledged_at": utc_text(at or utc_now()),
    }
    if reason_code:
        body["reason_code"] = reason_code
    if receipt:
        allowed = {
            "review_evidence_id",
            "choices",  # RG-140 slice 2
            "archived",
            "job_ids",
            "action_summary",
            "detail",
            "update",
            "settings",  # PHONE-REWORK-KNOBS
            "job_ids_truncated",  # PHONE-CONTROL
            "result",
        }
        if not receipt.keys() <= allowed or receipt.get("detail", "") not in DETAILS | {""}:
            raise ProtocolError("invalid_acknowledgement")
        body["receipt"] = dict(receipt)
    return body


# -- RG-140 action summaries (PC -> gateway, inside a receipt) -------------------------------------------------------

#: An absolute Windows or POSIX path, a UNC path, or any run of text with a backslash: shown by its last part only.
_PATHLIKE = re.compile(
    r"(?:(?<![\w])[A-Za-z]:[\\/]|\\\\|(?<![^\s(\"'])/(?=[^\s/]+/))[^\s,;\"'()]*"
    r"|[^\s,;\"'()]*\\[^\s,;\"'()]*"
)


def _last_part(match: re.Match[str]) -> str:
    raw = match.group(0)
    text = raw.rstrip("\\/.")
    period = "." if raw.endswith(".") else ""
    tail = re.split(r"[\\/]", text)[-1] if text else ""
    return (tail.removesuffix(":") or "a folder on the PC") + period


def scrub_text(value: Any, limit: int) -> str:
    """Display text with every path reduced to its last part (RG-100 invariant 3), bounded to ``limit``."""

    text = " ".join(str(value or "").split())
    text = _PATHLIKE.sub(_last_part, text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


_WARNING_CODE = re.compile(r"[a-z0-9_]{1,64}")


@dataclass(frozen=True)
class SummaryWarning:
    code: str
    subject: str
    title: str
    why: str = ""
    fix: str = ""

    def payload(self) -> dict[str, str]:
        code = self.code if _WARNING_CODE.fullmatch(self.code) else "policy_warning"
        body = {
            "code": code,
            "subject": scrub_text(self.subject, 200) or "-",
            "title": scrub_text(self.title, 300) or code,
        }
        for key, limit in (("why", 800), ("fix", 800)):
            text = scrub_text(getattr(self, key), limit)
            if text:
                body[key] = text
        return body


def _change(entry: Mapping[str, str]) -> dict[str, str]:
    shown = {
        "key": entry["key"],
        "label": scrub_text(entry["label"], 60) or entry["key"],
        "from": scrub_text(entry["from"], 200),
        "to": scrub_text(entry["to"], 200),
    }
    if entry.get("note") in CHANGE_NOTES:
        shown["note"] = entry["note"]
    return shown


@dataclass(frozen=True)
class ActionSummary:
    """The one screen the phone shows before Queue (S12). ``revision`` fingerprints what it shows and what runs."""

    action: str
    revision: str
    title: str
    lines: tuple[str, ...]
    job_count: int
    queue_position: str
    warnings: tuple[SummaryWarning, ...]
    expires_at: datetime
    #: PHONE-REWORK-KNOBS: ``{key, label, from, to, note}`` a changed setting (PHONE-CONTROL 5.5).
    changes: tuple[Mapping[str, str], ...] = ()
    #: ``{key: {value, source}}``: what the source picture was made with (PHONE-CONTROL 5.5).
    resolved: Mapping[str, Any] | None = None

    def payload(self) -> dict[str, Any]:
        if (
            self.action not in ACTIONS | CONTROLS
            or not SHA256.fullmatch(self.revision)
            or not 0 <= self.job_count <= MAX_SUMMARY_JOBS
            or self.queue_position not in QUEUE_POSITIONS
        ):
            raise ProtocolError("invalid_summary")
        body = {
            "action": self.action,
            "revision": self.revision,
            "title": scrub_text(self.title, 120) or self.action,
            "lines": [scrub_text(line, 200) for line in self.lines[:MAX_SUMMARY_LINES]],
            "job_count": self.job_count,
            "queue_position": self.queue_position,
            "warnings": [item.payload() for item in self.warnings[:MAX_SUMMARY_WARNINGS]],
            "expires_at": utc_text(self.expires_at),
        }
        if self.changes:
            body["changes"] = [
                _change(entry)
                for entry in self.changes[:MAX_SUMMARY_CHANGES]
                if SETTING_KEY.fullmatch(entry["key"])
            ]
        if self.resolved:
            # A sampler name comes from the picture's metadata, so it is reduced like every text.
            body["settings_resolved"] = {
                key: {**entry, "value": scrub_text(entry["value"], 80) or "-"}
                if isinstance(entry["value"], str)
                else dict(entry)
                for key, entry in list(self.resolved.items())[:MAX_SETTINGS]
                if SETTING_KEY.fullmatch(key)
            }
        return body


@dataclass(frozen=True)
class ActionChoices:
    """What the phone may pick for a ``CHOICE_ACTIONS`` action (RG-140 slice 2): ``(id, label, current)`` items.

    Labels are PC-written (a checkpoint's file name, an aspect ratio's name) and reduced like every summary text; ids
    are the PC's own (``CHOICE_ID``). At most ``MAX_CHOICES`` are listed.
    """

    action: str
    items: tuple[tuple[str, str, bool], ...]
    selected: str = ""

    def payload(self) -> dict[str, Any]:
        if self.action not in CHOICE_ACTIONS or not self.items:
            raise ProtocolError("invalid_choices")
        listed = []
        for choice_id, label, current in self.items[:MAX_CHOICES]:
            if not CHOICE_ID.fullmatch(choice_id):
                raise ProtocolError("invalid_choices")
            entry: dict[str, Any] = {"id": choice_id, "label": scrub_text(label, 120) or choice_id}
            if current:
                entry["current"] = True
            listed.append(entry)
        body: dict[str, Any] = {"action": self.action, "items": listed}
        if self.selected and CHOICE_ID.fullmatch(self.selected):
            body["selected"] = self.selected
        return body


def item_withdrawal(library_ids: Sequence[str]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "item_withdrawal",
        "library_ids": [_text(library_id, LIBRARY_ID) for library_id in library_ids],
    }


def item_sources(
    items: Sequence[tuple[str, str]],
    stage_groups: Mapping[str, Mapping[str, Any]] | None = None,
    clip_groups: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """``(library_id, source)`` of items published before manifests carried a source. ``stage_groups`` (REVIEW-LANES,
    by library id) labels items published before manifests carried a stage group. ``clip_groups`` (CLIP-REVIEW CR-3,
    by library id) puts a clip published earlier into the group a later clip joined."""

    groups = stage_groups or {}
    clipped = clip_groups or {}
    entries: list[dict[str, Any]] = []
    for library_id, source in items:
        entry: dict[str, Any] = {
            "library_id": _text(library_id, LIBRARY_ID),
            "source": _source(source),
        }
        if library_id in groups:
            entry["stage_group"] = checked_stage_group(groups[library_id])
        if library_id in clipped:
            entry["clip_group"] = checked_clip_group(clipped[library_id])
        entries.append(entry)
    return {"schema_version": SCHEMA_VERSION, "type": "item_sources", "items": entries}


def _source(value: str) -> str:
    if value not in ITEM_SOURCES:
        raise ProtocolError("invalid_source")
    return value


def device_revocation(device_id: str, *, at: datetime | None = None) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "device_revocation",
        "device_id": _text(device_id, DEVICE_ID),
        "revoked_at": utc_text(at or utc_now()),
    }


# -- pairing ----------------------------------------------------------------------------------------------------------


def new_pairing_code() -> str:
    return "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(PAIRING_CODE_LENGTH))


def canonical_code(code: str) -> str:
    value = code.replace("-", "").replace(" ", "").upper()
    if len(value) != PAIRING_CODE_LENGTH or any(char not in PAIRING_ALPHABET for char in value):
        raise ProtocolError("invalid_code")
    return value


def display_code(code: str) -> str:
    value = canonical_code(code)
    return "-".join(value[start : start + 3] for start in range(0, len(value), 3))


def code_hash(salt: str, code: str) -> str:
    """``sha256(code_salt || code)``: the 32-hex salt text followed by the canonical code, as ASCII."""

    _text(salt, CODE_SALT)
    return hashlib.sha256((salt + canonical_code(code)).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class PairingOffer:
    offer_id: str
    code: str
    salt: str
    scopes: tuple[str, ...]
    label: str
    expires_at: datetime

    def payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "type": "pairing_offer",
            "offer_id": self.offer_id,
            "code_salt": self.salt,
            "code_sha256": code_hash(self.salt, self.code),
            "scopes": list(self.scopes),
            "expires_at": utc_text(self.expires_at),
            "max_attempts": PAIRING_MAX_ATTEMPTS,
        }
        if self.label:
            body["device_label"] = self.label[:64]
        return body


def new_pairing_offer(
    *, label: str = "", scopes: Sequence[str] = ("review",), now: datetime | None = None
) -> PairingOffer:
    if not scopes or not set(scopes) <= SCOPES or len(set(scopes)) != len(scopes):
        raise ProtocolError("invalid_scope")
    moment = now or utc_now()
    return PairingOffer(
        offer_id=str(uuid.uuid4()),
        code=new_pairing_code(),
        salt=secrets.token_hex(16),
        scopes=tuple(scopes),
        label=_bounded_text(label.strip(), 64) if label else "",
        expires_at=datetime.fromtimestamp(moment.timestamp() + PAIRING_TTL_SECONDS, UTC),
    )


# -- LAUNCH-UPDATE-2: the PC's status and update receipts (PC -> gateway) ---------------------------------------------


def update_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """A live update receipt (``last_result.json``) reduced to commit ids and closed codes for the phone.

    Git and launcher text (``detail``), paths and anything unknown are dropped; a reason outside the closed list is
    refused rather than passed on.
    """

    status = receipt.get("status")
    if status not in UPDATE_STATUSES:
        raise ProtocolError("invalid_receipt")
    body: dict[str, Any] = {"status": status}
    reason = receipt.get("reason") or ""
    if status == "already_current":
        reason = reason or "already_current"
    if reason:
        body["reason_code"] = _choice(reason, UPDATE_REASONS)
    elif status == "refused":
        raise ProtocolError("invalid_receipt")
    if receipt.get("source") in UPDATE_SOURCES:
        body["source"] = receipt["source"]
    for name in ("old_sha", "new_sha", "target_sha"):
        value = receipt.get(name)
        if isinstance(value, str) and GIT_SHA.fullmatch(value):
            body[name] = value
    health = str(receipt.get("health") or "")
    health = "exited" if health.startswith("exited") else health
    if health in UPDATE_HEALTH:
        body["health"] = health
    finished = receipt.get("finished_at")
    if isinstance(finished, str):
        try:
            body["finished_at"] = utc_text(parse_timestamp(finished))
        except ProtocolError:
            pass
    return body


def _count(value: Any) -> int:
    if type(value) is not int or not 0 <= value <= MAX_STATUS_COUNT:
        raise ProtocolError("invalid_status")
    return value


def pc_status(
    *,
    head_sha: str = "",
    origin_main_sha: str = "",
    commits_behind: int | None = None,
    fetched_at: datetime | None = None,
    queue_state: str,
    queued: int,
    remote_update_enabled: bool,
    update_state: str = "idle",
    update_phase: str = "",
    update_record_id: str = "",
    last_result: Mapping[str, Any] | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """The PC's checkout and queue state (D3): commit ids and counts only."""

    if (
        queue_state not in QUEUE_STATES
        or update_state not in UPDATE_STATES
        or (update_phase and update_phase not in UPDATE_PHASES)
        or type(remote_update_enabled) is not bool
    ):
        raise ProtocolError("invalid_status")
    checkout: dict[str, Any] = {}
    if head_sha:
        checkout["head_sha"] = _text(head_sha, GIT_SHA)
    if origin_main_sha:
        checkout["origin_main_sha"] = _text(origin_main_sha, GIT_SHA)
    if commits_behind is not None:
        checkout["commits_behind"] = _count(commits_behind)
    if fetched_at is not None:
        checkout["fetched_at"] = utc_text(fetched_at)
    update: dict[str, Any] = {"state": update_state}
    if update_phase:
        update["phase"] = update_phase
    if update_record_id:
        update["record_id"] = parse_uuid(update_record_id)
    body: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "type": "pc_status",
        "published_at": utc_text(at or utc_now()),
        "checkout": checkout,
        "queue": {"state": queue_state, "queued": _count(queued)},
        "remote_update_enabled": remote_update_enabled,
        "update": update,
    }
    if last_result:
        try:
            body["last_result"] = update_receipt(last_result)
        except ProtocolError:
            pass  # an unreadable receipt is not shown rather than blocking the status
    return body
