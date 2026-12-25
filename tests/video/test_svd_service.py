from __future__ import annotations

from types import SimpleNamespace

import pytest
from PIL import Image

from src.video import svd_service as svd_service_module
from src.video.svd_config import SVDInferenceConfig
from src.video.svd_errors import SVDInferenceError, SVDModelLoadError
from src.video.svd_service import SVDService


def test_is_available_returns_actionable_message_for_missing_torch(monkeypatch) -> None:
    def _import_module(name: str):
        if name == "torch":
            raise ModuleNotFoundError("No module named 'torch'", name="torch")
        raise AssertionError(f"unexpected import: {name}")

    # Module-local: patching importlib.import_module globally breaks later string-path monkeypatches.
    monkeypatch.setattr(
        svd_service_module, "importlib", SimpleNamespace(import_module=_import_module)
    )

    available, reason = SVDService().is_available()

    assert available is False
    assert reason is not None
    assert "requirements-svd.txt" in reason
    assert "torch" in reason


def test_clear_model_cache_releases_pipeline_hooks_and_cuda_cache(monkeypatch) -> None:
    calls: list[tuple[str, str | None]] = []

    class _FakePipeline:
        def maybe_free_model_hooks(self) -> None:
            calls.append(("maybe_free_model_hooks", None))

        def remove_all_hooks(self) -> None:
            calls.append(("remove_all_hooks", None))

        def to(self, device: str) -> None:
            calls.append(("to", device))

    fake_torch = SimpleNamespace(
        cuda=SimpleNamespace(
            is_available=lambda: True,
            empty_cache=lambda: calls.append(("empty_cache", None)),
            ipc_collect=lambda: calls.append(("ipc_collect", None)),
        )
    )
    monkeypatch.setattr(
        svd_service_module,
        "importlib",
        SimpleNamespace(
            import_module=lambda name: fake_torch
            if name == "torch"
            else (_ for _ in ()).throw(AssertionError(name))
        ),
    )
    SVDService._pipeline_cache = {
        ("model-a", "float16", "fp16", None): _FakePipeline(),
    }

    SVDService().clear_model_cache("model-a")

    assert SVDService._pipeline_cache == {}
    assert ("maybe_free_model_hooks", None) in calls
    assert ("remove_all_hooks", None) in calls
    assert ("to", "cpu") in calls
    assert ("empty_cache", None) in calls
    assert ("ipc_collect", None) in calls


def test_generate_frames_releases_inference_images_and_cuda_cache(monkeypatch, tmp_path) -> None:
    prepared_path = tmp_path / "prepared.png"
    Image.new("RGB", (32, 32), "white").save(prepared_path)

    calls: list[str] = []

    class _Frame:
        def __init__(self, color: str) -> None:
            self._image = Image.new("RGB", (32, 32), color)

        def convert(self, mode: str):
            return self._image.convert(mode)

        def close(self) -> None:
            calls.append("frame.close")
            self._image.close()

    class _FakePipeline:
        def __call__(self, *_args, **_kwargs):
            calls.append("pipeline")
            return SimpleNamespace(frames=[_Frame("red"), _Frame("blue")])

    service = SVDService()
    monkeypatch.setattr(service, "is_available", lambda: (True, None))
    monkeypatch.setattr(service, "_get_pipeline", lambda _config: _FakePipeline())
    monkeypatch.setattr(service, "_release_runtime_memory", lambda: calls.append("release"))
    monkeypatch.setattr(
        svd_service_module,
        "importlib",
        SimpleNamespace(
            import_module=lambda name: SimpleNamespace(Generator=lambda device: None)
            if name == "torch"
            else None
        ),
    )

    frames = service.generate_frames(
        prepared_image_path=prepared_path,
        config=SVDInferenceConfig(),
    )

    assert len(frames) == 2
    assert calls.count("frame.close") == 2
    assert calls[-1] == "release"


@pytest.mark.parametrize("prepared_size", [(576, 1024), (1024, 576), (640, 960)])
def test_generate_frames_passes_prepared_geometry_to_diffusers(
    monkeypatch, tmp_path, prepared_size
) -> None:
    prepared_path = tmp_path / "prepared.png"
    Image.new("RGB", prepared_size, "white").save(prepared_path)
    captured: dict[str, object] = {}

    class _FakePipeline:
        def __call__(self, _image, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(frames=[Image.new("RGB", prepared_size, "black")])

    service = SVDService()
    monkeypatch.setattr(service, "is_available", lambda: (True, None))
    monkeypatch.setattr(service, "_get_pipeline", lambda _config: _FakePipeline())
    monkeypatch.setattr(service, "_release_runtime_memory", lambda: None)
    monkeypatch.setattr(
        svd_service_module,
        "importlib",
        SimpleNamespace(
            import_module=lambda name: SimpleNamespace(Generator=lambda device: None)
            if name == "torch"
            else None
        ),
    )

    service.generate_frames(
        prepared_image_path=prepared_path,
        config=SVDInferenceConfig(),
    )

    assert captured["width"] == prepared_size[0]
    assert captured["height"] == prepared_size[1]


def test_generate_frames_rejects_mismatched_output_geometry_without_repair(
    monkeypatch, tmp_path
) -> None:
    prepared_size = (576, 1024)
    actual_size = (1024, 576)
    prepared_path = tmp_path / "prepared.png"
    Image.new("RGB", prepared_size, "white").save(prepared_path)

    class _FakePipeline:
        def __call__(self, _image, **_kwargs):
            return SimpleNamespace(frames=[Image.new("RGB", actual_size, "black")])

    service = SVDService()
    monkeypatch.setattr(service, "is_available", lambda: (True, None))
    monkeypatch.setattr(service, "_get_pipeline", lambda _config: _FakePipeline())
    monkeypatch.setattr(service, "_release_runtime_memory", lambda: None)
    monkeypatch.setattr(
        svd_service_module,
        "importlib",
        SimpleNamespace(
            import_module=lambda name: SimpleNamespace(Generator=lambda device: None)
            if name == "torch"
            else None
        ),
    )

    with pytest.raises(
        SVDInferenceError,
        match="expected 576x1024, actual 1024x576.*stable-video-diffusion-img2vid-xt",
    ):
        service.generate_frames(
            prepared_image_path=prepared_path,
            config=SVDInferenceConfig(),
        )


def test_load_pipeline_prefers_cached_local_snapshot_before_network(monkeypatch, tmp_path) -> None:
    calls: list[dict[str, object]] = []

    class _FakePipeline:
        def to(self, _device: str) -> None:
            return None

    class _FakePipelineCls:
        @staticmethod
        def from_pretrained(_model_id: str, **kwargs):
            calls.append(dict(kwargs))
            return _FakePipeline()

    fake_torch = SimpleNamespace(
        float16="float16",
        bfloat16="bfloat16",
        float32="float32",
        cuda=SimpleNamespace(is_available=lambda: False),
    )
    fake_diffusers = SimpleNamespace(StableVideoDiffusionPipeline=_FakePipelineCls)
    monkeypatch.setattr(
        svd_service_module,
        "importlib",
        SimpleNamespace(
            import_module=lambda name: fake_torch if name == "torch" else fake_diffusers
        ),
    )
    monkeypatch.setattr(
        "src.video.svd_service.resolve_svd_cache_dir",
        lambda _cache_dir=None: tmp_path / "cache",
    )
    monkeypatch.setattr(
        "src.video.svd_service.is_svd_model_cached",
        lambda _model_id, *, cache_dir=None: True,
    )

    SVDService()._load_pipeline(SVDInferenceConfig(local_files_only=False))

    assert len(calls) == 1
    assert calls[0]["local_files_only"] is True
    assert calls[0]["cache_dir"] == str(tmp_path / "cache")


def test_load_pipeline_permits_online_acquisition_when_local_only_is_disabled(
    monkeypatch, tmp_path
) -> None:
    calls: list[dict[str, object]] = []

    class _FakePipeline:
        def to(self, _device: str) -> None:
            return None

    class _FakePipelineCls:
        @staticmethod
        def from_pretrained(_model_id: str, **kwargs):
            calls.append(dict(kwargs))
            return _FakePipeline()

    fake_torch = SimpleNamespace(
        float16="float16",
        bfloat16="bfloat16",
        float32="float32",
        cuda=SimpleNamespace(is_available=lambda: False),
    )
    fake_diffusers = SimpleNamespace(StableVideoDiffusionPipeline=_FakePipelineCls)
    monkeypatch.setattr(
        svd_service_module,
        "importlib",
        SimpleNamespace(
            import_module=lambda name: fake_torch if name == "torch" else fake_diffusers
        ),
    )
    monkeypatch.setattr(
        "src.video.svd_service.resolve_svd_cache_dir",
        lambda _cache_dir=None: tmp_path / "cache",
    )
    monkeypatch.setattr(
        "src.video.svd_service.is_svd_model_cached",
        lambda _model_id, *, cache_dir=None: False,
    )
    monkeypatch.setattr("src.utils.disk_floor._free_bytes", lambda _folder: 500 * 1024**3)

    SVDService()._load_pipeline(SVDInferenceConfig(local_files_only=False))

    assert len(calls) == 1
    assert calls[0]["local_files_only"] is False
    assert calls[0]["cache_dir"] == str(tmp_path / "cache")


def test_load_pipeline_local_only_missing_snapshot_never_uses_remote(monkeypatch, tmp_path) -> None:
    calls: list[dict[str, object]] = []

    class _FakePipeline:
        def to(self, _device: str) -> None:
            return None

    class _FakePipelineCls:
        @staticmethod
        def from_pretrained(_model_id: str, **kwargs):
            calls.append(dict(kwargs))
            return _FakePipeline()

    fake_torch = SimpleNamespace(
        float16="float16",
        bfloat16="bfloat16",
        float32="float32",
        cuda=SimpleNamespace(is_available=lambda: False),
    )
    fake_diffusers = SimpleNamespace(StableVideoDiffusionPipeline=_FakePipelineCls)
    monkeypatch.setattr(
        svd_service_module,
        "importlib",
        SimpleNamespace(
            import_module=lambda name: fake_torch if name == "torch" else fake_diffusers
        ),
    )
    monkeypatch.setattr(
        "src.video.svd_service.resolve_svd_cache_dir",
        lambda _cache_dir=None: tmp_path / "cache",
    )
    monkeypatch.setattr(
        "src.video.svd_service.is_svd_model_cached",
        lambda _model_id, *, cache_dir=None: False,
    )

    with pytest.raises(SVDModelLoadError, match="local-only"):
        SVDService()._load_pipeline(SVDInferenceConfig(local_files_only=True))

    assert calls == []


def test_an_online_svd_download_is_refused_on_a_full_drive(monkeypatch, tmp_path) -> None:
    fake = SimpleNamespace(
        float16="float16", bfloat16="bfloat16", float32="float32", StableVideoDiffusionPipeline=None
    )
    monkeypatch.setattr(
        svd_service_module, "importlib", SimpleNamespace(import_module=lambda _name: fake)
    )
    monkeypatch.setattr(
        "src.video.svd_service.resolve_svd_cache_dir", lambda _cache_dir=None: tmp_path / "cache"
    )
    monkeypatch.setattr(
        "src.video.svd_service.is_svd_model_cached", lambda _model_id, *, cache_dir=None: False
    )
    monkeypatch.setattr("src.utils.disk_floor._free_bytes", lambda _folder: 1024**3)

    with pytest.raises(SVDModelLoadError, match="Download not started.*size is unknown"):
        SVDService()._load_pipeline(SVDInferenceConfig(local_files_only=False))


def test_denoising_step_reports_the_share_of_steps_done() -> None:
    reported: list[dict] = []
    on_step_end = SVDService()._build_step_callback(
        cancel_token=None, status_callback=reported.append, total_steps=4
    )

    on_step_end(None, 0, None, {})

    assert reported[0]["progress"] == 0.25
