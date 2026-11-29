"""PHONE-CONTROL P6 at the gateway: the ``learning`` section, the Learning controls' answers, and the staging seed."""

from __future__ import annotations

import pytest
from review_gateway.contract import Contract

from tests.review_gateway_service.conftest import SCHEMA_PATH
from tests.review_gateway_service.test_catalog_sections import put, section
from tests.review_gateway_service.test_stage_review_lists import _Client

PROPOSAL = {
    "id": "evidence800-" + "1" * 32,
    "title": "Steps: 30, 50",
    "why": "unknown: no reviewed claim.",
    "variable": "steps",
    "values": ["30", "50"],
    "job_count": 2,
    "images": 12,
}
EXPERIMENT = {
    "id": "phone-" + "2" * 32,
    "title": "Phone test: CFG Scale 5 vs 7",
    "variable": "CFG Scale",
    "values": ["5", "7"],
    "state": "review",
    "outcome": "Awaiting ratings",
    "images": 4,
    "rated": 1,
    "phone": True,
    "rate": "learn-" + "3" * 32,
}
VARIABLE = {
    "key": "cfg_scale",
    "label": "CFG Scale",
    "stage": "txt2img",
    "kind": "number",
    "min": 1,
    "max": 30,
    "step": 0.5,
}


def body(**changes) -> dict:
    return {
        "model": "juggernautXL.safetensors",
        "variables": [VARIABLE],
        "limits": {"values": [2, 8], "images": [1, 4]},
        "proposals": [PROPOSAL],
        "experiments": [EXPERIMENT],
        "objectives": [{"id": "better_setting", "label": "Find a better setting"}],
        **changes,
    }


@pytest.fixture
def queue_rig(rig):
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def test_the_learning_section_is_kept_and_shown_to_a_queueing_phone(queue_rig) -> None:
    sent = section(queue_rig, "learning", body())

    assert put(queue_rig, sent).status_code == 200

    assert queue_rig.phone.get("/api/catalog/learning").json()["body"] == sent["body"]


@pytest.mark.parametrize(
    "change",
    [
        {"model": "C:\\models\\juggernaut.safetensors"},
        {"proposals": [PROPOSAL] * 21},
        {"experiments": [EXPERIMENT] * 21},
        {"proposals": [{**PROPOSAL, "why": "see a/b"}]},
        {"proposals": [{**PROPOSAL, "job_count": 9}]},
        {"experiments": [{**EXPERIMENT, "state": "done"}]},
        {"experiments": [{**EXPERIMENT, "prompt": "a lighthouse"}]},
        {"experiments": [{**EXPERIMENT, "rate": "../x"}]},
        {"variables": [{**VARIABLE, "kind": "lora"}]},
        {"variables": [{**VARIABLE, "stage": "img2img"}]},
        {"limits": {"values": [2, 9], "images": [1, 4]}},
        {"extra": 1},
    ],
)
def test_a_learning_section_outside_the_contract_is_refused(queue_rig, change) -> None:
    response = put(queue_rig, section(queue_rig, "learning", body(**change)))

    assert response.status_code == 422, response.text
    assert queue_rig.phone.get("/api/catalog/learning").status_code == 404


@pytest.mark.parametrize("control", ["learning_experiment", "learning_proposal"])
@pytest.mark.parametrize(
    "result, status",
    [({"experiment": "phone-" + "2" * 32}, 200), ({"experiment": "C:/x"}, 422), ({"jobs": 1}, 422)],
)
def test_a_learning_answer_names_only_its_experiment(queue_rig, control, result, status) -> None:
    item = queue_rig.publish("one") if control == "learning_experiment" else None
    target = {"item": item} if item else {"proposal": PROPOSAL["id"]}
    params = {"step": "prepare"}
    if control == "learning_experiment":
        params.update(variable="cfg_scale", values=[5, 7], images_per_value=2)
    record = queue_rig.phone.post(
        "/api/controls",
        json={"control": control, "target": target, "params": params, "idempotency_key": "b" * 32},
    ).json()

    response = queue_rig.sync.post(
        "/sync/v1/acknowledgements",
        json={
            "schema_version": "stablenew.review-gateway-sync.v1",
            "type": "acknowledgement",
            "record_id": record["record_id"],
            "outcome": "applied",
            "acknowledged_at": queue_rig.clock.stamp(),
            "receipt": {"result": {control: result}},
        },
    )

    assert response.status_code == status, response.text


def test_the_staging_learning_fixture_is_a_valid_section() -> None:
    from src.app.phone_control.sections import envelope
    from tools.review_gateway_stage import learning_fixture

    found = learning_fixture()
    contract = Contract(SCHEMA_PATH)
    contract.validate("section_body_learning", found.body)
    from datetime import UTC, datetime

    contract.validate("catalog_section", envelope(found, datetime.now(UTC)))
    assert found.body["proposals"] and len(found.body["experiments"]) == 2
    assert found.body["experiments"][0]["rate"] == "stage-pairs"


def test_the_seed_sends_the_learning_section_only_to_a_gateway_with_sections() -> None:
    from tools.review_gateway_stage import seed

    older = _Client(set())
    seed(older)  # type: ignore[arg-type]
    assert "learning" not in [name for name, _payload in older.sections]

    newer = _Client({"catalog_sections"})
    seed(newer)  # type: ignore[arg-type]
    assert [name for name, _payload in newer.sections].count("learning") == 1
