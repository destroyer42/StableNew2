"""LEARN-PHONE-OPEN on the PC: the open experiments of the "Finish or close" card, rated and closed from the phone.

Hermetic, on the Learned rig (``test_phone_control_learned.LoopEnv``): the phone request goes through the real RG-140
steps against a fake gateway that checks every payload against the schema; experiments are saved sessions in a temp
Experiment Library with real pictures, and a sitting is answered through the real RG-170 ``apply_answers``, which writes
Learning's own ratings through ``LearningController.record_rating``. No backend, GPU or display.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from src.app.phone_control import learned, learning, learning_open
from src.app.phone_control.plan import SectionSource
from src.app.phone_control.sections import SectionPublisher, envelope
from src.learning import experiment_outcome as eo
from src.learning import learning_rating
from src.learning import phone_open as work
from src.learning.learning_digest import KIND_FINISH_OR_CLOSE, load_digest, proposal_id_for
from src.video.video_eval_rating_task import apply_answers, load_rating_specs
from tests.app.test_phone_control_learned import LoopEnv, _Client, why
from tests.app.test_phone_control_learning import answers, refused
from tests.app.test_phone_control_learning_loop5a import desktop_experiment
from tests.helpers.review_gateway_fakes import validate_def

CARD = proposal_id_for(KIND_FINISH_OR_CLOSE)


class OpenEnv(LoopEnv):
    def open_section(self) -> dict[str, Any]:
        """The section a ``learning_open`` gateway is sent, checked against the wire contract."""

        [found] = learned.LearnedSectionSource(self.context, learned.HANDLER, open_work=True)()
        payload = envelope(found, datetime(2026, 12, 5, tzinfo=UTC))
        validate_def(payload, "catalog_section")
        validate_def(payload["body"], "section_body_learned")
        return payload["body"]

    def block(self) -> dict[str, Any]:
        [card] = [c for c in self.open_section()["cards"] if c["kind"] == "finish_or_close"]
        return card["open"]

    def card(self) -> dict[str, Any]:
        [card] = [c for c in self.open_section()["cards"] if c["kind"] == "finish_or_close"]
        return card

    def item(self, experiment_id: str) -> dict[str, Any]:
        return next(row for row in self.block()["items"] if row["id"] == experiment_id)

    def open_act(self, step: str, act: str, **params: Any) -> tuple[dict, dict]:
        return self.ask(CARD, step, act=act, **params)

    def rate_rows(self, data: dict[str, Any], score: int | None = None) -> None:
        """Saved Learning ratings for every picture of ``data`` (as the desktop's Save Rating writes them)."""

        experiment = data["current_experiment"]["experiment_id"]
        rows = [
            {
                "metadata": {
                    "record_kind": "learning_experiment_rating",
                    "experiment_id": experiment,
                    "job_id": variant["job_id"],
                    "image_path": ref,
                    "user_rating": score or 3 + number % 2,
                    "user_rating_raw": score or 3 + number % 2,
                }
            }
            for variant in data["plan"]
            for number, ref in enumerate(variant["image_refs"])
        ]
        self.append(rows)

    def closure(self, experiment_id: str) -> dict[str, Any] | None:
        return eo.closure_of(self.store.load_session(experiment_id))

    def specs(self) -> list[Any]:
        return [s for _p, s, _e in load_rating_specs(learning.rating_folder(self.context)) if s]


@pytest.fixture
def env(tmp_path, monkeypatch):
    environment = OpenEnv(tmp_path, monkeypatch)
    environment.pair()
    yield environment
    environment.close()


def finished(env, tmp_path: Path, name: str = "done-1") -> dict[str, Any]:
    """An ordinary experiment with every picture rated: finished, left open."""

    data = desktop_experiment(env, tmp_path, name, per=2, days=30)
    env.rate_rows(data)
    return data


def several(env, tmp_path: Path) -> dict[str, dict[str, Any]]:
    return {
        "wait-1": desktop_experiment(env, tmp_path, "wait-1", per=3, days=30),
        "wait-2": desktop_experiment(env, tmp_path, "wait-2", per=2, days=30),
        "probe-1": desktop_experiment(
            env, tmp_path, "probe-1", study="compatibility_probe", per=2, days=30
        ),
        "done-1": finished(env, tmp_path),
        "done-2": finished(env, tmp_path, "done-2"),
    }


# -- what the phone is shown --------------------------------------------------------------------------------------


def test_a_gateway_without_learning_open_gets_the_card_as_it_was(env, tmp_path):
    several(env, tmp_path)

    card = next(c for c in env.section()["cards"] if c["kind"] == "finish_or_close")

    assert "open" not in card and "closed" not in env.section()
    assert card["will"].startswith("Nothing changes from here")
    assert card["acts"] == ["not_now"]  # LEARNED-4: no Never here


def test_the_card_lists_each_open_experiment_with_what_the_phone_can_do(env, tmp_path):
    several(env, tmp_path)

    body = env.open_section()
    [card] = [c for c in body["cards"] if c["kind"] == "finish_or_close"]

    assert "send an experiment that awaits ratings to To rate" in card["will"]
    assert "Nothing changes from here" not in card["will"]
    opened = card["open"]
    assert (opened["awaiting"], opened["finished"], opened["offer"], opened["more"]) == (3, 2, 2, 0)
    states = {row["id"]: (row["state"], row["rate"]) for row in opened["items"]}
    assert states == {
        "wait-1": ("awaiting", "offer"),
        "wait-2": ("awaiting", "offer"),
        "probe-1": (
            "awaiting",
            "none",
        ),  # its own review: sent from its Learning tests row, not the card
        "done-1": ("finished", "none"),
        "done-2": ("finished", "none"),
    }
    assert [row["id"] for row in opened["items"]][:3] == ["probe-1", "wait-1", "wait-2"]
    first = env.item("wait-1")
    assert first["label"] == "Awaiting ratings (3 more needed)" and first["unrated"] == 9
    assert "\\" not in json.dumps(body) and "C:" not in json.dumps(body)
    assert body["closed"] == []


def test_the_card_is_not_listed_once_the_owner_put_it_aside(env, tmp_path):
    several(env, tmp_path)
    card = next(c for c in env.open_section()["cards"] if c["kind"] == "finish_or_close")

    _record, ack = env.act(card, "not_now", step="queue")

    assert ack["outcome"] == "applied"
    assert not [c for c in env.open_section()["cards"] if c["kind"] == "finish_or_close"]


def test_the_open_source_stands_in_for_the_plain_one_on_a_gateway_that_lists_the_feature(env):
    sources = learned.HANDLER.section_sources(env.context)
    plain, opened = (s for s in sources if isinstance(s, SectionSource))
    both = _Client("catalog_sections", "learning_loop", "learning_open")
    only = _Client("catalog_sections", "learning_loop")

    SectionPublisher(sources).step(both, 0.0)
    SectionPublisher(sources).step(only, 0.0)

    assert (plain.without, opened.feature) == ("learning_open", "learning_open")
    assert both.sent == ["learned"] and only.sent == ["learned"]


# -- rate on the phone ---------------------------------------------------------------------------------------------


def test_rate_registers_an_ordinary_blind_sitting_over_the_unrated_pictures(env, tmp_path):
    several(env, tmp_path)
    row = env.item("wait-1")

    _record, ack = env.open_act("queue", "rate", experiment="wait-1", revision=row["revision"])

    assert ack["outcome"] == "applied", ack
    assert ack["receipt"]["result"]["learned"]["act"] == "rate"
    assert "To rate" in ack["receipt"]["result"]["learned"]["message"]
    [spec] = env.specs()
    task_id = learning.task_id_for("wait-1")
    assert spec.task_id == task_id and spec.kind == "scores"
    assert spec.data["result"]["adapter"] == learning_rating.ADAPTER
    assert len(spec.items) == 9
    # Blind: nothing the phone is sent says which value made a picture.
    assert "Steps" not in json.dumps(spec.data["items"])
    again = env.item("wait-1")
    assert (again["rate"], again["task"]) == ("sent", task_id)
    # The Learning section's own Rate button follows the same sitting.
    assert env.open_section()["cards"][0]["open"]["offer"] == 1


def test_the_sitting_is_small_for_a_big_experiment_and_spread_over_every_value(env, tmp_path):
    data = desktop_experiment(env, tmp_path, "big-1", per=9, days=30)
    row = env.item("big-1")

    env.open_act("queue", "rate", experiment="big-1", revision=row["revision"])

    [spec] = env.specs()
    assert len(spec.items) == 16
    key = json.loads(
        (
            learning.rating_folder(env.context) / "learning_rating" / f"{spec.task_id}.key.json"
        ).read_text(encoding="utf-8")
    )["key"]
    arms = sorted(arm["c1"] for arm in key.values())
    assert {name: arms.count(name) for name in set(arms)} == {
        "Steps 5": 6,
        "Steps 6": 5,
        "Steps 7": 5,
    }
    assert data["plan"]


def test_a_submitted_sitting_is_written_as_learning_ratings_through_record_rating(
    env, tmp_path, monkeypatch
):
    """Executor-level proof: the phone's scores reach the Learning records only through ``record_rating``."""

    from src.gui.controllers import learning_controller

    seen: list[tuple[str, int]] = []
    original = learning_controller.LearningController.record_rating

    def spy(self, image_path, rating, *args, **kwargs):
        seen.append((str(image_path), int(rating)))
        return original(self, image_path, rating, *args, **kwargs)

    monkeypatch.setattr(learning_controller.LearningController, "record_rating", spy)
    data = desktop_experiment(env, tmp_path, "wait-1", per=3, days=30)
    env.open_act("queue", "rate", experiment="wait-1", revision=env.item("wait-1")["revision"])
    [spec] = env.specs()

    apply_answers(spec, answers(spec, lambda n: str(1 + n % 5)))

    assert len(seen) == 9
    refs = {ref for variant in data["plan"] for ref in variant["image_refs"]}
    assert {path for path, _score in seen} == refs
    rows = [json.loads(line) for line in env.records.read_text("utf-8").splitlines()]
    mine = [r for r in rows if r["metadata"].get("experiment_id") == "wait-1"]
    assert len(mine) == 9
    assert {r["metadata"]["record_kind"] for r in mine} == {"learning_experiment_rating"}
    # The experiment is no longer "awaiting": its sitting is done and the card re-derives from the ratings.
    row = env.item("wait-1")
    assert row["unrated"] == 0 and row["state"] == "finished" and row["rate"] == "none"


def test_rating_again_while_the_sitting_is_open_makes_no_second_sitting(env, tmp_path):
    several(env, tmp_path)
    revision = env.item("wait-2")["revision"]
    env.open_act("queue", "rate", experiment="wait-2", revision=revision)

    _record, ack = env.open_act("queue", "rate", experiment="wait-2", revision=revision)

    assert ack["outcome"] == "applied"
    assert "already in To rate" in ack["receipt"]["result"]["learned"]["message"]
    assert len(env.specs()) == 1


def test_a_rated_sitting_is_followed_by_a_new_round_over_what_it_left(env, tmp_path):
    desktop_experiment(env, tmp_path, "big-1", per=9, days=30)
    env.open_act("queue", "rate", experiment="big-1", revision=env.item("big-1")["revision"])
    [first] = env.specs()
    apply_answers(first, answers(first, lambda n: "4"))
    item = work.item_of(env.store, env.records, "big-1")
    assert item is not None and item.unrated == 11

    found = learning_open.parts(env.context)
    task_id, made = learning_open.register(found, item)

    assert made and task_id == learning.task_id_for("big-1", 1) != first.task_id
    second = next(s for s in env.specs() if s.task_id == task_id)
    assert len(second.items) == 11
    assert learning.latest_task(learning.rating_folder(env.context), "big-1")[0] == task_id


def test_rate_is_refused_for_what_changed_what_is_not_awaiting_and_what_has_its_own_review(
    env, tmp_path
):
    several(env, tmp_path)
    stale = env.item("wait-1")["revision"]
    env.rate_rows(
        {**env.store.load_session("wait-1")}, score=4
    )  # rated at the desk since it was shown

    _r, ack = env.open_act("queue", "rate", experiment="wait-1", revision=stale)
    assert refused(ack) == "choice_unavailable"
    assert "changed since it was shown" in why(ack)

    _r, ack = env.open_act(
        "queue", "rate", experiment="done-1", revision=env.item("done-1")["revision"]
    )
    assert refused(ack) == "operation_unsupported"

    _r, ack = env.open_act(
        "queue", "rate", experiment="probe-1", revision=env.item("probe-1")["revision"]
    )
    assert refused(ack) == "operation_unsupported" and "own review" in why(ack)

    _r, ack = env.open_act("queue", "rate", experiment="nope-1", revision="0" * 24)
    assert refused(ack) == "choice_unavailable"
    assert env.specs() == []


def test_a_wrong_card_is_refused(env, tmp_path):
    several(env, tmp_path)

    _record, ack = env.ask(
        "prp-" + "0" * 16, "queue", act="rate", experiment="wait-1", revision="0" * 24
    )

    assert refused(ack) == "operation_unsupported"


def test_send_all_is_a_summary_then_a_confirm_and_registers_one_sitting_each(env, tmp_path):
    several(env, tmp_path)
    opened = env.block()

    prepared, ack = env.open_act("prepare", "rate_all", revision=opened["rate_revision"])

    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Send 2 to To rate"
    assert env.specs() == []
    text = "\n".join(summary["lines"])
    assert "wait-1" in text and "wait-2" in text and "probe-1" not in text
    done = env.confirmed(prepared, ack)
    assert done["receipt"]["result"]["learned"]["act"] == "rate_all"
    assert "Sent 2 experiment(s)" in done["receipt"]["result"]["learned"]["message"]
    assert {s.task_id for s in env.specs()} == {
        learning.task_id_for("wait-1"),
        learning.task_id_for("wait-2"),
    }
    assert env.block()["offer"] == 0


def test_send_all_for_a_list_that_changed_is_refused(env, tmp_path):
    several(env, tmp_path)
    old = env.block()["rate_revision"]
    env.open_act("queue", "rate", experiment="wait-1", revision=env.item("wait-1")["revision"])

    _record, ack = env.open_act("prepare", "rate_all", revision=old)

    assert refused(ack) == "choice_unavailable" and "changed" in why(ack)


# -- close on the phone --------------------------------------------------------------------------------------------


def test_close_a_finished_experiment_is_a_summary_then_a_confirm_and_writes_only_the_closure(
    env, tmp_path
):
    data = finished(env, tmp_path)
    before = env.store.load_session("done-1")
    row = env.item("done-1")

    prepared, ack = env.open_act("prepare", "close", experiment="done-1", revision=row["revision"])

    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Close this experiment"
    assert "Closes done-1 as it stands" in "\n".join(summary["lines"])
    assert env.closure("done-1") is None
    done = env.confirmed(prepared, ack)

    assert done["receipt"]["result"]["learned"]["act"] == "close"
    block = env.closure("done-1")
    assert block is not None and block["note"] == work.CLOSE_NOTE
    after = env.store.load_session("done-1")
    assert {k: v for k, v in after.items() if k != "closure"} == before
    assert data["plan"]
    body = env.open_section()
    # It was the only open experiment: the card is gone, and the close stays listed so it can be undone.
    assert not [c for c in body["cards"] if c["kind"] == "finish_or_close"]
    [entry] = body["closed"]
    assert entry["id"] == "done-1" and entry["date"] == block["closed_at"][:10]


def test_closing_one_that_awaits_ratings_says_it_closes_unrated(env, tmp_path):
    several(env, tmp_path)
    row = env.item("wait-1")

    prepared, ack = env.open_act("prepare", "close", experiment="wait-1", revision=row["revision"])

    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Close without rating"
    text = "\n".join(summary["lines"])
    assert "still awaits ratings: 9 picture(s) have no rating" in text and "unrated" in text
    env.confirmed(prepared, ack)
    block = env.closure("wait-1")
    assert block["note"] == work.CLOSE_NOTE_UNRATED
    assert block["outcome_code"] == eo.OUTCOME_INSUFFICIENT_EVIDENCE


def test_a_close_is_never_a_queue_step(env, tmp_path):
    finished(env, tmp_path)

    _r, ack = env.open_act(
        "queue", "close", experiment="done-1", revision=env.item("done-1")["revision"]
    )

    assert refused(ack) == "operation_unsupported" and "confirmed" in why(ack)
    assert env.closure("done-1") is None
    _r, ack = env.open_act("queue", "close_all", revision=env.block()["close_revision"])
    assert refused(ack) == "operation_unsupported"


def test_close_all_closes_only_the_finished_ones_behind_one_confirm(env, tmp_path):
    several(env, tmp_path)
    opened = env.block()

    prepared, ack = env.open_act("prepare", "close_all", revision=opened["close_revision"])

    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Close 2 finished"
    text = "\n".join(summary["lines"])
    assert "done-1" in text and "done-2" in text and "wait-1" not in text
    assert "still await ratings are not closed" in text
    done = env.confirmed(prepared, ack)

    assert "Closed 2 finished experiment(s)." in done["receipt"]["result"]["learned"]["message"]
    assert env.closure("done-1") and env.closure("done-2")
    assert not any(env.closure(name) for name in ("wait-1", "wait-2", "probe-1"))
    assert [row["id"] for row in env.block()["items"]] == ["probe-1", "wait-1", "wait-2"]
    assert {e["id"] for e in env.open_section()["closed"]} == {"done-1", "done-2"}


def test_close_all_for_a_list_that_changed_after_the_summary_shows_the_new_summary(env, tmp_path):
    several(env, tmp_path)
    opened = env.block()
    prepared, ack = env.open_act("prepare", "close_all", revision=opened["close_revision"])
    # One of them is closed at the desk before the owner confirms.
    data = env.store.load_session("done-2")
    assert env.store.set_closure("done-2", eo.build_closure(data, {}))

    summary = ack["receipt"]["action_summary"]
    answer = env.answer(env.confirm_control(prepared, summary["revision"]))

    assert answer["outcome"] != "applied", answer
    assert env.closure("done-1") is None


def test_a_stale_close_is_refused_and_writes_nothing(env, tmp_path):
    data = finished(env, tmp_path)
    stale = env.item("done-1")["revision"]
    env.append(
        [
            {
                "metadata": {
                    "record_kind": "learning_experiment_rating",
                    "experiment_id": "done-1",
                    "job_id": data["plan"][0]["job_id"],
                    "image_path": data["plan"][0]["image_refs"][0],
                    "user_rating": 1,
                    "user_rating_raw": 1,
                }
            }
        ]
    )

    _r, ack = env.open_act("prepare", "close", experiment="done-1", revision=stale)

    assert refused(ack) == "choice_unavailable" and "changed" in why(ack)
    assert env.closure("done-1") is None


def test_closing_what_the_card_does_not_offer_is_refused(env, tmp_path):
    desktop_experiment(env, tmp_path, "cmp-1", study="model_comparison", per=2, days=30)

    _r, ack = env.open_act("prepare", "close", experiment="cmp-1", revision="0" * 24)

    assert refused(ack) == "choice_unavailable"
    assert env.closure("cmp-1") is None


# -- undo ----------------------------------------------------------------------------------------------------------


def test_reopen_takes_back_a_close_made_from_the_phone_in_one_tap(env, tmp_path):
    finished(env, tmp_path)
    prepared, ack = env.open_act(
        "prepare", "close", experiment="done-1", revision=env.item("done-1")["revision"]
    )
    env.confirmed(prepared, ack)
    assert env.closure("done-1")

    _r, undone = env.open_act("queue", "reopen", experiment="done-1")

    assert undone["outcome"] == "applied"
    assert undone["receipt"]["result"]["learned"]["act"] == "reopen"
    assert env.closure("done-1") is None
    assert env.open_section()["closed"] == []
    assert env.item("done-1")["state"] == "finished"


def test_reopen_leaves_a_close_made_at_the_desk_alone(env, tmp_path):
    data = finished(env, tmp_path)
    assert env.store.set_closure("done-1", eo.build_closure(data, {}, note="by hand"))

    _r, ack = env.open_act("queue", "reopen", experiment="done-1")

    assert refused(ack) == "choice_unavailable" and "not closed from the phone" in why(ack)
    assert env.closure("done-1")
    assert env.open_section()["closed"] == []


def test_closing_again_after_a_restart_is_answered_already_closed(env, tmp_path):
    finished(env, tmp_path)
    revision = env.item("done-1")["revision"]
    prepared, ack = env.open_act("prepare", "close", experiment="done-1", revision=revision)
    env.confirmed(prepared, ack)

    _r, again = env.open_act("prepare", "close", experiment="done-1", revision=revision)

    assert again["outcome"] == "applied"
    assert "already closed" in " ".join(again["receipt"]["action_summary"]["lines"])


# -- the rest of Learning is unchanged ----------------------------------------------------------------------------


def test_the_learning_sections_rate_button_follows_the_newest_sitting(env, tmp_path):
    from tests.app.test_phone_control_learning import section

    desktop_experiment(env, tmp_path, "wait-1", per=3, days=30)
    assert section(env)["experiments"][0]["rate"] == ""
    env.open_act("queue", "rate", experiment="wait-1", revision=env.item("wait-1")["revision"])

    assert section(env)["experiments"][0]["rate"] == learning.task_id_for("wait-1")


# -- experiments whose picture files are gone ----------------------------------------------------------------------


def lose(data: dict[str, Any], keep: int = 0) -> None:
    """Delete the experiment's picture files from the test's own folder, leaving ``keep`` of them."""

    refs = [ref for variant in data["plan"] for ref in variant["image_refs"]]
    for ref in refs[keep:]:
        Path(ref).unlink()


def waiting(env, tmp_path: Path, name: str = "wait-1") -> dict[str, Any]:
    return desktop_experiment(env, tmp_path, name, per=2, days=30)


@pytest.mark.parametrize(
    ("keep", "rate", "words"),
    [(0, "none", "Its pictures are gone."), (2, "offer", "2 can be rated."), (6, "offer", "")],
)
def test_the_card_offers_rating_only_for_picture_files_that_exist(env, tmp_path, keep, rate, words):
    lose(waiting(env, tmp_path), keep)

    row = env.item("wait-1")

    assert row["rate"] == rate and env.block()["offer"] == int(rate == "offer")
    if words:
        assert row["label"].endswith(words)
    else:
        assert "gone" not in row["label"] and "can be rated" not in row["label"]


def test_one_whose_pictures_are_gone_refuses_to_send_and_still_closes(env, tmp_path):
    lose(waiting(env, tmp_path))
    revision = env.item("wait-1")["revision"]

    _record, ack = env.open_act("queue", "rate", experiment="wait-1", revision=revision)

    assert refused(ack) == "choice_unavailable" and "no picture left" in why(ack)
    assert env.specs() == []
    prepared, ack = env.open_act("prepare", "close", experiment="wait-1", revision=revision)
    env.confirmed(prepared, ack)
    assert env.closure("wait-1")["note"] == work.CLOSE_NOTE_UNRATED


def test_send_all_that_sends_nothing_is_refused_not_done(env, tmp_path):
    data = waiting(env, tmp_path)
    prepared, ack = env.open_act("prepare", "rate_all", revision=env.block()["rate_revision"])
    lose(data)

    done = env.confirmed(prepared, ack)

    assert refused(done) == "choice_unavailable"
    assert env.specs() == []


def test_a_gateway_without_learning_open_gets_the_card_as_it_was_when_pictures_are_gone(
    env, tmp_path
):
    lose(waiting(env, tmp_path))

    [found] = learned.LearnedSectionSource(env.context, learned.HANDLER)()

    payload = envelope(found, datetime(2026, 12, 5, tzinfo=UTC))
    validate_def(payload, "catalog_section")
    assert all("open" not in card for card in payload["body"]["cards"])


def test_the_pc_card_says_which_pictures_are_gone(env, tmp_path):
    lose(waiting(env, tmp_path))
    lose(waiting(env, tmp_path, "wait-2"), keep=1)
    waiting(env, tmp_path, "wait-3")

    parts = learning_open.parts(env.context)
    digest = load_digest(parts.records, lambda _ids: {}, experiments_root=Path(env.store.root))
    [card] = [p for p in digest.proposals if p.kind == KIND_FINISH_OR_CLOSE]
    reasons = card.reasons

    text = "\n".join(reasons)
    assert "Its pictures are gone." in text and "1 can be rated." in text
    assert [line for line in reasons if "wait-3" in line and "gone" in line] == []
