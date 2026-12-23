"""The published JSON Schema says what the validator does, so writers can check a file before handing it over."""

from __future__ import annotations

import json

import pytest
from jsonschema import Draft202012Validator

from src.app.batch_inbox import BatchRejected, parse_batch_bytes
from src.app.batch_inbox import schema as s


@pytest.fixture(scope="module")
def document() -> dict:
    return json.loads(s.JSON_SCHEMA_PATH.read_text(encoding="utf-8"))


def schema_accepts(document: dict, batch: dict) -> bool:
    return Draft202012Validator(document).is_valid(batch)


def validator_accepts(inbox, batch: dict) -> bool:
    try:
        parse_batch_bytes(inbox.encode(batch), source_roots=[inbox.root])
    except BatchRejected:
        return False
    return True


def test_the_schema_file_is_a_valid_schema(document):
    Draft202012Validator.check_schema(document)


def cnet(inbox, **changes) -> dict:
    return {"modality": "canny", "model": "unit", "map": str(inbox.source), **changes}


def keys_of(node: dict) -> tuple[set[str], set[str]]:
    required = set(node.get("required", []))
    assert node["additionalProperties"] is False
    return required, set(node["properties"]) - required


def as_sets(keys) -> tuple[set[str], set[str]]:
    return set(keys[0]), set(keys[1])


def test_the_schema_and_the_validator_name_the_same_keys(document):
    properties = document["properties"]
    assert keys_of(document) == as_sets(s.HEADER_KEYS)
    assert keys_of(properties["authorization"]) == as_sets(s.AUTHORIZATION_KEYS)
    assert keys_of(properties["review"]) == as_sets(s.REVIEW_KEYS)
    for kind, keys in s.INTENT_KEYS.items():
        assert keys_of(document["$defs"][kind]) == as_sets(keys), kind
    recipe = document["$defs"]["image_recipe"]["properties"]
    for block, keys in (
        ("mask", s.MASK_KEYS),
        ("outpaint", s.OUTPAINT_KEYS),
        ("controlnet", s.CONTROLNET_KEYS),
    ):
        assert keys_of(recipe[block]) == as_sets(keys), block
    fields = document["$defs"]["video_workflow"]["properties"]["fields"]
    assert keys_of(fields) == (set(), set(s.VIDEO_FIELD_KEYS))


def test_the_schema_and_the_validator_share_their_bounds(document):
    properties, defs = document["properties"], document["$defs"]
    assert properties["schema"]["const"] == s.SCHEMA
    assert properties["intents"]["maxItems"] == s.MAX_INTENTS
    assert properties["label"]["maxLength"] == s.MAX_LABEL
    assert properties["reason"]["maxLength"] == s.MAX_REASON
    assert defs["prompt"]["maxLength"] == s.MAX_PROMPT == 4000
    assert defs["negative_prompt"]["maxLength"] == s.MAX_NEGATIVE_PROMPT == 2000
    assert defs["path"]["maxLength"] == s.MAX_PATH
    recipe = defs["image_recipe"]["properties"]
    mask, unit = recipe["mask"]["properties"], recipe["controlnet"]["properties"]
    for denoise in (mask["denoise"], recipe["outpaint"]["properties"]["denoise"]):
        assert (denoise["minimum"], denoise["maximum"]) == (s.MIN_DENOISE, s.MAX_DENOISE)
    assert mask["blur"]["maximum"] == s.MAX_MASK_BLUR
    assert mask["padding"]["maximum"] == s.MAX_MASK_PADDING
    side = defs["outpaint_side"]
    assert (side["multipleOf"], side["maximum"]) == (s.OUTPAINT_STEP, s.MAX_OUTPAINT)
    assert unit["modality"]["enum"] == list(s.CONTROLNET_MODALITIES)
    assert unit["model"]["maxLength"] == s.MAX_CONTROLNET_MODEL
    assert (unit["weight"]["minimum"], unit["weight"]["maximum"]) == (
        s.MIN_CONTROLNET_WEIGHT,
        s.MAX_CONTROLNET_WEIGHT,
    )
    for node, pattern in (
        (properties["batch_id"], s.BATCH_ID_PATTERN),
        (defs["digest"], s.DIGEST_PATTERN),
        (defs["choice"], s.CHOICE_PATTERN),
        (defs["eval_ids"]["items"], s.EVAL_ID_PATTERN),
        (properties["accepted_warnings"]["items"], s.WARNING_CODE_PATTERN),
    ):
        assert node["pattern"] == f"^{pattern.pattern}$"


@pytest.mark.parametrize(
    "build",
    [
        lambda i: i.batch(),
        lambda i: i.batch(intents=[i.eval_suite(cases=["a"]), i.recipe(width=512, height=512)]),
        lambda i: i.batch(review={"kind": "outputs"}, supports="profile:Portrait@2"),
        lambda i: i.batch(intents=[i.recipe(source=str(i.source), mask={"path": str(i.source)})]),
        lambda i: i.batch(intents=[i.recipe(source=str(i.source), outpaint={"left": 64})]),
        lambda i: i.batch(intents=[i.recipe(controlnet=cnet(i, weight=0.8))]),
    ],
)
def test_both_accept_good_files(document, inbox, build):
    batch = build(inbox)

    assert schema_accepts(document, batch) and validator_accepts(inbox, batch)


@pytest.mark.parametrize(
    "build",
    [
        lambda i: i.batch(schema="stablenew.batch-inbox.v2"),
        lambda i: i.batch(priority="HIGH"),
        lambda i: i.batch(batch_id="Bad Id"),
        lambda i: i.batch(intents=[]),
        lambda i: i.batch(intents=[{"kind": "njr"}]),
        lambda i: i.batch(review={"kind": "rating"}),
        lambda i: i.batch(review={"kind": "outputs", "sitting": "pairs"}),
        lambda i: i.batch(capability="x", review={"kind": "outputs"}),
        lambda i: i.batch(authorization={"kind": "owner_plan"}),
        lambda i: i.batch(intents=[i.video(fields={"priority": 1})]),
        lambda i: i.batch(intents=[i.recipe(width=512)]),
        lambda i: i.batch(intents=[i.recipe(prompt="x" * 4001)]),
        lambda i: i.batch(intents=[i.recipe(recipe="a/b")]),
        lambda i: i.batch(intents=[i.recipe(mask={"path": str(i.source)})]),
        lambda i: i.batch(intents=[i.recipe(source=str(i.source), outpaint={})]),
        lambda i: i.batch(intents=[i.recipe(source=str(i.source), outpaint={"left": 0})]),
        lambda i: i.batch(intents=[i.recipe(source=str(i.source), outpaint={"left": 12})]),
        lambda i: i.batch(intents=[i.recipe(source=str(i.source), controlnet=cnet(i))]),
        lambda i: i.batch(intents=[i.recipe(controlnet=cnet(i, model="a/b"))]),
        lambda i: i.batch(intents=[i.recipe(controlnet=cnet(i, model=chr(92) + "a"))]),
        lambda i: i.batch(intents=[i.recipe(controlnet=cnet(i, modality="tile"))]),
        lambda i: i.batch(intents=[i.recipe(recipe="a\\b")]),
    ],
)
def test_both_refuse_bad_files(document, inbox, build):
    batch = build(inbox)

    assert not schema_accepts(document, batch)
    assert not validator_accepts(inbox, batch)
