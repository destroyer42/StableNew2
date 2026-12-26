"""FARM-2A-4: the phone's queue section and the queue tool show none, one or two running jobs, each with its computer."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace
from unittest.mock import create_autospec

import pytest

from src.app.phone_control import queue_ops
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import envelope
from src.app.phone_control.sections_queue import (
    MAC_HOLD_FEATURE,
    RUNNING_JOBS_FEATURE,
    queue_section,
    running_job,
    running_rows,
)
from src.app.queue_control_api import QueueControlServer, queue_status
from src.app.review_gateway_protocol import utc_now
from src.queue.job_model import JobStatus
from src.queue.serial_attempt import CONSENT_KEY, worker_of_job
from src.queue.serial_attempt_repository import advance_attempt, read_attempt
from src.queue.serial_attempt_runtime import refresh_serial_projection
from src.queue.stub_runner import StubRunner
from tests.app.test_phone_control_queue import QueueEnv, refused
from tests.app.test_queue_control_api import FakeApp, _job, cli
from tests.app.test_queue_control_close import FakeWindow
from tests.helpers.njr_factory import make_pipeline_njr
from tests.helpers.review_gateway_fakes import validate_def
from tests.helpers.two_workers import mac_job, run_on_mac
from tests.queue.test_two_slots import begin


def on_mac(job):
    """The same job, with a record that names the Mac."""
    consent = {"target": "mac_image", "job_id": job.job_id}
    job._normalized_record = make_pipeline_njr(
        job_id=job.job_id, extra_metadata={CONSENT_KEY: consent}
    )
    return job


# -- the phone's section ----------------------------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path):
    environment = QueueEnv(tmp_path)
    environment.pair()
    yield environment
    environment.close()


def body(env, *, workers: bool = True) -> dict:
    payload = envelope(queue_section(env.app, workers=workers), utc_now())
    validate_def(payload, "catalog_section")
    validate_def(payload["body"], "section_body_queue")
    return payload["body"]


def two_running(env) -> None:
    """The Mac's job started first; the PC's is shown first all the same."""
    run_on_mac(env.jobs.job_queue, mac_job("mac-job"))
    env.add("pc-job", "next")
    # The service passes the job id only to a runner whose signature has it.
    env.runner.cancel_current = create_autospec(StubRunner(env.jobs.job_queue).cancel_current)
    env.runner.current_job = env.jobs.job_queue.mark_running("pc-job")


def shown(found: dict) -> list[tuple[str, str]]:
    return [(job["job"], job["worker"]) for job in found["running_jobs"]]


def test_the_section_without_a_running_job(env) -> None:
    env.add("one")
    found = body(env)
    assert found["running"] is None and found["running_jobs"] == []


def test_the_section_with_one_running_job_leaves_running_as_it_was(env) -> None:
    env.add("one", "two")
    env.start()
    found, older = body(env), body(env, workers=False)
    assert "running_jobs" not in older  # an older gateway
    assert found.pop("running_jobs") == [{**older["running"], "worker": "local"}]
    assert found == older


def test_the_section_with_two_running_jobs_puts_the_pcs_first(env) -> None:
    two_running(env)
    found = body(env)
    assert shown(found) == [("pc-job", "local"), ("mac-job", "mac")]
    assert found["running"]["job"] == "pc-job" and "worker" not in found["running"]
    assert [job["job"] for job in found["queued"]] == ["next"] and found["queued_total"] == 1


def test_a_stopping_job_is_shown_beside_the_other_computers(env) -> None:
    two_running(env)
    env.jobs.job_queue.mark_cancelled("pc-job")
    env.runner.current_job.status = JobStatus.CANCELLED
    found = body(env)
    assert shown(found) == [("pc-job", "local"), ("mac-job", "mac")]
    assert [job["stopping"] for job in found["running_jobs"]] == [True, False]


def test_the_stage_line_belongs_to_its_own_job(env) -> None:
    two_running(env)
    env.app.app_state = SimpleNamespace(
        runtime_status=SimpleNamespace(
            job_id="pc-job", current_stage="txt2img", stage_index=0, total_stages=2
        )
    )
    first, second = body(env)["running_jobs"]
    assert first["stage"].startswith("New image") and "stage" not in second


def test_only_a_gateway_that_lists_the_feature_is_sent_the_list(env) -> None:
    sources = queue_ops.HANDLER.section_sources(ControlContext(app=env.app, ledger=env.ledger))
    first = next(n for n, source in enumerate(sources) if source.feature == RUNNING_JOBS_FEATURE)
    assert [source.build._workers for source in sources] == [
        n >= first for n in range(len(sources))
    ]
    assert sources[first - 1].without == RUNNING_JOBS_FEATURE
    assert sources[first - 1].feature == MAC_HOLD_FEATURE


def signalled(env) -> list[str]:
    return [call.kwargs["job_id"] for call in env.runner.cancel_current.call_args_list]


def sent_to_the_mac(env) -> None:
    """The Mac's job was handed over: its send mark is stored."""
    begin(SimpleNamespace(repo=env.repository), "mac-job")
    advance_attempt(env.repository, read_attempt(env.repository, "mac-job"))
    with env.jobs.job_queue._transition_lock:
        refresh_serial_projection(env.jobs.job_queue)


def test_cancel_acts_on_the_named_row_and_never_on_the_other(env) -> None:
    two_running(env)
    assert env.do("cancel", "pc-job")["outcome"] == "applied"
    assert signalled(env) == ["pc-job"]
    assert env.status("pc-job") is JobStatus.CANCELLED
    assert env.status("mac-job") is JobStatus.RUNNING


def test_cancel_of_the_macs_unsent_job_leaves_the_pcs(env) -> None:
    two_running(env)
    assert env.do("cancel", "mac-job")["outcome"] == "applied"
    assert signalled(env) == ["mac-job"]
    assert env.status("mac-job") is JobStatus.CANCELLED
    assert env.status("pc-job") is JobStatus.RUNNING


def test_cancel_of_the_macs_sent_job_only_stops_waiting_and_says_so(env) -> None:
    two_running(env)
    sent_to_the_mac(env)
    prepared, ack = env.ask("cancel", "mac-job")
    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Stop waiting for this job?"
    assert any("the Mac may still finish it" in line for line in summary["lines"])
    env.runner.stop_waiting.assert_not_called()
    answer = env.answer(env.confirm_control(prepared, summary["revision"], op="cancel"))
    assert answer["outcome"] == "applied"
    env.runner.stop_waiting.assert_called_once_with("mac-job")
    assert signalled(env) == []
    assert env.status("mac-job") is env.status("pc-job") is JobStatus.RUNNING


def test_a_cancel_for_a_job_that_was_sent_in_between_is_asked_again(env) -> None:
    two_running(env)
    prepared, ack = env.ask("cancel", "mac-job")
    sent_to_the_mac(env)
    revision = ack["receipt"]["action_summary"]["revision"]
    answer = env.answer(env.confirm_control(prepared, revision, op="cancel"))
    assert answer["reason_code"] == "summary_changed"
    assert signalled(env) == [] and env.status("mac-job") is JobStatus.RUNNING
    env.runner.stop_waiting.assert_not_called()


@pytest.mark.parametrize("job_id", ["pc-job", "mac-job"])
def test_a_cancel_for_a_job_that_has_just_finished_stops_nothing_and_says_so(env, job_id) -> None:
    two_running(env)
    prepared, ack = env.ask("cancel", job_id)
    env.jobs.job_queue.mark_completed(job_id)
    env.runner.current_job = env.jobs.job_queue.mark_running("next") if job_id == "pc-job" else None
    revision = ack["receipt"]["action_summary"]["revision"]
    answer = env.answer(env.confirm_control(prepared, revision, op="cancel"))
    assert refused(answer)[1] == "choice_unavailable"
    assert signalled(env) == []
    other = "next" if job_id == "pc-job" else "pc-job"
    assert env.status(other) is JobStatus.RUNNING


def test_a_job_that_ends_while_the_window_is_reached_is_not_mistaken_for_the_next(env) -> None:
    """Between the check on the sync thread and the call on the window's thread."""
    two_running(env)
    prepared, ack = env.ask("cancel", "pc-job")

    def late(call) -> None:
        env.jobs.job_queue.mark_completed("pc-job")
        env.runner.current_job = env.jobs.job_queue.mark_running("next")
        call()

    env.app.dispatch = late
    revision = ack["receipt"]["action_summary"]["revision"]
    answer = env.answer(env.confirm_control(prepared, revision, op="cancel"))
    assert refused(answer)[1] == "choice_unavailable"
    assert signalled(env) == [] and env.status("next") is JobStatus.RUNNING


# -- the old reader and the new one -----------------------------------------------------------------------------------


def old_running_job(service, ordered):
    """``running_job`` as it was before the list."""
    running = next((job for job in ordered if job.status is JobStatus.RUNNING), None)
    if running is not None:
        return running, False
    held = service.runner.current_job
    waiting = {job.job_id for job in ordered}
    if getattr(held, "status", None) is JobStatus.CANCELLED and held.job_id not in waiting:
        return held, True
    return None, False


ONE = _job("one", JobStatus.RUNNING)
ENDING = _job("ending", JobStatus.CANCELLED)
NEXT = _job("next", JobStatus.QUEUED)
BACK = _job("next", JobStatus.CANCELLED)


@pytest.mark.parametrize(
    ("ordered", "held"),
    [
        ([], None),
        ([NEXT], None),
        ([ONE, NEXT], ONE),
        ([ONE, NEXT], None),  # just claimed
        ([NEXT], ENDING),
        ([NEXT], NEXT),  # returned to the queue
        ([NEXT], BACK),  # a stale reference
    ],
)
def test_with_at_most_one_job_the_first_row_is_the_old_answer(ordered, held) -> None:
    runner = SimpleNamespace(current_job=held, running_jobs=lambda: [held] if held else [])
    service = SimpleNamespace(runner=runner)
    assert running_job(service, ordered) == old_running_job(service, ordered)
    assert len(running_rows(service, ordered)) <= 1


# -- the queue tool ---------------------------------------------------------------------------------------------------


def pc(job_id="pc", status=JobStatus.RUNNING):
    return _job(job_id, status)


def mac(job_id="mac", status=JobStatus.RUNNING):
    return on_mac(_job(job_id, status))


def reply(status):
    """The tool's own ``call``, answered with ``status``."""

    def call(method, op, body=None, *, caller, directory=None):
        return 200, status

    return call


def tool(monkeypatch, status, *args) -> tuple[int, str]:
    monkeypatch.setattr(cli, "call", reply(json.loads(json.dumps(status))))
    out = io.StringIO()
    return cli.run([*args], out=out), out.getvalue()


def status_of(*jobs) -> dict:
    return queue_status(FakeApp(list(jobs)))


@pytest.mark.parametrize(
    ("jobs", "lines"),
    [
        ([], ["running: none"]),
        ([pc()], ["running: pc (queue)"]),
        ([mac()], ["running: mac (image)"]),  # one job: as before the list
        (
            [mac(), pc()],
            ["running: pc (queue) on this PC", "running: mac (image) on the Mac"],
        ),
    ],
)
def test_the_tool_prints_one_line_per_running_job(monkeypatch, jobs, lines) -> None:
    code, text = tool(monkeypatch, status_of(*jobs), "status")
    assert code == 0
    assert [line for line in text.splitlines() if line.startswith("running")] == lines


WAIT = ("wait-idle", "--timeout", "0")


@pytest.mark.parametrize(
    ("jobs", "all_idle", "none_running", "pc_idle", "pc_none_running"),
    [
        ([], True, True, True, True),
        ([pc()], False, False, False, False),
        ([mac()], False, False, True, True),
        ([mac(), pc()], False, False, False, False),
        ([pc("w", JobStatus.QUEUED)], False, True, False, True),
        ([mac("w", JobStatus.QUEUED)], False, True, True, True),
    ],
)
def test_wait_idle_waits_for_every_computer_unless_asked_for_the_pc(
    monkeypatch, jobs, all_idle, none_running, pc_idle, pc_none_running
) -> None:
    status = status_of(*jobs)
    for flags, done in (
        ((), all_idle),
        (("--running-only",), none_running),
        (("--pc-only",), pc_idle),
        (("--pc-only", "--running-only"), pc_none_running),
    ):
        code, _text = tool(monkeypatch, status, *WAIT, *flags)
        assert code == (cli.EXIT_OK if done else cli.EXIT_TIMEOUT), flags


@pytest.mark.parametrize("flags", [(), ("--pc-only",), ("--running-only", "--pc-only")])
def test_an_older_app_names_no_computer_and_is_waited_for(monkeypatch, flags) -> None:
    status = status_of(mac())
    del status["running_jobs"], status["pc_idle"]
    assert tool(monkeypatch, status, "status")[1].splitlines()[1] == "running: mac (image)"
    assert tool(monkeypatch, status, *WAIT, *flags)[0] == cli.EXIT_TIMEOUT


@pytest.mark.parametrize(("flags", "ran"), [((), False), (("--pc-only",), True)])
def test_hold_waits_for_the_mac_unless_asked_for_the_pc(monkeypatch, flags, ran) -> None:
    commands: list[list[str]] = []
    monkeypatch.setattr(cli, "run_command", lambda argv: commands.append(argv) or 0)
    code, _text = tool(monkeypatch, status_of(mac()), "hold", *flags, "--timeout", "0", "--", "x")
    assert (code, commands) == ((0, [["x"]]) if ran else (cli.EXIT_TIMEOUT, []))


@pytest.mark.parametrize(
    ("jobs", "held", "reason"),
    [
        ([mac()], [], "job_running"),
        ([mac(), pc()], [], "job_running"),
        ([mac()], [pc(status=JobStatus.CANCELLED)], "job_running"),
        ([], [pc(status=JobStatus.CANCELLED)], "job_stopping"),
        ([], [pc(status=JobStatus.COMPLETED)], "job_running"),  # the runner has not let go yet
        ([], [], ""),
    ],
)
def test_close_waits_for_every_running_job(tmp_path, jobs, held, reason) -> None:
    app = FakeApp(jobs)
    app.main_window = FakeWindow()
    app.job_service.runner.running_jobs = lambda: held
    code, answer = QueueControlServer(app, state_dir=tmp_path).dispatch("POST", "close", {}, "t")
    assert (code, answer.get("error", "")) == ((409, reason) if reason else (200, ""))
    assert len(app.main_window._pending) == (0 if reason else 1)
    # Two jobs are both named, each with its computer, also one that is still stopping.
    both = jobs + held
    named = {job["id"]: job["worker"] for job in answer.get("running_jobs", [])}
    assert named == ({job.job_id: worker_of_job(job) for job in both} if len(both) > 1 else {})


def test_the_tool_names_both_jobs_that_keep_the_app_open(monkeypatch) -> None:
    monkeypatch.setattr(cli, "process_start", lambda _pid: 1)
    reply = {
        "error": "job_running",
        "running_jobs": [{"id": "p", "worker": "local"}, {"id": "m", "worker": "mac"}],
    }
    out = io.StringIO()
    code = cli.close_app(lambda *_call: (409, reply), 7, timeout=0, interval=0, out=out)
    assert code == cli.EXIT_FAILED
    assert "a job is running (p on this PC, m on the Mac) (HTTP 409)" in out.getvalue()
