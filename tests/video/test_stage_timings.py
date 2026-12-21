"""MATRIX-M5: stage timings from an already-fetched ComfyUI history entry (hermetic, no network)."""

from __future__ import annotations

import dataclasses
import json

import pytest

from src.video.stage_timings import (
    METADATA_KEY,
    SCHEMA_VERSION,
    VideoStageTimings,
    build_video_stage_timings,
    stage_of_class,
)


def _n(cls, **inputs):
    return {"class_type": cls, "inputs": inputs}


def _a14b_graph():
    return {
        "5": _n("UNETLoader"),
        "6": _n("UNETLoader"),
        "8": _n("VAELoader"),
        "13": _n("KSamplerAdvanced", add_noise="enable", start_at_step=0, end_at_step=2),
        "14": _n("KSamplerAdvanced", add_noise="disable", start_at_step=2, end_at_step=4),
        "15": _n("VAEDecode"),
        "16": _n("SaveImage"),
    }


def _entry(graph, *, start=1_000, end=61_000, cached=(), events=None, drop=()):
    messages = [
        ["execution_start", {"prompt_id": "p", "timestamp": start}],
        ["execution_cached", {"nodes": list(cached), "prompt_id": "p", "timestamp": start}],
    ]
    for stamp, node in events or []:
        messages.append(["executing", {"node": node, "timestamp": stamp}])
    messages.append(["execution_success", {"prompt_id": "p", "timestamp": end}])
    messages = [m for m in messages if m[0] not in drop]
    return {
        "prompt": [1, "p", graph, {}, ["16"]],
        "outputs": {"16": {"images": []}},
        "status": {"status_str": "success", "completed": True, "messages": messages},
    }


A14B_COLD_EVENTS = [
    (1_000, "5"), (6_000, "6"), (9_000, "8"), (11_000, "13"),
    (31_000, "14"), (51_000, "15"), (57_000, "16"),
]  # fmt: skip


def test_a14b_cold_stage_seconds_per_expert():
    t = build_video_stage_timings(_entry(_a14b_graph(), events=A14B_COLD_EVENTS))
    assert t.total_seconds == 60.0
    assert t.load_seconds == 10.0
    assert dict(t.sampling_seconds) == {"high_noise": 20.0, "low_noise": 20.0}
    assert t.decode_seconds == 6.0
    assert t.finishing_seconds == 4.0
    assert t.cold_warm == "cold"
    assert t.reasons == {}


def test_a14b_warm_when_loaders_cached():
    events = [(1_000, "13"), (11_000, "14"), (21_000, "15"), (23_000, "16")]
    entry = _entry(_a14b_graph(), end=25_000, cached=["5", "6", "8"], events=events)
    t = build_video_stage_timings(entry)
    assert t.cold_warm == "warm"
    assert t.load_seconds == 0.0
    assert t.cached_node_count == 3
    assert dict(t.sampling_seconds) == {"high_noise": 10.0, "low_noise": 10.0}


def test_partial_cache_is_reported_as_partial():
    t = build_video_stage_timings(_entry(_a14b_graph(), cached=["5"]))
    assert t.cold_warm == "partial"


def test_real_history_shape_has_no_node_times_so_stages_are_none_with_reasons():
    t = build_video_stage_timings(_entry(_a14b_graph(), cached=["5", "6", "8"]))
    assert t.total_seconds == 60.0 and t.cold_warm == "warm"
    assert t.load_seconds is None and t.decode_seconds is None and t.finishing_seconds is None
    assert dict(t.sampling_seconds) == {"high_noise": None, "low_noise": None}
    assert "per-node timestamps" in t.reasons["load_seconds"]
    assert "per-node timestamps" in t.reasons["sampling_seconds"]


def test_5b_single_expert():
    graph = {
        "1": _n("UNETLoader"),
        "2": _n("VAELoader"),
        "3": _n("KSampler"),
        "4": _n("VAEDecode"),
        "5": _n("SaveImage"),
    }
    events = [(0, "1"), (4_000, "3"), (14_000, "4"), (16_000, "5")]
    t = build_video_stage_timings(_entry(graph, start=0, end=17_000, events=events))
    assert dict(t.sampling_seconds) == {"single": 10.0}
    assert t.load_seconds == 4.0
    assert t.cold_warm == "cold"


def test_ltx_graph_uses_custom_sampler_and_video_save():
    graph = {
        "1": _n("CheckpointLoaderSimple"),
        "2": _n("SamplerCustomAdvanced"),
        "3": _n("VAEDecode"),
        "4": _n("CreateVideo"),
        "5": _n("SaveVideo"),
    }
    events = [(0, "1"), (3_000, "2"), (13_000, "3"), (14_000, "4"), (15_000, "5")]
    t = build_video_stage_timings(_entry(graph, start=0, end=16_000, events=events))
    assert dict(t.sampling_seconds) == {"single": 10.0}
    assert t.finishing_seconds == 2.0


def test_missing_timestamps_are_none_with_reason_never_guessed():
    entry = _entry(_a14b_graph(), drop=("execution_start", "execution_cached"))
    t = build_video_stage_timings(entry)
    assert t.total_seconds is None and "total_seconds" in t.reasons
    assert t.cold_warm is None and "cold_warm" in t.reasons
    assert t.cached_node_count is None


@pytest.mark.parametrize(
    "bad", [None, {}, {"status": "x"}, {"prompt": 3, "status": {"messages": 5}}]
)
def test_malformed_entries_never_raise(bad):
    t = build_video_stage_timings(bad)
    assert t.total_seconds is None and t.cold_warm is None


def test_record_is_frozen_versioned_and_json_serialisable():
    t = build_video_stage_timings(_entry(_a14b_graph(), events=A14B_COLD_EVENTS))
    assert isinstance(t, VideoStageTimings)
    with pytest.raises(dataclasses.FrozenInstanceError):
        t.total_seconds = 1.0  # type: ignore[misc]
    payload = json.loads(json.dumps(t.to_dict()))
    assert payload["schema"] == SCHEMA_VERSION == "video_stage_timings.v1"
    assert METADATA_KEY == "video_stage_timings"
    assert payload["sampling_seconds"] == {"high_noise": 20.0, "low_noise": 20.0}


def test_stage_map():
    assert stage_of_class("KSamplerAdvanced") == "sampling"
    assert stage_of_class("UNETLoader") == "load"
    assert stage_of_class("VAEDecode") == "decode"
    assert stage_of_class("SaveVideo") == "finishing"
    assert stage_of_class("CLIPTextEncode") is None
