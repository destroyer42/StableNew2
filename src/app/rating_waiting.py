"""RATING-LOOP-1: why a registered rating set is not on the phone yet, for ``tools/rating_inbox.py``, and
TO-RATE-FLOW's ``outlook``: why there is nothing to rate, the one reason the phone and the PC both show.

One small note per waiting set in ``<folder>/waiting/``, written by the sync worker. It also names the phone copies
already made, so that finishing another set does not throw them away.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.app.review_gateway_protocol import SCHEMA_VERSION, utc_now, utc_text
from src.utils import review_gateway_flags as gateway_flags
from src.utils.atomic_io import atomic_write_bytes
from src.video.rating_prepared import SKIPPED, prepared_sets

if TYPE_CHECKING:
    from src.app.review_gateway_client import GatewayClient
    from src.video.video_eval_rating_task import RatingSpec

OUTLOOK_FEATURE = gateway_flags.RATING_OUTLOOK
#: Notes of a set that is on its way; every other note is one the phone does not get.
_PREPARING = frozenset({"busy", "queued"})
_NOT_SENT = {
    "refused": "the phone site did not accept it",
    "not_published": "its key or eval files do not match it",
    "failed": "a phone copy could not be made",
    "gateway_old": "the phone site must be updated for it",
    "files_gone": SKIPPED["files_gone"],
}


def note_waiting(
    folder: Path,
    task_id: str,
    reason: str,
    *,
    files_left: int = 0,
    renditions: Iterable[str] = (),
) -> None:
    """Never raises: a note that cannot be written must not stop the sets after this one."""

    path = folder / "waiting" / f"{task_id}.json"
    document = {"reason": reason, "files_left": files_left, "renditions": sorted(renditions)}
    encoded = json.dumps(document).encode("utf-8")
    try:
        if path.is_file() and path.read_bytes() == encoded:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(path, encoded)
    except OSError:
        return


def clear_waiting(folder: Path, task_id: str) -> None:
    try:
        (folder / "waiting" / f"{task_id}.json").unlink(missing_ok=True)
    except OSError:
        return


def clear_unregistered(folder: Path, registered: set[str]) -> None:
    for path in (folder / "waiting").glob("*.json"):
        if path.stem not in registered:
            clear_waiting(folder, path.stem)


def kept_renditions(folder: Path) -> set[str]:
    kept: set[str] = set()
    for path in (folder / "waiting").glob("*.json"):
        try:
            kept.update(json.loads(path.read_bytes()).get("renditions", []))
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return kept


def outlook(folder: Path) -> dict[str, Any]:
    """Why nothing is there to rate (if nothing is), and what is being made ready. Codes and counts only."""

    preparing = files_left = 0
    not_sent = ""
    for path in sorted((folder / "waiting").glob("*.json")):
        if not (folder / path.name).is_file():
            continue
        try:
            note = json.loads(path.read_bytes())
            reason, left = str(note["reason"]), int(note.get("files_left", 0))
        except (OSError, ValueError, AttributeError, TypeError, KeyError):
            continue
        if reason in _PREPARING:
            preparing, files_left = preparing + 1, files_left + left
        elif reason in _NOT_SENT:
            not_sent = not_sent or reason
    prepared = prepared_sets(folder)
    skipped = next((one.skipped for one in prepared if one.skipped), "")
    found: dict[str, Any] = {"preparing": preparing, "files_left": files_left}
    if preparing:
        return {"reason": "preparing", **found}
    if any(not one.skipped for one in prepared):
        return {"reason": "opening", **found}
    if not_sent:
        return {"reason": "refused", "detail": not_sent, **found}
    if skipped:
        return {"reason": "skipped", "detail": skipped, **found}
    return {"reason": "none_prepared", **found}


def outlook_text(found: dict[str, Any], away_since: str = "") -> str:
    """``outlook`` in the PC's words; the phone has the same ones in ``static/core/labels/rating.js``."""

    if away_since:
        return f"The PC and the phone site have not been in touch since {away_since}."
    reason, left = found["reason"], found["files_left"]
    if reason == "preparing":
        files = f": {left} file{'' if left == 1 else 's'} left" if left else ""
        return f"A set is being made ready{files}."
    if reason == "refused":
        return f"A set could not be sent: {_NOT_SENT[found['detail']]}."
    if reason == "skipped":
        return f"A prepared set was skipped: {SKIPPED[found['detail']]}."
    if reason == "opening":
        return "The next prepared set is about to open."
    return "No set is prepared."


class OutlookSender:
    """Tells the gateway the outlook when it changed, or every ``repeat`` seconds: at most one small request a step."""

    def __init__(self, folder: Path, repeat: float) -> None:
        self._folder, self._repeat = folder, repeat
        self._sent: tuple[dict[str, Any], float] | None = None

    def step(self, client: GatewayClient, now: float) -> None:
        if OUTLOOK_FEATURE not in client.features:
            return
        found = outlook(self._folder)
        if self._sent and self._sent[0] == found and now - self._sent[1] < self._repeat:
            return
        client.post_rating_outlook(found)
        self._sent = (found, now)


def task_header(spec: RatingSpec, state: str) -> dict[str, Any]:
    """A ``rating_task`` without its items."""

    created = datetime.fromisoformat(str(spec.data["created_at"]).replace("Z", "+00:00"))
    header: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "type": "rating_task",
        "task_id": spec.task_id,
        "title": spec.data["title"],
        "kind": spec.kind,
        "state": state,
        "instructions": spec.data.get("instructions", ""),
        "created_at": utc_text(created if created.tzinfo else created.replace(tzinfo=UTC)),
        "criteria": spec.criteria,
    }
    if spec.data.get("follow_up_of"):
        header["follow_up_of"] = spec.data["follow_up_of"]
    if spec.data.get("form"):
        header["form"] = spec.data["form"]
    return header


def rating_acknowledgement(
    submission_id: str, reason: str, reveal: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "type": "rating_acknowledgement",
        "submission_id": submission_id,
        "outcome": "refused" if reason else "applied",
        "acknowledged_at": utc_text(utc_now()),
    }
    if reason:
        payload["reason_code"] = reason
    elif reveal:
        payload["reveal"] = reveal
    return payload
