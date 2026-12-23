"""PMF-5 at the gateway: which requests to save a pack's own words reach the PC."""

from __future__ import annotations

import pytest

from tests.review_gateway_service.test_control_requests import (  # noqa: F401 - queue_rig is a fixture
    PACK,
    REVISION,
    control,
    queue_rig,
)

NAME = "pack_words_save"
SAVE = {"step": "prepare", "row": 2, "family": "z_image", "text": "An old oak."}


def test_a_save_reaches_the_pc_as_it_was_typed(queue_rig) -> None:  # noqa: F811
    params = {**SAVE, "text": "x" * 4000, "negative": ""}
    response = control(queue_rig, NAME, PACK, params)
    assert response.status_code == 200, response.text
    [record] = queue_rig.outbox()["records"]
    assert record["control_request"] == {"control": NAME, "target": PACK, "params": params}


def test_a_phone_that_is_not_paired_or_may_not_queue_cannot_save(rig) -> None:
    rig.publish()
    assert control(rig, NAME, PACK, SAVE).status_code == 401
    rig.pair()  # review only
    assert control(rig, NAME, PACK, SAVE).status_code == 403
    assert rig.outbox()["records"] == []


@pytest.mark.parametrize(
    "change",
    [
        {"text": "x" * 4001},
        {"negative": "x" * 2001},
        {"row": 0},
        {"row": 201},
        {"family": "../x"},
        {"family": None},
        {"path": "x"},
        {"settings": {"steps": 3}},
        {"use_basic": ["loras"]},
        {"use_basic": []},
        {"step": "queue"},  # it never waits for the PC
        {"step": "confirm"},
        {"step": "confirm", "prepared_record": "x", "summary_revision": REVISION},
    ],
)
def test_a_save_outside_the_field_list_or_its_sizes_is_refused(queue_rig, change) -> None:  # noqa: F811
    assert control(queue_rig, NAME, PACK, {**SAVE, **change}).status_code == 422
    assert queue_rig.outbox()["records"] == []


def test_a_save_changes_something_and_names_one_published_pack(queue_rig) -> None:  # noqa: F811
    empty = {key: value for key, value in SAVE.items() if key != "text"}
    assert control(queue_rig, NAME, PACK, empty).status_code == 422
    for target in ({}, {**PACK, "path": "x"}, {"pack": "forest.json", "digest": "c" * 64}):
        assert control(queue_rig, NAME, target, SAVE).status_code == 422
    assert queue_rig.outbox()["records"] == []
