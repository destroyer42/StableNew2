"""KLEIN-COMFY-2 harness arm: NAG off against on. Plan, gated run, collect, the blind sitting, its verdict. No GPU."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.image_backends.comfy_klein_profile import KLEIN_COMFY_PROFILE_V2
from src.image_backends.exact_model_profile import validate_profile_njr
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.video.video_eval_rating_task import apply_answers, load_rating_specs
from tools.qualification.klein_comfy import __main__ as cli
from tools.qualification.klein_comfy import nag, run

pytestmark = pytest.mark.tool_nightly


def test_the_plan_is_a_warm_up_then_abba_pairs_that_differ_only_in_the_negative(
    tmp_path: Path,
) -> None:
    records, rows = nag.build_jobs(tmp_path)
    assert len(records) == 17 and len({r.job_id for r in records}) == 17
    assert [r["warm_up"] for r in rows] == [True] + [False] * 16
    assert [r["arm"] for r in rows[1:]] == ["off", "on", "on", "off"] * 4
    assert nag.plan(tmp_path) == nag.plan(tmp_path)
    for left in range(1, 17, 2):
        pair = {rows[n]["arm"]: records[n] for n in (left, left + 1)}
        off, on = pair["off"], pair["on"]
        assert rows[left]["entry_id"] == rows[left + 1]["entry_id"]
        assert (off.positive_prompt, off.seed) == (on.positive_prompt, on.seed)
        assert not off.negative_prompt and on.negative_prompt
        for record in (off, on):
            validate_profile_njr(record)
            image = record.backend_options["image"]
            assert image["backend_id"] == "comfyui"
            assert image["model_profile"] == KLEIN_COMFY_PROFILE_V2.reference()


def test_the_replay_record_keeps_the_version_and_the_negative(tmp_path: Path) -> None:
    records, _ = nag.build_jobs(tmp_path)
    again = NormalizedJobRecord.from_dict(json.loads(json.dumps(records[2].to_dict(), default=str)))
    assert again.negative_prompt == nag.ENTRIES[0].negative
    assert again.backend_options["image"]["model_profile"] == KLEIN_COMFY_PROFILE_V2.reference()


def test_the_prompts_have_no_people_and_never_name_the_unwanted_thing() -> None:
    assert len(nag.ENTRIES) == 8 == len({i.entry.seed for i in nag.ENTRIES})
    for item in nag.ENTRIES:
        prompt = item.entry.prompt.lower()
        assert not any(w in prompt for w in ("person", "people", "woman", "man ", "girl", "boy"))
        assert not any(part.strip() in prompt for part in item.negative.split(","))


def test_the_run_needs_the_approved_digest(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    called: list[Any] = []

    def executor(root: Path, arm: str, records: list, rows: list) -> list[dict]:
        called.append((arm, len(records), len(rows)))
        return [{"status": "completed"}] * len(rows)

    base = ["nag-run", "--root", str(tmp_path)]
    assert cli.main(base, executor=executor) == 0
    digest = json.loads(capsys.readouterr().out)["plan_sha256"]
    assert cli.main([*base, "--approved-plan-sha256", "0" * 64], executor=executor) == 1
    assert not called
    assert cli.main([*base, "--approved-plan-sha256", digest], executor=executor) == 0
    assert called == [("nag", 17, 17)]
    capsys.readouterr()
    assert cli.main(["nag-plan", "--root", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["plan_sha256"] == digest


def test_each_job_records_its_own_vram_peak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    series: list[int] = [9999]  # sampled before the first job
    readings = iter([[100, 300], [200], []])

    class Sampler:
        peaks = SimpleNamespace(vram_series=series, as_dict=dict)

        def __enter__(self) -> Sampler:
            return self

        def __exit__(self, *_: object) -> None:
            pass

    def wait(repository: Any, job_id: str, timeout: float) -> Any:
        series.extend(next(readings))
        return SimpleNamespace(
            status=SimpleNamespace(value="failed"),
            error_message="x",
            started_at=None,
            completed_at=None,
        )

    monkeypatch.setattr(run, "_await_terminal", wait)
    stack = SimpleNamespace(
        service=SimpleNamespace(submit_njrs=lambda r, p: None, stop=lambda: None),
        repository=SimpleNamespace(close=lambda: None),
    )
    records, rows = nag.build_jobs(tmp_path)
    done = run.run_phase(
        tmp_path,
        nag.PHASE,
        records[:3],
        rows[:3],
        stack_factory=lambda s, o: stack,
        sampler=Sampler(),
    )
    assert [row["vram_peak_mib"] for row in done] == [300, 200, None]


def fake_run(root: Path, *, same: str = "", failed: str = "") -> None:
    folder = root / "runs" / nag.PHASE
    folder.mkdir(parents=True)
    _, rows = nag.build_jobs(root)
    jobs = []
    for row in rows:
        if row["entry_id"] == failed and row["arm"] == "on":
            jobs.append({**row, "status": "failed", "error": "boom"})
            continue
        shade = 100 if row["arm"] == "off" or row["entry_id"] == same else 160
        made = folder / f"{row['job_id']}.png"
        Image.new("RGB", (8, 8), (shade, shade, shade)).save(made)
        seconds, peak = (30.0, 11000) if row["arm"] == "off" else (40.0, 12000)
        jobs.append(
            {
                **row,
                "status": "completed",
                "path": str(made),
                "wall_seconds": 999.0 if row["warm_up"] else seconds,
                "vram_peak_mib": peak,
            }
        )
    (folder / "results.json").write_text(json.dumps({"complete": True, "jobs": jobs}))


def test_collect_drops_the_warm_up_and_reports_time_vram_and_pairs_without_effect(
    tmp_path: Path,
) -> None:
    fake_run(tmp_path, same="beach", failed="sky")
    document = nag.collect(tmp_path)
    facts = nag.summary(document)
    assert facts["pictures"] == {"off": 8, "on": 7}
    assert facts["missing"] == [{"arm": "on", "entry_id": "sky", "reason": "boom"}]
    assert facts["mean_wall_seconds"] == {"off": 30.0, "on": 40.0}
    assert facts["mean_vram_peak_mib"] == {"off": 11000.0, "on": 12000.0}
    assert facts["no_effect"] == ["beach"]
    with pytest.raises(ValueError, match="all 8 pairs"):
        nag.build_sitting(tmp_path, None, register=False)


def test_a_sitting_of_equal_pictures_is_refused(tmp_path: Path) -> None:
    fake_run(tmp_path, same="beach")
    nag.collect(tmp_path)
    with pytest.raises(ValueError, match="changed nothing in: beach"):
        nag.build_sitting(tmp_path, None, register=False)


def sitting(tmp_path: Path) -> tuple[Path, Any, dict[str, dict[str, str]]]:
    root, folder = tmp_path / "study", tmp_path / "ratings"
    fake_run(root)
    nag.collect(root)
    assert nag.build_sitting(root, None, register=False)["registered"] is False
    assert not (root / "sittings").exists()
    assert nag.build_sitting(root, folder, register=True)["registered"] is True
    ((_path, spec, error),) = load_rating_specs(folder)
    assert spec is not None, error
    with pytest.raises(FileExistsError):
        nag.build_sitting(root, folder, register=True)
    key = json.loads((root / "sittings" / f"{nag.TASK_ID}.key.json").read_text())["items"]
    return root, spec, key


def test_the_sitting_is_blind_balanced_and_names_the_unwanted_thing(tmp_path: Path) -> None:
    root, spec, key = sitting(tmp_path)
    assert len(spec.items) == 8 and [c["criterion_id"] for c in spec.criteria] == [
        "unwanted",
        "better",
    ]
    assert sum(sides["A"] == "off" for sides in key.values()) == 4
    unwanted = {nag.item_id(i.entry.entry_id): i.unwanted for i in nag.ENTRIES}
    for item in spec.items:
        assert unwanted[item["item_id"]] in item["context"]
        assert all((root / clip["path"]).is_file() for clip in item["clips"])
    shown = json.dumps([spec.items, spec.data["title"], spec.data["instructions"]]).lower()
    assert "nag" not in shown and "negative" not in shown


@pytest.mark.parametrize(
    ("seen_off", "seen_on", "worse", "passed"),
    [(6, 1, 2, True), (6, 4, 0, False), (6, 1, 3, False), (2, 0, 0, False), (3, 0, 0, True)],
)
def test_the_verdict_needs_both_rules(
    tmp_path: Path, seen_off: int, seen_on: int, worse: int, passed: bool
) -> None:
    root, spec, key = sitting(tmp_path)
    assert nag.verdict(root)["answered"] == 0 and nag.verdict(root)["passed"] is False
    answers = []
    for place, (item_id, clip_id) in enumerate(spec.units()):
        side = {arm: name for name, arm in key[item_id].items() if name in ("A", "B")}
        off, on = place < seen_off, place < seen_on
        where = "both" if off and on else side["off"] if off else side["on"] if on else "neither"
        better = side["off"] if place < worse else "same" if place == 7 else side["on"]
        values = {"unwanted": where, "better": better}
        answers.append({"item_id": item_id, "clip_id": clip_id, "values": values, "notes": ""})
    apply_answers(spec, answers)
    result = nag.verdict(root)
    assert result["unwanted_seen"] == {"off": seen_off, "on": seen_on}
    assert result["nag_not_worse"] == 8 - worse
    assert result["too_few_without_nag"] is (seen_off < 3)
    assert result["passed"] is passed
