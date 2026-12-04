"""PHONE-BATCH PB-3b on the PC: Tweak prompt for pictures whose prompts differ.

The phone sends EDITS (``replace_from``/``replace_to``, ``remove``, ``add``, ``negative_add``) in ``prompt_edit``'s
settings, with the batch reference; the PC applies them to each picture's own recorded prompt through the single-picture
builders (Regenerate or Rework). Hermetic: temporary pictures, the real variation compiler and the desktop's real Review
img2img compile, the real codec and schema, and ``GatewayActions`` with a recorded admission.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator, ValidationError
from PIL import Image

from src.app import review_gateway_protocol as protocol
from src.app import site_phone_followup
from src.app.phone_control.plan import ActionRefused
from src.app.review_gateway_actions import ActionInput
from src.app.review_gateway_protocol import ProtocolError, parse_record, utc_text
from src.app.review_gateway_publish import job_batch_reader
from src.pipeline.phone_settings_provenance import PHONE_BATCH_KEY, read_phone_batch
from src.queue.batch_membership import BatchKind, MembershipState, resolve_batch_membership
from tests.app.test_phone_batch_fixes import SCHEMA, _valid
from tests.app.test_phone_control_prompt_edit import (  # noqa: F401 - fixtures used by name
    BASELINE,
    NEGATIVE,
    POSITIVE,
    _compiler,
    _digest,
    _hermetic_edits,
    _no_source,
    _Phone,
    _record,
    _source,
)

BATCH_ID = "3f2c0a52-7d0e-4a62-9d0c-5a1f6f0c9b11"
ITEM = {"library_id": "a" * 32, "sha256": "b" * 64}
EDITS = {"replace_from": "blurry", "replace_to": "sharp", "add": "sharp eyes"}


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "source.png"
    Image.new("RGB", (64, 64), "#223344").save(path)
    return path


def _batch(index: int = 0, count: int = 3) -> tuple[str, int, int]:
    return (BATCH_ID, index, count)


def _picture(tmp_path, name: str, colour: int):
    path = tmp_path / name
    Image.new("RGB", (64, 64), (colour, 60, 90)).save(path)
    return path


def _histories(monkeypatch, records: dict) -> None:
    """Each picture's History job is the record named for its file."""

    monkeypatch.setattr(
        site_phone_followup,
        "verified_history_source",
        lambda _repository, path, _raw: (records[path.name], f"fp-{path.name}"),
    )


def _compile(compiler, path, settings, batch=None):
    return compiler.compile(
        "prompt_edit",
        path,
        _digest(path),
        (99,),
        ActionInput(settings=tuple(settings.items()), batch=batch),
    )


def _preview(compiled) -> dict[str, str]:
    return {
        item["key"]: item["preview"]
        for item in compiled.adjustable["settings"]
        if "preview" in item
    }


# -- the codec and the schema -------------------------------------------------------------------------------------------


def _record_body(params: dict, action: str = "prompt_edit") -> dict:
    return {
        "record_id": str(uuid.uuid4()),
        "idempotency_key": uuid.uuid4().hex,
        "device_id": "phone-device-01",
        "created_at": utc_text(datetime.now(UTC)),
        "target": ITEM,
        "kind": "action_request",
        "action_request": {"action": action, "params": params},
    }


@pytest.mark.parametrize("step", ["prepare", "queue"])
def test_tweak_prompt_names_its_batch_and_its_edits_on_prepare_or_queue(step):
    raw = _record_body(
        {"step": step, "batch": {"id": BATCH_ID, "index": 1, "count": 3}, "settings": EDITS}
    )

    _valid(raw)
    request = parse_record(raw).action_request

    assert request.batch == _batch(1, 3)
    assert dict(request.settings) == EDITS
    assert ActionInput.of(request).batch == _batch(1, 3)


def test_a_confirm_names_no_batch_and_other_prompt_actions_still_have_none():
    confirm = {
        "step": "confirm",
        "prepared_record": str(uuid.uuid4()),
        "summary_revision": "d" * 64,
        "batch": {"id": BATCH_ID, "index": 0, "count": 3},
    }
    with pytest.raises(ProtocolError):
        parse_record(_record_body(confirm))
    with pytest.raises(ValidationError):
        _valid(_record_body(confirm))
    with pytest.raises(ProtocolError):
        parse_record(
            _record_body(
                {"step": "prepare", "batch": {"id": BATCH_ID, "index": 0, "count": 3}},
                "prompt_tweak",
            )
        )


def test_the_answers_may_carry_the_notes_and_the_section_may_name_prompt_edit():
    answer = {
        "schema_version": protocol.SCHEMA_VERSION,
        "type": "acknowledgement",
        "record_id": str(uuid.uuid4()),
        "outcome": "applied",
        "acknowledged_at": utc_text(datetime.now(UTC)),
        "receipt": {"result": {"prompt_edit": {"notes": ['"blurry" not found']}}},
    }
    Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": "#/$defs/acknowledgement"}).validate(
        answer
    )
    bad = {**answer, "receipt": {"result": {"prompt_edit": {"notes": ["x"] * 4}}}}
    with pytest.raises(ValidationError):
        Draft202012Validator(
            {"$defs": SCHEMA["$defs"], "$ref": "#/$defs/acknowledgement"}
        ).validate(bad)
    body = {
        "sets": [],
        "batch": {
            "max_items": 50,
            "actions": sorted(protocol.BATCH_ACTIONS | protocol.TWEAK_BATCH_ACTIONS),
        },
    }
    Draft202012Validator(
        {"$defs": SCHEMA["$defs"], "$ref": "#/$defs/section_body_settings"}
    ).validate(body)


# -- each picture's own prompt is the base --------------------------------------------------------------------------------


def test_pictures_with_different_prompts_each_get_the_edit_on_their_own_prompt(
    tmp_path, monkeypatch
):
    fox = _picture(tmp_path, "fox.png", 30)
    owl = _picture(tmp_path, "owl.png", 90)
    _histories(
        monkeypatch,
        {
            "fox.png": _record(),
            "owl.png": _record(
                positive_prompt="a snowy owl, blurry, night",
                negative_prompt="text",
                config={**_record().config, "prompt": "a snowy owl, blurry, night"},
            ),
        },
    )
    compiler = _compiler(tmp_path)

    compiled = [
        _compile(compiler, path, EDITS, _batch(index, 2)) for index, path in enumerate((fox, owl))
    ]

    prompts = [one.records[0].positive_prompt for one in compiled]
    assert prompts == [
        "a red fox, <lora:fox:0.8>, golden hour, sharp eyes",
        "a snowy owl, sharp, night, sharp eyes",
    ]
    # Everything the edit did not touch is as each picture has it.
    assert [one.records[0].negative_prompt for one in compiled] == [NEGATIVE, "text"]
    assert [one.records[0].seed for one in compiled] == [1234, 1234]


def test_the_preview_is_the_prompt_of_the_compiled_job_and_confirm_admits_what_prepare_showed(
    tmp_path, image, monkeypatch
):
    _source(monkeypatch)
    phone = _Phone(tmp_path, image)
    try:
        params = {
            "step": "prepare",
            "settings": {"remove": "lowres", "add": "sharp eyes", "negative_add": "watermark"},
            "batch": {"id": BATCH_ID, "index": 0, "count": 2},
        }
        prepared, answer = phone.send(params)
        summary = answer.receipt["action_summary"]
        shown = {one["key"]: one for one in answer.receipt["settings"]["settings"]}

        assert shown["positive"]["preview"] == f"{POSITIVE}, sharp eyes"
        assert shown["negative"]["preview"] == "blurry, lowres, watermark"
        assert shown["positive"]["value"] == POSITIVE  # the recorded prompt stays beside it
        assert answer.receipt["result"] == {"prompt_edit": {"notes": ['"lowres" not found']}}
        _, done = phone.send(
            {
                "step": "confirm",
                "prepared_record": prepared.record_id,
                "summary_revision": summary["revision"],
            }
        )

        assert done.outcome == "applied", done
        [(compiled, _next)] = phone.admitted
        [job] = compiled.records
        assert (job.positive_prompt, job.negative_prompt) == (
            shown["positive"]["preview"],
            shown["negative"]["preview"],
        )
        assert compiled.provenance["batch"] == {"id": BATCH_ID, "index": 0, "count": 2}
    finally:
        phone.ledger.close()


def test_the_summary_says_the_words_each_picture_gains_and_loses_and_its_notes(
    tmp_path, image, monkeypatch
):
    _source(monkeypatch)

    compiled = _compile(
        _compiler(tmp_path), image, {"remove": "lowres, nope", "add": "sharp eyes"}, _batch()
    )

    keys = {entry["key"]: entry for entry in compiled.changes}
    assert keys["positive"]["to"] == "sharp eyes" and "negative_removed" not in keys
    assert compiled.result == {"notes": ['"lowres" not found', '"nope" not found']}
    assert '"nope" not found' in compiled.lines
    assert compiled.title == "Regenerate with your prompt"


# -- modes ----------------------------------------------------------------------------------------------------------------


def test_each_picture_takes_regenerate_where_it_can_and_rework_where_it_cannot(
    tmp_path, monkeypatch
):
    kept = _picture(tmp_path, "kept.png", 30)
    lost = _picture(tmp_path, "lost.png", 90)
    compiler = _compiler(tmp_path)
    _source(monkeypatch)
    again = _compile(compiler, kept, EDITS, _batch(0, 2))
    _no_source(monkeypatch)
    first = _compile(compiler, lost, EDITS, _batch(1, 2))

    modes = [
        next(one["default"] for one in found.adjustable["settings"] if one["key"] == "mode")
        for found in (again, first)
    ]
    assert modes == ["regenerate", "rework"]
    assert (again.kind, first.kind) == ("followup", "rework")
    assert first.records[0].stage_chain_labels == ["img2img"]
    assert first.records[0].positive_prompt == f"{POSITIVE}, sharp eyes"


def test_a_named_mode_applies_to_every_picture_and_one_that_cannot_is_refused_with_the_reason(
    tmp_path, image, monkeypatch
):
    _no_source(monkeypatch)
    compiler = _compiler(tmp_path)

    assert _compile(compiler, image, {**EDITS, "mode": "rework"}, _batch()).kind == "rework"
    with pytest.raises(ActionRefused) as refused:
        _compile(compiler, image, {**EDITS, "mode": "regenerate"}, _batch())
    assert refused.value.detail == "recipe_not_variable"


def test_the_reworks_of_one_batch_are_one_review_batch_and_not_a_named_batch(tmp_path, monkeypatch):
    _no_source(monkeypatch)
    compiler = _compiler(tmp_path)
    pictures = [_picture(tmp_path, f"p{index}.png", 30 + index * 40) for index in range(3)]

    jobs = [
        _compile(compiler, path, EDITS, _batch(index, 3)).records[0]
        for index, path in enumerate(pictures)
    ]

    found = [resolve_batch_membership(job.extra_metadata) for job in jobs]
    assert all(one.state is MembershipState.MEMBER for one in found)
    assert {one.membership.key for one in found} == {found[0].membership.key}
    assert found[0].membership.key.kind is BatchKind.REVIEW
    assert found[0].membership.key.batch_id == BATCH_ID
    assert {one.membership.declared_source_count for one in found} == {3}
    for job in jobs:
        assert "batch" not in job.extra_metadata, "metadata.batch would make History drop the job"


# -- refusals -------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "settings, detail",
    [
        ({"add": "a red fox"}, "no_change"),  # already there
        ({"remove": "nothing here"}, "no_change"),
        ({"replace_from": "unicorn", "replace_to": "pony"}, "no_change"),
        ({"replace_from": "a", "positive": "whole prompt"}, "setting_invalid"),
        ({"add": "yes", "negative": "whole negative"}, "setting_invalid"),
        ({"replace_to": "x"}, "setting_invalid"),
        ({"replace_from": "a, b", "replace_to": "x"}, "setting_invalid"),
        ({"add": "<lora:C:\\mods\\x:1>"}, "setting_invalid"),
        ({"add": 5}, "setting_invalid"),
        ({"add": "ok", "bogus": 1}, "setting_unknown"),
        ({"add": " "}, "no_change"),
    ],
)
def test_what_the_edits_cannot_do_is_refused_with_a_closed_code(
    tmp_path, image, monkeypatch, settings, detail
):
    _source(monkeypatch)
    with pytest.raises(ActionRefused) as refused:
        _compile(_compiler(tmp_path), image, settings, _batch())
    assert refused.value.detail == detail


def test_an_edit_that_takes_every_word_away_is_refused(tmp_path, image, monkeypatch):
    _source(monkeypatch, _record(positive_prompt="a fox"))

    with pytest.raises(ActionRefused) as refused:
        _compile(_compiler(tmp_path), image, {"remove": "a fox"}, _batch())
    assert refused.value.detail == "prompt_required"


def test_a_result_over_the_prompts_bound_is_refused_never_cut(tmp_path, image, monkeypatch):
    _source(monkeypatch, _record(positive_prompt="a" * 3990))

    with pytest.raises(ActionRefused) as refused:
        _compile(_compiler(tmp_path), image, {"add": "b" * 20}, _batch())
    assert refused.value.detail == "setting_invalid"


def test_a_value_over_its_own_bound_is_refused(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    with pytest.raises(ActionRefused) as refused:
        _compile(
            _compiler(tmp_path), image, {"replace_from": "x" * 201, "replace_to": "y"}, _batch()
        )
    assert refused.value.detail == "setting_invalid"


def test_a_negative_prompt_the_model_does_not_take_is_said_and_the_positive_edit_goes_on(
    tmp_path, image, monkeypatch
):
    _source(monkeypatch)
    from src.pipeline import history_variation_compiler as variations

    monkeypatch.setattr(variations, "negative_prompt_editable", lambda _source: False)

    compiled = _compile(
        _compiler(tmp_path), image, {"add": "sharp", "negative_add": "watermark"}, _batch()
    )

    assert compiled.records[0].negative_prompt == NEGATIVE
    assert compiled.result == {"notes": ["Negative prompt: set by this model"]}
    with pytest.raises(ActionRefused) as refused:
        _compile(_compiler(tmp_path), image, {"negative_add": "watermark"}, _batch())
    assert refused.value.detail == "no_change"


# -- what is recorded -----------------------------------------------------------------------------------------------------


def test_a_batched_tweak_records_its_inbox_group_and_a_single_edit_records_none(
    tmp_path, image, monkeypatch
):
    _source(monkeypatch)
    compiler = _compiler(tmp_path)

    batched = _compile(compiler, image, EDITS, _batch(0, 4)).records[0]
    single = _compile(compiler, image, {"positive": "a red fox, in the snow"}).records[0]
    edits_alone = _compile(compiler, image, EDITS).records[0]

    block = batched.extra_metadata[PHONE_BATCH_KEY]
    assert block == {
        "schema": "stablenew.phone-batch.v1",
        "batch_id": BATCH_ID,
        "name": "Tweaked prompts · 4 pictures",
    }
    assert "blurry" not in block["name"] and "golden" not in block["name"], (
        "the words never go into the name"
    )
    assert (
        PHONE_BATCH_KEY not in single.extra_metadata
        and PHONE_BATCH_KEY not in edits_alone.extra_metadata
    )
    # An ordinary edit still answers with nothing extra.
    assert _compile(compiler, image, {"positive": "a red fox, in the snow"}).result is None


# -- the inbox group ------------------------------------------------------------------------------------------------------


def _job(metadata: dict) -> SimpleNamespace:
    return SimpleNamespace(snapshot={"normalized_job": {"provenance": {"metadata": metadata}}})


def _reader(jobs: dict, identity=lambda _snapshot: None):
    return job_batch_reader(
        SimpleNamespace(get_job=lambda job_id: jobs.get(job_id)),
        identity,
        job_id_of=lambda path: path.stem,
    )


def test_the_publisher_groups_a_batched_tweak_by_its_phone_batch_ahead_of_the_sources_batch(
    tmp_path,
):
    block = {
        "schema": "stablenew.phone-batch.v1",
        "batch_id": BATCH_ID,
        "name": "Tweaked prompts · 3 pictures",
    }
    own = {"phone_control": {"batch": {"id": BATCH_ID, "index": 0, "count": 3}}}
    carried = {"batch": {"batch_id": "x"}}
    read = _reader(
        {
            "mine": _job({PHONE_BATCH_KEY: block, **own, **carried}),
            "inherited": _job({PHONE_BATCH_KEY: block, "phone_control": {"name": "prompt_edit"}}),
            "foreign": _job({PHONE_BATCH_KEY: {**block, "schema": "other"}, **own}),
        },
        identity=lambda snapshot: {"batch_id": str(uuid.uuid4()), "name": "A pack batch"},
    )

    assert read(tmp_path / "mine.png") == {"batch_id": BATCH_ID, "name": block["name"], "cell": {}}
    # A picture made from a batched one, by a request of its own, is no member of that batch.
    assert read(tmp_path / "inherited.png")["name"] == "A pack batch"
    assert read(tmp_path / "foreign.png")["name"] == "A pack batch"


def test_a_phone_batch_block_counts_only_with_the_jobs_own_reference():
    block = {
        "schema": "stablenew.phone-batch.v1",
        "batch_id": BATCH_ID,
        "name": "Tweaked prompts · 2 pictures",
    }

    assert read_phone_batch(
        {PHONE_BATCH_KEY: block, "phone_control": {"batch": {"id": BATCH_ID}}}
    ) == (BATCH_ID, block["name"])
    assert read_phone_batch({PHONE_BATCH_KEY: block}) is None
    assert (
        read_phone_batch({PHONE_BATCH_KEY: block, "phone_control": {"batch": {"id": "other"}}})
        is None
    )
    assert (
        read_phone_batch(
            {PHONE_BATCH_KEY: {**block, "name": " "}, "phone_control": {"batch": {"id": BATCH_ID}}}
        )
        is None
    )
    assert read_phone_batch(None) is None
