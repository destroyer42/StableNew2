"""SR200-1: the IMAGE_REVIEW task. A picture goes only to an approved vision model, reduced and without metadata, and the
answer is closed ``stablenew.image_review.response/2`` enums or no suggestion at all."""

from __future__ import annotations

import base64
import io
import json
import threading

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from src.ai_assist import image_review
from src.ai_assist.contracts import (
    MAX_IMAGE_BYTES,
    AssistRequest,
    OutcomeCode,
    SuggestionKind,
)
from src.ai_assist.events import EventLog
from src.ai_assist.host import GenerationActivity
from src.ai_assist.image import MAX_IMAGE_EDGE, prepare_image
from src.ai_assist.paths import events_path
from src.ai_assist.remote_preview import VISION_MODELS, write_remote_approval
from src.ai_assist.remote_transport import MAX_REQUEST_BYTES
from src.ai_assist.service import AiAssistService, ServicePolicy

from .conftest import attest, idle, roomy
from .test_remote_preview import LFM, Worker, service_for
from .test_service_runtime import SpawnSpy

JPEG = b"\xff\xd8" + b"0" * 16
KIND = SuggestionKind.IMAGE_REVIEW

CLEAN = {
    "schema": image_review.RESPONSE_SCHEMA,
    "status": "ok",
    "kind": "image_review",
    "verdict": "clean",
    "findings": [],
    "subject_count": "1",
}
DEFECTIVE = {
    **CLEAN,
    "verdict": "defective",
    "findings": [
        {"category": "Hands", "region": "bottom_right"},
        {"category": "Face", "region": "top"},
        {"category": "Hands", "region": "bottom_right"},
    ],
    "subject_count": "2",
}
REFUSED = {"schema": image_review.RESPONSE_SCHEMA, "status": "refused", "refusal": "declined"}


def request(**more) -> AssistRequest:
    return AssistRequest("r1", KIND, **{"image_jpeg": JPEG, **more})


def generate_calls(worker: Worker) -> list:
    return [body for path, body in worker.calls if path == "/api/generate"]


# ----------------------------------------------------------------------------------------------------- the request


def test_the_picture_is_reduced_to_the_payload_limit_and_carries_no_metadata(tmp_path) -> None:
    info = PngInfo()
    info.add_text("parameters", "zzsecret prompt")
    path = tmp_path / "source.png"
    Image.new("RGBA", (3000, 1500), (10, 20, 30, 255)).save(path, pnginfo=info)
    data = prepare_image(path)
    assert len(data) <= MAX_IMAGE_BYTES and b"zzsecret" not in data
    with Image.open(io.BytesIO(data)) as result:
        assert result.format == "JPEG"
        assert max(result.size) == MAX_IMAGE_EDGE and not result.info.get("exif")
    assert request(image_jpeg=data).image_jpeg == data


def test_an_image_review_request_is_the_picture_alone() -> None:
    for bad in (b"", b"\x89PNG", b"\xff\xd8" + b"0" * MAX_IMAGE_BYTES):
        with pytest.raises(ValueError):
            request(image_jpeg=bad)
    with pytest.raises(ValueError):
        request(positive_text="the owner's prompt")
    with pytest.raises(ValueError):
        AssistRequest("r", SuggestionKind.PROMPT_REWRITE, "a barn", is_current=lambda: True)
    with pytest.raises(ValueError):
        request(is_current="yes")
    assert "0000" not in repr(request(is_current=lambda: True))


def test_the_wire_body_holds_the_reduced_picture_the_closed_schema_and_no_prompt_text(
    installation,
) -> None:
    worker = Worker()
    worker.output = json.dumps(CLEAN)
    service, _spy, _remote = service_for(installation, worker)
    outcome = service.run(request())
    assert outcome.ok
    body_bytes = generate_calls(worker)[-1]
    assert len(body_bytes) <= MAX_REQUEST_BYTES
    body = json.loads(body_bytes)
    assert body["images"] == [base64.b64encode(JPEG).decode()]
    assert body["prompt"] == image_review.IMAGE_REVIEW_PROMPT
    assert body["format"] == image_review.build_response_schema()
    assert body["stream"] is False and body["keep_alive"] == 0


def test_the_picture_is_never_recorded(installation) -> None:
    worker = Worker()
    worker.output = json.dumps(DEFECTIVE)
    service, _spy, _remote = service_for(installation, worker)
    assert service.run(request()).ok
    event = json.dumps(EventLog(events_path(installation.root)).tail(1)[0])
    assert base64.b64encode(JPEG).decode() not in event
    assert "Hands" not in event and "bottom_right" not in event
    assert '"kind": "image_review"' in event


# ------------------------------------------------------------------------------------------------------ the answer


def test_a_valid_answer_is_closed_enums_with_repeats_collapsed(installation) -> None:
    worker = Worker()
    worker.output = json.dumps(DEFECTIVE)
    service, _spy, _remote = service_for(installation, worker)
    outcome = service.run(request())
    assert outcome.ok and outcome.details["provider"] == "remote"
    answer = outcome.suggestion.image_review
    assert answer.verdict == "defective" and answer.subject_count == "2"
    assert [(f.category, f.region) for f in answer.findings] == [
        ("Hands", "bottom_right"),
        ("Face", "top"),
    ]
    assert outcome.suggestion.to_diagnostics()["review_findings"] == 2


def test_the_wire_check_accepts_what_the_schema_allows_and_the_parser_agrees() -> None:
    for document in (CLEAN, DEFECTIVE, REFUSED):
        result = image_review.parse_image_review(json.dumps(document))
        assert result.code in (OutcomeCode.SUGGESTION, OutcomeCode.REFUSED_BY_MODEL)


@pytest.mark.parametrize(
    ("raw", "code", "reason"),
    [
        (json.dumps(REFUSED), OutcomeCode.REFUSED_BY_MODEL, "refused_declined"),
        (
            json.dumps({**REFUSED, "refusal": "image_unreadable"}),
            OutcomeCode.REFUSED_BY_MODEL,
            "refused_image_unreadable",
        ),
        (json.dumps({**REFUSED, "refusal": "I cannot help"}), OutcomeCode.MALFORMED, "bad_refusal"),
        (json.dumps({**REFUSED, "note": "x"}), OutcomeCode.MALFORMED, "bad_refusal"),
        ("I'm sorry, I can't review that image.", OutcomeCode.MALFORMED, "not_json"),
        ("", OutcomeCode.MALFORMED, "not_json"),
        ("[1]", OutcomeCode.MALFORMED, "not_an_object"),
        ('{"schema": "x"}', OutcomeCode.MALFORMED, "bad_schema"),
        (json.dumps({**CLEAN, "kind": "pair_review"}), OutcomeCode.MALFORMED, "kind_mismatch"),
        (json.dumps({**CLEAN, "extra": 1}), OutcomeCode.MALFORMED, "bad_fields"),
        (json.dumps({**CLEAN, "verdict": "fine"}), OutcomeCode.MALFORMED, "bad_verdict"),
        (json.dumps({**CLEAN, "subject_count": "6"}), OutcomeCode.MALFORMED, "bad_subject_count"),
        (
            json.dumps({**CLEAN, "findings": [{"category": "Hands", "region": "top"}]}),
            OutcomeCode.MALFORMED,
            "bad_findings",
        ),
        (json.dumps({**DEFECTIVE, "findings": []}), OutcomeCode.MALFORMED, "bad_findings"),
        (
            json.dumps(
                {**DEFECTIVE, "findings": [{"category": "Prompt adherence", "region": "top"}]}
            ),
            OutcomeCode.MALFORMED,
            "bad_finding",
        ),
        (
            json.dumps({**DEFECTIVE, "findings": [{"category": "Hands", "region": "upper left"}]}),
            OutcomeCode.MALFORMED,
            "bad_finding",
        ),
        (
            json.dumps(
                {
                    **DEFECTIVE,
                    "findings": [{"category": "Hands", "region": "top", "why": "six fingers"}],
                }
            ),
            OutcomeCode.MALFORMED,
            "bad_finding",
        ),
        (
            json.dumps(
                {**DEFECTIVE, "findings": [{"category": "Hands", "region": "top"}] * 7}
                | {"findings": [{"category": c, "region": "top"} for c in image_review.CATEGORIES]}
                | {"findings": [{"category": "Face", "region": r} for r in image_review.REGIONS]}
            ),
            OutcomeCode.MALFORMED,
            "bad_findings",
        ),
        (
            '{"schema": "' + image_review.RESPONSE_SCHEMA + '", "schema": "again"}',
            OutcomeCode.MALFORMED,
            "not_json",
        ),
        ('{"verdict": NaN}', OutcomeCode.MALFORMED, "not_json"),
        (" " * (image_review.MAX_RESPONSE_BYTES + 1), OutcomeCode.MALFORMED, "response_too_large"),
    ],
)
def test_a_refused_or_malformed_answer_gives_no_suggestion(installation, raw, code, reason) -> None:
    worker = Worker()
    worker.output = raw
    service, _spy, _remote = service_for(installation, worker)
    outcome = service.run(request())
    assert (outcome.code, outcome.reason) == (code, reason)
    assert outcome.suggestion is None and not outcome.ok
    # Never replayed: one generation call, even for a malformed answer.
    assert len(generate_calls(worker)) == 1


def test_a_truncated_answer_is_malformed_not_a_suggestion(installation) -> None:
    worker = Worker()
    worker.output = json.dumps(DEFECTIVE)[:40]
    service, _spy, _remote = service_for(installation, worker)
    outcome = service.run(request())
    assert outcome.code is OutcomeCode.MALFORMED and outcome.suggestion is None


def test_the_port_matches_the_qualification_harness_and_reviews_own_categories() -> None:
    from src.review.findings import Category
    from tools.qualification.vl220 import eval2

    # The product names its schema without the harness name (a guard forbids "vl220" in src/); same shape otherwise.
    assert image_review.RESPONSE_SCHEMA == eval2.RESPONSE_SCHEMA.replace("vl220", "image_review")
    assert image_review.CATEGORIES == eval2.CATEGORIES
    assert set(image_review.CATEGORIES) == {c.value for c in Category} - {Category.PROMPT.value}
    assert image_review.REGIONS == eval2.REGIONS
    assert image_review.VERDICTS == eval2.VERDICTS
    assert image_review.SUBJECT_COUNTS == eval2.SUBJECT_COUNTS
    assert image_review.REFUSALS == eval2.REFUSALS
    assert image_review.MAX_ANSWER_FINDINGS == eval2.MAX_ANSWER_FINDINGS
    assert image_review.MAX_RESPONSE_BYTES == eval2.MAX_RESPONSE_BYTES
    assert image_review.IMAGE_REVIEW_PROMPT == eval2.IMAGE_PROMPT
    harness = json.dumps(eval2.build_response_schema(eval2.KIND_IMAGE)).replace(
        eval2.RESPONSE_SCHEMA, image_review.RESPONSE_SCHEMA
    )
    assert image_review.build_response_schema() == json.loads(harness)


# ------------------------------------------------------------------------------------------ models and the worker


def test_only_a_vision_model_is_ever_sent_the_picture(installation) -> None:
    assert "lfm3:1.7b" not in VISION_MODELS
    worker = Worker()
    service, spy, remote = service_for(installation, worker)
    write_remote_approval(installation.root, LFM)
    remote.select_model(LFM)
    outcome = service.run(request())
    assert (outcome.code, outcome.reason) == (OutcomeCode.UNAVAILABLE, "image_model_unsupported")
    assert not generate_calls(worker) and outcome.suggestion is None and spy.calls == 0


def test_the_local_runtime_is_never_given_the_picture(installation) -> None:
    spy = SpawnSpy()
    attest(installation)
    service = AiAssistService(
        root=installation.root,
        runtime_manifest=installation.manifest,
        registry=installation.registry,
        activity_provider=idle,
        memory_probe=roomy,
        runtime=installation.runtime(spy),
        policy=ServicePolicy(allow_preview=True, strict_offline=True),
    )
    outcome = service.run(request())
    assert (outcome.code, outcome.reason) == (OutcomeCode.UNAVAILABLE, "image_needs_remote")
    assert spy.calls == 0


def test_a_lost_connection_does_not_fall_back_to_a_local_attempt(installation) -> None:
    worker = Worker()
    worker.failures["/api/generate"] = "disconnected"
    service, spy, _remote = service_for(installation, worker)
    outcome = service.run(request())
    assert outcome.code is OutcomeCode.UNAVAILABLE and outcome.reason == "remote_disconnected"
    assert spy.calls == 0 and outcome.details.get("fallback") is False


def test_a_running_job_and_a_gpu_quarantine_do_not_stop_a_remote_review_d24(installation) -> None:
    worker = Worker()
    worker.output = json.dumps(CLEAN)

    def busy() -> GenerationActivity:
        return GenerationActivity(running_jobs=2, gpu_quarantined=True)

    service, spy, _remote = service_for(installation, worker, activity=busy)
    outcome = service.run(request())
    assert outcome.ok and spy.calls == 0 and len(generate_calls(worker)) == 1


def test_a_touchup_on_the_worker_gpu_always_wins(installation) -> None:
    worker = Worker()
    worker.output = json.dumps(CLEAN)
    service, _spy, _remote = service_for(installation, worker)
    state = {"busy": True}
    service._worker_busy = lambda: state["busy"]
    outcome = service.run(request())
    assert (outcome.code, outcome.reason) == (
        OutcomeCode.GENERATION_ACTIVE,
        "worker_touchup_running",
    )
    assert (
        not worker.calls and outcome.suggestion is None
    )  # nothing was sent, not even a health probe
    state["busy"] = False
    assert service.run(request()).ok


def test_an_unreadable_touchup_state_counts_as_busy(installation) -> None:
    worker = Worker()
    service, _spy, _remote = service_for(installation, worker)

    def broken() -> bool:
        raise RuntimeError("lane unreachable")

    service._worker_busy = broken
    outcome = service.run(request())
    assert outcome.reason == "worker_touchup_running" and not worker.calls


def test_a_touchup_does_not_stop_other_kinds_of_request(installation) -> None:
    worker = Worker()
    service, _spy, _remote = service_for(installation, worker)
    service._worker_busy = lambda: True
    outcome = service.run(
        AssistRequest("t", SuggestionKind.PROMPT_REWRITE, "a barn <lora:barn:0.8>")
    )
    assert outcome.code is not OutcomeCode.GENERATION_ACTIVE


# ----------------------------------------------------------------------------------------------- stale results


def test_a_stale_request_is_dropped_before_anything_is_sent(installation) -> None:
    worker = Worker()
    service, spy, _remote = service_for(installation, worker)
    outcome = service.run(request(is_current=lambda: False))
    assert (outcome.code, outcome.reason) == (OutcomeCode.CANCELLED, "stale_request")
    assert not worker.calls and spy.calls == 0


def test_an_answer_that_arrives_after_the_epoch_moved_is_dropped(installation) -> None:
    worker = Worker()
    worker.output = json.dumps(DEFECTIVE)
    epoch = {"now": 1}
    asked_at = epoch["now"]
    service, _spy, _remote = service_for(installation, worker)
    worker.before_response = lambda _token: epoch.update(now=2)
    outcome = service.run(request(is_current=lambda: epoch["now"] == asked_at))
    assert (outcome.code, outcome.reason) == (OutcomeCode.CANCELLED, "stale_result")
    assert outcome.suggestion is None and len(generate_calls(worker)) == 1


def test_a_current_answer_is_delivered_and_a_failing_currency_check_drops_it(installation) -> None:
    worker = Worker()
    worker.output = json.dumps(CLEAN)
    service, _spy, _remote = service_for(installation, worker)
    assert service.run(request(is_current=lambda: True)).ok

    def broken() -> bool:
        raise RuntimeError("epoch unreadable")

    outcome = service.run(request(is_current=broken))
    assert outcome.reason == "stale_request" and outcome.suggestion is None


def test_a_stale_answer_reaches_a_submit_callback_as_cancelled(installation) -> None:
    worker = Worker()
    worker.output = json.dumps(DEFECTIVE)
    service, _spy, _remote = service_for(installation, worker)
    live = {"on": True}
    worker.before_response = lambda _token: live.update(on=False)
    done: list = []
    delivered = threading.Event()

    def deliver(outcome) -> None:
        done.append(outcome)
        delivered.set()

    submission = service.submit(request(is_current=lambda: live["on"]), deliver)
    assert submission.accepted
    assert delivered.wait(10.0)
    assert service.shutdown(10.0)
    assert [(o.code, o.reason) for o in done] == [(OutcomeCode.CANCELLED, "stale_result")]
