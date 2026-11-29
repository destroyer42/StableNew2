"""OPTIONS-RETRY: one slow or failed ``GET /sdapi/v1/options`` must not refuse an image stage.

The identity probe is re-run, bounded, only for missing evidence; contradiction still refuses at once and a persistent
failure still refuses. Deterministic: fake endpoint, fake clock, no I/O.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
import requests

from src.api.forge_client import ForgeWebUIClient
from src.api.webui_identity_attestation import (
    IDENTITY_REPROBE_BACKOFF_SECONDS,
    ManagedWebUIIdentityAttestor,
)
from src.api.webui_runtime_identity import (
    FORGE_WEBUI_IDENTITY,
    WebUIRuntimeIdentityMismatch,
    probe_runtime_identity,
)
from src.image_backends import ForgeWebUIImageBackend, ImageExecutionRequest

pytestmark = pytest.mark.usefixtures("isolated_cwd")

ENDPOINT = "http://127.0.0.1:7871"
FORGE_OPTIONS = {"forge_additional_modules": [], "forge_preset": "sd", "sd_model_checkpoint": "m"}
NOT_FORGE_OPTIONS = {"sd_model_checkpoint": "m"}  # readable, but no Forge keys: contradiction
SLOW = TimeoutError("read timed out")


class Endpoint:
    """The real classification over scripted ``/options`` answers; the last one repeats."""

    def __init__(self, *options: Any) -> None:
        self.script = list(options)
        self.options_reads = 0

    def fetch(self, path: str) -> Any:
        if path.endswith("/options"):
            answer = self.script[min(self.options_reads, len(self.script) - 1)]
            self.options_reads += 1
            if isinstance(answer, Exception):
                raise answer
            return answer
        if path.endswith("/sd-modules"):
            return []
        return None


class Stage:
    """A Forge image stage on an endpoint StableNew holds no attestation for (the harness case)."""

    def __init__(self, tmp_path: Path, *options: Any) -> None:
        self.endpoint = Endpoint(*options)
        self.now = 0.0
        self.sleeps: list[float] = []
        attestor = ManagedWebUIIdentityAttestor(
            manager_getter=lambda: None, clock=lambda: self.now, sleeper=self._sleep
        )
        transition = Mock()
        transition.prepare_for.return_value = Mock(ready=True)
        self.backend = ForgeWebUIImageBackend(transition=transition, identity_attestor=attestor)
        output = tmp_path / "txt2img.png"
        output.write_bytes(b"png")
        self.pipeline = Mock()
        self.pipeline.run_txt2img_stage.return_value = {
            "path": str(output),
            "all_paths": [str(output)],
        }
        self.pipeline.client = SimpleNamespace(
            base_url=ENDPOINT,
            probe_runtime_identity=lambda: probe_runtime_identity(self.endpoint.fetch),
            get_additional_modules=lambda: [],
            set_additional_modules=lambda selection: True,
        )
        self.tmp_path = tmp_path

    def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def run(self) -> Any:
        return self.backend.execute(
            self.pipeline,
            ImageExecutionRequest(
                backend_id=FORGE_WEBUI_IDENTITY,
                stage_name="txt2img",
                stage_config={},
                output_dir=self.tmp_path,
                image_name="x",
                prompt="p",
                job_id="job-1",
            ),
        )

    @property
    def dispatches(self) -> int:
        return self.pipeline.run_txt2img_stage.call_count


@pytest.mark.parametrize("failures", [1, 2])
def test_a_slow_options_read_is_retried_and_the_job_runs_with_a_recorded_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, failures: int
) -> None:
    stage = Stage(tmp_path, *[SLOW] * failures, FORGE_OPTIONS)

    with caplog.at_level(logging.WARNING):
        result = stage.run()

    assert stage.dispatches == 1
    assert stage.endpoint.options_reads == failures + 1
    assert stage.sleeps == list(IDENTITY_REPROBE_BACKOFF_SECONDS[:failures])
    warned = [r.getMessage() for r in caplog.records if "job=job-1" in r.getMessage()]
    assert len(warned) == failures and all("options_unavailable" in line for line in warned)
    assert len(result.backend_metadata["identity_reprobes"]) == failures
    statuses = [c.args[0] for c in stage.pipeline._emit_status_update.call_args_list]
    assert [s["job_id"] for s in statuses] == ["job-1"] * failures


def test_a_first_time_answer_is_never_reprobed(tmp_path: Path) -> None:
    stage = Stage(tmp_path, FORGE_OPTIONS)

    result = stage.run()

    assert stage.endpoint.options_reads == 1 and stage.sleeps == []
    assert "identity_reprobes" not in result.backend_metadata


def test_a_persistent_failure_still_refuses_after_the_bounded_retries(tmp_path: Path) -> None:
    stage = Stage(tmp_path, SLOW)

    with pytest.raises(WebUIRuntimeIdentityMismatch, match="options_unavailable.*reprobes=2"):
        stage.run()

    assert stage.dispatches == 0
    assert stage.endpoint.options_reads == 1 + len(IDENTITY_REPROBE_BACKOFF_SECONDS)


@pytest.mark.parametrize("script", [(NOT_FORGE_OPTIONS,), (SLOW, NOT_FORGE_OPTIONS, FORGE_OPTIONS)])
def test_a_readable_mismatch_refuses_at_once(tmp_path: Path, script: tuple[Any, ...]) -> None:
    stage = Stage(tmp_path, *script)

    with pytest.raises(WebUIRuntimeIdentityMismatch):
        stage.run()

    assert stage.dispatches == 0
    assert stage.endpoint.options_reads == min(len(script), 2)


def test_no_retry_starts_once_the_time_bound_is_spent(tmp_path: Path) -> None:
    stage = Stage(tmp_path, SLOW)
    original = stage.endpoint.fetch

    def very_slow(path: str) -> Any:
        if path.endswith("/options"):
            stage.now += 20.0
        return original(path)

    stage.endpoint.fetch = very_slow  # type: ignore[method-assign]

    with pytest.raises(WebUIRuntimeIdentityMismatch):
        stage.run()

    assert (
        stage.endpoint.options_reads == 2
    )  # the first probe and one re-probe that used up the bound


def test_the_dispatch_readbacks_already_retry_a_timed_out_options_read_at_the_http_layer() -> None:
    """``get_options`` / ``get_additional_modules`` (the pre-dispatch readbacks) are not single-shot."""

    client = ForgeWebUIClient(base_url=ENDPOINT, backoff_factor=0.0, jitter=0.0)
    for read, expected in (
        (client.get_options, FORGE_OPTIONS),
        (client.get_additional_modules, []),
    ):
        response = Mock(status_code=200)
        response.json.return_value = FORGE_OPTIONS
        session = Mock()
        session.request.side_effect = [requests.ReadTimeout("slow"), response]
        client._session = session
        client._reset_http_session = lambda: None  # keep the scripted session after the timeout

        assert read() == expected
        assert session.request.call_count == 2
