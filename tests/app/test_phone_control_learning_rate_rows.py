"""LEARN-PHONE-RATE on the PC: every "Ready to rate" row of the phone's Learning tests list can be acted on.

Hermetic, on the rig of ``test_phone_control_learning_open``: the phone request goes through the real RG-140 steps
against a fake gateway that checks every payload against the schema, and a sitting is answered through the real RG-170
``apply_answers``. No backend, GPU or display.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.app.phone_control import learning, learning_open
from src.learning import experiment_outcome as eo
from src.learning.experiment_execution import thaw_snapshot
from src.learning.learning_digest import KIND_FINISH_OR_CLOSE, proposal_id_for
from src.video.video_eval_rating_task import apply_answers, load_rating_specs
from tests.app.test_phone_control_learning import answers, refused, section
from tests.app.test_phone_control_learning_loop5a import desktop_experiment, stamp
from tests.app.test_phone_control_learning_open import OpenEnv
from tests.helpers.review_gateway_fakes import validate_def
from tests.learning_v2.test_model_comparison_140 import KLEIN, SDXL, baseline, controller_for
from tests.learning_v2.test_model_comparison_140 import experiment as comparison_experiment

FINISH = proposal_id_for(KIND_FINISH_OR_CLOSE)


@pytest.fixture
def env(tmp_path, monkeypatch):
    environment = OpenEnv(tmp_path, monkeypatch)
    environment.pair()
    yield environment
    environment.close()


def rows_body(env, source: learning.LearningSectionSource | None = None) -> dict[str, Any]:
    """The section a ``learning_rate_rows`` gateway is sent, checked against the wire contract."""

    [found] = (source or learning.LearningSectionSource(env.context, rows=True))()
    validate_def(found.body, "section_body_learning")
    return dict(found.body)


def row(env, experiment_id: str) -> dict[str, Any]:
    return next(r for r in rows_body(env)["experiments"] if r["id"] == experiment_id)


def send(env, experiment_id: str, revision: str) -> dict[str, Any]:
    _record, ack = env.ask(FINISH, "queue", act="rate", experiment=experiment_id, revision=revision)
    return ack


def specs(env) -> dict[str, Any]:
    found = load_rating_specs(learning.rating_folder(env.context))
    return {spec.task_id: spec for _path, spec, _error in found}


def comparison(env, tmp_path: Path, experiment_id: str = "study", per: int = 2) -> list[str]:
    """A finished Model Comparison as the Learning tab saves it: frozen arms, executed configs, real pictures."""

    exp = comparison_experiment(tmp_path)
    exp.experiment_id = experiment_id
    controller = controller_for(exp, baseline())
    refs: list[str] = []
    for index, variant in enumerate(controller.learning_state.plan):
        controller._build_variant_njr(variant, exp)
        variant.image_refs = []
        for number in range(per):
            path = tmp_path / f"{experiment_id}-{index}-{number}.png"
            Image.new("RGB", (8, 8), (index * 90, number * 40, 20)).save(path)
            variant.image_refs.append(str(path))
        variant.status = "completed"
        variant.completed_images = variant.planned_images = per
        variant.job_id = f"job-{index}"
        refs.extend(variant.image_refs)
    env.store.save_session(
        display_name=experiment_id,
        payload=controller.export_resume_state(),
        experiment_id=experiment_id,
    )
    stamp(env, experiment_id, 30)
    assert thaw_snapshot(exp.execution_snapshot_json)["study_type"] == "model_comparison"
    return refs


def test_a_gateway_without_the_feature_is_sent_the_rows_as_before(env, tmp_path):
    desktop_experiment(env, tmp_path, "old-1", days=30)

    body = section(env)

    assert "finish" not in body
    [entry] = body["experiments"]
    assert entry["state"] == "review" and entry["rate"] == ""
    assert "send" not in entry and "pc" not in entry
    plain, rows, _probes = learning.HANDLER.section_sources(env.context)
    assert plain.without == learning.ROWS_FEATURE == rows.feature


def test_an_old_experiment_is_sent_from_its_row_and_then_rated(env, tmp_path):
    desktop_experiment(env, tmp_path, "old-1", days=30)  # past STALE_DAYS: no sitting of its own
    source = learning.LearningSectionSource(env.context, rows=True)

    body = rows_body(env, source)
    [entry] = body["experiments"]
    assert body["finish"] == FINISH
    assert entry["state"] == "review" and entry["rate"] == "" and len(entry["send"]) == 24
    assert not specs(env) and not source.sittings_changed()

    ack = send(env, "old-1", entry["send"])

    assert ack["outcome"] == "applied", ack
    assert source.sittings_changed()  # the section is rebuilt now, not at the next two-minute build
    entry = row(env, "old-1")
    assert entry["rate"] == learning.task_id_for("old-1") and "send" not in entry


def test_a_finished_round_offers_the_pictures_it_left_not_the_answered_sitting(env, tmp_path):
    desktop_experiment(env, tmp_path, "old-1", days=30)  # 21 pictures, 16 a round
    send(env, "old-1", row(env, "old-1")["send"])
    [first] = specs(env).values()

    apply_answers(first, answers(first, lambda n: str(1 + n % 5)))

    entry = row(env, "old-1")
    assert entry["rated"] == 16 and entry["rate"] == ""
    ack = send(env, "old-1", entry["send"])
    assert ack["outcome"] == "applied", ack
    entry = row(env, "old-1")
    assert entry["rate"] == learning.task_id_for("old-1", 1)
    assert len(specs(env)[entry["rate"]].items) == 5


def test_a_closed_experiment_is_never_ready_to_rate(env, tmp_path):
    desktop_experiment(env, tmp_path, "old-1", days=30)
    revision = row(env, "old-1")["send"]
    send(env, "old-1", revision)
    eo.close_experiment(env.store, "old-1", env.store.load_session("old-1"), {}, note="test")

    entry = row(env, "old-1")

    assert entry["state"] == "closed" and entry["rate"] == ""
    assert "send" not in entry and "pc" not in entry
    assert refused(send(env, "old-1", revision))


def test_a_compatibility_probe_says_it_is_rated_on_the_pc(env, tmp_path):
    desktop_experiment(env, tmp_path, "probe-1", study="compatibility_probe", days=30)

    entry = row(env, "probe-1")

    assert entry["state"] == "review" and entry["pc"] == learning.PC_ONLY_PROBE
    assert entry["rate"] == "" and "send" not in entry


def test_a_model_comparison_is_sent_rated_blind_and_saved_as_its_own_kind(env, tmp_path):
    refs = comparison(env, tmp_path)

    stamp(env, "study", 1)  # recent, and still never asked for unprompted
    entry = row(env, "study")
    assert entry["state"] == "review" and entry["images"] == 4 and entry["rate"] == ""
    ack = send(env, "study", entry["send"])
    assert ack["outcome"] == "applied", ack

    [spec] = specs(env).values()
    assert len(spec.items) == 4
    shown = json.dumps(
        [spec.data[key] for key in ("title", "instructions", "criteria", "items")], default=str
    )
    assert SDXL not in shown and KLEIN not in shown  # blind until submitted

    reveal = apply_answers(spec, answers(spec, lambda n: str(2 + n % 3)))

    told = json.dumps(reveal)
    assert SDXL in told and KLEIN in told
    rows = [json.loads(line) for line in env.records.read_text("utf-8").splitlines()]
    mine = [r["metadata"] for r in rows if r["metadata"].get("experiment_id") == "study"]
    assert {m["record_kind"] for m in mine} == {"learning_model_comparison_rating"}
    assert {m["causal_one_variable"] for m in mine} == {False}
    assert {m["image_path"] for m in mine} == set(refs)
    entry = row(env, "study")
    assert entry["state"] == "complete" and entry["rate"] == "" and "send" not in entry
    # Answering again writes nothing: the saved comparison ratings are read back.
    apply_answers(spec, answers(spec, lambda n: str(2 + n % 3)))
    assert len(env.records.read_text("utf-8").splitlines()) == len(rows)


def test_the_finish_card_still_lists_only_what_it_did(env, tmp_path):
    comparison(env, tmp_path)

    found = learning_open.parts(env.context)
    from src.learning import phone_open as work

    assert work.item_of(found.store, found.records, "study") is None  # envelope: not the card's
    assert work.rate_item_of(found.store, found.records, "study").rateable


@pytest.mark.parametrize(
    ("keep", "words"), [(0, "Its pictures are gone."), (2, "2 can be rated."), (6, "")]
)
def test_a_row_offers_sending_only_for_picture_files_that_exist(env, tmp_path, keep, words):
    data = desktop_experiment(env, tmp_path, "old-1", per=2, days=30)
    for ref in [ref for variant in data["plan"] for ref in variant["image_refs"]][keep:]:
        Path(ref).unlink()

    entry = row(env, "old-1")

    assert ("send" in entry) == bool(keep)
    assert entry.get("pc", "") == words
