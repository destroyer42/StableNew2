"""RECIPES-3 RC-1: the Tk-free contract of the Recipes tab (list, editor fields, conflicts, navigation ids)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.app.phone_control import recipe_forms
from src.generation_profiles.video_recipes import VIDEO_TARGETS
from src.gui.view_contracts import recipe_library_contract as contract
from src.gui.view_contracts import task_navigation_contract as nav
from src.gui.view_contracts.recipe_library_contract import NOT_SET, UNSET
from src.gui.view_contracts.workspace_mode_contract import WORKSPACE_ADVANCED, WORKSPACE_SIMPLE


def _recipe(
    recipe_id,
    name,
    target="make_video",
    values=None,
    surface="desktop",
    created="2026-12-02T14:05:00+00:00",
):
    return SimpleNamespace(
        recipe_id=recipe_id,
        revision=1,
        name=name,
        target=target,
        values=values if values is not None else {"duration_seconds": 5.1, "motion": "walks"},
        provenance={"surface": surface},
        created_at=created,
    )


# -- the tab id ----------------------------------------------------------------------------------------------------------


def test_the_recipes_tab_is_appended_to_the_legacy_order_and_is_a_create_destination() -> None:
    # its stored index never moves; later tabs (ANALYTICS-1) are appended after it
    assert nav.LEGACY_TAB_ORDER[12] == "recipes"
    assert nav.legacy_tab_id_for_index(12) == "recipes"
    assert "recipes" in nav.get_group("create").tab_ids
    assert nav.get_destination("recipes").label == "Recipes"


@pytest.mark.parametrize("workspace", [WORKSPACE_SIMPLE, WORKSPACE_ADVANCED])
def test_a_stored_recipes_tab_restores_in_both_workspaces(workspace) -> None:
    available = set(nav.LEGACY_TAB_ORDER)
    assert nav.visible_tab_ids(workspace).count("recipes") == 1
    found = nav.resolve_startup_tab_id({"selected_tab_id": "recipes"}, available, mode=workspace)
    assert found == "recipes"
    # a stored historic index still means what it always did
    assert (
        nav.resolve_startup_tab_id({"selected_index": 3}, available, mode=WORKSPACE_ADVANCED)
        == "review"
    )


# -- the editor is the descriptors, nothing else --------------------------------------------------------------------


@pytest.mark.parametrize("target", VIDEO_TARGETS)
def test_every_published_kind_has_a_widget(target) -> None:
    form = recipe_forms.clip_form(target)
    specs = contract.field_specs(form)
    assert [spec.key for spec in specs] == [item["key"] for item in form["settings"]]
    assert contract.unsupported_kinds(specs) == (), "a new descriptor kind needs a desktop widget"


def test_a_kind_without_a_widget_is_shown_read_only_and_reported() -> None:
    form = {"settings": [{"key": "x", "label": "X", "kind": "hologram"}]}
    specs = contract.field_specs(form)
    assert specs[0].widget == "readonly"
    assert contract.unsupported_kinds(specs) == ("hologram",)


def test_field_text_round_trips_every_kind_and_not_set_is_empty() -> None:
    specs = {spec.key: spec for spec in contract.field_specs(recipe_forms.clip_form("make_video"))}
    for key, value in (
        ("duration_seconds", 5.1),
        ("seed", 42),
        ("seed", "random"),
        ("smooth", False),
        ("smooth", True),
        ("motion", "turns slowly"),
        ("preset", "none"),
    ):
        text = contract.shown_text(specs[key], value)
        assert contract.parse_text(specs[key], text, value).value == value, (key, text)
    for key in specs:
        assert contract.parse_text(specs[key], "").value is UNSET
    assert contract.shown_text(specs["smooth"], UNSET) == NOT_SET
    assert contract.parse_text(specs["duration_seconds"], "abc").error


def test_a_pasted_line_break_becomes_a_space_and_is_noted() -> None:
    spec = next(
        s for s in contract.field_specs(recipe_forms.clip_form("make_video")) if s.key == "prompt"
    )
    parsed = contract.parse_text(spec, "line one\nline two")
    assert parsed.value == "line one line two" and parsed.line_breaks


def test_a_stored_choice_the_pc_no_longer_offers_stays_selectable_as_not_available() -> None:
    spec = next(
        s for s in contract.field_specs(recipe_forms.clip_form("make_video")) if s.key == "preset"
    )
    shown = contract.shown_text(spec, "retired-preset")
    assert shown == "retired-preset" + contract.UNAVAILABLE_SUFFIX
    assert contract.parse_text(spec, shown, "retired-preset").value == "retired-preset"


def test_values_carry_keys_the_form_lost_unless_removed() -> None:
    specs = contract.field_specs(recipe_forms.clip_form("make_video"))
    texts = {"motion": "walks"}
    current = {"motion": "walks", "old_key": 3}
    assert contract.values_from_texts(specs, texts, current).values == {
        "motion": "walks",
        "old_key": 3,
    }
    kept = contract.values_from_texts(specs, texts, current, dropped=["old_key"])
    assert kept.values == {"motion": "walks"}
    assert contract.unused_keys(specs, current) == ("old_key",)


def test_changed_keys_names_added_removed_and_edited_values() -> None:
    assert contract.changed_keys({"a": 1, "b": 2, "c": 3}, {"a": 1, "b": 9, "d": 4}) == (
        "b",
        "c",
        "d",
    )


# -- the list ---------------------------------------------------------------------------------------------------------------


def test_the_list_groups_by_form_with_saved_motion_words_apart_and_closed() -> None:
    recipes = [
        _recipe("clip-1", "Street walk"),
        _recipe("clip-2", "Again", "rerun_clip", {"duration_seconds": 3}),
        _recipe("clip-3", "Cont", "continue_clip", {"frame": "last", "duration_seconds": 3}),
        _recipe("clip-4", "slow turn", "make_video", {"motion": "turns", "preset": "gentle"}),
    ]
    view = contract.build_list(recipes)
    assert [g.group_id for g in view.groups] == [
        "make_video",
        "rerun_clip",
        "continue_clip",
        contract.MOTION_GROUP,
    ]
    by_group = {g.group_id: g for g in view.groups}
    assert [row.recipe_id for row in by_group["make_video"].rows] == ["clip-1"]
    assert by_group[contract.MOTION_GROUP].open is False
    assert by_group["make_video"].open is True
    assert by_group["make_video"].title == "Make a clip (1)"
    assert by_group["continue_clip"].rows[0].summary == "from last, 3 s"
    assert by_group["make_video"].rows[0].summary == "5.1 s"
    assert view.ids() == ("clip-1", "clip-2", "clip-3", "clip-4")


def test_the_order_given_is_the_order_shown_within_a_group() -> None:
    recipes = [_recipe(f"clip-{n}", f"R{n}") for n in (3, 1, 2)]
    assert contract.build_list(recipes).ids() == ("clip-3", "clip-1", "clip-2")


def test_find_matches_name_and_words_and_the_filter_narrows_the_groups() -> None:
    recipes = [
        _recipe("clip-1", "Street walk", values={"prompt": "a rainy street", "motion": "walks"}),
        _recipe("clip-2", "Beach", "rerun_clip", {"prompt": "waves"}),
    ]
    assert contract.build_list(recipes, query="rainy").ids() == ("clip-1",)
    assert contract.build_list(recipes, query="BEACH").ids() == ("clip-2",)
    assert contract.build_list(recipes, query="rainy beach").ids() == ()
    assert contract.build_list(recipes, form_filter="rerun_clip").ids() == ("clip-2",)


def test_a_hidden_recipe_shows_hidden_and_matches_no_word_it_hides() -> None:
    recipes = [_recipe("clip-1", "secret scene", values={"prompt": "secret words"})]
    view = contract.build_list(recipes, is_visible=lambda _r: False)
    row = view.groups[0].rows[0]
    assert (row.name, row.summary, row.hidden) == ("Hidden", "Hidden", True)
    assert contract.build_list(recipes, query="secret", is_visible=lambda _r: False).ids() == ()


def test_a_warning_travels_with_its_row() -> None:
    view = contract.build_list([_recipe("clip-1", "A")], warnings={"clip-1": "Engine gone"})
    assert view.groups[0].rows[0].warning == "Engine gone"


def test_the_list_is_cut_at_five_hundred_and_says_how_many_are_not_shown() -> None:
    recipes = [_recipe(f"clip-{n:04d}", f"R{n}") for n in range(contract.LIST_MAX + 20)]
    view = contract.build_list(recipes)
    assert len(view.ids()) == contract.LIST_MAX
    assert view.hidden_by_limit == 20


def test_move_in_group_swaps_with_the_neighbour_and_stops_at_the_ends() -> None:
    assert contract.move_in_group(["a", "b", "c"], "b", -1) == ["b", "a", "c"]
    assert contract.move_in_group(["a", "b", "c"], "b", 1) == ["a", "c", "b"]
    assert contract.move_in_group(["a", "b", "c"], "a", -1) is None
    assert contract.move_in_group(["a", "b", "c"], "c", 1) is None
    assert contract.move_in_group(["a"], "zzz", 1) is None


def test_a_copy_name_is_unused_and_within_the_name_limit() -> None:
    assert contract.copy_name("Walk", ["Walk"]) == "Walk copy"
    assert contract.copy_name("Walk", ["Walk", "walk  COPY"]) == "Walk copy 2"
    assert len(contract.copy_name("x" * 60, [])) <= 60


def test_edited_text_names_the_surface_and_the_time() -> None:
    assert contract.edited_text("2026-12-02T14:05:00+00:00", "phone").startswith("phone, ")
    assert contract.edited_text("2026-12-02T14:05:00+00:00", "desktop").startswith("PC, ")
    assert contract.edited_text("garbage", "phone") == "phone"
