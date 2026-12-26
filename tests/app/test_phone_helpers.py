"""PHONE-HELPERS on the PC: the helper LoRA catalog, Make Video and "Again with changes" with helpers, the refusals'
reasons, and the finished clip's ``info.helpers``.

The composed path of ``test_phone_control_clips``: real handler registry, builders and catalog, ``admit_phone_records``
into a real ``JobService``, with a runner that must never be called. No Comfy, GPU, FFmpeg, network or helper file.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import clips
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import SectionPublisher
from src.app.phone_control.sections_engines import engine_catalog, engines_section
from src.app.review_gateway_protocol import ItemRef, MediaVariant, acknowledgement, item_manifest
from src.app.review_gateway_publish import GatewayPublisher, job_info_reader
from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.phone_settings_provenance import PHONE_CONTROL_KEY
from src.video.motion_intent import length_policy
from src.video.motion_rerun import RERUN_LINEAGE_FIELD, intent_snapshot, rerun_submission_form
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from src.video.wan_helper_loras import (
    default_helper_slots,
    helper_lora_projection,
    resolve_helper_loras,
)
from src.video.workflow_frame_count import frame_count_policy, parse_frame_count
from tests.app.test_phone_control_clips import LTX_ID, STANDARD_ID, TICK, Env, stage
from tests.helpers.make_video_313 import RECOMMENDED_ID
from tests.helpers.review_gateway_fakes import validate_def

DR = "dr34ml4y-i2v-v2"
GENERAL = "general-nsfw-v008a"
K3NK = "k3nk-4llinone-v1"
TWO = {
    "helper_1": GENERAL,
    "helper_1_high": 0.7,
    "helper_1_low": 0.5,
    "helper_2": DR,
    "helper_2_high": 0.4,
    "helper_2_low": 0,
}
TWO_SLOTS = [
    {"helper": GENERAL, "high": 0.7, "low": 0.5},
    {"helper": DR, "high": 0.4, "low": 0.0},
]
REGISTRY = DefaultWorkflowRegistryPort()


@pytest.fixture(autouse=True)
def _no_rife(monkeypatch):
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    yield environment
    environment.close()


def helpers_of(job: Any) -> list[dict[str, Any]] | None:
    found = stage(job).get("helper_loras")
    return None if found is None else thaw_json(found)


def desktop_record(job: Any, slots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the desktop's validator freezes for these slots on the job's workflow."""

    spec = REGISTRY.get(stage(job)["workflow_id"], stage(job)["workflow_version"])
    # The tab's rows hold text.
    typed = [{key: str(value) for key, value in slot.items()} for slot in slots]
    return resolve_helper_loras(spec, typed)


def refusal(outcome: Any) -> str:
    assert (outcome.outcome, outcome.receipt["detail"]) == ("refused", "setting_invalid"), (
        outcome.receipt
    )
    # The answer, hint and all, is one the contract takes.
    answer = acknowledgement(
        "0" * 8 + "-0000-4000-8000-" + "0" * 12,
        outcome.outcome,
        reason_code=outcome.reason,
        receipt=outcome.receipt,
    )
    validate_def(answer, "acknowledgement")
    return outcome.receipt["settings"]["hint"]


# -- the catalog ------------------------------------------------------------------------------------------------------


def test_the_engines_section_publishes_the_catalog_only_when_asked() -> None:
    plain, offered = engines_section().body, engines_section(helpers=True).body
    validate_def(dict(plain), "section_body_engines")
    validate_def(dict(offered), "section_body_engines")

    assert "helper_loras" not in plain
    assert all("helpers" not in entry for entry in plain["engines"])
    # The desktop form's own bounds, names and defaults.
    projection = helper_lora_projection(engine_catalog().default.spec)
    catalog = offered["helper_loras"]
    projection.pop("default_slots")  # said per engine, by a supports token
    projection.pop("missing_defaults")  # the PC form says it in words
    assert {key: catalog[key] for key in projection} == projection
    assert catalog["step"] == 0.1
    assert f"{RECOMMENDED_ID} 1.1.0" in catalog["workflows"]
    takes = {entry["id"]: entry["helpers"] for entry in offered["engines"]}
    assert takes[RECOMMENDED_ID] and takes[STANDARD_ID]
    assert not takes[LTX_ID]


@pytest.mark.parametrize(
    ("features", "offered"),
    [(("catalog_sections",), False), (("catalog_sections", "clip_helpers"), True)],
)
def test_only_a_gateway_that_takes_them_is_sent_the_helper_members(features, offered) -> None:
    sent: list[dict[str, Any]] = []
    client = SimpleNamespace(
        features=frozenset(features),
        send_catalog_section=lambda _name, payload: sent.append(payload) or True,
    )

    SectionPublisher(clips.HANDLER.section_sources(ControlContext())).step(client, 0.0)

    [payload] = sent  # one engines document, of one kind or the other
    assert ("helper_loras" in payload["body"]) is offered


# -- Make Video -------------------------------------------------------------------------------------------------------


def test_make_video_carries_the_helpers_as_the_desktop_would(env) -> None:
    summary, answer = env.queue("make_video", settings={"seed": 42, **TWO})
    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((chosen,),) = env.submitted
    env.submitted.clear()
    env.queue("make_video", settings={"seed": 42})
    ((plain,),) = env.submitted

    record = desktop_record(chosen, TWO_SLOTS)
    assert helpers_of(chosen) == record
    assert thaw_json(chosen.extra_metadata)["video_workflow"]["helper_loras"] == record
    assert helpers_of(plain) is None
    assert set(stage(chosen)) - set(stage(plain)) == {"helper_loras"}, "nothing else changes"
    [change] = [item for item in summary["changes"] if item["key"] == "helpers"]
    assert change["to"] == "WAN General NSFW v0.08a 0.7/0.5 + DR34ML4Y I2V v2 0.4/0"
    assert change["from"] == "none"
    assert chosen.provenance.metadata[PHONE_CONTROL_KEY]["settings"]["helpers"] == change["to"]


def test_a_helper_without_strengths_gets_the_catalog_default(env) -> None:
    _summary, answer = env.queue("make_video", settings={"helper_1": K3NK})

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    [slot] = helpers_of(job)
    assert (slot["helper"], slot["high"], slot["low"]) == (K3NK, 0.6, 0.6)


def test_no_helper_chosen_is_todays_clip(env) -> None:
    summary, answer = env.queue("make_video", settings={"helper_1": "none"})

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert helpers_of(job) is None
    assert not summary.get("changes")


@pytest.mark.parametrize(
    ("settings", "why"),
    [
        ({"helper_1": DR, "helper_1_high": 1.2}, "between 0.2 and 1"),
        ({"helper_1": DR, "helper_1_low": 0.1}, "between 0.2 and 1"),
        ({"helper_1": DR, "helper_1_high": 0, "helper_1_low": 0}, "both strengths at 0"),
        ({"helper_1": DR, "helper_2": DR}, "chosen twice"),
        (
            {"helper_1": GENERAL, "helper_1_high": 1.0, "helper_2": DR, "helper_2_high": 0.6},
            "the limit is 1.5",
        ),
        ({"helper_1": "someone-else"}, "not a pinned helper"),
        ({"helper_1": DR, "helper_1_high": "0.5"}, "must be a number"),
        ({"helper_1": DR, "helper_1_high": True}, "must be a number"),
        ({"workflow_id": LTX_ID, "helper_1": DR, **TICK}, "does not take helper LoRAs"),
    ],
)
def test_a_refused_choice_says_why_and_queues_nothing(env, settings, why) -> None:
    _record, outcome = env.ask("make_video", settings=settings)

    assert why in refusal(outcome)
    assert env.submitted == []


def test_a_third_slot_is_not_a_setting(env) -> None:
    _record, outcome = env.ask("make_video", settings={"helper_3": DR})

    assert (outcome.outcome, outcome.receipt["detail"]) == ("refused", "setting_unknown")


def test_every_variant_carries_the_same_helpers(env) -> None:
    summary, answer = env.queue(
        "make_video", settings=TWO, variants={"key": "duration_seconds", "values": [2, 3]}
    )

    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    assert len(jobs) == 2
    assert [helpers_of(job) for job in jobs] == [desktop_record(jobs[0], TWO_SLOTS)] * 2
    assert [item["key"] for item in summary["changes"]] == ["helpers"]


def test_an_engine_variant_that_takes_none_is_refused_with_the_reason(env) -> None:
    _record, outcome = env.ask(
        "make_video",
        settings={"helper_1": DR, **TICK},
        variants={"key": "workflow_id", "values": [RECOMMENDED_ID, LTX_ID]},
    )

    assert "does not take helper LoRAs" in refusal(outcome)
    assert env.submitted == []


def test_continue_takes_a_helper_choice(env) -> None:
    _parent, clip = finished(env)

    _record, outcome = env.ask("continue_clip", path=clip, settings={"helper_1": DR})

    assert outcome.outcome == "applied", outcome.receipt
    changes = outcome.receipt["action_summary"]["changes"]
    assert "helpers" in [item["key"] for item in changes]


def test_continue_can_take_every_helper_off_and_says_none(env) -> None:
    """PHONE-HELPER-GLOBALS: an explicit "none" on Continue is asked as none (the take is built in
    ``tests/controller/test_phone_helper_globals_explicit_none.py``), not left to the root clip's helpers."""

    _parent, clip = finished(env, TWO)

    _record, outcome = env.ask("continue_clip", path=clip, settings={"helper_1": "none"})

    assert outcome.outcome == "applied", outcome.receipt
    summary = outcome.receipt["action_summary"]
    validate_def(summary, "action_summary")
    assert "Helpers: none." in summary["lines"]
    change = next(item for item in summary["changes"] if item["key"] == "helpers")
    assert change["to"] == "none" and change["from"] != "none"


# -- Again with changes -----------------------------------------------------------------------------------------------


def finished(env: Env, settings: dict[str, Any] | None = None) -> tuple[Any, Path]:
    env.queue("make_video", settings={"seed": 5, "motion": "she waves", **(settings or {})})
    ((parent,),) = env.submitted
    env.submitted.clear()
    clip = env.finish(parent)
    env.complete(parent, clip)
    return parent, clip


def desktop_rerun(env: Env, parent: Any, slots: list[dict[str, Any]] | None) -> Any:
    """The desktop's re-run of ``parent`` with the same seed, its helper rows replaced when ``slots`` is given."""

    snapshot = intent_snapshot(parent)
    spec = REGISTRY.get(snapshot.workflow_id, snapshot.workflow_version)
    policy = length_policy(frame_count_policy(spec))
    form = rerun_submission_form(snapshot, snapshot, policy)
    if slots is not None:
        form["helper_loras"] = slots
    form.pop(RERUN_LINEAGE_FIELD)
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=REGISTRY, output_dir_provider=lambda: str(env.root)
    )
    return builder.build_job(form, builder.freeze_inputs(snapshot.source_image_path, form)).njr


def test_again_keeps_the_clips_helpers_and_says_so(env) -> None:
    parent, clip = finished(env, TWO)

    summary, answer = env.queue("rerun_clip", path=clip, settings={"seed": "keep"})

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert helpers_of(job) == helpers_of(parent)
    assert stage(job) == stage(desktop_rerun(env, parent, None))
    assert "Helpers: WAN General NSFW v0.08a 0.7/0.5 + DR34ML4Y I2V v2 0.4/0" in summary["lines"]


def test_again_with_other_helpers_is_the_desktops_edit(env) -> None:
    parent, clip = finished(env, TWO)
    other = [{"helper": K3NK, "high": 0.8, "low": 0.3}]

    summary, answer = env.queue(
        "rerun_clip",
        path=clip,
        settings={"seed": "keep", "helper_1": K3NK, "helper_1_high": 0.8, "helper_1_low": 0.3},
    )

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert helpers_of(job) == desktop_record(job, other)
    assert stage(job) == stage(desktop_rerun(env, parent, other))
    [change] = [item for item in summary["changes"] if item["key"] == "helpers"]
    assert change["from"].startswith("WAN General")
    assert change["to"] == "K3NK 4llinOne Helper v1.0 0.8/0.3"
    assert "helper_loras" in job.source.metadata["history_variation"]["edited_fields"]


def test_again_can_remove_or_add_helpers(env) -> None:
    _parent, clip = finished(env, TWO)
    _summary, answer = env.queue("rerun_clip", path=clip, settings={"helper_1": "none"})
    assert answer.outcome == "applied", answer.receipt
    ((removed,),) = env.submitted
    assert helpers_of(removed) is None
    env.submitted.clear()

    clean = env.finish(removed, name="plain.mp4")
    env.complete(removed, clean)
    _summary, answer = env.queue("rerun_clip", path=clean, settings={"helper_1": DR})
    assert answer.outcome == "applied", answer.receipt
    ((added,),) = env.submitted
    assert [slot["helper"] for slot in helpers_of(added)] == [DR]


def test_again_refuses_a_choice_with_the_reason(env) -> None:
    _parent, clip = finished(env)

    _record, outcome = env.ask("rerun_clip", path=clip, settings={"helper_1": DR, "helper_2": DR})

    assert "chosen twice" in refusal(outcome)
    assert env.submitted == []


def test_again_variants_all_carry_the_helpers(env) -> None:
    parent, clip = finished(env, TWO)

    _summary, answer = env.queue(
        "rerun_clip", path=clip, variants={"key": "preset", "values": ["subtle", "dance"]}
    )

    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    assert [helpers_of(job) for job in jobs] == [helpers_of(parent)] * 2


# -- VARY-HELPERS: variants that differ in a helper -------------------------------------------------------------------

GENERAL_NAME = "WAN General NSFW v0.08a"
DR_NAME = "DR34ML4Y I2V v2"


def test_the_engines_that_take_helpers_say_they_can_vary_them() -> None:
    body = engines_section(helpers=True).body
    validate_def(dict(body), "section_body_engines")
    assert {e["id"]: "vary_helpers" in e["supports"] for e in body["engines"]} == {
        e["id"]: e["helpers"] for e in body["engines"]
    }
    assert all("vary_helpers" not in e["supports"] for e in engines_section().body["engines"])


def seeds_of(jobs: Any) -> set[Any]:
    return {job.seed for job in jobs}


def lines_of(jobs: Any) -> list[str]:
    return [job.extra_metadata["phone_settings_changes"][0] for job in jobs]


def test_which_helper_varies_the_first_place_at_each_defaults(env) -> None:
    summary, answer = env.queue(
        "make_video",
        settings={**TWO, "helper_2": K3NK, "helper_2_high": 0.3, "helper_2_low": 0.2},
        variants={"key": "helper_1", "values": ["none", GENERAL, DR]},
    )

    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    kept = {"helper": K3NK, "high": 0.3, "low": 0.2}
    assert [helpers_of(job) for job in jobs] == [
        desktop_record(jobs[0], [kept]),
        desktop_record(jobs[0], [{"helper": GENERAL}, kept]),
        desktop_record(jobs[0], [{"helper": DR}, kept]),
    ]
    assert len(seeds_of(jobs)) == 1
    assert lines_of(jobs)[0] == "Helper None"
    assert lines_of(jobs)[1].startswith(f"Helper {GENERAL_NAME} ")
    assert any(line.startswith("Varies: Helper None") for line in summary["lines"])
    assert [item["key"] for item in summary["changes"]] == ["helpers"]
    assert jobs[0].extra_metadata["batch"]["name"] == "Clip variants: Helper"


def test_which_helper_alone_has_no_other_settings_and_a_one_half_helper_runs(env) -> None:
    _summary, answer = env.queue("make_video", variants={"key": "helper_1", "values": ["none", DR]})

    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    assert [helpers_of(job) is None for job in jobs] == [True, False]
    assert all(job.extra_metadata["phone_settings"] for job in jobs)


@pytest.mark.parametrize("slot", [1, 2])
def test_helper_strength_varies_one_place_and_keeps_the_other(env, slot) -> None:
    key = f"helper_{slot}_strength"
    summary, answer = env.queue(
        "make_video",
        settings={**TWO, "helper_2_low": 0},
        variants={"key": key, "values": ["0.5/0.4", "0.6/0.2"]},
    )

    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    wanted = []
    for high, low in ((0.5, 0.4), (0.6, 0.2)):
        slots = [dict(item) for item in TWO_SLOTS]
        slots[slot - 1].update(high=high, low=low)
        wanted.append(desktop_record(jobs[0], slots))
    assert [helpers_of(job) for job in jobs] == wanted
    assert len(seeds_of(jobs)) == 1
    name = GENERAL_NAME if slot == 1 else DR_NAME
    label = "Helper strength" if slot == 1 else "Helper 2 strength"
    assert lines_of(jobs) == [f"{label} {name} 0.5/0.4", f"{label} {name} 0.6/0.2"]
    assert any(f"{name} 0.5/0.4" in line for line in summary["lines"])


def test_a_strength_may_leave_one_half_off(env) -> None:
    _summary, answer = env.queue(
        "make_video",
        settings={"helper_1": DR},
        variants={"key": "helper_1_strength", "values": ["0.4/0", "0/0.7"]},
    )

    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    found = [(helpers_of(job)[0]["high"], helpers_of(job)[0]["low"]) for job in jobs]
    assert found == [(0.4, 0.0), (0.0, 0.7)]


@pytest.mark.parametrize(
    ("settings", "key", "values", "detail", "why"),
    [
        (TWO, "helper_1_strength", ["0.5/0.4", "0.5/0.4"], "no_change", ""),
        ({}, "helper_1", [DR, DR], "no_change", ""),
        (
            {**TWO, "helper_2_high": 0.7},
            "helper_1_strength",
            ["1/1", "0.5/0.4"],
            "setting_invalid",
            "add to",
        ),
        (TWO, "helper_1_strength", ["0/0", "0.5/0.4"], "setting_invalid", "both strengths at 0"),
        (TWO, "helper_1_strength", ["a/b", "0.5/0.4"], "setting_invalid", "must be a number"),
        (TWO, "helper_1_strength", [0.5, 0.4], "setting_invalid", "must be a number"),
        ({}, "helper_1_strength", ["0.5/0.4", "0.6/0.4"], "setting_invalid", "Choose a helper"),
        (TWO, "helper_1", [DR, GENERAL], "setting_invalid", "chosen twice"),
    ],
)
def test_a_refused_helper_variant_queues_nothing(env, settings, key, values, detail, why) -> None:
    _record, outcome = env.ask(
        "make_video", settings={**settings, **TICK}, variants={"key": key, "values": values}
    )

    assert (outcome.outcome, outcome.receipt["detail"]) == ("refused", detail), outcome.receipt
    if why:
        assert why in refusal(outcome)
    assert env.submitted == []


def test_again_as_it_was_starts_from_the_clips_own_helpers(env) -> None:
    parent, clip = finished(env, TWO)

    summary, answer = env.queue(
        "rerun_clip", path=clip, variants={"key": "helper_1", "values": ["none", K3NK]}
    )

    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    kept = TWO_SLOTS[1]
    assert [helpers_of(job) for job in jobs] == [
        desktop_record(jobs[0], [kept]),
        desktop_record(jobs[0], [{"helper": K3NK}, kept]),
    ]
    assert len(seeds_of(jobs)) == 1
    assert lines_of(jobs)[0] == "Helper None"
    assert not any(line.startswith("Helpers: ") for line in summary["lines"])
    env.submitted.clear()

    _summary, answer = env.queue(
        "rerun_clip",
        path=clip,
        variants={"key": "helper_1_strength", "values": ["0.6/0.5", "0.4/0.5"]},
    )
    assert answer.outcome == "applied", answer.receipt
    (jobs,) = env.submitted
    assert [helpers_of(job)[0]["high"] for job in jobs] == [0.6, 0.4]
    assert [helpers_of(job)[1] for job in jobs] == [helpers_of(parent)[1]] * 2


# -- what the finished clip says, for the Again sheet's pre-fill -------------------------------------------------------


def describe(env: Env, clip: Path) -> dict[str, Any]:
    item = SimpleNamespace(
        kind="video", effective_time=1_780_000_000_000_000, model="", workflow="", seed=None
    )
    return dict(job_info_reader(env.repository, lambda _job: None)(clip, item))


def manifest_info(info: dict[str, Any]) -> dict[str, Any]:
    media = MediaVariant("ab" * 32, 10, "video/mp4")
    manifest = item_manifest(
        item=ItemRef("lib-12345678", "ab" * 32),
        kind="video",
        run_id="20261130_101500_portraits",
        created_at=datetime(2026, 11, 30, tzinfo=UTC),
        media={"thumb_320": media, "original": media},
        info=info,
    )
    validate_def(manifest, "item_manifest")
    return manifest["info"]


def test_a_helper_clip_says_its_slots_for_the_again_sheet(env) -> None:
    _parent, clip = finished(env, TWO)

    info = describe(env, clip)

    expected = [
        {"id": GENERAL, "high": 0.7, "low": 0.5},
        {"id": DR, "high": 0.4, "low": 0.0},
    ]
    assert info["helpers"] == expected
    assert manifest_info(info)["helpers"] == expected


def test_a_clip_without_helpers_says_nothing_about_them(env) -> None:
    _parent, clip = finished(env)

    assert "helpers" not in describe(env, clip)


def test_a_malformed_slot_is_left_out_of_the_manifest() -> None:
    info = manifest_info(
        {
            "seed": "7",
            "helpers": [
                {"id": DR, "high": 0.5, "low": 0.5},
                {"id": "C:\\models\\x", "high": 0.5, "low": 0.5},
                {"id": GENERAL, "high": 4, "low": 0.5},
                "text",
            ],
        }
    )

    assert info["helpers"] == [{"id": DR, "high": 0.5, "low": 0.5}]


@pytest.mark.parametrize(("features", "sent"), [((), False), (("clip_helpers",), True)])
def test_the_slots_go_only_to_a_gateway_that_takes_them(features, sent) -> None:
    publisher = SimpleNamespace(
        _info_of=lambda _path, _item: {"helpers": [{"id": DR, "high": 0.5, "low": 0.5}]}
    )
    client = SimpleNamespace(features=frozenset({"item_info", *features}))

    info = GatewayPublisher._info(publisher, client, Path("clip.mp4"), Event())

    assert ("helpers" in info) is sent


def test_a_new_clip_starts_at_81_frames_with_the_first_two_helpers_on_pc_and_phone() -> None:
    body = engines_section(helpers=True).body
    catalog = body["helper_loras"]
    said = [
        {"helper": item["id"], "high": item["default"], "low": item["default"]}
        for item in catalog["helpers"][: catalog["slots"]]
    ]
    assert "default_slots" not in catalog  # the section has no member for it
    for entry, item in zip(body["engines"], engine_catalog().engines, strict=True):
        slots = default_helper_slots(item.spec)
        assert ("default_helpers" in entry["supports"]) == bool(slots)
        if entry["helpers"]:
            # One rule: what the phone fills from the listed helpers is what the PC fills.
            assert slots == said == helper_lora_projection(item.spec)["default_slots"]
            assert [s["helper"] for s in slots] == [GENERAL, DR]
            assert entry["length"]["default_frames"] == 81
            assert parse_frame_count(item.spec, "") == 81
            assert parse_frame_count(item.spec, "49") == 49
            assert resolve_helper_loras(item.spec, slots)  # admissible as it stands
        else:
            assert slots == []


def test_an_engine_without_helpers_keeps_its_own_start() -> None:
    others = [
        item.spec for item in engine_catalog().engines if helper_lora_projection(item.spec) is None
    ]
    assert others
    assert all(default_helper_slots(spec) == [] for spec in others)
