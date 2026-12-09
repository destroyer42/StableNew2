"""LEARN-PHONE-PROBE on the PC: a compatibility probe is sent to To rate and its review records the verdict.

Hermetic, on the rig of ``test_phone_control_learning_open``: the phone request goes through the real RG-140 steps
against a fake gateway that checks every payload against the schema, and the review is answered through the real RG-170
``apply_answers``. The verdict store is the test run's own folder. No backend, GPU or display.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.app.phone_control import learning, learning_open
from src.learning import probe_rating
from src.learning.compatibility_probe import RECIPES
from src.learning.learning_digest import KIND_FINISH_OR_CLOSE, proposal_id_for
from src.learning.probe_verdict import RUNS_ARTIFACTS, RUNS_NO, ProbeVerdict, VerdictStore
from src.video.video_eval_rating_task import (
    RatingConflict,
    apply_answers,
    is_rated,
    load_rating_specs,
)
from tests.app.test_phone_control_learning import refused
from tests.app.test_phone_control_learning_loop5a import desktop_experiment, stamp
from tests.app.test_phone_control_learning_open import OpenEnv
from tests.app.test_review_gateway_ratings import Env as GatewayEnv
from tests.helpers.review_gateway_fakes import validate_def

FINISH = proposal_id_for(KIND_FINISH_OR_CLOSE)
SHA = "a" * 64
LABELS = [RECIPES["sdxl"].label, RECIPES["sd15"].label]
MODEL = "C:\\models\\checkpoints\\mystery.safetensors"


@pytest.fixture
def env(tmp_path, monkeypatch):
    environment = OpenEnv(tmp_path, monkeypatch)
    environment.pair()
    yield environment
    environment.close()


def probe(env, tmp_path: Path, experiment_id: str = "probe-1", per: int = 2) -> dict[str, Any]:
    """A finished compatibility probe of two recipes, saved as the Model Evidence Catalog saves it."""

    data = desktop_experiment(
        env, tmp_path, experiment_id, study="compatibility_probe", per=per, days=1
    )
    data["plan"] = data["plan"][: len(LABELS)]
    for variant, label in zip(data["plan"], LABELS, strict=True):
        variant["param_value"] = label
    data["current_experiment"]["values"] = list(LABELS)
    data["current_experiment"]["metadata"]["compatibility_probe"] = {
        "model": MODEL,
        "sha256": SHA,
        "recipes": [{"label": label} for label in LABELS],
    }
    env.store.save_session(display_name=experiment_id, payload=data, experiment_id=experiment_id)
    stamp(env, experiment_id, 1)  # recent, and still never asked for unprompted
    return data


def row(env, experiment_id: str = "probe-1", *, probes: bool = True) -> dict[str, Any]:
    [found] = learning.LearningSectionSource(env.context, rows=True, probes=probes)()
    validate_def(found.body, "section_body_learning")
    return next(r for r in found.body["experiments"] if r["id"] == experiment_id)


def send(env, revision: str, experiment_id: str = "probe-1") -> dict[str, Any]:
    _record, ack = env.ask(FINISH, "queue", act="rate", experiment=experiment_id, revision=revision)
    return ack


def specs(env) -> list[Any]:
    return [spec for _path, spec, _error in load_rating_specs(learning.rating_folder(env.context))]


def sent(env, experiment_id: str = "probe-1") -> Any:
    ack = send(env, row(env, experiment_id)["send"], experiment_id)
    assert ack["outcome"] == "applied", ack
    task_id = row(env, experiment_id)["rate"]
    return next(spec for spec in specs(env) if spec.task_id == task_id)


def answered(runs: str = RUNS_ARTIFACTS, recipe: str = "r1", notes: str = "") -> list[dict]:
    values = {"runs": runs, "lineage": "sdxl", "recipe": recipe}
    return [{"item_id": probe_rating.ITEM, "clip_id": "", "values": values, "notes": notes}]


def test_only_a_gateway_that_takes_the_probe_form_is_offered_the_send(env, tmp_path):
    probe(env, tmp_path)

    older = row(env, probes=False)
    entry = row(env)

    assert older["pc"] == learning.PC_ONLY_PROBE and "send" not in older
    assert entry["state"] == "review" and len(entry["send"]) == 24 and "pc" not in entry
    assert not specs(env)  # recent, and no review is made until it is asked for
    plain, rows, probes = learning.HANDLER.section_sources(env.context)
    assert plain.without == learning.ROWS_FEATURE == rows.feature
    assert rows.without == probe_rating.FEATURE == probes.feature


def test_the_review_shows_every_picture_by_recipe_and_the_three_questions(env, tmp_path):
    probe(env, tmp_path)

    spec = sent(env)

    assert spec.kind == "choice" and spec.data["form"] == "probe" and not is_rated(spec)
    [item] = spec.items
    assert [clip["label"] for clip in item["clips"]] == [
        "A · picture 1",
        "A · picture 2",
        "B · picture 1",
        "B · picture 2",
    ]
    assert item["title"] == "mystery.safetensors" and "A: " in item["context"]
    assert "\\" not in item["context"] + item["title"] + spec.data["title"]
    runs, lineage, recipe = spec.data["criteria"]
    assert [o["value"] for o in runs["options"]] == [
        "works",
        "works_with_artifacts",
        "does_not_work",
    ]
    assert len(lineage["options"]) == 9
    assert [o["value"] for o in recipe["options"]] == ["r1", "r2", "none"]


def test_the_answers_are_the_verdict_and_the_row_leaves_ready_to_rate(env, tmp_path):
    probe(env, tmp_path)
    spec = sent(env)

    apply_answers(spec, answered(notes="hands are soft", recipe="r2"))

    saved = VerdictStore().load(SHA)
    assert (saved.runs, saved.lineage, saved.best_recipe) == (RUNS_ARTIFACTS, "sdxl", LABELS[1])
    assert saved.notes == "hands are soft" and saved.probe_ids == ("probe-1",)
    assert saved.model == MODEL and is_rated(spec)
    entry = row(env)
    assert entry["state"] == "complete" and entry["rate"] == "" and "send" not in entry

    # The same answers again (a redelivered submission) write nothing.
    apply_answers(spec, answered(notes="hands are soft", recipe="r2"))
    assert VerdictStore().load(SHA) == saved


def test_a_phone_verdict_replaces_a_desk_one_and_keeps_its_notes(env, tmp_path):
    probe(env, tmp_path)
    spec = sent(env)
    store = VerdictStore()
    store.save(
        ProbeVerdict(
            sha256=SHA,
            model="Mystery",
            runs=RUNS_NO,
            notes="typed at the desk",
            probe_ids=("older-probe",),
        )
    )
    assert not is_rated(spec)  # the desk verdict was about another probe

    apply_answers(spec, answered(recipe="none"))

    saved = store.load(SHA)
    assert saved.runs == RUNS_ARTIFACTS and saved.best_recipe == "" and saved.notes == ""
    assert saved.model == "Mystery" and saved.probe_ids == ("older-probe", "probe-1")
    [kept] = (store.root / "history").glob("*.json")
    assert "typed at the desk" in kept.read_text(encoding="utf-8")
    assert list(store.load_all()) == [SHA]  # one verdict per checkpoint


def test_a_verdict_recorded_at_the_desk_completes_the_row(env, tmp_path):
    probe(env, tmp_path)
    source = learning.LearningSectionSource(env.context, rows=True, probes=True)
    assert source()[0].body["experiments"][0]["state"] == "review"

    VerdictStore().save(
        ProbeVerdict(sha256=SHA, model="Mystery", runs=RUNS_NO, probe_ids=("probe-1",))
    )

    assert source()[0].body["experiments"][0]["state"] == "complete"


def test_a_changed_picture_stops_the_verdict(env, tmp_path):
    data = probe(env, tmp_path)
    spec = sent(env)
    Path(data["plan"][0]["image_refs"][0]).write_bytes(b"another picture")

    with pytest.raises(RatingConflict) as stopped:
        apply_answers(spec, answered())

    assert stopped.value.reason == "clip_changed"
    assert VerdictStore().load(SHA) is None


def test_a_probe_without_a_checkpoint_identity_stays_on_the_pc(env, tmp_path):
    desktop_experiment(env, tmp_path, "probe-1", study="compatibility_probe", days=1)

    entry = row(env)

    assert entry["pc"] == learning.PC_ONLY_PROBE and "send" not in entry


def test_the_finish_card_neither_offers_a_probe_nor_calls_it_pc_only(env, tmp_path):
    probe(env, tmp_path)
    card = env.item("probe-1")

    assert card["rate"] == learning_open.RATE_NONE and card["task"] == ""
    sent(env)
    assert env.item("probe-1")["rate"] == learning_open.RATE_SENT


def test_a_stale_send_is_refused(env, tmp_path):
    probe(env, tmp_path)
    revision = row(env)["send"]
    VerdictStore().save(
        ProbeVerdict(sha256=SHA, model="Mystery", runs=RUNS_NO, probe_ids=("probe-1",))
    )

    assert refused(send(env, revision))
    assert not specs(env)


def test_the_review_goes_through_the_gateway_only_when_it_takes_the_form(env, tmp_path):
    probe(env, tmp_path)
    spec = sent(env)
    gateway = GatewayEnv(tmp_path / "wire")
    gateway.ratings.folder = learning.rating_folder(env.context)
    gateway.phone()
    listed = gateway.client.features
    assert probe_rating.FEATURE in listed

    gateway.client.features = listed - {probe_rating.FEATURE}
    gateway.step()
    assert gateway.tasks() == []

    gateway.client.features = listed
    gateway.step()
    [task] = gateway.tasks()
    assert task["task_id"] == spec.task_id and task["kind"] == "choice"
    gateway.answer_and_submit(spec.task_id, [(probe_rating.ITEM, "", answered()[0]["values"])])
    gateway.step()

    saved = VerdictStore().load(SHA)
    assert (saved.runs, saved.best_recipe) == (RUNS_ARTIFACTS, LABELS[0])
