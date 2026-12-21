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

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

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

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "total_seconds": self.total_seconds,
            "load_seconds": self.load_seconds,
            "sampling_seconds": {name: seconds for name, seconds in self.sampling_seconds},
            "decode_seconds": self.decode_seconds,
            "finishing_seconds": self.finishing_seconds,
            "cold_warm": self.cold_warm,
            "cached_node_count": self.cached_node_count,
            "reasons": dict(self.reasons),
        }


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


def build_video_stage_timings(history_entry: Mapping[str, Any] | None) -> VideoStageTimings:
    """Build the record from one history entry.  Never raises; never touches the network."""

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
    per_expert: dict[str, float | None] = {label: None for label in labels.values()}
    if len(events) >= 2 and end is not None and graph:
        events.sort(key=lambda e: e[0])
        sums: dict[str, float] = {}
        for i, (stamp, node) in enumerate(events):
            until = events[i + 1][0] if i + 1 < len(events) else end
            if until < stamp:
                continue
            seconds = (until - stamp) / 1000.0
            if node in labels:
                per_expert[labels[node]] = per_expert[labels[node]] or 0.0
                per_expert[labels[node]] += seconds
                continue
            stage = stage_of_class(str((graph.get(node) or {}).get("class_type") or ""))
            if stage:
                sums[stage] = sums.get(stage, 0.0) + seconds
        # A stage with no executed node (all cached) is 0.0, not None: the events cover the whole run.
        load = round(sums.get(STAGE_LOAD, 0.0), 3)
        decode = round(sums.get(STAGE_DECODE, 0.0), 3)
        finishing = round(sums.get(STAGE_FINISHING, 0.0), 3)
        per_expert = {k: (None if v is None else round(v, 3)) for k, v in per_expert.items()}
    else:
        why = "history has no per-node timestamps (only execution_start/cached/success)"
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
    )


def stage_timings_provenance(history_entry: Mapping[str, Any] | None) -> dict[str, Any]:
    """The provenance fragment the backend writes next to the other video provenance."""

    return {METADATA_KEY: build_video_stage_timings(history_entry).to_dict()}
