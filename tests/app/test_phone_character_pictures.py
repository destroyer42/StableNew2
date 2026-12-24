"""CHAR-TRAIN-3B1 on the phone: the ``character_pictures`` section and control, against the PC's own service."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.app.character_pictures import take_results
from src.app.phone_control import character_pictures
from src.app.phone_control.character_pictures import pictures_section
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections import MAX_SECTION_BYTES, section_sources
from src.app.review_gateway_protocol import ControlRequest, encode_json
from src.characters.dataset.export import file_sha256
from src.characters.training_pictures import STEP, TrainingPictures
from src.generation_profiles.characters import CharacterShelf
from tests.app.test_phone_control_flow import ControlEnv, _summary
from tests.helpers.review_gateway_fakes import validate_def

NAME = character_pictures.CONTROL


@pytest.fixture(autouse=True)
def app_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The app's own data folder (To Rate, face match) is a temporary one, never this PC's."""

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))


@pytest.fixture
def phone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A paired phone on a real job queue, and one character that is ready. The edit model's files are not looked for."""

    monkeypatch.setattr(
        "src.image_backends.comfy_klein_graphs.require_klein_comfy_files", lambda _: None
    )

    source = tmp_path / "reference.png"
    Image.new("RGB", (768, 1024), (80, 60, 40)).save(source)
    shelf = CharacterShelf()
    character = shelf.create(
        "Character A",
        pictures=[source],
        trigger="chr_a",
        class_word="woman",
        build_phrase="average build",
        confirmed_adult=True,
        confirmed_ai_generated=True,
    )
    env = ControlEnv(tmp_path / "env", controls={NAME: character_pictures.HANDLER})
    env.pair()
    app = SimpleNamespace(
        job_service=env.jobs, app_state=SimpleNamespace(content_visibility_mode="nsfw")
    )
    context = ControlContext(app=app, repository=env.repository)
    env.actions._context = context
    pictures = TrainingPictures(shelf, entries=env.repository.get_job_entries)

    def ask(act: str, **more: Any) -> dict:
        run = pictures.newest(character.character_id)
        shown = {"run": run.run_id if run else "", **more}
        return env.control(NAME, {}, character=character.character_id, act=act, **shown)

    def do(act: str, **more: Any) -> dict:
        prepared = ask(act, **more)
        ack = env.answer(prepared)
        assert "receipt" in ack, ack
        summary = _summary(ack)
        return env.answer(env.confirm_control(prepared, summary["revision"]))

    def view() -> dict:
        return pictures.view(pictures.newest(character.character_id))

    yield SimpleNamespace(
        env=env,
        app=app,
        context=context,
        pictures=pictures,
        cid=character.character_id,
        ask=ask,
        do=do,
        view=view,
        rows=lambda: [row["id"] for row in view()["next"]],
    )
    env.close()


def plan(phone: Any) -> dict:
    empty = phone.pictures.view(None)
    return phone.do("plan", made=100, outfits=empty["outfits"], places=empty["settings"])


def test_the_plan_is_made_on_the_phone_and_queues_nothing(phone: Any) -> None:
    ack = plan(phone)

    validate_def(ack, "acknowledgement")
    assert ack["receipt"]["result"][NAME]["run"] == phone.pictures.newest(phone.cid).run_id
    assert phone.env.submitted == []
    assert [line["planned"] for line in phone.view()["table"]] == [20, 35, 45]


def test_a_plan_asked_again_after_a_lost_answer_is_the_same_plan(phone: Any) -> None:
    empty = phone.pictures.view(None)
    values = {"made": 100, "outfits": empty["outfits"], "places": empty["settings"]}
    params = {"character": phone.cid, "act": "plan", "run": "", **values}
    action = character_pictures.HANDLER.compile(
        phone.context, ControlRequest(NAME, "queue", {}, params), None, lambda: 1
    )

    assert action.apply("receipt-1") == action.apply("receipt-1")
    with pytest.raises(ActionRefused) as refused:
        action.apply("receipt-2")
    assert refused.value.detail == "settings_stale" and refused.value.result["why"]


def test_without_a_to_rate_folder_the_plan_and_the_section_still_work(
    phone: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    plan(phone)

    source, _set = character_pictures.section_sources(phone.context, MAX_SECTION_BYTES)
    [section] = source.build()

    validate_def(section.body, "section_body_character_pictures")
    assert [one["id"] for one in section.body["characters"]] == [phone.cid]


def test_exactly_the_shown_rows_are_queued_and_only_once(phone: Any) -> None:
    plan(phone)
    shown = phone.rows()
    phone.do("off", rows=shown[:2])
    rows = phone.rows()
    assert not set(shown[:2]) & set(rows) and len(rows) == 25
    first, second = phone.ask("queue", rows=rows), phone.ask("queue", rows=rows)
    summaries = [_summary(phone.env.answer(one)) for one in (first, second)]
    revisions = [summary["revision"] for summary in summaries]

    ack = phone.env.answer(phone.env.confirm_control(first, revisions[0]))
    again = phone.env.answer(phone.env.confirm_control(second, revisions[1]))

    validate_def(ack, "acknowledgement")
    assert ack["outcome"] == "applied", (ack, summaries)
    assert len(ack["receipt"]["job_ids"]) == 25
    assert again["outcome"] == "refused"
    assert "still in the queue" in again["receipt"]["result"][NAME]["why"]
    [(records, _policy)] = phone.env.submitted
    run = phone.pictures.newest(phone.cid)
    assert [run.rows[row]["job"] for row in rows] == [record.job_id for record in records]
    assert all(tuple(record.stage_chain_labels) == ("img2img",) for record in records)


def test_an_old_list_is_refused_in_the_pcs_words(phone: Any) -> None:
    plan(phone)
    ack = phone.env.answer(phone.ask("queue", rows=phone.rows()[1:]))

    validate_def(ack, "acknowledgement")
    assert ack["outcome"] == "refused" and ack["receipt"]["detail"] == "settings_stale"
    assert ack["receipt"]["result"][NAME]["why"]
    assert phone.env.submitted == []


def test_sfw_mode_neither_shows_nor_changes_an_adult_character(phone: Any) -> None:
    plan(phone)
    section, _due = pictures_section(phone.pictures, mode="sfw")
    assert section.body["characters"] == []
    validate_def(section.body, "section_body_character_pictures")

    phone.app.app_state.content_visibility_mode = "sfw"
    ack = phone.env.answer(phone.ask("off", rows=phone.rows()[:1]))
    assert ack["receipt"]["detail"] == "choice_unavailable"


def test_the_section_says_what_the_pc_says_and_names_what_does_not_fit(phone: Any) -> None:
    plan(phone)
    section, due = pictures_section(phone.pictures, limit=MAX_SECTION_BYTES)
    validate_def(section.body, "section_body_character_pictures")
    [one] = section.body["characters"]
    assert one == {"id": phone.cid, **phone.view()} and due == []
    assert len(encode_json(section.body)) < MAX_SECTION_BYTES
    text = str(section.body)
    assert ".png" not in text and "chr_a" not in text

    small, _due = pictures_section(phone.pictures, limit=2000)
    assert (small.body["characters"], small.body["left_out"]) == ([], [phone.cid])


def test_only_a_gateway_that_lists_the_feature_gets_the_section() -> None:
    sources = section_sources(ControlContext(), lambda: [], handlers=())

    features = [source.feature for source in sources]
    assert features.count(character_pictures.FEATURE) == 1
    assert features.count(character_pictures.SET_FEATURE) == 1


def test_results_are_taken_in_by_one_thread_at_a_time(phone: Any) -> None:
    asked: list[str] = []

    class Slow:
        def sync(self, character_id: str, _scorer: object) -> None:
            asked.append(character_id)
            assert take_results(self, ["other"], scorer=lambda: None) is None

    thread = take_results(Slow(), ["one"], scorer=lambda: None)
    assert thread is not None
    thread.join(10)
    assert asked == ["one"]
    assert take_results(Slow(), []) is None


# ------------------------------------------------------------------ the kept set (CHAR-TRAIN-3B2)


def answered(phone: Any, tmp_path: Path, kept: int, rejected: int) -> None:
    """The first pictures of the plan as made and answered."""

    plan(phone)
    run = phone.pictures.newest(phone.cid)

    def change(rows: dict[str, dict[str, Any]]) -> None:
        for index, key in enumerate(list(rows)[: kept + rejected]):
            path = tmp_path / f"{key}.png"
            Image.new("RGB", (8, 8), (index, 0, 0)).save(path)
            verdict = "keep" if index < kept else "reject"
            rows[key].update(job=f"job-{index}", batch=1, file=str(path), verdict=verdict)
            rows[key].update(sha256=file_sha256(path), reason="")

    phone.pictures.runs.change_rows(phone.cid, STEP, run.run_id, change, start=True)


def the_set(phone: Any) -> dict:
    section = character_pictures.set_section(phone.pictures, limit=MAX_SECTION_BYTES)
    validate_def(section.body, "section_body_character_set")
    [one] = section.body["characters"]
    return one


def test_the_set_section_is_what_the_pc_says_and_leaves_out_what_does_not_fit(
    phone: Any, tmp_path: Path
) -> None:
    empty = character_pictures.set_section(phone.pictures)
    validate_def(empty.body, "section_body_character_set")
    assert empty.body == {"characters": []}
    answered(phone, tmp_path, 30, 10)

    shown = phone.pictures.set_view(phone.pictures.newest(phone.cid))
    assert the_set(phone) == {"id": phone.cid, **shown}
    assert ".png" not in str(shown) and "chr_a" not in str(shown)
    assert character_pictures.set_section(phone.pictures, limit=100).body == {"characters": []}
    assert character_pictures.set_section(phone.pictures, mode="sfw").body == {"characters": []}


def test_the_missing_pictures_are_queued_from_the_phone_only_once(
    phone: Any, tmp_path: Path
) -> None:
    answered(phone, tmp_path, 40, 10)
    one = the_set(phone)
    rows = [row["id"] for row in one["missing"]]
    assert 0 < len(rows) <= 25
    first, second = phone.ask("missing", rows=rows), phone.ask("missing", rows=rows)
    summaries = [_summary(phone.env.answer(asked)) for asked in (first, second)]
    assert one["missing_text"] in str(summaries[0])
    revisions = [summary["revision"] for summary in summaries]

    ack = phone.env.answer(phone.env.confirm_control(first, revisions[0]))
    again = phone.env.answer(phone.env.confirm_control(second, revisions[1]))

    validate_def(ack, "acknowledgement")
    assert ack["outcome"] == "applied" and len(ack["receipt"]["job_ids"]) == len(rows)
    assert again["outcome"] == "refused" and len(phone.env.submitted) == 1


def test_the_training_folder_is_asked_for_from_the_phone(phone: Any, tmp_path: Path) -> None:
    answered(phone, tmp_path, 20, 0)
    ack = phone.env.answer(phone.ask("export"))
    validate_def(ack, "acknowledgement")
    assert ack["outcome"] == "refused"
    assert "From 25 kept" in ack["receipt"]["result"][NAME]["why"]


def test_an_early_folder_from_the_phone_is_made_and_shown(phone: Any, tmp_path: Path) -> None:
    answered(phone, tmp_path, 30, 0)
    assert the_set(phone)["export"]
    ack = phone.do("export")
    validate_def(ack, "acknowledgement")
    assert ack["outcome"] == "applied", ack
    assert phone.env.submitted == []
    assert the_set(phone)["exports"][0]["state"] == "asked"
    phone.pictures.sync(phone.cid)
    one = the_set(phone)
    assert one["exports"][0]["state"] == "ready" and not one["export"]
