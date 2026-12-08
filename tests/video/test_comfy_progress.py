"""PR-VID-UX-315: the Comfy progress socket changes only what is shown.

Frames arrive over a local socket pair or a throwaway loopback server; no ComfyUI is contacted.
"""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import threading
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control.sections_queue import _running_stage
from src.pipeline.job_models_v2 import RuntimeJobStatus
from src.video import ComfyWorkflowVideoBackend
from src.video.comfy_api_client import ComfyApiClient
from src.video.comfy_progress import (
    MAX_FRAME_BYTES,
    ComfyPhase,
    ComfyProgressStream,
    ComfyPromptProgress,
    ProgressStreamError,
    phase_of_detail,
)
from tests.video.test_pr_runtime_110_comfy_liveness import (
    PROMPT_ID,
    _Clock,
    _FakeComfy,
    _Harness,
)

GRAPH = {
    "1": {"class_type": "UNETLoader", "inputs": {}},
    "2": {
        "class_type": "KSamplerAdvanced",
        "inputs": {"steps": 8, "start_at_step": 0, "end_at_step": 4},
    },
    "3": {
        "class_type": "KSamplerAdvanced",
        "inputs": {"steps": 8, "start_at_step": 4, "end_at_step": 10000},
    },
    "4": {"class_type": "VAEDecodeTiled", "inputs": {}},
    "5": {"class_type": "SaveVideo", "inputs": {}},
}


def _executing(node: Any, prompt_id: str = PROMPT_ID) -> str:
    return json.dumps({"type": "executing", "data": {"node": node, "prompt_id": prompt_id}})


def _progress(value: Any, maximum: Any, node: str = "2", prompt_id: str = PROMPT_ID) -> str:
    data = {"value": value, "max": maximum, "node": node, "prompt_id": prompt_id}
    return json.dumps({"type": "progress", "data": data})


class _Stream:
    """Each ``read_messages`` hands out the next batch; a batch may be an error to raise."""

    def __init__(self, *batches: Any) -> None:
        self.batches = list(batches)
        self.closed = False

    def read_messages(self) -> list[str]:
        batch = self.batches.pop(0) if self.batches else []
        if isinstance(batch, Exception):
            raise batch
        return batch

    def close(self) -> None:
        self.closed = True


def _tracker(stream: _Stream, clock: _Clock | None = None) -> ComfyPromptProgress:
    clock = clock or _Clock()
    return ComfyPromptProgress(stream, prompt_id=PROMPT_ID, graph=GRAPH, clock=clock.time)


def test_phases_steps_and_eta_follow_this_prompts_events_only() -> None:
    clock = _Clock()
    stream = _Stream()
    tracker = _tracker(stream, clock)

    def at(seconds: float, *messages: str) -> ComfyPhase:
        clock.elapsed = seconds
        stream.batches.append(list(messages))
        return tracker.poll()

    assert at(0.0) == ComfyPhase()
    assert at(1.0, _executing("1")).label == "loading models"
    assert at(2.0, _executing("2")).label == "loading models"
    first = at(10.0, _progress(1, 4))
    assert (first.label, first.step, first.total, first.eta_seconds) == ("sampling 1/4", 1, 4, None)

    other = (_executing("4", "someone-else"), _progress(3, 4, prompt_id="someone-else"))
    assert at(11.0, *other) == first

    # 2 s per step; 2 left in this pass and 4 planned in the pass not started yet.
    assert at(12.0, _progress(2, 4)).eta_seconds == pytest.approx(12.0)
    second = at(40.0, _executing("3"), _progress(1, 4, node="3"))
    assert second.label == "sampling pass 2, 1/4"
    assert second.eta_seconds == pytest.approx(6.0)  # the model swap is not counted as a step
    assert at(41.0, _executing("4"), _progress(1, 16, node="4")).label == "decoding"
    assert at(42.0, _executing("5")).label == "saving"
    assert at(43.0, _executing(None)) == ComfyPhase("saving")


@pytest.mark.parametrize(
    "batch",
    [
        ["not json"],
        ["[1, 2]"],
        [json.dumps({"type": "progress", "data": None})],
        [_executing(7)],
        [_progress(9, 4)],
        [_progress(-1, 4)],
        [_progress(0, 0)],
        [_progress(1, float("nan"))],
        [_progress("1", 4)],
        [_progress(1, 10**9)],
        ProgressStreamError("dropped"),
        ConnectionResetError("dropped"),
    ],
)
def test_anything_unexpected_closes_the_socket_and_shows_nothing(batch: Any) -> None:
    stream = _Stream([_executing("2"), _progress(1, 4)], batch, [_progress(2, 4)])
    tracker = _tracker(stream)
    assert tracker.poll().label == "sampling 1/4"

    assert tracker.poll() == ComfyPhase()
    assert stream.closed
    assert tracker.poll() == ComfyPhase()  # and it is not read again


def test_phase_of_detail_reads_only_the_backends_own_phases() -> None:
    assert phase_of_detail("sampling 3/20 (45s)") == "sampling 3/20"
    assert phase_of_detail("sampling pass 2, 1/4 (60s)") == "sampling pass 2, 1/4"
    assert phase_of_detail("starting runtime") == "starting runtime"
    for other in (None, "", "comfy executing (5s)", "Ideogram 4: image 1/2, step 3/9", "complete"):
        assert phase_of_detail(other) is None


def test_the_phone_line_has_the_phase_step_eta_and_chain_position_without_slashes() -> None:
    status = RuntimeJobStatus(
        job_id="j",
        current_stage="video_workflow",
        stage_index=1,
        total_stages=3,
        progress=0.0,
        eta_seconds=130.0,
        started_at=datetime(2026, 12, 8),
        actual_seed=None,
        current_step=3,
        total_steps=20,
        stage_detail="sampling 3/20 (45s)",
    )
    assert _running_stage(status) == "sampling 3 of 20 · ~2m 10s left · stage 2 of 3"

    status.total_stages, status.stage_index, status.eta_seconds = 1, 0, None
    status.stage_detail = "decoding (80s)"
    assert _running_stage(status) == "decoding"
    status.stage_detail = "comfy executing (80s)"
    assert _running_stage(status) == ""


# --- the websocket reader -------------------------------------------------------------------


def _frame(payload: bytes, opcode: int = 0x1, *, fin: bool = True, length: int | None = None):
    size = len(payload) if length is None else length
    head = bytes([(0x80 if fin else 0) | opcode])
    if size < 126:
        head += bytes([size])
    elif size < 1 << 16:
        head += bytes([126]) + size.to_bytes(2, "big")
    else:
        head += bytes([127]) + size.to_bytes(8, "big")
    return head + payload


@pytest.fixture
def pair():
    ours, theirs = socket.socketpair()
    ours.setblocking(False)
    theirs.settimeout(5)
    stream = ComfyProgressStream(ours)
    yield stream, theirs
    stream.close()
    theirs.close()


def _read(stream: ComfyProgressStream, count: int) -> list[str]:
    messages: list[str] = []
    for _ in range(1000):
        messages += stream.read_messages()
        if len(messages) >= count:
            break
        threading.Event().wait(0.005)
    return messages


def test_text_frames_are_returned_previews_dropped_and_pings_answered(pair) -> None:
    stream, server = pair
    assert stream.read_messages() == []  # nothing has arrived: no wait, no error
    long_text = "x" * 300
    server.sendall(
        _frame(b"one") + _frame(b"\x00jpeg", 0x2) + _frame(b"hi", 0x9) + _frame(long_text.encode())
    )

    assert _read(stream, 2) == ["one", long_text]
    pong = server.recv(64)
    mask, body = pong[2:6], pong[6:]
    assert pong[:2] == bytes([0x8A, 0x82])
    assert bytes(value ^ mask[index % 4] for index, value in enumerate(body)) == b"hi"


@pytest.mark.parametrize(
    "data",
    [
        _frame(b"", length=MAX_FRAME_BYTES + 1),  # refused from its header, before any payload
        _frame(b"part", fin=False),
        bytes([0xC1, 1]) + b"x",  # extension bit
        bytes([0x81, 0x81]) + b"\0\0\0\0x",  # masked by the server
        _frame(b"", 0x8),
        _frame(b"x", 0x3),
        _frame(b"x" * 200, 0x9),
        _frame(b"\xff\xfe"),
    ],
)
def test_an_untrusted_frame_ends_the_stream(pair, data: bytes) -> None:
    stream, server = pair
    server.sendall(data)

    with pytest.raises((ProgressStreamError, UnicodeDecodeError)):
        for _ in range(1000):
            stream.read_messages()
            threading.Event().wait(0.005)


def test_a_dropped_connection_ends_the_stream(pair) -> None:
    stream, server = pair
    server.close()

    with pytest.raises((ProgressStreamError, ConnectionError)):
        _read(stream, 1)


def _handshake_server(accept: str | None, then: bytes = b""):
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(5)
    requests: list[bytes] = []

    def serve() -> None:
        connection, _ = listener.accept()
        with connection:
            connection.settimeout(5)
            request = b""
            while b"\r\n\r\n" not in request:
                request += connection.recv(4096)
            requests.append(request)
            lines = request.decode().split("\r\n")
            key = next(line.split(": ", 1)[1] for line in lines if "WebSocket-Key" in line)
            digest = hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
            value = accept or base64.b64encode(digest).decode()
            head = f"HTTP/1.1 101 Switching\r\nSec-WebSocket-Accept: {value}\r\n\r\n"
            connection.sendall(head.encode() + then)
            connection.recv(1)  # held open until the client closes

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return listener, thread, requests


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_the_client_connects_to_a_loopback_comfy_with_its_client_id(host: str) -> None:
    listener, thread, requests = _handshake_server(None, _frame(b"hello"))
    with listener:
        base = f"http://{host}:{listener.getsockname()[1]}"
        stream = ComfyApiClient(base_url=base).open_progress_socket("job 1&x=2")
        assert stream is not None
        assert _read(stream, 1) == ["hello"]
        stream.close()
        thread.join(5)

    assert requests[0].startswith(b"GET /ws?clientId=job%201%26x%3D2 HTTP/1.1\r\n")


def test_a_wrong_handshake_or_nothing_listening_gives_no_socket() -> None:
    listener, thread, _ = _handshake_server("wrong")
    with listener:
        port = listener.getsockname()[1]
        assert ComfyApiClient(base_url=f"http://127.0.0.1:{port}").open_progress_socket("j") is None
        thread.join(5)

    assert ComfyApiClient(base_url=f"http://127.0.0.1:{port}").open_progress_socket("j") is None


@pytest.mark.parametrize(
    "base_url",
    [
        "http://192.168.1.20:8188",
        "http://example.com:8188",
        "http://0.0.0.0:8188",
        "https://127.0.0.1:8188",
        "http://127.0.0.1@example.com:8188",
        "http://user:secret@127.0.0.1:8188",
        "ws://127.0.0.1:8188",
    ],
)
def test_no_socket_is_opened_to_anything_but_a_loopback_http_comfy(
    monkeypatch, base_url: str
) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a connection was attempted")

    monkeypatch.setattr("src.video.comfy_progress.socket.create_connection", refuse)

    with pytest.raises(ValueError):
        ComfyProgressStream.connect(base_url, "job")


# --- the wait loop --------------------------------------------------------------------------


def test_the_wait_shows_the_phase_then_the_counter_after_a_drop(monkeypatch) -> None:
    clock = _Clock()
    harness = _Harness(monkeypatch, clock)
    # One batch a poll, one poll a second; the socket drops at 12 s.
    stream = _Stream(
        [_executing("2")],
        [],
        [],
        [],
        [],
        [_progress(1, 4)],
        [_progress(2, 4)],
        [],
        [],
        [],
        [],
        [],
        ConnectionResetError("dropped"),
    )
    backend = ComfyWorkflowVideoBackend(history_poll_interval=1.0)

    entry = backend._wait_for_history_entry(
        _FakeComfy(clock, done_at=20.0),
        prompt_id=PROMPT_ID,
        report_liveness=backend._liveness_reporter(harness.pipeline, harness.request),
        progress=_tracker(stream, clock),
        timeout=600.0,
    )

    assert entry["status"]["completed"] and stream.closed
    details = [emission["stage_detail"] for emission in harness.emissions]
    assert details == [
        "loading models (0s)",
        "sampling 1/4 (5s)",
        "sampling 2/4 (10s)",
        "comfy executing (15s)",
        "saving (20s)",
    ]
    assert [(e["current_step"], e["total_steps"]) for e in harness.emissions[1:4]] == [
        (1, 4),
        (2, 4),
        (0, 0),
    ]
    assert harness.emissions[2]["eta_seconds"] is not None
    assert harness.emissions[3]["eta_seconds"] is None  # a dropped socket leaves no stale ETA


def test_a_finished_history_wins_over_whatever_the_socket_says(monkeypatch) -> None:
    clock = _Clock()
    harness = _Harness(monkeypatch, clock)
    comfy = _FakeComfy(clock, mode="failed")
    backend = ComfyWorkflowVideoBackend(history_poll_interval=1.0)

    with pytest.raises(RuntimeError):
        backend._wait_for_history_entry(
            comfy,
            prompt_id=PROMPT_ID,
            report_liveness=backend._liveness_reporter(harness.pipeline, harness.request),
            progress=_tracker(_Stream([_executing(None)]), clock),
            timeout=600.0,
        )


def test_preparation_phases_name_the_job_and_a_failing_status_line_is_ignored() -> None:
    sent: list[dict[str, Any]] = []
    request = SimpleNamespace(job_id="job-1", stage_name="video_workflow")
    emit = ComfyWorkflowVideoBackend._emit_phase
    emit(SimpleNamespace(_emit_status_update=sent.append), request, "probing")
    assert sent[0]["stage_detail"] == "probing" and sent[0]["eta_seconds"] is None

    def broken(_status: dict[str, Any]) -> None:
        raise RuntimeError("no status line")

    emit(SimpleNamespace(_emit_status_update=broken), request, "probing")
    emit(SimpleNamespace(), request, "probing")
