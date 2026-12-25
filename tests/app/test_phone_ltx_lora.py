"""VIDEO-LORA-LTX25-PHONE on the PC: the LTX LoRA catalog in the ``engines`` section, Make Video with a LoRA, and the
refusals' reasons. Fakes only: the LoRA fit check is an injected resolver (no model file, ComfyUI or GPU)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import clip_ltx_lora, clips
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import SectionPublisher
from src.app.phone_control.sections_engines import engine_catalog, engines_section
from src.image_backends.forge_klein_lora import KleinLoraDecision, KleinLoraStatus
from src.pipeline.njr_core_v26 import thaw_json
from src.video import video_workflow_njr_builder as builder
from src.video.ltx25_loras import LTX_LORAS_KEY, ltx_lora_projection, resolve_ltx_loras
from tests.app.test_phone_control_clips import LTX_ID, STANDARD_ID, TICK, Env, _finished_clip, stage
from tests.helpers.review_gateway_fakes import validate_def

FITS = "style/ltx_look.safetensors"
WAN = "wan_style.safetensors"
ROWS = [
    {"name": FITS, "fits": True, "reason": ""},
    {"name": WAN, "fits": False, "reason": "its metadata names a different model ('Wan')"},
]


def _decide(name: str) -> KleinLoraDecision:
    if FITS.startswith(name):  # the registry is asked with the key, no extension
        return KleinLoraDecision(
            name, KleinLoraStatus.COMPATIBLE, "ok", "embedded_metadata:x", "LTX-2", "a" * 64
        )
    return KleinLoraDecision(
        name, KleinLoraStatus.INCOMPATIBLE, "its metadata names a different model ('Wan')"
    )


@pytest.fixture(autouse=True)
def _fakes(monkeypatch):
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)
    monkeypatch.setattr(clip_ltx_lora, "available_ltx_loras", lambda: ROWS)
    real = resolve_ltx_loras

    def fake(spec: Any, slots: Any, resolver: Any = None) -> Any:
        return real(spec, slots, _decide)

    monkeypatch.setattr(clip_ltx_lora, "resolve_ltx_loras", fake)
    monkeypatch.setattr(builder, "resolve_ltx_loras", fake)  # the builder checks the choice again


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    yield environment
    environment.close()


def _section(**options: Any) -> dict[str, Any]:
    body = dict(engines_section(**options).body)
    validate_def(body, "section_body_engines")
    return body


def test_the_section_publishes_the_catalog_only_when_asked() -> None:
    plain, asked = _section(helpers=True), _section(helpers=True, ltx_lora=True)

    assert "ltx_lora" not in plain
    assert all("ltx_lora" not in entry for entry in plain["engines"])
    projection = ltx_lora_projection(
        next(item.spec for item in engine_catalog().engines if item.spec.workflow_id == LTX_ID)
    )
    catalog = asked["ltx_lora"]
    assert {key: catalog[key] for key in projection} == projection
    assert catalog["loras"] == [FITS] and catalog["not_listed"] == 1 and catalog["step"] == 0.1
    takes = {entry["id"]: entry["ltx_lora"] for entry in asked["engines"]}
    assert takes[LTX_ID] and not takes[STANDARD_ID]


def test_an_unreadable_registry_leaves_the_list_empty_not_the_section(monkeypatch) -> None:
    def broken() -> list[dict[str, Any]]:
        raise OSError("no registry")

    found = clip_ltx_lora.catalog([item.spec for item in engine_catalog().engines], loader=broken)

    assert found is not None and found["loras"] == [] and found["not_listed"] == 0


@pytest.mark.parametrize(
    ("features", "offered"),
    [
        (("catalog_sections", "clip_helpers", "clip_batch", "clip_motion"), False),
        (("catalog_sections", "clip_helpers", "clip_batch", "clip_motion", "clip_ltx_lora"), True),
    ],
)
def test_only_a_gateway_that_takes_them_is_sent_the_lora_members(features, offered) -> None:
    sent: list[dict[str, Any]] = []
    client = SimpleNamespace(
        features=frozenset(features),
        send_catalog_section=lambda _name, payload: sent.append(payload) or True,
    )

    SectionPublisher(clips.HANDLER.section_sources(ControlContext())).step(client, 0.0)

    [payload] = sent  # an older gateway still gets its engines section, without the members
    assert ("ltx_lora" in payload["body"]) is offered
    assert payload["body"]["engines"]


@pytest.mark.parametrize(
    ("asked", "slots"),
    [
        ({}, None),
        ({"ltx_lora": "none"}, []),
        ({"ltx_lora": FITS}, [{"name": FITS}]),
        ({"ltx_lora": FITS, "ltx_lora_strength": 0.6}, [{"name": FITS, "strength": 0.6}]),
    ],
)
def test_split_reads_the_flat_settings(asked, slots) -> None:
    rest, found = clip_ltx_lora.split({"seed": 3, **asked})

    assert rest == {"seed": 3} and found == slots


def test_make_video_carries_the_lora_as_the_desktop_would(env) -> None:
    summary, answer = env.queue(
        "make_video",
        settings={
            "workflow_id": LTX_ID,
            "seed": 42,
            "ltx_lora": FITS,
            "ltx_lora_strength": 0.6,
            **TICK,
        },
    )
    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((chosen,),) = env.submitted
    env.submitted.clear()
    env.queue("make_video", settings={"workflow_id": LTX_ID, "seed": 42, **TICK})
    ((plain,),) = env.submitted

    [slot] = thaw_json(stage(chosen)[LTX_LORAS_KEY])
    assert (slot["name"], slot["strength"], slot["sha256"]) == (FITS, 0.6, "a" * 64)
    assert LTX_LORAS_KEY not in stage(plain)
    assert set(stage(chosen)) - set(stage(plain)) == {LTX_LORAS_KEY}, "nothing else changes"
    [change] = [item for item in summary["changes"] if item["key"] == "ltx_lora"]
    assert (change["to"], change["from"]) == (f"{FITS} 0.6", "none")


def test_no_lora_is_todays_clip(env) -> None:
    summary, answer = env.queue(
        "make_video", settings={"workflow_id": LTX_ID, "ltx_lora": "none", **TICK}
    )

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert LTX_LORAS_KEY not in stage(job)
    assert not [item for item in summary.get("changes", []) if item["key"] == "ltx_lora"]


@pytest.mark.parametrize(
    ("settings", "why"),
    [
        ({"ltx_lora": WAN}, "different model"),
        ({"ltx_lora": FITS, "ltx_lora_strength": 9}, "strength"),
        ({"ltx_lora": FITS, "ltx_lora_strength": "0.5"}, "must be a number"),
        ({"ltx_lora": FITS, "ltx_lora_strength": True}, "must be a number"),
        ({"ltx_lora": 7}, "by name"),
        ({"workflow_id": STANDARD_ID, "ltx_lora": FITS}, "does not take a LoRA"),
    ],
)
def test_a_refused_choice_says_why_and_queues_nothing(env, settings, why) -> None:
    _record, outcome = env.ask("make_video", settings={"workflow_id": LTX_ID, **TICK, **settings})

    assert (outcome.outcome, outcome.receipt["detail"]) == ("refused", "setting_invalid")
    assert why in outcome.receipt["settings"]["hint"]
    assert env.submitted == []


def test_again_keeps_the_clips_lora_and_says_so(env) -> None:
    settings = {"workflow_id": LTX_ID, "ltx_lora": FITS, "ltx_lora_strength": 0.6}
    parent, clip = _finished_clip(env, settings)
    env.submitted.clear()

    summary, answer = env.queue("rerun_clip", path=clip)

    assert answer.outcome == "applied", answer.receipt
    ((again,),) = env.submitted
    assert stage(again)[LTX_LORAS_KEY] == stage(parent)[LTX_LORAS_KEY]
    assert f"LoRA: {FITS} 0.6" in str(summary)


def test_again_is_refused_when_the_file_changed(env, monkeypatch) -> None:
    _parent, clip = _finished_clip(env, {"workflow_id": LTX_ID, "ltx_lora": FITS})
    env.submitted.clear()

    def changed(name: str) -> KleinLoraDecision:
        return replace(_decide(name), sha256="b" * 64)

    monkeypatch.setattr(
        clip_ltx_lora,
        "resolve_ltx_loras",
        lambda spec, slots, _r=None: resolve_ltx_loras(spec, slots, changed),
    )
    _record, outcome = env.ask("rerun_clip", path=clip)
    assert "has changed since" in str(outcome)
    assert not env.submitted


def test_the_list_is_in_the_pickers_order(monkeypatch) -> None:
    rows = [{"name": name, "fits": True, "reason": ""} for name in ("b v10", "C", "b v2")]
    monkeypatch.setattr(clip_ltx_lora, "available_ltx_loras", lambda: rows)

    engines = engine_catalog().engines
    catalog = clip_ltx_lora.catalog([item.spec for item in engines])

    assert catalog is not None and catalog["loras"] == ["b v2", "b v10", "C"]
