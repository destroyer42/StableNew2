"""IDLE-GPU-100 IG-2: every file rule of section 7, one bad thing at a time."""

from __future__ import annotations

import json
from typing import Any

import pytest

from src.app.batch_inbox import BatchRejected, RejectReason, parse_batch_bytes
from src.app.batch_inbox.schema import MAX_FILE_BYTES, MAX_INTENTS
from src.video.workflow_catalog_ltx25_flf import LTX25_ATTESTED_IDS


def parse(inbox, batch: Any):
    data = batch if isinstance(batch, bytes) else inbox.encode(batch)
    return parse_batch_bytes(data, source_roots=[inbox.root])


def refused(inbox, batch: Any) -> BatchRejected:
    with pytest.raises(BatchRejected) as caught:
        parse(inbox, batch)
    return caught.value


# -- valid files -------------------------------------------------------------------------------------------------------


def test_the_design_example_is_accepted(inbox):
    batch = parse(inbox, inbox.batch())

    assert batch.batch_id == "lim-video-2026-12-08"
    assert batch.digest.startswith("sha256:") and len(batch.digest) == 71
    assert batch.authorization.kind == "standing_idle_gpu"
    assert (batch.review.kind, batch.review.sitting) == ("rating", "pairs")
    assert batch.accepted_warnings == ("experimental_workflow",)
    (intent,) = batch.intents
    assert intent.workflow == "wan22_animate_v1" and intent.fields == {"frames": 121}
    assert intent.sources == (str(inbox.source.resolve()),)


def test_every_intent_kind_and_field_is_accepted(inbox):
    source = str(inbox.source)
    fields = {
        "prompt": "x" * 4000,
        "negative_prompt": "y" * 2000,
        "seed": 2**31 - 1,
        "frames": 81,
        "motion_profile": "gentle",
        "camera_preset": "Pan Left",
        "camera_strength": 0.5,
        "smooth": True,
        "end_anchor_path": source,
        "mid_anchor_paths": [source],
        "pose_video_path": source,
        "driver_length_mode": "match_driver",
        "driver_lead_in_s": 1.5,
    }
    batch = parse(
        inbox,
        inbox.batch(
            intents=[
                inbox.video(fields=fields),
                inbox.eval_suite(cases=["case-1"], arms=["arm_a"]),
                inbox.recipe(
                    negative_prompt="", seed=2**32 - 1, width=1024, height=768, source=source
                ),
            ]
        ),
    )

    assert [intent.kind for intent in batch.intents] == [
        "video_workflow",
        "eval_suite_run",
        "image_recipe",
    ]
    assert batch.intents[0].fields["mid_anchor_paths"] == (str(inbox.source.resolve()),)


def test_the_optional_header_keys_may_be_left_out(inbox):
    batch = inbox.batch(review={"kind": "outputs"})
    for key in ("plan_digest", "accepted_warnings", "supports", "capability"):
        del batch[key]

    parsed = parse(inbox, batch)

    assert (parsed.plan_digest, parsed.accepted_warnings, parsed.supports) == ("", (), "")
    assert parsed.capability is None


def test_the_digest_ignores_spacing_and_key_order_but_not_content(inbox):
    batch = inbox.batch()
    reordered = json.dumps(dict(reversed(batch.items())), indent=4).encode("utf-8")

    assert parse(inbox, batch).digest == parse(inbox, reordered).digest
    assert parse(inbox, batch).digest != parse(inbox, inbox.batch(label="other")).digest


def test_a_utf8_byte_order_mark_is_read(inbox):
    assert parse(inbox, b"\xef\xbb\xbf" + inbox.encode(inbox.batch())).label == "LIM-VIDEO re-run"


# -- the bytes ---------------------------------------------------------------------------------------------------------


def test_an_oversize_file_is_refused_before_it_is_parsed(inbox):
    data = inbox.encode(inbox.batch()) + b" " * MAX_FILE_BYTES

    assert refused(inbox, data).reason is RejectReason.FILE_TOO_LARGE


@pytest.mark.parametrize("data", [b"\xff\xfe{\x00}\x00", b'{"label": "\xc3\x28"}', b"\x80"])
def test_bad_utf8_is_refused(inbox, data):
    assert refused(inbox, data).reason is RejectReason.ENCODING_INVALID


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"{",
        b"[]",
        b'"a batch"',
        b'{"a": 1, "a": 2}',
        b'{"intents": [{"kind": "x", "kind": "y"}]}',
        b'{"a": NaN}',
        b'{"a": -Infinity}',
        b'{"a": 1e999}',
        b'{"a": ' + b"9" * 5000 + b"}",
        b"[" * 200_000,
    ],
    ids=[
        "empty",
        "open",
        "array",
        "string",
        "duplicate-key",
        "nested-duplicate-key",
        "nan",
        "minus-infinity",
        "overflowing-float",
        "huge-integer",
        "deep-nesting",
    ],
)
def test_bad_json_is_refused(inbox, data):
    assert refused(inbox, data).reason is RejectReason.JSON_INVALID


@pytest.mark.parametrize(
    "schema",
    ["stablenew.batch-inbox.v2", "stablenew.batch-inbox.v1.1", "stablenew.batch-inbox", 1, None],
)
def test_only_the_exact_schema_is_read(inbox, schema):
    batch = inbox.batch(schema=schema, added_in_a_later_version=True)

    assert refused(inbox, batch).reason is RejectReason.SCHEMA_UNSUPPORTED


# -- keys --------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key", ["priority", "pause_queue", "licence_attestation", "download", "skip_warnings"]
)
def test_an_unknown_header_key_is_refused_by_name(inbox, key):
    rejection = refused(inbox, inbox.batch(**{key: True}))

    assert rejection.reason is RejectReason.UNKNOWN_KEY and key in rejection.detail


@pytest.mark.parametrize(
    ("build", "key"),
    [
        (lambda i: i.video(priority="HIGH"), "priority"),
        (lambda i: i.video(fields={"output_route": "x"}), "output_route"),
        (lambda i: i.video(fields={"experimental_opt_in": True}), "experimental_opt_in"),
        (lambda i: i.video(fields={"workflow_id": "other"}), "workflow_id"),
        (lambda i: i.recipe(model="https://example.invalid/model"), "model"),
        (lambda i: i.eval_suite(download=True), "download"),
    ],
)
def test_an_unknown_intent_key_is_refused_by_name(inbox, build, key):
    rejection = refused(inbox, inbox.batch(intents=[build(inbox)]))

    assert rejection.reason is RejectReason.UNKNOWN_KEY and key in rejection.detail
    assert rejection.intent_index == 0


@pytest.mark.parametrize(
    ("where", "value"),
    [
        ("authorization", {"kind": "standing_idle_gpu", "reference": "r", "admin": True}),
        ("review", {"kind": "outputs", "auto_approve": True}),
    ],
)
def test_nested_objects_take_no_extra_keys(inbox, where, value):
    assert refused(inbox, inbox.batch(**{where: value})).reason is RejectReason.UNKNOWN_KEY


@pytest.mark.parametrize(
    "key",
    ["batch_id", "label", "reason", "created_by", "authorization", "review", "intents"],
)
def test_a_required_header_key_is_missed(inbox, key):
    batch = inbox.batch()
    del batch[key]

    rejection = refused(inbox, batch)

    assert rejection.reason is RejectReason.FIELD_MISSING and key in rejection.detail


def test_a_required_intent_key_is_missed(inbox):
    intent = inbox.video()
    del intent["version"]

    assert refused(inbox, inbox.batch(intents=[intent])).reason is RejectReason.FIELD_MISSING


def test_a_hostile_key_name_is_cut_and_made_printable_in_the_detail(inbox):
    rejection = refused(inbox, inbox.batch(**{"\x1b[2J\udcff" + "k" * 5000: 1}))

    assert rejection.reason is RejectReason.UNKNOWN_KEY
    assert len(rejection.detail) <= 300 and rejection.detail.isprintable()


# -- bounded strings and values ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "limit"),
    [
        (lambda i, n: {"label": "x" * n}, 120),
        (lambda i, n: {"reason": "x" * n}, 500),
        (lambda i, n: {"created_by": "x" * n}, 120),
        (lambda i, n: {"capability": "x" * n}, 120),
        (lambda i, n: {"authorization": {"kind": "standing_idle_gpu", "reference": "x" * n}}, 200),
        (lambda i, n: {"intents": [i.video(fields={"prompt": "x" * n})]}, 4000),
        (lambda i, n: {"intents": [i.video(fields={"negative_prompt": "x" * n})]}, 2000),
        (lambda i, n: {"intents": [i.recipe(prompt="x" * n)]}, 4000),
        (lambda i, n: {"intents": [i.recipe(negative_prompt="x" * n)]}, 2000),
        (lambda i, n: {"intents": [i.recipe(recipe="x" * n)]}, 120),
    ],
)
def test_every_free_string_is_bounded(inbox, changes, limit):
    parse(inbox, inbox.batch(**changes(inbox, limit)))

    over = refused(inbox, inbox.batch(**changes(inbox, limit + 1)))

    expected = {RejectReason.STRING_TOO_LONG, RejectReason.AUTHORIZATION_INVALID}
    assert over.reason in expected


@pytest.mark.parametrize(
    "changes",
    [
        {"label": ""},
        {"label": "   "},
        {"label": 7},
        {"label": "two\nlines"},
        {"label": "nul\x00"},
        {"reason": "lone \ud800 surrogate"},
        {"plan_digest": "sha256:abc"},
        {"plan_digest": "md5:" + "0" * 64},
        {"accepted_warnings": "experimental_workflow"},
        {"accepted_warnings": ["a", "a"]},
        {"accepted_warnings": ["Has Space"]},
        {"accepted_warnings": [f"w{n}" for n in range(33)]},
        {"supports": "http://example.invalid"},
        {"supports": "profile:" + "x" * 101},
        {"review": {"kind": "auto"}},
        {"review": {"kind": "rating"}},
        {"review": {"kind": "rating", "sitting": "none"}},
        {"review": {"kind": "outputs", "sitting": "pairs"}},
        {"review": "rating"},
    ],
)
def test_a_bad_header_value_is_refused(inbox, changes):
    reasons = {RejectReason.FIELD_INVALID, RejectReason.STRING_TOO_LONG}

    assert refused(inbox, inbox.batch(**changes)).reason in reasons


def test_a_multiline_prompt_is_kept(inbox):
    batch = parse(inbox, inbox.batch(intents=[inbox.recipe(prompt="one\r\n\ttwo")]))

    assert batch.intents[0].prompt == "one\r\n\ttwo"


@pytest.mark.parametrize(
    "build",
    [
        lambda i: i.video(workflow="../catalog"),
        lambda i: i.video(workflow="Wan"),
        lambda i: i.video(version="1.3"),
        lambda i: i.video(version="latest"),
        lambda i: i.video(fields=[]),
        lambda i: i.video(fields={"frames": 0}),
        lambda i: i.video(fields={"frames": True}),
        lambda i: i.video(fields={"frames": 121.0}),
        lambda i: i.video(fields={"seed": -1}),
        lambda i: i.video(fields={"seed": 2**31}),
        lambda i: i.video(fields={"camera_strength": 1.5}),
        lambda i: i.video(fields={"camera_strength": "1"}),
        lambda i: i.video(fields={"smooth": 1}),
        lambda i: i.video(fields={"motion_profile": "../x"}),
        lambda i: i.video(sources="a.png"),
        lambda i: i.video(sources=[i.root.as_posix() + "/a.png"] * 9),
        lambda i: i.eval_suite(suite_digest="0" * 64),
        lambda i: i.eval_suite(cases=[]),
        lambda i: i.eval_suite(cases=["a", "a"]),
        lambda i: i.eval_suite(arms=["A"]),
        lambda i: i.recipe(recipe="../Portrait"),
        lambda i: i.recipe(recipe="a\\b"),
        lambda i: i.recipe(revision=0),
        lambda i: i.recipe(revision="2"),
        lambda i: i.recipe(prompt=""),
        lambda i: i.recipe(width=1024),
        lambda i: i.recipe(width=32, height=32),
        lambda i: i.recipe(seed=2**32),
        lambda i: "not an object",
    ],
)
def test_a_bad_intent_value_is_refused(inbox, build):
    rejection = refused(inbox, inbox.batch(intents=[build(inbox)]))

    assert rejection.reason is RejectReason.FIELD_INVALID and rejection.intent_index == 0


# -- ids, counts, kinds ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "batch_id",
    ["", "-a", ".a", "A", "a b", "a/b", "..\\a", "a" * 65, "nul", "con.run", "com1", 7, "a\n"],
)
def test_a_bad_batch_id_is_refused(inbox, batch_id):
    assert refused(inbox, inbox.batch(batch_id=batch_id)).reason is RejectReason.BATCH_ID_INVALID


def test_the_longest_batch_id_is_allowed(inbox):
    assert parse(inbox, inbox.batch(batch_id="9" + "a._-" * 15 + "abc")).batch_id


@pytest.mark.parametrize("count", [0, MAX_INTENTS + 1])
def test_the_intent_count_is_bounded(inbox, count):
    batch = inbox.batch(intents=[inbox.recipe()] * count)

    assert refused(inbox, batch).reason is RejectReason.INTENT_COUNT_INVALID


def test_the_largest_intent_count_is_allowed(inbox):
    batch = parse(inbox, inbox.batch(intents=[inbox.recipe()] * MAX_INTENTS))

    assert len(batch.intents) == MAX_INTENTS


def test_intents_must_be_a_list(inbox):
    batch = inbox.batch(intents={"kind": "image_recipe"})

    assert refused(inbox, batch).reason is RejectReason.INTENT_COUNT_INVALID


@pytest.mark.parametrize("kind", ["shell_command", "njr", "", None, ["video_workflow"]])
def test_an_unknown_intent_kind_refuses_the_batch(inbox, kind):
    batch = inbox.batch(intents=[inbox.video(), {"kind": kind}])

    rejection = refused(inbox, batch)

    assert rejection.reason is RejectReason.INTENT_KIND_UNKNOWN and rejection.intent_index == 1


def test_one_bad_intent_rejects_the_whole_batch(inbox):
    intents = [inbox.video(), inbox.video(sources=[str(inbox.outside)])]

    rejection = refused(inbox, inbox.batch(intents=intents))

    assert rejection.reason is RejectReason.SOURCE_OUTSIDE_ROOTS and rejection.intent_index == 1


# -- what a file can never do ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "authorization",
    [
        {"kind": "admin", "reference": "r"},
        {"kind": "standing_idle_gpu", "reference": ""},
    ],
)
def test_a_bad_authorization_is_refused(inbox, authorization):
    batch = inbox.batch(authorization=authorization)

    assert refused(inbox, batch).reason is RejectReason.AUTHORIZATION_INVALID


def test_owner_plan_names_its_plan(inbox):
    owner = {"kind": "owner_plan", "reference": "plan of 2026-12-08"}
    assert parse(inbox, inbox.batch(authorization=owner)).authorization.kind == "owner_plan"
    batch = inbox.batch(authorization=owner)
    del batch["plan_digest"]

    assert refused(inbox, batch).reason is RejectReason.AUTHORIZATION_INVALID


@pytest.mark.parametrize("review", [{"kind": "outputs"}])
def test_a_capability_needs_a_rating_review(inbox, review):
    rated = parse(inbox, inbox.batch(capability="dance transfer"))
    assert rated.capability == "dance transfer"

    batch = inbox.batch(capability="dance transfer", review=review)

    assert refused(inbox, batch).reason is RejectReason.CAPABILITY_WITHOUT_RATING


@pytest.mark.parametrize("workflow", sorted(LTX25_ATTESTED_IDS))
def test_a_workflow_that_needs_a_licence_confirmation_is_refused(inbox, workflow):
    batch = inbox.batch(intents=[inbox.video(workflow=workflow)])

    assert refused(inbox, batch).reason is RejectReason.LICENCE_ATTESTATION_REQUIRED
