"""CTW-2 on the phone: a character is started and gets its reference pictures, through the PC's own shelf."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.app.phone_control import character_reference
from src.app.phone_control.character_reference import reference_section
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections import section_sources
from src.app.review_gateway_protocol import ControlRequest
from src.generation_profiles.characters import CharacterShelf
from tests.app.test_phone_control_flow import ControlEnv, _summary
from tests.helpers.review_gateway_fakes import SchemaViolation, validate_def

NAME = character_reference.CONTROL
STAMP = "2026-12-04T10:00:00Z"
DETAILS = {
    "name": "Character A",
    "trigger": "chr_a",
    "class_word": "woman",
    "build_phrase": "average build",
    "confirmed_adult": True,
    "confirmed_ai_generated": True,
}


@pytest.fixture(autouse=True)
def app_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))


@pytest.fixture
def phone(tmp_path: Path) -> Any:
    env = ControlEnv(tmp_path / "env", controls={NAME: character_reference.HANDLER})
    env.pair()
    state = SimpleNamespace(content_visibility_mode="nsfw")
    app = SimpleNamespace(job_service=env.jobs, app_state=state)
    context = ControlContext(
        app=app, repository=env.repository, ledger=env.ledger, output_root=env.root
    )
    env.actions._context = context
    shelf = CharacterShelf()
    count = [0]

    def publish(data: bytes | None = None, size: tuple[int, int] = (768, 1024)) -> dict[str, str]:
        """An item the PC published: a kept picture, or one the phone sent (it is filed the same way)."""

        count[0] += 1
        folder = env.root / "run-refs"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"p{count[0]}.png"
        if data is None:
            Image.new("RGB", size, (count[0], 60, 40)).save(path)
        else:
            path.write_bytes(data)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        library_id = f"{count[0]:032x}"
        env.ledger.mark_published(
            library_id, "1", f"run-refs/{path.name}", digest, "image", "published", STAMP
        )
        return {"library_id": library_id, "sha256": digest}

    def ask(act: str, **more: Any) -> dict:
        return env.control(NAME, {}, act=act, **more)

    def confirm(prepared: dict) -> dict:
        ack = env.answer(prepared)
        assert "action_summary" in ack.get("receipt", {}), ack
        return env.answer(env.confirm_control(prepared, _summary(ack)["revision"]))

    def do(act: str, **more: Any) -> dict:
        return confirm(ask(act, **more))

    yield SimpleNamespace(
        env=env,
        state=state,
        context=context,
        shelf=shelf,
        publish=publish,
        ask=ask,
        confirm=confirm,
        do=do,
    )
    env.close()


def refused(ack: dict) -> tuple[str, str]:
    receipt = ack["receipt"]
    return receipt["detail"], receipt.get("result", {}).get(NAME, {}).get("why", "")


def compile_now(phone: Any, **params: Any) -> Any:
    request = ControlRequest(NAME, "queue", {}, params)
    return character_reference.HANDLER.compile(phone.context, request, None, lambda: 1)


def test_a_character_is_started_and_gets_kept_and_sent_pictures(phone: Any) -> None:
    ack = phone.do("create", **DETAILS)
    validate_def(ack, "acknowledgement")
    (made,) = phone.shelf.list_latest()
    assert ack["receipt"]["result"][NAME] == {"character": made.character_id, "revision": 1}
    assert (made.trigger, made.class_word, made.confirmed_adult) == ("chr_a", "woman", True)

    items = [phone.publish(), phone.publish(size=(300, 300))]
    prepared = phone.ask("add", character=made.character_id, revision=1, pictures=items)
    ack = phone.env.answer(prepared)
    lines = _summary(ack)["lines"]
    assert any("300 × 300 pixels: small" in line for line in lines)  # a warning, not a refusal
    phone.env.answer(phone.env.confirm_control(prepared, _summary(ack)["revision"]))

    now = phone.shelf.latest(made.character_id)
    assert [item.sha256 for item in now.references] == [item["sha256"] for item in items]
    assert phone.shelf.reference_problems(now) == []
    assert phone.env.submitted == []

    phone.do("remove", character=now.character_id, revision=2, reference=items[0]["sha256"])
    left = phone.shelf.latest(made.character_id)
    assert [item.sha256 for item in left.references] == [items[1]["sha256"]]
    assert phone.shelf.reference_path(now.character_id, now.references[0]).is_file()


def test_the_section_has_the_checks_and_no_path(phone: Any) -> None:
    item = phone.publish(size=(300, 300))
    phone.do("create", **DETAILS)
    (made,) = phone.shelf.list_latest()
    phone.do("add", character=made.character_id, revision=1, pictures=[item])

    # Through the same call the app makes, so a source it cannot build is seen here.
    sources = section_sources(phone.context, lambda: (), handlers=(character_reference.HANDLER,))
    (source,) = [one for one in sources if one.feature == character_reference.FEATURE]
    (section,) = source.build()
    validate_def(section.body, "section_body_character_reference")
    (one,) = section.body["characters"]
    assert (one["revision"], one["build_phrase"]) == (2, "average build")
    (picture,) = one["pictures"]
    assert picture["ok"] is False and [line["ok"] for line in picture["checks"]] == [True, False]
    assert "p1.png" not in str(section.body)
    assert not source.due()
    phone.shelf.save(made.character_id, expected_revision=2, notes="on the PC")
    assert source.due()

    phone.state.content_visibility_mode = "sfw"
    assert source.build()[0].body["characters"] == []
    small = reference_section(phone.shelf, limit=10).body
    validate_def(small, "section_body_character_reference")
    assert small["left_out"] == [made.character_id]


def test_a_request_made_twice_changes_nothing_twice(phone: Any) -> None:
    first, second = phone.ask("create", **DETAILS), phone.ask("create", **DETAILS)
    summaries = [_summary(phone.env.answer(one)) for one in (first, second)]
    answers = [
        phone.env.answer(phone.env.confirm_control(one, summary["revision"]))
        for one, summary in zip((first, second), summaries, strict=True)
    ]
    assert refused(answers[1])[0] == "setting_invalid"
    (made,) = phone.shelf.list_latest()

    cid, items = made.character_id, [phone.publish()]
    first, second = (phone.ask("add", character=cid, revision=1, pictures=items) for _ in range(2))
    summaries = [_summary(phone.env.answer(one)) for one in (first, second)]
    assert "receipt" in phone.env.answer(phone.env.confirm_control(first, summaries[0]["revision"]))
    again = phone.env.answer(phone.env.confirm_control(second, summaries[1]["revision"]))
    assert refused(again)[0] == "settings_stale"
    assert phone.shelf.latest(cid).revision == 2


def test_a_lost_answer_is_given_again_and_writes_nothing(phone: Any) -> None:
    action = compile_now(phone, act="create", **DETAILS)
    result = action.apply("receipt-1")
    assert action.apply("receipt-1") == result
    assert character_reference.HANDLER.done_before(phone.context, "receipt-1") == result
    assert character_reference.HANDLER.done_before(phone.context, "receipt-2") is None
    assert len(phone.shelf.list_latest()) == 1


def test_a_revision_that_changed_meanwhile_is_reported_not_overwritten(phone: Any) -> None:
    made = phone.shelf.create("Character A")
    action = compile_now(phone, act="details", character=made.character_id, revision=1, **DETAILS)
    phone.shelf.save(made.character_id, expected_revision=1, notes="on the PC")

    with pytest.raises(ActionRefused) as late:
        action.apply("receipt-1")
    assert late.value.detail == "settings_stale"
    with pytest.raises(ActionRefused) as early:
        compile_now(phone, act="details", character=made.character_id, revision=1, **DETAILS)
    assert early.value.detail == "settings_stale"
    now = phone.shelf.latest(made.character_id)
    assert (now.revision, now.notes, now.trigger) == (2, "on the PC", "")


def test_nine_pictures_no_picture_and_a_known_one_are_refused_in_words(phone: Any) -> None:
    items = [phone.publish() for _ in range(9)]
    made = phone.shelf.create("Character A")
    ask = {"act": "add", "character": made.character_id}
    phone.do("add", character=made.character_id, revision=1, pictures=items[:8])

    for pictures, detail, said in (
        (items[8:], "setting_invalid", "at most 8"),
        (items[:1], "no_change", "Already a reference picture"),
        ([phone.publish(b"words")], "setting_invalid", "not a picture"),
    ):
        with pytest.raises(ActionRefused) as error:
            compile_now(phone, **ask, revision=2, pictures=pictures)
        assert error.value.detail == detail and said in error.value.result["why"]
    assert phone.shelf.latest(made.character_id).revision == 2


def test_a_known_picture_whose_copy_is_gone_can_be_added_again(phone: Any) -> None:
    item = phone.publish()
    made = phone.shelf.create("Character A")
    phone.do("add", character=made.character_id, revision=1, pictures=[item])
    now = phone.shelf.latest(made.character_id)
    os.unlink(phone.shelf.reference_path(made.character_id, now.references[0]))

    phone.do("add", character=made.character_id, revision=2, pictures=[item])
    again = phone.shelf.latest(made.character_id)
    assert len(again.references) == 1 and phone.shelf.missing_pictures(again) == 0


def test_eight_warnings_still_fit_the_summary(phone: Any) -> None:
    made = phone.shelf.create("Character A")
    items = [phone.publish(size=(300, 300)) for _ in range(6)] + [phone.publish()]
    ack = phone.env.answer(
        phone.ask("add", character=made.character_id, revision=1, pictures=items)
    )
    validate_def(ack, "acknowledgement")
    lines = _summary(ack)["lines"]
    assert any("more pictures have a warning" in line for line in lines)
    assert any("not checked" in line for line in lines) and lines[-1] == "Nothing runs."


def test_a_bad_word_a_hidden_character_and_an_unknown_item_are_refused(phone: Any) -> None:
    with pytest.raises(ActionRefused) as error:
        compile_now(phone, act="create", **{**DETAILS, "trigger": "two words"})
    assert error.value.detail == "setting_invalid" and "trigger" in error.value.result["why"]

    made = phone.shelf.create("Character A")
    unknown = {"library_id": "f" * 32, "sha256": "a" * 64}
    ask = {"character": made.character_id, "revision": 1}
    with pytest.raises(ActionRefused) as error:
        compile_now(phone, act="add", **ask, pictures=[unknown])
    assert error.value.detail == "choice_unavailable"
    phone.state.content_visibility_mode = "sfw"
    with pytest.raises(ActionRefused) as error:
        compile_now(phone, act="details", **ask, **DETAILS)
    assert error.value.detail == "choice_unavailable"


@pytest.mark.parametrize(
    "params",
    [
        {"act": "create", **DETAILS, "path": "C:/picture.png"},
        {"act": "add", "character": "char-a", "revision": 1, "pictures": [{"path": "C:/p.png"}]},
        {"act": "add", "character": "char-a", "revision": 1, "pictures": []},
        {"act": "remove", "character": "char-a", "revision": 1},
        {"act": "create", "name": "Character A"},
    ],
)
def test_the_contract_takes_no_path_and_nothing_half(phone: Any, params: dict) -> None:
    with pytest.raises(SchemaViolation):
        phone.env.control(NAME, {}, **params)
