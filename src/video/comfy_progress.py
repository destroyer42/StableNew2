"""Show what a running ComfyUI prompt is doing (phase, sampling step, ETA), read from its loopback websocket.

PR-VID-UX-315.  History polling stays the authority for success, failure, cancel and completion; besides the display,
``comfy_stall`` uses the events to tell a slow prompt from a stuck one, so a socket that is lost or did not open is tried again.  No
thread is started: the loop that already waits for the history entry drains the socket without blocking.  The reader
accepts only a loopback ``http`` ComfyUI and bounded, unfragmented frames; text frames are parsed, binary preview
frames are discarded.  Anything unexpected closes it, and the caller shows the plain liveness counter again.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, TypeGuard
from urllib.parse import quote, urlsplit

from src.video.stage_timings import NodeArrivals

logger = logging.getLogger(__name__)

MAX_FRAME_BYTES = 1 << 20
_MAX_HANDSHAKE_BYTES = 8192
_MAX_DRAIN_BYTES = 4 << 20
_MAX_STEPS = 100_000
#: A lost socket is opened again after the first wait (ComfyUI must have dropped the old one: it keeps one per client
#: id and forgets the id when that one ends), then after each further one.
_REOPEN_FIRST_SECONDS = 5.0
_REOPEN_NEXT_SECONDS = 30.0
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_TEXT, _BINARY, _CLOSE, _PING, _PONG = 0x1, 0x2, 0x8, 0x9, 0xA

SAMPLER_NODES = frozenset(
    {"KSampler", "KSamplerAdvanced", "SamplerCustom", "SamplerCustomAdvanced"}
)
_PHASE_DETAIL = re.compile(
    r"(starting runtime|probing|loading models|waiting for another program's job in ComfyUI|sampling(?: pass \d+,)? \d+/\d+|decoding|saving)"
    r"(?: \(\d+s\))?"
)


_TIMING_EVENTS = frozenset(
    {
        "execution_start",
        "execution_cached",
        "executing",
        "execution_success",
        "execution_error",
        "execution_interrupted",
    }
)


def phase_of_detail(stage_detail: object) -> str | None:
    """The Comfy phase in a runtime-status detail ("sampling 3/20 (41s)" -> "sampling 3/20"), else ``None``."""

    match = _PHASE_DETAIL.fullmatch(str(stage_detail or ""))
    return match.group(1) if match else None


class ProgressStreamError(Exception):
    """The socket ended or sent something this reader does not accept."""


class ComfyProgressStream:
    """The text messages of one ``/ws?clientId=`` connection, read without blocking."""

    def __init__(self, sock: socket.socket, buffered: bytes = b"") -> None:
        self._sock = sock
        self._buffer = bytearray(buffered)

    @classmethod
    def connect(cls, base_url: str, client_id: str, *, timeout: float = 1.0) -> ComfyProgressStream:
        """Open the websocket within ``timeout``; raises for a non-loopback URL or a refused handshake."""

        url = urlsplit(str(base_url))
        host = (url.hostname or "").lower()
        address = "127.0.0.1" if host == "localhost" else host
        # ``ip_address`` raises ValueError for any other host name, so nothing is resolved.
        if (
            url.scheme != "http"
            or "@" in url.netloc
            or not ipaddress.ip_address(address).is_loopback
        ):
            raise ValueError("progress is read from a loopback http ComfyUI only")
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {url.path.rstrip('/')}/ws?clientId={quote(client_id, safe='')} HTTP/1.1\r\n"
            f"Host: {url.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        deadline = time.monotonic() + timeout
        sock = socket.create_connection((address, url.port or 80), timeout=timeout)
        try:
            sock.sendall(request)
            response = bytearray()
            while b"\r\n\r\n" not in response:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or len(response) > _MAX_HANDSHAKE_BYTES:
                    raise ProgressStreamError("the websocket handshake did not complete")
                sock.settimeout(remaining)
                chunk = sock.recv(4096)
                if not chunk:
                    raise ProgressStreamError("closed during the websocket handshake")
                response += chunk
            head, _, rest = bytes(response).partition(b"\r\n\r\n")
            _check_handshake(head, key)
            sock.setblocking(False)
        except BaseException:
            sock.close()
            raise
        return cls(sock, rest)

    def read_messages(self) -> list[str]:
        """The complete text messages that have arrived; raises once the stream cannot be trusted."""

        messages: list[str] = []
        received = 0
        while True:
            self._take_frames(messages)
            if received >= _MAX_DRAIN_BYTES:
                return messages
            try:
                chunk = self._sock.recv(65536)
            except BlockingIOError:
                return messages
            if not chunk:
                raise ProgressStreamError("ComfyUI closed the progress socket")
            received += len(chunk)
            self._buffer += chunk

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            logger.debug("Closing the ComfyUI progress socket failed", exc_info=True)

    def _take_frames(self, messages: list[str]) -> None:
        while len(self._buffer) >= 2:
            first, second = self._buffer[0], self._buffer[1]
            opcode, length, header = first & 0x0F, second & 0x7F, 2
            # FIN set and no extension bits; a server frame is never masked.
            if first & 0xF0 != 0x80 or second & 0x80:
                raise ProgressStreamError("fragmented, extended or masked frame")
            if length >= 126:
                if opcode >= _CLOSE:
                    raise ProgressStreamError("oversized control frame")
                header = 4 if length == 126 else 10
                if len(self._buffer) < header:
                    return
                length = int.from_bytes(self._buffer[2:header], "big")
            if length > MAX_FRAME_BYTES:
                raise ProgressStreamError("oversized frame")
            if len(self._buffer) < header + length:
                return
            payload = bytes(self._buffer[header : header + length])
            del self._buffer[: header + length]
            if opcode == _TEXT:
                messages.append(payload.decode("utf-8"))
            elif opcode == _PING:
                self._pong(payload)
            elif opcode not in (_BINARY, _PONG):
                raise ProgressStreamError(f"closed or unexpected opcode {opcode}")

    def _pong(self, payload: bytes) -> None:
        mask = os.urandom(4)
        masked = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
        frame = bytes((0x80 | _PONG, 0x80 | len(payload))) + mask + masked
        if self._sock.send(frame) != len(frame):
            raise ProgressStreamError("could not answer a ping")


def _check_handshake(head: bytes, key: str) -> None:
    status, *lines = head.decode("latin-1").split("\r\n")
    headers = {}
    for line in lines:
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    digest = hashlib.sha1(f"{key}{_WS_GUID}".encode("ascii"), usedforsecurity=False).digest()
    accept = base64.b64encode(digest).decode("ascii")
    if status.split()[1:2] != ["101"] or headers.get("sec-websocket-accept") != accept:
        raise ProgressStreamError("ComfyUI did not accept the websocket")


@dataclass(frozen=True)
class ComfyPhase:
    """What to show now; no ``label`` means only the liveness counter is known."""

    label: str | None = None
    step: int = 0
    total: int = 0
    eta_seconds: float | None = None


class ComfyPromptProgress:
    """The phase of one prompt, from its ``executing`` and ``progress`` events.

    The ETA is the sampling time left: measured seconds per step times the steps left in this pass and in the sampler
    passes not started yet whose step counts the graph states as numbers.  None until two steps have been seen.

    It also keeps, for the stage timing record (MATRIX-M5), when each of this prompt's ``executing`` events was read
    from the socket (``arrivals()``), and for ``comfy_stall`` how many events came (``signs``) and whether the socket
    still brings them (``hears``).  Nothing here can stop the job.  An arrival is the time of the read that brought the
    event, so it is late by at most the wait since the read before (kept as the resolution).
    """

    def __init__(
        self,
        stream: Any,
        *,
        prompt_id: str,
        graph: Mapping[str, Any],
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._stream = stream
        self._sleep = sleep
        self._prompt_id = prompt_id
        self._clock = clock
        nodes = {str(key): node for key, node in graph.items() if isinstance(node, Mapping)}
        self._classes = {key: str(node.get("class_type") or "") for key, node in nodes.items()}
        self._planned = {
            key: _planned_steps(node)
            for key, node in nodes.items()
            if self._classes[key] in SAMPLER_NODES
        }
        self._phase = ComfyPhase()
        self._node = ""
        self._sampled: set[str] = set()
        self._pass_node = ""
        self._pass_step = 0
        self._step_at = 0.0
        self._seconds = 0.0
        self._steps = 0
        # What the stage timing record needs; all on ``clock``.
        self._arrived: list[tuple[str, float]] = []
        self._started_at: float | None = None
        self._ended_at: float | None = None
        self._cached: frozenset[str] | None = None
        self._previous_read = clock()
        self._widest_gap: float | None = None
        self._problem: str | None = None
        self.signs = 0
        self._heard = False  # on the socket open now
        self._lost: Any = None
        self._reopen_at = 0.0
        self.never_opened = getattr(stream, "opened", True) is False
        if self.never_opened:  # tried again like a lost one
            self._stream, self._lost = None, stream
            self._reopen_at = clock() + _REOPEN_FIRST_SECONDS
            self._problem = "it never opened"

    @property
    def hears(self) -> bool:
        """True while the socket is open and has brought an event of this prompt since it was (re)opened."""

        return self._stream is not None and self._heard

    def last_activity(self) -> str:
        """The last node ComfyUI reported, in words; empty when none was."""

        kind = self._classes.get(self._node, "")
        return self._phase.label or _phase_of(kind) or kind

    def _reopen(self) -> None:
        if self._lost is None or self._ended_at is not None or self._clock() < self._reopen_at:
            return
        if self._lost.reopen():
            logger.info("The ComfyUI progress socket is open after another try")
            if (
                self.never_opened
            ):  # what was missed shows: without this prompt's start there are no node times
                self.never_opened, self._problem = False, None
            self._stream, self._lost, self._heard = self._lost, None, False
        self._reopen_at = self._clock() + _REOPEN_NEXT_SECONDS

    def poll(self) -> ComfyPhase:
        """Apply whatever has arrived and return the phase.  Never raises."""

        self._reopen()  # never raises
        if self._stream is not None:
            try:
                texts = self._stream.read_messages()
                now = self._clock()
                waited, self._previous_read = now - self._previous_read, now
                brought_boundary = False
                for text in texts:
                    message = json.loads(text)
                    brought_boundary |= self._record(message, now)
                    self._apply(message)
                if brought_boundary:
                    self._widest_gap = max(self._widest_gap or 0.0, waited)
            except Exception as exc:  # noqa: BLE001 - display only: the job never depends on this socket
                logger.debug("ComfyUI progress stopped, showing the counter: %s", exc)
                if self._ended_at is None:  # after this prompt's end, nothing is lost
                    self._problem = (
                        f"it stopped before the prompt's end ({type(exc).__name__}: {exc})"
                    )
                self._phase = ComfyPhase()
                lost = self._stream if hasattr(self._stream, "reopen") else None
                self.close()
                self._lost = lost
                self._reopen_at = max(self._reopen_at, self._clock() + _REOPEN_FIRST_SECONDS)
        return self._phase

    def sampling_step(self) -> tuple[str, int, int] | None:
        """``(sampler node, step, total)`` while a sampler is between two of its steps, else ``None``.

        ``None`` before a pass's first step, after its last, in any other node, and once the socket has closed."""

        step, total = self._phase.step, self._phase.total
        if self._node not in ("", self._pass_node) or not 0 < step < total:
            return None
        return self._pass_node, step, total

    def finish(self, *, grace_seconds: float = 0.25, step_seconds: float = 0.05) -> None:
        """Read what is left once the history says the prompt is done.  Never raises.

        The end of the prompt is sent before its history entry exists, so it is normally already here; a short bounded
        wait covers the few milliseconds the server may take to hand it over.
        """

        self._lost = None  # the prompt is done: nothing is left to hear
        self.poll()  # never raises
        self._lost = None
        for _ in range(int(grace_seconds / step_seconds) + 1):
            if self._stream is None or self._started_at is None or self._ended_at is not None:
                break
            self._sleep(step_seconds)
            self.poll()

    def arrivals(self) -> NodeArrivals:
        """When this prompt's node events were read, for the stage timing record."""

        return NodeArrivals(
            events=tuple(self._arrived),
            started_at=self._started_at,
            ended_at=self._ended_at,
            cached=self._cached,
            resolution_seconds=None if self._widest_gap is None else round(self._widest_gap, 3),
            problem=self._problem,
        )

    def final_arrivals(self) -> NodeArrivals:
        """``arrivals()`` after one last look at the socket; call it while the socket is still open.  Never raises."""

        self.finish()
        return self.arrivals()

    def _record(self, message: Any, now: float) -> bool:
        """Note this prompt's start, cached nodes, node starts and end.  True when it is a node boundary.

        Another prompt's events never count, nor does anything before this prompt's own start or after its end.
        """

        data = message.get("data") if isinstance(message, dict) else None
        if not isinstance(data, dict) or data.get("prompt_id") != self._prompt_id:
            return False
        self.signs += 1  # any event that names this prompt, also a kind this reader does not show
        self._heard = True
        if message.get("type") not in _TIMING_EVENTS:
            return False
        if self._ended_at is not None:
            return False
        kind = message["type"]
        if kind == "execution_start":
            if self._started_at is None:
                self._started_at = now
            return False
        if self._started_at is None:
            return False
        if kind == "execution_cached":
            nodes = data.get("nodes")
            self._cached = (
                frozenset(str(n) for n in nodes) if isinstance(nodes, (list, tuple)) else None
            )
            return False
        node = data.get("node")
        if kind == "executing" and isinstance(node, str):
            self._arrived.append((node, now))
            return True
        if kind == "executing" and node is not None:
            return False
        self._ended_at = now  # ``executing`` with no node, or success / error / interrupted
        return True

    def close(self) -> None:
        self._lost = None
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()

    def _apply(self, message: Any) -> None:
        kind = message["type"]
        if kind not in ("executing", "progress"):
            return
        data = message["data"]
        if data.get("prompt_id") != self._prompt_id:
            return
        node = data.get("node")
        if node is not None and not isinstance(node, str):
            raise ProgressStreamError("unexpected node id")
        if kind == "executing":
            if node is None:
                self._phase = ComfyPhase("saving")
                return
            self._node = node
            label = _phase_of(self._classes.get(node, ""))
            if label:
                self._phase = ComfyPhase(label)
            return
        step, total = data.get("value"), data.get("max")
        if not (_is_count(step) and _is_count(total) and step <= total and total >= 1):
            raise ProgressStreamError("unexpected progress values")
        node = node or self._node
        # Tiled encoders and decoders report progress too; only a sampler's is a sampling step.
        if self._classes.get(node) in SAMPLER_NODES:
            self._sample(node, int(step), int(total))

    def _sample(self, node: str, step: int, total: int) -> None:
        now = self._clock()
        if node == self._pass_node and step > self._pass_step:
            self._seconds += now - self._step_at
            self._steps += step - self._pass_step
        if node != self._pass_node or step != self._pass_step:
            self._pass_node, self._pass_step, self._step_at = node, step, now
        self._sampled.add(node)
        left = total - step
        left += sum(steps for key, steps in self._planned.items() if key not in self._sampled)
        eta = left * self._seconds / self._steps if left and self._seconds > 0 else None
        number = len(self._sampled)
        prefix = "sampling" if number == 1 else f"sampling pass {number},"
        self._phase = ComfyPhase(f"{prefix} {step}/{total}", step, total, eta)


class _ReopenableStream:
    """One client id's progress socket, which the tracker may ask for again when it was lost or did not open."""

    def __init__(self, stream: Any, opener: Callable[[], Any]) -> None:
        self._stream = stream
        self._opener = opener

    @property
    def opened(self) -> bool:
        return self._stream is not None

    def read_messages(self) -> list[str]:
        messages: list[str] = self._stream.read_messages()
        return messages

    def close(self) -> None:
        if self._stream is not None:
            self._stream.close()

    def reopen(self) -> bool:
        stream = self._opener()  # ``None`` when ComfyUI did not take it; the client logs why
        if stream is None:
            return False
        self._stream = stream
        return True


@contextmanager
def progress_socket(client: Any, client_id: str | None, report: object) -> Iterator[Any]:
    """The client's progress socket for ``client_id`` while a prompt runs, else ``None``.

    ``None`` when there is no status line to report to, no client id, or the client offers no socket.  One that did not
    open is not ``None``: the tracker tries it again.
    """

    opener = getattr(client, "open_progress_socket", None)
    stream = None
    if report is not None and client_id and callable(opener):
        stream = _ReopenableStream(opener(client_id), lambda: opener(client_id))
    try:
        yield stream
    finally:
        if stream is not None:
            stream.close()


def prompt_progress(
    stream: Any,
    prompt_id: str,
    graph: Mapping[str, Any],
    *,
    clock: Callable[[], float] = time.monotonic,
) -> ComfyPromptProgress | None:
    """The tracker for one queued prompt, or ``None`` without a socket."""

    if stream is None:
        return None
    return ComfyPromptProgress(stream, prompt_id=prompt_id, graph=graph, clock=clock)


def _is_count(value: object) -> TypeGuard[int | float]:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 <= value <= _MAX_STEPS  # false for NaN and infinity too
    )


def _phase_of(class_type: str) -> str | None:
    """The phase a node starts; ``None`` keeps the one already shown."""

    # A sampler loads its model before the first step arrives.
    if class_type in SAMPLER_NODES or "Loader" in class_type:
        return "loading models"
    if "Decode" in class_type:
        return "decoding"
    if class_type.startswith("Save") or class_type in ("CreateVideo", "VHS_VideoCombine"):
        return "saving"
    return None


def _planned_steps(node: Mapping[str, Any]) -> int:
    """The steps a sampler node will run when its graph says so in numbers, else 0."""

    inputs = node.get("inputs")
    kind = node.get("class_type")
    if kind not in ("KSampler", "KSamplerAdvanced") or not isinstance(inputs, Mapping):
        return 0
    steps = inputs.get("steps")
    if not _is_count(steps):
        return 0
    if kind == "KSampler":
        return int(steps)
    start, end = inputs.get("start_at_step", 0), inputs.get("end_at_step", steps)
    if not (_is_count(start) and isinstance(end, int)):
        return 0
    return max(int(min(end, steps)) - int(start), 0)


__all__ = [
    "MAX_FRAME_BYTES",
    "SAMPLER_NODES",
    "ComfyPhase",
    "ComfyProgressStream",
    "ComfyPromptProgress",
    "ProgressStreamError",
    "phase_of_detail",
    "progress_socket",
    "prompt_progress",
]
