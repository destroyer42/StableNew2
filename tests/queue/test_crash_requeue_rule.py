"""Crash rule (owner decision 2026-12-22): an interrupted job runs again by itself only when it had made nothing yet.

"Crash" copies the database while the first queue still has the job running, and opens the copy: what the next start
finds on disk. Only a mark that was committed before the crash can be in it.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.api import dispatch_tracking
from src.controller.app_controller_services.queue_projection import QueueSummaryProjector
from src.gui.view_contracts.job_summary_contract import format_job_line
from src.queue.app_close import requeue_for_app_close
from src.queue.interrupt_marks import JobDispatchRecorder, crash_note
from src.queue.job_model import JobPriority, JobStatus, StageCheckpoint
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.single_node_runner import SingleNodeJobRunner
from src.utils.dispatch_marks import note_output, note_sent, recording, same_endpoint
from src.utils.process_container_v2 import NullProcessContainer
from src.video import comfy_api_client, comfy_process_manager
from tests.helpers.njr_factory import make_queue_job

PUT_BACK = "requeued_after_crash"
ACTION_REQUIRED = "restart_interrupted_action_required"


class App:
    """One run of the application after another on the same work."""

    def __init__(self, folder: Path) -> None:
        self._paths = (folder / f"jobs-{number}.sqlite3" for number in count())
        self._open(next(self._paths))

    def _open(self, path: Path) -> None:
        self.path = path
        self.repository = JobRepository(path)
        self.queue = JobQueue(repository=self.repository)

    def crash(self) -> None:
        after = next(self._paths)
        source, target = sqlite3.connect(self.path), sqlite3.connect(after)
        source.backup(target)
        source.close()
        target.close()
        self.repository.close()
        self._open(after)

    def start(self, job_id: str = "A"):
        job = self.queue.claim_next_job()
        assert job is not None and job.job_id == job_id
        return job, JobDispatchRecorder(self.queue, job)

    def job(self, job_id: str = "A"):
        return self.repository.get_job_model(job_id)

    def waiting(self) -> list[str]:
        return [job.job_id for job in self.queue.list_active_jobs_ordered()]

    def edit_metadata(self, job_id: str, change) -> None:
        with sqlite3.connect(self.path) as connection:
            (raw,) = connection.execute(
                "SELECT execution_metadata FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            metadata = json.loads(raw)
            change(metadata)
            connection.execute(
                "UPDATE jobs SET execution_metadata = ? WHERE job_id = ?",
                (json.dumps(metadata), job_id),
            )
        connection.close()


@pytest.fixture
def app(tmp_path: Path):
    built = App(tmp_path)
    built.queue.submit(make_queue_job("A"))
    built.queue.submit(make_queue_job("B"))
    yield built
    built.repository.close()


def _assert_failed(app: App, job_id: str = "A") -> None:
    job = app.job(job_id)
    assert job.status is JobStatus.FAILED
    assert job.error_envelope.error_type == "INTERRUPTED_RESTART_ACTION_REQUIRED"
    assert job.execution_metadata.last_control_action == ACTION_REQUIRED
    assert job_id not in app.waiting()


# --- what a start does --------------------------------------------------------------------------


def test_a_job_that_had_sent_nothing_is_put_back_in_its_place(app: App) -> None:
    app.start()

    app.crash()

    job = app.job()
    assert job.status is JobStatus.QUEUED and job.started_at is None and job.error_envelope is None
    assert job.execution_metadata.last_control_action == PUT_BACK
    assert job.execution_metadata.return_to_queue_count == 1
    assert app.waiting() == ["A", "B"]


def test_a_request_to_a_backend_that_died_with_the_app_is_put_back(app: App) -> None:
    _, recorder = app.start()
    recorder.sent(owned=True)

    app.crash()

    assert app.job().execution_metadata.last_control_action == PUT_BACK
    assert app.waiting() == ["A", "B"]


def test_a_request_to_a_backend_that_may_live_on_is_not_put_back(app: App) -> None:
    _, recorder = app.start()
    recorder.sent(owned=False)
    recorder.sent(owned=True)  # a later owned request does not take the first one back

    app.crash()

    _assert_failed(app)
    assert app.waiting() == ["B"]


def test_a_job_that_made_something_waits_for_the_operator(app: App) -> None:
    _, recorder = app.start()
    recorder.sent(owned=True)
    recorder.output()

    app.crash()

    _assert_failed(app)


def test_a_finished_stage_counts_as_output_and_is_kept(app: App) -> None:
    job, _ = app.start()
    job.execution_metadata.stage_checkpoints = [
        StageCheckpoint(stage_name="txt2img", output_paths=["kept.png"])
    ]
    app.repository.persist_runtime_state(job)

    app.crash()

    _assert_failed(app)
    assert app.job().execution_metadata.stage_checkpoints[0].output_paths == ["kept.png"]


def test_a_row_from_before_the_marks_is_failed_as_before(app: App) -> None:
    app.start()
    app.edit_metadata("A", lambda metadata: metadata.pop("interrupt"))

    app.crash()

    _assert_failed(app)
    assert "may be ambiguous" in app.job().error_message


@pytest.mark.parametrize(
    "stages", [["svd_native"], ["movie_assembly"], ["unknown_stage"]], ids=lambda s: s[0]
)
def test_work_that_sends_no_recorded_request_proves_nothing(app: App, monkeypatch, stages) -> None:
    from src.queue import backend_dependency

    monkeypatch.setattr(
        backend_dependency,
        "classify_job",
        lambda _job: backend_dependency.classify_frozen_identity("video", stages, {}, {}),
    )
    app.start()

    app.crash()

    _assert_failed(app)


def test_the_second_interruption_fails_the_job_in_plain_words(app: App) -> None:
    app.start()
    app.crash()
    app.start()
    app.crash()

    _assert_failed(app)
    assert "stopped 2 times while this job was running" in app.job().error_message
    assert app.waiting() == ["B"]


def test_a_new_attempt_starts_with_clean_marks_and_keeps_the_count(app: App) -> None:
    _, recorder = app.start()
    recorder.sent(owned=True)
    app.crash()

    job, _ = app.start()

    marks = job.execution_metadata.interrupt
    assert (marks.sent, marks.output, marks.interruptions) == ("", False, 1)
    assert app.job().execution_metadata.interrupt == marks


def test_priority_and_order_survive(tmp_path: Path) -> None:
    app = App(tmp_path)
    for job_id, priority in (
        ("low", JobPriority.LOW),
        ("one", JobPriority.NORMAL),
        ("two", JobPriority.NORMAL),
    ):
        app.queue.submit(make_queue_job(job_id, priority=priority))
    app.start("one")
    app.queue.submit(make_queue_job("urgent", priority=JobPriority.HIGH))

    app.crash()

    assert app.waiting() == ["urgent", "one", "two", "low"]
    app.repository.close()


def test_a_paused_queue_stays_paused(app: App) -> None:
    app.start()
    app.queue.pause()

    app.crash()

    assert app.queue.is_paused() is True
    assert app.waiting() == ["A", "B"]


# --- an application close whose worker hung ------------------------------------------------------


def test_a_close_that_ended_by_force_counts_as_an_interruption(app: App) -> None:
    app.start()
    requeue_for_app_close(app.queue, "A")  # the worker never comes back and the database stays open
    app.crash()

    job = app.job()
    assert job.status is JobStatus.QUEUED
    assert job.execution_metadata.interrupt.interruptions == 1
    assert job.execution_metadata.interrupt.closing is False

    app.start()
    requeue_for_app_close(app.queue, "A")
    app.crash()

    _assert_failed(app)


def test_normal_closes_are_never_counted(app: App) -> None:
    for _ in range(3):
        app.start()
        requeue_for_app_close(app.queue, "A")
        requeue_for_app_close(app.queue, "A", worker_returned=True)
        app.crash()

        job = app.job()
        assert job.status is JobStatus.QUEUED
        assert job.execution_metadata.interrupt.interruptions == 0


def test_output_after_the_close_put_the_job_back_reaches_the_copy_a_forced_exit_restores(
    app: App,
) -> None:
    _, recorder = app.start()
    requeue_for_app_close(app.queue, "A")
    recorder.output()

    app.repository.close_leaving_interrupted(app.queue.requeued_on_close)
    app._open(app.path)

    _assert_failed(app)


# --- the marks are on disk before the request leaves ---------------------------------------------


def test_the_mark_is_stored_before_the_request_and_output_after_it(app: App, monkeypatch) -> None:
    seen: list[tuple[str, bool]] = []

    def on_disk() -> tuple[str, bool]:
        with sqlite3.connect(app.path) as connection:
            (raw,) = connection.execute(
                "SELECT execution_metadata FROM jobs WHERE job_id = 'A'"
            ).fetchone()
        connection.close()
        marks = json.loads(raw)["interrupt"]
        return marks["sent"], marks["output"]

    class Client:
        base_url = "http://127.0.0.1:7860"

        def _perform_request(self, _method, _endpoint, **_kwargs):
            seen.append(on_disk())
            return object()

    monkeypatch.setattr(dispatch_tracking, "webui_dies_with_the_app", lambda _url: True)

    def execute(_job):
        client = Client()
        dispatch_tracking.tracked_request(client, "GET", "/sdapi/v1/options")()
        dispatch_tracking.tracked_request(client, "POST", "/sdapi/v1/txt2img")()
        seen.append(on_disk())
        return {"success": True, "variants": []}

    runner = SingleNodeJobRunner(app.queue, execute, poll_interval=0.005)
    runner.run_once(app.queue.claim_next_job())

    assert seen == [("", False), ("owned", False), ("owned", True)]


def test_a_request_that_cannot_be_recorded_does_not_leave(app: App, monkeypatch) -> None:
    _, recorder = app.start()
    sent = threading.Event()
    client = SimpleNamespace(base_url="x", _perform_request=lambda *_a, **_k: sent.set())

    def broken(_job):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(app.repository, "persist_runtime_state", broken)
    with recording(recorder), pytest.raises(sqlite3.OperationalError):
        dispatch_tracking.tracked_request(client, "POST", "/sdapi/v1/txt2img")()
    assert not sent.is_set()


def test_an_output_mark_that_cannot_be_stored_does_not_lose_the_picture(
    app: App, monkeypatch
) -> None:
    _, recorder = app.start()

    def broken(_job):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(app.repository, "persist_runtime_state", broken)
    with recording(recorder):
        note_output()


# --- who owns the backend ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("endpoint", "container", "expected"),
    [
        ("http://localhost:7860", object(), True),
        ("http://127.0.0.1:7861", object(), False),
        ("http://127.0.0.1:7860", NullProcessContainer.__new__(NullProcessContainer), False),
        ("http://127.0.0.1:7860", None, False),
    ],
)
def test_only_a_contained_webui_at_the_same_address_dies_with_the_app(
    monkeypatch, endpoint, container, expected
) -> None:
    manager = SimpleNamespace(endpoint=endpoint, _process_container=container)
    monkeypatch.setattr(
        "src.api.webui_process_manager.active_owned_webui_process_manager", lambda: manager
    )
    assert dispatch_tracking.webui_dies_with_the_app("http://127.0.0.1:7860") is expected


def test_a_webui_someone_else_started_does_not_die_with_the_app(monkeypatch) -> None:
    monkeypatch.setattr(
        "src.api.webui_process_manager.active_owned_webui_process_manager", lambda: None
    )
    assert dispatch_tracking.webui_dies_with_the_app("http://127.0.0.1:7860") is False


@pytest.mark.parametrize(
    ("running", "contained", "url", "expected"),
    [
        (True, True, "http://127.0.0.1:8188", True),
        (False, True, "http://127.0.0.1:8188", False),
        (True, False, "http://127.0.0.1:8188", False),
        (True, True, "http://192.0.2.1:8188", False),
    ],
)
def test_only_a_running_contained_comfyui_at_the_same_address_dies_with_the_app(
    monkeypatch, running, contained, url, expected
) -> None:
    manager = SimpleNamespace(
        is_running=lambda: running, contained=contained, configured_base_url=url
    )
    monkeypatch.setattr(comfy_process_manager, "get_global_comfy_process_manager", lambda: manager)
    assert comfy_api_client._comfy_dies_with_the_app("http://127.0.0.1:8188") is expected


def test_comfyui_is_recorded_at_the_prompt_and_when_its_history_lists_it() -> None:
    notes: list[str] = []
    recorder = SimpleNamespace(
        sent=lambda *, owned: notes.append(f"sent owned={owned}"),
        output=lambda: notes.append("output"),
    )
    answers = [{}, {"p1": {"outputs": {}}}]
    session = SimpleNamespace(
        post=lambda *_a, **_k: _response({"prompt_id": "p1"}),
        get=lambda *_a, **_k: _response(answers.pop(0)),
    )
    client = comfy_api_client.ComfyApiClient(base_url="http://127.0.0.1:8188", session=session)

    with recording(recorder):
        client.queue_prompt({"prompt": {}})
        client.get_history("p1")
        assert notes == ["sent owned=False"]
        client.get_history("p1")
    assert notes == ["sent owned=False", "output"]


def _response(payload):
    return SimpleNamespace(
        status_code=200, json=lambda: payload, raise_for_status=lambda: None, text="", headers={}
    )


def test_an_owner_that_cannot_be_told_counts_as_external() -> None:
    owned: list[bool] = []
    recorder = SimpleNamespace(sent=lambda *, owned: seen(owned), output=lambda: None)
    seen = owned.append

    def unknown() -> bool:
        raise RuntimeError("no idea")

    with recording(recorder):
        note_sent(unknown)
    note_sent(unknown)  # no job is running: nothing to record
    assert owned == [False]


def test_a_malformed_address_is_nobodys() -> None:
    assert same_endpoint("http://127.0.0.1:port", "http://127.0.0.1:port") is False
    assert same_endpoint("", "") is False


# --- plain words on the row ----------------------------------------------------------------------


def test_the_pc_row_says_that_the_job_was_put_back(app: App) -> None:
    app.start()
    app.crash()

    jobs = app.queue.list_active_jobs_ordered()
    projector = QueueSummaryProjector()
    first, second = projector.project(jobs).summaries

    assert "put back after a crash" in format_job_line(first)
    assert "crash" not in format_job_line(second)
    assert [crash_note(job) for job in jobs] == ["put back after a crash", ""]
