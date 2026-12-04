"""LEARN-LOOP LOOP-5a on the PC: every finished ordinary or controlled experiment gets one blind sitting.

Hermetic, on the rig of ``test_phone_control_learning``: a stand-in Learning tab over a temp Experiment Library and
records file, real pictures in a temp folder, and the sitting answered through the real RG-170 ``apply_answers``. No
backend, GPU or display.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image

from src.app.phone_control import learning
from src.learning import experiment_outcome as eo
from src.learning import phone_experiment as phone
from src.video.video_eval_rating_task import apply_answers, load_rating_specs
from tests.app.test_phone_control_learning import LearningEnv, answers, section
from tests.learning_v2.test_experiment_outcome_870 import payload


@pytest.fixture
def env(tmp_path, monkeypatch):
    environment = LearningEnv(tmp_path, monkeypatch)
    environment.pair()
    yield environment
    environment.close()


def stamp(env, experiment_id: str, days: float) -> None:
    index_path = env.store.root / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    when = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    index["entries"][experiment_id]["updated_at"] = when
    index_path.write_text(json.dumps(index), encoding="utf-8")


def desktop_experiment(
    env, tmp_path: Path, experiment_id: str, *, study="ordinary", per=7, days=1.0, **kw
):
    """A finished experiment of the Learning tab (not a phone test), its pictures real files."""

    data = payload(study, [5, 6, 7], per=per, experiment_id=experiment_id, **kw)
    folder = tmp_path / "pictures" / experiment_id
    folder.mkdir(parents=True, exist_ok=True)
    for variant in data["plan"]:
        refs = []
        for number, _old in enumerate(variant["image_refs"]):
            path = folder / f"{variant['variant_id']}-{number}.png"
            Image.new("RGB", (8, 8), (number * 20, len(refs) * 9, 40)).save(path)
            refs.append(str(path))
        variant["image_refs"] = refs
    env.store.save_session(display_name=experiment_id, payload=data, experiment_id=experiment_id)
    stamp(env, experiment_id, days)
    return data


def specs(env):
    return [spec for _path, spec, _error in load_rating_specs(learning.rating_folder(env.context))]


def test_a_finished_desktop_experiment_gets_one_small_sitting_with_every_value_in_it(env, tmp_path):
    data = desktop_experiment(env, tmp_path, "sweep-1")  # 3 values x 7 pictures = 21

    body = section(env)
    [entry] = body["experiments"]
    task_id = learning.task_id_for("sweep-1")
    assert entry["rate"] == task_id and entry["phone"] is False
    [spec] = specs(env)
    assert spec.task_id == task_id and len(spec.items) == phone.SITTING_PICTURES
    # Blind and spread: each value contributes, the phone is never told which.
    key = json.loads(
        (learning.rating_folder(env.context) / "learning_rating" / f"{task_id}.key.json").read_text(
            encoding="utf-8"
        )
    )["key"]
    arms = sorted(arm["c1"] for arm in key.values())
    assert {name: arms.count(name) for name in set(arms)} == {
        "Steps 5": 6,
        "Steps 6": 5,
        "Steps 7": 5,
    }
    assert "Steps" not in json.dumps(
        [{k: v for k, v in item.items() if k != "clips"} for item in spec.items]
    )
    # A second build registers nothing more.
    section(env)
    assert len(specs(env)) == 1
    assert data["plan"]


def test_the_sitting_scores_become_ordinary_learning_ratings_and_unrated_pictures_remain(
    env, tmp_path
):
    desktop_experiment(env, tmp_path, "sweep-1", per=2)  # 6 pictures: all in the sitting
    section(env)
    [spec] = specs(env)
    assert len(spec.items) == 6

    apply_answers(spec, answers(spec, lambda n: str(1 + n % 5)))

    rows = [json.loads(line) for line in env.records.read_text(encoding="utf-8").splitlines()]
    mine = [r for r in rows if r["metadata"].get("experiment_id") == "sweep-1"]
    assert len(mine) == 6
    assert {r["metadata"]["record_kind"] for r in mine} == {"learning_experiment_rating"}
    # Once every picture is rated, the experiment no longer gets (another) sitting.
    assert section(env)["experiments"][0]["rated"] == 6


def test_pictures_already_rated_are_left_out_of_the_sitting(env, tmp_path):
    data = desktop_experiment(env, tmp_path, "sweep-1", per=2)
    refs = [ref for variant in data["plan"] for ref in variant["image_refs"]]
    env.records.write_text(
        "".join(
            json.dumps(
                {
                    "metadata": {
                        "record_kind": "learning_experiment_rating",
                        "experiment_id": "sweep-1",
                        "job_id": "job-0",
                        "image_path": ref,
                        "user_rating": 4,
                        "user_rating_raw": 4,
                    }
                }
            )
            + "\n"
            for ref in refs[:4]
        ),
        encoding="utf-8",
    )

    section(env)

    [spec] = specs(env)
    assert len(spec.items) == 2


@pytest.mark.parametrize(
    ("name", "study", "days", "extra"),
    [
        ("old", "ordinary", 30, {}),
        ("running", "ordinary", 1, {"status": "running"}),
        ("comparison", "model_comparison", 1, {}),
        ("probe", "compatibility_probe", 1, {}),
        ("strength", "fix_strength", 1, {}),
    ],
)
def test_an_old_unfinished_or_differently_judged_experiment_gets_no_sitting(
    env, tmp_path, name, study, days, extra
):
    desktop_experiment(env, tmp_path, name, study=study, days=days, **extra)

    section(env)

    assert specs(env) == []


def test_a_closed_experiment_gets_no_sitting(env, tmp_path):
    data = desktop_experiment(env, tmp_path, "sweep-1")
    assert env.store.set_closure("sweep-1", eo.build_closure(data, {}))

    section(env)

    assert specs(env) == []


def test_a_local_study_gets_its_sitting_and_an_old_phone_test_still_does(env, tmp_path):
    desktop_experiment(env, tmp_path, "lora-1", study="lora_composition", per=2)
    phoned = desktop_experiment(env, tmp_path, "phone-old", per=2, days=60)
    phoned["current_experiment"]["metadata"][phone.PHONE_KEY] = {"surface": "phone"}
    phoned["current_experiment"]["metadata"]["qualification_batch"] = {"admission": "confirmed"}
    env.store.save_session(display_name="phone-old", payload=phoned, experiment_id="phone-old")
    stamp(env, "phone-old", 60)

    section(env)

    assert {spec.task_id for spec in specs(env)} == {
        learning.task_id_for("lora-1"),
        learning.task_id_for("phone-old"),
    }
