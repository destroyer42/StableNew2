"""VIDEO-13-CONTROLS: the PC finish panel and the phone's Make clip ask build the same job fields.

Defaults stay exactly as they were: nothing chosen adds no key, smoothing on is still ``{"enabled": True}``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.app.phone_control import clip_sets, clips
from src.gui.views.video_workflow_finish_panel_v2 import FinishOptionsPanel
from src.video.clip_finishing import normalize_finishing
from src.video.finishing_controls import (
    DIRECTION_AUTO,
    DIRECTION_CHOICES,
    NUMBER_KNOBS,
    SMOOTH_FACTOR_CHOICES,
    SMOOTH_METHOD_CHOICES,
    UPSCALE_CHOICES,
    controls_form_fields,
    finishing_block,
    interpolation_block,
)
from src.video.video_interpolation import normalize_interpolation_request
from tests.app.test_phone_control_clips import Env

ROOT = Path(__file__).resolve().parents[2]
CLIPS_JS = ROOT / "services/review_gateway/review_gateway/static/features/clips"

CASES = [
    {},
    {"smooth_method": "film"},
    {"smooth_factor": "4"},
    {"smooth_method": "film", "smooth_factor": "2"},
    {"upscale": "seedvr2"},
    {"upscale": "relayvsr"},
    {"deflicker": True},
    {"smooth": False, "smooth_method": "film", "upscale": "relayvsr", "deflicker": True},
    {"smooth_method": "film", "smooth_factor": "4", "upscale": "relayvsr", "deflicker": True},
    {"upscale": "relayvsr", "upscale_detail": 0.5},
    {"deflicker": True, "deflicker_strength": 4.5},
    {"deflicker": True, "deflicker_direction": "forward", "deflicker_threshold": 0.3},
    {
        "upscale": "relayvsr",
        "upscale_detail": 0.25,
        "deflicker": True,
        "deflicker_strength": 2,
        "deflicker_direction": "bidirectional",
        "deflicker_threshold": 0,
    },
    {"deflicker_strength": 9, "upscale_detail": 0.5},  # knobs of passes that are off write nothing
]
_KNOB_KEYS = (
    "upscale_detail",
    "deflicker_strength",
    "deflicker_threshold",
    "deflicker_direction",
)


def _panel_fields(panel: FinishOptionsPanel, case: dict[str, Any]) -> dict[str, Any]:
    """What the PC tab sends for the panel set as ``case`` says (the tab adds ``interpolation`` only when smoothing)."""

    labels = {
        "upscale": dict(UPSCALE_CHOICES),
        "smooth_method": dict(SMOOTH_METHOD_CHOICES),
        "smooth_factor": dict(SMOOTH_FACTOR_CHOICES),
    }
    upscale = case.get("upscale", "off")
    panel.upscale_var.set(upscale != "off")
    if upscale != "off":
        panel.upscale_method_var.set(labels["upscale"][upscale])
    panel.deflicker_var.set(bool(case.get("deflicker")))
    panel.smooth_method_var.set(labels["smooth_method"][case.get("smooth_method", "rife")])
    panel.smooth_factor_var.set(labels["smooth_factor"][case.get("smooth_factor", "auto")])
    for key in _KNOB_KEYS[:3]:
        panel.knob_vars[key].set("" if key not in case else str(case[key]))
    panel.direction_var.set(
        dict(DIRECTION_CHOICES)[case.get("deflicker_direction", DIRECTION_AUTO)]
    )
    fields: dict[str, Any] = {}
    interpolation = panel.interpolation_value(case.get("smooth", True))
    if interpolation is not None:
        fields["interpolation"] = interpolation
    if panel.value() is not None:
        fields["finishing"] = panel.value()
    return fields


def test_defaults_build_the_fields_they_always_did() -> None:
    assert controls_form_fields() == {"interpolation": {"enabled": True}}
    assert controls_form_fields(smooth=False) == {}
    assert finishing_block() is None
    assert finishing_block("seedvr2") == {"upscale": True}  # no method named: SeedVR2, as before


def test_the_job_reads_what_the_controls_write() -> None:
    fields = controls_form_fields(
        smooth_method="film",
        smooth_factor="4",
        upscale="relayvsr",
        deflicker=True,
        knobs={"upscale_detail": 0.5, "deflicker_strength": 2, "deflicker_direction": "forward"},
    )
    smoothing = normalize_interpolation_request(fields["interpolation"])
    assert (smoothing.method, smoothing.multiplier) == ("film", 4)
    request = normalize_finishing(fields["finishing"])
    assert (request.upscale, request.upscale_method, request.deflicker) == (True, "relayvsr", True)
    assert request.upscale_detail == 0.5
    assert dict(request.deflicker_knobs) == {"strength": 2.0, "direction": "forward"}


@pytest.mark.parametrize("value", ["3", "8", "x"])
def test_a_factor_the_job_would_refuse_is_refused_here(value: str) -> None:
    with pytest.raises(ValueError):
        interpolation_block(True, "rife", value)


def test_an_unknown_method_is_refused() -> None:
    with pytest.raises(ValueError):
        interpolation_block(True, "svd", "auto")
    with pytest.raises(ValueError):
        finishing_block("magic")


@pytest.mark.parametrize(
    "case", CASES, ids=lambda case: ",".join(f"{k}={v}" for k, v in case.items()) or "defaults"
)
def test_the_pc_panel_builds_the_same_fields_as_the_shared_function(tk_root, case) -> None:
    panel = FinishOptionsPanel(tk_root, on_change=lambda: None)
    expected = controls_form_fields(
        smooth=case.get("smooth", True),
        smooth_method=case.get("smooth_method", "rife"),
        smooth_factor=case.get("smooth_factor", "auto"),
        upscale=case.get("upscale", "off"),
        deflicker=bool(case.get("deflicker")),
        knobs={key: case[key] for key in _KNOB_KEYS if key in case},
    )
    assert _panel_fields(panel, case) == expected


@pytest.mark.parametrize(
    "case", CASES, ids=lambda case: ",".join(f"{k}={v}" for k, v in case.items()) or "defaults"
)
def test_the_phone_ask_builds_the_same_fields_as_the_pc_panel(
    tk_root, tmp_path, monkeypatch, case
) -> None:
    seen: list[dict[str, Any]] = []
    real = clips.build_phone_clip

    def spy(root, path, digest, spec, form, **kwargs):
        seen.append(form)
        return real(root, path, digest, spec, form, **kwargs)

    monkeypatch.setattr(clips, "build_phone_clip", spy)
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)
    env = Env(tmp_path)
    try:
        env.ask(
            "make_video", settings={"seed": 7, **case}
        )  # the experimental passes may be refused later: the form is what counts
    finally:
        env.close()
    assert seen, "the ask never built a job form"
    form = seen[0]
    pc = _panel_fields(FinishOptionsPanel(tk_root, on_change=lambda: None), case)
    assert {k: form.get(k) for k in ("interpolation", "finishing")} == {
        "interpolation": pc.get("interpolation"),
        "finishing": pc.get("finishing"),
    }


def test_the_phone_set_lists_the_four_controls_with_the_shared_defaults() -> None:
    entries = {item["key"]: item for item in clip_sets.finishing_entries()}
    assert set(entries) == {
        "smooth_method",
        "smooth_factor",
        "upscale",
        "deflicker",
        "deflicker_direction",
        *_KNOB_KEYS[:3],
    }
    for key, _label, low, high, step, _default in NUMBER_KNOBS:
        assert (entries[key]["min"], entries[key]["max"], entries[key]["step"]) == (low, high, step)
        assert "default" not in entries[key]  # blank: the pass's own value
    assert [c["id"] for c in entries["deflicker_direction"]["choices"]] == [
        k for k, _ in DIRECTION_CHOICES
    ]
    assert entries["deflicker_direction"]["default"] == DIRECTION_AUTO
    for key, table in (
        ("smooth_method", SMOOTH_METHOD_CHOICES),
        ("smooth_factor", SMOOTH_FACTOR_CHOICES),
        ("upscale", UPSCALE_CHOICES),
    ):
        assert [choice["id"] for choice in entries[key]["choices"]] == [k for k, _ in table]
        assert entries[key]["default"] == table[0][0]
    assert entries["deflicker"]["default"] is False


def test_the_phone_sheet_lists_match_the_python_tables() -> None:
    text = (CLIPS_JS / "finishing.js").read_text(encoding="utf-8")
    for key, label, low, high, step, default in NUMBER_KNOBS:
        assert f'["{key}", "{label}", {low:g}, {high:g}, {step:g}, {default:g}]' in text
    for table in (SMOOTH_METHOD_CHOICES, SMOOTH_FACTOR_CHOICES, UPSCALE_CHOICES, DIRECTION_CHOICES):
        for key, label in table:
            assert f'["{key}", "{label}"]' in text


def test_a_saved_form_restores_the_panel(tk_root) -> None:
    panel = FinishOptionsPanel(tk_root, on_change=lambda: None)
    fields = controls_form_fields(
        smooth_method="film",
        smooth_factor="4",
        upscale="relayvsr",
        deflicker=True,
        knobs={"upscale_detail": 0.5, "deflicker_strength": 2, "deflicker_direction": "forward"},
    )
    panel.restore(fields["finishing"], fields["interpolation"])
    assert (panel.upscale_choice(), panel.smooth_method(), panel.smooth_factor()) == (
        "relayvsr",
        "film",
        "4",
    )
    assert panel.deflicker_var.get() is True
    assert panel.value() == fields["finishing"]
    assert panel.value()["deflicker_direction"] == "forward"
    panel.restore(None)
    assert panel.value() is None and panel.interpolation_value(True) == {"enabled": True}


def test_typed_text_out_of_range_reaches_the_job_check_as_typed(tk_root) -> None:
    panel = FinishOptionsPanel(tk_root, on_change=lambda: None)
    panel.deflicker_var.set(True)
    panel.knob_vars["deflicker_threshold"].set("5")
    block = panel.value()
    assert block is not None and block["deflicker_threshold"] == "5"
    with pytest.raises(ValueError):
        normalize_finishing(block)
