"""MATRIX-M2: the shared check library (hermetic: small generated files in tmp_path)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from tools.matrix.checks import (
    CHECKS,
    RAN_FAIL,
    RAN_PASS,
    media,
    run_check,
    run_checks,
    unimplemented,
)
from tools.matrix.spec_loader import load_spec

pytestmark = pytest.mark.tool_nightly


def _picture(path: Path, color_noise: bool = True) -> Path:
    img = Image.new("RGB", (8, 8), (10, 20, 30))
    if color_noise:
        img.putpixel((3, 3), (250, 0, 0))
    img.save(path)
    return path


def _with_metadata(path: Path, payload: dict) -> Path:
    from src.utils.image_metadata import build_contract_kv, write_png_metadata

    kv = build_contract_kv(payload, job_id="j", run_id="r", stage=payload.get("stage", "txt2img"))
    assert write_png_metadata(path, kv)
    return path


def _gif(path: Path, frames: int) -> Path:
    imgs = [Image.new("RGB", (8, 8), (i * 20, 0, 0)) for i in range(frames)]
    imgs[0].save(path, save_all=True, append_images=imgs[1:], duration=50)
    return path


PAYLOAD = {
    "stage": "txt2img",
    "generation": {
        "prompt": "a cat <lora:catstyle:0.8>",
        "negative_prompt": "blurry",
        "loras": ["catstyle"],
    },
}


def test_every_spec_check_is_implemented():
    spec = load_spec()
    used = {c for probe in spec.probes["probes"] for c in probe["checks"]}
    assert used, "spec names no checks"
    assert unimplemented(used) == []


def test_states_are_only_pass_or_fail():
    res = run_check("output_exists", None)
    assert res.state in (RAN_PASS, RAN_FAIL) and res.state != "validated"


@pytest.mark.parametrize("name", sorted(CHECKS))
def test_missing_output_is_ran_fail(name, tmp_path):
    res = run_check(name, tmp_path / "nope.png", {})
    assert res.state == RAN_FAIL and res.reason


@pytest.mark.parametrize("name", sorted(CHECKS))
def test_none_output_never_crashes(name):
    assert run_check(name, None, {}).state == RAN_FAIL


def test_unknown_check_fails():
    res = run_check("made_up", "x")
    assert res.state == RAN_FAIL and "no implementation" in res.reason


@pytest.mark.parametrize(
    "name", ["output_exists", "frame_count", "audio_stream_present", "metadata_matches_intent"]
)
def test_empty_file_fails(name, tmp_path):
    p = tmp_path / "a.png"
    p.write_bytes(b"")
    res = run_check(name, p, {})
    assert res.state == RAN_FAIL and "empty" in res.reason


def test_output_exists_pass_and_corrupt_and_blank(tmp_path):
    good = _picture(tmp_path / "g.png")
    assert run_check("output_exists", good).state == RAN_PASS
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not a png at all")
    res = run_check("output_exists", bad)
    assert res.state == RAN_FAIL and "decode" in res.reason
    blank = _picture(tmp_path / "blank.png", color_noise=False)
    res = run_check("output_exists", blank)
    assert res.state == RAN_FAIL and "flat" in res.reason


def test_output_exists_directory_fails(tmp_path):
    assert run_check("output_exists", tmp_path).state == RAN_FAIL


def test_output_exists_gif(tmp_path):
    assert run_check("output_exists", _gif(tmp_path / "c.gif", 3)).state == RAN_PASS


def test_metadata_matches_intent_pass(tmp_path):
    p = _with_metadata(_picture(tmp_path / "m.png"), PAYLOAD)
    res = run_check("metadata_matches_intent", p, {"mode": "txt2img", "negative_prompt": True})
    assert res.state == RAN_PASS, res.reason


def test_metadata_missing_in_file_fails(tmp_path):
    res = run_check("metadata_matches_intent", _picture(tmp_path / "x.png"), {"mode": "txt2img"})
    assert res.state == RAN_FAIL and "metadata" in res.reason


def test_metadata_mismatch_reasons(tmp_path):
    p = _with_metadata(
        _picture(tmp_path / "m.png"), {"stage": "txt2img", "generation": {"prompt": "p"}}
    )
    res = run_check(
        "metadata_matches_intent", p, {"mode": "img2img", "negative_prompt": True, "hires": True}
    )
    assert res.state == RAN_FAIL
    for part in ("img2img", "negative prompt", "hires"):
        assert part in res.reason


def test_metadata_hires_and_img2img_evidence():
    payload = {"stage": "hires", "generation": {"prompt": "p", "denoising_strength": 0.4}}
    ctx = {"metadata": payload}
    assert run_check("metadata_matches_intent", "unused", {"hires": True}, ctx).state == RAN_PASS
    assert (
        run_check("metadata_matches_intent", "unused", {"mode": "img2img"}, ctx).state == RAN_PASS
    )
    assert (
        run_check("metadata_matches_intent", "unused", {"adetailer": True}, ctx).state == RAN_FAIL
    )
    assert run_check("metadata_matches_intent", "unused", {}, {"metadata": {}}).state == RAN_FAIL


def test_corrupt_metadata_fails(tmp_path):
    p = _picture(tmp_path / "c.png")
    from src.utils.image_metadata import build_contract_kv, write_png_metadata

    kv = build_contract_kv(PAYLOAD, job_id="j", run_id="r", stage="txt2img")
    kv["stablenew:payload_sha256"] = "0" * 64
    write_png_metadata(p, kv)
    res = run_check("metadata_matches_intent", p, {})
    assert res.state == RAN_FAIL and "metadata" in res.reason


def test_lora_recorded(tmp_path):
    p = _with_metadata(_picture(tmp_path / "l.png"), PAYLOAD)
    assert run_check("lora_recorded", p).state == RAN_PASS
    assert (
        run_check("lora_recorded", p, {}, {"lora_name": "catstyle.safetensors"}).state == RAN_PASS
    )
    res = run_check("lora_recorded", p, {}, {"lora_name": "other"})
    assert res.state == RAN_FAIL and "other" in res.reason
    bare = _with_metadata(
        _picture(tmp_path / "b.png"), {"stage": "txt2img", "generation": {"prompt": "plain"}}
    )
    res = run_check("lora_recorded", bare)
    assert res.state == RAN_FAIL and "no LoRA" in res.reason


def test_lora_tag_in_prompt_counts():
    ctx = {"metadata": {"generation": {"prompt": "x <lora:Foo_v2:1>"}}}
    assert run_check("lora_recorded", "u", {}, {**ctx, "lora_name": "foo_v2"}).state == RAN_PASS


def test_frame_count(tmp_path):
    clip = _gif(tmp_path / "c.gif", 5)
    assert run_check("frame_count", clip, {"frames": 5}).state == RAN_PASS
    res = run_check("frame_count", clip, {"frames": 9})
    assert res.state == RAN_FAIL and "5 frames, expected 9" in res.reason
    assert run_check("frame_count", clip, {}, {"frames": "5"}).state == RAN_PASS
    assert (
        run_check("frame_count", clip).state == RAN_PASS
    )  # unknown expectation: a clip has 2+ frames
    assert run_check("frame_count", _gif(tmp_path / "one.gif", 1)).state == RAN_FAIL
    assert run_check("frame_count", clip, {"frames": "many"}).state == RAN_FAIL


def test_frame_count_corrupt_clip(tmp_path):
    bad = tmp_path / "bad.gif"
    bad.write_bytes(b"GIF89a-broken")
    assert run_check("frame_count", bad).state == RAN_FAIL


def test_audio_stream_present(tmp_path, monkeypatch):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(
        media, "ffprobe_json", lambda *a, **k: {"streams": [{"codec_type": "audio"}]}
    )
    assert run_check("audio_stream_present", clip).state == RAN_PASS
    monkeypatch.setattr(media, "ffprobe_json", lambda *a, **k: {"streams": []})
    res = run_check("audio_stream_present", clip)
    assert res.state == RAN_FAIL and "no audio" in res.reason

    def boom(*a, **k):
        raise RuntimeError("ffprobe was not found, so the clip cannot be inspected")

    monkeypatch.setattr(media, "ffprobe_json", boom)
    assert run_check("audio_stream_present", clip).state == RAN_FAIL
    assert run_check("audio_stream_present", _gif(tmp_path / "g.gif", 2)).state == RAN_FAIL


def test_video_frame_count_via_ffprobe(tmp_path, monkeypatch):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(
        media, "ffprobe_json", lambda *a, **k: {"streams": [{"nb_read_frames": "81"}]}
    )
    assert run_check("frame_count", clip, {"frames": 81}).state == RAN_PASS
    monkeypatch.setattr(media, "ffprobe_json", lambda *a, **k: {"streams": []})
    assert run_check("frame_count", clip).state == RAN_FAIL


def test_a_crashing_check_is_a_fail(monkeypatch, tmp_path):
    def bad(*a):
        raise ValueError("boom")

    monkeypatch.setitem(CHECKS, "output_exists", bad)
    res = run_check("output_exists", tmp_path / "x.png")
    assert res.state == RAN_FAIL and "boom" in res.reason


def test_run_checks_returns_one_per_name(tmp_path):
    out = run_checks(["output_exists", "lora_recorded"], _picture(tmp_path / "a.png"))
    assert [r.check for r in out] == ["output_exists", "lora_recorded"]


def test_src_does_not_import_matrix():
    root = Path(__file__).resolve().parents[3] / "src"
    for f in root.rglob("*.py"):
        text = f.read_text(encoding="utf-8", errors="ignore")
        assert "tools.matrix" not in text, f
