from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.utils.settings_storage import resolve_settings_dir
from src.video import (
    ComfyHealthCheckTimeout,
    ComfyWorkflowVideoBackend,
    DepthResolutionResult,
    VideoExecutionRequest,
)
from src.video.workflow_registry import WorkflowRegistry
from tests.helpers.video_contract_registry import build_synthetic_contract_registry


def _backend_contract_registry() -> WorkflowRegistry:
    return build_synthetic_contract_registry()


@pytest.fixture(autouse=True)
def _use_test_only_synthetic_contract_registry(monkeypatch) -> None:
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.build_default_workflow_registry",
        _backend_contract_registry,
    )


def _ready_transition() -> object:
    """Fake runtime-transition owner: the host's real A1111/Comfy endpoints are never observed."""

    return SimpleNamespace(prepare_for=lambda _target: SimpleNamespace(ready=True))


def _ready_process_manager(base_url: str = "http://127.0.0.1:8188") -> object:
    return SimpleNamespace(
        ensure_running=lambda: True,
        _config=SimpleNamespace(base_url=base_url),
    )


class _DepthResolverStub:
    def __init__(self, resolved_path: Path) -> None:
        self._resolved_path = resolved_path
        self.calls: list[dict[str, object]] = []

    def resolve(self, *, source_image_path, depth_input, output_dir):
        self.calls.append(
            {
                "source_image_path": str(source_image_path),
                "depth_input": dict(depth_input or {}),
                "output_dir": str(output_dir),
            }
        )
        return DepthResolutionResult(
            mode="auto",
            source_image_path=str(source_image_path),
            resolved_path=str(self._resolved_path),
            cache_path=str(self._resolved_path),
            cache_hit=True,
        )


def test_comfy_workflow_backend_executes_synthetic_workflow_and_writes_manifest(
    tmp_path: Path,
    monkeypatch,
) -> None:
    start_anchor = tmp_path / "start.png"
    end_anchor = tmp_path / "end.png"
    mid_anchor = tmp_path / "mid.png"
    output_video = tmp_path / "clip.mp4"
    preview_frame = tmp_path / "preview.png"
    for path, payload in (
        (start_anchor, b"png"),
        (end_anchor, b"png"),
        (mid_anchor, b"png"),
        (output_video, b"mp4"),
        (preview_frame, b"png"),
    ):
        path.write_bytes(payload)

    client = Mock()
    client.get_object_info.return_value = {
        "SyntheticAnchorBridge": {
            "input": {
                "required": {
                    "start_anchor": ["IMAGE"],
                    "end_anchor": ["IMAGE"],
                },
                "optional": {
                    "mid_anchors": ["STRING", {"default": "[]", "multiline": False}],
                    "prompt": ["STRING", {"default": "", "multiline": True}],
                    "negative_prompt": ["STRING", {"default": "", "multiline": True}],
                    "motion_profile": ["STRING", {"default": "gentle", "multiline": False}],
                },
            }
        },
        "StableNewSaveVideo": {
            "input": {
                "required": {
                    "images": ["IMAGE"],
                    "output_dir": ["STRING", {"default": "", "multiline": False}],
                    "filename_prefix": ["STRING", {"default": "clip", "multiline": False}],
                },
                "optional": {
                    "fps": ["FLOAT", {"default": 8.0}],
                    "format": [["mp4", "gif"], {"default": "mp4"}],
                },
            }
        },
        "LoadImage": {
            "input": {
                "required": {
                    "image": [["start.png", "end.png"], {"image_upload": True}],
                }
            }
        },
        "models": {"checkpoints": ["synthetic_video.safetensors"]},
    }
    client.upload_image.side_effect = [
        {"name": "uploaded_start.png", "subfolder": "", "type": "input"},
        {"name": "uploaded_end.png", "subfolder": "", "type": "input"},
    ]
    client.queue_prompt.return_value = {"prompt_id": "prompt-123"}
    client.get_history.side_effect = [
        {},
        {
            "prompt-123": {
                "outputs": {
                    "4": {
                        "videos": [{"filename": str(output_video)}],
                        "images": [{"filename": str(preview_frame)}],
                    }
                },
                "status": {"completed": True},
            }
        },
    ]
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.wait_for_comfy_ready",
        lambda *_args, **_kwargs: True,
    )
    write_video_container_metadata = Mock(return_value=True)
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.write_video_container_metadata",
        write_video_container_metadata,
    )

    backend = ComfyWorkflowVideoBackend(
        client=client,
        process_manager=_ready_process_manager(),
        transition=_ready_transition(),
        history_poll_interval=0.01,
        history_timeout=1.0,
    )
    # PR-VID-UX-315: one "this prompt has finished sampling" event waits on the progress socket.
    finished = {"type": "executing", "data": {"node": None, "prompt_id": "prompt-123"}}
    client.open_progress_socket.return_value.read_messages.return_value = [json.dumps(finished)]
    client.get_queue.return_value = {
        "queue_running": [[0, "prompt-123", {}, {}, []]],
        "queue_pending": [],
    }
    pipeline = Mock()

    result = backend.execute(
        pipeline=pipeline,
        request=VideoExecutionRequest(
            backend_id="comfy",
            stage_name="video_workflow",
            stage_config={
                "enabled": True,
                "workflow_id": "synthetic_anchor_video_v1",
                "workflow_version": "1.0.0",
            },
            output_dir=tmp_path,
            input_image_path=start_anchor,
            end_anchor_path=end_anchor,
            mid_anchor_paths=[mid_anchor],
            image_name="clip",
            prompt="cinematic dolly shot",
            negative_prompt="blurry",
            motion_profile="gentle",
            job_id="job-123",
        ),
    )

    assert result is not None
    shown = [call.args[0]["stage_detail"] for call in pipeline._emit_status_update.call_args_list]
    assert shown == ["starting runtime", "probing", "saving (0s)", "saving (0s)"]
    client.open_progress_socket.assert_called_once_with(
        client.queue_prompt.call_args.args[0]["client_id"]
    )
    client.open_progress_socket.return_value.close.assert_called()
    assert result.primary_path == str(output_video)
    assert result.manifest_path is not None
    assert Path(result.manifest_path).exists()
    assert result.backend_metadata["workflow_id"] == "synthetic_anchor_video_v1"
    assert result.backend_metadata["prompt_id"] == "prompt-123"
    # MATRIX-M5: the stage-timing record rides on the same provenance as the other video provenance.
    assert result.backend_metadata["video_stage_timings"]["schema"] == "video_stage_timings.v1"
    # The history here has no graph and the socket only sends an end: no node time is guessed, and it says why.
    timings = result.backend_metadata["video_stage_timings"]
    assert timings["node_times_source"] is None and timings["load_seconds"] is None
    assert timings["reasons"]["load_seconds"]
    queue_payload = client.queue_prompt.call_args.args[0]
    assert queue_payload["extra_data"]["workflow_id"] == "synthetic_anchor_video_v1"
    assert queue_payload["prompt"]["1"]["inputs"]["image"] == "uploaded_start.png"
    assert queue_payload["prompt"]["2"]["inputs"]["image"] == "uploaded_end.png"
    assert queue_payload["prompt"]["3"]["inputs"]["mid_anchors"] == json.dumps([str(mid_anchor)])
    assert queue_payload["prompt"]["4"]["inputs"]["output_dir"] == str(tmp_path)
    variant_payload = result.to_variant_payload()
    assert variant_payload["video_backend_id"] == "comfy"
    assert variant_payload["manifest_path"] == result.manifest_path
    assert variant_payload["artifact"]["primary_path"] == str(output_video)
    write_video_container_metadata.assert_called_once()
    assert write_video_container_metadata.call_args.args[0] == str(output_video)


def test_comfy_workflow_backend_fails_fast_when_dependencies_missing(
    tmp_path: Path,
    monkeypatch,
) -> None:
    start_anchor = tmp_path / "start.png"
    end_anchor = tmp_path / "end.png"
    start_anchor.write_bytes(b"png")
    end_anchor.write_bytes(b"png")

    client = Mock()
    transition = Mock()
    transition.prepare_for.return_value = Mock(ready=True)
    client.get_object_info.return_value = {"models": {"checkpoints": []}}
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.wait_for_comfy_ready",
        lambda *_args, **_kwargs: True,
    )
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.write_video_container_metadata",
        lambda *_args, **_kwargs: True,
    )

    backend = ComfyWorkflowVideoBackend(
        client=client,
        process_manager=_ready_process_manager(),
        transition=transition,
        history_poll_interval=0.01,
        history_timeout=1.0,
    )

    try:
        backend.execute(
            pipeline=Mock(),
            request=VideoExecutionRequest(
                backend_id="comfy",
                stage_name="video_workflow",
                stage_config={"enabled": True, "workflow_id": "synthetic_anchor_video_v1"},
                output_dir=tmp_path,
                input_image_path=start_anchor,
                end_anchor_path=end_anchor,
            ),
        )
    except RuntimeError as exc:
        assert "missing required Comfy dependencies" in str(exc)
        assert "synthetic_model" in str(exc)
        assert "restart ComfyUI" in str(exc)
    else:
        raise AssertionError("Expected missing workflow dependencies to fail execution")
    transition.prepare_for.assert_called_once_with("comfy")


def test_comfy_workflow_backend_reports_missing_managed_runtime_configuration(
    monkeypatch,
) -> None:
    backend = ComfyWorkflowVideoBackend(history_poll_interval=0.01, history_timeout=1.0)
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.build_default_comfy_process_config",
        lambda: None,
    )
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.get_global_comfy_process_manager",
        lambda: None,
    )

    def _unavailable(*_args, **_kwargs):
        raise ComfyHealthCheckTimeout("connection refused")

    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.wait_for_comfy_ready",
        _unavailable,
    )

    try:
        backend._ensure_runtime_ready()  # noqa: SLF001
    except RuntimeError as exc:
        message = str(exc)
        assert "no managed ComfyUI launch configuration" in message
        assert str(resolve_settings_dir() / "settings.json") in message
        assert "comfy_command" in message
        assert "comfy_workdir" in message
    else:
        raise AssertionError("Expected missing ComfyUI runtime configuration to fail")


def test_comfy_workflow_backend_executes_conditioned_synthetic_workflow_with_resolved_depth(
    tmp_path: Path,
    monkeypatch,
) -> None:
    start_anchor = tmp_path / "start.png"
    end_anchor = tmp_path / "end.png"
    depth_map = tmp_path / "depth.png"
    output_video = tmp_path / "conditioned.mp4"
    preview_frame = tmp_path / "conditioned_preview.png"
    for path, payload in (
        (start_anchor, b"png"),
        (end_anchor, b"png"),
        (depth_map, b"png"),
        (output_video, b"mp4"),
        (preview_frame, b"png"),
    ):
        path.write_bytes(payload)

    client = Mock()
    client.get_object_info.return_value = {
        "SyntheticConditionedBridge": {
            "input": {
                "required": {
                    "start_anchor": ["IMAGE"],
                    "end_anchor": ["IMAGE"],
                    "depth_map": ["IMAGE"],
                },
                "optional": {
                    "mid_anchors": ["STRING", {"default": "[]", "multiline": False}],
                    "prompt": ["STRING", {"default": "", "multiline": True}],
                    "negative_prompt": ["STRING", {"default": "", "multiline": True}],
                    "motion_profile": ["STRING", {"default": "gentle", "multiline": False}],
                    "camera_preset": ["STRING", {"default": "none", "multiline": False}],
                    "camera_strength": ["FLOAT", {"default": 0.35}],
                    "controlnet_model": ["STRING", {"default": "depth", "multiline": False}],
                    "controlnet_weight": ["FLOAT", {"default": 1.0}],
                    "guidance_start": ["FLOAT", {"default": 0.0}],
                    "guidance_end": ["FLOAT", {"default": 1.0}],
                },
            }
        },
        "StableNewSaveVideo": {
            "input": {
                "required": {
                    "images": ["IMAGE"],
                    "output_dir": ["STRING", {"default": "", "multiline": False}],
                    "filename_prefix": ["STRING", {"default": "clip", "multiline": False}],
                }
            }
        },
        "LoadImage": {
            "input": {
                "required": {
                    "image": [["start.png", "end.png", "depth.png"], {"image_upload": True}],
                }
            }
        },
        "models": {"checkpoints": ["synthetic_video.safetensors", "depth_control_v1.safetensors"]},
    }
    client.upload_image.side_effect = [
        {"name": "uploaded_start.png", "subfolder": "", "type": "input"},
        {"name": "uploaded_end.png", "subfolder": "", "type": "input"},
        {"name": "uploaded_depth.png", "subfolder": "", "type": "input"},
    ]
    client.queue_prompt.return_value = {"prompt_id": "prompt-conditioned-001"}
    client.get_history.side_effect = [
        {},
        {
            "prompt-conditioned-001": {
                "outputs": {
                    "5": {
                        "videos": [{"filename": str(output_video)}],
                        "images": [{"filename": str(preview_frame)}],
                    }
                },
                "status": {"completed": True},
            }
        },
    ]
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.wait_for_comfy_ready",
        lambda *_args, **_kwargs: True,
    )
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.write_video_container_metadata",
        lambda *_args, **_kwargs: True,
    )
    depth_resolver = _DepthResolverStub(depth_map)
    backend = ComfyWorkflowVideoBackend(
        client=client,
        depth_map_resolver=depth_resolver,
        process_manager=_ready_process_manager(),
        transition=_ready_transition(),
        history_poll_interval=0.01,
        history_timeout=1.0,
    )

    result = backend.execute(
        pipeline=Mock(),
        request=VideoExecutionRequest(
            backend_id="comfy",
            stage_name="video_workflow",
            stage_config={
                "enabled": True,
                "workflow_id": "synthetic_anchor_video_v1_conditioned",
                "workflow_version": "1.0.0",
                "camera_intent": {"preset": "dolly_in", "strength": 0.4},
                "controlnet": {
                    "model": "depth",
                    "weight": 0.9,
                    "guidance_start": 0.1,
                    "guidance_end": 0.95,
                },
                "depth_input": {"mode": "auto"},
            },
            output_dir=tmp_path,
            input_image_path=start_anchor,
            end_anchor_path=end_anchor,
            image_name="conditioned",
            prompt="dramatic push in",
            negative_prompt="blurry",
            motion_profile="balanced",
            job_id="job-conditioned-001",
            workflow_id="synthetic_anchor_video_v1_conditioned",
            workflow_version="1.0.0",
        ),
    )

    assert result is not None
    assert depth_resolver.calls[0]["depth_input"]["mode"] == "auto"
    queue_payload = client.queue_prompt.call_args.args[0]
    assert queue_payload["prompt"]["1"]["inputs"]["image"] == "uploaded_start.png"
    assert queue_payload["prompt"]["2"]["inputs"]["image"] == "uploaded_end.png"
    assert queue_payload["prompt"]["3"]["inputs"]["image"] == "uploaded_depth.png"
    assert queue_payload["prompt"]["4"]["inputs"]["camera_preset"] == "dolly_in"
    assert queue_payload["prompt"]["4"]["inputs"]["controlnet_weight"] == 0.9
    assert result.backend_metadata["conditioning"]["depth_input"]["resolved_path"] == str(depth_map)
    manifest_payload = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest_payload["conditioning"]["camera_intent"]["preset"] == "dolly_in"
    assert manifest_payload["conditioning"]["depth_input"]["resolved_path"] == str(depth_map)


def _shutdown_test_backend(client, monkeypatch, *, live_preparation=None):
    backend = ComfyWorkflowVideoBackend(client=client, transition=_ready_transition())
    monkeypatch.setattr(backend, "_ensure_runtime_ready", lambda *_args, **_kw: "http://fake")
    backend._dependency_probe = SimpleNamespace(
        probe_workflow=lambda *_a, **_kw: SimpleNamespace(ready=True)
    )
    backend._readiness = SimpleNamespace(policy_for=lambda _spec: None)
    backend._compiler = SimpleNamespace(compile=lambda *_args: None)
    backend._resolve_conditioning_inputs = lambda **_kwargs: None
    backend._build_queue_payload = live_preparation or (
        lambda *_args, **_kw: {"prompt": {"fake": {}}}
    )
    return backend


def test_cancel_during_workflow_preparation_prevents_dispatch(monkeypatch):
    from src.controller.runtime_state import CancellationError, CancelToken

    token = CancelToken()
    client = Mock()

    def prepare(*_args, **_kwargs):
        token.cancel()
        return {"prompt": {"fake": {}}}

    backend = _shutdown_test_backend(client, monkeypatch, live_preparation=prepare)
    with pytest.raises(CancellationError, match="before the workflow was queued"):
        backend._execute_on_runtime(
            None, SimpleNamespace(cancel_token=token), SimpleNamespace(), {}, "synthetic"
        )
    client.queue_prompt.assert_not_called()


def test_cancel_wakes_history_wait_without_full_interval():
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from src.controller.runtime_state import CancellationError, CancelToken

    waiting = threading.Event()

    class ObservedCancelToken(CancelToken):
        def wait(self, timeout):
            waiting.set()
            return super().wait(timeout)

    token = ObservedCancelToken()
    client = Mock()
    client.get_history.return_value = {}
    client.get_queue.return_value = {"queue_running": [[0, "known-id"], [1, "other-id"]]}
    backend = ComfyWorkflowVideoBackend(history_poll_interval=2, history_timeout=180)
    with ThreadPoolExecutor(1) as pool:
        try:
            result = pool.submit(
                backend._wait_for_history_entry, client, prompt_id="known-id", cancel_token=token
            )
            assert waiting.wait(1)
            token.cancel()
            with pytest.raises(CancellationError):
                result.result(0.8)
            client.interrupt.assert_called_once_with("known-id")
            client.get_history.assert_called_once_with("known-id")
        finally:
            token.cancel()


def test_cancel_during_stalled_comfy_get_uses_scoped_stop_when_timeout_returns():
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from requests.exceptions import ReadTimeout

    from src.controller.runtime_state import CancellationError, CancelToken
    from src.video.comfy_api_client import ComfyApiClient

    entered = threading.Event()
    release = threading.Event()
    session = Mock()

    def get(url, *, timeout):
        if url.endswith("/queue"):
            assert timeout == (0.5, 1.5)
            return SimpleNamespace(
                status_code=200, json=lambda: {"queue_pending": [[0, "known-id"]]}
            )
        assert timeout == 10
        entered.set()
        assert release.wait(2)
        raise ReadTimeout()

    session.get.side_effect = get
    client = ComfyApiClient(session=session)
    token = CancelToken()
    backend = ComfyWorkflowVideoBackend()
    with ThreadPoolExecutor(1) as pool:
        try:
            result = pool.submit(
                backend._wait_for_history_entry, client, prompt_id="known-id", cancel_token=token
            )
            assert entered.wait(1)
            token.cancel()
            assert not result.done()
            release.set()
            with pytest.raises(CancellationError):
                result.result(1)
        finally:
            release.set()

    session.post.assert_called_once_with(
        "http://127.0.0.1:8188/queue", timeout=(0.5, 1.5), json={"delete": ["known-id"]}
    )


def test_cancel_during_dispatch_keeps_unknown_outcome_and_does_not_replay(monkeypatch, caplog):
    from requests.exceptions import ReadTimeout

    from src.api.http_transport import DispatchOutcomeUnknown
    from src.controller.runtime_state import CancelToken
    from src.video.comfy_api_client import ComfyApiClient

    token = CancelToken()
    session = Mock()

    def dispatch(*_args, **_kwargs):
        token.cancel()
        raise ReadTimeout()

    session.post.side_effect = dispatch
    session.get.return_value = SimpleNamespace(status_code=200, json=dict)
    backend = _shutdown_test_backend(ComfyApiClient(session=session), monkeypatch)
    with pytest.raises(DispatchOutcomeUnknown):
        backend._execute_on_runtime(
            None, SimpleNamespace(cancel_token=token), SimpleNamespace(), {}, "synthetic"
        )

    assert session.post.call_count == 1 and session.post.call_args.args[0].endswith("/prompt")
    assert "outcome is unknown" in caplog.text
