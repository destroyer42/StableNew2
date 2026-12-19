"""VIDEO-10A-PHONE: the drag video and mask of the Time-to-Move clip are Motion Library picks, resolved on the PC.

No Comfy, GPU or network. The library is a stand-in with real files; the spec is the real 1.12.0 catalog entry.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.app.phone_control import clip_files
from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.sections_motions import entry, is_listed
from src.video.workflow_catalog_wan_a14b import build_wan_a14b_spec
from src.video.workflow_catalog_wan_a14b_ttm import build_wan_a14b_ttm_spec
from src.video.workflow_controls import resolve_operator_controls
from src.video.workflow_input_integrity import verify_exact_dispatch_inputs


class _Library:
    def __init__(self, assets: dict[str, tuple[SimpleNamespace, Path]]) -> None:
        self._assets = assets

    def get(self, asset_id: str):
        found = self._assets.get(asset_id)
        return None if found is None else found[0]

    def asset_path(self, asset) -> Path:
        return next(path for item, path in self._assets.values() if item is asset)


def _library(tmp_path: Path):
    assets, picks = {}, {}
    for name, body in (("ttm_video", b"drag-bytes"), ("ttm_mask", b"mask-bytes")):
        path = tmp_path / f"{name}.mp4"
        path.write_bytes(body)
        digest = hashlib.sha256(body).hexdigest()
        assets[name] = (SimpleNamespace(sha256=digest), path)
        picks[f"{name}_asset"], picks[f"{name}_sha256"] = name, digest
    return SimpleNamespace(motion_library=lambda: _Library(assets)), picks, assets


def test_only_the_time_to_move_engine_has_file_controls() -> None:
    assert [item["key"] for item in clip_files.file_controls(build_wan_a14b_ttm_spec())] == [
        "ttm_video",
        "ttm_mask",
    ]
    assert clip_files.file_controls(build_wan_a14b_spec()) == []


def test_picks_resolve_to_library_paths_and_admission_hashes_them(tmp_path: Path) -> None:
    video, picks, assets = _library(tmp_path)
    spec = build_wan_a14b_ttm_spec()
    files = clip_files.resolve(video, spec, picks)
    assert files == {name: str(assets[name][1]) for name in ("ttm_video", "ttm_mask")}
    frozen = resolve_operator_controls(spec, {"operator_controls": files})
    assert frozen["ttm_video_sha256"] == assets["ttm_video"][0].sha256  # the PC form's own record
    assert frozen["ttm_mask_sha256"] == assets["ttm_mask"][0].sha256


def test_a_file_changed_after_admission_is_refused_at_dispatch(tmp_path: Path) -> None:
    video, picks, assets = _library(tmp_path)
    spec = build_wan_a14b_ttm_spec()
    frozen = resolve_operator_controls(
        spec, {"operator_controls": clip_files.resolve(video, spec, picks)}
    )
    assets["ttm_mask"][1].write_bytes(b"changed")
    request = SimpleNamespace(stage_config={"operator_controls": frozen})
    with pytest.raises(
        ValueError, match="Driving video changed or is missing since queue admission"
    ):
        verify_exact_dispatch_inputs(spec, request)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"ttm_video_asset": "nope"}, "choice_unavailable"),
        ({"ttm_mask_sha256": "0" * 64}, "source_changed"),
        ({"ttm_video_asset": "", "ttm_video_sha256": ""}, "setting_invalid"),
        ({"ttm_video_asset": "../x"}, "setting_invalid"),
    ],
)
def test_a_missing_or_changed_pick_is_refused_in_plain_words(tmp_path: Path, change, code) -> None:
    video, picks, _assets = _library(tmp_path)
    with pytest.raises(ActionRefused) as raised:
        clip_files.resolve(video, build_wan_a14b_ttm_spec(), {**picks, **change})
    assert raised.value.detail == code


def test_a_changed_file_on_disk_is_refused_when_compiled(tmp_path: Path) -> None:
    video, picks, assets = _library(tmp_path)
    assets["ttm_video"][1].write_bytes(b"edited")
    with pytest.raises(ActionRefused) as raised:
        clip_files.resolve(video, build_wan_a14b_ttm_spec(), picks)
    assert raised.value.detail == "source_changed"


def test_other_engines_refuse_the_keys_and_split_leaves_other_settings(tmp_path: Path) -> None:
    video, picks, _assets = _library(tmp_path)
    with pytest.raises(ActionRefused) as raised:
        clip_files.resolve(video, build_wan_a14b_spec(), picks)
    assert raised.value.detail == "setting_unknown"
    rest, found = clip_files.split({"seed": 3, **picks})
    assert rest == {"seed": 3} and found == picks


def test_a_tagged_file_is_listed_for_the_phone_with_its_tag() -> None:
    plain = SimpleNamespace(harvest=None, good_for_motion=None, tags=("x",))
    tagged = SimpleNamespace(
        harvest=None,
        good_for_motion=None,
        tags=("ttm-mask",),
        asset_id="a1",
        sha256="a" * 64,
        display_name="Mask",
        effective_motion_label="",
        duration_seconds=None,
        fps=None,
        frame_count=None,
        width=None,
        height=None,
    )
    assert not is_listed(plain) and is_listed(tagged)
    assert entry(tagged, None)["tags"] == ["ttm-mask"]
