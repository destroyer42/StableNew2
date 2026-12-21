"""RECIPE-FINISHING-KEYS: clip recipes also keep upscale, Deflicker, its direction and the number knobs.

The PC planner (``clip_recipe_apply``), the Finish panel and the host's writes, and the phone's recipe form and save
path read one table (``finishing_controls``). Hermetic: no GPU, Comfy, FFmpeg or network.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import clip_sets, recipe_forms
from src.app.phone_control.plan import ActionRefused
from src.gui.views.video_workflow_finish_panel_v2 import FinishOptionsPanel
from src.gui.views.video_workflow_recipe_host import VideoRecipeHost, write_plan
from src.video.clip_recipe_apply import (
    LABELS,
    MODE_SHOT,
    TARGET_KEYS,
    WRITE_ORDER,
    ApplyContext,
    FormFacts,
    SaveFacts,
    plan,
    values_to_save,
)
from src.video.finishing_controls import (
    DIRECTION_CHOICES,
    FINISHING_LABELS,
    NUMBER_KNOBS,
    RECIPE_FINISHING_KEYS,
    UPSCALE_CHOICES,
    controls_form_fields,
    finishing_block,
)
from src.video.workflow_tasks import TASK_ANIMATE, TASK_CONTINUE, TASK_SEQUENCE
from tests.app import test_phone_control_recipes as saved
from tests.app.test_phone_control_recipes import _compile, _handler, _save
from tests.helpers.make_video_313 import RECOMMENDED_ID, make_app

context_phone, picture, service = saved.context, saved.picture, saved.service

ALL = {
    "upscale": "relayvsr",
    "deflicker": True,
    "deflicker_direction": "forward",
    "upscale_detail": 0.5,
    "deflicker_strength": 2.0,
    "deflicker_threshold": 0.3,
}


@pytest.fixture(scope="module")
def apply_context(tmp_path_factory) -> ApplyContext:
    _app, controller, _service = make_app(tmp_path_factory.mktemp("records"))
    return ApplyContext(
        {record["workflow_id"]: record for record in controller.list_workflow_specs()}
    )


def recipe(target: str = "make_video", **values: Any) -> Any:
    return SimpleNamespace(
        recipe_id="clip-abc123", revision=3, name="Finished", target=target, values=values
    )


def form(mode: str = TASK_ANIMATE, **facts: Any) -> FormFacts:
    return FormFacts(mode=mode, engine_id=RECOMMENDED_ID, **facts)


def facts(mode: str = TASK_ANIMATE, **found: Any) -> SaveFacts:
    return SaveFacts(mode=mode, engine_choices=(RECOMMENDED_ID,), **found)


def keys(applied) -> list[str]:
    return [item.key for item in applied.sets]


# -- one table ---------------------------------------------------------------------------------------------------------


def test_the_keys_and_labels_come_from_the_one_table() -> None:
    assert set(RECIPE_FINISHING_KEYS) == {
        "upscale",
        "deflicker",
        "deflicker_direction",
        *(row[0] for row in NUMBER_KNOBS),
    }
    assert set(RECIPE_FINISHING_KEYS) <= TARGET_KEYS["make_video"]
    assert not set(RECIPE_FINISHING_KEYS) & (
        TARGET_KEYS["rerun_clip"] | TARGET_KEYS["continue_clip"]
    )
    for key, label in FINISHING_LABELS.items():
        assert LABELS[key] == label == clip_sets.LABELS[key]
    assert {"knob", "upscale", "deflicker", "deflicker_direction"} <= set(WRITE_ORDER)


# -- saving on the PC --------------------------------------------------------------------------------------------------


def test_a_save_keeps_the_finishing_that_differs_from_the_default() -> None:
    saved_values = values_to_save(
        facts(
            upscale="relayvsr",
            deflicker=True,
            finishing_knobs={
                "deflicker_direction": "forward",
                "upscale_detail": "0.5",
                "deflicker_strength": "2",
                "deflicker_threshold": "0.3",
            },
        )
    )
    assert saved_values.values == ALL
    assert saved_values.not_saved == ()


def test_defaults_and_blank_knobs_store_nothing() -> None:
    assert not set(RECIPE_FINISHING_KEYS) & set(values_to_save(facts(prompt="p")).values)
    # Every knob on its node default, the direction on automatic, the passes on: still nothing but the two switches.
    defaults = {row[0]: f"{row[5]:g}" for row in NUMBER_KNOBS}
    found = values_to_save(
        facts(
            upscale="relayvsr",
            deflicker=True,
            finishing_knobs={**defaults, "deflicker_direction": "auto"},
        )
    ).values
    assert found == {"upscale": "relayvsr", "deflicker": True}
    # A knob whose pass is off does nothing in the job, so it is not kept.
    off = values_to_save(
        facts(finishing_knobs={"upscale_detail": "0.5", "deflicker_strength": "2"})
    ).values
    assert not set(RECIPE_FINISHING_KEYS) & set(off)


def test_a_typed_knob_the_node_would_refuse_is_named_not_kept() -> None:
    found = values_to_save(
        facts(
            deflicker=True,
            finishing_knobs={"deflicker_strength": "101", "deflicker_threshold": "x"},
        )
    )
    assert "deflicker_strength" not in found.values and "deflicker_threshold" not in found.values
    assert [label for label, _why in found.not_saved] == [
        "Deflicker strength",
        "Deflicker threshold",
    ]


def test_a_form_without_these_keys_names_them_instead_of_dropping_them() -> None:
    found = values_to_save(facts(TASK_CONTINUE, upscale="seedvr2", deflicker=True))
    assert not set(RECIPE_FINISHING_KEYS) & set(found.values)
    assert {label for label, _why in found.not_saved} == {"Upscale", "Deflicker"}
    row = values_to_save(facts(MODE_SHOT, upscale="seedvr2", prompt="p"))
    assert "upscale" not in row.values and ("Upscale", row.not_saved[0][1]) in row.not_saved
    sequence = values_to_save(facts(TASK_SEQUENCE, deflicker=True))
    assert "deflicker" not in sequence.values
    assert "Deflicker" in {label for label, _why in sequence.not_saved}


# -- applying on the PC ------------------------------------------------------------------------------------------------


def test_a_recipe_sets_each_finishing_key_in_the_forms_order(apply_context) -> None:
    applied = plan(recipe(smooth_method="film", **ALL), form(), apply_context)
    assert applied.skipped == ()
    assert keys(applied) == sorted(keys(applied), key=WRITE_ORDER.index)
    assert applied.get("upscale").shown == dict(UPSCALE_CHOICES)["relayvsr"]
    assert applied.get("deflicker").value is True
    assert applied.get("deflicker_direction").shown == dict(DIRECTION_CHOICES)["forward"]
    knobs = {w.detail["key"]: w.value for w in applied.sets if w.key == "knob"}
    assert knobs == {
        k: v for k, v in ALL.items() if k.startswith(("upscale_d", "deflicker_s", "deflicker_t"))
    }


def test_an_old_recipe_applies_as_before_and_resets_no_finishing_setting(apply_context) -> None:
    old = plan(recipe(prompt="p", smooth=True), form(), apply_context)
    assert not set(keys(old)) & {"upscale", "deflicker", "deflicker_direction", "knob"}
    assert old.skipped == ()


@pytest.mark.parametrize(
    ("values", "labels"),
    [
        ({"upscale": "magic"}, ["Upscale"]),
        ({"upscale": 2}, ["Upscale"]),
        ({"deflicker": "yes"}, ["Deflicker"]),
        ({"deflicker_direction": "sideways"}, ["Deflicker direction"]),
        ({"upscale_detail": 99}, ["RelayVSR detail"]),
        (
            {"deflicker_strength": "strong", "deflicker_threshold": True},
            ["Deflicker strength", "Deflicker threshold"],
        ),
    ],
)
def test_a_value_this_form_does_not_offer_is_named_not_replaced(
    apply_context, values, labels
) -> None:
    applied = plan(recipe(**values), form(), apply_context)
    assert not set(keys(applied)) & {"upscale", "deflicker", "deflicker_direction", "knob"}
    assert [item.label for item in applied.skipped] == labels


def test_a_shot_or_row_does_not_take_the_takes_finishing(apply_context) -> None:
    for mode in (MODE_SHOT, TASK_SEQUENCE):
        applied = plan(recipe(upscale="seedvr2"), form(mode), apply_context)
        assert "upscale" not in keys(applied)
        assert [item.label for item in applied.skipped] == ["Upscale"]


# -- the PC form and the job -------------------------------------------------------------------------------------------

CASES = [
    {"upscale": "seedvr2"},
    {"upscale": "relayvsr", "upscale_detail": 0.5},
    {"deflicker": True},
    {"deflicker": True, "deflicker_direction": "bidirectional", "deflicker_strength": 1.5},
    ALL,
]


def _set_by_hand(panel: FinishOptionsPanel, case: dict[str, Any]) -> None:
    panel.choose_upscale(case.get("upscale", "off"))
    panel.deflicker_var.set(bool(case.get("deflicker")))
    panel.choose_direction(case.get("deflicker_direction", "auto"))
    for key in panel.knob_vars:
        panel.knob_vars[key].set(str(case[key]) if key in case else "")


def _save_facts(panel: FinishOptionsPanel) -> SaveFacts:
    return facts(
        upscale=panel.upscale_choice(),
        deflicker=panel.deflicker_selected(),
        finishing_knobs=panel.finishing_knobs(),
    )


@pytest.mark.parametrize("case", CASES, ids=lambda c: ",".join(c) or "defaults")
def test_the_job_finishing_from_a_recipe_is_the_one_from_the_same_settings_by_hand(
    tk_root, apply_context, case
) -> None:
    by_hand = FinishOptionsPanel(tk_root, on_change=lambda: None)
    _set_by_hand(by_hand, case)

    saved_recipe = values_to_save(_save_facts(by_hand)).values
    target = FinishOptionsPanel(tk_root, on_change=lambda: None)
    host = VideoRecipeHost(SimpleNamespace(finish_panel=target))
    applied = write_plan(host, plan(recipe(**saved_recipe), form(), apply_context))
    assert applied.skipped == ()

    assert target.value() == by_hand.value()
    assert target.upscale_choice() == by_hand.upscale_choice()
    assert {
        k: float(v) if k != "deflicker_direction" else v
        for k, v in target.finishing_knobs().items()
    } == {
        k: float(v) if k != "deflicker_direction" else v
        for k, v in by_hand.finishing_knobs().items()
    }
    expected = controls_form_fields(
        smooth=False,
        upscale=case.get("upscale", "off"),
        deflicker=bool(case.get("deflicker")),
        knobs={
            k: v for k, v in case.items() if k in by_hand.knob_vars or k == "deflicker_direction"
        },
    )
    assert {"finishing": target.value()} == ({"finishing": expected.get("finishing")})
    assert target.value() == finishing_block(
        case.get("upscale", "off"), bool(case.get("deflicker")), None, case
    )


def test_the_panel_names_its_finishing_for_the_save(tk_root) -> None:
    panel = FinishOptionsPanel(tk_root, on_change=lambda: None)
    _set_by_hand(panel, ALL)
    assert (panel.upscale_choice(), panel.deflicker_selected()) == ("relayvsr", True)
    assert panel.finishing_knobs()["deflicker_direction"] == "forward"


# -- the phone ---------------------------------------------------------------------------------------------------------


def test_the_make_clip_recipe_form_offers_the_same_keys_and_keeps_its_version() -> None:
    offered = {item["key"] for item in recipe_forms.clip_form("make_video")["settings"]}
    assert set(RECIPE_FINISHING_KEYS) <= offered
    for target in ("rerun_clip", "continue_clip"):
        found = {item["key"] for item in recipe_forms.clip_form(target)["settings"]}
        assert not set(RECIPE_FINISHING_KEYS) & found
    # No version bump: the keys were already on the Make a clip sheet at version 1, so an older shell still renders them.
    assert recipe_forms.form_version("make_video") == clip_sets.SETTINGS_VERSION == 1


def test_a_phone_recipe_keeps_the_keys_and_reads_back_as_the_pc_would(
    service, context_phone
) -> None:
    handler = _handler(service)
    values = {"prompt": "a lighthouse", "smooth": True, **ALL}
    request = _save("Finished", None, **{"for": "make_video", "values": values})
    receipt = _compile(handler, context_phone, request).apply(uuid.uuid4().hex)
    kept = dict(service.video_recipes.load(receipt["recipe"]["id"]).values)
    assert kept == values

    # What the sheet sends for these values builds the finishing the PC builds for the same recipe.
    phone = controls_form_fields(
        smooth=True,
        upscale=kept["upscale"],
        deflicker=bool(kept["deflicker"]),
        knobs={k: kept[k] for k in kept if k in ALL and k not in ("upscale", "deflicker")},
    )
    assert phone["finishing"] == finishing_block(
        "relayvsr", True, None, {k: v for k, v in ALL.items() if k not in ("upscale", "deflicker")}
    )


@pytest.mark.parametrize(
    "values",
    [
        {"upscale": "magic"},
        {"deflicker_direction": "sideways"},
    ],
)
def test_a_phone_recipe_with_a_bad_value_is_refused(service, context_phone, values) -> None:
    request = _save("Bad", None, **{"for": "make_video", "values": values})
    with pytest.raises(ActionRefused) as refused:
        _compile(_handler(service), context_phone, request)
    assert refused.value.detail == "setting_invalid"
    assert service.video_recipes.list_latest() == []


def test_a_recipe_saved_before_this_change_still_saves_and_reads_back(
    service, context_phone
) -> None:
    values = {"prompt": "old", "smooth": True, "smooth_method": "film"}
    request = _save("Old", None, **{"for": "make_video", "values": values})
    receipt = _compile(_handler(service), context_phone, request).apply(uuid.uuid4().hex)
    assert dict(service.video_recipes.load(receipt["recipe"]["id"]).values) == values


def test_a_phone_number_past_the_node_s_range_is_held_to_it(service, context_phone) -> None:
    """The phone's number boxes clamp (as they do for a clip ask), so a recipe never holds a value the node refuses."""

    request = _save("Strong", None, **{"for": "make_video", "values": {"deflicker_strength": 101}})
    receipt = _compile(_handler(service), context_phone, request).apply(uuid.uuid4().hex)
    kept = dict(service.video_recipes.load(receipt["recipe"]["id"]).values)
    assert kept == {"deflicker_strength": 100.0}
