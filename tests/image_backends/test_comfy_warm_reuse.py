"""KLEIN-COMFY-OVERHEAD: what a warm ComfyUI image job asks the server, counted on fakes. No ComfyUI, no GPU."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from src.image_backends import comfy_warm_reuse
from src.image_backends.comfy_image_backend import HISTORY_POLL_SECONDS
from src.image_backends.comfy_image_readiness import ComfyInstallationStatus
from tests.helpers.comfy_image_fakes import FakeComfyClient, FakeManager, Pipeline, system_stats
from tests.image_backends.test_comfy_klein_profile import make_backend, object_info, request
from tests.image_backends.test_comfy_sdxl_warm_hold_382 import Rig as SdxlRig

pytestmark = pytest.mark.usefixtures("isolated_cwd")


class CountingClient(FakeComfyClient):
    def __init__(self) -> None:
        super().__init__(info=object_info(), stats=system_stats(), image_size=(1024, 1024))
        self.calls: list[str] = []

    def get_object_info(self) -> dict:
        self.calls.append("object_info")
        return super().get_object_info()

    def get_system_stats(self) -> dict:
        self.calls.append("system_stats")
        return super().get_system_stats()

    def queue_prompt(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append("prompt")
        return super().queue_prompt(payload)

    def get_history(self, prompt_id: str) -> dict:
        self.calls.append("history")
        return super().get_history(prompt_id)


class ReadyManager(FakeManager):
    """A fake owner that can say, without a request, that its child already passed the health check."""

    ready = True

    def serves_ready(self, *, required_flags: tuple[str, ...] = ()) -> bool:
        return self.ready and self.running


class Rig:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.model = tmp_path / "model.safetensors"
        self.model.write_bytes(b"weights")
        self.client = CountingClient()
        self.manager = ReadyManager()
        self.count = 0
        comfy_warm_reuse.forget()
        self.backend, _ = make_backend(tmp_path, self.client, warm_seconds=60.0)
        self.backend._injected_process_manager = self.backend._process_manager = self.manager
        status = ComfyInstallationStatus(
            True, (), {"model.safetensors": str(self.model)}, sha256_verified=True
        )
        self.backend._installation = lambda profile: status

    def run(self) -> Any:
        self.count += 1
        self.client.calls.clear()
        self.manager.required.clear()
        return self.backend.execute(
            Pipeline(),
            request(
                self.tmp_path,
                job_id=f"job-{self.count}",
                image_name=f"txt2img_p{self.count:02d}",
            ),
        )


def test_a_warm_job_sends_one_readiness_read_one_prompt_and_its_history(tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    cold = rig.run()

    assert rig.client.calls == ["object_info", "system_stats", "prompt", "history"]
    assert len(rig.manager.required) == 1  # the full health check

    warm = rig.run()

    assert rig.client.calls == ["system_stats", "prompt", "history"]
    assert rig.manager.required == []  # no second health check, so no /object_info from it either
    for result, reused in ((cold, False), (warm, True)):
        klein = result.raw_result["comfy_klein"]
        assert klein["object_info_reused"] is reused
        assert set(klein["timings_ms"]) == {
            "installation", "lease", "runtime_ready", "object_info", "system_stats",
            "generate", "download",
        }  # fmt: skip
        assert "publish" in result.backend_metadata["timings_ms"]


def test_a_changed_model_file_asks_comfyui_again(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.run()

    rig.model.write_bytes(b"other weights")
    rig.run()

    assert rig.client.calls.count("object_info") == 1


def test_an_owner_that_cannot_vouch_for_its_child_runs_the_full_health_check(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    rig.run()

    rig.manager.ready = False
    rig.run()

    assert len(rig.manager.required) == 1


def test_a_cold_job_after_a_release_asks_again(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.run()

    rig.backend._release_owned_runtime()
    rig.run()

    assert rig.client.calls.count("object_info") == 1
    assert len(rig.manager.required) == 1


def test_the_history_poll_adds_at_most_a_tenth_of_a_second() -> None:
    assert HISTORY_POLL_SECONDS <= 0.1


def test_the_sdxl_path_reuses_it_too_until_its_files_change(tmp_path: Path) -> None:
    comfy_warm_reuse.forget()
    rig = SdxlRig(tmp_path)
    reads: list[int] = []
    read = rig.client.get_object_info
    rig.client.get_object_info = lambda: reads.append(1) or read()

    first = rig.run()
    second = rig.run()

    assert len(reads) == 1
    assert first.raw_result["comfy_sdxl"]["object_info_reused"] is False
    assert second.raw_result["comfy_sdxl"]["object_info_reused"] is True
    assert "publish" in second.backend_metadata["timings_ms"]

    checkpoint = Path(second.raw_result["comfy_sdxl"]["assets"]["checkpoint"]["path"])
    stat = checkpoint.stat()
    os.utime(checkpoint, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    rig.run()

    assert len(reads) == 2
