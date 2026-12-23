"""CNET-POSE-QUAL: the pose library, the plan, the offline compile, the guarded and held submit, collect, scoring, sittings, verdict.

Hermetic and GPU-free: the pose detector and the map provider are fakes, the checkpoint-family evidence is injected, the
pictures are drawn flat colours and the executor is replaced by a fake. The compile runs through the real PromptPack builder.
Nothing starts or contacts Forge, ComfyUI, the queue control or the app.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.conditioning import pose_draw
from src.conditioning.reference_map.contracts import MethodIdentity
from src.conditioning.reference_map.providers import Produced
from src.conditioning.reference_map.service import ReferenceMapService
from src.video.video_eval_rating_task import apply_answers, load_rating_specs
from tools.qualification.cnet_pose import __main__ as cli
from tools.qualification.cnet_pose import collect as collect_mod
from tools.qualification.cnet_pose import compile as compile_mod
from tools.qualification.cnet_pose import library as lib_mod
from tools.qualification.cnet_pose import plan as plan_mod
from tools.qualification.cnet_pose import run as run_mod
from tools.qualification.cnet_pose import score as score_mod
from tools.qualification.cnet_pose import verdict

pytestmark = pytest.mark.tool_nightly

_SDXL = CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())
FAMILY = {"family_lookup": lambda _name: _SDXL, "header_probe": lambda _name: _SDXL}
MODEL = "thibaud_xl_openpose"

#: An upright, whole-body skeleton as fractions of the frame, in OpenPose-18 order (the neck is derived by the code under test).
STANDING = (
    (0.50, 0.12), (0.50, 0.20), (0.42, 0.20), (0.38, 0.33), (0.36, 0.45), (0.58, 0.20),
    (0.62, 0.33), (0.64, 0.45), (0.45, 0.50), (0.45, 0.70), (0.45, 0.90), (0.55, 0.50),
    (0.55, 0.70), (0.55, 0.90), (0.48, 0.10), (0.52, 0.10), (0.45, 0.11), (0.55, 0.11),
)  # fmt: skip


def _person(width: int, height: int, *, shift: float = 0.0, drop: tuple[int, ...] = ()) -> Any:
    """A DWPose-shaped person (133 COCO-WholeBody points) standing as ``STANDING`` does in a ``width`` x ``height`` frame."""

    points = np.zeros((133, 2))
    scores = np.zeros(133)
    for body_index, coco in enumerate(lib_mod.OPENPOSE_FROM_COCO):
        if body_index == 1:
            continue  # the neck is not a COCO point; body18 derives it from the shoulders
        fx, fy = STANDING[body_index]
        points[coco] = ((fx + shift) * width, fy * height)
        scores[coco] = 0.0 if body_index in drop else 0.95
    return SimpleNamespace(points=points, scores=scores, detection_score=0.95)


def _detector(people_per_image: Any) -> Any:
    def detect(images: Any) -> Any:
        return SimpleNamespace(people=[people_per_image(np.asarray(image)) for image in images])

    return detect


def _one_standing(image: np.ndarray) -> tuple[Any, ...]:
    return (_person(image.shape[1], image.shape[0]),)


class FakeProvider:
    def modality(self) -> str:
        return "openpose"

    def availability(self) -> tuple[str, ...]:
        return ()

    def produce(self, source: Any, context: Any) -> Produced:
        rgb = np.asarray(source.rgb, dtype=np.uint8)
        return Produced(np.ascontiguousarray(255 - rgb), MethodIdentity("fake-openpose", 1, {}))


def _service() -> ReferenceMapService:
    return ReferenceMapService(
        registry_factory=lambda: SimpleNamespace(webui_root=None),
        providers={"openpose": FakeProvider()},
    )


@pytest.fixture(autouse=True)
def _forge_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    for target in (
        "src.image_backends.image_backend_types.configured_image_backend_id",
        "src.pipeline.reprocess_builder.configured_image_backend_id",
    ):
        try:
            monkeypatch.setattr(target, lambda: "forge_webui")
        except AttributeError:
            pass


def _pictures(folder: Path) -> Path:
    """An output tree with whole-body pictures at both picture-made sizes and pictures of other sizes."""

    for number, size in enumerate([(832, 1216)] * 3 + [(1024, 1024)] * 2 + [(640, 640)]):
        path = folder / "2026-01-01" / f"p{number}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", size, (10 + number, 20, 30)).save(path)
    skipped = folder / "video-frames" / "x.png"
    skipped.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (832, 1216), (1, 1, 1)).save(skipped)
    return folder


@pytest.fixture(scope="module")
def library(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    """The library built the way ``--library`` builds it: 22 drawn maps and the maps made from (fake-detected) pictures."""

    base = tmp_path_factory.mktemp("cnp")
    root = base / "webui" / "models" / "OpenPose"
    entries = lib_mod.build_drawn(root)
    pictures = _pictures(base / "output")
    entries += lib_mod.build_from_images(
        root, pictures, detector=_detector(_one_standing), service=_service()
    )
    lib_mod.mark_qual(entries)
    return SimpleNamespace(base=base, root=root, entries=entries, pictures=pictures)


def _args(**kw: Any) -> Any:
    base = {
        "root": "",
        "library": False,
        "plan": False,
        "submit": False,
        "held": False,
        "collect": False,
        "score": False,
        "build_sitting": False,
        "verdict": False,
        "approved_plan_sha256": "",
        "jobs_db": "",
        "output_root": "",
        "no_images": False,
        "register": False,
        "rating_folder": "",
    }
    return SimpleNamespace(**{**base, **kw})


def _study(library: SimpleNamespace, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.json").write_text(
        json.dumps({"maps": library.entries}, indent=1), encoding="utf-8"
    )
    return folder


def _injected(library: SimpleNamespace, **extra: Any) -> dict[str, Any]:
    return {"models": [MODEL], "library_root": library.root, **FAMILY, **extra}


# ------------------------------------------------------------------ the library


def test_the_drawn_maps_are_what_make_pose_set_draws_at_the_right_canvas(
    library: SimpleNamespace,
) -> None:
    drawn = [e for e in library.entries if e["kind"] == "drawn"]

    assert len(drawn) == 22 == len({e["map_id"] for e in drawn})
    assert {(e["width"], e["height"]) for e in drawn} == set(lib_mod.SIZES)
    assert lib_mod.check_canvas(library.entries) == []
    for entry in drawn:
        assert entry["identity"].startswith("poseset-qual/poseset-qual-")
        assert (library.root / entry["identity"]).is_file()
    stand = next(e for e in drawn if e["map_id"] == "d-stand-832x1216")
    expected = pose_draw.draw("stand", 0, 0, (832, 1216))
    with Image.open(library.root / stand["identity"]) as saved:
        assert saved.size == (832, 1216)
        assert np.array_equal(np.asarray(saved.convert("RGB")), np.asarray(expected.convert("RGB")))


def test_the_gpu_run_uses_six_bodies_a_square_drawing_and_the_picture_maps(
    library: SimpleNamespace,
) -> None:
    chosen = lib_mod.qual_maps(library.entries)

    assert [e["kind"] for e in chosen].count("drawn") == 7
    assert [e["kind"] for e in chosen].count("image") == 3
    assert {(e["width"], e["height"]) for e in chosen} == {(832, 1216), (1024, 1024)}
    assert all(e["map_id"].startswith("d-") for e in chosen if e["kind"] == "drawn")


def test_the_picture_made_maps_record_counts_not_the_pictures(library: SimpleNamespace) -> None:
    index = lib_mod.write_index(library.root, library.entries)
    text = index.read_text(encoding="utf-8")
    made = [e for e in lib_mod.read_index(index) if e["kind"] == "image"]

    assert [e["map_id"] for e in made] == [
        "i-832x1216-01",
        "i-832x1216-02",
        "i-1024x1024-01",
    ]
    assert "2026-01-01" not in text and '.png"' in text  # no source path, only library files
    assert all(len(e["keypoints"]) == 18 for e in made)
    skipped_video_frame = list(lib_mod.candidate_pictures(library.pictures, (832, 1216), 99))
    assert len(skipped_video_frame) == 3 and all("video" not in str(p) for p in skipped_video_frame)


def test_a_whole_body_person_is_picked_and_a_cut_off_or_crowded_picture_is_not() -> None:
    whole = _person(832, 1216)
    assert lib_mod.is_full_body(whole, 832, 1216)
    assert not lib_mod.is_full_body(_person(832, 1216, drop=(10, 13)), 832, 1216)  # no ankles
    assert not lib_mod.is_full_body(_person(832, 1216, shift=0.6), 832, 1216)  # outside the frame
    assert not lib_mod.is_full_body(whole, 832, 3000)  # too small in the frame


def test_only_a_picture_with_exactly_one_confident_person_is_picked(tmp_path: Path) -> None:
    paths = []
    for number in range(4):
        path = tmp_path / f"{number}.png"
        Image.new("RGB", (832, 1216)).save(path)
        paths.append(path)
    weak = SimpleNamespace(**{**vars(_person(832, 1216)), "detection_score": 0.2})
    crowds = iter([(), (_person(832, 1216), _person(832, 1216)), (weak,), (_person(832, 1216),)])

    chosen = lib_mod.pick_full_body(
        paths,
        2,
        detector=lambda images: SimpleNamespace(people=[next(crowds) for _ in images]),
        batch=1,
    )

    assert [p for p, _person_found in chosen] == [paths[3]]


# ------------------------------------------------------------------ the plan


def _maps(library: SimpleNamespace) -> list[plan_mod.PoseMap]:
    return cli._plan_maps(library.entries)


def test_the_plan_runs_each_map_seed_with_its_arms_together_and_warms_up_first(
    library: SimpleNamespace,
) -> None:
    maps = _maps(library)
    jobs = plan_mod.jobs(maps, [MODEL])

    assert len(maps) == 10 and len(jobs) == 1 + 10 * 2 * 4 == len({j.job_id for j in jobs})
    assert jobs[0].warmup and jobs[0].job_id == "cnp-warmup" and jobs[0].strength == 1.0
    real = jobs[1:]
    assert [j.arm for j in real[:4]] == [
        "none",
        f"{MODEL.replace('_', '')}-060",
        f"{MODEL.replace('_', '')}-080",
        f"{MODEL.replace('_', '')}-100",
    ]
    assert len({j.seed for j in real[:4]}) == 1  # the same seed and prompt in every arm
    assert len({j.prompt for j in real[:4]}) == 1
    assert real[0].seed != real[4].seed  # the second seed of the same map differs
    assert {j.size for j in real} == {(832, 1216), (1024, 1024)}


def test_with_two_models_there_are_seven_arms_and_the_plan_digest_follows_the_prompts(
    library: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    maps = _maps(library)

    assert len(plan_mod.arms(["a", "b"])) == 7
    first = plan_mod.digest_of(plan_mod.plan_document(maps, [MODEL]))
    assert first == plan_mod.digest_of(plan_mod.plan_document(maps, [MODEL]))
    monkeypatch.setattr(plan_mod, "PROMPTS", ("a different prompt",))
    assert plan_mod.digest_of(plan_mod.plan_document(maps, [MODEL])) != first


# ------------------------------------------------------------------ scoring


def _reference(entry: dict[str, Any]) -> Any:
    return score_mod.reference_points(entry)


def test_a_picture_that_follows_the_skeleton_scores_one_and_one_that_does_not_scores_less() -> None:
    entry = {"keypoints": [[x * 100, y * 100, 1.0] for x, y in STANDING]}
    ref = _reference(entry)
    exact = SimpleNamespace(**vars(_person(100, 100)))
    far = _person(100, 100, shift=0.35)
    neck_mismatch = score_mod.score_people(ref, [exact])

    assert neck_mismatch["pck"] >= 0.94 and neck_mismatch["found"] == 18
    assert score_mod.score_people(ref, [far])["pck"] < 0.2


def test_the_best_matching_person_is_scored_and_no_person_scores_zero() -> None:
    entry = {"keypoints": [[x * 100, y * 100, 1.0] for x, y in STANDING]}
    ref = _reference(entry)
    best = score_mod.score_people(ref, [_person(100, 100, shift=0.4), _person(100, 100)])

    assert best["people"] == 2 and best["pck"] >= 0.94
    empty = score_mod.score_people(ref, [])
    assert (empty["found"], empty["pck"], empty["people"]) == (0, 0.0, 0)
    assert score_mod.summarize([empty, best])["no_person"] == 1


# ------------------------------------------------------------------ compile


@pytest.fixture(scope="module")
def world(library: SimpleNamespace) -> SimpleNamespace:
    study = _study(library, library.base / "study")
    workspace = compile_mod.prepare_workspace(study)
    entries = lib_mod.qual_maps(library.entries)
    staged = compile_mod.stage_maps(workspace, library.root, entries)
    jobs = plan_mod.jobs(_maps(library), [MODEL])
    pairs = compile_mod.compile_all(workspace, jobs, staged, **FAMILY)
    return SimpleNamespace(workspace=workspace, maps=staged, jobs=jobs, pairs=pairs)


def test_the_jobs_compile_to_the_plan_through_the_product_path(world: SimpleNamespace) -> None:
    assert [j.job_id for j, _r in world.pairs] == [j.job_id for j in world.jobs]
    for job, record in world.pairs:
        assert record.job_id == job.job_id and record.seed == job.seed
        assert [record.width, record.height] == [job.width, job.height]
        units = compile_mod._frozen_units(record)
        if job.strength is None:
            assert units == []
        else:
            (unit,) = units
            assert (unit["modality"], unit["model"], unit["weight"]) == (
                "openpose",
                MODEL,
                job.strength,
            )
            assert unit["preprocessor"] == "None"
            assert unit["asset_sha256"] == world.maps[job.map_id].sha256


def test_a_record_that_differs_from_the_plan_is_refused(world: SimpleNamespace) -> None:
    by_id = {job.job_id: (job, record) for job, record in world.pairs}
    strong_job, strong_record = by_id[f"cnp-d-stand-832x1216-s1-{plan_mod.arm_id(MODEL, 1.0)}"]
    weak_job = by_id[f"cnp-d-stand-832x1216-s1-{plan_mod.arm_id(MODEL, 0.6)}"][0]

    assert compile_mod.verify_record(strong_job, strong_record, world.maps) == []
    problems = compile_mod.verify_record(weak_job, strong_record, world.maps)
    assert any("job id" in p for p in problems) and any("unit 1" in p for p in problems)


def test_a_library_file_that_changed_since_the_index_is_refused(
    library: SimpleNamespace, tmp_path: Path
) -> None:
    workspace = compile_mod.prepare_workspace(tmp_path / "w")
    entries = [dict(e) for e in lib_mod.qual_maps(library.entries)]
    entries[0]["sha256"] = "0" * 64

    with pytest.raises(compile_mod.CompileRefused, match="index hash"):
        compile_mod.stage_maps(workspace, library.root, entries)


def test_the_approved_digest_does_not_depend_on_the_folder(
    library: SimpleNamespace, world: SimpleNamespace, tmp_path: Path
) -> None:
    other = compile_mod.prepare_workspace(_study(library, tmp_path / "elsewhere"))
    staged = compile_mod.stage_maps(other, library.root, lib_mod.qual_maps(library.entries))
    pairs = compile_mod.compile_all(other, world.jobs, staged, **FAMILY)
    document = plan_mod.plan_document(_maps(library), [MODEL])

    assert compile_mod.approved_digest(pairs, document) == compile_mod.approved_digest(
        world.pairs, document
    )


def test_the_plan_command_prints_the_digest(
    library: SimpleNamespace, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    study = _study(library, tmp_path / "s")

    code = cli.plan_command(_args(root=str(study), plan=True), **_injected(library))

    out = capsys.readouterr().out
    assert code == 0 and "= 81 jobs" in out and "10 maps x 2 seeds x 4 arms" in out
    digest = json.loads((study / "plan.json").read_text(encoding="utf-8"))["approved_plan_sha256"]
    assert f"--approved-plan-sha256 {digest}" in out


def test_the_plan_stops_without_an_installed_model(
    library: SimpleNamespace,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study = _study(library, tmp_path / "s")
    monkeypatch.setattr(cli, "installed_models", lambda _registry=None: [])

    code = cli.plan_command(
        _args(root=str(study), plan=True), **{**_injected(library), "models": None}
    )

    assert code == cli.EXIT_COMPILE
    assert "no installed SDXL OpenPose ControlNet model" in capsys.readouterr().out


# ------------------------------------------------------------------ submit


class _Executor:
    def __init__(self) -> None:
        self.called = False

    def __call__(self, workspace: Any, pairs: Any, descriptions: Any, **kw: Any) -> Any:
        self.called = True
        rows = [{"job_id": j.job_id, "status": "completed"} for j, _r in pairs]
        return run_mod.ArmRun("cnp", rows, True)


def _quiet() -> run_mod.Guards:
    return run_mod.Guards(app_running=lambda: False, forge_listening=lambda: None)


@pytest.fixture(scope="module")
def approved(library: SimpleNamespace, tmp_path_factory: pytest.TempPathFactory) -> str:
    study = _study(library, tmp_path_factory.mktemp("approved") / "s")
    cli.plan_command(_args(root=str(study), plan=True), **_injected(library))
    return json.loads((study / "plan.json").read_text(encoding="utf-8"))["approved_plan_sha256"]


def _submit(library: SimpleNamespace, root: Path, digest: str, **kw: Any) -> int:
    _study(library, root)
    return cli.submit_command(
        _args(root=str(root), submit=True, approved_plan_sha256=digest, held=kw.pop("held", False)),
        guards=kw.pop("guards", _quiet()),
        backend_check=lambda: None,
        **_injected(library),
        **kw,
    )


def test_submit_refuses_without_the_digest_or_with_another(
    library: SimpleNamespace, approved: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    executor = _Executor()

    assert _submit(library, tmp_path / "s", "", executor=executor) == cli.EXIT_REFUSED
    assert _submit(library, tmp_path / "s", "0" * 64, executor=executor) == cli.EXIT_REFUSED
    assert not executor.called
    assert "is required" in capsys.readouterr().out and approved


def test_submit_refuses_while_the_app_or_a_forge_is_up(
    library: SimpleNamespace, approved: str, tmp_path: Path
) -> None:
    executor = _Executor()
    app = run_mod.Guards(app_running=lambda: True, forge_listening=lambda: None)
    forge = run_mod.Guards(
        app_running=lambda: False, forge_listening=lambda: "http://127.0.0.1:7860"
    )

    assert _submit(library, tmp_path / "s", approved, guards=app, executor=executor) == 3
    assert _submit(library, tmp_path / "s", approved, guards=forge, executor=executor) == 3
    assert not executor.called


def test_submit_with_the_approved_digest_runs_once(
    library: SimpleNamespace, approved: str, tmp_path: Path
) -> None:
    executor = _Executor()

    assert _submit(library, tmp_path / "s", approved, executor=executor) == cli.EXIT_OK
    assert executor.called
    (tmp_path / "s" / "run").mkdir(exist_ok=True)
    (tmp_path / "s" / "run" / "submitted.json").write_text("{}", encoding="utf-8")
    again = _Executor()
    assert _submit(library, tmp_path / "s", approved, executor=again) == cli.EXIT_REFUSED
    assert not again.called


def test_submit_reports_pictures_that_did_not_complete(
    library: SimpleNamespace, approved: str, tmp_path: Path
) -> None:
    def failing(workspace: Any, pairs: Any, descriptions: Any, **kw: Any) -> Any:
        rows = [
            {"job_id": j.job_id, "status": "failed" if j.strength else "completed"}
            for j, _r in pairs
        ]
        return run_mod.ArmRun("cnp", rows, True)

    assert _submit(library, tmp_path / "s", approved, executor=failing) == cli.EXIT_INCOMPLETE


def test_a_lost_device_stops_the_run(
    library: SimpleNamespace, approved: str, tmp_path: Path
) -> None:
    def lost(workspace: Any, pairs: Any, descriptions: Any, **kw: Any) -> Any:
        return SimpleNamespace(rows=[], device_lost=True)

    assert _submit(library, tmp_path / "s", approved, executor=lost) == cli.EXIT_STOPPED


# ------------------------------------------------------------------ the held mode


def test_the_held_mode_needs_a_paused_queue_with_nothing_running() -> None:
    run_mod.require_held({"paused": True, "running": None})
    for status, why in (
        ({}, "could not be read"),
        ({"paused": False, "running": None}, "not paused"),
        ({"paused": True, "running": "job-1"}, "is running"),
    ):
        with pytest.raises(run_mod.RunRefused, match=why):
            run_mod.require_held(status)


def test_the_held_guards_wait_for_the_apps_forge_to_stop_and_never_adopt_it() -> None:
    clock = {"now": 0.0}
    listening = iter(["http://127.0.0.1:7860"] * 3 + [None])

    guards = run_mod.held_guards(
        status=lambda: {"paused": True, "running": None},
        forge_listening=lambda: next(listening),
        wait_seconds=100.0,
        sleep=lambda seconds: clock.__setitem__("now", clock["now"] + seconds),
        clock=lambda: clock["now"],
    )
    guards.check()
    assert clock["now"] == 30.0

    never = run_mod.held_guards(
        status=lambda: {"paused": True, "running": None},
        forge_listening=lambda: "http://127.0.0.1:7860",
        wait_seconds=25.0,
        sleep=lambda seconds: clock.__setitem__("now", clock["now"] + seconds),
        clock=lambda: clock["now"],
    )
    with pytest.raises(run_mod.RunRefused, match="never adopts"):
        never.check()


def test_a_held_submit_refuses_when_the_queue_is_not_held(
    library: SimpleNamespace, approved: str, tmp_path: Path
) -> None:
    executor = _Executor()
    guards = run_mod.held_guards(
        status=lambda: {"paused": False, "running": None}, forge_listening=lambda: None
    )

    assert (
        _submit(library, tmp_path / "s", approved, held=True, guards=guards, executor=executor) == 3
    )
    assert not executor.called


def test_a_held_submit_with_the_queue_held_runs(
    library: SimpleNamespace, approved: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    executor = _Executor()
    guards = run_mod.held_guards(
        status=lambda: {"paused": True, "running": None}, forge_listening=lambda: None
    )
    monkeypatch.setattr(run_mod, "held_session", lambda: SimpleNamespace(shutdown=lambda: None))

    assert (
        _submit(library, tmp_path / "s", approved, held=True, guards=guards, executor=executor) == 0
    )
    assert executor.called


# ------------------------------------------------------------------ collect, score, sittings, verdict


def _picture(path: Path, size: tuple[int, int], shade: int) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (shade, 40, 40)).save(path)
    return str(path)


def _reader(
    tmp_path: Path,
    jobs: list[plan_mod.Job],
    *,
    fail_controlnet: bool = False,
    same_as_control: bool = False,
    evidence: bool = True,
    wrong_size: bool = False,
) -> Any:
    by_id = {j.job_id: j for j in jobs}

    def read(_db: Path, ids: list[str]) -> list[dict[str, Any]]:
        rows = []
        for number, job_id in enumerate(ids):
            job = by_id[job_id]
            if fail_controlnet and job.strength is not None:
                rows.append(
                    {"job_id": job_id, "status": "failed", "error_message": "ControlNet refused"}
                )
                continue
            twin_shade = 5 + (number - (number % 4)) % 200
            shade = twin_shade if same_as_control else (5 + number) % 250
            result: dict[str, Any] = {
                "artifact": {
                    "primary_path": _picture(
                        tmp_path / "out" / f"{job_id}.png",
                        (64, 96) if wrong_size else job.size,
                        shade,
                    )
                }
            }
            if evidence and job.strength is not None:
                result["metadata"] = {"controlnet_units": {"applied": True, "units": 1}}
            rows.append(
                {"job_id": job_id, "status": "completed", "error_message": None, "result": result}
            )
        return rows

    return read


def _collected_study(
    library: SimpleNamespace, tmp_path: Path, **reader: Any
) -> tuple[Path, dict[str, Any]]:
    study = _study(library, tmp_path / "s")
    workspace = compile_mod.prepare_workspace(study)
    jobs = plan_mod.jobs(_maps(library), [MODEL])
    (study / "plan.json").write_text(json.dumps({"models": [MODEL]}), encoding="utf-8")
    db = workspace.run_dir / "state" / "jobs.sqlite3"
    db.parent.mkdir(parents=True, exist_ok=True)
    db.write_bytes(b"")
    document = collect_mod.collect(workspace, jobs, reader=_reader(tmp_path, jobs, **reader))
    return study, document


def test_collect_keeps_the_pictures_and_the_evidence_and_leaves_the_warmup_out_of_the_counts(
    library: SimpleNamespace, tmp_path: Path
) -> None:
    study, document = _collected_study(library, tmp_path)

    assert (document["completed"], document["not_completed"]) == (80, 0)
    assert (study / "pictures" / "cnp-warmup.png").is_file()
    by_id = {j["job_id"]: j for j in document["jobs"]}
    strong = by_id[f"cnp-d-stand-832x1216-s1-{plan_mod.arm_id(MODEL, 1.0)}"]
    assert strong["controlnet_evidence"] == {"applied": True, "units": 1}
    assert by_id["cnp-d-stand-832x1216-s1-none"]["controlnet_evidence"] is None
    assert document["notes"] == []


def test_collect_notes_a_picture_that_is_not_the_planned_size(
    library: SimpleNamespace, tmp_path: Path
) -> None:
    _study_dir, document = _collected_study(library, tmp_path, wrong_size=True)

    assert any("picture is [64, 96]" in n for n in document["notes"])


def test_collect_says_so_when_the_unit_was_not_applied(
    library: SimpleNamespace, tmp_path: Path
) -> None:
    _study_dir, document = _collected_study(library, tmp_path, same_as_control=True, evidence=False)

    assert any("identical to its no-ControlNet picture" in n for n in document["notes"])
    assert any("without any ControlNet evidence" in n for n in document["notes"])


def test_collect_reports_a_broken_controlnet_path(
    library: SimpleNamespace, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    study = _study(library, tmp_path / "s")
    workspace = compile_mod.prepare_workspace(study)
    jobs = plan_mod.jobs(_maps(library), [MODEL])
    (study / "plan.json").write_text(json.dumps({"models": [MODEL]}), encoding="utf-8")
    (workspace.run_dir / "state").mkdir(parents=True, exist_ok=True)
    (workspace.run_dir / "state" / "jobs.sqlite3").write_bytes(b"")

    code = cli.collect_command(
        _args(root=str(study), collect=True),
        reader=_reader(tmp_path, jobs, fail_controlnet=True),
    )

    out = capsys.readouterr().out
    assert code == cli.EXIT_INCOMPLETE
    assert "every ControlNet job failed" in out and "ControlNet refused" in out


def test_collect_without_a_run_is_refused(tmp_path: Path) -> None:
    study = tmp_path / "none"
    study.mkdir()
    (study / "index.json").write_text(json.dumps({"maps": []}), encoding="utf-8")
    (study / "plan.json").write_text(json.dumps({"models": [MODEL]}), encoding="utf-8")

    assert cli.collect_command(_args(root=str(study), collect=True)) == cli.EXIT_REFUSED


def test_score_reads_each_picture_against_its_own_map(
    library: SimpleNamespace, tmp_path: Path
) -> None:
    study, document = _collected_study(library, tmp_path)
    found = _detector(_one_standing)

    code = cli.score_command(_args(root=str(study), score=True), detector=found)

    scores = json.loads((study / "scores.json").read_text(encoding="utf-8"))
    assert code == 0 and "cnp-warmup" not in scores["rows"] and len(scores["rows"]) == 80
    made = [r for k, r in scores["rows"].items() if "-i-832x1216-01-" in k]
    assert made and all(
        r["pck"] == 1.0 for r in made
    )  # the fake picture has the very skeleton the map was made from


def test_two_blind_sittings_register_and_the_answers_unblind(
    library: SimpleNamespace, tmp_path: Path
) -> None:
    study, _document = _collected_study(library, tmp_path)
    rating = tmp_path / "ratings"

    code = cli.sitting_command(
        _args(root=str(study), build_sitting=True, register=True, rating_folder=str(rating)),
        library_root=library.root,
    )

    assert code == 0
    found = load_rating_specs(rating)
    assert [(spec.task_id, error) for _p, spec, error in found] == [
        ("cnp-sdxl-openpose-01", ""),
        ("cnp-sdxl-openpose-02", ""),
        ("cnp-sdxl-openpose-03", ""),
    ]
    assert [len(spec.items) for _p, spec, _e in found] == [
        14,
        14,
        12,
    ]  # 10 maps x 4 arms, first seed only
    for _path, spec, _error in found:
        ids = [item["item_id"] for item in spec.items]
        assert ids == sorted(ids)
        text = json.dumps(spec.data).lower()
        assert MODEL.replace("_", "") not in text and "none" not in text and "060" not in text
        for item in spec.items:
            assert (study / item["reference"]).is_file()
            assert (study / item["clips"][0]["path"]).is_file()
            with Image.open(study / item["reference"]) as shown:
                assert shown.size == (512, 512)
    keys = [
        json.loads(p.read_text("utf-8")) for p in sorted((study / "sittings").glob("*.key.json"))
    ]
    assert sum(len(k["items"]) for k in keys) == 40
    assert (
        cli.sitting_command(_args(root=str(study), build_sitting=True), library_root=library.root)
        == cli.EXIT_REFUSED
    )  # built once

    def values(item_key: dict[str, Any]) -> dict[str, str]:
        strong = item_key["strength"] == 1.0
        return {"pose": "yes" if strong else "no", "quality": "4"}

    for (_path, spec, _error), key in zip(found, keys, strict=True):
        apply_answers(
            spec,
            [
                {"item_id": item, "clip_id": clip, "values": values(key["items"][item])}
                for item, clip in spec.units()
            ],
        )
    cli.score_command(_args(root=str(study), score=True), detector=_detector(_one_standing))
    rows, waiting = verdict.read_rows(compile_mod.Workspace(study))

    assert len(rows) == 40 and waiting == []
    assert cli.verdict_command(_args(root=str(study), verdict=True)) == 0
    result = json.loads((study / "verdict.json").read_text(encoding="utf-8"))
    assert result["verdicts"][MODEL]["verdict"] == "pass"
    assert result["arms"]["none"]["failed"] == 0


def test_there_is_nothing_to_rate_without_a_collected_picture(tmp_path: Path) -> None:
    assert (
        cli.sitting_command(_args(root=str(tmp_path / "none"), build_sitting=True))
        == cli.EXIT_REFUSED
    )


def _arm(model: str | None, strength: float | None, yes: int, rated: int, quality: float) -> dict:
    return {
        "model": model, "strength": strength, "jobs": rated, "completed": rated, "failed": 0,
        "mean_seconds": 10.0, "rated": rated, "yes": yes, "partly": 0, "no": rated - yes,
        "mean_quality": quality,
        "score_seed1": {"mean_pck": 0.5}, "score_seed2": {"mean_pck": 0.5},
    }  # fmt: skip


@pytest.mark.parametrize(
    ("control_yes", "strong_yes", "strong_quality", "expected"),
    [
        (0, 9, 4.0, "pass"),
        (0, 5, 4.0, "fail"),  # the pose is kept on 5 of 10 only
        (0, 9, 2.5, "fail"),  # the pose is kept, quality fell by 1.5
        (4, 9, 4.0, "inconclusive"),  # the prompts alone give the pose
    ],
)
def test_the_pass_rule(
    control_yes: int, strong_yes: int, strong_quality: float, expected: str
) -> None:
    arms = {
        "none": _arm(None, None, control_yes, 10, 4.0),
        "m-060": _arm("m", 0.6, 3, 10, 4.0),
        "m-100": _arm("m", 1.0, strong_yes, 10, strong_quality),
    }

    assert verdict.judge(arms)["m"]["verdict"] == expected


def test_an_unrated_model_is_incomplete_not_a_pass() -> None:
    arms = {
        "none": _arm(None, None, 0, 10, 4.0),
        "m-100": {**_arm("m", 1.0, 0, 0, 0.0), "mean_quality": None},
    }

    assert verdict.judge(arms)["m"]["verdict"] == "incomplete"
