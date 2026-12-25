"""RECIPES-2 on the PC: recipes that hold every prompt and setting, edited, copied and ordered from the phone; a
negative prompt on the clip sheets; and a helper choice on Continue clip.

Hermetic: a real profile service over a temporary store, the real control steps, and the PR-VID-STORY-380 job fakes
for the continuation. No GPU, Comfy, FFmpeg or network.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest

from src.app.phone_control import recipe_forms
from src.app.phone_control.continue_sets import ContinueAsk
from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.sections import envelope
from src.app.phone_control.sections_engines import engine_catalog
from src.app.phone_control.sections_recipes import recipe_pages, recipes_section
from src.app.review_gateway_protocol import ControlRequest, encode_json, utc_now
from src.generation_profiles.contract import IDENTITY_EXACT, KIND_CUSTOM
from src.generation_profiles.recipe_order import load_order
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_MODEL_NAME
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1
from src.image_backends.forge_zimage_profile import latest_zimage_profile
from src.video.wan_helper_loras import HELPER_LORAS_KEY
from tests.app import test_phone_control_recipes as saved
from tests.app.test_phone_control_clips import Env, _finished_clip, _no_rife, stage  # noqa: F401
from tests.app.test_phone_control_flow import ControlEnv, _summary
from tests.app.test_phone_control_recipes import MODEL, _compile, _handler, _item, _save
from tests.controller.test_cont_1_continue_keeps_identity import HELPERS, _setup, _stage
from tests.controller.test_cont_1_continue_keeps_identity import _compile as _continue
from tests.helpers.review_gateway_fakes import validate_def

context, picture, service = saved.context, saved.picture, saved.service  # the P5 fixtures
HELPER = HELPERS[0]["helper"]
EXACT_MODELS = (
    KLEIN_PROFILE_V1.transformer.filename,
    KLEIN_COMFY_MODEL_NAME,
    latest_zimage_profile("").transformer.filename,
)
CHOSEN = {"helper_1": HELPER, "helper_1_high": 0.8, "helper_1_low": 0.5}


def _clip_save(handler, service, context, name: str, target: str, values: dict, **params) -> Any:
    recipe = params.pop("recipe", None)
    request = _save(name, recipe, **{"for": target, "values": values}, **params)
    return _compile(handler, context, request).apply(uuid.uuid4().hex)


def _refused(handler, context, request) -> ActionRefused:
    with pytest.raises(ActionRefused) as refused:
        _compile(handler, context, request)
    return refused.value


def _order(order: list[str], seen: int) -> ControlRequest:
    return ControlRequest(
        "recipe_order", "queue", {"recipe": None}, {"order": order, "order_revision": seen}
    )


def _latest(service, recipe_id: str) -> Any:
    return service.video_recipes.load(recipe_id)


# -- what a recipe holds -----------------------------------------------------------------------------------------------


def test_a_clip_recipe_holds_every_prompt_setting_and_helper(service, context):
    values = {
        "workflow_id": engine_catalog().default.workflow_id,
        "duration_seconds": 3.0,
        "preset": "none",
        "motion": "turns toward the sea",
        "prompt": "a lighthouse on a rocky shore",
        "negative": "blurry, watermark",
        "seed": 5,
        "smooth": True,
        **CHOSEN,
    }
    compiled = _compile(
        _handler(service), context, _save("Everything", **{"for": "make_video", "values": values})
    )
    saved = compiled.apply("receipt-1")["recipe"]["id"]

    assert dict(_latest(service, saved).values) == values
    assert all(len(line) <= 200 for line in compiled.lines) and len(compiled.lines) <= 8


def test_a_clip_made_again_keeps_its_same_seed_and_a_continuation_its_hand_off(service, context):
    handler = _handler(service)
    again = _clip_save(handler, service, context, "Same", "rerun_clip", {"seed": "keep"})
    held = {"prompt": "a lighthouse", "negative": "grainy", "motion": "waves", "frame": "last"}
    carried = _clip_save(
        handler, service, context, "On", "continue_clip", {**held, "helper_1": "none"}
    )

    assert dict(_latest(service, again["recipe"]["id"]).values) == {"seed": "keep"}
    assert dict(_latest(service, carried["recipe"]["id"]).values) == {**held, "helper_1": "none"}


@pytest.mark.parametrize(
    ("target", "values", "detail"),
    [
        ("continue_clip", {"frame": "at"}, "setting_invalid"),
        ("continue_clip", {"frame_s": 2.0}, "setting_unknown"),
        (
            "rerun_clip",
            {"helper_1": HELPER, "helper_1_high": 0, "helper_1_low": 0},
            "setting_invalid",
        ),
        ("make_video", {"helper_1": "no-such-helper"}, "setting_invalid"),
    ],
)
def test_what_a_clip_recipe_may_not_hold_is_refused(service, context, target, values, detail):
    refused = _refused(_handler(service), context, _save("No", **{"for": target, "values": values}))
    assert refused.detail == detail
    assert service.video_recipes.list_latest() == []


def test_a_helper_refusal_says_why_in_the_validators_words(service, context):
    values = {"helper_1": HELPER, "helper_1_high": 0, "helper_1_low": 0}
    refused = _refused(
        _handler(service), context, _save("No", **{"for": "rerun_clip", "values": values})
    )
    assert "both strengths at 0" in refused.settings["hint"]


# -- editing and copying -------------------------------------------------------------------------------------------------


def test_an_edit_replaces_the_whole_recipe_and_an_older_one_is_refused(service, context):
    handler = _handler(service)
    first = {"motion": "waves", "prompt": "a lighthouse", "negative": "grainy"}
    saved = _clip_save(handler, service, context, "Sea", "make_video", first)["recipe"]["id"]

    edit = _save("Sea", saved, **{"for": "make_video", "values": {"motion": "bows"}, "revision": 1})
    compiled = _compile(handler, context, edit)
    compiled.apply("receipt-edit")

    latest = _latest(service, saved)
    assert (latest.revision, dict(latest.values)) == (2, {"motion": "bows"})
    assert handler.done_before(context, "receipt-edit")["recipe"] == {"id": saved, "revision": 2}
    assert _refused(handler, context, edit).detail == "settings_stale"


def test_a_copy_keeps_the_form_and_the_model_and_nothing_it_was_not_sent(service, context, picture):
    handler = _handler(service)
    request = _save(
        "Soft", **{"for": "another_model", "values": {"denoise": 0.45}, "item": _item(picture)}
    )
    source = _compile(handler, context, request).apply("r1")["recipe"]["id"]

    copy = _save(
        "Softer", **{"for": "another_model", "values": {"denoise": 0.3}, "copy_of": source}
    )
    compiled = _compile(handler, context, copy)
    made = compiled.apply("r2")["recipe"]["id"]

    assert compiled.lines[0] == f"Copies “Soft” as “Softer” for Rework · {MODEL}."
    found = {p.profile_id: p for p in service.store.list_latest(KIND_CUSTOM)}
    assert made != source
    assert (
        found[made].model.display_name,
        found[made].settings,
        dict(found[made].phone_values),
    ) == (
        MODEL,
        {},
        {"denoise": 0.3},
    )
    wrong = _save("X", **{"for": "fix_face", "values": {}, "copy_of": source})
    assert _refused(handler, context, wrong).detail == "setting_invalid"


@pytest.mark.parametrize("model", EXACT_MODELS)
def test_a_recipe_of_an_exact_model_is_saved_again_and_copied_for_that_model(
    service, context, model
):
    """Its profile holds a title ("FLUX.2 Klein 4B FP8"), which no model lookup knows."""

    handler = _handler(service)
    first = service.save_custom(
        "Soft",
        model,
        {},
        phone_values={"denoise": 0.45},
        select=False,
        provenance={"surface": "phone", "for": "another_model", "settings_version": 1},
    )
    title = first.model.display_name
    assert first.model.kind == IDENTITY_EXACT and title != model

    form = {"for": "another_model", "values": {"denoise": 0.3}}
    again = _compile(handler, context, _save("Soft", first.profile_id, **form, revision=1))
    assert again.lines[0] == f"Updates “Soft” for Rework · {title}."
    assert again.apply("r1")["recipe"] == {"id": first.profile_id, "revision": 2}

    copied = _compile(handler, context, _save("Softer", **form, copy_of=first.profile_id))
    assert copied.lines[0] == f"Copies “Soft” as “Softer” for Rework · {title}."
    made = copied.apply("r2")["recipe"]["id"]

    found = {p.profile_id: p for p in service.store.list_latest(KIND_CUSTOM)}
    assert set(found) == {first.profile_id, made}
    assert found[first.profile_id].model == found[made].model == first.model


def test_a_picture_of_an_exact_model_saves_into_the_recipe_of_that_name(service, context, picture):
    """The picture names the file, the recipe its title: they are the same model."""

    handler = _handler(service)
    manifest = {**saved.RECORDED["stage_manifest"], "model": EXACT_MODELS[0]}
    context.host.recorded = {"stage_manifest": manifest}
    form = {"for": "another_model", "item": _item(picture)}
    results = []
    for number, denoise in enumerate((0.45, 0.3)):
        compiled = _compile(handler, context, _save("Soft", **form, values={"denoise": denoise}))
        assert "FLUX.2 Klein 4B" in compiled.lines[0]
        results.append(compiled.apply(f"r{number}")["recipe"])
    assert [found["revision"] for found in results] == [1, 2]
    assert results[0]["id"] == results[1]["id"]


# -- the order -----------------------------------------------------------------------------------------------------------


def _three(handler, service, context) -> list[str]:
    return [
        _clip_save(handler, service, context, name, "make_video", {"motion": name})["recipe"]["id"]
        for name in ("one", "two", "three")
    ]


def _listed(service) -> tuple[list[str], int]:
    main = recipe_pages(service)[-1].body
    return [entry["id"] for entry in main["recipes"]], main["order_revision"]


def test_the_owners_order_is_kept_and_a_new_recipe_goes_to_the_top(service, context):
    handler = _handler(service)
    one, two, three = _three(handler, service, context)
    older = recipes_section(service).body
    assert set(older) == {"recipes"}  # what a gateway without the editor still gets

    compiled = _compile(handler, context, _order([two, "clip-gone", three, one], 0))
    assert compiled.lines == ("Saves the order of 3 recipes.",)
    assert compiled.apply("order-1") == {"order_revision": 1, "count": 3}
    assert compiled.apply("order-1") == {"order_revision": 1, "count": 3}  # a replay writes nothing
    assert handler.done_before(context, "order-1") == {"order_revision": 1, "count": 3}
    assert _listed(service) == ([two, three, one], 1)
    assert recipes_section(service).body == older  # the older body keeps its newest-first order

    four = _clip_save(handler, service, context, "four", "make_video", {"motion": "4"})["recipe"][
        "id"
    ]
    _clip_save(handler, service, context, "three", "make_video", {"motion": "again"})
    assert _listed(service)[0] == [four, two, three, one]  # a new revision keeps its place


@pytest.mark.parametrize(
    ("order", "seen", "detail"),
    [
        (["clip-a"], 3, "settings_stale"),
        (["clip-gone"], 0, "choice_unavailable"),
        ([], 0, "setting_invalid"),
        (["clip-a", "clip-a"], 0, "setting_invalid"),
    ],
)
def test_an_order_that_cannot_be_saved_is_refused(service, context, order, seen, detail):
    assert _refused(_handler(service), context, _order(order, seen)).detail == detail
    assert load_order(service.store).revision == 0


def test_an_order_is_one_queue_step_within_the_contract(tmp_path, service, context):
    handler = _handler(service)
    one, two, three = _three(handler, service, context)
    env = ControlEnv(tmp_path / "env", controls={"recipe_order": handler, "recipe_save": handler})
    env.pair()
    try:
        record = env.control(
            "recipe_order",
            {"recipe": None},
            step="queue",
            order=[three, one, two],
            order_revision=0,
        )
        ack = env.answer(record)
        validate_def(ack, "acknowledgement")
        assert ack["receipt"]["result"]["recipe_order"] == {"order_revision": 1, "count": 3}
        assert env.submitted == [] and load_order(service.store).order == (three, one, two)

        edit = env.control(
            "recipe_save",
            {"recipe": one},
            name="one",
            revision=1,
            **{"for": "make_video", "values": {"negative": "x" * 2000}, "settings_version": 1},
        )
        assert _summary(env.answer(edit))["title"] == "Update recipe"
    finally:
        env.close()


# -- the sections ----------------------------------------------------------------------------------------------------


def test_long_recipes_are_listed_in_pages_within_the_contract(service, context):
    handler = _handler(service)
    long = {"prompt": "p" * 2000, "negative": "n" * 2000, "motion": "m" * 300}
    ids = {
        _clip_save(handler, service, context, f"r{n:02d}", "make_video", long)["recipe"]["id"]
        for n in range(30)
    }
    sections = recipe_pages(service)

    main = sections[-1]
    assert main.name == "recipes" and main.body["pages"] == len(sections) > 1
    assert [s.name for s in sections[:-1]] == [f"recipes/{n}" for n in range(1, len(sections))]
    listed = [e["id"] for s in (main, *sections[:-1]) for e in s.body["recipes"]]
    assert set(listed) == ids and len(listed) == 30 and not main.truncated
    for section in sections:
        sent = envelope(section, utc_now())
        validate_def(sent, "catalog_section")
        validate_def(sent["body"], "section_body_recipes")
        assert len(encode_json(sent)) <= 60 * 1024


def test_the_editors_forms_hold_every_setting_a_clip_recipe_may(service, context):
    older, pages, forms = _handler(service).section_sources(context)
    assert (older.without, pages.feature, forms.feature) == (("recipe_editor",) * 3)
    (section,) = forms.build()
    validate_def(envelope(section, utc_now()), "catalog_section")
    validate_def(dict(section.body), "section_body_recipe_forms")

    found = {f["target"]: {s["key"]: s for s in f["settings"]} for f in section.body["forms"]}
    for target in ("make_video", "rerun_clip", "continue_clip"):
        assert {"prompt", "negative", "motion", "helper_1", "helper_2_low"} <= set(found[target])
        assert not any(s["kind"] == "attest" for s in found[target].values())
    assert [c["id"] for c in found["continue_clip"]["frame"]["choices"]] == ["sharpest", "last"]
    assert "frame_s" not in found["continue_clip"] and "another_model" in found


def test_without_a_helper_workflow_no_helper_is_offered(monkeypatch):
    monkeypatch.setattr(recipe_forms.clip_helpers, "catalog", lambda _specs: None)
    assert recipe_forms.helper_entries() == []


# -- the clip sheets ---------------------------------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    yield environment
    environment.close()


def test_a_negative_prompt_reaches_a_new_clip_and_one_made_again(env):
    _parent, clip = _finished_clip(env, {"negative": "blurry"})
    summary, answer = env.queue("rerun_clip", path=clip, settings={"negative": "grainy"})

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert stage(job)["negative_prompt"] == "grainy"
    assert [(c["key"], c["from"], c["to"]) for c in summary["changes"]] == [
        ("negative", "blurry", "grainy")
    ]


def test_a_continuation_takes_the_helpers_the_phone_chose(tmp_path: Path):
    env = _setup(tmp_path)
    ask = ContinueAsk(helpers=[{"helper": HELPER, "high": 0.8, "low": 0.5}])

    compiled = _continue(env, env.job_id, "", ask=ask)

    (change,) = compiled.changes
    assert change["key"] == "helpers" and "0.8/0.5" in change["to"] and "0.6/0.4" in change["from"]
    assert any(line.startswith("Helpers: ") and "0.8/0.5" in line for line in compiled.lines)
    assert not any("helpers" in line for line in compiled.lines if line.startswith("Carried"))
    assert compiled.identity != _continue(env, env.job_id, "").identity
    compiled.build(env.admit)
    (slot,) = _stage(env.queued[-1])[HELPER_LORAS_KEY]
    assert (slot["helper"], slot["high"], slot["low"]) == (HELPER, 0.8, 0.5)


def test_a_continuation_may_ask_for_no_helpers_and_a_wrong_choice_is_refused(tmp_path: Path):
    env = _setup(tmp_path)

    compiled = _continue(env, env.job_id, "", ask=ContinueAsk(helpers=[]))
    assert "Helpers: none." in compiled.lines
    compiled.build(env.admit)
    assert not _stage(env.queued[-1]).get(HELPER_LORAS_KEY)

    with pytest.raises(ActionRefused) as refused:
        _continue(env, env.job_id, "", ask=ContinueAsk(helpers=[{"helper": "nope"}]))
    assert "not a pinned helper" in refused.value.settings["hint"]
