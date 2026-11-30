"""LEARN-LOOP LOOP-3 at the gateway: the ``learned`` section, the ``learned`` control, a Learning test's ``card`` and
the staging seed. The gateway checks shapes and holds requests; it decides nothing and has no queue
(``test_deploy_contract.py`` keeps its imports to itself and its pins)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from review_gateway.contract import Contract

from tests.review_gateway_service.conftest import SCHEMA_PATH
from tests.review_gateway_service.test_catalog_sections import put, section
from tests.review_gateway_service.test_control_requests import control, read
from tests.review_gateway_service.test_stage_review_lists import _Client

CARD = "prp-" + "1" * 16
REVISION = "2" * 24
DECISION = "00000000-0000-4000-8000-000000000001"


def card(**changes) -> dict:
    return {
        "id": CARD,
        "revision": REVISION,
        "kind": "test_this",
        "title": "Test CFG Scale on juggernaut",
        "will": "Test it prepares at most 16 pictures.",
        "why": ["CFG 7: kept more often."],
        "evidence": "80 of your Keep and Delete decisions",
        "evidence_class": "observational",
        "limitation": "Observed, not tested.",
        "acts": ["test", "not_now", "never"],
        "test": {"model": "juggernaut", "model_key": "juggernaut", "variable": "cfg_scale"},
        **changes,
    }


def body(**changes) -> dict:
    return {
        "scope": "Used when this model is picked in the Pipeline tab.",
        "cards": [card()],
        "more": 0,
        "hidden": 0,
        "changes": [
            {
                "id": DECISION,
                "proposal": CARD,
                "headline": "The recipe became Steps 40.",
                "because": "A controlled finding.",
                "keep": "Keep rate since: not enough yet.",
                "undo": True,
            }
        ],
        "problems": [],
        **changes,
    }


@pytest.fixture
def queue_rig(rig):
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def test_the_health_answer_lists_learning_loop(rig) -> None:
    assert "learning_loop" in rig.sync.get("/sync/v1/health").json()["features"]


def test_the_learned_section_is_kept_and_shown_to_a_queueing_phone(queue_rig) -> None:
    sent = section(queue_rig, "learned", body())

    assert put(queue_rig, sent).status_code == 200

    assert queue_rig.phone.get("/api/catalog/learned").json()["body"] == sent["body"]


@pytest.mark.parametrize(
    "change",
    [
        {"cards": [card()] * 13},
        {"cards": [card(title="see a/b")]},
        {"cards": [card(acts=["make_default"])]},
        {"cards": [card(kind="video_run")]},
        {"cards": [card(prompt="a lighthouse")]},
        {"cards": [card(test={"model": "C:\\m", "model_key": "m", "variable": ""})]},
        {"changes": [{"id": DECISION}]},
        {"extra": 1},
    ],
)
def test_a_learned_section_outside_the_contract_is_refused(queue_rig, change) -> None:
    response = put(queue_rig, section(queue_rig, "learned", body(**change)))

    assert response.status_code == 422, response.text
    assert queue_rig.phone.get("/api/catalog/learned").status_code == 404


@pytest.mark.parametrize(
    "params",
    [
        {"step": "prepare", "act": "accept", "revision": REVISION},
        {"step": "queue", "act": "not_now", "revision": REVISION},
        {"step": "prepare", "act": "never", "revision": REVISION},
        {"step": "prepare", "act": "undo", "decision": DECISION},
    ],
)
def test_a_learned_act_is_held_for_the_pc(queue_rig, params) -> None:
    response = control(queue_rig, "learned", {"proposal": CARD}, params)

    assert response.status_code == 200, response.text
    [record] = queue_rig.outbox()["records"]
    assert record["control_request"] == {
        "control": "learned",
        "target": {"proposal": CARD},
        "params": params,
    }


@pytest.mark.parametrize(
    "target, params",
    [
        ({"proposal": CARD}, {"step": "prepare"}),
        ({"proposal": CARD}, {"step": "prepare", "act": "accept"}),
        ({"proposal": CARD}, {"step": "prepare", "act": "undo", "revision": REVISION}),
        ({"proposal": CARD}, {"step": "prepare", "act": "make_default", "revision": REVISION}),
        ({"pack": "0123456789abcdef"}, {"step": "queue", "act": "never", "revision": REVISION}),
        (
            {"proposal": CARD},
            {"step": "queue", "act": "never", "revision": REVISION, "values": [1]},
        ),
    ],
)
def test_a_learned_act_outside_the_contract_is_refused(queue_rig, target, params) -> None:
    response = control(queue_rig, "learned", target, params)

    assert response.status_code == 422, response.text
    assert queue_rig.outbox()["records"] == []


@pytest.mark.parametrize(
    "result, status",
    [
        ({"act": "accept", "message": "Made it the recipe."}, 200),
        ({"why": "The evidence changed since this card was shown."}, 200),
        ({"why": "see C:\\x"}, 422),
        ({"jobs": 1}, 422),
    ],
)
def test_the_pcs_words_reach_the_phone(queue_rig, result, status) -> None:
    record_id = control(
        queue_rig,
        "learned",
        {"proposal": CARD},
        {"step": "queue", "act": "not_now", "revision": REVISION},
    ).json()["record_id"]
    queue_rig.outbox()

    response = queue_rig.acknowledge(record_id, receipt={"result": {"learned": result}})

    assert response.status_code == status, response.text
    if status == 200:
        assert read(queue_rig, record_id)["receipt"]["result"]["learned"] == result


def test_a_learning_test_may_name_its_card(queue_rig) -> None:
    item = queue_rig.publish("one")
    params = {"step": "prepare", "variable": "cfg_scale", "values": [5, 7], "images_per_value": 2}
    named = {**params, "card": {"id": CARD, "revision": REVISION}}

    assert control(queue_rig, "learning_experiment", {"item": item}, named).status_code == 200
    wrong = {**params, "card": {"id": CARD}}
    assert control(queue_rig, "learning_experiment", {"item": item}, wrong).status_code == 422


def test_the_staging_learned_fixture_is_a_valid_section() -> None:
    from src.app.phone_control.sections import envelope
    from tools.review_gateway_stage import learned_fixture

    found = learned_fixture()
    contract = Contract(SCHEMA_PATH)
    contract.validate("section_body_learned", found.body)
    contract.validate("catalog_section", envelope(found, datetime.now(UTC)))
    assert [entry["kind"] for entry in found.body["cards"]] == [
        "make_default",
        "test_this",
        "prompt_note",
    ]
    [change] = found.body["changes"]
    assert change["undo"] and "not enough yet" in change["keep"]


def test_the_seed_sends_the_learned_section_only_to_a_gateway_with_learning_loop() -> None:
    from tools.review_gateway_stage import seed

    older = _Client({"catalog_sections"})
    seed(older)  # type: ignore[arg-type]
    assert "learned" not in [name for name, _payload in older.sections]

    newer = _Client({"catalog_sections", "learning_loop"})
    seed(newer)  # type: ignore[arg-type]
    assert [name for name, _payload in newer.sections].count("learned") == 1
