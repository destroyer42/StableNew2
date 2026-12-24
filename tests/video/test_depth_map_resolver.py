from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.video.depth_map_resolver import (
    DEFAULT_DEPTH_ESTIMATOR_MODEL_ID,
    DepthMapResolver,
    local_depth_model_dir,
)
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from tests.helpers.video_contract_registry import (
    SYNTHETIC_CONDITIONED_ID,
    build_synthetic_contract_registry,
)


class _EstimatorStub:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, image):
        self.calls += 1
        return {"depth": Image.new("L", image.size, color=128)}


def test_depth_map_resolver_auto_reuses_cache(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source.png"
    Image.new("RGB", (32, 24), color=(32, 64, 96)).save(source)
    estimator = _EstimatorStub()
    resolver = DepthMapResolver(cache_dir=tmp_path / "cache")
    monkeypatch.setattr(resolver, "_load_estimator", lambda: estimator)

    first = resolver.resolve(
        source_image_path=source,
        depth_input={"mode": "auto"},
        output_dir=tmp_path / "run-1",
    )
    second = resolver.resolve(
        source_image_path=source,
        depth_input={"mode": "auto"},
        output_dir=tmp_path / "run-2",
    )

    assert estimator.calls == 1
    assert first.cache_hit is False
    assert second.cache_hit is True
    assert Path(first.resolved_path).exists()
    assert Path(second.resolved_path).exists()
    assert first.cache_path == second.cache_path


def test_depth_map_resolver_upload_validates_and_copies_depth_map(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    depth = tmp_path / "depth.png"
    Image.new("RGB", (32, 24), color=(10, 20, 30)).save(source)
    Image.new("L", (32, 24), color=200).save(depth)
    resolver = DepthMapResolver(cache_dir=tmp_path / "cache")

    result = resolver.resolve(
        source_image_path=source,
        depth_input={"mode": "upload", "path": str(depth)},
        output_dir=tmp_path / "run-upload",
    )

    assert result.mode == "upload"
    assert result.requested_path == str(depth.resolve())
    assert Path(result.resolved_path).exists()
    assert Path(result.resolved_path).parent.name == "conditioning"


@pytest.fixture
def pipeline_calls(monkeypatch, tmp_path: Path) -> list[dict]:
    """A stand-in for transformers that records every load, over an empty model cache."""

    calls: list[dict] = []

    def pipeline(task: str, **kwargs):
        calls.append(kwargs)
        return _EstimatorStub()

    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(pipeline=pipeline))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    return calls


def _cache_model(
    tmp_path: Path,
    revision: str = "abc",
    files: tuple[str, ...] = ("config.json", "preprocessor_config.json", "pytorch_model.bin"),
) -> Path:
    repo = tmp_path / "hub" / f"models--{DEFAULT_DEPTH_ESTIMATOR_MODEL_ID.replace('/', '--')}"
    snapshot = repo / "snapshots" / revision
    snapshot.mkdir(parents=True)
    for name in files:
        (snapshot / name).write_bytes(b"x")
    return snapshot


@pytest.mark.parametrize(
    "files",
    [
        (),
        ("config.json", "preprocessor_config.json"),
        ("config.json", "pytorch_model.bin"),
        ("preprocessor_config.json", "model.safetensors"),
    ],
)
def test_auto_depth_without_the_whole_model_stops_before_any_load(
    tmp_path: Path, pipeline_calls: list[dict], files: tuple[str, ...]
) -> None:
    if files:
        _cache_model(tmp_path, files=files)
    source = tmp_path / "source.png"
    Image.new("RGB", (8, 8)).save(source)

    with pytest.raises(RuntimeError) as refused:
        DepthMapResolver(cache_dir=tmp_path / "cache").resolve(
            source_image_path=source,
            depth_input={"mode": "auto"},
            output_dir=tmp_path / "run",
        )

    assert DEFAULT_DEPTH_ESTIMATOR_MODEL_ID in str(refused.value)
    assert "hf download" in str(refused.value)
    assert pipeline_calls == []


def test_auto_depth_loads_the_folder_on_this_pc_and_never_a_model_id(
    tmp_path: Path, pipeline_calls: list[dict]
) -> None:
    snapshot = _cache_model(tmp_path)
    source = tmp_path / "source.png"
    Image.new("RGB", (8, 8)).save(source)

    DepthMapResolver(cache_dir=tmp_path / "cache").resolve(
        source_image_path=source,
        depth_input={"mode": "auto"},
        output_dir=tmp_path / "run",
    )

    assert pipeline_calls == [{"model": str(snapshot), "local_files_only": True}]


def test_the_current_cached_revision_is_the_one_loaded(
    tmp_path: Path, pipeline_calls: list[dict]
) -> None:
    _cache_model(tmp_path, "aaa")
    current = _cache_model(tmp_path, "bbb")
    refs = current.parent.parent / "refs"
    refs.mkdir()
    (refs / "main").write_text("bbb", encoding="utf-8")

    assert local_depth_model_dir() == current


def test_the_job_form_refuses_auto_depth_until_the_model_is_on_this_pc(
    tmp_path: Path, pipeline_calls: list[dict]
) -> None:
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=build_synthetic_contract_registry(),
        output_dir_provider=lambda: tmp_path,
    )
    end = tmp_path / "end.png"
    Image.new("RGB", (8, 8)).save(end)
    form = {
        "workflow_id": SYNTHETIC_CONDITIONED_ID,
        "prompt": "a test prompt",
        "end_anchor_path": str(end),
        "depth_input": {"mode": "auto"},
    }

    valid, reason = builder.validate_form_data(form)

    assert valid is False
    assert DEFAULT_DEPTH_ESTIMATOR_MODEL_ID in str(reason)

    _cache_model(tmp_path)

    assert builder.validate_form_data(form) == (True, None)
    assert pipeline_calls == []
