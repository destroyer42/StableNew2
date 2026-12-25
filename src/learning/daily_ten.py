"""LEARNING-DAILY-TEN: about ten pictures a day to rate from 1 to 5, as one rating sitting for the phone and the PC.

Once a day ``DailyTen.step`` picks ``COUNT`` recent pictures and registers them as an ordinary RG-170 ``scores`` sitting
with the ``review_scores`` adapter, so an answer is the same review rating a desktop save writes, and it already wins
over the score guessed from a keep or a delete (``recommendation_engine``). The sitting is ``partial``: what is answered
counts, the rest is left out. The phone and the PC's "Today's ten" window rate the same sitting; the first rating of an
item stands.

The pick (``pick``) is fixed for a day and its candidates:

1. Candidates are pictures of the last ``RECENT_DAYS`` days whose file is there (a deleted one in the archive counts),
   that have no star rating and were never in an earlier daily sitting.
2. ``SHARE`` places go to keeps, favourites and deletes.
3. The other places, and any of those left empty, go one at a time to the picture whose model has the fewest ratings,
   then whose sampler and scheduler with that model has the fewest. A pick counts as a rating for the next place, so one
   rare model does not take them all.
4. Equal candidates are ordered by a hash of the day and the picture.
5. In each place a picture whose prompt is known goes first: without it nobody can say how well it was followed.

Each item shows the prompt that was sent (``context``), without LoRA tags, on the phone and the PC.

Nothing is picked while a job runs, while the switch is off, on a day that has had its pick, or while the last sitting
is unanswered. No Tk, network or GPU; every call reads files, so callers use a worker thread.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from src.learning.learning_record import current_rating_revisions
from src.learning.record_store import read_records
from src.prompting.lora_syntax import LORA_OR_LYCO, compile_tag
from src.review import review_scores
from src.review.archive import archived_location
from src.review.review_evidence import (
    DISPOSITION_SOURCE,
    disposition_favorite,
    file_sha256,
    image_settings_and_prompt,
    normalize_digest,
)
from src.review.review_lanes import IMAGE_SUFFIXES
from src.review.review_lists import load_review_lists
from src.utils.atomic_io import atomic_write_bytes
from src.video.video_eval_rating_task import (
    SCHEMA,
    RatingConflict,
    RatingSpec,
    RatingSpecError,
    register_rating_task,
    validate_spec,
)

log = logging.getLogger(__name__)

COUNT = 10
RECENT_DAYS = 14
RECENT, KEEP, FAVOURITE, DELETE = "recent", "keep", "favourite", "delete"
SHARE: Mapping[str, int] = {KEEP: 2, FAVOURITE: 1, DELETE: 1}
TASK_PREFIX = "daily-ten-"
STATE_FOLDER = "daily_ten"
INDEX_FOLDER = "review_scores"
#: Written on each rating row, beside the adapter's own marks.
ORIGIN = "daily_ten"
#: Files hashed and read at most per pick, for recent pictures; a quarter of it for each other group.
_READ_LIMIT = 80
#: The rating format takes 2,000 characters.
_PROMPT_LIMIT = 1900
_PROMPT_MATCH = "prompt_match"
_NO_PROMPT = 'This picture has no recorded prompt. Leave "Prompt match" empty.'
_LORA_TAG = compile_tag(LORA_OR_LYCO)
#: The rating format refuses text that names a folder of this PC.
_PATH_WORD = re.compile(r"\S*(?:[A-Za-z]:[\\/]|\\\\)\S*")
_INSTRUCTIONS = (
    "Score each picture from 1 (poor) to 5 (great). Overall is needed for a picture to count; the others and the note "
    "are optional. You can submit with some left out. No picture is changed."
)
_LOCK = threading.RLock()

Setting = tuple[str, str, str]


@dataclass(frozen=True)
class Candidate:
    path: Path
    group: str = RECENT
    digest: str = ""
    model: str = ""
    sampler: str = ""
    scheduler: str = ""
    prompt: str = ""

    @property
    def setting(self) -> Setting:
        return model_key(self.model), self.sampler.casefold(), self.scheduler.casefold()


@dataclass(frozen=True)
class DayItem:
    item_id: str
    path: Path | None
    rated: bool
    asked: str = ""


@dataclass(frozen=True)
class DayView:
    """What the PC window shows. ``task_id`` is empty when there is no open sitting."""

    enabled: bool
    task_id: str = ""
    items: tuple[DayItem, ...] = ()
    criteria: tuple[tuple[str, str], ...] = ()


def model_key(model: str) -> str:
    """A checkpoint's name without folder, extension and hash, so one model is counted once."""

    name = re.sub(r"\s*\[[0-9a-fA-F]+\]\s*$", "", model.strip())
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    return re.sub(r"\.(safetensors|ckpt|gguf|pt)$", "", name, flags=re.IGNORECASE).casefold()


def asked_text(prompt: str) -> str:
    """What the rater reads beside a picture: its prompt, cut at a word when it is too long."""

    text = " ".join(_PATH_WORD.sub(" ", _LORA_TAG.sub(" ", prompt)).split())
    if len(text) > _PROMPT_LIMIT:
        text = f"{text[:_PROMPT_LIMIT].rsplit(' ', 1)[0]} ..."
    return f"Prompt: {text}" if text else _NO_PROMPT


def pick(
    candidates: Iterable[Candidate],
    rated: Mapping[Setting, int],
    day: str,
    count: int = COUNT,
) -> list[Candidate]:
    """The day's pictures (rules 2 to 5 above). ``rated`` counts ratings by ``Candidate.setting``. Pure."""

    def order(candidate: Candidate) -> str:
        return hashlib.sha256(f"{day}/{candidate.digest}".encode()).hexdigest()

    left = {candidate.digest: candidate for candidate in sorted(candidates, key=order)}
    by_setting = Counter(dict(rated))
    by_model: Counter[str] = Counter()
    for (model, _sampler, _scheduler), number in rated.items():
        by_model[model] += number
    found: list[Candidate] = []

    def take(pool: Sequence[Candidate]) -> None:
        # ``min`` keeps the first of equals, which is the hash order.
        best = min(
            pool, key=lambda c: (not c.prompt, by_model[c.setting[0]], by_setting[c.setting])
        )
        del left[best.digest]
        by_model[best.setting[0]] += 1
        by_setting[best.setting] += 1
        found.append(best)

    for group, places in SHARE.items():
        for _place in range(places):
            pool = [c for c in left.values() if c.group == group]
            if pool and len(found) < count:
                take(pool)
    while left and len(found) < count:
        take([c for c in left.values() if c.group == RECENT] or list(left.values()))
    return sorted(found, key=order)


def _rows(records: Path) -> list[dict[str, Any]]:
    """The rows with metadata, from the shared store (read-only)."""

    if not records.is_file():
        return []
    return [
        row
        for row in read_records(records).rows
        if isinstance(row, dict) and isinstance(row.get("metadata"), dict)
    ]


def _when(row: Mapping[str, Any]) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(row.get("timestamp") or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _path_key(path: Any) -> str:
    return str(path).replace("\\", "/").casefold()


@dataclass
class _Evidence:
    """One pass over the records: what is rated, and the latest decision for each picture, newest first."""

    rated: Counter[Setting]
    rated_digests: set[str]
    rated_paths: set[str]
    decided: list[Candidate]


def _evidence(records: Path, since: datetime) -> _Evidence:
    found = _Evidence(Counter(), set(), set(), [])
    decisions: dict[str, dict[str, Any]] = {}
    for row in current_rating_revisions(_rows(records)):
        metadata = row["metadata"]
        digest = normalize_digest(metadata.get("artifact_sha256"))
        if metadata.get("source") == DISPOSITION_SOURCE:
            if digest:
                decisions.pop(digest, None)
                decisions[digest] = row
        elif metadata.get("record_kind") in ("learning_experiment_rating", "review_tab_feedback"):
            rating = Candidate(
                Path(),
                model=str(row.get("primary_model") or metadata.get("model") or ""),
                sampler=str(row.get("primary_sampler") or ""),
                scheduler=str(row.get("primary_scheduler") or ""),
            )
            found.rated[rating.setting] += 1
            if digest:
                found.rated_digests.add(digest)
            if metadata.get("image_path"):
                found.rated_paths.add(_path_key(metadata["image_path"]))
    for digest, row in reversed(decisions.items()):
        moment, value = _when(row), row["metadata"].get("review_disposition")
        if moment is None or moment < since or value not in ("retain", "discard"):
            continue
        group = DELETE if value == "discard" else FAVOURITE if disposition_favorite(row) else KEEP
        path = Path(str(row["metadata"].get("image_path") or ""))
        found.decided.append(Candidate(path, group, digest))
    return found


class DailyTen:
    """The daily sitting. ``recent`` lists recent pictures, newest first; ``root`` is the output folder."""

    def __init__(
        self,
        folder: Path,
        records: Path,
        recent: Callable[[datetime], Iterable[Path]],
        root: Callable[[], Path | None] = lambda: None,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ) -> None:
        self.folder = Path(folder)
        self.records = Path(records)
        self._recent = recent
        self._root = root
        self._clock = clock

    # -- state --------------------------------------------------------------------------------------------------

    @property
    def _state_path(self) -> Path:
        return self.folder / STATE_FOLDER / "state.json"

    def _state(self) -> dict[str, Any]:
        try:
            value = json.loads(self._state_path.read_bytes())
        except FileNotFoundError:
            return {}
        # An unreadable state is an error, not an empty one: starting over would offer old pictures again.
        if not isinstance(value, dict):
            raise ValueError("the daily ten's state is not an object")
        return value

    def _save(self, **changes: Any) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        state = {**self._state(), **changes}
        atomic_write_bytes(self._state_path, (json.dumps(state, indent=1) + "\n").encode("utf-8"))

    def enabled(self) -> bool:
        return self._state().get("enabled") is not False

    def set_enabled(self, enabled: bool) -> None:
        """Off: no new sitting. One that is open stays until it is answered or closed."""

        with _LOCK:
            self._save(enabled=bool(enabled))

    # -- the open sitting ---------------------------------------------------------------------------------------

    def _open(self) -> RatingSpec | None:
        task_id = str(self._state().get("task_id") or "")
        if not task_id:
            return None
        try:
            spec = validate_spec(json.loads((self.folder / f"{task_id}.json").read_bytes()))
        except (FileNotFoundError, RatingSpecError):
            return None  # its registration was removed: nothing is open
        return None if review_scores.is_rated(spec) else spec

    def _sent(self, spec: RatingSpec) -> bool:
        """The phone has been shown this sitting, so it holds its own copies of the pictures."""

        return (self.folder / "state" / f"{spec.task_id}.json").is_file()

    def view(self) -> DayView:
        with _LOCK:
            enabled, spec = self.enabled(), self._open()
            if spec is None:
                return DayView(enabled)
            rated = review_scores.rated_items(spec)
            asked = {item["item_id"]: str(item.get("context") or "") for item in spec.items}
            return DayView(
                enabled,
                spec.task_id,
                tuple(
                    DayItem(
                        item.item_id,
                        review_scores.locate(item),
                        item.item_id in rated,
                        asked[item.item_id],
                    )
                    for item in review_scores.sitting_items(spec)
                ),
                tuple((str(c["criterion_id"]), str(c["label"])) for c in spec.criteria),
            )

    def rate(self, task_id: str, item_id: str, scores: Mapping[str, int], note: str = "") -> None:
        """One rating given on the PC. Raises ``RatingConflict`` when it is already rated or the sitting is closed."""

        with _LOCK:
            spec = self._open()
            if spec is None or spec.task_id != task_id:
                raise RatingConflict("already_rated")
            review_scores.rate_item(spec, item_id, scores, note)

    def finish(self, task_id: str) -> None:
        """Close the sitting with what is rated; the rest is never asked again."""

        with _LOCK:
            spec = self._open()
            if spec is not None and spec.task_id == task_id:
                review_scores.close(spec)

    # -- the daily pick -----------------------------------------------------------------------------------------

    def step(self, *, busy: bool, cancelled: Callable[[], bool] = lambda: False) -> str:
        """Offer today's sitting when it is due. Returns the new task id, or ``""``."""

        if busy:
            return ""
        with _LOCK:
            state = self._state()
            now = self._clock()
            day = now.date().isoformat()
            if state.get("enabled") is False or state.get("day") == day:
                return ""
            waiting = self._open()
            if waiting is not None:
                items = review_scores.sitting_items(waiting)
                gone = any(review_scores.locate(item) is None for item in items)
                if not gone or self._sent(waiting):
                    return ""
                review_scores.close(
                    waiting
                )  # a picture is gone before the phone had it: it can never be sent
            used = [str(digest) for digest in state.get("used") or []]
            candidates, rated = self._candidates(now, set(used), cancelled)
            if cancelled():
                return ""
            chosen = pick(candidates, rated, day)
            task_id = f"{TASK_PREFIX}{day.replace('-', '')}" if chosen else ""
            # Noted first: after a crash in between, the pictures are lost to the pick rather than asked twice.
            self._save(day=day, task_id=task_id, used=used + [c.digest for c in chosen])
            if chosen:
                self._register(task_id, chosen, now)
                log.info("Today's rating set has %d pictures", len(chosen))
            return task_id

    def _candidates(
        self, now: datetime, used: Collection[str], cancelled: Callable[[], bool]
    ) -> tuple[list[Candidate], Counter[Setting]]:
        since = now - timedelta(days=RECENT_DAYS)
        evidence = _evidence(self.records, since)
        root = self._root()
        decided = {candidate.digest for candidate in evidence.decided}
        spent = {*used, *evidence.rated_digests}
        pools: dict[str, list[Candidate]] = {name: [] for name in (*SHARE, RECENT)}
        for candidate in evidence.decided:
            pools[candidate.group].append(candidate)
        pools[RECENT] = [Candidate(path) for path in self._recent(since)]
        found: dict[str, Candidate] = {}
        for name, pool in pools.items():
            reads_left = _READ_LIMIT if name == RECENT else _READ_LIMIT // 4
            for candidate in pool:
                if cancelled():
                    return [], evidence.rated
                if not reads_left:
                    break
                if (
                    candidate.path.suffix.lower() not in IMAGE_SUFFIXES
                    or candidate.digest in spent
                    or _path_key(candidate.path) in evidence.rated_paths
                ):
                    continue
                path: Path | None = candidate.path if candidate.path.is_file() else None
                if path is None and candidate.digest:
                    path = archived_location(
                        candidate.path, output_root=root, digest=candidate.digest
                    )
                if path is None:
                    continue
                reads_left -= 1
                digest = file_sha256(path) or ""
                if not digest or digest in spent or digest in found:
                    continue
                if digest != candidate.digest and (candidate.digest or digest in decided):
                    continue  # other bytes than were decided on, or a decided one listed as recent
                settings, prompt = image_settings_and_prompt(path)
                if not settings.get("model"):
                    continue  # no model recorded: a rating of it would teach nothing
                found[digest] = replace(
                    candidate,
                    path=path,
                    digest=digest,
                    model=str(settings["model"]),
                    sampler=str(settings.get("sampler") or ""),
                    scheduler=str(settings.get("scheduler") or ""),
                    prompt=prompt,
                )
        return list(found.values()), evidence.rated

    def _register(self, task_id: str, chosen: Sequence[Candidate], now: datetime) -> None:
        index_root = self.folder / INDEX_FOLDER
        index_path = index_root / f"{task_id}.items.json"
        units = [
            review_scores.SittingItem(f"i{number:02d}", "c1", c.path, c.digest, "")
            for number, c in enumerate(chosen, start=1)
        ]
        asked = [asked_text(c.prompt) for c in chosen]
        known = any(text != _NO_PROMPT for text in asked)
        root = self._root()
        document = {
            **review_scores.index_document(task_id, units, None),
            "origin": ORIGIN,
            "output_root": str(root) if root else "",
        }
        review_scores.write_index(index_path, document)
        registration = {
            "schema": SCHEMA,
            "task_id": task_id,
            "title": f"Today's {len(units)} to rate",
            "kind": "scores",
            "partial": True,
            "instructions": _INSTRUCTIONS,
            "created_at": now.astimezone(UTC).isoformat(timespec="seconds"),
            "root": str(index_root),
            "criteria": [
                {
                    "criterion_id": criterion.id,
                    "label": criterion.label,
                    "type": "score",
                    "required": criterion.id == review_scores.OVERALL,
                }
                for criterion in load_review_lists().rate_criteria
                if known or criterion.id != _PROMPT_MATCH
            ],
            "items": [
                {
                    "item_id": unit.item_id,
                    "context": text,
                    "clips": [
                        {"clip_id": unit.clip_id, "label": "Picture", "path": str(unit.path)}
                    ],
                }
                for unit, text in zip(units, asked, strict=True)
            ],
            "result": {
                "adapter": review_scores.ADAPTER,
                "records": str(self.records),
                "index": index_path.name,
            },
        }
        register_rating_task(registration, self.folder)


__all__ = [
    "COUNT",
    "Candidate",
    "DailyTen",
    "DayItem",
    "DayView",
    "asked_text",
    "model_key",
    "pick",
]
