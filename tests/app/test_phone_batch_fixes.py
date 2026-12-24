"""PHONE-BATCH PB-3a on the PC: ``params.batch`` on a phone fix.

The phone sends one request per picture (its own prepare, its own revision, its own confirm); what a batch adds is a
reference shared by the whole selection. Hermetic: the real sync codec and schema, the real fix compiler over temporary
pictures, and the real batch-membership reader. Nothing is queued to a backend.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator, ValidationError
from PIL import Image

from src.app import review_gateway_protocol as protocol
from src.app.phone_control.plan import CompiledAction
from src.app.review_gateway_actions import ActionInput, _Ask, _provenance
from src.app.review_gateway_protocol import ProtocolError, parse_record, utc_text
from src.queue.batch_membership import BatchKind, MembershipState, resolve_batch_membership
from tests.app.test_review_gateway_actions import Env
from tests.app.test_review_gateway_offline_queue import Env as OfflineEnv
from tests.app.test_review_gateway_rework_settings import (  # noqa: F401 - fixtures used by name
    NESTED,
    _compiler,
    _digest,
    _hermetic_edits,
)
from tests.review_gateway_service.conftest import SCHEMA_PATH

SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
ITEM = {"library_id": "a" * 32, "sha256": "b" * 64}
BATCH_ID = "3f2c0a52-7d0e-4a62-9d0c-5a1f6f0c9b11"
FIXES = ("fix_face", "fix_hands", "fix_both")


def _record(params: dict, action: str = "fix_hands") -> dict:
    return {
        "record_id": str(uuid.uuid4()),
        "idempotency_key": uuid.uuid4().hex,
        "device_id": "phone-device-01",
        "created_at": utc_text(datetime.now(UTC)),
        "target": ITEM,
        "kind": "action_request",
        "action_request": {"action": action, "params": params},
    }


def _valid(raw: dict) -> None:
    Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": "#/$defs/outbox_record"}).validate(raw)


def _batch(index: int = 0, count: int = 3) -> dict:
    return {"id": BATCH_ID, "index": index, "count": count}


# -- the codec and the schema -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("action", FIXES)
@pytest.mark.parametrize("step", ["prepare", "queue"])
def test_a_fix_may_name_its_batch_on_prepare_or_queue(action, step):
    raw = _record({"step": step, "batch": _batch(2, 3)}, action)

    _valid(raw)
    request = parse_record(raw).action_request

    assert request.batch == (BATCH_ID, 2, 3)
    assert ActionInput.of(request).batch == (BATCH_ID, 2, 3)


def test_a_request_without_a_batch_has_none():
    request = parse_record(_record({"step": "prepare"})).action_request
    assert request.batch is None and ActionInput.of(request) == ActionInput()


@pytest.mark.parametrize(
    "batch",
    [
        {"id": BATCH_ID, "index": -1, "count": 3},
        {"id": BATCH_ID, "index": 0, "count": 51},  # OD-B1: 50 at most
        {"id": BATCH_ID, "index": 0, "count": 0},
        {"id": BATCH_ID, "index": True, "count": 3},
        {"id": BATCH_ID.upper(), "index": 0, "count": 3},
        {"id": "not-a-uuid", "index": 0, "count": 3},
        {"id": BATCH_ID, "index": 0},
        {"id": BATCH_ID, "index": 0, "count": 3, "name": "x"},
    ],
)
def test_a_malformed_batch_reference_is_refused_by_the_codec_and_the_schema(batch):
    raw = _record({"step": "prepare", "batch": batch})
    with pytest.raises(ProtocolError):
        parse_record(raw)
    with pytest.raises(ValidationError):
        _valid(raw)


@pytest.mark.parametrize(
    "batch",
    [
        {
            "id": BATCH_ID,
            "index": 3,
            "count": 3,
        },  # the position is inside the count: a rule JSON Schema cannot say
        {
            "id": BATCH_ID,
            "index": 0.0,
            "count": 3,
        },  # a whole number, not a float: the codec is stricter
    ],
)
def test_the_codec_refuses_what_the_schema_cannot_express(batch):
    with pytest.raises(ProtocolError):
        parse_record(_record({"step": "prepare", "batch": batch}))


def test_a_confirm_names_only_its_prepare_and_another_action_has_no_batch():
    confirm = {
        "step": "confirm",
        "prepared_record": str(uuid.uuid4()),
        "summary_revision": "d" * 64,
        "batch": _batch(),
    }
    with pytest.raises(ProtocolError):
        parse_record(_record(confirm))
    with pytest.raises(ValidationError):
        _valid(_record(confirm))
    for other in ("more_like_this", "prompt_tweak", "make_video", "another_model"):
        with pytest.raises(ProtocolError):
            parse_record(_record({"step": "prepare", "batch": _batch()}, other))


def test_the_fix_answers_and_the_settings_section_may_carry_what_the_phone_reads():
    answer = {
        "schema_version": protocol.SCHEMA_VERSION,
        "type": "acknowledgement",
        "record_id": str(uuid.uuid4()),
        "outcome": "applied",
        "acknowledged_at": utc_text(datetime.now(UTC)),
        "receipt": {"result": {"fix_hands": {"runs_before": 3}}},
    }
    acknowledgement = Draft202012Validator(
        {"$defs": SCHEMA["$defs"], "$ref": "#/$defs/acknowledgement"}
    )
    assert list(acknowledgement.iter_errors(answer)) == []
    body = {"sets": [], "batch": {"max_items": 50, "actions": sorted(protocol.BATCH_ACTIONS)}}
    settings = Draft202012Validator(
        {"$defs": SCHEMA["$defs"], "$ref": "#/$defs/section_body_settings"}
    )
    assert list(settings.iter_errors(body)) == []


# -- the provenance -----------------------------------------------------------------------------------------------------


def test_the_reference_is_recorded_in_the_phone_control_block_and_an_untouched_fix_records_none():
    compiled = CompiledAction((), (), (), (), reprocess=True, kind="rework")
    plain = _Ask("fix_hands", ActionInput())
    named = _Ask("fix_hands", ActionInput(batch=(BATCH_ID, 1, 4)))

    assert _provenance(plain, compiled) is None  # as before PB-3a
    block = _provenance(named, compiled)
    assert block["batch"] == {"id": BATCH_ID, "index": 1, "count": 4}
    assert block["name"] == "fix_hands" and block["surface"] == "phone"


# -- the PC's steps -----------------------------------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    environment.pair()
    yield environment
    environment.close()


def test_a_confirm_compiles_with_the_batch_its_prepare_named(env):
    prepared = env.request("fix_hands", batch=_batch(1, 3))
    summary = env.answer(prepared)["receipt"]["action_summary"]
    assert env.compiler.inputs[-1].batch == (BATCH_ID, 1, 3)

    ack = env.answer(env.confirm(prepared, summary["revision"], "fix_hands"))

    assert ack["outcome"] == "applied" and len(ack["receipt"]["job_ids"]) == 1
    assert env.compiler.inputs[-1].batch == (BATCH_ID, 1, 3), (
        "the confirm repeats nothing; it reuses"
    )
    [(_records, policy)] = env.submitted
    assert policy.priority.name == "HIGH", "fixes keep HIGH priority (OD-B9)"


def test_the_summary_is_the_same_with_or_without_a_batch_except_for_its_identity(env):
    plain = env.answer(env.request("fix_hands"))["receipt"]["action_summary"]
    named = env.answer(env.request("fix_hands", batch=_batch()))["receipt"]["action_summary"]
    other = env.answer(env.request("fix_hands", batch=_batch(1)))["receipt"]["action_summary"]

    for key in ("title", "lines", "job_count", "queue_position", "warnings"):
        assert plain[key] == named[key] == other[key]
    assert len({plain["revision"], named["revision"], other["revision"]}) == 3


@pytest.fixture
def away(tmp_path):
    environment = OfflineEnv(tmp_path)
    yield environment
    environment.close()


def test_a_queue_step_made_while_the_pc_was_away_keeps_its_batch(away):
    ack = away.answer(away.queued("fix_both", batch=_batch(0, 2)))

    assert ack["outcome"] == "applied" and len(ack["receipt"]["job_ids"]) == 1
    assert away.compiler.inputs[-1].batch == (BATCH_ID, 0, 2)


# -- the real compiler --------------------------------------------------------------------------------------------------


def _pictures(tmp_path, count):
    found = []
    for index in range(count):
        path = tmp_path / f"source{index}.png"
        Image.new("RGB", (64, 64), (30 + index * 40, 60, 90)).save(path)
        found.append(path)
    return found


def test_n_fixes_of_one_batch_are_one_review_batch_in_history(tmp_path):
    compiler = _compiler(tmp_path)
    compiler._repository = SimpleNamespace(count=lambda _statuses: 7)
    pictures = _pictures(tmp_path, 3)

    compiled = [
        compiler.compile(
            "fix_hands",
            path,
            _digest(path),
            (),
            ActionInput(batch=(BATCH_ID, index, len(pictures))),
        )
        for index, path in enumerate(pictures)
    ]

    jobs = [one.records[0] for one in compiled]
    memberships = [resolve_batch_membership(job.extra_metadata) for job in jobs]
    assert all(found.state is MembershipState.MEMBER for found in memberships)
    assert {found.membership.key for found in memberships} == {memberships[0].membership.key}, (
        "one batch"
    )
    assert memberships[0].membership.key.kind is BatchKind.REVIEW
    assert memberships[0].membership.key.batch_id == BATCH_ID
    assert {found.membership.declared_source_count for found in memberships} == {3}
    for job in jobs:
        assert "batch" not in job.extra_metadata, "metadata.batch would make History drop the job"
    assert len({job.job_id for job in jobs}) == 3
    # The count beside the summary, not in it.
    assert [one.result for one in compiled] == [{"runs_before": 7}] * 3


def test_an_untouched_single_fix_is_its_own_batch_and_adds_nothing(tmp_path):
    compiler = _compiler(tmp_path)
    [path] = _pictures(tmp_path, 1)

    one = compiler.compile("fix_face", path, _digest(path), (), ActionInput())
    again = compiler.compile("fix_face", path, _digest(path), (), ActionInput())

    assert one.result is None
    first, second = (resolve_batch_membership(c.records[0].extra_metadata) for c in (one, again))
    assert first.membership.key != second.membership.key
    assert first.membership.declared_source_count == 1


def test_a_changed_setting_reaches_every_job_of_the_batch(tmp_path):
    compiler = _compiler(tmp_path)
    pictures = _pictures(tmp_path, 2)
    settings = (("ad_hands_denoise", 0.55),)

    jobs = [
        compiler.compile(
            "fix_hands",
            path,
            _digest(path),
            (),
            ActionInput(settings=settings, batch=(BATCH_ID, index, 2)),
        )
        for index, path in enumerate(pictures)
    ]

    for found in jobs:
        assert found.settings == {"ad_hands_denoise": 0.55}
        assert found.records[0].config["adetailer"]["adetailer_hands_denoise"] == 0.55
        assert resolve_batch_membership(
            found.records[0].extra_metadata
        ).membership.key.batch_id == (BATCH_ID)


def test_one_picture_that_cannot_be_fixed_leaves_the_others(tmp_path):
    compiler = _compiler(tmp_path)
    good, other = _pictures(tmp_path, 2)
    clip = tmp_path / "not_a_picture.mp4"
    clip.write_bytes(b"\x00" * 16)

    from src.app.phone_control.plan import ActionRefused

    with pytest.raises(ActionRefused) as refused:
        compiler.compile("fix_hands", clip, "ab" * 32, (), ActionInput(batch=(BATCH_ID, 0, 3)))
    assert refused.value.detail == "not_an_image"
    for index, path in ((1, good), (2, other)):
        found = compiler.compile(
            "fix_hands", path, _digest(path), (), ActionInput(batch=(BATCH_ID, index, 3))
        )
        assert len(found.records) == 1
