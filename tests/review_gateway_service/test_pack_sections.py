"""PHONE-CONTROL P3 at the gateway: the ``packs`` and ``pack/<id>[/<page>]`` sections it keeps and shows, deciding
nothing from them, and a ``run_pack`` request it holds for the PC."""

from __future__ import annotations

import pytest

from tests.review_gateway_service.test_actions import summary
from tests.review_gateway_service.test_catalog_sections import put, queue_rig, section  # noqa: F401

PACK = "0123456789abcdef"
LISTED = {
    "id": PACK,
    "label": "Forest walk",
    "digest": "d" * 64,
    "row_count": 2,
    "pages": 1,
    "rows": [
        {
            "index": 1,
            "label": "misty path",
            "positive": "misty path, golden light",
            "has_negative": True,
        },
        {"index": 2, "label": "old oak", "positive": "old oak", "has_negative": False, "cut": True},
    ],
}
ROW = {"index": 1, "positive": "misty path", "negative": "blurry", "loras": 1, "embeddings": 0}
PAGE = {"pack": PACK, "digest": "d" * 64, "page": 1, "pages": 2, "rows": [ROW]}


def test_the_pack_list_and_a_packs_pages_are_shown_to_a_queueing_phone(queue_rig) -> None:  # noqa: F811
    for name, body in (
        ("packs", {"packs": [LISTED]}),
        (f"pack/{PACK}", PAGE),
        (f"pack/{PACK}/2", {**PAGE, "page": 2}),
    ):
        sent = section(queue_rig, name=name, body=body)
        assert put(queue_rig, sent).status_code == 200, name
        assert queue_rig.phone.get(f"/api/catalog/{name}").json()["body"] == body


@pytest.mark.parametrize(
    "change",
    [
        {"label": "packs/forest"},
        {"label": "C:\\packs\\forest"},
        {"id": "../x"},
        {"path": "C:/packs/forest.json"},
        {"rows": [{**LISTED["rows"][0], "positive": "x" * 1001}]},
        {"rows": [{**LISTED["rows"][0], "label": "a/b"}]},
        {"pages": 0},
    ],
)
def test_a_pack_list_outside_the_contract_is_refused(queue_rig, change) -> None:  # noqa: F811
    sent = section(queue_rig, name="packs", body={"packs": [{**LISTED, **change}]})

    assert put(queue_rig, sent).status_code == 422


@pytest.mark.parametrize(
    "change",
    [
        {"rows": [{**ROW, "positive": "x" * 4001}]},
        {"rows": [{**ROW, "negative": "x" * 2001}]},
        {"rows": [{**ROW, "file": "C:/x.png"}]},
        {"pack": "forest"},
        {"page": 0},
    ],
)
def test_a_pack_page_outside_the_contract_is_refused(queue_rig, change) -> None:  # noqa: F811
    sent = section(queue_rig, name=f"pack/{PACK}", body={**PAGE, **change})

    assert put(queue_rig, sent).status_code == 422


def test_a_run_pack_request_is_held_for_the_pc(queue_rig) -> None:  # noqa: F811
    body = {
        "control": "run_pack",
        "target": {"pack": PACK, "digest": "d" * 64},
        "params": {
            "step": "queue",
            "rows": [1, 2],
            "row_edits": {"2": {"positive": "old oak in the snow"}},
            "settings": {"loop_count": 2},
            "settings_version": 1,
        },
        "idempotency_key": "k" * 32,
    }

    response = queue_rig.phone.post("/api/controls", json=body)

    assert response.status_code == 200, response.text
    [record] = [r for r in queue_rig.outbox()["records"] if r["kind"] == "control_request"]
    assert record["control_request"]["params"]["row_edits"] == {
        "2": {"positive": "old oak in the snow"}
    }


def test_the_staging_seed_publishes_a_valid_sample_pack_with_the_runs_settings() -> None:
    from review_gateway.contract import Contract

    from src.app.phone_control.sections import envelope
    from src.app.review_gateway_protocol import utc_now
    from tests.review_gateway_service.conftest import SCHEMA_PATH
    from tests.review_gateway_service.test_stage_review_lists import _Client
    from tools.review_gateway_stage import pack_fixture, seed

    contract = Contract(SCHEMA_PATH)
    sections = {found.name: found for found in pack_fixture()}
    for found in sections.values():
        payload = envelope(found, utc_now())
        contract.validate("catalog_section", payload)
        contract.validate("section_body_" + found.name.split("/")[0], payload["body"])
    [pack] = sections["packs"].body["packs"]
    assert (pack["label"], pack["row_count"], pack["pages"]) == ("Staging pack", 6, 1)
    assert f"pack/{pack['id']}" in sections
    targets = [found["target"] for found in sections["settings"].body["sets"]]
    assert "run_pack" in targets and "fix_face" in targets  # the rework sets stay beside it

    older = _Client(set())
    seed(older)  # type: ignore[arg-type]
    assert "packs" not in [name for name, _payload in older.sections]
    newer = _Client({"catalog_sections"})
    seed(newer)  # type: ignore[arg-type]
    assert {"packs", "settings", f"pack/{pack['id']}"} <= {
        name for name, _payload in newer.sections
    }


def test_a_pages_slots_and_a_runs_variations_cross_the_gateway(queue_rig) -> None:  # noqa: F811
    """PHONE-PACK-VARIATIONS: the slots are kept with the page and ``row_slots`` is held for the PC."""

    slots = [{"name": "weather", "count": 2, "values": ["rain", "fog"]}]
    page = {**PAGE, "slots": slots, "plain_variations": 2}
    assert put(queue_rig, section(queue_rig, name=f"pack/{PACK}", body=page)).status_code == 200
    assert queue_rig.phone.get(f"/api/catalog/pack/{PACK}").json()["body"] == page

    changed = [{"row": 1, "name": "weather", "values": ["rain", "hail"]}]
    body = {
        "control": "run_pack",
        "target": {"pack": PACK, "digest": "d" * 64},
        "params": {"step": "queue", "rows": [1], "row_slots": changed},
        "idempotency_key": "v" * 32,
    }
    response = queue_rig.phone.post("/api/controls", json=body)

    assert response.status_code == 200, response.text
    [record] = [r for r in queue_rig.outbox()["records"] if r["kind"] == "control_request"]
    assert record["control_request"]["params"]["row_slots"] == changed
    body["params"]["row_slots"] = [{"row": 1, "name": "weather", "values": ["x"], "path": "y"}]
    body["idempotency_key"] = "w" * 32
    assert queue_rig.phone.post("/api/controls", json=body).status_code == 422


def test_an_ask_about_a_packs_row_and_its_variations_reach_the_phone(queue_rig) -> None:  # noqa: F811
    body = {
        "control": "assist",
        "target": {"pack": PACK, "digest": "d" * 64},
        "params": {"step": "prepare", "ask": "slot_proposal", "for": "pack_row", "row": 1},
        "idempotency_key": "a" * 32,
    }
    record_id = queue_rig.phone.post("/api/controls", json=body).json()["record_id"]
    queue_rig.outbox()
    answer = {
        "ask": "slot_proposal",
        "for": "pack_row",
        "suggestion_id": "a" * 32,
        "said": "",
        "variations": [{"name": "weather", "values": ["hail", "sleet"]}],
        "by": "local",
        "preview": False,
    }
    receipt = {
        "action_summary": summary(
            "assist", job_count=0, queue_position="none", title="Variation ideas"
        ),
        "result": {"assist": answer},
    }

    assert queue_rig.acknowledge(record_id, receipt=receipt).status_code == 200
    read = queue_rig.phone.get(f"/api/actions/{record_id}").json()
    assert read["receipt"]["result"]["assist"] == answer
