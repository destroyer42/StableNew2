"""VIDEO-10A-PHONE-2: the phone offers A14B 1.12.0 Time-to-Move as its own engine entry, and its picks compile to the
same job a PC form with the same files makes. No Comfy, GPU or network."""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.app.phone_control import clip_files, clips
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections_engines import (
    VERSION_SEPARATOR,
    engine_catalog,
    engines_section,
    version_key,
)
from src.app.site_phone_video import build_phone_clip
from src.video.workflow_controls import resolve_operator_controls
from tests.app.test_phone_clip_files import _library
from tests.helpers.make_video_313 import RECOMMENDED_ID, make_image
from tests.helpers.review_gateway_fakes import validate_def

KEY = version_key("wan22_i2v_a14b_4step_v1", "1.12.0")


@pytest.fixture(autouse=True)
def _no_rife(monkeypatch):
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)


def test_the_key_uses_only_the_contract_id_characters() -> None:
    assert VERSION_SEPARATOR not in "wan22_i2v_a14b_4step_v1" and KEY.endswith("--1.12.0")
    section = engines_section()
    validate_def(dict(section.body), "section_body_engines")  # the id pattern is unchanged
    entries = {entry["id"]: entry for entry in section.body["engines"]}
    ttm = entries[KEY]
    assert ttm["experimental"] and ttm["needs_show_experimental"] and not ttm["recommended"]
    assert not ttm["approved"] and "Time-to-Move" in ttm["label"]
    assert clip_files.SUPPORTS_TOKEN in ttm["supports"]
    # The default A14B keeps its own id, version and (no) file controls.
    assert entries[RECOMMENDED_ID]["recommended"]
    assert clip_files.SUPPORTS_TOKEN not in entries[RECOMMENDED_ID]["supports"]
    only = [k for k, e in entries.items() if clip_files.SUPPORTS_TOKEN in e["supports"]]
    assert only == [KEY]


def test_the_catalog_picks_the_version_by_key_and_a_plain_id_is_the_default_version() -> None:
    catalog = engine_catalog()
    assert catalog.get(KEY).spec.workflow_version == "1.12.0"
    plain = catalog.get("wan22_i2v_a14b_4step_v1")
    assert plain is not None and plain.spec.workflow_version != "1.12.0"
    assert catalog.get("wan22_i2v_a14b_4step_v1--9.9.9") is None


def _clip(tmp_path: Path, key: str, picks: dict):
    root = (tmp_path / "output").resolve()
    image = Path(make_image(root / "run" / "p.png", size=(832, 1216)))
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    video, library_picks, assets = _library(tmp_path)
    context = ControlContext(video=video, output_root=root)
    catalog = engine_catalog()
    clip = clips.make_clip(
        context,
        catalog,
        catalog.default,
        image,
        digest,
        7,
        {
            "workflow_id": key,
            "prompt": "a lighthouse",
            **(library_picks if picks is None else picks),
        },
        1,
    )
    return clip, image, digest, root, assets, catalog


def test_a_phone_job_and_a_pc_job_with_the_same_files_freeze_the_same_controls(
    tmp_path: Path,
) -> None:
    clip, image, digest, root, assets, catalog = _clip(tmp_path, KEY, None)
    spec = catalog.get(KEY).spec
    # The compiled clip is named after the version it ran, not after the default engine of its id.
    assert catalog.of(*map(str, clip.identity[1:3])).key == KEY
    pc_paths = {name: str(assets[name][1]) for name in ("ttm_video", "ttm_mask")}
    pc = resolve_operator_controls(spec, {"operator_controls": pc_paths})
    config = clip.record.config["video_workflow"]
    assert config["workflow_version"] == "1.12.0"
    assert config["operator_controls"] == pc  # same paths, same SHA-256 (and the same defaults)
    assert config["operator_controls"]["ttm_video_sha256"] == assets["ttm_video"][0].sha256
    assert clip.record.extra_metadata["video_workflow"]["operator_controls"] == pc
    # The PC form builds the very same job from typed paths.
    form = {
        "workflow_id": spec.workflow_id,
        "workflow_version": spec.workflow_version,
        "operator_controls": pc_paths,
        "experimental_opt_in": True,
        "prompt": "a lighthouse",
        "frame_count": config.get("frame_count", 81),
    }
    built, _ = build_phone_clip(root, image, digest, spec, form)
    assert built.njr.config["video_workflow"]["operator_controls"] == pc


def test_the_default_version_refuses_the_picks_and_a_pick_is_needed_for_1_12_0(
    tmp_path: Path,
) -> None:
    with pytest.raises(ActionRefused) as raised:
        _clip(tmp_path, RECOMMENDED_ID, None)
    assert raised.value.detail == "setting_unknown"
    with pytest.raises(ActionRefused):
        _clip(tmp_path, KEY, {})  # no picks at all: the files are required


def test_a_changed_library_file_is_refused_when_the_clip_is_compiled(tmp_path: Path) -> None:
    video, picks, assets = _library(tmp_path)
    assets["ttm_mask"][1].write_bytes(b"changed")
    spec = engine_catalog().get(KEY).spec
    with pytest.raises(ActionRefused) as raised:
        clip_files.resolve(SimpleNamespace(motion_library=video.motion_library), spec, picks)
    assert raised.value.detail == "source_changed"


def test_the_pc_form_lists_the_tagged_library_clips_for_each_file_control(
    tmp_path: Path, monkeypatch
) -> None:
    from src.video.library_file_picks import library_choices

    paths = {}
    for name in ("drag.mp4", "mask.mp4", "other.mp4"):
        paths[name] = tmp_path / name
        paths[name].write_bytes(name.encode())
    assets = {
        "a": SimpleNamespace(tags=("ttm-drag",), display_name="Drag", asset_id="a"),
        "b": SimpleNamespace(tags=("ttm-mask",), display_name="Mask", asset_id="b"),
        "c": SimpleNamespace(tags=("x",), display_name="Other", asset_id="c"),
    }
    files = dict(zip(assets, paths.values(), strict=True))
    store = SimpleNamespace(
        assets=lambda: list(assets.values()), asset_path=lambda a: files[a.asset_id]
    )
    import src.video.library_file_picks as picks

    monkeypatch.setattr(
        picks, "quick_check", lambda asset, path: SimpleNamespace(state="ok")
    )  # the file is as the library recorded it
    assert library_choices(store, "ttm_video") == [("Drag", str(paths["drag.mp4"]))]
    assert library_choices(store, "ttm_mask") == [("Mask", str(paths["mask.mp4"]))]
    assert library_choices(store, "seed") == []
