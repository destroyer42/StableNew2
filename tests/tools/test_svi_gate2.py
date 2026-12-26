"""VIDEO-05B's gate 2 rule, job order, graphs and sitting reading (CPU only)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.qualification.bernini_trial.run import Layout
from tools.qualification.cont6_three_in_a_row import plan as cont6_plan
from tools.qualification.svi_gate2 import graphs, sitting
from tools.qualification.svi_gate2 import plan as plan_mod
from tools.qualification.svi_gate2.run import Screen
from tools.qualification.svi_gate2.verdict import CHALLENGER, CONTROL, gate2

RULE = cont6_plan.load_plan()["verdict"]


def answer(identity: str = "95_or_more", joins: str = "yes", movement: str = "yes") -> dict:
    return {"identity": identity, "joins": joins, "movement": movement, "piece": "never"}


def pairs(today: list[dict], svi: list[dict]) -> dict:
    return {
        f"p{i}": {CONTROL: t, CHALLENGER: s}
        for i, (t, s) in enumerate(zip(today, svi, strict=True))
    }


def test_a_tie_with_fewer_bad_joins_passes():
    today = [answer(joins="partly"), answer(joins="no"), answer(), answer()]
    svi = [answer(joins="partly"), answer(), answer(), answer()]
    found = gate2(pairs(today, svi), RULE)
    assert found["passed_by_tie_and_joins"] and not found["passed_by_marks"]
    assert found["gate_2"] == "pass"


def test_a_tie_with_as_many_bad_joins_fails():
    same = [answer(joins="partly"), answer(), answer(), answer()]
    assert gate2(pairs(same, same), RULE)["gate_2"] == "fail"


def test_fewer_bad_joins_do_not_excuse_a_lower_identity():
    today = [answer(joins="no"), answer(joins="no"), answer(), answer()]
    svi = [answer(identity="85_to_94"), answer(), answer(), answer()]
    assert gate2(pairs(today, svi), RULE)["gate_2"] == "fail"


def test_better_identity_passes_only_with_the_pass_marks():
    today = [answer("85_to_94")] * 3 + [answer()]
    assert gate2(pairs(today, [answer()] * 4), RULE)["passed_by_marks"]
    shaky = [answer(joins="partly")] * 2 + [answer()] * 2
    assert not gate2(pairs(today, shaky), RULE)["passed_by_marks"]


def test_gate_2_needs_the_four_pictures():
    with pytest.raises(ValueError):
        gate2(pairs([answer()] * 2, [answer()] * 2), RULE)


def test_jobs_keep_cont6s_seeds_and_need_nothing_later():
    jobs = plan_mod.jobs(plan_mod.load())
    order = [job.job_id for job in jobs]
    assert len(order) == len(set(order)) == 52
    for case in cont6_plan.load_plan()["cases"]:
        for arm in (CONTROL, CHALLENGER):
            seeds = [j.seed for j in jobs if j.case == case["case"] and j.arm == arm]
            assert seeds == [hop["seed"] for hop in case["hops"]]
        assert order.index(f"{case['case']}__latent") < order.index(f"{case['case']}__svi_pro__h1")


def test_graphs_carry_the_anchor_and_the_latents():
    today = graphs.today_graph(image="start.png", prompt="p", seed=1, name="t")
    svi = graphs.svi_graph(
        anchor="anchor.png", previous="before.latent", prompt="p", seed=1, name="s"
    )
    loads = {n["class_type"]: n["inputs"] for n in svi.values()}
    assert loads["LoadImage"]["image"] == "anchor.png"
    assert loads["LoadLatent"]["latent"] == "before.latent"
    assert "SaveLatent" in loads and "StableNewSVIProConditioning" in loads
    assert not any(n["class_type"] == "StableNewSVIProConditioning" for n in today.values())
    latents = graphs.latent_graph(video="parent.mp4", name="l")
    assert [n["class_type"] for n in latents.values()][-2:] == ["VAEEncode", "SaveLatent"]


def test_the_key_stays_closed_until_every_answer_is_in(tmp_path: Path):
    folder, keys = tmp_path / "sitting", tmp_path / "keys"
    folder.mkdir()
    spec = {
        "items": [{"item_id": "s01", "clips": [{"clip_id": "A"}, {"clip_id": "B"}]}],
        "result": {"path": "answers.json"},
    }
    (folder / "rating_set.json").write_text(json.dumps(spec), encoding="utf-8")
    assert len(sitting.read(folder, keys)["unanswered"]) == 2 * len(sitting.questions())


def test_a_latent_job_is_the_first_to_need_the_inputs_folder(tmp_path: Path):
    parent = tmp_path / "parent.mp4"
    parent.write_bytes(b"clip")
    screen = Screen(plan_mod.load(), Layout(tmp_path / "root"), tmp_path, tmp_path)
    screen.results["jobs"]["profile_turn__parent"] = {"status": "completed", "clip": str(parent)}
    job = next(j for j in plan_mod.jobs(screen.plan) if j.job_id == "profile_turn__latent")
    files, _ = screen.inputs_and_graph(job)
    assert files[0].read_bytes() == b"clip"
