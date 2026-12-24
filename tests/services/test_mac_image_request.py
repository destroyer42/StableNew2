"""MAC-PROMPTPACK-IMAGE, package 1: the exact Mac request for one PromptPack picture. Fakes only."""

from __future__ import annotations

import io
import json
from unittest.mock import Mock

import pytest
from PIL import Image

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.image_backends.comfy_sdxl_prompts import PROMPT_STEPS_KEY, PROMPT_STEPS_VERSION
from src.queue.serial_attempt import (
    AttemptConflict,
    AttemptState,
    ReceiptOutcome,
    SerialAttempt,
    targeted,
)
from src.services.mac_image_request import (
    MacCheckpoint,
    MacImageRefusal,
    compile_mac_image,
    read_acknowledgement,
    read_receipt,
    verify_picture,
)
from src.utils.njr_identity import snapshot_envelope, snapshot_fingerprint
from src.video.serial_result_contract import sha256
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config

JOB = "job-mac-1"
MODEL = MacCheckpoint("approved_sdxl.safetensors", "a" * 64)
SDXL = Mock(return_value=CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ()))
SD15 = Mock(return_value=CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SD1, ()))
COMFY = {"image": {"backend_id": "comfyui"}}


def _record(**changes):
    config = {
        "model": "local_name",
        "width": 64,
        "height": 96,
        "clip_skip": 2,
        **changes.pop("extra_config", {}),
    }
    values = {
        "job_id": JOB,
        "prompt_pack_id": "pack-1",
        "prompt_pack_row_index": 0,
        "positive_prompt": "a (red:1.3) boat",
        "negative_prompt": "blurry",
        "config": config,
        "backend_options": COMFY,
        "stage_chain": (make_stage_config(steps=20, cfg_scale=6.5, model="local_name"),),
        "seed": 7,
        **changes,
    }
    return make_pipeline_njr(**values)


def _compile(record=None, **changes):
    record = record or _record()
    values = {
        "job_id": JOB,
        "attempt_id": "attempt-1",
        "checkpoint": MODEL,
        "selected_sha256": MODEL.sha256,
        "enabled": True,
        "family_lookup": SDXL,
        **changes,
    }
    return compile_mac_image(snapshot_envelope(JOB, record.to_dict()), **values)


def _json(data) -> bytes:
    return json.dumps(data).encode()


def _png(size=(64, 96), mode="RGB", kind="PNG") -> bytes:
    out = io.BytesIO()
    Image.new(mode, size).save(out, kind)
    return out.getvalue()


def _ack(request) -> dict:
    return {"prompt_id": request.prompt_id, "request_sha256": request.identity.request_sha256}


def _receipt(request, body: bytes = b"x", **changes) -> dict:
    return {
        **_ack(request),
        "checkpoint": {"file": MODEL.file, "sha256": MODEL.sha256},
        "status": "succeeded",
        "pictures": [
            {
                "node_id": "9",
                "type": "output",
                "name": f"{request.output_prefix}_00001_.png",
                "sha256": sha256(body),
            }
        ],
        **changes,
    }


# -- 1: the frozen graph and the job's identity --------------------------------------------------


def test_the_request_is_the_frozen_graph_with_the_jobs_own_values() -> None:
    record = _record()
    request = _compile(record)
    graph = json.loads(request.graph)
    assert graph["1"]["inputs"] == {"ckpt_name": MODEL.file}
    assert graph["3"]["inputs"]["stop_at_clip_layer"] == -2
    assert graph["4"]["inputs"]["text"] == "a (red:1.3) boat"  # weights reach the graph unchanged
    assert graph["5"]["inputs"]["text"] == "blurry"
    assert graph["6"]["inputs"] == {"width": 64, "height": 96, "batch_size": 1}
    sampler = graph["7"]["inputs"]
    assert (sampler["seed"], sampler["steps"], sampler["cfg"]) == (7, 20, 6.5)
    assert sampler["sampler_name"] == "euler_ancestral"
    assert graph["8"]["inputs"]["vae"] == ["1", 2]
    assert graph["9"]["inputs"]["filename_prefix"] == request.output_prefix
    assert request.identity.job_id == JOB
    assert request.identity.target_id == "mac_image"
    assert request.identity.request_sha256 == sha256(request.graph)
    assert request.identity.njr_fingerprint == snapshot_fingerprint(
        snapshot_envelope(JOB, record.to_dict())
    )


def test_the_same_attempt_rebuilds_the_same_request_and_another_does_not() -> None:
    first = _compile()
    assert _compile() == first
    other = _compile(attempt_id="attempt-2")
    assert other.prompt_id != first.prompt_id
    assert other.output_prefix != first.output_prefix


def test_a_snapshot_of_another_job_is_refused() -> None:
    with pytest.raises(MacImageRefusal, match="does not match"):
        _compile(job_id="job-other")


# -- 2: the checkpoint is a hash -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("file", "digest"),
    [
        ("../x.safetensors", "a" * 64),
        ("x.ckpt", "a" * 64),
        ("x.safetensors", "A" * 64),
        ("x.safetensors", ""),
    ],
)
def test_an_incomplete_checkpoint_pin_is_refused(file: str, digest: str) -> None:
    with pytest.raises(MacImageRefusal):
        MacCheckpoint(file, digest)


def test_a_job_for_another_file_is_refused_even_with_the_same_name() -> None:
    with pytest.raises(MacImageRefusal, match="not the checkpoint approved"):
        _compile(selected_sha256="b" * 64)


def test_the_attempt_is_bound_to_the_checkpoint() -> None:
    other = MacCheckpoint(MODEL.file, "b" * 64)
    changed = _compile(checkpoint=other, selected_sha256=other.sha256)
    assert changed.identity.prepared_input_sha256 != _compile().identity.prepared_input_sha256


def test_the_receipt_must_prove_the_checkpoint_hash() -> None:
    request = _compile()
    for found in ({"file": MODEL.file, "sha256": "b" * 64}, {"file": MODEL.file}, None):
        with pytest.raises(MacImageRefusal):
            read_receipt(request, _json(_receipt(request, checkpoint=found)))


# -- 3: exactly one PNG --------------------------------------------------------------------------


def test_one_matching_png_is_accepted() -> None:
    request, body = _compile(), _png()
    answer = read_receipt(request, _json(_receipt(request, body)))
    assert answer is not None
    receipt, picture = answer
    assert receipt.outcome is ReceiptOutcome.SUCCEEDED
    assert picture is not None
    verify_picture(request, picture, body)


def test_none_two_or_a_second_render_is_refused() -> None:
    request = _compile()
    one = _receipt(request)["pictures"][0]
    again = {**one, "name": f"{request.output_prefix}_00002_.png"}
    elsewhere = {**one, "name": "other/picture_00001_.png"}
    for pictures in ([], [one, one], [again], [elsewhere], [{**one, "type": "temp"}]):
        with pytest.raises(MacImageRefusal):
            read_receipt(request, _json(_receipt(request, pictures=pictures)))


@pytest.mark.parametrize(
    "body",
    [_png((96, 64)), _png(mode="RGBA"), _png(kind="JPEG"), _png()[:-30], b"not a picture"],
    ids=["size", "mode", "jpeg", "truncated", "garbage"],
)
def test_a_wrong_or_damaged_picture_is_refused(body: bytes) -> None:
    request = _compile()
    answer = read_receipt(request, _json(_receipt(request, body)))
    assert answer is not None and answer[1] is not None
    with pytest.raises(MacImageRefusal):
        verify_picture(request, answer[1], body)


def test_a_picture_with_another_hash_is_refused() -> None:
    request = _compile()
    answer = read_receipt(request, _json(_receipt(request, b"other")))
    assert answer is not None and answer[1] is not None
    with pytest.raises(MacImageRefusal, match="receipt names"):
        verify_picture(request, answer[1], _png())


# -- 4: a lost answer ----------------------------------------------------------------------------


def test_a_lost_answer_is_found_by_the_known_id_and_never_sent_again() -> None:
    unknown = SerialAttempt(_compile().identity).dispatch_intent()
    # After a restart: the stored job alone gives the id to look up.
    rebuilt = _compile()
    ack = read_acknowledgement(rebuilt, _json(_ack(rebuilt)))
    assert unknown.acknowledge(ack).state is AttemptState.ACKNOWLEDGED
    with pytest.raises(AttemptConflict, match="never resubmit"):
        unknown.dispatch_intent()


@pytest.mark.parametrize(
    "raw",
    [b"", b"[]", b"{", b'{"prompt_id":"x","prompt_id":"x"}', b"x" * 20_000],
)
def test_an_unreadable_answer_proves_nothing(raw: bytes) -> None:
    with pytest.raises(MacImageRefusal):
        read_acknowledgement(_compile(), raw)


def test_an_answer_for_another_request_is_refused() -> None:
    request, other = _compile(), _compile(attempt_id="attempt-2")
    for answer in (_ack(other), {**_ack(request), "request_sha256": "c" * 64}):
        with pytest.raises(MacImageRefusal, match="another request"):
            read_acknowledgement(request, _json(answer))


def test_pending_and_failed_are_told_apart() -> None:
    request = _compile()
    empty = {"checkpoint": None, "pictures": None}
    assert read_receipt(request, _json(_receipt(request, status="pending", **empty))) is None
    failed = read_receipt(request, _json(_receipt(request, status="failed", **empty)))
    assert failed is not None
    assert (failed[0].outcome, failed[1]) == (ReceiptOutcome.FAILED, None)
    with pytest.raises(MacImageRefusal, match="unknown outcome"):
        read_receipt(request, _json(_receipt(request, status="cancelled")))


# -- 5: everything else is refused before a send -------------------------------------------------


@pytest.mark.parametrize("stage", ["img2img", "adetailer", "upscale"])
def test_a_further_stage_is_refused(stage: str) -> None:
    chain = (make_stage_config(), make_stage_config(stage))
    with pytest.raises(MacImageRefusal, match="txt2img only"):
        _compile(_record(stage_chain=chain))


@pytest.mark.parametrize(
    "config",
    [
        {"txt2img": {"enable_hr": True}},
        {"use_refiner": True},
        {"controlnet_units": [{"enabled": True}]},
        {"adetailer_enabled": True},
        {"batch_size": 2},
        {"vae": "other.safetensors"},
        {"subseed_strength": 0.5},
    ],
    ids=["hires", "refiner", "controlnet", "face-pass", "batch", "vae", "variation"],
)
def test_an_unsupported_setting_is_refused(config: dict) -> None:
    with pytest.raises(MacImageRefusal):
        _compile(_record(extra_config=config))


@pytest.mark.parametrize(
    "text",
    [
        "a cat <lora:style:0.8>",
        "a cat <embedding:thing>",
        "a cat embedding:thing",
        "a __colour__ cat",
        "a {red|blue} cat",
        "a [red:blue:0.5] cat",
        "a [[slot]] cat",
        "a cat BREAK a dog",
        "a cat AND a dog",
    ],
)
@pytest.mark.parametrize("field", ["positive_prompt", "negative_prompt"])
def test_syntax_the_graph_cannot_carry_is_refused(field: str, text: str) -> None:
    with pytest.raises(MacImageRefusal) as caught:
        _compile(_record(**{field: text}))
    assert "cat" not in str(caught.value)  # the reason never quotes the prompt


@pytest.mark.parametrize(
    "changes",
    [
        {"prompt_pack_id": None},
        {"backend_options": {"image": {"backend_id": "forge_webui"}}},
        {"input_image_paths": ("in.png",)},
        {"images_per_prompt": 2},
        {"loop_count": 2},
        {"seed": -1},
        {"seed": None},
        {"positive_embeddings": ("thing",)},
        {"positive_prompt": " "},
    ],
    ids=lambda value: next(iter(value)),
)
def test_another_kind_of_job_is_refused(changes: dict) -> None:
    with pytest.raises(MacImageRefusal):
        _compile(_record(**changes))


def test_a_checkpoint_of_another_family_is_refused() -> None:
    with pytest.raises(MacImageRefusal):
        _compile(family_lookup=SD15)


def test_global_terms_must_be_fixed_in_the_job() -> None:
    record = _record(extra_metadata={PROMPT_STEPS_KEY: PROMPT_STEPS_VERSION})
    with pytest.raises(MacImageRefusal, match="global prompt terms"):
        _compile(record)


# -- 6: off by default ---------------------------------------------------------------------------


def test_the_route_is_off_unless_switched_on() -> None:
    snapshot = snapshot_envelope(JOB, _record().to_dict())
    with pytest.raises(MacImageRefusal, match="switched off"):
        compile_mac_image(
            snapshot,
            job_id=JOB,
            attempt_id="attempt-1",
            checkpoint=MODEL,
            selected_sha256=MODEL.sha256,
        )


def test_an_ordinary_picture_job_still_belongs_to_windows() -> None:
    assert targeted(_record()) is False
