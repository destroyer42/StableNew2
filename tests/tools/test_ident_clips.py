"""IDENT-2: the IDENT-SCREEN stage V-A harness - plan and digest, the 12 clips, the pinned pictures, the inbox batch,
collecting by job id, the blind sitting and the proposed reading rule.

Hermetic and GPU-free: synthetic pictures carry the hashes a copied plan names, a fake reader stands in for the app's
repository and a fake encoder for ffmpeg. Nothing starts or contacts ComfyUI, Forge or the app, and no local evidence is
read.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.app.batch_inbox.planning import VideoWorkflowPlanner, plan_batch
from src.app.batch_inbox.validator import parse_batch_bytes
from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.policy_warnings import CODE_VIDEO_EXPERIMENTAL
from src.video.video_eval_rating_task import apply_answers, validate_spec
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from tools.qualification.char_lib_cls1 import plan as cls1_plan
from tools.qualification.ident_screen import clips as cli
from tools.qualification.ident_screen import clips_inbox as inbox_mod
from tools.qualification.ident_screen import clips_plan as plan_mod
from tools.qualification.ident_screen import clips_rating as rating_mod

pytestmark = pytest.mark.tool_nightly

SIZE = (768, 1024)
CLIP_SIZE = (544, 720)


def _solid(path: Path, key: int, size: tuple[int, int] = SIZE) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (key % 256, (255 - key) % 256, (key * 5) % 256)).save(path)
    return plan_mod.file_sha256(path)


def _write_rows(folder: Path, rows: list[dict[str, Any]]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "results.json").write_text(json.dumps({"jobs": rows}), encoding="utf-8")


class World:
    """The two run folders rebuilt with synthetic pictures, and a copy of the plan that names their hashes."""

    def __init__(self, tmp: Path) -> None:
        self.run = tmp / "run"
        self.screen = tmp / "screen"
        self.work = tmp / "work"
        self.root = tmp / "allowed"
        self.plan = copy.deepcopy(plan_mod.load_plan())
        rows: dict[str, list[dict[str, Any]]] = {"Q1": [], "A3": []}
        folders = {"Q1": self.run, "A3": self.screen}
        for number, clip in enumerate(plan_mod.clips_of(self.plan), start=1):
            path = folders[clip.source] / "arms" / clip.source / "output" / f"{clip.cell}.png"
            self.plan["first_frames"][clip.source][clip.cell] = _solid(path, number * 17)
            rows[clip.source].append(
                {"job_id": clip.frame_job_id, "status": "completed", "path": str(path)}
            )
        # one InstantID picture was made by a retry, as in the real screen run
        retried = rows["A3"][0]
        _write_rows(self.run / "arms" / "Q1", rows["Q1"])
        _write_rows(
            self.screen / "arms" / "A3",
            [{**retried, "status": "failed", "path": ""}, *rows["A3"][1:]],
        )
        _write_rows(self.screen / "arms" / "A3" / "retry-1", [retried])
        for number, character in enumerate(self.plan["characters"]):
            path = self.run / "identity_references" / cls1_plan.reference_name(character)
            self.plan["references"][character] = _solid(path, 100 + number, (600, 800))

    def evidence(self) -> plan_mod.Evidence:
        return plan_mod.load_evidence(self.plan, self.run, self.screen)

    def argv(self, *extra: str) -> list[str]:
        return [
            *extra,
            "--workdir",
            str(self.work),
            "--run-dir",
            str(self.run),
            "--screen-dir",
            str(self.screen),
        ]


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


@pytest.fixture
def cli_world(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.setattr(cli.plan_mod, "load_plan", lambda *_args: world.plan)
    return world


# ------------------------------------------------------------------ the plan and its clips


def test_there_are_twelve_clips_and_both_sources_of_a_cell_share_seed_and_prompt() -> None:
    plan = plan_mod.load_plan()
    clips = plan_mod.clips_of(plan)

    assert len(clips) == 12 and len({c.key for c in clips}) == 12
    assert {c.character for c in clips} == {"adolin", "dalinar", "jasnah"}
    assert {c.case for c in clips} == {"c1", "c2"}
    cells: dict[str, list[plan_mod.Clip]] = {}
    for clip in clips:
        cells.setdefault(clip.cell, []).append(clip)
    for pair in cells.values():
        assert sorted(c.source for c in pair) == ["A3", "Q1"]
        assert len({(c.seed, c.prompt) for c in pair}) == 1
    assert cells["jasnah-c1"][0].seed == 7101 and cells["adolin-c2"][0].seed == 7302
    assert "profile" in plan["cases"]["c1"] and "walks toward the camera" in plan["cases"]["c2"]
    # the hand-over order is not grouped by source
    assert [c.source for c in clips] != sorted(c.source for c in clips)


def test_the_plan_runs_the_installed_a14b_workflow_and_pins_twelve_first_frames() -> None:
    plan = plan_mod.load_plan()

    assert (plan["workflow"], plan["version"]) == ("wan22_i2v_a14b_4step_full_picture_v1", "1.2.0")
    assert plan["frames"] == 81 and plan["size"] == [544, 720]
    pins = [sha for source in plan["sources"] for sha in plan["first_frames"][source].values()]
    assert len(set(pins)) == 12 and all(len(sha) == 64 for sha in pins)
    assert set(plan["references"]) == set(plan["characters"])
    assert plan["reading"]["status"] == "PROPOSAL awaiting the owner"


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p["seeds"]["adolin"].update(c1=1),
        lambda p: p["cases"].update(c2="The person waves."),
        lambda p: p["first_frames"]["Q1"].update({"adolin-c1": "0" * 64}),
        lambda p: p["references"].update(adolin="0" * 64),
    ],
)
def test_one_changed_seed_prompt_or_picture_changes_the_digest(change) -> None:
    plan = plan_mod.load_plan()
    before = plan_mod.plan_digest(plan)
    change(plan)

    assert plan_mod.plan_digest(plan) != before


def test_a_changed_stage_one_plan_is_refused(tmp_path: Path) -> None:
    block = json.loads(plan_mod.PLAN_FILE.read_text(encoding="utf-8"))
    block["base"] = {"file": str(plan_mod.PLAN_FILE.with_name("plan.json")), "digest": "0" * 64}
    copy_file = tmp_path / "clips_plan.json"
    copy_file.write_text(json.dumps(block), encoding="utf-8")

    with pytest.raises(ValueError, match="no longer has the digest"):
        plan_mod.load_plan(copy_file)


# ------------------------------------------------------------------ the pinned pictures


def test_the_pictures_are_found_including_a_retried_one_and_checked(world: World) -> None:
    evidence = world.evidence()

    assert len(evidence.frames) == 12 and set(evidence.references) == set(world.plan["characters"])


@pytest.mark.parametrize("damage", ["missing", "changed", "resized", "reference"])
def test_a_missing_changed_or_wrong_sized_picture_refuses_and_is_named(
    world: World, damage: str
) -> None:
    clip = plan_mod.clips_of(world.plan)[0]
    path = world.evidence().frames[clip.key]
    if damage == "missing":
        path.unlink()
    elif damage == "changed":
        _solid(path, 3)
    elif damage == "resized":
        world.plan["first_frames"][clip.source][clip.cell] = _solid(path, 3, (100, 100))
    else:
        path = world.evidence().references["adolin"]
        _solid(path, 3, (600, 800))

    with pytest.raises(plan_mod.SourceRefused) as refused:
        world.evidence()

    assert len(refused.value.problems) == 1
    expected = "reference of adolin" if damage == "reference" else f"first frame {clip.key}"
    assert expected in refused.value.problems[0]


# ------------------------------------------------------------------ the commands before the run


@pytest.mark.parametrize("mode", ["--dry-run", "--to-inbox"])
def test_a_wrong_digest_refuses_before_any_file_of_this_pc_is_looked_for(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    def _never(*_args: Any) -> None:
        raise AssertionError("a local file was looked for before the digest was checked")

    monkeypatch.setattr(cli.plan_mod, "load_evidence", _never)

    code = cli.main(
        [
            mode,
            "--plan-digest",
            "0" * 64,
            "--workdir",
            str(tmp_path / "work"),
            "--source-root",
            str(tmp_path),
        ]
    )

    assert code == cli.EXIT_REFUSED and "is not this plan's digest" in capsys.readouterr().out
    assert not (tmp_path / "work").exists()


def test_handing_over_needs_the_digest_and_an_allowed_root(
    cli_world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = plan_mod.plan_digest(cli_world.plan)

    assert cli.main(cli_world.argv("--to-inbox", "--source-root", str(cli_world.root))) == 1
    assert cli.main(cli_world.argv("--to-inbox", "--plan-digest", digest)) == 1
    assert "--source-root" in capsys.readouterr().out
    assert not cli_world.root.exists() and not cli_world.work.exists()


def test_the_dry_run_writes_only_a_preview_under_the_work_folder(
    cli_world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = {p for p in tmp_path.rglob("*") if p.is_file()}

    assert cli.main(cli_world.argv("--dry-run")) == cli.EXIT_OK

    out = capsys.readouterr().out
    assert plan_mod.plan_digest(cli_world.plan) in out and "12 jobs" in out
    assert "36 to 75 min" in out and "Nothing was written to the live inbox" in out
    written = {p for p in tmp_path.rglob("*") if p.is_file()} - before
    preview = cli_world.work / "inbox_preview"
    assert written and all(preview in p.parents for p in written)


def _handed_over(world: World, inbox: Path) -> Path:
    code = cli.main(
        world.argv(
            "--to-inbox",
            "--plan-digest",
            plan_mod.plan_digest(world.plan),
            "--source-root",
            str(world.root),
            "--inbox-root",
            str(inbox),
        )
    )
    assert code == cli.EXIT_OK
    (target,) = (inbox / "incoming").glob("*.batch.json")
    return target


def test_the_hand_over_is_twelve_a14b_jobs_that_the_app_accepts_and_compiles(
    cli_world: World, tmp_path: Path
) -> None:
    target = _handed_over(cli_world, tmp_path / "inbox")

    parsed = parse_batch_bytes(target.read_bytes(), source_roots=(str(cli_world.root),))
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(),
        output_dir_provider=lambda: str(tmp_path / "out"),
    )
    planned = plan_batch(parsed, {"video_workflow": VideoWorkflowPlanner(builder)})

    clips = plan_mod.clips_of(cli_world.plan)
    assert len(planned.jobs) == 12
    frames = cli_world.evidence().frames
    for job, clip, intent in zip(
        planned.jobs, clips, json.loads(target.read_text(encoding="utf-8"))["intents"], strict=True
    ):
        extra = thaw_json(
            next(s for s in job.record.stage_chain if s.stage_type == "video_workflow").extra
        )
        assert extra["frame_count"] == 81 and extra["seed"] == clip.seed
        assert Path(intent["sources"][0]).read_bytes() == frames[clip.key].read_bytes()
        assert intent["fields"]["prompt"] == clip.prompt


def test_the_batch_names_no_frame_source_and_keeps_the_key_on_this_pc(
    cli_world: World, tmp_path: Path
) -> None:
    target = _handed_over(cli_world, tmp_path / "inbox")
    batch = json.loads(target.read_text(encoding="utf-8"))

    header = json.dumps({k: v for k, v in batch.items() if k not in ("intents", "plan_digest")})
    names = [Path(intent["sources"][0]).name for intent in batch["intents"]]
    for hidden in ("q1", "a3", "qwen", "instantid", "frame source"):
        assert hidden not in header.lower().replace(batch["batch_id"], "")
    assert names == [f"start_{n:02d}.png" for n in range(1, 13)]
    assert batch["review"] == {"kind": "outputs"}  # no auto-registered, non-blind sitting
    record = json.loads((cli_world.work / "inbox.json").read_text(encoding="utf-8"))
    assert [j["key"] for j in record["jobs"]] == [c.key for c in plan_mod.clips_of(cli_world.plan)]
    assert len({j["job_id"] for j in record["jobs"]}) == 12


def test_a_second_hand_over_from_the_same_work_folder_refuses(
    cli_world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _handed_over(cli_world, tmp_path / "inbox")

    code = cli.main(
        cli_world.argv(
            "--to-inbox",
            "--plan-digest",
            plan_mod.plan_digest(cli_world.plan),
            "--source-root",
            str(cli_world.root),
            "--inbox-root",
            str(tmp_path / "inbox2"),
        )
    )

    assert code == cli.EXIT_REFUSED and "already handed over" in capsys.readouterr().out
    assert not (tmp_path / "inbox2").exists()


def test_the_owner_plan_is_carried_only_when_asked(world: World) -> None:
    plain = inbox_mod.build_batch(world.plan, [])
    owned = inbox_mod.build_batch(world.plan, [], owner_plan=True)

    assert plain["authorization"]["kind"] == "standing_idle_gpu"
    assert "accepted_warnings" not in plain
    assert owned["authorization"]["kind"] == "owner_plan"
    assert owned["accepted_warnings"] == [CODE_VIDEO_EXPERIMENTAL]
    assert owned["plan_digest"] == "sha256:" + plan_mod.plan_digest(world.plan)


# ------------------------------------------------------------------ collecting


class FakeReader:
    """Stands in for the app's repository: rows and frames by job id."""

    def __init__(self, folder: Path, overrides: dict[str, dict[str, Any]] | None = None) -> None:
        self.folder = folder
        self.overrides = overrides or {}
        self.asked: list[str] = []

    def results(self, job_ids: list[str]) -> list[dict[str, Any]]:
        self.asked = list(job_ids)
        return [
            {
                "job_id": job_id,
                "status": "completed",
                "started_at": "2026-12-12T01:00:00+00:00",
                "completed_at": "2026-12-12T01:04:00+00:00",
                "error_message": None,
                **self.overrides.get(job_id, {}),
            }
            for job_id in job_ids
        ]

    def frames(self, job_id: str) -> list[str]:
        # each job's frames are its own, so a test can tell one job's clip from another's
        folder = self.folder / hashlib.sha256(job_id.encode()).hexdigest()[:16]
        _solid(folder / "frame.png", int(folder.name[:4], 16), CLIP_SIZE)
        count = self.overrides.get(job_id, {}).get("frame_count", 81)
        return [str(folder / "frame.png")] * count


def _job_ids(world: World) -> dict[str, str]:
    record = json.loads((world.work / "inbox.json").read_text(encoding="utf-8"))
    return {j["key"]: j["job_id"] for j in record["jobs"]}


def _collected(world: World, tmp_path: Path, overrides=None) -> dict[str, Any]:
    reader = FakeReader(tmp_path / "frames", overrides)
    return inbox_mod.collect(world.plan, work=world.work, reader=reader)


def test_results_are_read_back_by_job_id(cli_world: World, tmp_path: Path) -> None:
    _handed_over(cli_world, tmp_path / "inbox")
    ids = _job_ids(cli_world)

    result = _collected(cli_world, tmp_path)

    assert {key: item["job_id"] for key, item in result["jobs"].items()} == ids
    assert all(item["ok"] and item["minutes"] == 4 for item in result["jobs"].values())
    for key, item in result["jobs"].items():
        assert hashlib.sha256(ids[key].encode()).hexdigest()[:16] in item["frames"][-1]
    assert inbox_mod.load_records(cli_world.work) == result


def test_collecting_refuses_while_a_job_is_not_finished(cli_world: World, tmp_path: Path) -> None:
    _handed_over(cli_world, tmp_path / "inbox")
    first, second = list(_job_ids(cli_world).values())[:2]

    with pytest.raises(inbox_mod.HandoverRefused, match="2 of 12"):
        _collected(
            cli_world, tmp_path, {first: {"status": "running"}, second: {"status": "queued"}}
        )

    assert not (cli_world.work / "records.json").exists()


def test_a_failed_or_short_clip_is_named_and_the_rest_are_kept(
    cli_world: World, tmp_path: Path
) -> None:
    _handed_over(cli_world, tmp_path / "inbox")
    ids = _job_ids(cli_world)
    (first_key, first), (second_key, second) = list(ids.items())[:2]

    jobs = _collected(
        cli_world,
        tmp_path,
        {
            first: {"status": "failed", "error_message": "out of memory"},
            second: {"frame_count": 40},
        },
    )["jobs"]

    assert "out of memory" in jobs[first_key]["problems"][0]
    assert "40 frames" in jobs[second_key]["problems"][0]
    assert sum(item["ok"] for item in jobs.values()) == 10


def test_the_collect_command_needs_the_jobs_database(
    cli_world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(cli_world.argv("--collect")) == cli.EXIT_REFUSED
    assert "--jobs-db" in capsys.readouterr().out


# ------------------------------------------------------------------ the blind sitting


def _built(world: World, tmp_path: Path, overrides=None) -> tuple[dict[str, Any], list[str]]:
    _handed_over(world, tmp_path / "inbox")
    records = _collected(world, tmp_path, overrides)
    encoded: list[str] = []

    def _fake_encode(frames: list[Path], out: Path, fps: int) -> None:
        assert fps == 16 and len(frames) == 81
        encoded.append(out.stem)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(Path(frames[0]).read_bytes())

    built = rating_mod.build_sitting(
        world.plan, records, world.evidence(), world.work, encode=_fake_encode
    )
    return built, encoded


def test_the_sitting_is_twelve_items_with_three_questions_and_passes_validation(
    cli_world: World, tmp_path: Path
) -> None:
    built, _encoded = _built(cli_world, tmp_path)

    spec = json.loads(Path(built["spec"]).read_text(encoding="utf-8"))
    validate_spec(spec)
    assert built["items"] == 12 and built["left_out"] == []
    assert [c["criterion_id"] for c in spec["criteria"]] == ["same_end", "same_throughout", "keep"]
    assert [o["value"] for o in spec["criteria"][0]["options"]] == ["yes", "partly", "no"]
    assert [o["value"] for o in spec["criteria"][2]["options"]] == ["yes", "no"]


def test_each_item_is_the_reference_beside_that_clips_last_frame_and_that_clip(
    cli_world: World, tmp_path: Path
) -> None:
    built, _encoded = _built(cli_world, tmp_path)
    sitting = cli_world.work / "sitting"
    key = json.loads((sitting / "same_person_key.json").read_text(encoding="utf-8"))["key"]
    records = inbox_mod.load_records(cli_world.work)["jobs"]
    references = cli_world.evidence().references

    for item in json.loads(Path(built["spec"]).read_text(encoding="utf-8"))["items"]:
        clip_key = key[item["item_id"]]["case_id"]
        last = Path(records[clip_key]["frames"][-1])
        assert (sitting / item["clips"][0]["path"]).read_bytes() == last.read_bytes()
        with Image.open(sitting / item["reference"]) as picture, Image.open(last) as frame:
            assert picture.info == {}
            assert picture.crop((picture.width - 544, 0, picture.width, 720)).tobytes() == (
                frame.convert("RGB").tobytes()
            )
            with Image.open(references[clip_key.split("-")[1]]) as reference:
                assert picture.getpixel((5, 5)) == reference.convert("RGB").getpixel((5, 5))


def test_nothing_the_phone_receives_says_which_frame_source_made_a_clip(
    cli_world: World, tmp_path: Path
) -> None:
    built, encoded = _built(cli_world, tmp_path)
    spec = json.loads(Path(built["spec"]).read_text(encoding="utf-8"))

    sent = json.dumps({k: v for k, v in spec.items() if k not in ("root", "created_at")}).lower()
    for hidden in ("q1", "a3", "qwen", "instantid", "adolin", "dalinar", "jasnah"):
        assert hidden not in sent
    assert [item["item_id"] for item in spec["items"]] == [f"s{n:02d}" for n in range(1, 13)]
    sitting = cli_world.work / "sitting"
    assert sorted(p.name for p in (sitting / "clips").iterdir()) == [
        f"s{n:02d}.mp4" for n in range(1, 13)
    ]
    assert sorted(p.name for p in (sitting / "sources").iterdir()) == [
        f"s{n:02d}.png" for n in range(1, 13)
    ]
    # the movie takes its file name as its clip name, so those names carry no source either
    assert sorted(encoded) == [f"clip_{n:02d}" for n in range(1, 13)]
    # shuffled: the items are not in the hand-over order
    key = json.loads((sitting / "same_person_key.json").read_text(encoding="utf-8"))["key"]
    order = [key[item["item_id"]]["case_id"] for item in spec["items"]]
    assert order != [c.key for c in plan_mod.clips_of(cli_world.plan)]


def test_a_sitting_is_never_rebuilt_and_a_failed_clip_is_left_out(
    cli_world: World, tmp_path: Path
) -> None:
    _handed_over(cli_world, tmp_path / "inbox")
    key, job_id = next(iter(_job_ids(cli_world).items()))
    records = _collected(cli_world, tmp_path, {job_id: {"status": "failed"}})

    def _encode(frames: list[Path], out: Path, fps: int) -> None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"movie")

    args = (cli_world.plan, records, cli_world.evidence(), cli_world.work)
    built = rating_mod.build_sitting(*args, encode=_encode)

    assert built["items"] == 11 and built["left_out"] == [key]
    with pytest.raises(rating_mod.SittingRefused, match="never rebuilt"):
        rating_mod.build_sitting(*args, encode=_encode)


# ------------------------------------------------------------------ the reading


def _answers(plan, end_yes: dict[str, int], answered: int = 6) -> list[tuple[str, dict[str, str]]]:
    rows = []
    seen = dict.fromkeys(plan["sources"], 0)
    for clip in plan_mod.clips_of(plan):
        seen[clip.source] += 1
        if seen[clip.source] > answered:
            continue
        good = seen[clip.source] <= end_yes[clip.source]
        rows.append(
            (
                clip.key,
                {
                    "same_end": "yes" if good else "partly",
                    "same_throughout": "yes" if good else "no",
                    "keep": "yes" if good else "no",
                },
            )
        )
    return rows


def _first_frames(plan, value: str = "yes") -> dict[str, str]:
    return {clip.frame_job_id: value for clip in plan_mod.clips_of(plan)}


@pytest.mark.parametrize(
    ("pick", "other", "outcome"),
    [
        (6, 6, "holds"),
        (5, 5, "holds"),
        (5, 4, "holds"),
        (4, 3, "does not hold"),
        (5, 6, "does not hold"),
    ],
)
def test_the_proposed_rule_wants_five_of_six_and_not_below_the_other_source(
    pick: int, other: int, outcome: str
) -> None:
    plan = plan_mod.load_plan()

    reading = rating_mod.read_answers(
        plan, _answers(plan, {"Q1": pick, "A3": other}), _first_frames(plan)
    )

    assert reading.outcome == outcome
    tally = reading.tallies["Q1"]
    assert (tally.answered, tally.end["yes"], tally.end["partly"]) == (6, pick, 6 - pick)
    assert tally.throughout["yes"] == pick and tally.keep_yes == pick
    assert tally.drift == 6 - pick


def test_drift_counts_only_first_frames_the_owner_said_yes_to() -> None:
    plan = plan_mod.load_plan()

    reading = rating_mod.read_answers(
        plan, _answers(plan, {"Q1": 6, "A3": 6}), _first_frames(plan, "partly")
    )

    assert reading.tallies["Q1"].drift == -6


def test_an_unfinished_sitting_reads_as_incomplete() -> None:
    plan = plan_mod.load_plan()

    reading = rating_mod.read_answers(
        plan, _answers(plan, {"Q1": 5, "A3": 5}, answered=5), _first_frames(plan)
    )

    assert reading.outcome == "incomplete" and "Q1 5 of 6" in reading.reason


def test_the_verdict_command_reads_the_answers_the_app_writes(
    cli_world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    built, _encoded = _built(cli_world, tmp_path)
    assert cli.main(cli_world.argv("--verdict")) == cli.EXIT_REFUSED  # not rated yet
    spec = validate_spec(json.loads(Path(built["spec"]).read_text(encoding="utf-8")))
    values = {"same_end": "yes", "same_throughout": "partly", "keep": "yes"}
    apply_answers(
        spec,
        [{"item_id": f"s{n:02d}", "clip_id": "A", "values": dict(values)} for n in range(1, 13)],
    )
    stage_one = cli_world.run / "sittings"
    clips = plan_mod.clips_of(cli_world.plan)
    stage_key = {f"s{n:02d}": {"job_id": c.frame_job_id} for n, c in enumerate(clips, start=1)}
    (stage_one / "ident-screen" / "answers").mkdir(parents=True)
    (stage_one / "ident-screen.key.json").write_text(
        json.dumps({"key": stage_key}), encoding="utf-8"
    )
    (stage_one / "ident-screen" / "answers" / "ident-screen.json").write_text(
        json.dumps(
            {"answers": [{"item_id": i, "values": {"same_person": "yes"}} for i in stage_key]}
        ),
        encoding="utf-8",
    )
    capsys.readouterr()

    assert cli.main(cli_world.argv("--verdict")) == cli.EXIT_OK

    out = capsys.readouterr().out
    assert "Q1: answered 6; end Yes/Partly/No 6/0/0; throughout 0/6/0; keep 6; drift 0" in out
    assert "PROPOSAL awaiting the owner" in out and "holds" in out


def test_registration_lands_in_the_rating_folder_and_never_rebuilds(
    cli_world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _built(cli_world, tmp_path)
    folder = tmp_path / "rating_tasks"

    code = cli.main(
        cli_world.argv("--build-sittings", "--register", "--rating-folder", str(folder))
    )

    assert code == cli.EXIT_OK and "registered" in capsys.readouterr().out
    assert list(folder.rglob("*.json"))
