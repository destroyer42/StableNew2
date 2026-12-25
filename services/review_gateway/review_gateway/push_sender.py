"""PHONE-NOTIFY: send one fixed code to every phone that asked for notifications.

This is the gateway's one connection to the internet (PHONE_NOTIFICATIONS.md). It goes over HTTPS on port 443 to a host in
``push_store.HOSTS``, checked again here, and to a public address of that host. There are no redirects and no proxy,
and nothing of an answer is used but its status and ``Retry-After``. The encrypted message is one byte: what happened,
never to which job, picture or phone. Logs carry the code and counts, never an endpoint or a key.

``send`` blocks (up to ``TIMEOUT_S`` a step), so it is called from a worker thread, never on the event loop.
"""

from __future__ import annotations

import http.client
import ipaddress
import logging
import socket
import ssl
from collections import Counter
from collections.abc import Callable
from datetime import timedelta

from .push_crypto import PushUnavailable, VapidKey, encrypt, unb64
from .push_store import PushStore, split_endpoint
from .store import Clock, Store

#: What a push can say, and its one byte. The phone's service worker holds the words. A code never changes meaning.
CODES = {
    "needs_you": b"1",
    "run_finished": b"2",
    "job_trouble": b"3",
    "pc_offline": b"4",
    "queue_quiet": b"5",
    "morning_summary": b"6",
    "queue_paused": b"7",
}
TIMEOUT_S = 10.0
#: How long a push service keeps a message for a phone that is off.
TTL_S = 4 * 3600
_WAIT_DEFAULT_S = 300
_WAIT_MAX_S = 3600
_LOG = logging.getLogger("review_gateway")

#: ``(host, path, headers, body) -> (status, Retry-After)``. Tests pass their own; nothing else does.
Transport = Callable[[str, str, dict[str, str], bytes], tuple[int, str | None]]


def public_addresses(host: str) -> list[str]:
    """The host's public IPv4 addresses (the gateway has no IPv6); one private answer refuses them all."""

    found = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(entry[4][0] for entry in found))
    if not addresses or not all(ipaddress.ip_address(address).is_global for address in addresses):
        raise OSError("the push host has no public address")
    return addresses


class _Connection(http.client.HTTPSConnection):
    """Connects to the address that was checked, while TLS checks the certificate for the host's name."""

    def connect(self) -> None:
        failed: OSError = OSError("no address")
        for address in public_addresses(self.host)[:3]:
            try:
                plain = socket.create_connection((address, 443), self.timeout)
            except OSError as error:
                failed = error
                continue
            try:
                self.sock = self._context.wrap_socket(plain, server_hostname=self.host)
            except BaseException:
                plain.close()
                raise
            return
        raise failed


def post(host: str, path: str, headers: dict[str, str], body: bytes) -> tuple[int, str | None]:
    connection = _Connection(host, 443, timeout=TIMEOUT_S, context=ssl.create_default_context())
    try:
        connection.request("POST", path, body=body, headers=headers)
        answer = connection.getresponse()  # http.client never follows a redirect
        return answer.status, answer.getheader("Retry-After")
    finally:
        connection.close()


class PushSender:
    def __init__(
        self,
        store: Store,
        subscriptions: PushStore,
        key: VapidKey,
        clock: Clock,
        transport: Transport = post,
    ) -> None:
        self.store = store
        self.subscriptions = subscriptions
        self.key = key
        self.clock = clock
        self.transport = transport

    def send(self, code: str) -> dict[str, int]:
        """Tell every subscribed phone ``code``. Returns how it went; a push is never repeated.

        Nothing is sent, now or later, while the PC's switch for all phones is off."""

        message = CODES[code]
        counts: Counter[str] = Counter()
        waiting = self.subscriptions.subscriptions()
        if not waiting or not self.subscriptions.allowed():
            return {}
        try:
            public = self.key.public()
        except (PushUnavailable, OSError) as error:
            _LOG.warning("push is unavailable (%s)", type(error).__name__)
            return {"unavailable": len(waiting)}
        for subscription, vapid in waiting:
            # S11: a revoked phone is told nothing more. A subscription made for another key can never work.
            if vapid != public or not self.store.enrolled(subscription.device_id):
                self.subscriptions.remove(subscription.device_id, subscription.endpoint)
                counts["removed"] += 1
            elif not self.subscriptions.claim(subscription.device_id, code):
                counts["limited"] += 1
            else:
                counts[self._send_one(subscription, message)] += 1
        _LOG.info("push %s: %s", code, dict(counts))
        return dict(counts)

    def _send_one(self, subscription, message: bytes) -> str:
        try:
            host, path = split_endpoint(subscription.endpoint)
            now = self.clock()
            headers = {
                "Authorization": self.key.authorization(f"https://{host}", now.timestamp()),
                "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream",
                "TTL": str(TTL_S),
                "Urgency": "normal",
            }
            body = encrypt(message, unb64(subscription.p256dh), unb64(subscription.auth))
            status, retry_after = self.transport(host, path, headers, body)
        except (OSError, http.client.HTTPException, ValueError) as error:
            _LOG.warning(
                "a push was not sent (%s)", type(error).__name__
            )  # its text may name the endpoint
            return "failed"
        if 200 <= status < 300:
            return "sent"
        if status in (404, 410):
            self.subscriptions.remove(subscription.device_id, subscription.endpoint)
            return "removed"
        if status == 429 or status >= 500:
            asked = (
                int(retry_after)
                if (retry_after or "").isascii() and (retry_after or "").isdigit()
                else 0
            )
            seconds = min(asked or _WAIT_DEFAULT_S, _WAIT_MAX_S)
            self.subscriptions.wait(subscription.device_id, now + timedelta(seconds=seconds))
        _LOG.warning("a push service answered %d", status)
        return "failed"
