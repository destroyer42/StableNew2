"""Which computer makes a picture job: this PC, or the approved Mac when a person chooses it for that one job.

The PC's Preview panel and the phone use the same words from here. What the Mac can take is decided in one place,
the Mac picture route's own ``preview``; nothing here repeats a rule.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.queue.serial_attempt import AttemptConflict
from src.services.mac_image_consent import MacImagePreview
from src.services.mac_image_desk import MacImageDesk

THIS_PC = "This PC"
THE_MAC = "The Mac"
NO_MAC = (
    "No Mac is set up. Nothing was queued. Choose This PC, or open Mac pilot in Engine Settings."
)


def picture_desk(app: Any) -> MacImageDesk | None:
    """The desk the app makes at startup, after its panels. ``None`` when the Mac pilot could not start."""
    desk: MacImageDesk | None = getattr(getattr(app, "mac_pilot_desk", None), "picture", None)
    return desk


def farm_on(app: Any) -> bool:
    """The owner's switch for pictures on the Mac. Reads the setting only."""
    desk = picture_desk(app)
    return desk is not None and desk.stored()["enabled"] is True


def preview_for_mac(app: Any, records: Sequence[NormalizedJobRecord]) -> MacImagePreview:
    """What would be sent to the Mac for these jobs. Raises with the PC's own words when the Mac cannot take them."""
    desk = picture_desk(app)
    if desk is None:
        raise AttemptConflict(NO_MAC)
    route = desk._route()
    if len(records) != 1:
        raise AttemptConflict(
            f"This run makes {len(records)} jobs. The Mac takes exactly one picture at a time."
        )
    return route.preview(records[0])


def queue_for_mac(app: Any, records: Sequence[NormalizedJobRecord]) -> list[str]:
    """Queue this one job for the Mac, as the PC does after its question. Never queues it for this PC instead."""
    desk = picture_desk(app)
    preview = preview_for_mac(app, records)
    assert desk is not None  # preview_for_mac refused otherwise
    return desk.queue(preview, confirmed=True)


__all__ = [
    "NO_MAC",
    "THE_MAC",
    "THIS_PC",
    "farm_on",
    "picture_desk",
    "preview_for_mac",
    "queue_for_mac",
]
