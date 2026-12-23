"""LIM-IMAGE harness (``tools/qualification/zimage_img2img``): planning, refusals and the blind sheet.

Hermetic: synthetic pictures, real reprocess builder and admission checks. Nothing contacts Forge or a GPU.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

from src.pipeline.policy_warnings import CODE_IMAGE_MODE_UNQUALIFIED
from src.video.video_eval_rating_task import load_rating_specs
from tools.qualification.zimage_img2img import __main__ as cli
from tools.qualification.zimage_img2img import plan, sittings
from tools.qualification.zimage_img2img.plan import Study, init_study

pytestmark = pytest.mark.tool_nightly


@pytest.fixture(autouse=True)
def _forge(monkeypatch):
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )


def _study(tmp_path: Path) -> Study:
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    Image.new("RGB", (512, 512), (10, 20, 30)).save(a)
    Image.new("RGB", (520, 600), (30, 20, 10)).save(b)
    return init_study(
        tmp_path / "study", source_a=a, source_b=b, prompt_a="a teapot", prompt_b="a cat"
    )


def test_plan_is_22_jobs_in_the_stated_cells(tmp_path, capsys):
    study = _study(tmp_path)

    assert cli.main(["plan", "--root", str(study.root)]) == 0
    out = json.loads(capsys.readouterr().out)

    assert out["dry"] and out["jobs"] == 22 and len(out["plan_sha256"]) == 64
    rows = out["plan"]
    assert (
        sum(r["file"] == "fp8" for r in rows) == 11 and sum(r["file"] == "bf16" for r in rows) == 11
    )
    plain = [r for r in rows if r["stages"] == ["img2img"]]
    assert len(plain) == 20
    for file in ("fp8", "bf16"):
        for source in "AB":
            got = sorted(r["denoise"] for r in plain if r["file"] == file and r["source"] == source)
            assert got == [0.3, 0.45, 0.6, 0.75, 0.9]
    chain = [r for r in rows if r["stages"] == ["img2img", "adetailer"]]
    assert {(r["file"], r["source"], r["denoise"]) for r in chain} == {
        ("fp8", "A", 0.6),
        ("bf16", "A", 0.6),
    }
    assert len({r["cell"] for r in rows}) == 22
    assert all(r["seed"] == plan.SEED for r in rows)


def test_plan_names_warnings_and_the_size_swap(tmp_path, capsys):
    study = _study(tmp_path)
    cli.main(["plan", "--root", str(study.root)])
    rows = json.loads(capsys.readouterr().out)["plan"]

    assert all(CODE_IMAGE_MODE_UNQUALIFIED in r["expected_warnings"] for r in rows)
    a = next(r for r in rows if r["source"] == "A")
    b = next(r for r in rows if r["source"] == "B")
    assert a["run_size"] == [512, 512] and not any(
        "size" in n.lower() and "->" in n for n in a["expected_notices"]
    )
    assert b["run_size"] == [528, 608] and any("520x600" in n for n in b["expected_notices"])
    assert len({r["source_sha256"] for r in rows}) == 2


def test_the_digest_is_stable_and_changes_with_a_source(tmp_path, capsys):
    study = _study(tmp_path)
    cli.main(["plan", "--root", str(study.root)])
    first = json.loads(capsys.readouterr().out)["plan_sha256"]
    cli.main(["plan", "--root", str(study.root)])
    assert json.loads(capsys.readouterr().out)["plan_sha256"] == first


def test_missing_or_changed_source_refuses(tmp_path, capsys):
    study = _study(tmp_path)
    path = study.source_path("B")
    Image.new("RGB", (520, 600), (1, 2, 3)).save(path)
    assert cli.main(["plan", "--root", str(study.root)]) == 1
    assert "changed since init" in capsys.readouterr().err
    path.unlink()
    assert cli.main(["plan", "--root", str(study.root)]) == 1
    assert "missing" in capsys.readouterr().err


def test_init_refuses_bad_sources(tmp_path):
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    Image.new("RGB", (512, 512)).save(a)
    Image.new("RGB", (512, 512)).save(b)
    with pytest.raises(ValueError, match="multiple of 16"):
        init_study(tmp_path / "s1", source_a=a, source_b=b, prompt_a="x", prompt_b="y")
    with pytest.raises(ValueError, match="does not exist"):
        init_study(
            tmp_path / "s2", source_a=a, source_b=tmp_path / "no.png", prompt_a="x", prompt_b="y"
        )
    with pytest.raises(ValueError, match="recorded prompt"):
        init_study(tmp_path / "s3", source_a=a, source_b=b, prompt_a="", prompt_b="y")


def test_run_refuses_without_digest_match_or_pcie_and_never_executes(tmp_path, capsys):
    study = _study(tmp_path)
    calls = []

    def executor(*args):
        calls.append(args)
        return []

    root = ["--root", str(study.root), "--file", "fp8"]
    assert cli.main(["run", *root], executor=executor) == 0  # no digest: plan only
    digest = json.loads(capsys.readouterr().out)["plan_sha256"]
    assert cli.main(["run", *root, "--approved-plan-sha256", "0" * 64], executor=executor) == 1
    assert "does not match" in capsys.readouterr().err
    assert cli.main(["run", *root, "--approved-plan-sha256", digest], executor=executor) == 1
    assert "x16" in capsys.readouterr().err
    assert calls == []

    ok = cli.main(
        ["run", *root, "--approved-plan-sha256", digest, "--pcie-x16-confirmed"], executor=executor
    )
    assert ok == 0 and len(calls) == 1
    group = calls[0][2]
    assert len(group) == 11 and {cell.file for cell, _ in group} == {"fp8"}


def _fake_results(study: Study, count: int = 22) -> list[dict]:
    rows = []
    for index, cell in enumerate(plan.all_cells()[:count]):
        target = study.root / "fake" / f"{cell.cell_id}.png"
        target.parent.mkdir(exist_ok=True)
        meta = PngImagePlugin.PngInfo()
        meta.add_text("parameters", f"denoising_strength: {cell.denoise}, model: {cell.file}")
        Image.new("RGB", (64, 64), (index * 10 % 255, 5, 5)).save(target, pnginfo=meta)
        rows.append(
            {
                "job_id": cell.job_id,
                "cell": cell.cell_id,
                "file": cell.file,
                "source": cell.source,
                "denoise": cell.denoise,
                "stages": cell.stages,
                "status": "completed",
                "path": str(target),
            }
        )
    return rows


def test_blind_sheet_hides_labels_and_splits_into_two_sittings(tmp_path):
    study = _study(tmp_path)
    folder = tmp_path / "ratings"
    registered = sittings.register(study, _fake_results(study), folder)

    assert len(registered) == 2
    specs = [spec for _path, spec, _err in load_rating_specs(folder)]
    items = [item for spec in specs for item in spec.data["items"]]
    assert len(items) == 22 and all(len(spec.data["items"]) <= 11 for spec in specs)
    text = "".join(Path(p).read_text(encoding="utf-8") for p, _s, _e in load_rating_specs(folder))
    for label in ("fp8", "bf16", "d30", "d75", "denoise", "limimg-fp8", "img2img", "adetailer"):
        assert label not in text, label
    ids = [item["item_id"] for item in items]
    expected_order = [cell.cell_id for cell in plan.all_cells()]
    shown = [
        next(
            k["cell"]
            for s in sittings.keys(study).values()
            for i, k in s["items"].items()
            if i == item_id
        )
        for item_id in ids
    ]
    assert shown != expected_order  # shuffled, not in plan order
    for item_id in ids:
        with Image.open(study.root / f"results/{item_id}.png") as shown_picture:
            assert not shown_picture.info.get("parameters")  # metadata stripped
    key_text = "".join(
        (study.root / "sittings" / f"{t}.key.json").read_text(encoding="utf-8") for t in registered
    )
    assert "fp8" in key_text  # the key, outside the sitting, keeps the labels
    # registering again adds nothing
    assert sittings.register(study, _fake_results(study), folder) == []


def test_flags_catch_black_frames_and_wrong_size(tmp_path):
    from tools.qualification.zimage_img2img.run import flags

    black = tmp_path / "k.png"
    Image.new("RGB", (64, 64)).save(black)
    assert "black frame" in flags(str(black), [64, 64])
    assert any(f.startswith("size") for f in flags(str(black), [32, 32]))
    assert any(f.startswith("unreadable") for f in flags(str(tmp_path / "none.png"), [1, 1]))
