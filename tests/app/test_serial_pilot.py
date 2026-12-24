"""150F. Real queue, immutable submission, worker, run_njr and collector. No endpoints or GPU."""

from __future__ import annotations

import json
import threading
from dataclasses import replace
from queue import Queue
from types import SimpleNamespace

import pytest

from src.app.runtime_stack import build_queue_stack
from src.controller.job_service import JobService
from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.gui.view_contracts.background_work import BackgroundWorkRunner
from src.gui.view_contracts.serial_pilot import preview_mac_pilot
from src.pipeline.pipeline_runner import PipelineRunner
from src.queue.job_model import JobStatus
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import AttemptConflict, AttemptState
from src.queue.serial_attempt_repository import read_attempt
from src.queue.video_backend_failure import runs_on_comfy
from src.services.serial_pilot import SerialPilot
from src.utils.atomic_io import atomic_write_bytes
from src.video.serial_result_contract import canonical_bytes, sha256
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from tests.helpers.serial_pilot import PNG, pilot_job
from tests.video.test_serial_mac_link import APPROVAL, PROOF, FakeForward
from tests.video.test_serial_result_collector import png
from tests.video.test_video_adapter_contract import GOLDEN_GRAPH


class Forward(FakeForward):
    def __init__(self):
        self.posts = []
        self.calls = []
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.reply = "ok"

    def submit(self, channel_id, *, graph, prepared, deadline):
        attempt = read_attempt(self.repo, self.job_id)
        self.posts.append((channel_id, graph, prepared, deadline, attempt, threading.get_ident()))
        super().__init__(attempt.identity)
        self.frame = png()
        self.data["frames"]["sha256"] = dict.fromkeys(self.names, sha256(self.frame))
        self.entered.set()
        assert self.release.wait(60)
        if self.reply == "disconnect":
            raise ConnectionResetError("private transport details")
        if self.reply == "pending":
            self.raw = canonical_bytes({**self.data, "status": "pending", "frames": None})
        if self.reply == "failed":
            self.raw = canonical_bytes({**self.data, "status": "failed", "frames": None})
        if self.reply == "wrong":
            return canonical_bytes({**self.ack(), "request_sha256": "0" * 64})
        return canonical_bytes(self.ack())

    def close(self):
        pass

    def ack(self):
        return {k: self.data[k] for k in ("prompt_id", "request_sha256", "prepared_input_sha256")}


def join(runner):
    for thread in runner.active_worker_threads():
        thread.join(
            60
        )  # a job here takes about 8 s on a free machine, more beside other test processes
    assert runner.is_quiescent()


@pytest.fixture
def stack(tmp_path, monkeypatch):
    forward = Forward()
    output = tmp_path / "output"
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(), output_dir_provider=lambda: str(output)
    )
    # No local pipeline collaborators. Touching any local cleanup, warm claim or telemetry fails.
    pipeline = object.__new__(PipelineRunner)
    pilot = SerialPilot(
        pipeline,
        builder,
        APPROVAL,
        lambda: forward,
        tmp_path / "private",
        output,
        enabled=True,
        clock=lambda: forward.now,
        receipt_wait_seconds=0.0,  # one read per pass; the re-read test opts in
    )
    opened = []
    exports = []
    history = []
    local = []

    def encode(**kwargs):
        exports.append(kwargs)
        return atomic_write_bytes(kwargs["output_path"], b"synthetic encoder evidence")

    monkeypatch.setattr("src.video.frames_out.export_image_sequence_video", encode)
    monkeypatch.setattr("src.video.serial_result_collector.verify_encoded_video", lambda *_: None)

    def open_stack(config=pilot):
        repo = JobRepository(tmp_path / "jobs.sqlite")
        forward.repo = repo
        repo.register_callback(history.append)
        _, queue, runner = build_queue_stack(
            repository=repo,
            run_callable=lambda job: local.append(job.job_id) or {"success": True},
            on_status_change=lambda *_: None,
            poll_interval=0.02,
            serial_routes=tuple(filter(None, (config,))),
        )
        service = JobService(queue, runner, repo, require_normalized_records=True)
        opened.append((repo, runner))
        return service

    service = open_stack()
    preview = pilot.preview()
    forward.job_id = preview.record.job_id

    def submit():
        assert pilot.queue_preview(service, preview, confirmed=True) == [forward.job_id]

    yield SimpleNamespace(
        service=service,
        pilot=pilot,
        forward=forward,
        repo=forward.repo,
        queue=service.queue,
        runner=service.runner,
        preview=preview,
        submit=submit,
        job_id=forward.job_id,
        open=open_stack,
        history=history,
        exports=exports,
        local=local,
    )
    forward.release.set()
    for repo, runner in reversed(opened):
        runner.stop()
        repo.close()


def run(stack):
    stack.submit()
    assert stack.service.run_next_now()
    join(stack.runner)


def test_pc_to_one_history(stack):
    s = stack
    run(s)
    assert len(s.forward.posts) == 1
    channel, graph, prepared, deadline, attempt, worker = s.forward.posts[0]
    assert (channel, deadline, prepared) == ("channel", 15.0, PNG)
    assert worker != threading.get_ident()
    assert attempt.state == AttemptState.DISPATCH_UNKNOWN
    assert sha256(graph) == attempt.identity.request_sha256
    nodes = json.loads(graph)
    nodes["11"]["inputs"]["filename_prefix"] = GOLDEN_GRAPH["11"]["inputs"]["filename_prefix"]
    assert nodes == GOLDEN_GRAPH
    assert len(s.forward.calls) == 18
    assert all(call[:2] == ("channel", "prompt") for call in s.forward.calls)
    assert len(s.exports) == 1 and not s.local
    row = s.repo.get_job_model(s.job_id)
    assert row.status == JobStatus.COMPLETED and row.result["video_path"]
    assert len(row.result["frame_paths"]) == 17
    assert s.repo.get_setting("schema_version") == 1
    assert not s.runner.reconcile_serial()
    assert sum(e.status == JobStatus.COMPLETED for e in s.history) == 1


def test_explicit_preview_only(stack):
    s = stack
    with pytest.raises(AttemptConflict):
        replace(s.pilot, enabled=False).preview()
    with pytest.raises(AttemptConflict):
        s.pilot.queue_preview(s.service, s.preview, confirmed=False)
    with pytest.raises(ValueError, match="does not keep that choice"):
        s.service.submit_njrs([s.preview.record])
    with pytest.raises(ValueError, match="PC pilot"):
        s.service.submit_njrs([replace(s.preview.record, job_id="other")], serial_preview=s.preview)
    with pytest.raises(ValueError, match="serial queue"):
        s.pilot.pipeline.run_njr(s.preview.record)
    assert s.repo.count() == 0 and not s.forward.posts


@pytest.mark.parametrize("reply", ["disconnect", "wrong"])
def test_lost_ack_never_replays(stack, tmp_path, reply):
    s = stack
    s.forward.reply = reply
    run(s)
    assert read_attempt(s.repo, s.job_id).state == AttemptState.DISPATCH_UNKNOWN
    assert s.repo.get_setting("schema_version") == -150
    s.runner.stop()
    s.repo.close()
    reopened = s.open()
    join(reopened.runner)
    reopened.queue.submit(pilot_job(tmp_path, "local", None))
    assert reopened.queue.claim_next_job() is None
    assert reopened.runner.reconcile_serial()
    join(reopened.runner)
    assert len(s.forward.posts) == 1 and not s.forward.calls
    assert reopened.queue.get_job(s.job_id).status == JobStatus.RUNNING


def test_late_receipt_reopens_only_original_target(stack, tmp_path):
    s = stack
    s.forward.reply = "pending"
    run(s)
    assert read_attempt(s.repo, s.job_id).acknowledgement.prompt_id == "prompt"
    s.queue.submit(pilot_job(tmp_path, "local", None))
    assert s.queue.claim_next_job() is None
    s.runner.stop()
    s.repo.close()
    s.forward.raw = None
    other = s.open(replace(s.pilot, approval=replace(APPROVAL, peer_sha256="1" * 64)))
    join(other.runner)
    assert len(s.forward.calls) == 1 and other.queue.claim_next_job() is None
    other.runner.stop()
    other.history_store.close()
    reopened = s.open()
    join(reopened.runner)
    assert reopened.queue.get_job(s.job_id).status == JobStatus.COMPLETED
    assert reopened.queue.claim_next_job().job_id == "local"
    assert len(s.forward.posts) == len(s.exports) == 1


def test_worker_rereads_receipt_while_mac_renders(stack, tmp_path):
    s = stack
    s.runner.stop()
    s.repo.close()
    pilot = replace(s.pilot, receipt_wait_seconds=60.0, receipt_poll_seconds=0.01)
    service = s.open(pilot)
    s.forward.reply = "pending"
    reads = []
    real = s.forward.open_read

    def open_read(channel_id, prompt_id, *, frame, limit, deadline):
        if frame is None:
            reads.append(prompt_id)
            if len(reads) == 3:
                s.forward.raw = None  # the render finished
        return real(channel_id, prompt_id, frame=frame, limit=limit, deadline=deadline)

    s.forward.open_read = open_read
    assert pilot.queue_preview(service, s.preview, confirmed=True) == [s.job_id]
    assert service.run_next_now()
    join(service.runner)
    assert len(reads) >= 3 and len(s.forward.posts) == len(s.exports) == 1
    assert service.queue.get_job(s.job_id).status == JobStatus.COMPLETED
    assert sum(e.status == JobStatus.COMPLETED for e in s.history) == 1
    assert not s.local
    service.queue.submit(pilot_job(tmp_path, "local", None))
    assert service.queue.claim_next_job().job_id == "local"


def test_receipt_wait_is_bounded_and_keeps_the_slot(stack, tmp_path):
    s = stack
    s.runner.stop()
    s.repo.close()
    pilot = replace(s.pilot, receipt_wait_seconds=0.2, receipt_poll_seconds=0.01)
    service = s.open(pilot)
    s.forward.reply = "pending"
    assert pilot.queue_preview(service, s.preview, confirmed=True) == [s.job_id]
    assert service.run_next_now()
    join(service.runner)
    assert len(s.forward.calls) > 1 and len(s.forward.posts) == 1
    assert service.queue.get_job(s.job_id).status == JobStatus.RUNNING
    service.queue.submit(pilot_job(tmp_path, "local", None))
    assert service.queue.claim_next_job() is None


def test_shutdown_waits_and_cancel_cannot_requeue_or_interrupt(stack):
    s = stack
    s.forward.release.clear()
    s.submit()
    # Only a limit for a starved machine: the job does real work before it reaches the submit.
    assert s.service.run_next_now() and s.forward.entered.wait(60)
    s.service.cancel_job(s.job_id)
    s.service.cancel_current(return_to_queue=True)
    assert not s.runner.is_cancel_requested()
    s.service.begin_shutdown()
    s.service.cancel_current()
    assert not s.service.is_quiescent()
    assert not s.runner.stop(timeout=0.01)
    s.forward.release.set()
    join(s.runner)
    assert read_attempt(s.repo, s.job_id).state == AttemptState.ACKNOWLEDGED
    assert not s.forward.calls and not s.local


def test_disabled_reopen_holds_queued_and_fences_old_writer(stack):
    s = stack
    s.submit()
    assert s.repo.get_setting("schema_version") == -150
    s.runner.stop()
    s.repo.close()
    reopened = s.open(None)
    assert reopened.queue.is_job_held(s.job_id)
    assert not reopened.run_next_now()
    reopened.cancel_job(s.job_id)
    assert reopened.history_store.get_setting("schema_version") == 1


def test_mac_busy_and_windows_holds(stack):
    s = stack
    s.forward.proof = replace(PROOF, inference_idle=False)
    s.submit()
    assert not runs_on_comfy(s.queue.get_job(s.job_id))
    s.queue.hold_dispatch_for_update(reason="test")
    assert s.queue.claim_next_job() is None
    s.queue.release_update_hold()
    s.queue.hold_webui_dispatch(reason="offline")
    assert not s.queue.is_job_held_by_webui(s.job_id)
    assert s.service.run_next_now()
    join(s.runner)
    # A busy Mac refuses before any attempt exists: no POST, plain failure, slot released.
    row = s.repo.get_job_model(s.job_id)
    assert row.status == JobStatus.FAILED and row.execution_metadata.serial_attempt is None
    assert not s.forward.posts and not s.local
    assert s.repo.get_setting("schema_version") == 1
    assert not s.queue._serial_attempt_ids


def test_ui_dispatches_only_confirmation_and_result_on_ui(stack):
    ui = threading.get_ident()
    callbacks = Queue()
    calls = []
    outcomes = []

    def spawn(name, work):
        def run_worker():
            calls.append((name, threading.get_ident()))
            work()

        thread = threading.Thread(target=run_worker)
        thread.start()
        return thread

    def confirm(summary):
        assert threading.get_ident() == ui
        assert "mac_pilot" in summary and "black PNG" in summary
        return True

    preview_mac_pilot(
        stack.service,
        BackgroundWorkRunner(spawn=spawn, dispatch=callbacks.put),
        confirm_queue=confirm,
        done=outcomes.append,
    )
    callbacks.get(timeout=5)()
    callbacks.get(timeout=5)()
    assert len(calls) == 2 and all(thread != ui for _, thread in calls)
    assert outcomes[0].value and not outcomes[0].error
    assert stack.repo.count() == 1 and not stack.forward.posts
