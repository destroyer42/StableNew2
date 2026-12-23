"""KLEIN-COMFY-1 parity harness: plan, gated run, collect, the blind A/B sitting and its verdict. No GPU, no backend."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.image_backends.exact_model_profile import validate_profile_njr
from src.video.video_eval_rating_task import apply_answers, load_rating_specs
from tools.qualification.klein_comfy import __main__ as cli
from tools.qualification.klein_comfy import collect, run, sittings, study

pytestmark = pytest.mark.tool_nightly


def command(*argv: str, executor: Any = None) -> int:
    return cli.main(list(argv), executor=executor or run.execute)


def test_the_plan_is_eight_people_free_prompts_per_arm_with_fixed_seeds(tmp_path: Path) -> None:
    facts = study.plan(tmp_path)
    assert facts == study.plan(tmp_path)  # a pure function of the code and the folder
    assert facts["total_jobs"] == 16 and facts["estimated_gpu_minutes"] > 0
    assert len(study.ENTRIES) == 8 and len({e.seed for e in study.ENTRIES}) == 8
    assert {(e.width, e.height) for e in study.ENTRIES} <= {(768, 1024), (1024, 1024)}
    text = " ".join(e.prompt for e in study.ENTRIES).lower()
    assert not any(
        word in text for word in ("person", "woman", "man ", "girl", "boy", "portrait", "face")
    )
    assert any("sign" in e.prompt and '"' in e.prompt for e in study.ENTRIES)
    assert facts["arms"]["forge"]["plan_sha256"] != facts["arms"]["comfy"]["plan_sha256"]


def test_both_arms_are_txt2img_with_the_locked_recipe_and_only_the_model_and_backend_differ(
    tmp_path: Path,
) -> None:
    forge = study.build_records(study.FORGE, tmp_path)
    comfy = study.build_records(study.COMFY, tmp_path)
    for f, c in zip(forge, comfy, strict=True):
        validate_profile_njr(f)
        validate_profile_njr(c)
        assert f.backend_options["image"]["backend_id"] == "forge_webui"
        assert c.backend_options["image"]["backend_id"] == "comfyui"
        assert (
            f.positive_prompt == c.positive_prompt
            and not f.negative_prompt
            and not c.negative_prompt
        )
        (fs,), (cs,) = f.stage_chain, c.stage_chain
        assert (fs.steps, fs.cfg_scale) == (cs.steps, cs.cfg_scale) == (4, 1.0)
        assert (fs.sampler_name.lower(), fs.scheduler.lower()) == (cs.sampler_name, cs.scheduler)
        assert f.seed == c.seed == fs.extra["seed"]
        assert f.base_model != c.base_model


def test_run_without_the_approved_digest_compiles_and_prints_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    called: list[Any] = []

    def executor(*args: Any) -> list[dict]:
        called.append(args)
        return []

    assert command("run", "--root", str(tmp_path), "--arm", "comfy", executor=executor) == 0
    facts = json.loads(capsys.readouterr().out)
    assert facts["dry"] is True and facts["jobs"] == 8 and not called
    assert (
        command(
            "run",
            "--root",
            str(tmp_path),
            "--arm",
            "comfy",
            "--approved-plan-sha256",
            "0" * 64,
            executor=executor,
        )
        == 1
    )
    assert not called
    digest = facts["plan_sha256"]
    command(
        "run",
        "--root",
        str(tmp_path),
        "--arm",
        "comfy",
        "--approved-plan-sha256",
        digest,
        executor=lambda *a: [{"status": "completed"}] * 8,
    )
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {
        "arm": "comfy",
        "jobs": 8,
        "not_completed": 0,
    }


def test_a_phase_is_submitted_once_and_records_every_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = study.build_records(study.COMFY, tmp_path)
    jobs = study.job_rows(study.COMFY, records)
    admitted: list[Any] = []
    stopped: list[str] = []
    stack = SimpleNamespace(
        service=SimpleNamespace(
            submit_njrs=lambda r, p: admitted.extend(r), stop=lambda: stopped.append("s")
        ),
        repository=SimpleNamespace(close=lambda: stopped.append("r")),
    )
    picture = tmp_path / "made.png"
    picture.write_bytes(b"png")
    now = datetime.now(UTC)
    entry = SimpleNamespace(
        status=SimpleNamespace(value="completed"),
        error_message=None,
        started_at=now,
        completed_at=now + timedelta(seconds=4),
        result={},
    )
    monkeypatch.setattr(run, "_await_terminal", lambda repo, job_id, timeout: entry)
    monkeypatch.setattr(
        run, "collect_canonical_artifacts", lambda result: [{"primary_path": str(picture)}]
    )
    rows = run.run_phase(tmp_path, study.COMFY, records, jobs, stack_factory=lambda s, o: stack)
    assert len(rows) == len(admitted) == 8 and {r["path"] for r in rows} == {str(picture)}
    assert rows[0]["wall_seconds"] == 4.0 and stopped == ["s", "r"]
    results = json.loads((tmp_path / "runs" / "comfy" / "results.json").read_text())
    assert results["complete"] is True
    with pytest.raises(FileExistsError):
        run.run_phase(tmp_path, study.COMFY, records, jobs, stack_factory=lambda s, o: stack)


def fake_runs(root: Path, *, skip: tuple[str, ...] = ()) -> None:
    for arm in study.ARMS:
        folder = root / "runs" / arm
        folder.mkdir(parents=True)
        jobs = []
        for entry in study.ENTRIES:
            if entry.entry_id in skip and arm == study.COMFY:
                jobs.append(
                    {
                        "entry_id": entry.entry_id,
                        "seed": entry.seed,
                        "status": "failed",
                        "error": "boom",
                    }
                )
                continue
            made = folder / f"{entry.entry_id}-raw.png"
            made.write_bytes(f"{arm}-{entry.entry_id}".encode())
            jobs.append(
                {
                    "entry_id": entry.entry_id,
                    "seed": entry.seed,
                    "status": "completed",
                    "path": str(made),
                    "wall_seconds": 3.0,
                }
            )
        (folder / "results.json").write_text(json.dumps({"complete": True, "jobs": jobs}))


def test_collect_copies_the_pictures_and_lists_what_is_missing(tmp_path: Path) -> None:
    fake_runs(tmp_path, skip=("food",))
    document = collect.collect_pictures(tmp_path)
    assert len(document["arms"]["forge"]) == 8 and len(document["arms"]["comfy"]) == 7
    assert document["missing"] == [{"arm": "comfy", "entry_id": "food", "reason": "boom"}]
    assert (tmp_path / "pictures" / "forge" / "food.png").read_bytes() == b"forge-food"
    assert "food" not in collect.paired_entries(document)


def answer(folder: Path, pick: Any) -> None:
    for _path, spec, error in load_rating_specs(folder):
        assert spec is not None, error
        apply_answers(
            spec,
            [
                {
                    "item_id": item_id,
                    "clip_id": clip_id,
                    "values": {"better": pick(item_id)},
                    "notes": "",
                }
                for item_id, clip_id in spec.units()
            ],
        )


def test_the_sitting_is_blind_registered_once_and_judged_through_its_key(tmp_path: Path) -> None:
    root, folder = tmp_path / "study", tmp_path / "ratings"
    fake_runs(root)
    collect.collect_pictures(root)
    dry = sittings.build_sitting(root, None, register=False)
    assert dry == {"task_id": sittings.TASK_ID, "pairs": 8, "registered": False}
    assert not (root / "sittings").exists() and not folder.exists()  # no --register writes nothing
    assert sittings.build_sitting(root, folder, register=True)["registered"] is True
    ((_p, spec, error),) = load_rating_specs(folder)
    assert spec is not None, error
    assert spec.kind == "pairs" and len(spec.items) == 8
    assert [c["label"] for c in spec.criteria] == ["Which picture is better?"]
    shown = json.dumps(spec.items)
    assert "forge" not in shown.lower() and "comfy" not in shown.lower()
    key = json.loads((root / "sittings" / f"{sittings.TASK_ID}.key.json").read_text())["items"]
    assert {v["A"] for v in key.values()} == {"forge", "comfy"}  # both orders occur
    assert all({v["A"], v["B"]} == {"forge", "comfy"} for v in key.values())
    for item in spec.items:
        for clip in item["clips"]:
            assert (root / clip["path"]).is_file()
    with pytest.raises(FileExistsError):
        sittings.build_sitting(root, folder, register=True)
    assert collect.verdict(root)["waiting"] == [sittings.TASK_ID]

    def comfy_wins(item_id: str) -> str:
        return "A" if key[item_id]["A"] == "comfy" else "B"

    answer(folder, comfy_wins)
    result = collect.verdict(root)
    assert (result["comfy_better"], result["forge_better"], result["same"]) == (8, 0, 0)
    assert result["passed"] is True


@pytest.mark.parametrize(
    ("comfy_wins", "same", "passed"),
    [(3, 3, True), (2, 3, False), (0, 6, True), (5, 0, False)],
)
def test_comfy_passes_when_it_is_not_worse_on_six_of_eight(
    tmp_path: Path, comfy_wins: int, same: int, passed: bool
) -> None:
    root, folder = tmp_path / "study", tmp_path / "ratings"
    fake_runs(root)
    collect.collect_pictures(root)
    sittings.build_sitting(root, folder, register=True)
    key = json.loads((root / "sittings" / f"{sittings.TASK_ID}.key.json").read_text())["items"]
    order = sorted(key)
    plan = dict.fromkeys(order[:comfy_wins], "comfy")
    plan.update(dict.fromkeys(order[comfy_wins : comfy_wins + same], "same"))

    def pick(item_id: str) -> str:
        kind = plan.get(item_id, "forge")
        if kind == "same":
            return "tie"
        arm = {"A": key[item_id]["A"], "B": key[item_id]["B"]}
        return next(clip for clip, name in arm.items() if name == kind)

    answer(folder, pick)
    result = collect.verdict(root)
    assert result["comfy_not_worse"] == comfy_wins + same and result["passed"] is passed


def test_building_the_sitting_without_both_arms_is_refused(tmp_path: Path) -> None:
    (tmp_path / "collected.json").write_text(json.dumps({"arms": {}, "missing": []}))
    with pytest.raises(ValueError, match="both arms"):
        sittings.build_sitting(tmp_path, None, register=False)


class _Lock:
    """A stand-in for the application lock: ``held`` says whether another instance has it."""

    held = False
    events: list[str] = []

    def acquire(self) -> bool:
        self.events.append("acquire")
        return not type(self).held

    def release(self) -> None:
        self.events.append("release")


def test_the_comfy_arm_refuses_while_the_application_holds_its_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _Lock.events = []
    monkeypatch.setattr(run, "SingleInstanceLock", _Lock)
    ran: list[str] = []
    monkeypatch.setattr(run, "run_phase", lambda *a, **k: ran.append("run") or [])
    monkeypatch.setattr(
        run, "end_runtime_warm_hold", lambda reason: _Lock.events.append("end hold")
    )
    records = study.build_records(study.COMFY, tmp_path)
    jobs = study.job_rows(study.COMFY, records)
    _Lock.held = True
    with pytest.raises(RuntimeError, match="application lock"):
        run.execute(tmp_path, study.COMFY, records, jobs)
    assert ran == [] and _Lock.events == ["acquire"]
    _Lock.held, _Lock.events = False, []
    run.execute(tmp_path, study.COMFY, records, jobs)
    assert ran == ["run"] and _Lock.events == [
        "acquire",
        "end hold",
        "release",
    ]  # released on the way out
    _Lock.held = False
