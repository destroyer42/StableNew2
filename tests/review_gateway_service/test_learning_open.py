"""LEARN-PHONE-OPEN at the gateway: the ``learned`` section's open-experiment block and closed list, and the five new
acts of the ``learned`` control (``rate``, ``rate_all``, ``close``, ``close_all``, ``reopen``). The gateway checks
shapes and holds requests; it decides nothing, has no Learning code and no queue."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from review_gateway.contract import Contract

from tests.review_gateway_service.conftest import SCHEMA_PATH
from tests.review_gateway_service.test_catalog_sections import put, section
from tests.review_gateway_service.test_control_requests import control, read
from tests.review_gateway_service.test_learned_section import body, card
from tests.review_gateway_service.test_stage_review_lists import _Client

CARD = "prp-" + "1" * 16
REVISION = "2" * 24
EXPERIMENT = "sweep-1"


def item(**changes) -> dict:
    return {
        "id": EXPERIMENT,
        "name": "Steps on a lighthouse",
        "state": "awaiting",
        "label": "Awaiting ratings (3 more needed)",
        "unrated": 9,
        "revision": REVISION,
        "rate": "offer",
        "task": "",
        **changes,
    }


def opened(**changes) -> dict:
    return {
        "awaiting": 1,
        "finished": 0,
        "offer": 1,
        "rate_revision": REVISION,
        "close_revision": REVISION,
        "items": [item()],
        "more": 0,
        **changes,
    }


def finish_card(**changes) -> dict:
    return card(
        kind="finish_or_close",
        title="Finish or close 1 open experiment(s)",
        acts=["not_now", "never"],
        evidence_class="controlled",
        open=opened(**changes),
    )


def closed_entry(**changes) -> dict:
    return {"id": EXPERIMENT, "proposal": CARD, "name": "Steps", "date": "2026-12-04", **changes}


@pytest.fixture
def queue_rig(rig):
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def test_the_health_answer_lists_learning_open(rig) -> None:
    assert "learning_open" in rig.sync.get("/sync/v1/health").json()["features"]


def test_the_open_block_and_the_closed_list_are_kept_and_shown_to_a_queueing_phone(
    queue_rig,
) -> None:
    sent = section(queue_rig, "learned", body(cards=[finish_card()], closed=[closed_entry()]))

    assert put(queue_rig, sent).status_code == 200

    stored = queue_rig.phone.get("/api/catalog/learned").json()["body"]
    assert stored["cards"][0]["open"]["items"][0]["id"] == EXPERIMENT
    assert stored["closed"] == [closed_entry()]


@pytest.mark.parametrize(
    "change",
    [
        {"cards": [finish_card(items=[item(rate="maybe")])]},
        {"cards": [finish_card(items=[item(revision="xyz")])]},
        {"cards": [finish_card(items=[item(task="Not A Task")])]},
        {"cards": [finish_card(items=[item(name="see a/b")])]},
        {"cards": [finish_card(items=[item(path="C:\\x")])]},
        {"cards": [finish_card(items=[item(id=f"e{n}") for n in range(61)])]},
        {"cards": [finish_card(rate_revision="short")]},
        {"cards": [finish_card(extra=1)]},
        {"closed": [closed_entry()] * 11},
        {"closed": [closed_entry(name="see a/b")]},
        {"closed": [closed_entry(proposal="nope")]},
        {"closed": [{"id": EXPERIMENT}]},
    ],
)
def test_an_open_block_outside_the_contract_is_refused(queue_rig, change) -> None:
    response = put(queue_rig, section(queue_rig, "learned", body(**change)))

    assert response.status_code == 422, response.text
    assert queue_rig.phone.get("/api/catalog/learned").status_code == 404


@pytest.mark.parametrize(
    "params",
    [
        {"step": "queue", "act": "rate", "experiment": EXPERIMENT, "revision": REVISION},
        {"step": "prepare", "act": "rate_all", "revision": REVISION},
        {"step": "prepare", "act": "close", "experiment": EXPERIMENT, "revision": REVISION},
        {"step": "prepare", "act": "close_all", "revision": REVISION},
        {"step": "queue", "act": "reopen", "experiment": EXPERIMENT},
    ],
)
def test_an_open_experiment_act_is_held_for_the_pc(queue_rig, params) -> None:
    response = control(queue_rig, "learned", {"proposal": CARD}, params)

    assert response.status_code == 200, response.text
    [record] = queue_rig.outbox()["records"]
    assert record["control_request"] == {
        "control": "learned",
        "target": {"proposal": CARD},
        "params": params,
    }


@pytest.mark.parametrize(
    "params",
    [
        {"step": "prepare", "act": "rate", "revision": REVISION},
        {"step": "prepare", "act": "rate", "experiment": EXPERIMENT},
        {"step": "prepare", "act": "close", "revision": REVISION},
        {"step": "prepare", "act": "close", "experiment": EXPERIMENT},
        {"step": "prepare", "act": "rate_all"},
        {"step": "prepare", "act": "close_all"},
        {"step": "queue", "act": "reopen"},
        {"step": "queue", "act": "reopen", "experiment": "a/b"},
        {"step": "queue", "act": "reopen", "experiment": "x" * 65},
        {"step": "prepare", "act": "delete", "experiment": EXPERIMENT, "revision": REVISION},
        {"step": "prepare", "act": "close_all", "revision": REVISION, "values": [1]},
    ],
)
def test_an_open_experiment_act_outside_the_contract_is_refused(queue_rig, params) -> None:
    response = control(queue_rig, "learned", {"proposal": CARD}, params)

    assert response.status_code == 422, response.text
    assert queue_rig.outbox()["records"] == []


@pytest.mark.parametrize(
    "act",
    ["rate", "rate_all", "close", "close_all", "reopen"],
)
def test_the_pcs_words_for_each_act_reach_the_phone(queue_rig, act) -> None:
    record_id = control(
        queue_rig,
        "learned",
        {"proposal": CARD},
        {"step": "queue", "act": "reopen", "experiment": EXPERIMENT},
    ).json()["record_id"]
    queue_rig.outbox()
    result = {"act": act, "message": "Done on the PC."}

    response = queue_rig.acknowledge(record_id, receipt={"result": {"learned": result}})

    assert response.status_code == 200, response.text
    assert read(queue_rig, record_id)["receipt"]["result"]["learned"] == result


def test_the_staging_fixture_with_open_work_is_a_valid_section() -> None:
    from src.app.phone_control.sections import envelope
    from tools.review_gateway_stage import learned_fixture

    found = learned_fixture(open_work=True)
    contract = Contract(SCHEMA_PATH)
    contract.validate("section_body_learned", found.body)
    contract.validate("catalog_section", envelope(found, datetime.now(UTC)))
    [finish] = [c for c in found.body["cards"] if c["kind"] == "finish_or_close"]
    assert finish["open"]["offer"] == 1 and "To rate" in finish["will"]
    assert [entry["id"] for entry in found.body["closed"]] == ["stage-closed-1"]


def test_the_seed_sends_the_open_block_only_to_a_gateway_with_learning_open() -> None:
    from tools.review_gateway_stage import seed

    loop = _Client({"catalog_sections", "learning_loop"})
    seed(loop)  # type: ignore[arg-type]
    [plain] = [payload for name, payload in loop.sections if name == "learned"]
    assert "closed" not in plain["body"]
    assert not [c for c in plain["body"]["cards"] if c["kind"] == "finish_or_close"]

    newest = _Client({"catalog_sections", "learning_loop", "learning_open"})
    seed(newest)  # type: ignore[arg-type]
    [full] = [payload for name, payload in newest.sections if name == "learned"]
    assert [c for c in full["body"]["cards"] if c["kind"] == "finish_or_close"][0]["open"]
