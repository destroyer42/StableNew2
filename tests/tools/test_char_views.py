"""CHAR-VIEWS-TEST harness: dry run, same seed and words within a pair, key withheld, pass rule."""

import json
from pathlib import Path

import pytest
from PIL import Image

from tools.qualification.char_views import clips, stills
from tools.qualification.char_views import plan as plan_mod

pytestmark = pytest.mark.tool_nightly

PLAN = plan_mod.load_plan()


def _approved(tmp_path: Path) -> dict:
    picture = tmp_path / "still.png"
    Image.new("RGB", (768, 1024), (128, 128, 128)).save(picture)
    views = ("front", *PLAN["clips"]["views"])
    return {name: {view: str(picture) for view in views} for name in PLAN["characters"]}


def test_dry_run_builds_a_valid_batch(tmp_path, capsys):
    assert clips.main(["--dry-run", "--workdir", str(tmp_path)]) == 0
    assert "24 clips in 12 pairs plus 1 warm-up" in capsys.readouterr().out


def test_pairs_share_seed_and_words_and_arms_alternate():
    found = plan_mod.clips_of(PLAN)
    assert len(found) == 24
    pairs = [found[i : i + 2] for i in range(0, 24, 2)]
    for first, second in pairs:
        assert first.pair == second.pair and {first.arm, second.arm} == {"A", "B"}
        assert (first.seed, first.prompt) == (second.seed, second.prompt)
    assert [pair[0].arm for pair in pairs] == ["A", "B"] * 6
    assert len({pair[0].seed for pair in pairs}) == 12
    assert plan_mod.warmup_of(found).seed not in {c.seed for c in found}


def test_a_view_without_an_approved_still_is_dropped(tmp_path):
    approved = _approved(tmp_path)
    del approved["woman-b"]["profile"]
    record = clips.hand_over(
        PLAN, approved, work=tmp_path / "w", source_root=tmp_path, inbox_root=tmp_path / "inbox"
    )
    assert len(record["jobs"]) == 1 + 20


def test_every_still_prompt_is_clothed():
    for still in plan_mod.stills_of(PLAN):
        assert "t-shirt" in plan_mod.still_prompt(PLAN, still)
        assert stills.graph_for(PLAN, still, "x.png")["44"]["inputs"]["noise_seed"] == still.seed


def test_key_stays_out_of_the_sitting_and_verdict_reads_it(tmp_path):
    approved = _approved(tmp_path)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    videos = {c.key: str(video) for c in plan_mod.clips_of(PLAN)}

    def encode(source: Path, target: Path) -> bool:
        target.write_bytes(source.read_bytes())
        return True

    spec = clips.build_sitting(PLAN, approved, videos, tmp_path, encode=encode)
    text = spec.read_text(encoding="utf-8")
    assert "arms" not in text and "_A" not in text and "_B" not in text
    key = json.loads(
        (tmp_path / "sitting" / "char-views-clips.key.json").read_text(encoding="utf-8")
    )
    assert len(key) == 12 and len(json.loads(text)["items"]) == 12
    assert {row["arms"][0] for row in key.values()} == {"A", "B"}
    answers = []
    for ident, row in key.items():
        b = row["arms"].index("B") + 1
        values = {f"same_{b}": "yes", f"same_{3 - b}": "partly", "use": str(b)}
        answers.append({"item_id": ident, "values": values})
    out = spec.parent / "answers" / "char-views-clips.json"
    out.write_text(json.dumps({"answers": answers}), encoding="utf-8")
    result = clips.read_verdict(PLAN, tmp_path)
    assert result.passed and (result.a_yes, result.b_yes, result.preferred_b) == (0, 12, 12)
    assert {row["pairs"] for row in result.by_view.values()} == {4}


def test_pass_rule_needs_all_three_conditions():
    def judged(a_yes: int, b_yes: int, b_preferred: int) -> bool:
        rows = [
            (
                "profile",
                "yes" if i < a_yes else "no",
                "yes" if i < b_yes else "no",
                "B" if i < b_preferred else "A",
            )
            for i in range(12)
        ]
        return plan_mod.judge(PLAN, rows).passed

    assert judged(6, 9, 7)
    assert not judged(5, 8, 7)  # under 9 of 12
    assert not judged(7, 9, 7)  # only 2 more
    assert not judged(6, 9, 6)  # not preferred more often


def _handed_over(tmp_path: Path) -> tuple[Path, list[dict]]:
    work = tmp_path / "w"
    record = clips.hand_over(
        PLAN,
        _approved(tmp_path),
        work=work,
        source_root=tmp_path,
        inbox_root=tmp_path / "inbox",
    )
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    artifact = {"diagnostics_descriptor": {"primary_artifact": {"primary_path": str(video)}}}
    return work, [
        {"job_id": job["job_id"], "status": "completed", "result": {"metadata": dict(artifact)}}
        for job in record["jobs"]
    ]


def test_collect_writes_the_videos_without_the_warm_up(tmp_path):
    work, rows = _handed_over(tmp_path)
    videos, failed = clips.collect(
        PLAN, work, read=lambda ids: rows, probe=lambda path: (544, 720, 81)
    )
    assert not failed
    assert set(videos) == {clip.key for clip in plan_mod.clips_of(PLAN)}
    assert json.loads((work / "VIDEOS.json").read_text(encoding="utf-8")) == videos


def test_collect_waits_for_every_job(tmp_path):
    work, rows = _handed_over(tmp_path)
    rows[-1]["status"] = "queued"
    with pytest.raises(plan_mod.Refused, match="1 of 25 jobs are not finished"):
        clips.collect(PLAN, work, read=lambda ids: rows, probe=lambda path: (544, 720, 81))
    assert not (work / "VIDEOS.json").exists()


def test_collect_names_the_clips_that_failed(tmp_path):
    work, rows = _handed_over(tmp_path)
    rows[1] = {"job_id": rows[1]["job_id"], "status": "failed", "error_message": "out of memory"}
    rows[2]["result"] = {}
    videos, failed = clips.collect(
        PLAN, work, read=lambda ids: rows, probe=lambda path: (544, 720, 81)
    )
    assert len(videos) == 22
    assert sorted(why.split(":")[0] for why in failed.values()) == [
        "failed",
        "the job recorded no video file that still exists",
    ]
    _, failed = clips.collect(PLAN, work, read=lambda ids: rows, probe=lambda path: (544, 720, 80))
    assert len(failed) == 24
