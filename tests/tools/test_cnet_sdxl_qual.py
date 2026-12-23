"""CNET-SDXL-QUAL: the plan, the offline compile, the guarded submit, collect, the blind sittings and the verdict.

Hermetic and GPU-free: the map providers are fakes (no OpenCV, no depth model), the checkpoint-family evidence is injected and
the executor is replaced by a fake. The compile runs through the real PromptPack builder. Nothing starts or contacts Forge,
ComfyUI or the app.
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
from src.conditioning.reference_map.contracts import MethodIdentity
from src.conditioning.reference_map.providers import Produced
from src.conditioning.reference_map.service import ReferenceMapService
from src.video.video_eval_rating_task import apply_answers, load_rating_specs
from tools.qualification.cnet_sdxl import __main__ as cli
from tools.qualification.cnet_sdxl import collect as collect_mod
from tools.qualification.cnet_sdxl import compile as compile_mod
from tools.qualification.cnet_sdxl import plan as plan_mod
from tools.qualification.cnet_sdxl import references, verdict
from tools.qualification.cnet_sdxl import run as run_mod

pytestmark = pytest.mark.tool_nightly

_SDXL = CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())
FAMILY = {"family_lookup": lambda _name: _SDXL, "header_probe": lambda _name: _SDXL}


class FakeProvider:
    """A map provider that needs no model: a deterministic picture derived from the source pixels."""

    def __init__(self, modality: str) -> None:
        self.modality = modality

    def availability(self) -> tuple[str, ...]:
        return ()

    def produce(self, source: Any, context: Any) -> Produced:
        rgb = np.asarray(source.rgb, dtype=np.uint8)
        flip = rgb[::-1] if self.modality == "canny" else 255 - rgb
        return Produced(np.ascontiguousarray(flip), MethodIdentity(f"fake-{self.modality}", 1, {}))


def _service() -> ReferenceMapService:
    return ReferenceMapService(
        registry_factory=lambda: SimpleNamespace(webui_root=None),
        providers={"canny": FakeProvider("canny"), "depth": FakeProvider("depth")},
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


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    root = tmp_path_factory.mktemp("cnq")
    workspace = compile_mod.prepare_workspace(root / "study")
    maps = compile_mod.make_maps(workspace, _service())
    pairs = compile_mod.compile_all(workspace, maps, **FAMILY)
    return SimpleNamespace(workspace=workspace, maps=maps, pairs=pairs)


def _args(**kw: Any) -> Any:
    base = {
        "root": "",
        "plan": False,
        "submit": False,
        "collect": False,
        "build_sitting": False,
        "verdict": False,
        "approved_plan_sha256": "",
        "jobs_db": "",
        "register": False,
        "rating_folder": "",
    }
    return SimpleNamespace(**{**base, **kw})


# ------------------------------------------------------------------ the plan


def test_the_plan_is_24_jobs_with_one_seed_per_reference_and_control() -> None:
    jobs = plan_mod.jobs()

    assert len(jobs) == 24 == len({j.job_id for j in jobs})
    for reference in plan_mod.REFERENCES:
        seeds = {}
        for control in plan_mod.CONTROLS:
            group = [j for j in jobs if (j.reference, j.control) == (reference, control)]
            assert [j.arm for j in group] == [
                "A0",
                "A5",
                "A9",
            ]  # the arms are next to each other in run order
            assert len({j.seed for j in group}) == 1
            seeds[control] = group[0].seed
        assert seeds["canny"] != seeds["depth"]  # the two no-ControlNet pictures differ
    assert [j.weight for j in jobs[:3]] == [None, 0.5, 0.9]


def test_the_plan_digest_is_stable_and_covers_the_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    first = plan_mod.plan_digest()
    assert first == plan_mod.plan_digest()
    changed = dict(plan_mod.REFERENCES)
    changed["room"] = ("room interior", "something else")
    monkeypatch.setattr(plan_mod, "REFERENCES", changed)
    assert plan_mod.plan_digest() != first


def test_the_references_are_1024_square_and_drawn_the_same_every_time(tmp_path: Path) -> None:
    for reference in plan_mod.REFERENCES:
        a = references.draw_reference(reference, tmp_path / "a" / f"{reference}.png")
        b = references.draw_reference(reference, tmp_path / "b" / f"{reference}.png")
        assert a.read_bytes() == b.read_bytes()
        with Image.open(a) as image:
            assert image.size == (1024, 1024) and image.mode == "RGB"


# ------------------------------------------------------------------ compile


def test_the_24_jobs_compile_to_the_plan_through_the_product_path(world: SimpleNamespace) -> None:
    assert [j.job_id for j, _r in world.pairs] == [j.job_id for j in plan_mod.jobs()]
    for job, record in world.pairs:
        assert record.job_id == job.job_id and record.seed == job.seed
        units = compile_mod._frozen_units(record)
        if job.weight is None:
            assert units == []
        else:
            (unit,) = units
            assert (unit["modality"], unit["model"], unit["weight"]) == (
                plan_mod.CONTROLS[job.control][0],
                plan_mod.CONTROLS[job.control][1],
                job.weight,
            )
            assert unit["preprocessor"] == "None"
            assert unit["asset_sha256"] == world.maps[(job.reference, job.control)].sha256


def test_the_approved_digest_does_not_depend_on_the_folder(
    world: SimpleNamespace, tmp_path: Path
) -> None:
    other = compile_mod.prepare_workspace(tmp_path / "elsewhere")
    maps = compile_mod.make_maps(other, _service())
    pairs = compile_mod.compile_all(other, maps, **FAMILY)

    assert compile_mod.approved_digest(pairs) == compile_mod.approved_digest(world.pairs)


def test_a_record_that_differs_from_the_plan_is_refused(world: SimpleNamespace) -> None:
    by_id = {job.job_id: (job, record) for job, record in world.pairs}
    strong_job, strong_record = by_id["cnq-room-canny-a9"]
    weak_job = by_id["cnq-room-canny-a5"][0]

    assert compile_mod.verify_record(strong_job, strong_record, world.maps) == []
    problems = compile_mod.verify_record(weak_job, strong_record, world.maps)
    assert any("job id" in p for p in problems) and any("weight" in p for p in problems)


def test_the_plan_command_prints_the_digest_and_saves_the_maps(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.plan_command(
        _args(root=str(tmp_path / "s"), plan=True), service=_service(), **FAMILY
    )

    out = capsys.readouterr().out
    assert code == 0 and "= 24 jobs" in out
    digest = json.loads((tmp_path / "s" / "plan.json").read_text(encoding="utf-8"))[
        "approved_plan_sha256"
    ]
    assert f"--approved-plan-sha256 {digest}" in out
    assert len(json.loads((tmp_path / "s" / "maps.json").read_text(encoding="utf-8"))) == 8


# ------------------------------------------------------------------ submit


class _Executor:
    def __init__(self) -> None:
        self.called = False

    def __call__(self, workspace: Any, pairs: Any, descriptions: Any, **kw: Any) -> Any:
        self.called = True
        rows = [{"job_id": j.job_id, "status": "completed"} for j, _r in pairs]
        return run_mod.ArmRun("cnq", rows, True)


def _quiet() -> run_mod.Guards:
    return run_mod.Guards(app_running=lambda: False, forge_listening=lambda: None)


def _submit(root: Path, digest: str, **kw: Any) -> int:
    return cli.submit_command(
        _args(root=str(root), submit=True, approved_plan_sha256=digest),
        guards=kw.pop("guards", _quiet()),
        backend_check=lambda: None,
        service=_service(),
        **FAMILY,
        **kw,
    )


def _approved(tmp_path: Path) -> str:
    cli.plan_command(_args(root=str(tmp_path / "s"), plan=True), service=_service(), **FAMILY)
    return json.loads((tmp_path / "s" / "plan.json").read_text(encoding="utf-8"))[
        "approved_plan_sha256"
    ]


def test_submit_refuses_without_the_digest_or_with_another(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = _approved(tmp_path)
    executor = _Executor()

    assert _submit(tmp_path / "s", "", executor=executor) == cli.EXIT_REFUSED
    assert _submit(tmp_path / "s", "0" * 64, executor=executor) == cli.EXIT_REFUSED
    assert not executor.called
    assert "is required" in capsys.readouterr().out and digest


def test_submit_refuses_while_the_app_or_a_forge_is_up(tmp_path: Path) -> None:
    digest = _approved(tmp_path)
    executor = _Executor()

    app = run_mod.Guards(app_running=lambda: True, forge_listening=lambda: None)
    forge = run_mod.Guards(
        app_running=lambda: False, forge_listening=lambda: "http://127.0.0.1:7860"
    )
    assert _submit(tmp_path / "s", digest, guards=app, executor=executor) == cli.EXIT_GUARD
    assert _submit(tmp_path / "s", digest, guards=forge, executor=executor) == cli.EXIT_GUARD
    assert not executor.called


def test_submit_with_the_approved_digest_runs_once(tmp_path: Path) -> None:
    digest = _approved(tmp_path)
    executor = _Executor()

    assert _submit(tmp_path / "s", digest, executor=executor) == cli.EXIT_OK and executor.called

    (tmp_path / "s" / "run").mkdir(exist_ok=True)
    (tmp_path / "s" / "run" / "submitted.json").write_text("{}", encoding="utf-8")
    again = _Executor()
    assert _submit(tmp_path / "s", digest, executor=again) == cli.EXIT_REFUSED and not again.called


def test_submit_reports_pictures_that_did_not_complete(tmp_path: Path) -> None:
    digest = _approved(tmp_path)

    def failing(workspace: Any, pairs: Any, descriptions: Any, **kw: Any) -> Any:
        rows = [
            {"job_id": j.job_id, "status": "failed" if j.weight else "completed"} for j, _r in pairs
        ]
        return run_mod.ArmRun("cnq", rows, True)

    assert _submit(tmp_path / "s", digest, executor=failing) == cli.EXIT_INCOMPLETE


# ------------------------------------------------------------------ collect


def _picture(path: Path, shade: int) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), (shade, shade, shade)).save(path)
    return str(path)


def _reader(
    tmp_path: Path,
    *,
    fail_controlnet: bool = False,
    same_as_a0: bool = False,
    evidence: bool = True,
) -> Any:
    def read(_db: Path, ids: list[str]) -> list[dict[str, Any]]:
        rows = []
        for number, job_id in enumerate(ids):
            job = next(j for j in plan_mod.jobs() if j.job_id == job_id)
            if fail_controlnet and job.weight is not None:
                rows.append(
                    {"job_id": job_id, "status": "failed", "error_message": "ControlNet refused"}
                )
                continue
            shade = 10 + number if not (same_as_a0 and job.arm == "A9") else 10 + number - 2
            result: dict[str, Any] = {
                "artifact": {"primary_path": _picture(tmp_path / "out" / f"{job_id}.png", shade)}
            }
            if evidence and job.weight is not None:
                result["metadata"] = {"controlnet_units": {"applied": True, "units": 1}}
            rows.append(
                {"job_id": job_id, "status": "completed", "error_message": None, "result": result}
            )
        return rows

    return read


def _db(tmp_path: Path) -> Path:
    path = tmp_path / "s" / "run" / "state" / "jobs.sqlite3"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    return path


def test_collect_keeps_the_pictures_and_the_evidence(tmp_path: Path) -> None:
    workspace = compile_mod.Workspace(tmp_path / "s")
    _db(tmp_path)

    document = collect_mod.collect(workspace, reader=_reader(tmp_path))

    assert (document["completed"], document["not_completed"], document["notes"]) == (24, 0, [])
    assert (tmp_path / "s" / "pictures" / "cnq-room-canny-a9.png").is_file()
    by_id = {j["job_id"]: j for j in document["jobs"]}
    assert by_id["cnq-room-canny-a9"]["controlnet_evidence"] == {"applied": True, "units": 1}
    assert by_id["cnq-room-canny-a0"]["controlnet_evidence"] is None


def test_collect_says_so_when_the_unit_was_not_applied(tmp_path: Path) -> None:
    workspace = compile_mod.Workspace(tmp_path / "s")
    _db(tmp_path)

    document = collect_mod.collect(
        workspace, reader=_reader(tmp_path, same_as_a0=True, evidence=False)
    )

    assert any("identical to its no-ControlNet picture" in n for n in document["notes"])
    assert any("without any ControlNet evidence" in n for n in document["notes"])


def test_collect_reports_a_broken_controlnet_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _db(tmp_path)

    code = cli.collect_command(
        _args(root=str(tmp_path / "s"), collect=True),
        reader=_reader(tmp_path, fail_controlnet=True),
    )

    out = capsys.readouterr().out
    assert (
        code == cli.EXIT_INCOMPLETE
        and "every ControlNet job failed" in out
        and "ControlNet refused" in out
    )


def test_collect_without_a_run_is_refused(tmp_path: Path) -> None:
    assert cli.collect_command(_args(root=str(tmp_path / "none"), collect=True)) == cli.EXIT_REFUSED


# ------------------------------------------------------------------ sittings and verdict


def _collected(world: SimpleNamespace, tmp_path: Path) -> Path:
    """Collect into the world's own folder, so the maps and references are where the sittings look for them."""

    cli._save_maps(world.workspace, world.maps)
    db = world.workspace.run_dir / "state" / "jobs.sqlite3"
    db.parent.mkdir(parents=True, exist_ok=True)
    db.write_bytes(b"")
    collect_mod.collect(world.workspace, reader=_reader(tmp_path))
    return world.workspace.root


def test_two_blind_sittings_of_twelve_register_and_unblind(
    world: SimpleNamespace, tmp_path: Path
) -> None:
    root = _collected(world, tmp_path)
    rating = tmp_path / "ratings"

    code = cli.sitting_command(
        _args(root=str(root), build_sitting=True, register=True, rating_folder=str(rating))
    )

    assert code == 0
    found = load_rating_specs(rating)
    assert [(spec.task_id, error) for _p, spec, error in found] == [
        ("cnq-sdxl-controlnet-01", ""),
        ("cnq-sdxl-controlnet-02", ""),
    ]
    for _path, spec, _error in found:
        assert len(spec.items) == 12
        ids = [item["item_id"] for item in spec.items]
        assert ids == sorted(ids)
        text = json.dumps(spec.data)
        assert "a9" not in text.lower() and "weight" not in text and "A0" not in text  # blind
        for item in spec.items:
            assert (root / item["reference"]).is_file() and (
                root / item["clips"][0]["path"]
            ).is_file()
            with Image.open(root / item["reference"]) as shown:
                assert shown.size == (1024, 512)
    keys = [
        json.loads(p.read_text("utf-8")) for p in sorted((root / "sittings").glob("*.key.json"))
    ]
    assert sum(len(k["items"]) for k in keys) == 24
    assert (
        cli.sitting_command(_args(root=str(root), build_sitting=True)) == cli.EXIT_REFUSED
    )  # built once

    def values(item_key: dict[str, Any]) -> dict[str, str]:
        strong = item_key["arm"] == "A9"
        return {"layout": "yes" if strong else "no", "quality": "4"}

    for (_path, spec, _error), key in zip(found, keys, strict=True):
        apply_answers(
            spec,
            [
                {"item_id": item, "clip_id": clip, "values": values(key["items"][item])}
                for item, clip in spec.units()
            ],
        )
    rows, waiting = verdict.read_rows(world.workspace)
    result = verdict.judge(rows)

    assert len(rows) == 24 and waiting == []
    assert {c: body["verdict"] for c, body in result["controls"].items()} == {
        "canny": "pass",
        "depth": "pass",
    }
    assert cli.verdict_command(_args(root=str(root), verdict=True)) == 0
    assert (root / "verdict.json").is_file()


def test_there_is_nothing_to_rate_without_a_collected_picture(tmp_path: Path) -> None:
    assert (
        cli.sitting_command(_args(root=str(tmp_path / "none"), build_sitting=True))
        == cli.EXIT_REFUSED
    )


def _rows(per_arm: dict[str, tuple[int, float]]) -> list[dict[str, Any]]:
    """``arm -> (references rated "yes", mean quality)``, for both controls."""

    rows = []
    for control in plan_mod.CONTROLS:
        for arm, (yes, quality) in per_arm.items():
            for number, reference in enumerate(plan_mod.REFERENCES):
                rows.append(
                    {"control": control, "arm": arm, "reference": reference,
                     "layout": "yes" if number < yes else "no", "quality": str(quality)}
                )  # fmt: skip
    return rows


@pytest.mark.parametrize(
    ("per_arm", "expected"),
    [
        ({"A0": (0, 4), "A5": (2, 4), "A9": (4, 4)}, "pass"),
        ({"A0": (1, 4), "A5": (2, 4), "A9": (2, 4)}, "fail"),  # keeps the layout on 2 of 4 only
        ({"A0": (1, 4), "A5": (2, 3), "A9": (4, 2)}, "fail"),  # layout kept, quality fell by 2
        ({"A0": (3, 4), "A5": (3, 4), "A9": (4, 4)}, "inconclusive"),  # the prompts are too weak
    ],
)
def test_the_pass_rule(per_arm: dict[str, tuple[int, float]], expected: str) -> None:
    result = verdict.judge(_rows(per_arm))

    assert {body["verdict"] for body in result["controls"].values()} == {expected}


def test_an_unrated_arm_is_incomplete_not_a_pass() -> None:
    rows = [r for r in _rows({"A0": (0, 4), "A5": (2, 4), "A9": (4, 4)}) if r["arm"] != "A9"]

    assert {b["verdict"] for b in verdict.judge(rows)["controls"].values()} == {"incomplete"}
