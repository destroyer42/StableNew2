"""CLIP-LENGTH-COST: the engines section carries each length's time, only to a gateway that takes it."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import clips
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import SectionPublisher

_BEFORE = {"clip_helpers", "clip_batch", "clip_motion", "clip_ltx_lora", "clip_end_picture"}


class _Stats:
    def clip_samples(self, workflow_id: str, version: str, size: Any = None):
        return [(81, 240.0)] * 3, False


def _engines(features: set[str], app: Any) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []
    client = SimpleNamespace(
        features=frozenset(features | {"catalog_sections"}),
        send_catalog_section=lambda _name, payload: sent.append(payload) or True,
    )
    SectionPublisher(clips.HANDLER.section_sources(ControlContext(app=app))).step(client, 0.0)
    [payload] = sent
    return payload["body"]["engines"]


def test_each_length_has_its_time() -> None:
    app = SimpleNamespace(duration_stats_service=_Stats())

    for entry in _engines(_BEFORE | {"clip_times"}, app):
        length = entry["length"]
        assert len(length["times"]) == len(length["presets_frames"])
        assert length["default_time"].startswith("about ")


@pytest.mark.parametrize(
    ("features", "stats"), [(_BEFORE, _Stats()), (_BEFORE | {"clip_times"}, None)]
)
def test_without_the_feature_or_history_the_lengths_are_unchanged(features, stats) -> None:
    for entry in _engines(features, SimpleNamespace(duration_stats_service=stats)):
        assert "times" not in entry["length"] and "default_time" not in entry["length"]
