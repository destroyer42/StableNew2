"""Video time by stage, derived only from the ComfyUI ``/history/<prompt_id>`` entry the backend already fetched.

No request is made here.  The record is typed and versioned (``video_stage_timings.v1``).  A piece the history does
not carry is ``None`` with a reason in ``reasons``; nothing is estimated.

What a stock ComfyUI history entry holds: ``prompt`` (the graph), ``status.messages`` with ``execution_start``,
``execution_cached`` (node ids it skipped) and ``execution_success`` (each with a millisecond ``timestamp``).  It has
no per-node durations, so per-stage seconds are only filled when the entry also carries per-node ``executing``
events (``{"node": id, "timestamp": ms}``), as the websocket sends them; otherwise the stage seconds are ``None``
and the total plus the cold/warm evidence are still recorded.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "video_stage_timings.v1"
METADATA_KEY = "video_stage_timings"

STAGE_LOAD = "load"
STAGE_SAMPLING = "sampling"
STAGE_DECODE = "decode"
STAGE_FINISHING = "finishing"

# The one table: node class -> stage.  A class matched by neither the table nor a loader rule is "other" and its time
# is not attributed to any stage.
NODE_STAGE_MAP: dict[str, str] = {
    "KSampler": STAGE_SAMPLING,
    "KSamplerAdvanced": STAGE_SAMPLING,
    "SamplerCustom": STAGE_SAMPLING,
    "SamplerCustomAdvanced": STAGE_SAMPLING,
    "VAEDecode": STAGE_DECODE,
    "VAEDecodeTiled": STAGE_DECODE,
    "SaveImage": STAGE_FINISHING,
    "SaveVideo": STAGE_FINISHING,
    "CreateVideo": STAGE_FINISHING,
    "VHS_VideoCombine": STAGE_FINISHING,
    "SaveWEBM": STAGE_FINISHING,
    "SeedVR2TemporalChunk": STAGE_FINISHING,
    "RIFE VFI": STAGE_FINISHING,
    "ImageUpscaleWithModel": STAGE_FINISHING,
}
_SAMPLER_CLASSES = frozenset(c for c, s in NODE_STAGE_MAP.items() if s == STAGE_SAMPLING)

# Where the per-node times came from (``node_times_source``).  Both are optional additions to ``video_stage_timings.v1``:
# a reader of an older record sees neither key and treats the times as unknown, which they were.
SOURCE_HISTORY = "comfy_history"  # per-node ``executing`` events in the history entry (ComfyUI's own milliseconds)
SOURCE_SOCKET = "progress_socket"  # arrival times of the ``executing`` events on the progress socket (StableNew's clock)

COLD = "cold"
WARM = "warm"
PARTIAL = "partial"


def stage_of_class(class_type: str) -> str | None:
    """The stage a node class belongs to, or ``None``."""

    if class_type in NODE_STAGE_MAP:
        return NODE_STAGE_MAP[class_type]
    if "Loader" in class_type:
        return STAGE_LOAD
    return None


@dataclass(frozen=True)
class VideoStageTimings:
    schema: str = SCHEMA_VERSION
    total_seconds: float | None = None
    load_seconds: float | None = None
    # (expert label, seconds): "high_noise"/"low_noise" for a two-sampler graph, "single" for one sampler.
    sampling_seconds: tuple[tuple[str, float | None], ...] = ()
    decode_seconds: float | None = None
    finishing_seconds: float | None = None
    cold_warm: str | None = None
    cached_node_count: int | None = None
    # field name -> why it is None
    reasons: Mapping[str, str] = field(default_factory=dict)
    # Where load/sampling/decode/finishing came from, or None when they are unknown.  ``total_seconds`` is always
    # ComfyUI's own; the socket's times are on a different clock and are never added to it or subtracted from it.
    node_times_source: str | None = None
    # Socket times only: the longest wait between two reads of the socket that brought one of this prompt's node
    # events.  Each node boundary is therefore known to within about this much.
    node_times_resolution_seconds: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "total_seconds": self.total_seconds,
            "load_seconds": self.load_seconds,
            "sampling_seconds": dict(self.sampling_seconds),
            "decode_seconds": self.decode_seconds,
            "finishing_seconds": self.finishing_seconds,
            "cold_warm": self.cold_warm,
            "cached_node_count": self.cached_node_count,
            "reasons": dict(self.reasons),
            "node_times_source": self.node_times_source,
            "node_times_resolution_seconds": self.node_times_resolution_seconds,
        }


def video_stage_timings_from_dict(record: Mapping[str, Any]) -> VideoStageTimings:
    """Read a stored record, old or new: a key an older writer did not know is ``None``, an unknown key is ignored."""

    def seconds(key: str) -> float | None:
        value = record.get(key)
        return (
            None if isinstance(value, bool) or not isinstance(value, (int, float)) else float(value)
        )

    def text(key: str) -> str | None:
        value = record.get(key)
        return value if isinstance(value, str) else None

    sampling = record.get("sampling_seconds")
    reasons = record.get("reasons")
    count = record.get("cached_node_count")
    return VideoStageTimings(
        schema=text("schema") or SCHEMA_VERSION,
        total_seconds=seconds("total_seconds"),
        load_seconds=seconds("load_seconds"),
        sampling_seconds=tuple(
            (str(k), None if isinstance(v, bool) or not isinstance(v, (int, float)) else float(v))
            for k, v in (sampling.items() if isinstance(sampling, Mapping) else ())
        ),
        decode_seconds=seconds("decode_seconds"),
        finishing_seconds=seconds("finishing_seconds"),
        cold_warm=text("cold_warm"),
        cached_node_count=count if isinstance(count, int) and not isinstance(count, bool) else None,
        reasons={
            str(k): str(v) for k, v in (reasons.items() if isinstance(reasons, Mapping) else ())
        },
        node_times_source=text("node_times_source"),
        node_times_resolution_seconds=seconds("node_times_resolution_seconds"),
    )


@dataclass(frozen=True)
class NodeArrivals:
    """When each of one prompt's ``executing`` events reached StableNew on the progress socket.

    All times are seconds on one local monotonic clock.  ``problem`` says why the capture cannot be trusted at all
    (socket never opened, dropped, a message that could not be read, the start of the prompt never seen); the per-node
    times are then not used.  ``ended_at`` is when the prompt's own end arrived; without it the last node has no end.
    """

    events: tuple[tuple[str, float], ...] = ()
    started_at: float | None = None
    ended_at: float | None = None
    cached: frozenset[str] | None = None
    resolution_seconds: float | None = None
    problem: str | None = None

    @classmethod
    def unavailable(cls, reason: str) -> NodeArrivals:
        return cls(problem=reason)


def _graph(entry: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    prompt = entry.get("prompt")
    if isinstance(prompt, (list, tuple)) and len(prompt) >= 3:
        prompt = prompt[2]
    if not isinstance(prompt, Mapping):
        return {}
    return {str(k): v for k, v in prompt.items() if isinstance(v, Mapping)}


def _messages(entry: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    status = entry.get("status")
    raw = status.get("messages") if isinstance(status, Mapping) else None
    out: list[tuple[str, Mapping[str, Any]]] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, (list, tuple)) and len(item) == 2 and isinstance(item[1], Mapping):
                out.append((str(item[0]), item[1]))
    return out


def _ts(data: Mapping[str, Any]) -> float | None:
    value = data.get("timestamp")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return float(value)


def _expert_labels(graph: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    samplers = [(nid, n) for nid, n in graph.items() if n.get("class_type") in _SAMPLER_CLASSES]

    def start(item: tuple[str, Mapping[str, Any]]) -> tuple[int, str]:
        inputs = item[1].get("inputs")
        raw = inputs.get("start_at_step") if isinstance(inputs, Mapping) else None
        return (raw if isinstance(raw, int) and not isinstance(raw, bool) else 0, item[0])

    samplers.sort(key=start)
    if len(samplers) == 1:
        return {samplers[0][0]: "single"}
    if len(samplers) == 2:
        return {samplers[0][0]: "high_noise", samplers[1][0]: "low_noise"}
    return {nid: f"pass_{i + 1}" for i, (nid, _) in enumerate(samplers)}


def build_video_stage_timings(
    history_entry: Mapping[str, Any] | None, node_arrivals: NodeArrivals | None = None
) -> VideoStageTimings:
    """Build the record from one history entry (and, when the history has no per-node times, the socket arrivals).

    Never raises; never touches the network.
    """

    reasons: dict[str, str] = {}
    if not isinstance(history_entry, Mapping):
        return VideoStageTimings(reasons={"all": "no history entry"})
    graph = _graph(history_entry)
    messages = _messages(history_entry)

    start = end = None
    cached: set[str] | None = None
    events: list[tuple[float, str]] = []
    for kind, data in messages:
        if kind == "execution_start":
            start = _ts(data)
        elif kind in ("execution_success", "execution_error", "execution_interrupted"):
            end = _ts(data)
        elif kind == "execution_cached":
            nodes = data.get("nodes")
            cached = {str(n) for n in nodes} if isinstance(nodes, (list, tuple)) else set()
        elif kind == "executing" and data.get("node") is not None:
            stamp = _ts(data)
            if stamp is not None:
                events.append((stamp, str(data["node"])))

    total = None
    if start is None or end is None or end < start:
        reasons["total_seconds"] = (
            "history has no usable execution_start/execution_success timestamps"
        )
    else:
        total = round((end - start) / 1000.0, 3)

    # cold / warm: were the model-loading nodes skipped because Comfy had their output cached?
    cold_warm = None
    cached_count = None if cached is None else len(cached)
    loaders = [
        nid for nid, n in graph.items() if stage_of_class(str(n.get("class_type"))) == STAGE_LOAD
    ]
    if cached is None:
        reasons["cold_warm"] = "history has no execution_cached message"
    elif not loaders:
        reasons["cold_warm"] = "graph has no loader nodes"
    else:
        hit = sum(1 for nid in loaders if nid in cached)
        cold_warm = WARM if hit == len(loaders) else COLD if hit == 0 else PARTIAL

    labels = _expert_labels(graph)
    load = decode = finishing = None
    per_expert: dict[str, float | None] = dict.fromkeys(labels.values())
    source: str | None = None
    resolution: float | None = None
    if len(events) >= 2 and end is not None and graph:
        source = SOURCE_HISTORY
        events.sort(key=lambda e: e[0])
        sums: dict[str, float] = {}
        for i, (stamp, node) in enumerate(events):
            until = events[i + 1][0] if i + 1 < len(events) else end
            if until < stamp:
                continue
            seconds = (until - stamp) / 1000.0
            if node in labels:
                per_expert[labels[node]] = (per_expert[labels[node]] or 0.0) + seconds
                continue
            stage = stage_of_class(str((graph.get(node) or {}).get("class_type") or ""))
            if stage:
                sums[stage] = sums.get(stage, 0.0) + seconds
        # A stage with no executed node (all cached) is 0.0, not None: the events cover the whole run.
        load = round(sums.get(STAGE_LOAD, 0.0), 3)
        decode = round(sums.get(STAGE_DECODE, 0.0), 3)
        finishing = round(sums.get(STAGE_FINISHING, 0.0), 3)
        per_expert = {k: (None if v is None else round(v, 3)) for k, v in per_expert.items()}
    elif node_arrivals is not None and graph:
        try:
            socket_times = _stage_seconds_from_arrivals(
                graph, labels, node_arrivals, _history_cached(messages), history_entry
            )
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
        ) as exc:  # the job never depends on this
            logger.warning("Node times from the progress socket could not be worked out: %s", exc)
            socket_times = _SocketTimes.none(
                "node times from the progress socket could not be worked out"
            )
        load, decode, finishing = socket_times.load, socket_times.decode, socket_times.finishing
        per_expert = {**per_expert, **socket_times.experts}
        reasons.update(socket_times.reasons)
        if socket_times.used:
            source = SOURCE_SOCKET
            resolution = node_arrivals.resolution_seconds
    else:
        why = "history has no per-node timestamps (only execution_start/cached/success)"
        if node_arrivals is None and graph:
            why += "; no progress socket was read (it opens only for a job with a status line, and only if ComfyUI offers one)"
        for name in ("load_seconds", "decode_seconds", "finishing_seconds"):
            reasons[name] = why
        reasons["sampling_seconds"] = why
    if not labels:
        reasons.setdefault("sampling_seconds", "graph has no sampler node")

    return VideoStageTimings(
        total_seconds=total,
        load_seconds=load,
        sampling_seconds=tuple(per_expert.items()),
        decode_seconds=decode,
        finishing_seconds=finishing,
        cold_warm=cold_warm,
        cached_node_count=cached_count,
        reasons=reasons,
        node_times_source=source,
        node_times_resolution_seconds=resolution,
    )


@dataclass
class _SocketTimes:
    load: float | None = None
    decode: float | None = None
    finishing: float | None = None
    experts: dict[str, float | None] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    used: bool = False

    @classmethod
    def none(cls, why: str, labels: Mapping[str, str] | None = None) -> _SocketTimes:
        reasons = dict.fromkeys(
            ("load_seconds", "decode_seconds", "finishing_seconds", "sampling_seconds"), why
        )
        return cls(experts=dict.fromkeys((labels or {}).values()), reasons=reasons)


def _history_cached(messages: list[tuple[str, Mapping[str, Any]]]) -> frozenset[str] | None:
    for kind, data in messages:
        if kind == "execution_cached":
            nodes = data.get("nodes")
            return (
                frozenset(str(n) for n in nodes)
                if isinstance(nodes, (list, tuple))
                else frozenset()
            )
    return None


def _stage_seconds_from_arrivals(
    graph: Mapping[str, Mapping[str, Any]],
    labels: Mapping[str, str],
    arrivals: NodeArrivals,
    history_cached: frozenset[str] | None,
    history_entry: Mapping[str, Any],
) -> _SocketTimes:
    """Stage seconds from the arrival times alone, or ``None`` fields with the reason.  One clock throughout.

    A node's time runs from its own ``executing`` arrival to the next node's (or to the prompt's end).  A node ComfyUI
    cached sends no event and costs nothing, so a stage whose nodes were all cached is 0.0, as with history events.
    """

    if arrivals.problem:
        return _SocketTimes.none(f"progress socket: {arrivals.problem}", labels)
    if arrivals.started_at is None:
        return _SocketTimes.none("progress socket: the start of this prompt was never seen", labels)
    events = list(arrivals.events)
    if not events:
        return _SocketTimes.none(
            "progress socket: no node of this prompt was seen executing", labels
        )
    # Events missed on a live socket would silently shrink a stage: every output node of the finished prompt must have
    # been seen executing or be listed as cached.
    cached = set(arrivals.cached or ()) | set(history_cached or ())
    seen = {node for node, _ in events}
    outputs = history_entry.get("outputs")
    missing = sorted(
        str(node)
        for node in (outputs if isinstance(outputs, Mapping) else ())
        if str(node) not in seen | cached
    )
    if missing:
        return _SocketTimes.none(
            f"progress socket: no event for output node(s) {', '.join(missing)}; events were missed",
            labels,
        )

    result = _SocketTimes(experts=dict.fromkeys(labels.values()), used=True)
    sums: dict[str, float] = {}
    open_expert: str | None = (
        None  # the last node's expert label or stage, when it never saw its end
    )
    open_stage: str | None = None
    for i, (node, stamp) in enumerate(events):
        expert = labels.get(node)
        stage = (
            None if expert else stage_of_class(str((graph.get(node) or {}).get("class_type") or ""))
        )
        until = events[i + 1][1] if i + 1 < len(events) else arrivals.ended_at
        if until is None:
            open_expert, open_stage = expert, stage
            continue
        if until < stamp:
            raise ValueError("socket arrivals are not in time order")
        if expert:
            result.experts[expert] = (result.experts[expert] or 0.0) + (until - stamp)
        elif stage:
            sums[stage] = sums.get(stage, 0.0) + (until - stamp)
    result.load = round(sums.get(STAGE_LOAD, 0.0), 3)
    result.decode = round(sums.get(STAGE_DECODE, 0.0), 3)
    result.finishing = round(sums.get(STAGE_FINISHING, 0.0), 3)
    result.experts = {k: (None if v is None else round(v, 3)) for k, v in result.experts.items()}
    # No end for the last node: only the stage it belongs to is unknown; the rest stands on its arrivals.
    why = "progress socket: the end of the prompt never arrived, so the last node has no end time"
    if open_expert is not None:
        result.experts[open_expert] = None
        result.reasons["sampling_seconds"] = why
    elif open_stage is not None:
        name = {STAGE_LOAD: "load", STAGE_DECODE: "decode", STAGE_FINISHING: "finishing"}.get(
            open_stage
        )
        if name is not None:
            setattr(result, name, None)
            result.reasons[f"{name}_seconds"] = why
    return result


def stage_timings_provenance(
    history_entry: Mapping[str, Any] | None, node_arrivals: NodeArrivals | None = None
) -> dict[str, Any]:
    """The provenance fragment the backend writes next to the other video provenance."""

    return {METADATA_KEY: build_video_stage_timings(history_entry, node_arrivals).to_dict()}
