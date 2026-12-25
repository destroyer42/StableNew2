# ruff: noqa: F811 - the imported fixtures are named again as test parameters
"""PHONE-PACK-VARIATIONS on the PC: variations for one pack run, what is published for them and the AI ask.

Hermetic, as ``test_phone_control_packs``: the real PromptPack builder, Matrix planner and Preview compiler. The AI is a
fake of the PC's AI Assist service; nothing is loaded and nothing runs on the GPU.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.ai_assist.contracts import (
    SUGGESTION_SCHEMA_ID,
    AssistOutcome,
    AssistSuggestion,
    OutcomeCode,
    SlotProposal,
    SlotValues,
    SuggestionKind,
)
from src.app.phone_control import registry, run_pack
from src.app.phone_control.assist import AssistHandler
from src.app.phone_control.plan import ActionRefused, StillWorking
from src.app.phone_control.sections import envelope
from src.app.phone_control.sections_packs import (
    FIT_FEATURE,
    SIZE_OFFER_FEATURE,
    VARIATIONS_FEATURE,
    build_sections,
    pack_id,
    section_sources,
)
from src.app.review_gateway_protocol import ControlRequest, utc_now
from src.app.site_pack_catalog import pack_digest
from src.pipeline.phone_settings_provenance import PHONE_CONTROL_KEY
from src.utils.prompt_packs import PromptPackInfo
from tests.app.test_phone_control_assist import FakeAssist
from tests.app.test_phone_control_flow import ControlEnv, _summary
from tests.app.test_phone_control_packs import (
    compiled,
    refused,
    same_job,
    site,  # noqa: F401 - the fixture
    write_pack,
)
from tests.controller.test_site_phone_admission import native  # noqa: F401 - the fixture
from tests.helpers.review_gateway_fakes import validate_def

ROWS = [
    {"text": "a red barn, [[weather]]", "negative": "blurry"},
    {"text": "old oak, [[weather]], low sun"},
    {"text": "plain path"},
]
WEATHER = ["rain", "fog", "snow"]


def matrix_pack(site, rows=ROWS, values=WEATHER, **matrix):
    """The fixture's pack with a stored Matrix of one slot."""

    slots = [{"name": "weather", "values": list(values)}]
    declared = {"enabled": True, "limit": 8, "slots": slots, **matrix}
    document = json.loads(site.pack.read_text(encoding="utf-8"))
    document["pack_data"] = {"name": "forest", "slots": rows, "matrix": declared}
    site.pack.write_text(json.dumps(document), encoding="utf-8")
    site.target = {"pack": pack_id("forest"), "digest": pack_digest(site.pack)}
    return site


def slot(row, name, *values) -> dict:
    return {"row": row, "name": name, "values": list(values)}


# -- the compile --------------------------------------------------------------------------------------------------


def test_a_run_without_variations_compiles_the_same_jobs_as_before(site):
    matrix_pack(site)
    plain = compiled(site, rows=(1, 3))
    unchanged = compiled(site, rows=(1, 3), row_slots=[slot(1, "weather", *WEATHER)])

    assert len(plain.records) == len(unchanged.records) == 6
    for mine, theirs in zip(unchanged.records, plain.records, strict=True):
        same_job(mine, theirs)
    assert unchanged.provenance_extra in (None, {})
    assert "run_only" not in json.dumps(plain.records[0].to_dict(), default=str)


def test_more_values_and_a_new_slot_expand_only_their_row_and_never_write_the_pack(site):
    matrix_pack(site)
    before = site.pack.read_bytes()
    edits = {"1": {"positive": "a red barn, [[weather]], [[season]]"}}
    changes = [
        slot(1, "weather", "rain", "snow", "a thin mist"),
        slot(1, "season", "spring", "autumn"),
    ]

    phone = compiled(site, rows=(1, 2), row_edits=edits, row_slots=changes)

    by_row: dict[int, list] = {}
    for job in phone.records:
        by_row.setdefault(job.prompt_pack_row_index, []).append(job)
    assert [len(by_row[0]), len(by_row[1])] == [6, 3]
    words = {job.positive_prompt for job in by_row[0]}
    assert "a red barn, a thin mist, autumn" in " | ".join(words) and len(words) == 6
    assert not any("[[" in word for word in words)
    assert "2 rows, (6 + 3) variations × 1 batch run = 9 jobs" in phone.lines[0]
    assert "Your variations in 1 row, for this run only." in phone.lines
    shown = {change["label"]: change for change in phone.changes if "[[" in change["label"]}
    assert shown["[[season]] row 1"]["to"] == "spring, autumn"
    assert shown["[[weather]] row 1"]["from"] == "rain, fog, snow"
    assert shown["[[weather]] row 2"]["from"] == shown["[[weather]] row 2"]["to"]
    document = json.dumps(by_row[0][0].to_dict(), default=str)
    assert '"run_only": true' in document and "a thin mist" in document
    assert phone.provenance_extra["variations"]["rows"] == [
        {"row": 1, "slots": ["weather", "season"]}
    ]
    assert site.pack.read_bytes() == before


def test_more_than_the_planners_default_of_eight_is_not_cut(site):
    matrix_pack(site, limit=2)
    values = [f"sky {number}" for number in range(12)]

    phone = compiled(site, rows=(1,), row_slots=[slot(1, "weather", *values)])

    assert len(phone.records) == 12
    assert "1 row × 12 variations × 1 batch run = 12 jobs" in phone.lines[0]


@pytest.mark.parametrize(
    "changes, detail",
    [
        ([slot(2, "weather", "rain")], "setting_invalid"),  # not a row of this run
        ([slot(1, "weather")], "setting_invalid"),
        ([slot(1, "weather", "rain", "rain")], "setting_invalid"),
        ([slot(1, "weather", "<lora:x:1>")], "setting_invalid"),
        ([slot(1, "season", "spring")], "setting_invalid"),  # its marker is not in the words
        ([slot(1, "weather", *[f"v{n}" for n in range(65)])], "size_unsupported"),
    ],
)
def test_variations_the_pc_cannot_run_are_refused_with_a_closed_code(site, changes, detail):
    matrix_pack(site)

    assert refused(site, rows=(1,), row_slots=changes) == detail


def test_the_run_is_bounded_by_the_phones_job_limit(site):
    matrix_pack(site)
    values = [f"sky {number}" for number in range(64)]
    changes = [slot(row, "weather", *values) for row in (1, 2)]

    assert len(compiled(site, rows=(1, 2), row_slots=changes).records) == 128
    assert (
        refused(site, rows=(1, 2), row_slots=changes, settings={"loop_count": 2})
        == "size_unsupported"
    )


def test_prepare_then_confirm_records_the_run_only_variations(site, tmp_path):
    matrix_pack(site)
    gateway = ControlEnv(tmp_path / "gateway", controls=dict(registry.CONTROLS))
    gateway.actions._context = site.context
    gateway.pair()
    try:
        asked = {"rows": [1], "row_slots": [slot(1, "weather", "rain", "hail")]}
        prepared = gateway.control("run_pack", site.target, **asked)
        summary = _summary(gateway.answer(prepared))
        assert summary["job_count"] == 2
        ack = gateway.answer(gateway.confirm_control(prepared, summary["revision"]))

        assert ack["outcome"] == "applied"
        block = gateway.admitted()[0].provenance.metadata[PHONE_CONTROL_KEY]
        recorded = block["variations"]
        assert (recorded["run_only"], recorded["max_per_row"]) == (True, 64)
        [row] = recorded["rows"]
        assert (row["row"], list(row["slots"])) == (1, ["weather"])
    finally:
        gateway.close()


def test_a_pack_without_its_own_limit_runs_as_many_as_the_desktop_takes(site):
    """The stored Matrix has no limit: the desktop's "max variants" (1 here) holds, and the phone is told so."""

    matrix_pack(site, limit=None)
    page = f"pack/{pack_id('forest')}"
    body = {section.name: section for section in build_sections(site.context, slots=True)}[
        page
    ].body

    assert body["plain_variations"] == len(compiled(site, rows=(1,)).records) == 1
    # With variations the run's own limit is the count, so none is cut.
    changed = [slot(1, "weather", "rain", "hail")]
    assert len(compiled(site, rows=(1,), row_slots=changed).records) == 2


# -- the sections -------------------------------------------------------------------------------------------------


def test_the_slots_are_published_only_for_a_gateway_with_the_feature(site):
    matrix_pack(site)
    plain, varied, fit, sized = section_sources(site.context)

    assert (plain.without, plain.feature) == (VARIATIONS_FEATURE, "")
    assert (varied.feature, varied.without) == (VARIATIONS_FEATURE, "")
    # a gateway gets one of the two fit sections, never both
    assert (fit.feature, fit.without) == (FIT_FEATURE, SIZE_OFFER_FEATURE)
    assert (sized.feature, sized.without) == (SIZE_OFFER_FEATURE, "")
    page = f"pack/{pack_id('forest')}"
    old = {section.name: section for section in build_sections(site.context)}[page]
    new = {section.name: section for section in build_sections(site.context, slots=True)}[page]
    assert "slots" not in old.body and "plain_variations" not in old.body
    assert new.body["slots"] == [{"name": "weather", "count": 3, "values": WEATHER}]
    assert new.body["plain_variations"] == 3
    for section in (old, new):
        validate_def(envelope(section, utc_now())["body"], "section_body_pack")


def test_a_value_the_page_cannot_hold_is_counted_and_not_listed(site, tmp_path):
    path = write_pack(tmp_path, "paths", rows=[{"text": "a [[ref]]"}])
    document = json.loads(path.read_text(encoding="utf-8"))
    values = ["plain", r"C:\Users\someone\door.png"]
    document["pack_data"]["matrix"] = {
        "enabled": True,
        "slots": [{"name": "ref", "values": values}],
    }
    path.write_text(json.dumps(document), encoding="utf-8")
    site.app.packs = [PromptPackInfo("paths", path)]

    sections = build_sections(site.context, slots=True)
    page = next(section for section in sections if section.name.startswith("pack/"))

    assert page.body["slots"] == [{"name": "ref", "count": 2, "values": [], "fixed": True}]
    assert "Users" not in json.dumps(page.body)


# -- the AI ask ---------------------------------------------------------------------------------------------------


@pytest.fixture
def asking(site):
    matrix_pack(site)
    ai = FakeAssist()
    site.app.ai_assist = ai
    handler = AssistHandler()

    def ask(row=1, target=None, settings=None, **params):
        request = ControlRequest(
            "assist",
            "prepare",
            target or site.target,
            {"ask": "slot_proposal", "for": "pack_row", "row": row, **params},
            settings=tuple(sorted((settings or {}).items())),
        )
        return handler.compile(site.context, request, None, lambda: 1)

    return SimpleNamespace(site=site, ai=ai, ask=ask)


def answer(ai: FakeAssist, **members) -> None:
    request, on_done = ai.waiting.pop(0)
    suggestion = AssistSuggestion(SUGGESTION_SCHEMA_ID, request.kind, request.request_id, **members)
    on_done(AssistOutcome(OutcomeCode.SUGGESTION, request.request_id, suggestion=suggestion))


def answered(asking, **kwargs) -> list[dict]:
    with pytest.raises(StillWorking):
        asking.ask(**kwargs)
    found = asking.ask(**kwargs)
    validate_def(found.result, "control_result_assist")
    return found.result["variations"]


def test_a_row_that_uses_a_slot_is_offered_more_values_for_it(asking):
    with pytest.raises(StillWorking):
        asking.ask(text="colder weather")
    [request] = asking.ai.requests
    assert request.kind is SuggestionKind.SLOT_VARIETY and request.goal_text == "colder weather"
    answer(asking.ai, slot_values=(SlotValues("weather", ("hail", "rain", "sleet"), "colder"),))

    found = asking.ask(text="colder weather")

    # "rain" is already there, so the judge drops it; nothing is repaired.
    assert found.result["variations"] == [{"name": "weather", "values": ["hail", "sleet"]}]
    assert found.title == "Variation ideas" and found.records == ()
    validate_def(found.result, "control_result_assist")


def test_a_row_without_a_slot_is_offered_a_new_one_with_its_marker_placed(asking):
    with pytest.raises(StillWorking):
        asking.ask(row=3)
    [request] = asking.ai.requests
    assert request.kind is SuggestionKind.SLOT_PROPOSAL and request.positive_text == "plain path"
    proposals = (
        SlotProposal("season", ("spring", "summer", "autumn"), 0, "the light changes"),
        SlotProposal("weather", ("rain", "fog", "snow"), 0, "a name the pack has"),
    )
    asking.ai.waiting[0] = (request, asking.ai.waiting[0][1])
    answer(asking.ai, slot_proposals=proposals)

    [found] = asking.ask(row=3).result["variations"]

    assert found["name"] == "season" and found["values"] == ["spring", "summer", "autumn"]
    assert "[[season]]" in found["positive"] and "plain path" in found["positive"]


def test_the_runs_words_decide_which_help_is_asked(asking):
    with pytest.raises(StillWorking):
        asking.ask(row=1, settings={"positive": "a red barn at dusk"})

    [request] = asking.ai.requests
    assert request.kind is SuggestionKind.SLOT_PROPOSAL
    assert request.positive_text == "a red barn at dusk"


@pytest.mark.parametrize(
    "kwargs, detail",
    [
        ({"target": {"pack": "0" * 16, "digest": "0" * 64}}, "choice_unavailable"),
        ({"row": 9}, "choice_unavailable"),
        ({"settings": {"positive": "  "}}, "prompt_required"),
    ],
)
def test_an_ask_about_what_is_not_there_is_refused_before_the_ai(asking, kwargs, detail):
    with pytest.raises(ActionRefused) as found:
        asking.ask(**kwargs)

    assert found.value.detail == detail and asking.ai.requests == []


def test_a_changed_pack_is_refused_as_run_pack_refuses_it(asking):
    with pytest.raises(ActionRefused) as found:
        asking.ask(target={**asking.site.target, "digest": "0" * 64})

    assert found.value.detail == "source_changed" and asking.ai.requests == []
    assert refused(asking.site, target=asking.site.target | {"digest": "0" * 64}) == (
        "source_changed"
    )
    assert run_pack.HANDLER is registry.CONTROLS["run_pack"].inner
