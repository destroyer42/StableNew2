"""CONTROL-USE-COUNT: the phones' control counts, taken from the gateway during the review sync."""

from __future__ import annotations

from src.app.review_gateway_client import GatewayClient
from src.services.control_use import ControlUse, shared

#: Seconds between two reads; the counts can wait.
READ_EVERY = 600.0
#: The most batches one read takes, so a long wait does not hold the sync up.
_BATCHES = 5


def take_phone_use(client: GatewayClient, use: ControlUse | None = None) -> None:
    """Store what waits at the gateway, then say so. A batch that could not be stored stays there."""

    for _ in range(_BATCHES):
        found = client.control_use()
        if found is None:
            return
        batch, counts = found
        if not (use or shared()).add_phone(batch, counts):
            return
        client.control_use_taken(batch)
