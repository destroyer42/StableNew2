"""RECIPES-3 RC-1 on the PC: the order bound of 1,000 and the merge of a phone order into a longer stored one.

RC-0 deferred both (design 6.7): the desktop can order more recipes than the phone's 200, and a phone that sends its
own 200 must leave every id it did not send where it was. Hermetic: a real profile service over a temporary store and
the phone handler's own compile and apply.
"""

from __future__ import annotations

import pytest

from src.app.clip_recipe_library import RecipeChanged, RecipeInvalid, library_for
from src.app.phone_control.plan import ActionRefused
from src.app.review_gateway_protocol import ControlRequest
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.identity import ModelIdentityResolver
from src.generation_profiles.recipe_order import (
    ORDER_MAX,
    PHONE_ORDER_MAX,
    clean_order,
    load_order,
    merge_order,
    save_order,
)
from tests.app import test_phone_control_recipes as saved
from tests.app.test_phone_control_recipes import _compile, _handler

context, picture, service = saved.context, saved.picture, saved.service  # the P5 fixtures


def _made(service, name):
    return service.video_recipes.save(name, "make_video", {"motion": name})


def _order_request(order, seen):
    return ControlRequest(
        "recipe_order", "queue", {"recipe": None}, {"order": order, "order_revision": seen}
    )


# -- the pure merge --------------------------------------------------------------------------------------------------


def test_merge_puts_the_sent_ids_in_their_own_slots_and_leaves_the_rest():
    shown = ["a", "b", "c", "d", "e"]
    assert merge_order(shown, ["e", "c"]) == ("a", "b", "e", "d", "c")
    assert merge_order(shown, ["b", "a"]) == ("b", "a", "c", "d", "e")
    assert merge_order(shown, shown) == tuple(shown)


def test_merge_ignores_unknown_and_repeated_ids_and_is_cut_to_the_bound():
    assert merge_order(["a", "b", "c"], ["c", "gone", "a", "c"]) == ("c", "b", "a")
    assert merge_order(["a", "b"], ["gone"]) == ("a", "b")
    long = [f"id{n}" for n in range(ORDER_MAX + 5)]
    assert len(merge_order(long, long[::-1])) == ORDER_MAX


# -- the bound ---------------------------------------------------------------------------------------------------------


def test_the_stored_order_holds_a_thousand_ids_and_no_more(service):
    ids = [f"clip-{n:04d}" for n in range(ORDER_MAX)]
    saved_order = save_order(service.store, ids, receipt="big")
    assert load_order(service.store).order == tuple(ids)
    assert saved_order.revision == 1
    with pytest.raises(ProfileError):
        clean_order([*ids, "one-more"])
    with pytest.raises(ProfileError):
        clean_order(ids, PHONE_ORDER_MAX)  # the phone's own bound is still 200


def test_a_phone_order_of_more_than_two_hundred_is_still_refused(service, context):
    handler = _handler(service)
    ids = [f"clip-{n:04d}" for n in range(PHONE_ORDER_MAX + 1)]
    with pytest.raises(ActionRefused) as refused:
        _compile(handler, context, _order_request(ids, 0))
    assert refused.value.detail == "setting_invalid"


# -- the phone's order joins the stored one -----------------------------------------------------------------------------


def test_a_phone_order_of_some_recipes_leaves_the_others_where_they_are(service, context):
    handler = _handler(service)
    names = ["One", "Two", "Three", "Four", "Five"]
    recipes = [_made(service, name) for name in names]
    ids = [recipe.recipe_id for recipe in recipes]
    library = library_for(service)
    library.reorder_slots(ids, 0, surface="desktop")  # stored: One .. Five

    # The phone saw only the first three (its own bound) and swaps One and Three.
    compiled = _compile(handler, context, _order_request([ids[2], ids[1], ids[0]], 1))
    compiled.apply("receipt-merge")

    assert load_order(service.store).order == (ids[2], ids[1], ids[0], ids[3], ids[4])


def test_a_phone_order_leaves_a_picture_recipe_in_its_place(service, context):
    model = ModelIdentityResolver().resolve("m.safetensors").identity
    look = service.store.save_custom("Look", model, {"steps": 20})
    first, second = _made(service, "First"), _made(service, "Second")
    library = library_for(service)
    shown = [first.recipe_id, look.profile_id, second.recipe_id]
    library.reorder_slots(shown, 0, surface="desktop")

    handler = _handler(service)
    compiled = _compile(handler, context, _order_request([second.recipe_id, first.recipe_id], 1))
    compiled.apply("receipt-picture")

    assert load_order(service.store).order == (second.recipe_id, look.profile_id, first.recipe_id)


def test_the_phone_result_count_stays_within_its_wire_bound(service, context):
    handler = _handler(service)
    ids = []
    for number in range(3):
        ids.append(_made(service, f"R{number}").recipe_id)
    stored = [*ids, *(f"clip-gone-{n}" for n in range(PHONE_ORDER_MAX + 50))]
    save_order(service.store, stored, receipt="long")
    order_revision = load_order(service.store).revision

    compiled = _compile(handler, context, _order_request(ids[::-1], order_revision))
    result = compiled.apply("receipt-count")

    assert result["count"] <= PHONE_ORDER_MAX
    assert result["order_revision"] == order_revision + 1


# -- the desktop's reorder ---------------------------------------------------------------------------------------------


def test_the_desktop_moves_one_group_without_moving_the_others(service):
    model = ModelIdentityResolver().resolve("m.safetensors").identity
    look = service.store.save_custom("Look", model, {"steps": 20})
    clip_one = _made(service, "Clip one")
    clip_two = _made(service, "Clip two")
    cont = service.video_recipes.save("Cont", "continue_clip", {"motion": "next"})
    library = library_for(service)
    library.reorder_slots(
        [clip_one.recipe_id, look.profile_id, clip_two.recipe_id, cont.recipe_id], 0
    )

    now = library.reorder_slots([clip_two.recipe_id, clip_one.recipe_id], 1, surface="desktop")

    assert now.order == (clip_two.recipe_id, look.profile_id, clip_one.recipe_id, cont.recipe_id)
    assert now.revision == 2


def test_a_desktop_reorder_of_a_stale_order_is_refused_and_writes_nothing(service):
    one, two = _made(service, "One"), _made(service, "Two")
    library = library_for(service)
    library.reorder_slots(
        [one.recipe_id, two.recipe_id], 0, surface="phone"
    )  # the phone ordered meanwhile

    with pytest.raises(RecipeChanged):
        library.reorder_slots([two.recipe_id, one.recipe_id], 0, surface="desktop")
    assert load_order(service.store).order == (one.recipe_id, two.recipe_id)
    with pytest.raises(RecipeInvalid):
        library.reorder_slots(["clip-not-stored"], 1, surface="desktop")


def test_a_replayed_desktop_reorder_is_answered_not_applied_twice(service):
    one, two = _made(service, "One"), _made(service, "Two")
    library = library_for(service)
    first = library.reorder_slots([two.recipe_id, one.recipe_id], 0, receipt="r-1")

    again = library.reorder_slots([two.recipe_id, one.recipe_id], 0, receipt="r-1")

    assert again.revision == first.revision == 1
