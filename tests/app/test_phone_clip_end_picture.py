"""PHONE-END-PICTURE on the PC: a clip that ends on a chosen picture. Which gateways are offered the engines, the job of
Make a clip and of Continue, and every refusal's words. That the job equals the desktop's is
``tests/gui_v2/test_phone_clip_parity.py``. Fakes only: no ComfyUI, GPU or video decoder."""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import clip_end, clips
from src.app.phone_control.clip_sets import published_sets
from src.app.phone_control.engine_info import engine_info_body
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.recipe_forms import clip_form
from src.app.phone_control.sections import SectionPublisher
from src.app.phone_control.sections_engines import engine_catalog, engines_section
from tests.app.test_phone_control_clip_batch import BatchEnv
from tests.app.test_phone_control_clips import LTX_ID, RUN, TICK
from tests.app.test_v1_6_phone_continue import _setup
from tests.helpers.make_video_313 import make_image
from tests.helpers.review_gateway_fakes import validate_def

WAN_END = "wan22_i2v_a14b_flf_v1"
LTX_END = "ltx25_distilled_flf_v1"
ENDING = {WAN_END, LTX_END}


@pytest.fixture(autouse=True)
def _no_rife(monkeypatch):
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)


@pytest.fixture
def env(tmp_path):
    environment = BatchEnv(tmp_path)
    yield environment
    environment.close()


def end_of(item: dict[str, str]) -> dict[str, str]:
    return {"end_library_id": item["library_id"], "end_sha256": item["sha256"]}


def hint(outcome: Any) -> str:
    assert outcome.outcome == "refused", outcome.receipt
    return outcome.receipt["settings"]["hint"]


# -- What is offered, and to whom ------------------------------------------------------------------------------------


def _ids(**options: Any) -> dict[str, list[str]]:
    body = dict(engines_section(**options).body)
    validate_def(body, "section_body_engines")
    return {entry["id"]: entry["supports"] for entry in body["engines"]}


def test_the_engines_are_published_with_their_mark_only_when_asked() -> None:
    everything = {"helpers": True, "batch": True, "item_motion": True, "ltx_lora": True}
    plain, asked = _ids(**everything), _ids(**everything, end_picture=True)

    assert not ENDING & set(plain)
    assert {name for name, supports in asked.items() if "end_picture" in supports} == ENDING
    assert list(asked)[: len(plain)] == list(plain), "the one-picture engines keep their places"


@pytest.mark.parametrize("asks", [False, True])
def test_only_a_gateway_with_the_feature_is_sent_the_engines(asks) -> None:
    sent: list[dict[str, Any]] = []
    features = {"catalog_sections", "clip_helpers", "clip_batch", "clip_motion", "clip_ltx_lora"}
    client = SimpleNamespace(
        features=frozenset(features | ({"clip_end_picture"} if asks else set())),
        send_catalog_section=lambda _name, payload: sent.append(payload) or True,
    )

    SectionPublisher(clips.HANDLER.section_sources(ControlContext())).step(client, 0.0)

    [payload] = sent
    assert bool(ENDING & {entry["id"] for entry in payload["body"]["engines"]}) is asks


def test_no_list_for_one_picture_names_an_end_picture_engine() -> None:
    catalog = engine_catalog()

    assert {item.workflow_id for item in catalog.ending} == ENDING
    assert not ENDING & {item.workflow_id for item in catalog.engines}
    offline_and_recipes = str([published_sets(), clip_form("make_video"), clip_form("rerun_clip")])
    assert not [name for name in ENDING if name in offline_and_recipes]


def test_the_engine_information_knows_them_and_puts_them_last() -> None:
    found = engine_info_body(engine_catalog(), None, [], {})["engines"]

    assert {entry["id"] for entry in found[-2:]} == ENDING


# -- Make a clip -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("workflow_id", sorted(ENDING))
def test_a_clip_ends_on_the_chosen_picture(env, workflow_id) -> None:
    end = env.picture("end.png")

    summary, answer = env.queue(
        "make_video", settings={"workflow_id": workflow_id, "seed": 4, **end_of(end), **TICK}
    )

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((job,),) = env.submitted
    assert job.config["video_workflow"]["workflow_id"] == workflow_id
    assert end["sha256"][:20] in str(
        job.to_dict()
    )  # the frozen end picture is named after its digest
    [change] = [item for item in summary["changes"] if item["key"] == "end_picture"]
    assert (change["from"], change["to"]) == ("none", "the picture you chose")


def _refusal(env: BatchEnv, **settings: Any) -> str:
    _record, outcome = env.ask("make_video", settings={"workflow_id": WAN_END, **settings})
    assert env.submitted == []
    return hint(outcome)


def test_an_end_picture_is_needed(env) -> None:
    assert _refusal(env) == clip_end.NEEDED
    assert _refusal(env, end_library_id="b" * 32) == clip_end.NEEDED


def test_an_end_picture_that_is_gone_is_refused(env) -> None:
    unknown = env.picture("never.png", publish=False)
    deleted = env.picture("deleted.png")
    (env.root / RUN / "deleted.png").unlink()

    assert _refusal(env, **end_of(unknown)) == clip_end.GONE
    assert _refusal(env, **end_of(deleted)) == clip_end.GONE


def test_an_end_picture_that_changed_is_refused(env) -> None:
    end = env.picture("end.png")
    make_image(env.root / RUN / "end.png", size=(832, 1216), color=(1, 2, 3))

    assert _refusal(env, **end_of(end)) == clip_end.CHANGED


@pytest.mark.parametrize(
    ("name", "why"), [("clip.mp4", clip_end.NOT_A_PICTURE), ("torn.png", clip_end.UNREADABLE)]
)
def test_a_file_that_is_no_picture_is_refused(env, name, why) -> None:
    path = env.root / RUN / name
    path.write_bytes(b"not a picture")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    env.ledger.mark_published(
        "c" * 32, "1", f"{RUN}/{name}", digest, "image", "published", "2026-11-28T12:00:00Z"
    )

    assert _refusal(env, end_library_id="c" * 32, end_sha256=digest) == why


def test_another_engine_does_not_take_an_end_picture(env) -> None:
    end = env.picture("end.png")

    assert _refusal(env, **{**end_of(end), "workflow_id": LTX_ID, **TICK}) == clip_end.NO_END


def test_an_end_picture_that_changes_before_the_confirm_queues_nothing(env) -> None:
    end = env.picture("end.png")
    settings = {"workflow_id": WAN_END, **end_of(end)}
    record, prepared = env.ask("make_video", settings=settings)
    assert prepared.outcome == "applied", prepared.receipt
    make_image(env.root / RUN / "end.png", size=(832, 1216), color=(1, 2, 3))

    answer = env.confirm("make_video", record, prepared)

    assert answer.outcome == "refused" and env.submitted == []


@pytest.mark.parametrize("workflow_id", [None, WAN_END])
def test_many_clips_at_once_cannot_end_on_a_picture(env, workflow_id) -> None:
    items = env.pictures(2)
    settings = end_of(items[0]) | ({"workflow_id": workflow_id} if workflow_id else {})

    _record, answer = env.prepare(items, settings=settings, settings_version=1)

    assert hint(answer) == clip_end.ONE_CLIP and env.submitted == []


# -- Continue a clip -------------------------------------------------------------------------------------------------


@pytest.fixture
def clip(env, monkeypatch):
    """A finished clip with its frames, under the environment's own output folder."""

    found = _setup(env.root)
    monkeypatch.setattr(clips, "phone_storyboard_service", lambda *_args: found.service)
    return found.clip


def test_continue_can_end_on_a_picture(env, clip) -> None:
    end = env.picture("end.png")

    summary, answer = env.queue(
        "continue_clip", path=clip, settings={"workflow_id": WAN_END, **end_of(end)}
    )

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((job,),) = env.submitted
    form = job.config["video_workflow"]
    assert form["workflow_id"] == WAN_END and end["sha256"][:20] in str(job.to_dict())
    assert "outside any Storyboard" in summary["lines"][0]
    assert not list(Path(env.root).glob("trees/*.json")), "no Storyboard is made"


@pytest.mark.parametrize(
    ("settings", "why"),
    [
        ({"workflow_id": LTX_ID}, clip_end.NO_END),
        ({"end_sha256": "d" * 64}, clip_end.GONE),
        ({"helper_1": "none"}, clips.NOT_WITH_END),
    ],
)
def test_continue_says_why_it_cannot_end_there(env, clip, settings, why) -> None:
    asked = {"workflow_id": WAN_END, **end_of(env.picture("end.png")), **settings}

    _record, outcome = env.ask("continue_clip", path=clip, settings=asked)

    assert hint(outcome) == why and env.submitted == []


def test_continue_for_many_clips_cannot_end_on_a_picture(env, clip) -> None:
    batch = {"id": str(uuid.uuid4()), "index": 0, "count": 2}
    settings = {"workflow_id": WAN_END, **end_of(env.picture("end.png"))}

    _record, outcome = env.ask("continue_clip", path=clip, settings=settings, batch=batch)

    assert hint(outcome) == clip_end.ONE_CLIP and env.submitted == []
