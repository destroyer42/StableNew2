"""The job manifest records the extra modules Forge really had selected (FORGE-MODULES-IN-MANIFEST).

The canonical-path tests reuse the module-state harness: a stateful Forge-shaped fake, no WebUI or GPU.
"""

from __future__ import annotations

import json
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.api.client import SDWebUIClient
from src.api.forge_client import ForgeWebUIClient
from src.pipeline.forge_module_record import (
    OBSERVED_MODULES_KEY,
    manifest_extras,
    start_job_manifest_record,
)
from src.queue.job_model import JobStatus
from src.utils.image_metadata import build_payload_from_manifest
from tests.helpers.fake_webui_transport import FakeResponse, FakeWebUITransport
from tests.helpers.njr_queue_harness import run_njr_via_queue
from tests.integration.test_pr_img_forge_d110_module_state import (
    KLEIN,
    SDXL,
    _forge,
    _klein_njr,
    _qualified_klein_host,  # noqa: F401 - autouse: the Klein host and asset checks
    _sdxl_njr,
)

PATHS = [r"C:\models\VAE\sdxl_vae.safetensors", "/srv/models/text_encoder/clip_l.safetensors"]
NAMES = ["sdxl_vae.safetensors", "clip_l.safetensors"]


def _client(transport: FakeWebUITransport) -> ForgeWebUIClient:
    client = ForgeWebUIClient(base_url="http://127.0.0.1:7861", options_write_enabled=True)
    client._session.request = transport  # type: ignore[method-assign]
    client._options_min_interval_seconds = 0.0
    return client


def _transport(modules: object) -> FakeWebUITransport:
    transport = FakeWebUITransport(flavor="forge", modules=[{"model_name": n} for n in NAMES])
    transport.options["forge_additional_modules"] = modules
    return transport


def _recorded(client: object, **job_extra: object) -> dict | None:
    return manifest_extras(SimpleNamespace(client=client, _current_phone_settings=job_extra))


@pytest.mark.parametrize(
    ("selected", "expected"),
    [
        (PATHS, {"status": "read", "files": NAMES}),
        ([], {"status": "read", "files": []}),
        (None, {"status": "unknown"}),  # an answer without the option is not "none"
    ],
)
def test_read_back_is_recorded_as_file_names_and_costs_no_request(selected, expected) -> None:
    transport = _transport(selected)
    client = _client(transport)
    client.get_additional_modules()
    requests_before = len(transport.calls)

    assert _recorded(client, phone="kept") == {"phone": "kept", OBSERVED_MODULES_KEY: expected}
    assert len(transport.calls) == requests_before


@pytest.mark.parametrize("failure", ["http_error", "cooldown"])
def test_a_failed_read_is_unknown_not_the_earlier_answer(failure, monkeypatch) -> None:
    client = _client(_transport(PATHS))
    client.get_additional_modules()
    if failure == "cooldown":
        monkeypatch.setattr(client, "_resource_endpoint_on_cooldown", lambda endpoint: True)
    else:
        client._session.request = lambda *a, **k: FakeResponse({}, 500)  # type: ignore[method-assign]
        client.max_retries = 1

    with suppress(Exception):  # the client may raise on an HTTP error; either way nothing was read
        assert client.get_additional_modules() is None
    assert _recorded(client)[OBSERVED_MODULES_KEY] == {"status": "unknown"}


def test_a_write_that_is_not_read_back_leaves_unknown_never_the_requested_set() -> None:
    transport = _transport([])
    client = _client(transport)
    client.get_additional_modules()
    post = transport._post
    transport._post = lambda path, body: (  # type: ignore[method-assign]
        FakeResponse({}, 500) if path == "/sdapi/v1/options" else post(path, body)
    )
    client.max_retries = 1

    with suppress(Exception):
        client.set_additional_modules(NAMES)
    assert _recorded(client)[OBSERVED_MODULES_KEY] == {"status": "unknown"}


def test_a_new_job_does_not_inherit_the_last_read_back() -> None:
    client = _client(_transport(PATHS))
    client.get_additional_modules()
    pipeline = SimpleNamespace(client=client)

    start_job_manifest_record(pipeline, {"phone": 1})

    assert manifest_extras(pipeline) == {"phone": 1, OBSERVED_MODULES_KEY: {"status": "unknown"}}


def test_other_clients_get_no_field() -> None:
    client = SDWebUIClient(base_url="http://127.0.0.1:7860")

    assert _recorded(client, phone=1) == {"phone": 1}
    assert manifest_extras(SimpleNamespace(client=client)) is None


def _manifests(output: Path) -> list[dict]:
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(output.rglob("manifests/*.json"))
        if path.stem.count(".") == 0
    ]


def _run_into(output: Path, njr, transport, cls: type[SDWebUIClient] = ForgeWebUIClient):
    client = cls(base_url="http://127.0.0.1:7861", options_write_enabled=True)
    client._session.request = transport  # type: ignore[method-assign]
    client._options_min_interval_seconds = 0.0
    entry = run_njr_via_queue(njr, client, timeout_seconds=60.0, artifact_root=output)
    assert entry.status is JobStatus.COMPLETED, entry.error_message
    return _manifests(output)


@pytest.mark.parametrize(
    ("njr", "files"),
    [
        (lambda: _sdxl_njr(job_id="modules-none"), []),
        (
            lambda: _sdxl_njr(vae="sdxl_vae.safetensors", job_id="modules-vae"),
            ["sdxl_vae.safetensors"],
        ),
        (lambda: _sdxl_njr(chain=("txt2img", "adetailer", "upscale"), job_id="modules-chain"), []),
        (_klein_njr, ["flux2-vae.safetensors", "qwen_3_4b.safetensors"]),
    ],
)
def test_forge_job_manifest_holds_what_forge_reported(tmp_path: Path, njr, files) -> None:
    manifests = _run_into(tmp_path, njr(), _forge(checkpoint=KLEIN if njr is _klein_njr else SDXL))

    assert manifests
    for manifest in manifests:
        observed = manifest[OBSERVED_MODULES_KEY]
        assert observed["status"] == "read"
        assert sorted(observed["files"]) == files


def test_a1111_job_manifest_has_no_field(tmp_path: Path) -> None:
    transport = FakeWebUITransport(flavor="a1111", checkpoint="sdxl.safetensors")
    manifests = _run_into(
        tmp_path, _sdxl_njr(backend="a1111_webui", job_id="modules-a1111"), transport, SDWebUIClient
    )

    assert manifests
    assert all(OBSERVED_MODULES_KEY not in manifest for manifest in manifests)


def test_replay_payload_is_the_same_with_and_without_the_field(tmp_path: Path) -> None:
    old = {
        "model": "sdxl.safetensors",
        "vae": "Automatic",
        "final_prompt": "a lighthouse",
        "config": {},
    }
    new = {**old, OBSERVED_MODULES_KEY: {"status": "read", "files": NAMES}}

    def payload(manifest: dict) -> dict:
        built = build_payload_from_manifest(
            image_path=tmp_path / "a.png",
            run_dir=tmp_path,
            stage="txt2img",
            manifest=manifest,
            image_size=(8, 8),
        )
        return {key: value for key, value in built.items() if key != "created_utc"}

    assert payload(new) == payload(old)
