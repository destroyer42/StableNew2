"""The To Rate sitting a finished idle-GPU batch registers (IG-5).

When an inbox batch finishes, and its file asked for a rating review (``review.kind == "rating"``), one sitting is
registered in the rating folder beside the sync ledger, where ``RatingTaskSync`` publishes it to the phone's To Rate
list. The sitting names the batch's label as its title and puts the batch's reason on one line at the start of its
instructions ("Why: ..."), so the person rating knows what the run was for.

The sitting uses the generic ``answer_file`` result adapter: answers are written to one JSON file beside the sitting
and nothing else is changed (no ratings, ledger or evidence are written here; reading answers into a harness's own
sheets belongs to IG-8; the evidence a batch leaves is ``outcome.py``). The clips are the output files that the batch's
completed jobs recorded, read through the same reader the Rate lane uses.

The sitting passes the checks every rating set passes (``rating_set_rules``). A pair with no visible difference is
left out and counted in the instructions; a batch records no prompt per output, which a line there says.

Convention, so a harness can read the answers back:

- ``sitting == "scores"`` (also the default): one item per output file in plan order, one clip, an Overall score 1-5.
- ``sitting == "pairs"``: outputs are paired in plan order (1st with 2nd, 3rd with 4th, ...) as clips ``A`` and ``B``;
  the choice is ``A``, ``B`` or ``tie``. A last unpaired output is left out. The pairs are not blind: the item id
  names the batch's job order, which a harness already knows.

A batch that names a ``capability`` is always scored (one item per file) and each item also asks PASS, keep or fail.

``review.kind == "outputs"`` registers nothing. Registering twice is a no-op (the task id is made from the batch id),
so a restart that finishes the same batch again changes nothing. This module has no Tk, network or GPU use.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.app.batch_inbox.schema import BatchFile
from src.video.rating_set_rules import alike_items, register_checked
from src.video.video_eval_rating_task import SCHEMA, RatingSpecError

logger = logging.getLogger(__name__)

TASK_PREFIX = "inbox-"
#: Where each sitting's answers go, under the rating folder (``RatingTaskSync`` reads only the folder's own ``*.json``).
ANSWER_FOLDER = "inbox_answers"
MAX_ITEMS = 60
_TITLE_LIMIT = 120
_REASON_LIMIT = 300
VERDICT_CRITERION = "verdict"
VERDICTS = ("PASS", "KEEP", "FAIL")
_SCORES = "scores"
_PAIRS = "pairs"
#: The same test the rating registration applies to outgoing text.
_PC_PATH = re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\[A-Za-z0-9]")
_NOT_ID = re.compile(r"[^a-z0-9]+")


def task_id_for(batch_id: str) -> str:
    """A rating task id (``[a-z0-9][a-z0-9-]{2,63}``) that differs for every batch id, whatever its dots and dashes."""

    slug = _NOT_ID.sub("-", batch_id.lower()).strip("-")[:46] or "batch"
    return f"{TASK_PREFIX}{slug}-{hashlib.sha256(batch_id.encode()).hexdigest()[:8]}"


def one_line(text: str, limit: int) -> str:
    """Text for the phone: one line, at most ``limit`` characters, and no word that holds a PC path."""

    words = [word for word in str(text).split() if not _PC_PATH.search(word) and "\\" not in word]
    return " ".join(words)[:limit].rstrip()


def _verdict_criterion() -> dict[str, Any]:
    """IG-7: asked only of a batch that names a capability; its answers are the ledger's verdict."""

    labels = ("Pass", "Keep", "Fail")
    return {
        "criterion_id": VERDICT_CRITERION,
        "label": "Is it good enough?",
        "type": "enum",
        "required": True,
        "options": [
            {"value": value, "label": label} for value, label in zip(VERDICTS, labels, strict=True)
        ],
    }


def _instructions(reason: str, sitting: str) -> str:
    how = (
        "Pick the better one of each pair, or tie."
        if sitting == _PAIRS
        else "Score each one from 1 (poor) to 5 (great)."
    )
    line = one_line(reason, _REASON_LIMIT)
    return f"Why: {line}. {how}" if line else how


def _criteria(sitting: str) -> list[dict[str, Any]]:
    if sitting == _PAIRS:
        return [
            {
                "criterion_id": "better",
                "label": "Which is better?",
                "type": "choice",
                "required": True,
            }
        ]
    return [{"criterion_id": "overall", "label": "Overall", "type": "score", "required": True}]


def _items(sitting: str, outputs: Sequence[str]) -> list[dict[str, Any]]:
    if sitting == _PAIRS:
        pairs = [outputs[index : index + 2] for index in range(0, len(outputs) - 1, 2)]
        return [
            {
                "item_id": f"p{number:02d}",
                "clips": [
                    {"clip_id": letter, "label": letter, "path": path}
                    for letter, path in zip("AB", pair, strict=True)
                ],
            }
            for number, pair in enumerate(pairs, start=1)
        ][:MAX_ITEMS]
    return [
        {"item_id": f"o{number:02d}", "clips": [{"clip_id": "c1", "label": "Clip", "path": path}]}
        for number, path in enumerate(outputs, start=1)
    ][:MAX_ITEMS]


class BatchRatingSittings:
    """Registers the To Rate sitting of a finished batch. ``outputs_of(job_id)`` names a job's recorded output files."""

    def __init__(
        self,
        folder: Callable[[], Path | None] | Path,
        outputs_of: Callable[[str], Sequence[str]],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._folder = folder
        self._outputs_of = outputs_of
        self._clock = clock

    def folder(self) -> Path | None:
        return self._folder() if callable(self._folder) else self._folder

    def __call__(self, batch: BatchFile, job_ids: Sequence[str]) -> str | None:
        """The registered task id, or ``None`` when this batch asks for no sitting or has nothing to rate."""

        if batch.review.kind != "rating":
            return None
        folder = self.folder()
        if folder is None:
            return None
        # A verdict is per output, and a pairs sitting allows only a choice: a capability batch is scored.
        sitting = _PAIRS if batch.review.sitting == _PAIRS and not batch.capability else _SCORES
        outputs = self._outputs(job_ids)
        items = _items(sitting, outputs)
        if not items:
            logger.info("Inbox batch %s finished with nothing to rate", batch.batch_id)
            return None
        task_id = task_id_for(batch.batch_id)
        spec = {
            "schema": SCHEMA,
            "task_id": task_id,
            "title": one_line(batch.label, _TITLE_LIMIT) or batch.batch_id[:_TITLE_LIMIT],
            "kind": sitting,
            "instructions": _instructions(batch.reason, sitting),
            "created_at": self._clock().isoformat(timespec="seconds"),
            "root": str(folder / ANSWER_FOLDER),
            "criteria": _criteria(sitting) + ([_verdict_criterion()] if batch.capability else []),
            "items": items,
            "result": {
                "adapter": "answer_file",
                "path": str(folder / ANSWER_FOLDER / f"{task_id}.answers.json"),
            },
        }
        try:
            if sitting == _PAIRS and not self._leave_out_alike(spec):
                logger.warning(
                    "Inbox batch %s has no pair with a visible difference to rate", batch.batch_id
                )
                return None
            register_checked(
                spec,
                folder,
                on_purpose="not stated by the batch",
                no_prompt="a finished batch keeps none with its pictures",
                # The app makes this sitting by itself: nobody writes a pass rule or opens a pilot.
                app_made=True,
            )
        except (RatingSpecError, OSError):
            logger.warning(
                "The To Rate sitting of inbox batch %s was not registered",
                batch.batch_id,
                exc_info=True,
            )
            return None
        return task_id

    @staticmethod
    def _leave_out_alike(spec: dict[str, Any]) -> bool:
        """Drop the pairs nobody can tell apart and say how many; ``False`` when none is left."""

        alike = alike_items(spec)
        if alike:
            spec["items"] = [item for item in spec["items"] if item["item_id"] not in alike]
            spec["instructions"] += (
                f" {len(alike)} pair(s) left out: the two pictures show no visible difference."
            )
        return bool(spec["items"])

    def _outputs(self, job_ids: Sequence[str]) -> list[str]:
        found: list[str] = []
        for job_id in job_ids:
            try:
                paths = list(self._outputs_of(job_id))
            except Exception:  # noqa: BLE001 - a job whose outputs cannot be read leaves one clip out, not the sitting
                logger.debug("No outputs read for inbox job %s", job_id, exc_info=True)
                continue
            if paths:
                found.append(str(paths[0]))
        return found


__all__ = ["ANSWER_FOLDER", "TASK_PREFIX", "BatchRatingSittings", "one_line", "task_id_for"]
