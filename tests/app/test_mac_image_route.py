"""MAC-PROMPTPACK-IMAGE, packages 3 and 4: consent, dispatch and collection. Real queue and worker, fake Mac."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PIL import Image

from src.app.runtime_stack import build_queue_stack
from src.controller.job_service import JobService
from src.pipeline.pipeline_runner import PipelineRunner
from src.queue.job_model import JobStatus
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import (
    CONSENT_KEY,
    AttemptConflict,
    AttemptState,
    serial_stages,
    targeted,
)
from src.queue.serial_attempt_repository import read_attempt, read_binding_snapshot
from src.queue.serial_attempt_runtime import SerialRoute, SerialRoutes
from src.queue.video_backend_failure import runs_on_comfy
from src.services import mac_image_collector, mac_image_link
from src.services.mac_image_consent import (
    CHECKPOINT_FILES,
    CHECKPOINT_SHA256,
    MacImageApproval,
    bind_mac_image,
)
from src.services.mac_image_link import MacImageObservation
from src.services.mac_image_request import MacCheckpoint, MacImageRefusal
from src.services.mac_image_route import MacImageRoute
from src.services.serial_pilot import awaiting_receipt, release_mac_job
from src.state.output_routing import classify_njr_output_route, get_output_route_root
from src.utils.image_metadata import extract_embedded_metadata
from src.video.serial_mac_forward import MacApproval
from src.video.serial_result_contract import sha256
from tests.helpers.serial_pilot import pilot_job
from tests.services.test_mac_image_request import JOB, _png, _record

PINS = MacApproval("a" * 64, 15001, 15002, "b" * 64, "c" * 64, "d" * 64, 1024)
CHECKPOINT = MacCheckpoint(CHECKPOINT_FILES[0], CHECKPOINT_SHA256)
APPROVAL = MacImageApproval(PINS, CHECKPOINT)
PROOF = MacImageObservation(
    started_at=10.0,
    channel_id="channel",
    target_id="mac_image",
    peer_sha256="a" * 64,
    strict_host_check=True,
    listener=("127.0.0.1", 15001),
    destination=("127.0.0.1", 15002),
    runtime_sha256="b" * 64,
    device="mps",
    node_schema_sha256="c" * 64,
    helper_sha256="d" * 64,
    checkpoint_file=CHECKPOINT.file,
    checkpoint_sha256=CHECKPOINT.sha256,
    pressure="normal",
    available_bytes=2048,
    render_idle=True,
    inference_idle=True,
)


class FakeMac:
    """Counts sends. It renders a request it was sent, also when its answer is lost."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.sent: list[tuple[str, bytes, AttemptState]] = []
        self.proofs: list[MacImageObservation] = []
        self.known: dict[str, str] = {}
        self.lose_answer = False
        self.receives = True
        self.outcome = "succeeded"
        self.body = self.named = _png()
        self.copies = 1
        self.drop_picture = False

    def observe(self, *, deadline):
        self.calls.append("observe")
        return self.proofs.pop(0) if self.proofs else PROOF

    def _ack(self, prompt_id):
        return {"prompt_id": prompt_id, "request_sha256": self.known[prompt_id]}

    def submit(self, channel_id, *, prompt_id, graph, deadline):
        self.calls.append("submit")
        self.sent.append((prompt_id, graph, read_attempt(self.repo, JOB).state))
        if self.receives:
            self.known[prompt_id] = sha256(graph)
        if self.lose_answer:
            raise ConnectionResetError("private transport details")
        return json.dumps(self._ack(prompt_id)).encode()

    def lookup(self, channel_id, prompt_id, *, deadline):
        self.calls.append("lookup")
        return json.dumps(self._ack(prompt_id)).encode() if prompt_id in self.known else None

    def receipt(self, channel_id, prompt_id, *, deadline):
        self.calls.append("receipt")
        data = {
            **self._ack(prompt_id),
            "checkpoint": None,
            "status": self.outcome,
            "pictures": None,
        }
        if self.outcome == "succeeded":
            prefix = json.loads(self.sent[0][1])["9"]["inputs"]["filename_prefix"]
            data["checkpoint"] = {"file": CHECKPOINT.file, "sha256": CHECKPOINT.sha256}
            data["pictures"] = [
                {
                    "node_id": "9",
                    "type": "output",
                    "name": f"{prefix}_00001_.png",
                    "sha256": sha256(self.named),
                }
            ] * self.copies
        return json.dumps(data).encode()

    def picture(self, channel_id, prompt_id, name, *, limit, deadline):
        self.calls.append("picture")
        assert prompt_id in self.known and name.endswith("_00001_.png")
        if self.drop_picture:
            raise ConnectionResetError("private transport details")
        return self.body

    def close(self):
        self.calls.append("close")


def join(runner) -> None:
    for thread in runner.active_worker_threads():
        thread.join(60)
    assert runner.is_quiescent()


@pytest.fixture
def stack(tmp_path, monkeypatch):
    mac = FakeMac()
    # No local pipeline collaborators: any local render or cleanup would fail.
    pipeline = object.__new__(PipelineRunner)
    monkeypatch.setattr(PipelineRunner, "_pack_folder_cache", {})
    route = MacImageRoute(
        pipeline,
        APPROVAL,
        lambda: mac,
        enabled=True,
        model_sha256=lambda _name: CHECKPOINT_SHA256,
        clock=lambda: 10.0,
        receipt_wait_seconds=0.0,
    )
    opened, local, history = [], [], []

    def open_stack(*slots):
        repo = JobRepository(tmp_path / "jobs.sqlite")
        mac.repo = repo
        repo.register_callback(history.append)
        _, queue, runner = build_queue_stack(
            repository=repo,
            run_callable=lambda job: local.append(job.job_id) or {"success": True},
            on_status_change=lambda *_: None,
            poll_interval=0.02,
            serial_routes=tuple(filter(None, slots or (route,))),
        )
        opened.append((repo, runner))
        return JobService(queue, runner, repo, require_normalized_records=True)

    def reopen(*slots):
        repo, runner = opened[-1]
        runner.stop()
        repo.close()
        service = open_stack(*slots)
        join(service.runner)
        return service

    yield SimpleNamespace(
        mac=mac,
        route=route,
        service=open_stack(),
        reopen=reopen,
        local=local,
        history=history,
        tmp=tmp_path,
    )
    for repo, runner in reversed(opened):
        runner.stop()
        repo.close()


def run(s) -> None:
    preview = s.route.preview(_record(path_output_dir=str(s.tmp / "output")))
    assert s.route.queue_preview(s.service, preview, confirmed=True) == [JOB]
    assert s.service.run_next_now()
    join(s.service.runner)


def row(service):
    return service.history_store.get_job_model(JOB)


def pictures(s) -> list:
    return sorted((s.tmp / "output").rglob("*.png"))


def completions(s) -> int:
    return sum(entry.status == JobStatus.COMPLETED for entry in s.history)


def recheck(service) -> None:
    assert service.runner.reconcile_serial()
    join(service.runner)


def held(s, reason) -> None:
    """The slot stays taken, the owner reads our reason, and nothing is asked again by itself."""
    assert row(s.service).status == JobStatus.RUNNING
    assert reason in s.route.holds[JOB] and "private" not in s.route.holds[JOB]
    assert not awaiting_receipt(s.service.job_queue, JOB)
    assert not s.local and len(s.mac.sent) == 1 and not completions(s)


def test_one_confirmed_picture_is_sent_once_and_lands_once(stack) -> None:
    s = stack
    run(s)
    # The checkpoint is read again in the observation right before the one send.
    assert s.mac.calls[:3] == ["observe", "observe", "submit"]
    ((prompt_id, graph, state),) = s.mac.sent
    assert state == AttemptState.DISPATCH_UNKNOWN  # the durable mark came first
    attempt = read_attempt(s.mac.repo, JOB)
    request = bind_mac_image(
        read_binding_snapshot(s.mac.repo, JOB), JOB, attempt.identity.attempt_id
    )
    assert (request.identity, request.prompt_id, request.graph) == (
        attempt.identity,
        prompt_id,
        graph,
    )
    assert attempt.state == AttemptState.COMPLETED
    assert s.mac.calls.count("picture") == 1 and JOB not in s.route.holds
    done = row(s.service)
    assert done.status == JobStatus.COMPLETED and completions(s) == 1
    # The PC's own place and names: run folder, picture, manifest beside it, StableNew's records inside.
    (picture,) = pictures(s)
    (variant,) = done.result["variants"]
    manifest = picture.parent / "manifests" / f"{picture.stem}.json"
    assert picture.parent.parent == get_output_route_root(
        s.tmp / "output", classify_njr_output_route(done._normalized_record)
    )
    assert variant["path"] == str(picture) and variant["manifest_path"] == str(manifest)
    assert done.result["output_dir"] == str(picture.parent)
    assert done.result["metadata"]["replay_descriptor"]["primary_path"] == str(picture)
    saved = json.loads(manifest.read_text(encoding="utf-8"))
    assert saved["mac_image"]["picture_sha256"] == sha256(s.mac.body)
    assert (saved["model"], saved["seed"], saved["config"]["steps"]) == ("local_name", 7, 20)
    read = extract_embedded_metadata(picture)
    assert read.status == "ok" and read.payload["job_id"] == JOB
    with Image.open(picture) as image:
        assert image.size == (64, 96)
    assert not (s.tmp / "stablenew-mac-staging").exists()
    s.service.queue.submit(pilot_job(s.tmp, "local", None))
    assert s.service.queue.claim_next_job().job_id == "local"  # the slot is free again
    assert not s.local


def test_a_dropped_picture_is_fetched_again_after_a_restart_and_never_sent_again(stack) -> None:
    s = stack
    s.mac.drop_picture = True
    run(s)
    assert read_attempt(s.mac.repo, JOB).state == AttemptState.RECEIPT_READY
    assert not pictures(s) and not completions(s)
    assert awaiting_receipt(s.service.job_queue, JOB)  # a lost connection may come back
    s.mac.drop_picture = False
    s.reopen()
    assert read_attempt(s.mac.repo, JOB).state == AttemptState.COMPLETED
    assert len(pictures(s)) == len(s.mac.sent) == completions(s) == 1


def _stop_before_history(s, monkeypatch) -> None:
    """The picture is published, then the app stops before the History write."""
    with monkeypatch.context() as patch:
        patch.setattr(
            mac_image_collector.MacPictureCollector,
            "_result",
            lambda *_: (_ for _ in ()).throw(MacImageRefusal("stopped")),
        )
        run(s)
    assert len(pictures(s)) == 1 and not completions(s)
    assert read_attempt(s.mac.repo, JOB).state == AttemptState.RECEIPT_READY
    s.mac.calls.clear()


def test_a_finished_publication_completes_after_a_restart_without_the_mac(
    stack, monkeypatch
) -> None:
    s = stack
    _stop_before_history(s, monkeypatch)
    before = pictures(s)[0].read_bytes()
    s.reopen()
    assert read_attempt(s.mac.repo, JOB).state == AttemptState.COMPLETED
    assert not s.mac.calls  # not even a connection
    assert pictures(s)[0].read_bytes() == before and completions(s) == 1


@pytest.mark.parametrize("damage", ["picture", "manifest", "receipt"])
def test_a_wrong_file_in_its_place_is_never_replaced(stack, monkeypatch, damage) -> None:
    s = stack
    _stop_before_history(s, monkeypatch)
    (picture,) = pictures(s)
    manifest = picture.parent / "manifests" / f"{picture.stem}.json"
    if damage == "picture":
        picture.write_bytes(_png(mode="L"))
    elif damage == "manifest":
        manifest.unlink()
    else:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["mac_image"]["receipt"]["receipt_sha256"] = "0" * 64
        manifest.write_text(json.dumps(data), encoding="utf-8")
    before = picture.read_bytes()
    s.service = s.reopen()
    held(s, "saved picture" if damage == "picture" else "another file")
    assert not s.mac.calls and pictures(s)[0].read_bytes() == before


def test_a_stop_between_manifest_and_picture_is_finished_with_one_picture(
    stack, monkeypatch
) -> None:
    s = stack

    def full(*_):
        raise OSError(28, "private path")

    with monkeypatch.context() as patch:
        patch.setattr(mac_image_collector, "_publish_new", full)
        run(s)
    held(s, "could not be saved")
    assert not pictures(s) and len(list((s.tmp / "output").rglob("*.json"))) == 1
    recheck(s.service)
    assert read_attempt(s.mac.repo, JOB).state == AttemptState.COMPLETED
    assert len(pictures(s)) == completions(s) == 1


def test_another_picture_under_the_same_name_is_kept(stack, monkeypatch) -> None:
    s = stack
    publish = mac_image_collector._publish_new

    def taken(staged, target):
        target.write_bytes(b"someone else's")
        publish(staged, target)

    monkeypatch.setattr(mac_image_collector, "_publish_new", taken)
    run(s)
    held(s, "saved picture")
    assert [path.read_bytes() for path in pictures(s)] == [b"someone else's"]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"body": _png((64, 64))}, "not the one the Mac's receipt names"),
        ({"body": _png((64, 64)), "named": _png((64, 64))}, "another size"),
        ({"copies": 2}, "exactly one picture"),
        ({"copies": 0}, "exactly one picture"),
    ],
)
def test_a_picture_that_fails_a_check_is_not_published(stack, change, reason) -> None:
    s = stack
    for name, value in change.items():
        setattr(s.mac, name, value)
    run(s)
    held(s, reason)
    assert not pictures(s) and s.mac.calls.count("picture") <= 1


def test_a_picture_over_the_limit_is_refused(stack, monkeypatch) -> None:
    monkeypatch.setattr(mac_image_link, "MAX_PICTURE_BYTES", len(stack.mac.body) - 1)
    run(stack)
    held(stack, "too large")
    assert not pictures(stack)


def test_a_receipt_that_changed_during_a_restart_is_refused(stack) -> None:
    s = stack
    s.mac.drop_picture = True
    run(s)
    s.mac.drop_picture, s.mac.body = False, _png((64, 96), kind="PNG") + b"x"
    s.mac.named = s.mac.body
    s.service = s.reopen()
    held(s, "changed its receipt")
    assert not pictures(s)


def test_a_failed_mac_render_fails_the_job_and_frees_the_slot(stack) -> None:
    s = stack
    s.mac.outcome = "failed"
    run(s)
    assert row(s.service).status == JobStatus.FAILED
    s.service.queue.submit(pilot_job(s.tmp, "local", None))
    assert s.service.queue.claim_next_job().job_id == "local"
    assert len(s.mac.sent) == 1 and not s.local


@pytest.mark.parametrize("restart", [False, True])
def test_a_lost_answer_is_looked_up_and_never_sent_again(stack, restart) -> None:
    s = stack
    s.mac.lose_answer = True
    run(s)
    assert read_attempt(s.mac.repo, JOB).state == AttemptState.DISPATCH_UNKNOWN
    if restart:
        s.reopen()
    else:
        recheck(s.service)
    assert read_attempt(s.mac.repo, JOB).state == AttemptState.COMPLETED
    assert len(pictures(s)) == completions(s) == 1
    assert s.mac.calls.count("submit") == s.mac.calls.count("lookup") == 1


def test_a_send_the_mac_does_not_know_stays_held_until_the_owner_releases_it(stack) -> None:
    s = stack
    s.mac.lose_answer, s.mac.receives = True, False
    run(s)
    service = s.reopen()
    assert service.runner.reconcile_serial()
    join(service.runner)
    assert read_attempt(s.mac.repo, JOB).state == AttemptState.DISPATCH_UNKNOWN
    assert "does not send it again" in s.route.holds[JOB]
    service.queue.submit(pilot_job(s.tmp, "local", None))
    assert service.queue.claim_next_job() is None
    release_mac_job(service.queue, JOB, confirmed=True)
    assert service.queue.claim_next_job().job_id == "local"
    assert len(s.mac.sent) == 1


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"checkpoint_sha256": "0" * 64}, "approved checkpoint"),
        ({"render_idle": False}, "Mac busy"),
        ({"helper_sha256": "0" * 64}, "Unverified Mac picture helper"),
        ({"peer_sha256": "0" * 64}, "identity mismatch"),
        ({"started_at": 1.0}, "stale"),
    ],
)
def test_a_mac_that_cannot_take_the_job_fails_it_plainly_before_any_attempt(
    stack, change, reason
) -> None:
    s = stack
    s.mac.proofs = [replace(PROOF, **change)]
    run(s)
    found = row(s.service)
    assert found.status == JobStatus.FAILED and reason in found.error_message
    assert found.execution_metadata.serial_attempt is None and not s.mac.sent


def test_a_checkpoint_that_changes_after_the_first_check_is_never_sent(stack) -> None:
    s = stack
    s.mac.proofs = [PROOF, replace(PROOF, checkpoint_sha256="0" * 64)]
    run(s)
    assert not s.mac.sent and not s.local


def test_only_this_confirmed_job_is_admitted(stack) -> None:
    s = stack
    preview = s.route.preview(_record())
    assert targeted(preview.record) and serial_stages(preview.record) == ["txt2img"]
    with pytest.raises(AttemptConflict):
        s.route.queue_preview(s.service, preview, confirmed=False)
    with pytest.raises(ValueError, match="one send to the Mac"):
        s.service.submit_njrs([preview.record])  # a replay
    with pytest.raises(ValueError, match="consent"):
        s.service.submit_njrs([replace(preview.record, job_id="copy")], serial_preview=preview)
    with pytest.raises(ValueError, match="serial queue"):
        s.route.pipeline.run_njr(preview.record, None)  # never on this PC
    with pytest.raises(AttemptConflict, match="switched off"):
        replace(s.route, enabled=False).preview(_record())
    other = replace(
        s.route, approval=MacImageApproval(replace(PINS, peer_sha256="1" * 64), CHECKPOINT)
    )
    assert s.route.accepts(preview.record) and not other.accepts(preview.record)
    assert s.mac.repo.count() == 0 and not s.mac.calls


@pytest.mark.parametrize(("found", "reason"), [(None, "no checked SHA-256"), ("0" * 64, "not the")])
def test_the_pc_model_must_be_the_approved_file(stack, found, reason) -> None:
    with pytest.raises(MacImageRefusal, match=reason):
        replace(stack.route, model_sha256=lambda _name: found).preview(_record())


def test_only_the_owners_checkpoint_can_be_approved() -> None:
    for wrong in (
        MacCheckpoint(CHECKPOINT.file, "0" * 64),
        MacCheckpoint("x.safetensors", CHECKPOINT_SHA256),
    ):
        with pytest.raises(MacImageRefusal, match="approved for the Mac"):
            MacImageApproval(PINS, wrong)


def test_a_queued_picture_is_held_while_the_route_is_off(stack) -> None:
    s = stack
    s.route.queue_preview(s.service, s.route.preview(_record()), confirmed=True)
    s.service.queue.hold_webui_dispatch(reason="offline")
    assert not s.service.queue.is_job_held_by_webui(JOB)
    assert not runs_on_comfy(s.service.queue.get_job(JOB))  # a PC outage is not the Mac's
    service = s.reopen(None)
    assert service.queue.is_job_held(JOB) and not service.run_next_now()
    assert not s.mac.calls and not s.local


def test_an_ordinary_picture_job_is_not_a_mac_job() -> None:
    record = _record()
    assert CONSENT_KEY not in record.extra_metadata and not targeted(record)
    assert serial_stages(record) == ["video_workflow"]


def test_both_mac_routes_are_on_and_switch_alone(stack) -> None:
    class Video(SerialRoute):
        target_id = "mac_pilot"

    routes, video = SerialRoutes(), Video()
    assert not routes and routes.for_record(_record()) is None
    routes.switch("mac_image", stack.route)
    routes.switch("mac_pilot", video)
    assert routes.get("mac_image") is stack.route and routes.get("mac_pilot") is video
    with pytest.raises(AttemptConflict, match="another worker"):
        routes.switch("mac_pilot", stack.route)
    with pytest.raises(AttemptConflict, match="another worker"):
        routes.switch("somewhere", video)
    routes.switch("mac_pilot", None)
    assert routes.get("mac_image") is stack.route and routes.get("mac_pilot") is None
    assert not stack.mac.calls
