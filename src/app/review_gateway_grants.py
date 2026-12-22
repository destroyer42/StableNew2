"""PHONE-UPDATE-TOGGLE: the ``device_grant`` payload the PC sends to the gateway's sync side.

The PC grants or withdraws one paired phone's ``admin`` (update) or ``queue`` scope, one scope per message. ``seq``
rises with each change of that phone and scope, so the gateway keeps the newest and ignores a late older one. The PC's
own ledger stays the authority.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from src.app.review_gateway_protocol import DEVICE_ID, SCHEMA_VERSION, ProtocolError, utc_text


def device_grant(
    device_id: str,
    *,
    seq: int,
    at: datetime,
    admin: bool | None = None,
    queue: bool | None = None,
) -> dict[str, Any]:
    if not isinstance(device_id, str) or not DEVICE_ID.fullmatch(device_id):
        raise ProtocolError("invalid_device_id")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
        raise ProtocolError("invalid_grant_seq")
    if (admin is None) == (queue is None):
        raise ProtocolError("invalid_grant_scope")
    scope = {"admin": bool(admin)} if queue is None else {"queue": bool(queue)}
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "device_grant",
        "device_id": device_id,
        **scope,
        "seq": seq,
        "changed_at": utc_text(at),
    }
