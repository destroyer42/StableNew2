"""REVIEW-LANES (LANES-F): the ``lane_op`` control. ``rate_sitting`` is Rate these N (design 3.7).

The phone names up to 50 items of a lane. The PC re-hashes each one, then registers one RG-170 ``scores`` sitting over
them with the PC's rating criteria (``review_lists.rate_criteria``, 1 to 5, Overall required), answered through the
``review_scores`` adapter (``src/review/review_scores.py``) into ordinary review ratings. The sitting appears in the
phone's Rate tab like any other; nothing is queued and no file is changed. The lane index is told the sitting lists
these items, so they show as started, and as done once the sitting is submitted.

It is made with ``prepare`` and ``confirm``, or as a ``queue`` step from a phone that could not reach the PC (it waits
for the PC like every RG-160 request). Registering is idempotent by the receipt id, so a restart before the answer
finds the same sitting. ``fix_all_summary`` stays reserved and is refused.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
)
from src.app.review_gateway_protocol import MAX_LANE_ITEMS, ControlRequest
from src.app.site_media_files import SiteOutputError, checked_digest, inside, open_scoped
from src.app.site_video_playback import VIDEO_LIMIT
from src.review import review_scores
from src.review.review_lanes import LaneIndex, media_of
from src.review.review_lists import IMAGE, ReviewLists, load_review_lists
from src.video.video_eval_rating_task import (
    SCHEMA,
    RatingSpecError,
    load_rating_specs,
    register_rating_task,
)

log = logging.getLogger(__name__)

RATE_SITTING = "rate_sitting"
#: Reserved for a combined Fix all summary (design 11); refused until it is built.
FIX_ALL_SUMMARY = "fix_all_summary"
RATE_ACTION = RATE_SITTING
#: Where sittings are registered: beside the sync ledger, where ``RatingTaskSync`` reads them.
RATING_FOLDER = "rating_tasks"
#: The item indexes and nothing else; ``RatingTaskSync`` reads only the folder's own ``*.json``.
INDEX_FOLDER = "review_scores"
TASK_PREFIX = "lane-rate-"
_HASH_LIMIT = max(VIDEO_LIMIT, 64 * 1024 * 1024)
_INSTRUCTIONS = (
    "Score each one from 1 (poor) to 5 (great). Overall is needed; the others are optional. "
    "The scores are saved as review ratings; no picture is changed."
)


def rating_folder(ledger: Any) -> Path:
    return Path(ledger.path).parent / RATING_FOLDER


def task_id_for(receipt_id: str) -> str:
    return f"{TASK_PREFIX}{receipt_id.lower()[:32]}"


def _items(request: ControlRequest) -> list[tuple[str, str]]:
    listed = request.target.get("items")
    if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_LANE_ITEMS:
        raise ActionRefused("operation_unsupported")
    found = []
    for item in listed:
        if not isinstance(item, Mapping):
            raise ActionRefused("operation_unsupported")
        found.append((str(item.get("library_id") or ""), str(item.get("sha256") or "")))
    return found


def _resolve(ledger: Any, root: Path, library_id: str, sha256: str) -> review_scores.SittingItem:
    """The PC file of one item, re-hashed now (as an item action is)."""

    published = ledger.published(library_id)
    if published is None or published["state"] != "published" or published["sha256"] != sha256:
        raise ActionRefused("choice_unavailable")
    file_sha = ledger.file_digest(library_id, sha256)
    path = root / str(published["rel_path"])
    try:
        inside(root, path)
        with open_scoped(root, path) as stream:
            current = checked_digest(stream, size_limit=_HASH_LIMIT)
    except (SiteOutputError, OSError) as error:
        raise ActionRefused("choice_unavailable") from error
    if current != file_sha:
        raise ActionRefused("source_changed")
    return review_scores.SittingItem("", "", path, file_sha, library_id)


def _criteria(lists: ReviewLists) -> list[dict[str, Any]]:
    criteria = [
        {
            "criterion_id": criterion.id,
            "label": criterion.label,
            "type": "score",
            "required": criterion.id == review_scores.OVERALL,
        }
        for criterion in lists.rate_criteria
    ]
    if not any(criterion["required"] for criterion in criteria):
        raise ActionRefused("operation_unsupported")  # an overlay that dropped Overall
    return criteria


def _noun(count: int, media: Sequence[str]) -> str:
    kinds = set(media)
    word = "picture" if kinds == {IMAGE} else "clip" if IMAGE not in kinds else "item"
    return f"{count} {word}{'' if count == 1 else 's'}"


class SittingBuilder:
    """Registers one sitting; ``__call__`` is ``CompiledAction.apply`` and is idempotent by the receipt id."""

    def __init__(
        self,
        context: ControlContext,
        items: Sequence[review_scores.SittingItem],
        criteria: Sequence[Mapping[str, Any]],
        title: str,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        skipped_clips: int = 0,
    ) -> None:
        self._skipped = skipped_clips
        self._context = context
        self._items = list(items)
        self._criteria = [dict(criterion) for criterion in criteria]
        self._title = title
        self._clock = clock

    def spec(self, task_id: str) -> tuple[dict[str, Any], dict[str, Any], Path]:
        """The registration, the item index and where the index goes."""

        folder = rating_folder(self._context.ledger)
        root = folder / INDEX_FOLDER
        index_path = root / f"{task_id}.items.json"
        units = [
            review_scores.SittingItem(
                f"i{number:02d}", "c1", item.path, item.sha256, item.library_id
            )
            for number, item in enumerate(self._items, start=1)
        ]
        registration = {
            "schema": SCHEMA,
            "task_id": task_id,
            "title": self._title,
            "kind": "scores",
            "instructions": _INSTRUCTIONS,
            "created_at": self._clock().isoformat(timespec="seconds"),
            "root": str(root),
            "criteria": self._criteria,
            "items": [
                {
                    "item_id": unit.item_id,
                    "clips": [
                        {
                            "clip_id": unit.clip_id,
                            "label": "Picture" if media_of(str(unit.path)) == IMAGE else "Clip",
                            "path": str(unit.path),
                        }
                    ],
                }
                for unit in units
            ],
            "result": {
                "adapter": review_scores.ADAPTER,
                "records": str(self._context.records_path),
                "index": index_path.name,
            },
        }
        lanes = Path(self._context.ledger.path)
        return registration, review_scores.index_document(task_id, units, lanes), index_path

    def __call__(self, receipt_id: str) -> Mapping[str, Any]:
        task_id = task_id_for(receipt_id)
        folder = rating_folder(self._context.ledger)
        if not any(
            spec is not None and spec.task_id == task_id
            for _path, spec, _error in load_rating_specs(folder)
        ):
            registration, document, index_path = self.spec(task_id)
            try:
                review_scores.write_index(index_path, document)
                register_rating_task(registration, folder)
            except RatingSpecError as error:
                log.warning("A Rate-lane sitting was not registered: %s", error)
                raise ActionRefused("choice_unavailable") from error
        try:
            LaneIndex(Path(self._context.ledger.path)).note_sitting(
                task_id, [item.sha256 for item in self._items], self._clock()
            )
        except sqlite3.Error as error:
            # The sitting is registered; the lane shows the items as started once the index is reachable.
            log.warning("A Rate-lane sitting was not noted for its lane (%s)", type(error).__name__)
        result: dict[str, Any] = {"task_id": task_id, "item_count": len(self._items)}
        if self._skipped:
            result["skipped_clips"] = self._skipped
        return result


class LaneOpHandler(ControlHandler):
    def __init__(self, lists: Callable[[], ReviewLists] = load_review_lists) -> None:
        self._lists = lists

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        op = request.params.get("op")
        if op != RATE_SITTING:
            raise ActionRefused("operation_unsupported")  # ``fix_all_summary`` is reserved
        # A Fix-all member; a sitting has no settings.
        if "action" in request.params or request.settings or request.recipe is not None:
            raise ActionRefused("setting_unknown")
        if context.ledger is None or context.output_root is None or context.records_path is None:
            raise ActionRefused("control_unavailable")
        lists = self._lists()
        lane_id = str(request.target.get("lane") or "")
        lane = lists.lane(lane_id)
        if lane is None or lane.retired or RATE_ACTION not in lane.actions:
            raise ActionRefused("choice_unavailable")
        root = Path(context.output_root)
        items = [
            _resolve(context.ledger, root, library_id, sha256)
            for library_id, sha256 in _items(request)
        ]
        if len({found.sha256 for found in items}) != len(items):
            raise ActionRefused("operation_unsupported")  # two library ids for the same bytes
        # The Rate criteria and the rating record are picture ones; a clip is reviewed by the clip lanes, so a
        # mixed selection is rated as its pictures and says how many clips it left out.
        skipped = sum(media_of(str(found.path)) != IMAGE for found in items)
        items = [found for found in items if media_of(str(found.path)) == IMAGE]
        if not items:
            raise ActionRefused("not_an_image")
        media = [IMAGE] * len(items)
        criteria = _criteria(lists)
        noun = _noun(len(items), media)
        title = f"Rate these {len(items)}"
        builder = SittingBuilder(
            context, items, criteria, f"Rate lane: {noun}", skipped_clips=skipped
        )
        return CompiledAction(
            (),
            (
                f"Makes one rating sitting of {noun} in the Rate tab.",
                "Scores: "
                + ", ".join(str(criterion["label"]) for criterion in criteria)
                + ", 1 to 5.",
                "Each score is saved as a review rating. No picture is changed and nothing is queued.",
                *(
                    (
                        f"{skipped} clip{'' if skipped == 1 else 's'} left out: clips are not rated here.",
                    )
                    if skipped
                    else ()
                ),
            ),
            (),
            (
                "lane_op",
                RATE_SITTING,
                lane_id,
                *(found.sha256 for found in items),
                *(f"{c['criterion_id']}={c['label']}" for c in criteria),
            ),
            reprocess=False,
            kind="followup",
            title=title,
            apply=builder,
        )


HANDLER = LaneOpHandler()

__all__ = [
    "FIX_ALL_SUMMARY",
    "HANDLER",
    "RATE_SITTING",
    "LaneOpHandler",
    "SittingBuilder",
    "rating_folder",
    "task_id_for",
]
