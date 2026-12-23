from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from tools.qualification.bernini_trial.run import Layout, RunStopped
from tools.qualification.bernini_trial.sittings import SittingRefused
from tools.qualification.magref_screen import __main__ as cli
from tools.qualification.magref_screen import screen
from tools.qualification.wan_move import run as wan_run

pytestmark = pytest.mark.tool_nightly


def _plan(tmp_path: Path) -> dict:
    pictures = []
    for name in ("kaladin_full", "jasnah_portrait"):
        image = tmp_path / f"{name}.png"
        Image.new("RGB", (300, 500), "red").save(image)
        parent = tmp_path / f"{name}_parent.mp4"
        parent.write_bytes(b"today")
        pictures.append(
            {
                "id": name,
                "image": str(image),
                "image_sha256": name * 3,
                "parent": str(parent),
                "parent_sha256": "x",
                "seed": 7,
                "prompt": f"{name} walks",
                "size": list(screen.SIZE),
            }
        )
    return {
        "schema": screen.PLAN_SCHEMA,
        "negative_prompt": "blurry",
        "models": [],
        "models_root": str(tmp_path / "models"),
        "pictures": pictures,
        "clips": [
            {"clip_id": f"{p['id']}__{arm}", "arm": arm, "picture": p["id"], "seed": 7}
            for p in pictures
            for arm in (screen.ARM_MAGREF, screen.ARM_TODAY)
        ],
        "run": {"clip_limit_minutes": 1},
        "sitting": {"seed": 1, "task_id": screen.TASK_ID},
    }


def test_graph_has_no_placeholders_and_binds_the_case(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    clip = screen.clips_of(plan, screen.ARM_MAGREF)[0]
    graph, _ = screen.build_graph(plan, clip)
    text = json.dumps(graph)
    assert "{{" not in text
    assert graph["10"]["inputs"]["length"] == 81
    assert graph["10"]["inputs"]["width"] == 480 and graph["10"]["inputs"]["height"] == 832
    assert graph["11"]["inputs"]["seed"] == 7
    assert graph["8"]["inputs"]["text"] == "kaladin_full walks"
    assert graph["9"]["inputs"]["text"] == "blurry"
    assert graph["13"]["inputs"]["filename_prefix"].endswith(clip.clip_id)


def test_digest_changes_with_the_plan(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    other = json.loads(json.dumps(plan))
    other["pictures"][0]["seed"] = 8
    assert screen.plan_digest(plan) != screen.plan_digest(other)
    assert screen.plan_digest(plan) == screen.plan_digest(json.loads(json.dumps(plan)))


def test_prepare_inputs_writes_a_canvas_of_the_target_size(tmp_path: Path) -> None:
    plan, layout = _plan(tmp_path), Layout(tmp_path / "run")
    screen.prepare_inputs(plan, layout)
    for entry in plan["pictures"]:
        with Image.open(layout.inputs / screen.prepared_name(entry)) as canvas:
            assert canvas.size == screen.SIZE


def test_sitting_is_blind_and_keyed(tmp_path: Path, monkeypatch) -> None:
    # Presentation-only test: the real v1 protocol is refused by the separate precheck tests.
    monkeypatch.setattr(screen, "precheck", lambda plan, results: [])
    plan = _plan(tmp_path)
    rows = []
    for clip in screen.clips_of(plan, screen.ARM_MAGREF):
        path = tmp_path / f"{clip.clip_id}.mp4"
        path.write_bytes(b"magref")
        rows.append({"clip_id": clip.clip_id, "status": "completed", "path": str(path)})
    copied: list[tuple[Path, Path]] = []
    info = screen.build_sitting(
        plan,
        {"rows": rows},
        tmp_path / "sitting",
        tmp_path / "keys",
        encode=lambda src, dst: (copied.append((src, dst)), dst.write_bytes(src.read_bytes())),
    )
    assert info["items"] == 2 and len(copied) == 4
    spec = json.loads((tmp_path / "sitting" / "rating_set.json").read_text(encoding="utf-8"))
    shown = json.dumps({k: v for k, v in spec.items() if k != "root"}).lower()
    assert "magref" not in shown and "today" not in shown
    key = json.loads((tmp_path / "keys" / "key.json").read_text(encoding="utf-8"))["key"]
    assert all(sorted([v["A"], v["B"]]) == ["magref", "today"] for v in key.values())
    with pytest.raises(SittingRefused):
        screen.build_sitting(plan, {"rows": rows}, tmp_path / "sitting", tmp_path / "keys")


def test_sitting_refuses_without_any_magref_clip(tmp_path: Path) -> None:
    with pytest.raises(SittingRefused):
        screen.build_sitting(_plan(tmp_path), {"rows": []}, tmp_path / "s", tmp_path / "k")


@pytest.mark.parametrize("existing", [False, True])
def test_asymmetric_driver_refuses_and_preserves_the_captured_evidence(
    tmp_path: Path, monkeypatch, capsys, existing: bool
) -> None:
    plan, layout = _plan(tmp_path), Layout(tmp_path / "run")
    layout.root.mkdir()
    results = {
        "plan_digest": screen.plan_digest(plan),
        "rows": [
            {"clip_id": c.clip_id, "status": "completed"}
            for c in screen.clips_of(plan, screen.ARM_MAGREF)
        ],
    }
    assert (
        len(screen.precheck(plan, results)) == 1
    )  # no comment field is needed to find the confound
    with pytest.raises(SittingRefused, match="driver video"):
        screen.build_sitting(plan, results, layout.root / "sitting", layout.root / "keys")
    assert not (layout.root / "sitting").exists()
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    layout.results.write_text(json.dumps(results), encoding="utf-8")
    if existing:
        (layout.root / "sitting" / "answers").mkdir(parents=True)
        for name in ("sitting/rating_set.json", "sitting/answers/answers.json", "keys/key.json"):
            target = layout.root / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(b"existing evidence")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    def forbidden(*_args, **_kwargs):
        pytest.fail("refused runs must not build, clear or register a sitting")

    monkeypatch.setattr(screen, "build_sitting", forbidden)
    monkeypatch.setattr(screen, "clear_copy", forbidden)
    monkeypatch.setattr(cli, "register", forbidden)
    assert cli.main(["sitting", "--root", str(tmp_path), "--register"]) == 2
    assert "driver video" in capsys.readouterr().out
    assert "driver video" in (layout.root / "precheck" / "report.md").read_text(encoding="utf-8")
    assert cli.main(["report", "--root", str(tmp_path)]) == 0
    assert all(p.read_bytes() == data for p, data in before.items())
    assert (layout.root / "sitting").exists() == existing


def test_run_clips_stops_on_a_failed_clip_and_restores_the_runner(
    tmp_path: Path, monkeypatch
) -> None:
    plan, layout = _plan(tmp_path), Layout(tmp_path / "run")
    layout.root.mkdir(parents=True)
    original = wan_run.plan_mod
    seen = []

    class Client:
        def get_object_info(self) -> dict:
            return {}

    class Runtime:
        pid = 1
        stopped = False

        def start(self) -> str:
            return "http://x"

        def stop(self) -> None:
            self.stopped = True

    def fake_run_clip(client, plan_, layout_, clip, **_kw):
        seen.append(clip.clip_id)
        assert wan_run.plan_mod.picture_of(plan_, clip.picture)["id"] == clip.picture
        return {"status": "failed", "error": "boom", "wall_seconds": 1, "peaks": {}}

    monkeypatch.setattr(wan_run, "run_clip", fake_run_clip)
    monkeypatch.setattr(screen, "graph_problems", lambda graph, info: [])
    runtime = Runtime()
    with pytest.raises(RunStopped, match="boom"):
        screen.run_clips(
            plan, layout, runtime, client_factory=lambda url: Client(), log=lambda _m: None
        )
    assert seen == ["kaladin_full__magref"]
    assert runtime.stopped and wan_run.plan_mod is original
