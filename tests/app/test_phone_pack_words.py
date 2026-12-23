"""PMF-5 on the PC: a pack's own words for a model family, read and saved from the phone.

Hermetic: the request goes through the real RG-140 steps (``GatewayActions``) against a fake gateway that checks every
payload against the schema; the packs are temp files and the PC's open pack is a real ``PromptWorkspaceState``.
"""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.app.phone_control import pack_fit, pack_words, registry, run_pack
from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.sections_packs import read_pack
from src.app.review_gateway_protocol import ControlRequest
from src.app.site_pack_catalog import pack_digest
from src.gui.models.prompt_pack_model import PromptPackModel
from src.gui.prompt_workspace_state import PromptWorkspaceState
from src.gui.views.model_section_editor_dialog import SectionDraft
from src.promptpacks.model_sections import backup_path_for
from src.utils.prompt_packs import PromptPackInfo
from tests.app.test_phone_control_flow import ControlEnv, _summary
from tests.app.test_phone_control_packs import (  # noqa: F401 - native and site are fixtures
    native,
    site,
    write_pack,
)
from tests.app.test_phone_control_packs import request as run_request
from tests.helpers.review_gateway_fakes import validate_def

ZIMAGE = "z_image"
ROWS = [
    {"text": "misty path", "negative": "blurry"},
    {"text": ""},  # an empty slot: the compiler makes no row of it
    {
        "text": "old oak",
        "negative": "low quality",
        "loras": [["detail_tweaker", 0.6]],
        "model_sections": {
            ZIMAGE: {"text": "An old oak.\nLow sun.", "loras": [], "later_part": {"kept": 1}},
            "flux2_klein": {"negative": ""},
        },
    },
]


@pytest.fixture
def words(site, tmp_path):  # noqa: F811
    write_pack(site.pack.parent, rows=ROWS)
    PromptPackModel.load_from_file(site.pack).save_to_file(site.pack)  # as the PC writes it
    workspace = PromptWorkspaceState()
    site.app.app_state.prompt_workspace_state = workspace
    environment = ControlEnv(tmp_path / "gateway", controls=dict(registry.CONTROLS))
    site.context = replace(site.context, ledger=environment.ledger)
    environment.actions._context = site.context
    environment.pair()
    yield SimpleNamespace(env=environment, site=site, path=site.pack, workspace=workspace)
    environment.close()


def target(words, digest=None):
    return {**words.site.target, "digest": digest or pack_digest(words.path)}


def prepare(words, digest=None, **params):
    record = words.env.control("pack_words_save", target(words, digest), **params)
    return record, words.env.answer(record)


def save(words, **params):
    record, answer = prepare(words, **params)
    assert answer["outcome"] == "applied", answer
    return words.env.answer(words.env.confirm_control(record, _summary(answer)["revision"]))


def refusal(words, params, digest=None) -> str:
    request = ControlRequest("pack_words_save", "prepare", target(words, digest), params)
    with pytest.raises(ActionRefused) as found:
        pack_words.HANDLER.compile(words.site.context, request, None, lambda: 7)
    return found.value.detail


def slots(words) -> list[dict]:
    return json.loads(words.path.read_text(encoding="utf-8"))["pack_data"]["slots"]


# -- the sections -------------------------------------------------------------------------------------------------------


def test_the_sections_hold_the_words_as_stored_and_count_the_rest(words) -> None:
    pack = read_pack(PromptPackInfo("forest", words.path))
    listed, page = pack_words.build_sections([pack])
    for section, name in ((listed, "pack_sections"), (page, "pack_words")):
        validate_def(section.body, f"section_body_{name}")

    [entry] = listed.body["packs"]
    assert entry["basic"] == "sdxl" and entry["pages"] == 1 and entry["digest"] == pack.digest
    assert entry["families"] == SectionDraft(PromptPackModel.load_from_file(words.path)).families()
    assert page.name == f"pack_words/{pack.id}"
    entries = sorted(page.body["entries"], key=lambda entry: entry["family"])
    assert entries == [
        {"row": 2, "family": "flux2_klein", "negative": ""},
        {"row": 2, "family": ZIMAGE, "text": "An old oak.\nLow sun.", "loras": 0},
    ]


def test_a_path_or_a_too_long_text_is_named_never_sent() -> None:
    private = r"door like C:\Users\someone\door.png"
    found = pack_words.entry_of(1, ZIMAGE, {"text": private, "negative": "x" * 2001})
    assert found == {"row": 1, "family": ZIMAGE, "fixed": ["text", "negative"]}


def test_long_words_go_over_several_pages_that_each_fit(tmp_path) -> None:
    rows = [{"text": "a", "model_sections": {ZIMAGE: {"text": "é" * 4000}}} for _ in range(40)]
    pack = read_pack(PromptPackInfo("long", write_pack(tmp_path, "long", rows)))
    pages = pack_words.word_pages(pack)
    assert len(pages) > 1
    assert [entry["row"] for page in pages for entry in page] == list(range(1, 41))
    for section in pack_words.build_sections([pack]):
        validate_def(section.body, f"section_body_{section.name.partition('/')[0]}")


# -- the save ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "change"),
    [
        (
            {"row": 1, "family": ZIMAGE, "text": "A path in mist.\n", "negative": ""},
            lambda d: (
                d.set(0, ZIMAGE, "text", "A path in mist.\n"),
                d.set(0, ZIMAGE, "negative", ""),
            ),
        ),
        (
            {"row": 2, "family": ZIMAGE, "text": "Só ein Baum"},
            lambda d: d.set(2, ZIMAGE, "text", "Só ein Baum"),
        ),
        (
            {"row": 2, "family": ZIMAGE, "use_basic": ["text"]},
            lambda d: d.use_basic(2, ZIMAGE, "text"),
        ),
        (
            {"row": 2, "family": "flux2_klein", "use_basic": ["negative"]},
            lambda d: d.use_basic(2, "flux2_klein", "negative"),
        ),
    ],
)
def test_a_phone_save_gives_the_same_file_as_a_pc_save(words, tmp_path, params, change) -> None:
    folder = tmp_path / "pc" / "packs"
    folder.mkdir(parents=True)
    pc_file = folder / words.path.name
    pc_file.write_bytes(words.path.read_bytes())
    workspace = PromptWorkspaceState()
    draft = SectionDraft(workspace.load_pack(pc_file))
    change(draft)
    draft.save(workspace)

    answer = save(words, **params)

    assert answer["outcome"] == "applied", answer
    assert words.path.read_bytes() == pc_file.read_bytes()
    result = answer["receipt"]["result"]["pack_words_save"]
    assert result == {
        "digest": pack_digest(words.path),
        "row": params["row"],
        "family": params["family"],
    }
    assert words.env.admitted() == []


def test_everything_else_in_the_pack_stays_as_it_is(words) -> None:
    before = words.path.read_text(encoding="utf-8").splitlines()
    save(words, row=2, family=ZIMAGE, text="Changed.")
    after = words.path.read_text(encoding="utf-8").splitlines()
    changed = [(old, new) for old, new in zip(before, after, strict=True) if old != new]
    assert len(changed) == 1
    assert "An old oak." in changed[0][0] and "Changed." in changed[0][1]


def test_the_first_section_of_a_pack_is_backed_up_first(words) -> None:
    write_pack(words.path.parent, rows=[{"text": "misty path"}])
    before = json.loads(words.path.read_text(encoding="utf-8"))
    save(words, row=1, family=ZIMAGE, text="A path.")
    kept = json.loads(backup_path_for(words.path).read_text(encoding="utf-8"))
    assert kept["pack_data"]["slots"] == before["pack_data"]["slots"]


def test_an_out_of_date_fingerprint_is_refused_and_nothing_is_written(words) -> None:
    before = words.path.read_bytes()
    assert refusal(words, {"row": 1, "family": ZIMAGE, "text": "x"}, "0" * 64) == "source_changed"
    assert words.path.read_bytes() == before

    record, answer = prepare(words, row=1, family=ZIMAGE, text="From the phone")
    changed = before.replace(b"misty path", b"misty lane")
    words.path.write_bytes(changed)  # saved on the PC between the check and the confirm
    late = words.env.answer(words.env.confirm_control(record, _summary(answer)["revision"]))
    assert late["outcome"] == "refused" and late["receipt"]["detail"] == "source_changed"
    assert words.path.read_bytes() == changed
    assert not backup_path_for(words.path).exists()


def compiled(words, **params):
    request = ControlRequest("pack_words_save", "prepare", target(words), params)
    return pack_words.HANDLER.compile(words.site.context, request, None, lambda: 7)


def test_a_pack_changed_after_the_last_check_is_not_written(words) -> None:
    found = compiled(words, row=1, family=ZIMAGE, text="x")
    changed = words.path.read_bytes() + b"\n"
    words.path.write_bytes(changed)
    with pytest.raises(ActionRefused) as refused:
        found.apply("receipt1")
    assert refused.value.detail == "source_changed"
    assert words.path.read_bytes() == changed


@pytest.mark.parametrize(
    ("params", "detail"),
    [
        ({"text": "x" * 4001}, "setting_invalid"),
        ({"negative": "x" * 2001}, "setting_invalid"),
        ({"text": " \n"}, "prompt_required"),
        ({"text": "a\x00b"}, "setting_invalid"),
        ({"text": "a\ud800b"}, "setting_invalid"),
        ({"text": 5}, "setting_invalid"),
        ({"text": r"<lora:..\..\x:1>"}, "setting_invalid"),
        ({"text": "x", "path": "y"}, "setting_unknown"),
        ({"text": "x", "use_basic": ["text"]}, "setting_invalid"),
        ({"use_basic": ["loras"]}, "setting_invalid"),
        ({"use_basic": [["text"]]}, "setting_invalid"),
        ({"use_basic": ["negative"]}, "no_change"),
        ({}, "no_change"),
        ({"text": "x", "row": 0}, "choice_unavailable"),
        ({"text": "x", "row": 3}, "choice_unavailable"),
        ({"text": "x", "row": True}, "setting_invalid"),
        ({"text": "x", "family": "sdxl"}, "choice_unavailable"),  # the basic wording's own
        ({"text": "x", "family": "flux"}, "choice_unavailable"),
        ({"text": "x", "family": "nobody"}, "choice_unavailable"),
        ({"text": "x", "family": ["z_image"]}, "setting_invalid"),
    ],
)
def test_the_pc_checks_everything_again_and_writes_nothing(words, params, detail) -> None:
    before = words.path.read_bytes()
    assert refusal(words, {"row": 1, "family": ZIMAGE, **params}) == detail
    assert words.path.read_bytes() == before


def test_words_the_phone_was_not_shown_are_not_replaced(words) -> None:
    rows = [{"text": "a", "model_sections": {ZIMAGE: {"text": r"see C:\a\b.png"}}}]
    write_pack(words.path.parent, rows=rows)
    assert refusal(words, {"row": 1, "family": ZIMAGE, "text": "x"}) == "setting_invalid"


def test_a_pack_open_on_the_pc_with_unsaved_edits_is_refused(words) -> None:
    words.workspace.load_pack(words.path)
    record, answer = prepare(words, row=1, family=ZIMAGE, text="From the phone")
    before = words.path.read_bytes()
    words.workspace.set_slot_text(0, "typed on the PC")

    late = words.env.answer(words.env.confirm_control(record, _summary(answer)["revision"]))

    assert late["outcome"] == "refused"
    assert late["receipt"]["result"]["pack_words_save"] == {"code": "pc_editing"}
    assert words.path.read_bytes() == before
    assert words.workspace.current_pack.slots[0].text == "typed on the PC"


def test_a_pack_in_the_pcs_words_window_is_refused(words) -> None:
    words.workspace.load_pack(words.path)
    words.workspace.words_window_open = True
    request = {"row": 1, "family": ZIMAGE, "text": "x"}
    assert refusal(words, request) == "app_busy"
    words.workspace.words_window_open = False
    assert compiled(words, **request).apply is not None


def test_edits_begun_on_the_pc_after_the_last_check_are_refused_too(words) -> None:
    words.workspace.load_pack(words.path)
    found = compiled(words, row=1, family=ZIMAGE, text="x")
    before = words.path.read_bytes()
    words.workspace.set_slot_text(0, "typed on the PC")
    with pytest.raises(ActionRefused) as refused:
        found.apply("receipt1")
    assert refused.value.result == {"code": "pc_editing"}
    assert words.path.read_bytes() == before


def test_a_pack_open_on_the_pc_is_loaded_again_so_its_next_save_keeps_the_words(words) -> None:
    words.workspace.load_pack(words.path)
    save(words, row=1, family=ZIMAGE, text="From the phone")
    words.workspace.set_slot_text(0, "typed on the PC")
    words.workspace.save_current_pack()
    assert slots(words)[0]["text"] == "typed on the PC"
    assert slots(words)[0]["model_sections"][ZIMAGE] == {"text": "From the phone"}


def test_a_repeated_confirm_answers_with_the_first_save(words) -> None:
    found = compiled(words, row=1, family=ZIMAGE, text="x")
    first = found.apply("receipt1")
    before = words.path.read_bytes()
    assert found.apply("receipt1") == first
    assert pack_words.HANDLER.done_before(words.site.context, "receipt1") == first
    assert words.path.read_bytes() == before
    assert pack_words.HANDLER.done_before(words.site.context, "../receipt1") is None


def test_a_save_has_every_pack_section_sent_again_at_once(words) -> None:
    sources = [
        source
        for handler in (pack_words.HANDLER, run_pack.HANDLER)
        for source in handler.section_sources(words.site.context)
        if source.due is not None
    ]
    assert len(sources) == 4 and not any(source.due() for source in sources)
    save(words, row=1, family=ZIMAGE, text="x")
    assert all(source.due() for source in sources)
    list(sources[0].build())
    assert not sources[0].due() and sources[1].due()


def test_nothing_private_is_logged(words, caplog, monkeypatch) -> None:
    caplog.set_level(logging.DEBUG)
    save(words, row=1, family=ZIMAGE, text="secret words")

    def fails(*_args):
        raise OSError(f"cannot write {words.path}")

    monkeypatch.setattr(pack_words, "write_row_words", fails)
    record, answer = prepare(words, row=1, family=ZIMAGE, text="secret again")
    late = words.env.answer(words.env.confirm_control(record, _summary(answer)["revision"]))
    assert late["receipt"]["detail"] == "compile_failed"
    for private in ("secret", str(words.path), words.path.name):
        assert private not in caplog.text


# -- a run --------------------------------------------------------------------------------------------------------------


@pytest.fixture
def zimage(words, monkeypatch):
    """The run's checkpoint counts as another family than the pack's basic wording is for."""

    save(words, row=1, family=ZIMAGE, text="A path in mist.", negative="fog")
    words.site.target = target(words)
    monkeypatch.setattr(pack_fit, "_resolve", lambda _name: SimpleNamespace(family=ZIMAGE))
    return words


def _command(words, monkeypatch, **params):
    """What a run asks the Site's compile for."""

    asked = []
    compile_pack = words.site.host.compile_pack

    def compile_and_note(command):
        asked.append(command)
        return compile_pack(command)

    monkeypatch.setattr(words.site.host, "compile_pack", compile_and_note)
    found = run_pack.HANDLER.compile(
        words.site.context, run_request(words.site, **params), None, lambda: 7
    )
    return asked[-1], found


def test_a_run_with_a_changed_part_keeps_the_models_own_other_part(zimage, monkeypatch) -> None:
    edits = {"1": {"positive": "A path at noon."}}
    command, found = _command(zimage, monkeypatch, rows=[1], row_edits=edits)
    assert command.section_family == ZIMAGE
    assert command.row_edits == ((0, "A path at noon.", None),)
    [job] = found.records
    assert "A path at noon." in job.positive_prompt and "fog" in job.negative_prompt
    assert job.negative_prompt.count("blurry") == 1  # the global negative's, not the basic row's
    assert "Uses the pack's own words for Z-Image in 1 row." in found.lines


def test_the_models_own_words_sent_back_are_no_change(zimage, monkeypatch) -> None:
    edits = {"1": {"positive": "A path in mist."}}
    command, _found = _command(zimage, monkeypatch, rows=[1], row_edits=edits)
    assert command.row_edits == ()
