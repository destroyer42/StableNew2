"""CTW-3 on the phone: the ``character_angles`` section and control, against the PC's own service."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.app.phone_control import character_angles
from src.app.phone_control.character_angles import angles_section
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import section_sources
from src.app.review_gateway_protocol import encode_json
from src.characters.angle_pictures import AnglePictures
from src.generation_profiles.characters import CharacterShelf
from tests.app.test_phone_control_flow import ControlEnv, _summary
from tests.characters.test_training_pictures import READY
from tests.helpers.review_gateway_fakes import validate_def

NAME = character_angles.CONTROL
BODY = "section_body_character_angles"


@pytest.fixture(autouse=True)
def app_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(
        "src.image_backends.comfy_klein_graphs.require_klein_comfy_files", lambda _: None
    )


@pytest.fixture
def phone(tmp_path: Path) -> Any:
    """A paired phone on a real job queue, and one character that is ready."""

    source = tmp_path / "reference.png"
    Image.new("RGB", (768, 1024), (80, 60, 40)).save(source)
    shelf = CharacterShelf()
    made = shelf.create("Character A", pictures=[source], **READY)
    env = ControlEnv(tmp_path / "env", controls={NAME: character_angles.HANDLER})
    env.pair()
    app = SimpleNamespace(
        job_service=env.jobs, app_state=SimpleNamespace(content_visibility_mode="nsfw")
    )
    env.actions._context = ControlContext(app=app, repository=env.repository)
    angles = AnglePictures(shelf, entries=env.repository.get_job_entries)

    def view() -> dict[str, Any]:
        return angles.view(angles.newest(made.character_id), made)

    def ask(**more: Any) -> dict:
        shown = view()
        button = {
            key: value
            for key, value in (shown["actions"] or [{}])[0].items()
            if key not in ("label", "text")
        }
        params = {"character": made.character_id, "run": shown["run"], **button, **more}
        return env.control(NAME, {}, **params)

    yield SimpleNamespace(
        env=env, app=app, angles=angles, shelf=shelf, cid=made.character_id, view=view, ask=ask
    )
    env.close()


def test_the_shown_button_queues_the_set_once(phone: Any) -> None:
    first, second = phone.ask(), phone.ask()
    summaries = [_summary(phone.env.answer(one)) for one in (first, second)]
    assert phone.env.submitted == [] and phone.angles.newest(phone.cid) is None

    ack = phone.env.answer(phone.env.confirm_control(first, summaries[0]["revision"]))
    again = phone.env.answer(phone.env.confirm_control(second, summaries[1]["revision"]))

    validate_def(ack, "acknowledgement")
    assert ack["outcome"] == "applied", ack
    run = phone.angles.newest(phone.cid)
    assert ack["receipt"]["result"][NAME] == {"character": phone.cid, "run": run.run_id}
    assert again["outcome"] == "refused" and again["receipt"]["result"][NAME]["why"]
    [(records, _policy)] = phone.env.submitted
    assert len(records) == 14
    assert [row["job"] for row in run.rows.values()] == [record.job_id for record in records]


def test_a_button_that_is_no_longer_offered_is_refused_in_the_pcs_words(phone: Any) -> None:
    ack = phone.env.answer(phone.ask(rows=["front-1"]))

    validate_def(ack, "acknowledgement")
    assert ack["outcome"] == "refused" and ack["receipt"]["detail"] == "settings_stale"
    assert ack["receipt"]["result"][NAME]["why"]
    assert phone.env.submitted == []


def test_sfw_mode_neither_shows_nor_queues_an_adult_character(phone: Any) -> None:
    section, _due = angles_section(phone.angles, mode="sfw")
    validate_def(section.body, BODY)
    assert section.body == {"characters": [], "left_out": []}

    phone.app.app_state.content_visibility_mode = "sfw"
    assert phone.env.answer(phone.ask())["receipt"]["detail"] == "choice_unavailable"


def test_the_section_holds_what_the_pc_draws(phone: Any) -> None:
    phone.shelf.create("Character B")  # its set-up is not finished
    section, due = angles_section(phone.angles)

    validate_def(section.body, BODY)
    assert section.body["characters"] == [{"id": phone.cid, **phone.view()}] and due == []
    assert ".png" not in encode_json(section.body).decode()

    small, _due = angles_section(phone.angles, limit=100)
    validate_def(small.body, BODY)
    assert (small.body["characters"], small.body["left_out"]) == ([], [phone.cid])


def test_only_a_gateway_that_lists_the_feature_gets_the_section() -> None:
    sources = section_sources(ControlContext(), lambda: [], handlers=(character_angles.HANDLER,))
    assert [source.feature for source in sources].count(character_angles.FEATURE) == 1
