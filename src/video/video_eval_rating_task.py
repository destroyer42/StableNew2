"""Registered rating sets and their result contracts (RG-170).

An eval or harness registers one sitting as a JSON file (``stablenew.rating-set.v1``) in the rating folder, or by
calling ``register_rating_task``. The file names the clips on this PC, what to ask, and where answers go. The phone
review gateway publisher (``src/app/review_gateway_ratings.py``) sends only the ids, text and media; the paths, the
case ids and the key that maps clips to arms stay here, and the key is read only when a submitted answer is applied.

``apply_answers`` writes the eval's own contract and nothing else, all or nothing: a filled cell that disagrees, or a
key file that cannot say which arm every clip was, refuses the whole submission before anything is written. The key
is also checked at registration. Writing the same answers again changes nothing. This module has no Tk, network or GPU use.

Adapters that write into another authority live in their own modules and are named here: ``review_scores``
(REVIEW-LANES, ``src/review/review_scores.py``) writes a Rate-lane sitting as review ratings, and ``learning_rating``
(PHONE-CONTROL P6, ``src/learning/learning_rating.py``) a phone Learning test's scores as Learning ratings. They are
imported when used, because they build on the types below.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_bytes
from src.video.movement_setup import FORM as SETUP_FORM
from src.video.movement_setup import SetupError, check_answer
from src.video.video_eval_ratings_store import (
    ARTIFACT_COLUMN,
    REBIND_TOKEN,
    RatingsFileError,
    load_ratings,
    output_header,
    write_ratings,
)

SCHEMA = "stablenew.rating-set.v1"
KINDS = ("pairs", "scores", "ranking", "choice")
NOTES = "notes"
_TASK_ID = re.compile(r"[a-z0-9][a-z0-9-]{2,63}")
_KEY = re.compile(r"[A-Za-z0-9_-]{1,40}")
#: A drive or UNC path in outgoing text would carry a PC path to the gateway (RG-100 invariant 3).
_PC_PATH = re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\[A-Za-z0-9]")
_SPEC_LIMIT = 512 * 1024
_FILE_LIMIT = 5 * 1024 * 1024
_MAX_ITEMS = 60
_MAX_CLIPS = 6
#: RG-RANK: a ranking item holds up to a screen of pictures; every other kind keeps ``_MAX_CLIPS``.
_MAX_RANK_CLIPS = 12
_MAX_CHECKLIST = 6
#: LEARN-PHONE-PROBE: the one larger form, a ``choice`` sitting reviewing a compatibility probe: ``(clips, options)``.
PROBE_FORM = "probe"
_PROBE_LIMITS = (16, 9)
_MAX_OPTIONS = 8
_MAX_CRITERIA = 16
_SPEC_FIELDS = frozenset(
    {
        "schema",
        "task_id",
        "title",
        "kind",
        "instructions",
        "created_at",
        "root",
        "criteria",
        "items",
        "result",
        "follow_up",
        "follow_up_of",
        "form",
        "partial",
    }
)
_ADAPTERS = {
    "pairwise_csv": ({"pairs"}, ("sheet", "key")),
    "ratings_csv": ({"scores"}, ("ratings", "key")),
    "ranking_csv": ({"ranking"}, ("sheet",)),
    "answer_file": (set(KINDS), ("path",)),
    # REVIEW-LANES: the Learning records file and the sitting's item index (``src/review/review_scores.py``).
    "review_scores": ({"scores"}, ("records", "index")),
    # PHONE-CONTROL P6: the Learning records file and the sitting's item index (``src/learning/learning_rating.py``).
    "learning_rating": ({"scores"}, ("records", "index")),
    # ADETAILER-STUDY ADS-2: fix-strength verdicts and the severity classification (``src/learning/fix_strength_rating.py``).
    "fix_strength": ({"scores"}, ("records", "index")),
    # LEARN-PHONE-PROBE: the sitting's index; the verdict store is the application's (``src/learning/probe_rating.py``).
    "probe_verdict": ({"choice"}, ("index",)),
}
REVIEW_SCORES = "review_scores"
LEARNING_RATING = "learning_rating"
FIX_STRENGTH = "fix_strength"
PROBE_VERDICT = "probe_verdict"
_CRITERION_TYPES = {
    "pairs": {"choice"},
    "scores": {"score", "enum"},
    "ranking": {"rank"},
    "choice": {"enum"},
}
#: RG-RANK clip-scope criteria of a ``ranking`` sitting: id -> the values it may offer. ``reject`` takes a picture out of
#: the order (``blocked`` is the refusal card), ``anatomy`` flags it whatever its place, ``adherence`` is its mark against
#: the item's checklist. Absent means kept, no flag, no mark.
CLIP_CRITERIA = {
    "reject": ("bad", "blocked"),
    "anatomy": ("yes",),
    "adherence": ("met", "partly", "missed"),
}
#: The ``ranking.csv`` columns of a sitting that has clip-scope criteria; the item's order is ``rank_order``.
_CLIP_COLUMNS = {
    "rank": "rank_order",
    "reject": "rank_reject",
    "anatomy": "anatomy_flag",
    "adherence": "adherence",
}


class RatingSpecError(ValueError):
    """A registration that cannot be used; nothing was written."""


class RatingConflict(ValueError):
    """Answers that cannot be written. ``reason`` is the code the phone shows; nothing was written."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason


@dataclass(frozen=True)
class RatingSpec:
    data: Mapping[str, Any]
    root: Path

    @property
    def task_id(self) -> str:
        return str(self.data["task_id"])

    @property
    def kind(self) -> str:
        return str(self.data["kind"])

    @property
    def criteria(self) -> list[dict[str, Any]]:
        return list(self.data["criteria"])

    @property
    def items(self) -> list[dict[str, Any]]:
        return list(self.data["items"])

    @property
    def adapter(self) -> str:
        return str(self.data["result"]["adapter"])

    def path(self, value: str) -> Path:
        """A spec path: relative to ``root`` unless absolute."""

        return self.root / value

    def result_path(self, name: str) -> Path:
        return self.path(str(self.data["result"][name]))

    @property
    def partial(self) -> bool:
        """LEARNING-DAILY-TEN: what is answered counts; the other items may be left out."""

        return self.data.get("partial") is True

    @property
    def clip_scoped(self) -> bool:
        """A ranking whose pictures are also answered one by one (reject, anatomy, adherence): RG-RANK."""

        return self.kind == "ranking" and any(c.get("scope") == "clip" for c in self.criteria)

    def units(self) -> list[tuple[str, str]]:
        """What is answered: each clip of a score sheet, otherwise each item; a clip-scoped ranking also each clip."""

        if self.kind == "scores":
            return [(i["item_id"], c["clip_id"]) for i in self.items for c in i["clips"]]
        found = [(i["item_id"], "") for i in self.items]
        if self.clip_scoped:
            found += [(i["item_id"], c["clip_id"]) for i in self.items for c in i["clips"]]
        return found

    def required(self) -> list[str]:
        return [c["criterion_id"] for c in self.criteria if c["required"]]


# --- validation -----------------------------------------------------------------------------------------------------


def _need(condition: Any, message: str) -> None:
    if not condition:
        raise RatingSpecError(message)


def _text(value: Any, limit: int, name: str, *, required: bool = True) -> None:
    _need(
        isinstance(value, str) and len(value) <= limit,
        f"{name} must be text up to {limit} characters",
    )
    _need(value or not required, f"{name} is empty")
    _need(not _PC_PATH.search(value), f"{name} contains a PC path, which would leave this machine")


def _key(value: Any, name: str) -> None:
    _need(isinstance(value, str) and _KEY.fullmatch(value), f"{name} {value!r} is not a short id")


def _options(options: Any, least: int = 2, most: int = _MAX_OPTIONS) -> None:
    _need(
        isinstance(options, list) and least <= len(options) <= most,
        f"a choice needs {least} to {most} options",
    )
    for option in options:
        _need(
            isinstance(option, dict) and not option.keys() - {"value", "label", "recommended"},
            "an option has value, label and recommended only",
        )
        _key(option.get("value"), "option value")
        _text(option.get("label"), 120, "option label")
    _need(len({o["value"] for o in options}) == len(options), "option values repeat")


def _clip_criterion(criterion: Mapping[str, Any], kind: str) -> None:
    """A per-picture criterion (RG-RANK): a ranking's reject, anatomy or adherence, an optional enum with fixed values."""

    name = criterion["criterion_id"]
    _need(kind == "ranking", "only a ranking has per-picture criteria")
    _need(name in CLIP_CRITERIA, f"per-picture criteria are {', '.join(CLIP_CRITERIA)}")
    _need(criterion.get("type") == "enum", "a per-picture criterion is an enum")
    _need(criterion["required"] is False, "a per-picture criterion is not required")
    values = [o.get("value") for o in criterion.get("options") or [] if isinstance(o, dict)]
    _need(
        values and set(values) <= set(CLIP_CRITERIA[name]),
        f"{name} offers {', '.join(CLIP_CRITERIA[name])} only",
    )


def _checklist(item: Mapping[str, Any]) -> list[str]:
    value = item.get("checklist", [])
    _need(isinstance(value, list) and len(value) <= _MAX_CHECKLIST, "a checklist has up to 6 lines")
    for line in value:
        _text(line, 120, "a checklist line")
    return list(value)


def validate_spec(data: Any) -> RatingSpec:
    """Check a registration. Raises ``RatingSpecError``; reads no file."""

    _need(isinstance(data, dict), "a rating set is a JSON object")
    _need(data.get("schema") == SCHEMA, f"schema must be {SCHEMA}")
    _need(not data.keys() - _SPEC_FIELDS, f"unknown field(s): {sorted(data.keys() - _SPEC_FIELDS)}")
    task_id, kind = data.get("task_id"), data.get("kind")
    _need(
        isinstance(task_id, str) and _TASK_ID.fullmatch(task_id), "task_id: 3-64 of a-z, 0-9 and -"
    )
    _need(kind in KINDS, f"kind must be one of {', '.join(KINDS)}")
    form = data.get("form")
    _need(
        "form" not in data or (form in (PROBE_FORM, SETUP_FORM) and kind == "choice"),
        "form is 'probe' or 'setup', for a choice sitting only",
    )
    most_clips, most_options = (
        _PROBE_LIMITS
        if form == PROBE_FORM
        else (_MAX_RANK_CLIPS if kind == "ranking" else _MAX_CLIPS, _MAX_OPTIONS)
    )
    _text(data.get("title"), 120, "title")
    _text(data.get("instructions", ""), 2000, "instructions", required=False)
    try:
        datetime.fromisoformat(str(data.get("created_at")).replace("Z", "+00:00"))
    except ValueError:
        raise RatingSpecError("created_at must be an ISO timestamp") from None
    root = data.get("root")
    _need(isinstance(root, str) and Path(root).is_absolute(), "root must be an absolute folder")

    criteria = data.get("criteria")
    _need(isinstance(criteria, list) and 1 <= len(criteria) <= _MAX_CRITERIA, "1 to 16 criteria")
    for criterion in criteria:
        _need(
            isinstance(criterion, dict)
            and not criterion.keys()
            - {"criterion_id", "label", "type", "required", "options", "scope"},
            "a criterion has criterion_id, label, type, required, options and scope only",
        )
        _key(criterion.get("criterion_id"), "criterion_id")
        _text(criterion.get("label"), 160, "criterion label")
        _need(isinstance(criterion.get("required"), bool), "required must be true or false")
        _need(criterion.get("scope", "item") in ("item", "clip"), "scope is item or clip")
        clip_scope = criterion.get("scope") == "clip"
        if clip_scope:
            _clip_criterion(criterion, kind)
        else:
            types = {SETUP_FORM} if form == SETUP_FORM else _CRITERION_TYPES[kind]
            _need(criterion.get("type") in types, f"{kind} criteria are of type {sorted(types)}")
        if criterion["type"] == "enum":
            _options(criterion.get("options"), 1 if clip_scope else 2, most_options)
        else:
            _need("options" not in criterion, "only an enum criterion has options")
    ids = [c["criterion_id"] for c in criteria]
    _need(len(set(ids)) == len(ids) and NOTES not in ids, "criterion ids repeat or use 'notes'")
    _need(any(c["required"] for c in criteria), "at least one criterion must be required")
    clip_scoped = any(c.get("scope") == "clip" for c in criteria)
    if clip_scoped:
        item_level = [c for c in criteria if c.get("scope") != "clip"]
        _need(
            len(item_level) == 1
            and item_level[0]["criterion_id"] == "rank"
            and item_level[0]["required"],
            "a ranking with per-picture criteria has one required item criterion, 'rank'",
        )

    items = data.get("items")
    _need(isinstance(items, list) and 1 <= len(items) <= _MAX_ITEMS, "1 to 60 items")
    for item in items:
        _need(
            isinstance(item, dict)
            and not item.keys()
            - {"item_id", "title", "context", "reference", "clips", "checklist"},
            "an item has item_id, title, context, reference, clips and checklist only",
        )
        _key(item.get("item_id"), "item_id")
        if "title" in item:
            _text(item["title"], 120, "item title")
        _text(item.get("context", ""), 2000, "context", required=False)
        _need(isinstance(item.get("reference", ""), str), "reference must be a path")
        if "checklist" in item:
            _need(kind == "ranking", "only a ranking item has a checklist")
            _need(
                _checklist(item) and any(c["criterion_id"] == "adherence" for c in criteria),
                "a checklist needs an adherence criterion and at least one line",
            )
        clips = item.get("clips", [])
        _need(
            isinstance(clips, list) and len(clips) <= most_clips,
            f"up to {most_clips} clips per item",
        )
        for clip in clips:
            _need(
                isinstance(clip, dict) and not clip.keys() - {"clip_id", "label", "path", "key"},
                "a clip has clip_id, label, path and key only",
            )
            _key(clip.get("clip_id"), "clip_id")
            _text(clip.get("label"), 40, "clip label")
            _need(isinstance(clip.get("path"), str) and clip["path"], "a clip needs a path")
        clip_ids = [clip["clip_id"] for clip in clips]
        _need(len(set(clip_ids)) == len(clip_ids) and "tie" not in clip_ids, "clip ids repeat")
        _need("none" not in clip_ids or not clip_scoped, "clip id 'none' is the empty order")
        wanted = {"pairs": len(clips) == 2, "scores": len(clips) >= 1, "ranking": len(clips) >= 2}
        _need(wanted.get(kind, True), f"wrong number of clips for {kind}")
    item_ids = [item["item_id"] for item in items]
    _need(len(set(item_ids)) == len(item_ids), "item ids repeat")

    result = data.get("result")
    _need(isinstance(result, dict) and result.get("adapter") in _ADAPTERS, "unknown result adapter")
    kinds, paths = _ADAPTERS[result["adapter"]]
    _need(kind in kinds, f"{result['adapter']} does not take {kind} answers")
    for name in paths:
        _need(isinstance(result.get(name), str) and result[name], f"result needs {name}")
    _need(not result.keys() - {"adapter", *paths, "key"}, "unknown result field")
    _need(
        form != SETUP_FORM
        or (
            result["adapter"] == "answer_file"
            and len(criteria) == 1
            and all(item.get("reference") and not item.get("clips") for item in items)
        ),
        "a setup sitting has one criterion, one picture an item and writes an answer file",
    )
    _need(
        result["adapter"] == "ranking_csv" or not clip_scoped,
        "per-picture criteria are written by ranking_csv",
    )
    if result["adapter"] == "ratings_csv":
        _need(
            all(clip.get("key") for item in items for clip in item["clips"]),
            "ratings_csv clips name their entry in the key file",
        )

    _need(
        "partial" not in data or (data["partial"] is True and result["adapter"] == REVIEW_SCORES),
        "partial is true, for a review_scores sitting only",
    )

    follow = data.get("follow_up")
    if follow is not None:
        fields = {"task_id", "title", "instructions", "context", "options", "result"}
        _need(isinstance(follow, dict) and not follow.keys() - fields, "unknown follow_up field")
        _need(
            isinstance(follow.get("task_id"), str)
            and _TASK_ID.fullmatch(follow["task_id"])
            and follow["task_id"] != task_id,
            "follow_up needs its own task_id",
        )
        _text(follow.get("title"), 120, "follow_up title")
        _text(follow.get("context", ""), 1000, "follow_up context", required=False)
        _text(follow.get("instructions", ""), 2000, "follow_up instructions", required=False)
        _options(follow.get("options"))
        _need(
            isinstance(follow.get("result"), dict)
            and follow["result"].get("adapter") == "answer_file"
            and isinstance(follow["result"].get("path"), str),
            "a follow_up is answered into an answer_file",
        )
    return RatingSpec(data, Path(root))


def check_files(spec: RatingSpec) -> None:
    if spec.adapter == REVIEW_SCORES:
        from src.review import review_scores

        review_scores.check_registration(spec)
    if spec.adapter == LEARNING_RATING:
        from src.learning import learning_rating

        learning_rating.check_registration(spec)
    if spec.adapter == FIX_STRENGTH:
        from src.learning import fix_strength_rating

        fix_strength_rating.check_registration(spec)
    if spec.adapter == PROBE_VERDICT:
        from src.learning import probe_rating

        probe_rating.check_registration(spec)
    for item in spec.items:
        for value in [item.get("reference"), *(c["path"] for c in item.get("clips", []))]:
            _need(not value or spec.path(value).is_file(), f"missing file: {value}")
    for name in ("sheet", "ratings", "key"):
        value = spec.data["result"].get(name)
        if value and not (spec.adapter == "ranking_csv" and name == "sheet"):
            _need(spec.path(value).is_file(), f"missing file: {value}")
    try:
        check_key(spec)
    except RatingConflict as error:
        raise RatingSpecError(str(error)) from None


def register_rating_task(
    data: Mapping[str, Any],
    folder: str | Path,
    *,
    prepared: bool = False,
    order: int | None = None,
) -> Path:
    """Register one sitting: validate it, check its files and write ``<folder>/<task_id>.json``.

    Registering the same content again is a no-op; different content under a used id is refused.  The time it was made
    (``created_at``, stamped on every call) is not content.

    ``prepared`` holds the set back until a place is free (``rating_prepared.py``); registering it again without that
    opens it now, and with it checks its files anew.
    """

    from src.video import rating_prepared

    spec = validate_spec(dict(data))
    check_files(spec)
    target = Path(folder) / f"{spec.task_id}.json"
    encoded = (json.dumps(dict(data), indent=1) + "\n").encode("utf-8")
    _need(len(encoded) <= _SPEC_LIMIT, "the rating set is too large")
    if target.exists():
        _need(
            {**json.loads(target.read_bytes()), "created_at": data.get("created_at")} == dict(data),
            f"{target.name} is already registered with other content; use a new task_id",
        )
        _need(
            not prepared or rating_prepared.is_prepared(folder, spec.task_id),
            f"{target.name} is already registered and open",
        )
    if prepared:
        # The marker first: without it the set would open the moment its file is there.
        rating_prepared.mark(spec, folder, order)
    else:
        rating_prepared.unmark(folder, spec.task_id)
    if target.exists():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(target, encoded)
    return target


def load_rating_specs(folder: str | Path) -> list[tuple[Path, RatingSpec | None, str]]:
    """Every ``*.json`` in the folder as ``(path, spec, error)``, oldest name first."""

    found: list[tuple[Path, RatingSpec | None, str]] = []
    for path in sorted(Path(folder).glob("*.json")):
        try:
            spec = validate_spec(json.loads(_read(path, _SPEC_LIMIT)))
            _need(path.stem == spec.task_id, "the file name must be the task_id")
        except (OSError, ValueError, RecursionError) as error:
            found.append((path, None, type(error).__name__))
        else:
            found.append((path, spec, ""))
    return found


def follow_up_spec(spec: RatingSpec, reveal: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """The pick-one task to register after ``spec`` was revealed, with the first reveal table as its context."""

    follow = spec.data.get("follow_up")
    if follow is None:
        return None
    lines = [follow.get("context", "")]
    if reveal:
        table = reveal[0]
        lines += ["", table["title"], " | ".join(table["columns"])]
        lines += [" | ".join(row) for row in table["rows"]]
    return {
        "schema": SCHEMA,
        "task_id": follow["task_id"],
        "title": follow["title"],
        "kind": "choice",
        "instructions": follow.get("instructions", ""),
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "root": str(spec.root),
        "criteria": [
            {
                "criterion_id": "pick",
                "label": "Pick one",
                "type": "enum",
                "required": True,
                "options": follow["options"],
            }
        ],
        "items": [{"item_id": "q1", "context": "\n".join(lines).strip()[:2000]}],
        "result": dict(follow["result"]),
        "follow_up_of": spec.task_id,
    }


# --- reading --------------------------------------------------------------------------------------------------------


def _read(path: Path, limit: int = _FILE_LIMIT) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise OSError(f"{path.name} is too large")
    return data


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_sheet(path: Path) -> tuple[bytes, list[str], list[dict[str, str]]]:
    raw = _read(path)
    reader = csv.DictReader(
        io.StringIO(raw.decode("utf-8-sig"), newline=""), restval="", strict=True
    )
    header = list(reader.fieldnames or ())
    rows = list(reader)
    if not header or any(None in row for row in rows):
        raise RatingConflict("write_failed", f"{path.name} is not a readable sheet")
    return raw, header, rows


def _bad_key(spec: RatingSpec, problem: str) -> RatingConflict:
    """What is wrong with the key file, naming the file only (the text may be logged)."""

    return RatingConflict("write_failed", f"{spec.result_path('key').name}: {problem}")


def _read_key(spec: RatingSpec, section: str) -> dict[str, Any]:
    """The key file's ``section`` object."""

    value = json.loads(_read(spec.result_path("key")))
    if not isinstance(value, dict):
        raise _bad_key(spec, "not a JSON object")
    entries = value.get(section)
    if not isinstance(entries, dict):
        raise _bad_key(spec, f'no "{section}" object')
    return entries


def check_key(spec: RatingSpec) -> None:
    """The key must give an arm for every clip of every item, or the sitting could not be revealed.

    Raises ``RatingConflict`` saying what is wrong. A set without a key (a question) has nothing to check.
    """

    if spec.adapter == "answer_file" or not spec.data["result"].get("key"):
        return
    try:
        _arm_map(spec)
    except RatingConflict:
        raise
    except (OSError, ValueError, KeyError, RecursionError, csv.Error) as error:
        # Type only: a message may carry a path.
        raise _bad_key(spec, f"cannot be read ({type(error).__name__})") from error


def check_clip_identity(spec: RatingSpec) -> None:
    """For ``ratings_csv``: every blind clip must still be the artifact its key entry names; for ``review_scores``
    and ``learning_rating``, every item the bytes it was registered for."""

    if spec.adapter == REVIEW_SCORES:
        from src.review import review_scores

        review_scores.check_identity(spec)
        return
    if spec.adapter == LEARNING_RATING:
        from src.learning import learning_rating

        learning_rating.check_identity(spec)
        return
    if spec.adapter == FIX_STRENGTH:
        from src.learning import fix_strength_rating

        fix_strength_rating.check_identity(spec)
        return
    if spec.adapter == PROBE_VERDICT:
        from src.learning import probe_rating

        probe_rating.check_identity(spec)
        return
    if spec.adapter != "ratings_csv":
        return
    try:
        entries = _read_key(spec, "clips")
        for item in spec.items:
            for clip in item["clips"]:
                if file_digest(spec.path(clip["path"])) != entries[clip["key"]]["artifact_sha256"]:
                    raise RatingConflict("clip_changed")
    except (OSError, KeyError, TypeError, ValueError) as error:
        if isinstance(error, RatingConflict):
            raise
        raise RatingConflict(
            "clip_changed", "the clips cannot be checked against the key"
        ) from error


def _score_rows(spec: RatingSpec) -> dict[tuple[str, str], tuple[tuple[str, str, str], str]]:
    """``(item, clip) -> (ratings.csv row key, artifact sha)`` from the key file."""

    entries = _read_key(spec, "clips")
    fields = ("case_id", "arm_id", "job_id", "artifact_sha256")
    mapping = {}
    for item in spec.items:
        for clip in item["clips"]:
            entry = entries.get(clip["key"])
            if not isinstance(entry, dict):
                raise _bad_key(spec, f"no entry {clip['key']}")
            for name in fields:
                if not isinstance(entry.get(name), str) or not entry[name]:
                    raise _bad_key(spec, f"entry {clip['key']} has no {name}")
            row = (entry["case_id"], entry["arm_id"], entry["job_id"])
            mapping[(item["item_id"], clip["clip_id"])] = (row, entry["artifact_sha256"])
    return mapping


def is_rated(spec: RatingSpec) -> bool:
    """Every required answer is already in the eval's file (rated at the desk, or applied before)."""

    required = spec.required()
    if spec.adapter == REVIEW_SCORES:
        from src.review import review_scores

        return review_scores.is_rated(spec)
    if spec.adapter == LEARNING_RATING:
        from src.learning import learning_rating

        return learning_rating.is_rated(spec)
    if spec.adapter == FIX_STRENGTH:
        from src.learning import fix_strength_rating

        return fix_strength_rating.is_rated(spec)
    if spec.adapter == PROBE_VERDICT:
        from src.learning import probe_rating

        return probe_rating.is_rated(spec)
    try:
        if spec.adapter == "answer_file":
            return spec.result_path("path").is_file()
        if spec.adapter == "ratings_csv":
            rows = load_ratings(spec.result_path("ratings")).keyed()
            return all(
                all(rows.get(row, {}).get(name, "").strip() for name in required)
                for row, _sha in _score_rows(spec).values()
            )
        id_column, columns = _sheet_names(spec)
        _raw, _header, rows_ = _read_sheet(spec.result_path("sheet"))
        by_item = {row.get(id_column, ""): row for row in rows_}
        return all(
            all(by_item.get(item["item_id"], {}).get(columns[c], "").strip() for c in required)
            for item in spec.items
        )
    except (OSError, KeyError, TypeError, ValueError, csv.Error):
        return False


# --- applying -------------------------------------------------------------------------------------------------------


def _kept_order(value: str, kept: list[str]) -> bool:
    """RG-RANK: the item's order is exactly the pictures that were not rejected, best first, with no ties.

    Nothing kept is ``none``; one picture kept is its own id; otherwise every kept id once, joined by ``>``.
    """

    if not kept:
        return value == "none"
    return sorted(value.split(">")) == sorted(kept) and "=" not in value


def _valid_value(
    criterion: Mapping[str, Any],
    value: Any,
    clips: list[str],
    rejected: frozenset[str] | None = None,
) -> bool:
    """``rejected`` is given for the order of a clip-scoped ranking, whose pictures it leaves out."""

    kind = criterion["type"]
    if kind == SETUP_FORM:  # MOVE-B2: the one answer that is not a string
        try:
            check_answer(value)
        except SetupError:
            return False
        return True
    if not isinstance(value, str):
        return False
    if kind == "score":
        return value in {"1", "2", "3", "4", "5"}
    if kind == "enum":
        return value in {option["value"] for option in criterion["options"]}
    if kind == "choice":
        return value == "tie" or value in clips
    if rejected is not None:
        return _kept_order(value, [c for c in clips if c not in rejected])
    return value == "tie" or sorted(re.split(r"[>=]", value)) == sorted(clips)


def _rejected(spec: RatingSpec, answers: list[Any]) -> dict[str, frozenset[str]]:
    """``item_id -> the pictures the answers reject``, read before any answer is judged (the order depends on them)."""

    options = {
        o["value"]
        for c in spec.criteria
        if c["criterion_id"] == "reject"
        for o in c.get("options", [])
    }
    found: dict[str, set[str]] = {item["item_id"]: set() for item in spec.items}
    for answer in answers:
        values = answer.get("values") if isinstance(answer, dict) else None
        item_id, clip_id = (
            (answer.get("item_id"), answer.get("clip_id")) if values else (None, None)
        )
        if item_id in found and clip_id and isinstance(values, dict):
            reason = values.get("reject")
            if isinstance(reason, str) and reason in options:
                found[item_id].add(clip_id)
    return {item_id: frozenset(clips) for item_id, clips in found.items()}


def _clip_scoped_gaps(spec: RatingSpec, found: Mapping[tuple[str, str], Mapping[str, Any]]) -> bool:
    """True when a clip-scoped ranking's answers are not whole: an item without its order, a kept picture of a checklist
    item without its adherence mark, or a rejected picture that still carries one."""

    adherence = any(c["criterion_id"] == "adherence" for c in spec.criteria)
    for item in spec.items:
        item_id = item["item_id"]
        if "rank" not in found.get((item_id, ""), {}).get("values", {}):
            return True
        for clip in item["clips"]:
            values = found.get((item_id, clip["clip_id"]), {}).get("values", {})
            marked = "adherence" in values
            if "reject" in values:
                if marked:
                    return True
            elif adherence and item.get("checklist") and not marked:
                return True
    return False


def _checked(spec: RatingSpec, answers: Any) -> dict[tuple[str, str], dict[str, Any]]:
    """Answers are untrusted: only this task's units, criteria and values, and every required one."""

    units = spec.units()
    criteria = {c["criterion_id"]: c for c in spec.criteria}
    clips = {i["item_id"]: [c["clip_id"] for c in i.get("clips", [])] for i in spec.items}
    found: dict[tuple[str, str], dict[str, Any]] = {}
    invalid = RatingConflict("invalid_record")
    if not isinstance(answers, list):
        raise invalid
    scoped = spec.clip_scoped
    rejected = _rejected(spec, answers) if scoped else {}
    for answer in answers:
        if not isinstance(answer, dict):
            raise invalid
        unit = (answer.get("item_id"), answer.get("clip_id"))
        values, notes = answer.get("values"), answer.get("notes", "")
        if unit not in units or unit in found or not isinstance(values, dict):
            raise invalid
        if not isinstance(notes, str) or len(notes) > 1000:
            raise invalid
        for name, value in values.items():
            criterion = criteria.get(name)
            # A clip-scoped ranking asks its per-picture criteria of a picture and its order of the item.
            if criterion is None or (
                scoped and (criterion.get("scope") == "clip") != bool(unit[1])
            ):
                raise invalid
            if not _valid_value(
                criterion,
                value,
                clips[unit[0]],
                rejected[unit[0]] if scoped and not unit[1] else None,
            ):
                raise invalid
        found[unit] = {"values": dict(values), "notes": " ".join(notes.split())}
    if scoped:
        if _clip_scoped_gaps(spec, found):
            raise invalid
        return found
    required = spec.required()
    if spec.partial:
        whole = {
            unit: answer
            for unit, answer in found.items()
            if all(name in answer["values"] for name in required)
        }
        if not whole:
            raise invalid
        return whole
    if any(
        name not in found.get(unit, {}).get("values", {}) for unit in units for name in required
    ):
        raise invalid
    return found


def _fill(row: dict[str, str], column: str, value: str) -> None:
    old = row.get(column, "").strip()
    if old and old.casefold() != value.casefold():
        raise RatingConflict("already_rated")
    if not old:
        row[column] = value


def _add_note(row: dict[str, str], note: str) -> None:
    """Notes never conflict: a phone note is appended to a desk note, once."""

    old = row.get(NOTES, "")
    if note and note not in old:
        row[NOTES] = f"{old} | {note}" if old.strip() else note


def _sheet_bytes(header: Sequence[str], rows: Sequence[Mapping[str, str]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(header), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def _sheet_names(spec: RatingSpec) -> tuple[str, dict[str, str]]:
    """The sheet's id column and ``criterion_id -> column``: ``<criterion>_order`` for a ranking, the criterion's own
    name for pairs, and ``rank_order``, ``rank_reject``, ``anatomy_flag`` and ``adherence`` for a clip-scoped ranking."""

    if spec.adapter == "pairwise_csv":
        return "pair", {c["criterion_id"]: c["criterion_id"] for c in spec.criteria}
    if spec.clip_scoped:
        return "item_id", {
            c["criterion_id"]: _CLIP_COLUMNS[c["criterion_id"]] for c in spec.criteria
        }
    return "item_id", {c["criterion_id"]: f"{c['criterion_id']}_order" for c in spec.criteria}


def _clip_cell(
    item: Mapping[str, Any],
    name: str,
    answers: Mapping[tuple[str, str], Mapping[str, Any]],
) -> str:
    """``A:met|B:partly``: the picture's own answer for ``name``, in the item's picture order; empty when none has one."""

    parts = []
    for clip in item["clips"]:
        value = answers.get((item["item_id"], clip["clip_id"]), {}).get("values", {}).get(name)
        if value:
            parts.append(f"{clip['clip_id']}:{value}")
    return "|".join(parts)


def _apply_sheet(spec: RatingSpec, answers: Mapping[tuple[str, str], Mapping[str, Any]]) -> None:
    pairwise = spec.adapter == "pairwise_csv"
    id_column, names = _sheet_names(spec)
    path = spec.result_path("sheet")
    columns = list(names.values())
    if not pairwise and not path.exists():
        raw: bytes | None = None
        header = [id_column, *columns, NOTES]
        rows = [{**dict.fromkeys(header, ""), id_column: item["item_id"]} for item in spec.items]
    else:
        raw, header, rows = _read_sheet(path)
    if not {id_column, NOTES, *columns} <= set(header):
        raise RatingConflict("write_failed", f"{path.name} does not have the expected columns")
    by_item = {row.get(id_column, ""): row for row in rows}
    for (item_id, clip), answer in answers.items():
        row = by_item.get(item_id)
        if row is None:
            raise RatingConflict("write_failed", f"{path.name} has no row {item_id}")
        if clip:
            continue  # a picture's answers are folded into its item's cells below
        for name, value in answer["values"].items():
            _fill(row, names[name], value)
        _add_note(row, answer["notes"])
    if spec.clip_scoped:
        for item in spec.items:
            row = by_item[item["item_id"]]
            for name in (c["criterion_id"] for c in spec.criteria if c.get("scope") == "clip"):
                _fill(row, names[name], _clip_cell(item, name, answers))
            for clip in item["clips"]:
                _add_note(row, answers.get((item["item_id"], clip["clip_id"]), {}).get("notes", ""))
    data = _sheet_bytes(header, rows)
    if raw is not None and _read(path) != raw:
        raise RatingConflict("write_failed", f"{path.name} changed while it was being written")
    if data != raw:
        atomic_write_bytes(path, data)


def _apply_ratings(spec: RatingSpec, answers: Mapping[tuple[str, str], Mapping[str, Any]]) -> None:
    check_clip_identity(spec)
    loaded = load_ratings(spec.result_path("ratings"))
    header = output_header(loaded)
    keyed = {key: dict(row) for key, row in loaded.keyed().items()}
    unknown = [c["criterion_id"] for c in spec.criteria if c["criterion_id"] not in header]
    if unknown:
        raise RatingConflict("write_failed", f"ratings.csv has no column {unknown[0]}")
    for unit, (row_id, digest) in _score_rows(spec).items():
        row = keyed.get(row_id)
        if row is None:
            row = keyed[row_id] = dict.fromkeys(header, "")
            row.update(zip(("case_id", "arm_id", "job_id"), row_id, strict=True))
        bound = row.get(ARTIFACT_COLUMN, "").strip()
        if bound and bound.lower() != REBIND_TOKEN and bound != digest:
            raise RatingConflict("clip_changed")
        row[ARTIFACT_COLUMN] = digest
        answer = answers[unit]
        for name, value in answer["values"].items():
            _fill(row, name, value)
        _add_note(row, answer["notes"])
    rows = [{name: row.get(name, "") for name in header} for row in keyed.values()]
    rows += [{name: row.get(name, "") for name in header} for row in loaded.keyless]
    write_ratings(loaded, header, rows)


def _apply_file(spec: RatingSpec, answers: Mapping[tuple[str, str], Mapping[str, Any]]) -> None:
    path = spec.result_path("path")
    listed = [
        {"item_id": unit[0], "clip_id": unit[1], **answers[unit]}
        for unit in spec.units()
        if unit in answers
    ]
    if path.suffix.lower() == ".json":
        document = {"task_id": spec.task_id, "answers": listed}
        if path.exists():
            old = json.loads(_read(path))
            if not isinstance(old, dict) or {k: old.get(k) for k in document} != document:
                raise RatingConflict("already_rated")
            return
        document["answered_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        data = (json.dumps(document, indent=1) + "\n").encode("utf-8")
    else:
        data = "".join(f"{entry['values'][spec.required()[0]]}\n" for entry in listed).encode(
            "utf-8"
        )
        if path.exists():
            if _read(path).replace(b"\r\n", b"\n") != data:
                raise RatingConflict("already_rated")
            return
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(path, data)


def apply_answers(spec: RatingSpec, answers: Any) -> list[dict[str, Any]]:
    """Write submitted answers into the eval's contract and return the reveal tables.

    Raises ``RatingConflict`` with nothing written. An ``OSError`` from a locked or missing file is the caller's to
    retry.
    """

    checked = _checked(spec, answers)
    try:
        # Built first: it reads the whole key, so a key that cannot be used stops here with nothing written.
        reveal = _reveal(spec, checked)
        if spec.adapter == "ratings_csv":
            _apply_ratings(spec, checked)
        elif spec.adapter == REVIEW_SCORES:
            from src.review import review_scores

            review_scores.apply(spec, checked)
        elif spec.adapter == LEARNING_RATING:
            from src.learning import learning_rating

            learning_rating.apply(spec, checked)
        elif spec.adapter == FIX_STRENGTH:
            from src.learning import fix_strength_rating

            fix_strength_rating.apply(spec, checked)
        elif spec.adapter == PROBE_VERDICT:
            from src.learning import probe_rating

            probe_rating.apply(spec, checked)
        elif spec.adapter == "answer_file":
            _apply_file(spec, checked)
        else:
            _apply_sheet(spec, checked)
        return reveal
    except RatingConflict:
        raise
    except RatingsFileError as error:
        raise RatingConflict("write_failed", "ratings.csv could not be written") from error
    except (KeyError, TypeError, UnicodeError, json.JSONDecodeError, csv.Error) as error:
        raise RatingConflict("write_failed", "an eval file is not in the expected shape") from error


# --- reveal ---------------------------------------------------------------------------------------------------------


def _table(title: str, columns: Sequence[str], rows: Sequence[Sequence[str]]) -> dict[str, Any]:
    return {
        "title": title[:120],
        "columns": [str(column)[:60] for column in columns][:8],
        "rows": [[str(cell)[:120] for cell in row][:8] for row in rows][:_MAX_ITEMS],
    }


def _arm_map(spec: RatingSpec) -> dict[str, dict[str, str]]:
    """``item_id -> {clip_id: arm}`` from the eval's key file, for every item and clip.

    Raises ``RatingConflict`` naming what the key (or the pair sheet's case column) does not give.
    """

    if spec.adapter == "ratings_csv":
        rows = _score_rows(spec)
        found = {
            item["item_id"]: {
                clip["clip_id"]: rows[(item["item_id"], clip["clip_id"])][0][1]
                for clip in item["clips"]
            }
            for item in spec.items
        }
    else:
        key = _read_key(spec, "key")
        cases = {item["item_id"]: item["item_id"] for item in spec.items}
        if spec.adapter == "pairwise_csv":
            _raw, _header, sheet = _read_sheet(spec.result_path("sheet"))
            by_pair = {row.get("pair", ""): row.get("case_id", "") for row in sheet}
            for item_id in cases:
                if not by_pair.get(item_id):
                    raise RatingConflict(
                        "write_failed", f"the pair sheet gives no case_id for {item_id}"
                    )
                cases[item_id] = by_pair[item_id]
        found = {}
        for item in spec.items:
            item_id = item["item_id"]
            entry = key.get(cases[item_id])
            if not isinstance(entry, dict):
                raise _bad_key(spec, f"no entry for item {item_id} ({cases[item_id]})")
            found[item_id] = {}
            for clip in item["clips"]:
                arm = entry.get(clip["clip_id"])
                if not isinstance(arm, str) or not arm:
                    raise _bad_key(
                        spec, f"item {item_id} has no arm name for clip {clip['clip_id']}"
                    )
                found[item_id][clip["clip_id"]] = arm
    # Arm names reach the phone in the reveal.
    for arms in found.values():
        for arm in arms.values():
            if len(arm) > 120 or _PC_PATH.search(arm):
                raise _bad_key(spec, "an arm name is over 120 characters or holds a PC path")
    return found


def _places(order: str, clips: Sequence[str]) -> dict[str, float]:
    """``B>A=C`` as places; tied clips share the mean of the places they cover."""

    groups = [list(clips)] if order == "tie" else [part.split("=") for part in order.split(">")]
    places: dict[str, float] = {}
    taken = 0
    for group in groups:
        for clip in group:
            places[clip] = taken + (len(group) + 1) / 2
        taken += len(group)
    return places


def _kept_places(order: str, clips: Sequence[str], rejected: set[str]) -> dict[str, float]:
    """RG-RANK: places of a clip-scoped order. The kept pictures take 1, 2, ...; the rejected ones are tied below them,
    each at the mean of the places they cover."""

    kept = [] if order == "none" else order.split(">")
    places = {clip: float(place) for place, clip in enumerate(kept, start=1)}
    below = (len(kept) + 1 + len(clips)) / 2
    places.update({clip: below for clip in clips if clip in rejected})
    return places


def _reveal(
    spec: RatingSpec, answers: Mapping[tuple[str, str], Mapping[str, Any]]
) -> list[dict[str, Any]]:
    if spec.adapter == "answer_file" or not spec.data["result"].get("key"):
        return []
    arms_of = _arm_map(spec)
    arms = sorted({arm for mapping in arms_of.values() for arm in mapping.values()})
    labels = list(spec.items[0]["clips"])
    which = _table(
        "Which was which",
        ["Item", *(clip["label"] for clip in labels)],
        [
            [
                item["item_id"],
                *(arms_of[item["item_id"]].get(c["clip_id"], "") for c in item["clips"]),
            ]
            for item in spec.items
        ],
    )
    if spec.kind == "pairs":
        rows = []
        for criterion in spec.criteria:
            name = criterion["criterion_id"]
            tally = dict.fromkeys([*arms, "tie"], 0)
            for (item_id, _clip), answer in answers.items():
                value = answer["values"].get(name)
                if value:
                    tally["tie" if value == "tie" else arms_of[item_id][value]] += 1
            rows.append([criterion["label"], *(str(tally[arm]) for arm in arms), str(tally["tie"])])
        return [_table("Wins per arm", ["Criterion", *arms, "Same"], rows), which]

    shown = [c for c in spec.criteria if c["required"]][:7]
    collected: dict[str, dict[str, list[Any]]] = {
        arm: {c["criterion_id"]: [] for c in shown} for arm in arms
    }
    for (item_id, clip_id), answer in answers.items():
        for criterion in shown:
            name = criterion["criterion_id"]
            value = answer["values"].get(name)
            if not value:
                continue
            if spec.kind == "scores":
                collected[arms_of[item_id][clip_id]][name].append(value)
            else:
                clips = list(arms_of[item_id])
                if spec.clip_scoped:
                    out = {
                        c
                        for c in clips
                        if answers.get((item_id, c), {}).get("values", {}).get("reject")
                    }
                    places = _kept_places(value, clips, out)
                else:
                    places = _places(value, clips)
                for clip, place in places.items():
                    collected[arms_of[item_id][clip]][name].append(place)

    def summary(criterion: Mapping[str, Any], values: list[Any]) -> str:
        if not values:
            return "-"
        if criterion["type"] in ("score", "rank"):
            return f"{sum(float(v) for v in values) / len(values):.2f}"
        return ", ".join(f"{v} {values.count(v)}" for v in sorted(set(values)))

    title = "Per arm" if spec.kind == "scores" else "Mean place per arm (1 is best)"
    rows = [[arm, *(summary(c, collected[arm][c["criterion_id"]]) for c in shown)] for arm in arms]
    return [_table(title, ["Arm", *(c["label"] for c in shown)], rows), which]


# --- outcome (LEARN-LOOP LOOP-4) ------------------------------------------------------------------------------------


OUTCOME_SCHEMA = "stablenew.blind-sitting-outcome.v1"
_VIDEO_SUFFIXES = frozenset({".mp4", ".webm", ".mov", ".mkv", ".gif"})


class OutcomeRefused(ValueError):
    """A sitting that has no outcome to record; the message says why and nothing was read into a result."""


def _canonical(criterion: Mapping[str, Any], value: str, clips: list[str]) -> str | None:
    """The value as the sitting spells it (a desk-edited sheet may differ in case), or ``None`` if it is no answer."""

    text = value.strip()
    kind = criterion["type"]
    if kind == "score":
        return text if text in {"1", "2", "3", "4", "5"} else None
    if kind == "enum":
        options = {option["value"].casefold(): option["value"] for option in criterion["options"]}
        return options.get(text.casefold())
    if kind == "choice":
        if text.casefold() == "tie":
            return "tie"
        return next((clip for clip in clips if clip.casefold() == text.casefold()), None)
    upper = {clip.upper(): clip for clip in clips}
    if text.casefold() == "tie":
        return "tie"
    parts = re.split(r"[>=]", text.upper())
    if sorted(parts) != sorted(upper):
        return None
    return re.sub(r"[A-Za-z0-9_-]+", lambda m: upper[m.group(0).upper()], text)


def _answered(spec: RatingSpec) -> tuple[dict[tuple[str, str], dict[str, str]], dict[str, str]]:
    """What the sitting's own result file holds, ``unit -> criterion -> raw value``, and any source it names.

    Reads only. A file that is missing, unreadable or not in the expected shape is a refusal, never an empty result.
    """

    adapter = spec.adapter
    if adapter in (REVIEW_SCORES, FIX_STRENGTH, PROBE_VERDICT):
        raise OutcomeRefused(
            f"a {adapter} sitting writes its answers into their own record already; there is no outcome row for it"
        )
    names = [c["criterion_id"] for c in spec.criteria]
    found: dict[tuple[str, str], dict[str, str]] = {}
    source: dict[str, str] = {}
    try:
        if adapter == LEARNING_RATING:
            from src.learning import learning_rating

            return learning_rating.read_answers(spec), {
                "experiment_id": learning_rating.experiment_id(spec)
            }
        if adapter == "answer_file":
            path = spec.result_path("path")
            if not path.is_file():
                return found, source
            if path.suffix.lower() == ".json":
                document = json.loads(_read(path))
                if not isinstance(document, dict) or document.get("task_id") != spec.task_id:
                    raise OutcomeRefused("the answer file is not this sitting's")
                for answer in document.get("answers") or ():
                    unit = (answer["item_id"], answer.get("clip_id", ""))
                    found[unit] = {k: str(v) for k, v in answer["values"].items()}
            else:
                lines = _read(path).decode("utf-8-sig").splitlines()
                for item, line in zip(spec.items, lines, strict=False):
                    found[(item["item_id"], "")] = {spec.required()[0]: line}
        elif adapter == "ratings_csv":
            rows = load_ratings(spec.result_path("ratings")).keyed()
            for unit, (row_id, digest) in _score_rows(spec).items():
                row = rows.get(row_id)
                if row is None:
                    continue
                bound = row.get(ARTIFACT_COLUMN, "").strip()
                if bound and bound.lower() != REBIND_TOKEN and bound != digest:
                    raise OutcomeRefused(
                        f"the rating for {unit[0]} {unit[1]} is bound to other bytes than the key names"
                    )
                found[unit] = {name: row.get(name, "") for name in names}
        else:
            pairwise = adapter == "pairwise_csv"
            id_column, name_format = ("pair", "{}") if pairwise else ("item_id", "{}_order")
            path = spec.result_path("sheet")
            if not path.is_file():
                return found, source
            _raw, _header, sheet = _read_sheet(path)
            by_item = {row.get(id_column, ""): row for row in sheet}
            for item in spec.items:
                row = by_item.get(item["item_id"], {})
                found[(item["item_id"], "")] = {
                    name: row.get(name_format.format(name), "") for name in names
                }
    except OutcomeRefused:
        raise
    except RatingConflict as error:
        raise OutcomeRefused(str(error)) from None
    except (OSError, KeyError, TypeError, ValueError, csv.Error, RatingsFileError) as error:
        # Type only: a message may carry a path.
        raise OutcomeRefused(f"the result file cannot be read ({type(error).__name__})") from error
    return found, source


def _checked_answers(
    spec: RatingSpec, raw: Mapping[tuple[str, str], Mapping[str, str]]
) -> dict[tuple[str, str], dict[str, str]]:
    """Every unit answered on every required criterion, with valid values; anything less is a refusal.

    Nothing is filled in: an unrated or partly rated sitting has no outcome.
    """

    criteria = {c["criterion_id"]: c for c in spec.criteria}
    clips = {i["item_id"]: [c["clip_id"] for c in i.get("clips", [])] for i in spec.items}
    units = spec.units()
    required = spec.required()
    missing = 0
    checked: dict[tuple[str, str], dict[str, str]] = {}
    for unit in units:
        values: dict[str, str] = {}
        for name, value in (raw.get(unit) or {}).items():
            if name not in criteria or not isinstance(value, str) or not value.strip():
                continue
            canonical = _canonical(criteria[name], value, clips[unit[0]])
            if canonical is None:
                raise OutcomeRefused(
                    f"an answer for {unit[0]} is not a value this sitting asks for"
                )
            values[name] = canonical
        missing += sum(name not in values for name in required)
        checked[unit] = values
    if missing:
        total = len(units) * len(required)
        raise OutcomeRefused(
            f"not rated yet: {missing} of {total} required answers are missing; nothing was recorded"
        )
    return checked


def _leader(scores: Mapping[str, float], *, lowest: bool = False) -> str:
    """The one arm with the best value, or ``""`` when the best is shared."""

    if not scores:
        return ""
    best = min(scores.values()) if lowest else max(scores.values())
    winners = [arm for arm, value in scores.items() if value == best]
    return winners[0] if len(winners) == 1 and len(scores) > 1 else ""


def _criterion_outcome(
    criterion: Mapping[str, Any],
    spec: RatingSpec,
    answers: Mapping[tuple[str, str], Mapping[str, str]],
    arms_of: Mapping[str, Mapping[str, str]],
    arms: Sequence[str],
) -> dict[str, Any]:
    name, kind = criterion["criterion_id"], criterion["type"]
    entry: dict[str, Any] = {"criterion": name, "label": criterion["label"], "type": kind}
    answered = [(unit, values[name]) for unit, values in answers.items() if name in values]
    entry["answered"] = len(answered)
    per_arm: dict[str, dict[str, Any]] = {}
    if spec.kind == "choice":
        # A question: nothing is compared, the answer is the outcome.
        labels = {o["value"]: o["label"] for o in criterion["options"]}
        picked = answered[0][1] if answered else ""
        entry["picked"] = picked
        entry["picked_label"] = labels.get(picked, "")
        return entry
    if kind == "choice":
        wins = dict.fromkeys(arms, 0)
        ties = 0
        for (item_id, _clip), value in answered:
            if value == "tie":
                ties += 1
            else:
                wins[arms_of[item_id][value]] += 1
        per_arm = {arm: {"wins": wins[arm]} for arm in arms}
        entry["ties"] = ties
        entry["leader"] = _leader({arm: float(count) for arm, count in wins.items()})
    elif kind in ("score", "rank"):
        gathered: dict[str, list[float]] = {arm: [] for arm in arms}
        for (item_id, clip_id), value in answered:
            if kind == "score":
                gathered[arms_of[item_id][clip_id]].append(float(value))
            else:
                for clip, place in _places(value, list(arms_of[item_id])).items():
                    gathered[arms_of[item_id][clip]].append(place)
        means = {arm: sum(v) / len(v) for arm, v in gathered.items() if v}
        key = "mean" if kind == "score" else "mean_place"
        per_arm = {
            arm: {"n": len(v), key: round(means[arm], 3) if v else None}
            for arm, v in gathered.items()
        }
        entry["leader"] = _leader(means, lowest=kind == "rank") if len(means) == len(arms) else ""
    else:
        counts: dict[str, dict[str, int]] = {arm: {} for arm in arms}
        for (item_id, clip_id), value in answered:
            arm = arms_of[item_id][clip_id]
            counts[arm][value] = counts[arm].get(value, 0) + 1
        per_arm = {arm: {"counts": dict(sorted(counts[arm].items()))} for arm in arms}
        entry["leader"] = ""
    entry["per_arm"] = per_arm
    return entry


def _verdict(criteria: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Counts only. ``ahead``: one arm leads every point that was measured; ``level``: no point has a leader; else
    ``mixed``. No significance test is applied and none is implied."""

    measured = [c for c in criteria if c["type"] != "enum" and c["answered"]]
    if not measured:
        return {"code": "none", "leader": "", "measured": 0, "led": 0}
    leaders = [c["leader"] for c in measured if c["leader"]]
    if not leaders:
        return {"code": "level", "leader": "", "measured": len(measured), "led": 0}
    if len(leaders) == len(measured) and len(set(leaders)) == 1:
        return {
            "code": "ahead",
            "leader": leaders[0],
            "measured": len(measured),
            "led": len(leaders),
        }
    return {"code": "mixed", "leader": "", "measured": len(measured), "led": len(leaders)}


def sitting_outcome(spec: RatingSpec) -> dict[str, Any]:
    """The result of a fully rated sitting as a plain document, or ``OutcomeRefused``. Reads only; never writes.

    Refuses a sitting that is unrated or partly rated, one whose answer file is missing or holds a value the
    sitting did not ask for, one with no key (a sitting that cannot say which arm was which), and one whose key does
    not give an arm for every clip or does not match its ratings. Arms stay the key's own names; no arm is ever
    guessed.
    """

    if spec.clip_scoped:
        raise OutcomeRefused(
            "a per-picture ranking is scored by its own harness; it has no outcome row"
        )
    raw, source = _answered(spec)
    answers = _checked_answers(spec, raw)
    has_key = spec.adapter != "answer_file" and bool(spec.data["result"].get("key"))
    if spec.kind == "choice":
        arms_of: dict[str, dict[str, str]] = {}
    elif not has_key:
        raise OutcomeRefused(
            "this sitting has no key, so its arms cannot be named; an outcome is never guessed"
        )
    else:
        try:
            arms_of = _arm_map(spec)
        except RatingConflict as error:
            raise OutcomeRefused(f"the key does not match the sitting: {error}") from None
        except (OSError, ValueError, KeyError, RecursionError, csv.Error) as error:
            raise OutcomeRefused(f"the key cannot be read ({type(error).__name__})") from error
    arms = sorted({arm for mapping in arms_of.values() for arm in mapping.values()})
    if spec.kind != "choice" and len(arms) < 2:
        raise OutcomeRefused("the key names fewer than two arms; there is nothing to compare")
    criteria = [_criterion_outcome(c, spec, answers, arms_of, arms) for c in spec.criteria]
    jobs: dict[str, set[str]] = {arm: set() for arm in arms}
    clip_count = dict.fromkeys(arms, 0)
    for mapping in arms_of.values():
        for arm in mapping.values():
            clip_count[arm] += 1
    if spec.adapter == "ratings_csv":
        for unit, (row_id, _digest) in _score_rows(spec).items():
            jobs[arms_of[unit[0]][unit[1]]].add(row_id[2])
    clips = [c["path"] for item in spec.items for c in item.get("clips", [])]
    media = (
        "video" if any(Path(path).suffix.lower() in _VIDEO_SUFFIXES for path in clips) else "image"
    )
    result = {
        "answers": {f"{k[0]}/{k[1]}": answers[k] for k in sorted(answers)},
        "arms": {item: dict(sorted(m.items())) for item, m in sorted(arms_of.items())},
    }
    return {
        "schema": OUTCOME_SCHEMA,
        "task_id": spec.task_id,
        "title": str(spec.data["title"])[:120],
        "kind": spec.kind,
        "adapter": spec.adapter,
        "media": media,
        "items": len(spec.items),
        "units": len(spec.units()),
        "arms": [{"arm": arm, "clips": clip_count[arm], "jobs": sorted(jobs[arm])} for arm in arms],
        "criteria": criteria,
        "verdict": _verdict(criteria) if spec.kind != "choice" else {"code": "picked"},
        "source": source,
        "result_sha256": hashlib.sha256(
            json.dumps(result, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
    }


__all__ = [
    "OUTCOME_SCHEMA",
    "OutcomeRefused",
    "sitting_outcome",
    "FIX_STRENGTH",
    "LEARNING_RATING",
    "PROBE_FORM",
    "PROBE_VERDICT",
    "REVIEW_SCORES",
    "SCHEMA",
    "RatingConflict",
    "RatingSpec",
    "RatingSpecError",
    "apply_answers",
    "check_clip_identity",
    "check_key",
    "file_digest",
    "follow_up_spec",
    "is_rated",
    "load_rating_specs",
    "register_rating_task",
    "validate_spec",
]
