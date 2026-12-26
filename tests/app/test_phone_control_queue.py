"""PHONE-CONTROL P8 (CTL-QUEUE): the ``queue`` section and the ``queue_op`` control.

Hermetic: a real ``JobService`` and repository whose operations are recorded, the real ``AppController`` and
``PipelineController`` queue methods on a small host, and a runner that must never be asked to run anything.
"""

from __future__ import annotations

import json
from datetime import timedelta
from types import MethodType, SimpleNamespace

import pytest

from src.app.phone_control import queue_ops, registry
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import (
    MAX_SECTION_BYTES,
    SectionPublisher,
    envelope,
    section_sources,
)
from src.app.phone_control.sections_queue import QueueSectionSource, queue_section
from src.app.review_gateway_actions import GatewayActions, admission_claim
from src.app.review_gateway_apply import RecordApplier
from src.app.review_gateway_protocol import encode_json, utc_now, utc_text
from src.app.site_phone_admission import admit_phone_records
from src.app.site_phone_queue import gateway_owner
from src.controller.app_controller import AppController
from src.controller.pipeline_controller import PipelineController
from src.controller.submission_policy_v26 import SubmissionPolicy
from src.queue.job_model import JobPriority, JobStatus
from tests.app.test_phone_control_flow import ControlEnv
from tests.helpers.job_helpers import make_test_njr
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tests.helpers.review_gateway_fakes import validate_def

NO_TARGET: dict = {}


class Host:
    """What the handler reaches on the application: the controller methods are the desktop's own."""

    on_cancel_current_job = AppController.on_cancel_current_job
    on_pause_queue_v2 = AppController.on_pause_queue_v2
    on_resume_queue_v2 = AppController.on_resume_queue_v2
    move_queue_job_to_front = AppController.move_queue_job_to_front
    move_queue_job_up = AppController.move_queue_job_up
    move_queue_job_down = AppController.move_queue_job_down
    move_queue_job_to_back = AppController.move_queue_job_to_back
    _refreshed_after_queue_edit = AppController._refreshed_after_queue_edit

    def __init__(self, jobs, calls: list[str]) -> None:
        self.job_service = jobs
        self.calls = calls
        self.app_state = None
        self._is_shutting_down = False
        self.pipeline_controller = SimpleNamespace(
            _job_service=jobs, _job_controller=None, _app_state=None
        )
        # The queue commands' owner (CODE-HEALTH slice 3): the controller forwards cancel and move-to-front to it.
        for name in (
            "on_pause_queue_v2",
            "on_resume_queue_v2",
            "on_cancel_job_v2",
            "on_queue_move_to_front_v2",
            "on_queue_move_up_v2",
            "on_queue_move_down_v2",
            "on_queue_move_to_back_v2",
        ):
            method = MethodType(getattr(PipelineController, name), self.pipeline_controller)
            setattr(self.pipeline_controller, name, method)
        self.dispatch = lambda fn: fn()

    def _ui_dispatch(self, fn) -> None:
        self.dispatch(fn)

    def _begin_stopping_row(self, job_id: str | None = None) -> None:
        self.calls.append("stopping_row")

    def _append_log(self, text: str) -> None:
        pass

    def _refresh_app_state_queue(self) -> None:
        pass

    def _save_queue_state(self) -> None:
        pass


def recording(owner, name: str, calls: list[str]) -> None:
    real = getattr(owner, name)

    def call(*args, **kwargs):
        calls.append(name)
        return real(*args, **kwargs)

    setattr(owner, name, call)


class QueueEnv(ControlEnv):
    def __init__(self, tmp_path) -> None:
        super().__init__(tmp_path)
        self.calls: list[str] = []
        for name in ("pause", "resume", "cancel_current", "submit_njrs"):
            recording(self.jobs, name, self.calls)
        for name in ("move_to_front", "move_to_back", "move_up", "move_down", "remove_many"):
            recording(self.jobs.job_queue, name, self.calls)
        self.app = Host(self.jobs, self.calls)
        context = ControlContext(app=self.app, ledger=self.ledger)

        def admit(owner, receipt, compiled, warnings, runs_next):
            return admit_phone_records(
                self.jobs,
                self.view,
                owner,
                receipt,
                compiled.kind,
                compiled.records,
                warnings,
                reprocess=compiled.reprocess,
                policy=SubmissionPolicy(
                    priority=JobPriority.HIGH if runs_next else JobPriority.NORMAL
                ),
                claim=admission_claim(compiled),
                provenance=compiled.provenance,
            )

        self.actions = GatewayActions(
            self.ledger,
            self.compiler,
            admit,
            owner_of=gateway_owner,
            clock=self.clock,
            admitted=lambda owner, receipt: self.view.receipt(owner, receipt)["job_ids"],
            controls=registry.CONTROLS,
            context=context,
        )
        self.sync._applier = RecordApplier(
            self.ledger,
            self.root,
            tmp_path / "learning.jsonl",
            active_inputs=set,
            actions=self.actions,
        )

    # -- the queue -------------------------------------------------------------------------------------------------

    def add(self, *names: str, priority: JobPriority = JobPriority.NORMAL) -> list[str]:
        records = [make_test_njr(job_id=name, prompt="a private prompt") for name in names]
        self.jobs.submit_njrs(records, SubmissionPolicy(priority=priority))
        self.calls.clear()
        self.submitted.clear()
        return list(names)

    def start(self):
        job = self.jobs.job_queue.claim_next_job()
        self.runner.current_job = job
        return job

    def waiting(self) -> list[str]:
        return [
            job.job_id
            for job in self.jobs.job_queue.list_active_jobs_ordered()
            if job.status is JobStatus.QUEUED
        ]

    def status(self, job_id: str) -> JobStatus:
        return self.repository.get_job(job_id).status

    # -- the phone ---------------------------------------------------------------------------------------------------

    def ask(self, op: str, job: str = "") -> tuple[dict, dict]:
        record = self.control("queue_op", {"job": job} if job else NO_TARGET, op=op)
        return record, self.answer(record)

    def do(self, op: str, job: str = "") -> dict:
        """Prepare and confirm, as the phone does."""

        prepared, ack = self.ask(op, job)
        assert ack["outcome"] == "applied", ack
        revision = ack["receipt"]["action_summary"]["revision"]
        return self.answer(self.confirm_control(prepared, revision, op=op))


@pytest.fixture
def env(tmp_path):
    environment = QueueEnv(tmp_path)
    environment.pair()
    yield environment
    environment.close()


def refused(ack: dict) -> tuple[str, str]:
    assert ack["outcome"] == "refused", ack
    return ack["reason_code"], ack["receipt"]["detail"]


# -- cancel ---------------------------------------------------------------------------------------------------------


def test_cancelling_the_running_job_asks_first_and_uses_the_top_bar_stops_cancel(env):
    env.add("one", "two")
    env.start()

    prepared, ack = env.ask("cancel", "one")

    summary = ack["receipt"]["action_summary"]
    assert ack["receipt"]["result"] == {"queue_op": {"ask": True}}
    assert summary["title"] == "Cancel the running job?"
    assert (summary["job_count"], summary["queue_position"]) == (0, "none")
    assert env.calls == [], "a prepare changes nothing"

    confirmed = env.answer(env.confirm_control(prepared, summary["revision"], op="cancel"))

    assert confirmed["outcome"] == "applied"
    assert env.calls[:2] == ["stopping_row", "cancel_current"]
    assert env.status("one") is JobStatus.CANCELLED and env.status("two") is JobStatus.QUEUED
    env.runner.cancel_current.assert_called_once()
    again = env.answer(env.confirm_control(prepared, summary["revision"], op="cancel"))
    assert again["outcome"] == "duplicate" and env.calls.count("cancel_current") == 1


def test_a_job_on_the_mac_says_what_to_press_and_nothing_is_cancelled(env):
    env.add("one", "two")
    env.start()
    env.jobs.job_queue._serial_attempt_ids = frozenset({"one"})

    prepared, ack = env.ask("cancel", "one")
    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "This job cannot be cancelled here"
    assert "release this job" in str(summary) and "Check again" in str(summary)
    confirmed = env.answer(env.confirm_control(prepared, summary["revision"], op="cancel"))

    assert confirmed["outcome"] == "refused"
    assert env.calls == [] and env.status("one") is JobStatus.RUNNING


def test_a_job_that_is_still_stopping_is_not_cancelled_again(env):
    env.add("one")
    env.start()
    env.do("cancel", "one")
    env.calls.clear()

    _prepared, ack = env.ask("cancel", "one")

    assert refused(ack) == ("action_unavailable", "no_change")
    assert env.calls == []


def test_cancelling_a_waiting_job_asks_nothing_and_leaves_the_running_one(env):
    env.add("one", "two", "three")
    env.start()

    _prepared, ack = env.ask("cancel", "two")
    assert "result" not in ack["receipt"]
    env.calls.clear()

    assert env.do("cancel", "two")["outcome"] == "applied"

    assert env.calls == ["remove_many"]
    assert env.status("two") is JobStatus.CANCELLED and env.status("one") is JobStatus.RUNNING
    assert env.waiting() == ["three"]
    env.runner.cancel_current.assert_not_called()


def test_a_job_that_started_since_it_was_prepared_is_not_stopped_unasked(env):
    env.add("one", "two")
    prepared, ack = env.ask("cancel", "one")
    revision = ack["receipt"]["action_summary"]["revision"]
    env.start()

    confirmed = env.answer(env.confirm_control(prepared, revision, op="cancel"))

    assert (confirmed["outcome"], confirmed["reason_code"]) == ("refused", "summary_changed")
    assert confirmed["receipt"]["action_summary"]["title"] == "Cancel the running job?"
    assert env.calls == [] and env.status("one") is JobStatus.RUNNING


def test_a_job_that_starts_while_it_is_being_removed_keeps_running(env, monkeypatch):
    env.add("one", "two")
    real = queue_ops.remove_queued_jobs

    def started_first(service, ids, reason):
        env.start()
        return real(service, ids, reason)

    monkeypatch.setattr(queue_ops, "remove_queued_jobs", started_first)

    assert refused(env.do("cancel", "one")) == ("admission_refused", "operation_unsupported")
    assert env.status("one") is JobStatus.RUNNING
    env.runner.cancel_current.assert_not_called()


def test_a_cancel_whose_job_has_ended_does_not_stop_the_one_after_it(env):
    env.add("one", "two")
    env.start()
    prepared, ack = env.ask("cancel", "one")
    revision = ack["receipt"]["action_summary"]["revision"]
    env.jobs.job_queue.mark_completed("one")
    env.start()

    confirmed = env.answer(env.confirm_control(prepared, revision, op="cancel"))

    assert confirmed["outcome"] == "refused"
    assert "cancel_current" not in env.calls and env.status("two") is JobStatus.RUNNING


# -- run next -------------------------------------------------------------------------------------------------------


def test_run_next_moves_to_the_front_of_its_priority_and_changes_no_priority(env):
    env.add("running")
    env.add("a", "b", "c")
    env.start()

    assert env.do("run_next", "c")["outcome"] == "applied"

    assert env.waiting() == ["c", "a", "b"]
    assert env.calls == ["move_to_front"]
    assert {job.priority for job in env.jobs.job_queue.list_active_jobs_ordered()} == {
        JobPriority.NORMAL
    }
    assert env.status("running") is JobStatus.RUNNING
    env.runner.cancel_current.assert_not_called()


def test_run_next_never_passes_higher_priority_work(env):
    env.add("a", "b")
    env.add("touch-up", priority=JobPriority.HIGH)

    env.do("run_next", "b")

    assert env.waiting() == ["touch-up", "b", "a"]
    assert env.jobs.job_queue.get_job("b").priority is JobPriority.NORMAL


def test_run_next_refuses_what_is_already_next_of_its_priority(env):
    env.add("a", "b")
    env.add("touch-up", priority=JobPriority.HIGH)

    _prepared, ack = env.ask("run_next", "a")

    assert refused(ack) == ("action_unavailable", "no_change")
    assert env.calls == []


# -- up, down and back ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "op, job, call, order",
    [
        ("move_up", "c", "move_up", ["a", "c", "b"]),
        ("move_down", "a", "move_down", ["b", "a", "c"]),
        ("move_back", "a", "move_to_back", ["b", "c", "a"]),
    ],
)
def test_a_move_is_the_queue_panels_own_and_leaves_the_running_job(env, op, job, call, order):
    env.add("running")
    env.add("a", "b", "c")
    env.start()

    assert env.do(op, job)["outcome"] == "applied"

    assert env.waiting() == order
    assert env.calls == [call]
    assert env.status("running") is JobStatus.RUNNING
    env.runner.cancel_current.assert_not_called()


@pytest.mark.parametrize(
    "op, job", [("move_up", "a"), ("move_down", "b"), ("move_back", "b"), ("move_down", "touch-up")]
)
def test_a_move_stays_within_the_jobs_priority(env, op, job):
    env.add("a", "b")
    env.add("touch-up", priority=JobPriority.HIGH)

    _prepared, ack = env.ask(op, job)

    assert refused(ack) == ("action_unavailable", "no_change")
    assert env.waiting() == ["touch-up", "a", "b"] and env.calls == []


@pytest.mark.parametrize("op", ["move_up", "move_down", "move_back"])
def test_a_job_that_has_started_is_not_moved(env, op):
    env.add("running")
    env.add("a", "b")
    env.start()

    _prepared, ack = env.ask(op, "running")

    assert refused(ack) == ("action_unavailable", "choice_unavailable")
    assert env.waiting() == ["a", "b"] and env.calls == []


# -- retry ----------------------------------------------------------------------------------------------------------


def test_retry_admits_one_replay_of_the_failed_job_through_submit_njrs(env):
    env.add("broken", "other")
    env.start()
    env.jobs.job_queue.mark_failed("broken", "out of memory")

    prepared, ack = env.ask("retry", "broken")
    summary = ack["receipt"]["action_summary"]
    assert (summary["job_count"], summary["queue_position"]) == (1, "last")
    assert env.submitted == []

    done = env.answer(env.confirm_control(prepared, summary["revision"], op="retry"))

    assert done["outcome"] == "applied"
    [replay] = env.admitted()
    [(_records, policy)] = env.submitted
    assert done["receipt"]["job_ids"] == [replay.job_id]
    assert replay.job_id != "broken" and replay.source.kind.value == "history_replay"
    assert policy.priority is JobPriority.NORMAL
    assert replay.provenance.metadata["phone_submission"]["channel"] == "review_gateway"
    assert replay.provenance.metadata["phone_control"]["name"] == "queue_op"
    assert env.status("broken") is JobStatus.FAILED
    assert env.waiting() == ["other", replay.job_id]
    again = env.answer(env.confirm_control(prepared, summary["revision"], op="retry"))
    assert again["outcome"] == "duplicate" and len(env.submitted) == 1


@pytest.mark.parametrize(
    "job, detail", [("other", "operation_unsupported"), ("gone", "choice_unavailable")]
)
def test_only_a_failed_job_is_retried(env, job, detail):
    env.add("other")

    _prepared, ack = env.ask("retry", job)

    assert refused(ack) == ("action_unavailable", detail)
    assert env.submitted == []


def test_a_retry_with_a_missing_upscaler_queues_nothing(env, monkeypatch):
    monkeypatch.setattr(
        "src.controller.pipeline_controller_services.upscaler_admission.classify_record",
        lambda _record: SimpleNamespace(held_by_webui_outage=True),
    )
    record = make_pipeline_njr(
        job_id="broken",
        config={"model": "sdxl", "enable_hr": True},
        stage_chain=[make_stage_config(extra={"hr_upscaler": "Missing"})],
    )
    env.jobs.submit_njrs([record], SubmissionPolicy())
    env.submitted.clear()
    env.start()
    env.jobs.job_queue.mark_failed("broken", "out of memory")
    entry = SimpleNamespace(name="Lanczos", raw={"name": "Lanczos"})
    env.app.app_state = SimpleNamespace(resources={"upscalers": [entry]})

    _prepared, ack = env.ask("retry", "broken")

    assert refused(ack) == ("action_unavailable", "choice_unavailable")
    assert env.submitted == []


# -- pause and resume -----------------------------------------------------------------------------------------------


def test_pause_and_resume_go_through_the_controller_to_the_job_service(env):
    env.add("one")
    env.start()

    assert env.do("pause")["outcome"] == "applied"
    assert env.calls == ["pause"] and env.jobs.job_queue.is_paused()
    assert env.status("one") is JobStatus.RUNNING
    assert refused(env.ask("pause")[1]) == ("action_unavailable", "no_change")

    env.calls.clear()
    assert env.do("resume")["outcome"] == "applied"
    assert env.calls == ["resume"] and not env.jobs.job_queue.is_paused()


# -- what is refused ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "op, job",
    [("pause", "one"), ("resume", "one"), ("cancel", ""), ("run_next", ""), ("retry", "")],
)
def test_an_operation_with_the_wrong_target_is_refused(env, op, job):
    env.add("one")

    _prepared, ack = env.ask(op, job)

    assert refused(ack) == ("action_unavailable", "operation_unsupported")
    assert env.calls == []


@pytest.mark.parametrize("op, job", [("cancel", "gone"), ("run_next", "gone")])
def test_a_job_that_is_not_there_is_refused(env, op, job):
    env.add("one")

    assert refused(env.ask(op, job)[1]) == ("action_unavailable", "choice_unavailable")


def test_a_window_that_does_not_answer_in_time_is_busy_and_nothing_runs_later(env, monkeypatch):
    env.add("one")
    held: list = []
    env.app.dispatch = held.append
    monkeypatch.setattr(queue_ops, "UI_TIMEOUT_SECONDS", 0.01)

    assert refused(env.do("pause")) == ("admission_refused", "app_busy")

    [late] = held
    late()
    assert env.calls == [] and not env.jobs.job_queue.is_paused()


# -- the section ----------------------------------------------------------------------------------------------------


def body_of(env) -> dict:
    section = queue_section(env.app)
    payload = envelope(section, utc_now())
    validate_def(payload, "catalog_section")
    validate_def(payload["body"], "section_body_queue")
    assert len(encode_json(payload)) <= MAX_SECTION_BYTES
    return payload["body"]


def test_the_section_shows_running_waiting_and_finished_with_no_prompt(env):
    env.add("done", "failed")
    for job_id, mark in (("done", "completed"), ("failed", "failed")):
        env.start()
        if mark == "completed":
            env.jobs.job_queue.mark_completed(job_id)
        else:
            env.jobs.job_queue.mark_failed(job_id, "it broke")
    env.add("running", "next")
    env.add("touch-up", priority=JobPriority.HIGH)
    env.runner.current_job = env.jobs.job_queue.claim_next_job()
    env.app.app_state = SimpleNamespace(
        runtime_status=SimpleNamespace(
            job_id="touch-up", current_stage="txt2img", stage_index=0, total_stages=2
        )
    )

    body = body_of(env)

    running = body["running"]
    assert (running["job"], running["stopping"]) == ("touch-up", False)
    assert running["stage"] == "New image · stage 1 of 2" and running["started_at"].endswith("Z")
    assert running["label"] == "Pack “Test Pack” · row 1"
    assert [(job["job"], job["priority"]) for job in body["queued"]] == [
        ("running", "normal"),
        ("next", "normal"),
    ]
    assert body["queued_total"] == 2
    assert {(job["job"], job["status"]) for job in body["finished"]} == {
        ("done", "completed"),
        ("failed", "failed"),
    }
    assert (body["paused"], body["held"]) == (False, "")
    assert "private prompt" not in json.dumps(body)


def test_a_job_put_back_after_a_crash_says_so(env):
    env.add("one", "two")
    env.jobs.job_queue.get_job(
        "one"
    ).execution_metadata.last_control_action = "requeued_after_crash"

    first, second = body_of(env)["queued"]

    assert first["detail"].startswith("put back after a crash")
    assert "crash" not in second["detail"]


def test_a_cancelled_job_the_runner_still_holds_is_stopping(env):
    env.add("one", "two")
    env.start()
    env.do("cancel", "one")

    body = body_of(env)

    assert (body["running"]["job"], body["running"]["stopping"]) == ("one", True)
    assert [job["job"] for job in body["queued"]] == ["two"]
    env.runner.current_job = None
    assert body_of(env)["running"] is None


def test_a_queued_job_the_runner_still_references_is_not_a_running_row(env):
    env.add("one", "two")
    env.start()
    held = env.runner.current_job
    held.status = JobStatus.QUEUED  # returned to the queue; the runner still points at it

    body = body_of(env)

    assert body["running"] is None


def test_a_cancelled_job_also_listed_as_waiting_is_not_a_running_row(env):
    env.add("one", "two")
    env.start()
    env.runner.current_job.status = JobStatus.CANCELLED
    env.runner.current_job.job_id = "two"  # a stale reference to a job that is waiting in the queue

    assert body_of(env)["running"] is None


def test_a_pack_name_that_looks_like_a_path_loses_its_folders(env):
    record = make_test_njr(job_id="odd", prompt_pack_name="C:\\Users\\me\\packs\\forest/walk")
    env.jobs.submit_njrs([record])

    [job] = body_of(env)["queued"]

    assert "\\" not in job["label"] and "/" not in job["label"] and "Users" not in job["label"]


def test_the_phones_own_jobs_are_marked_and_the_pause_is_shown(env):
    env.add("one")
    env.start()
    env.jobs.job_queue.mark_failed("one", "it broke")
    env.do("retry", "one")
    env.do("pause")

    body = body_of(env)

    assert [job["phone"] for job in body["queued"]] == [True]
    assert [job["phone"] for job in body["finished"]] == [False]
    assert body["paused"] is True
    assert "pause_note" not in body  # a gateway that does not list the part is not sent it


def test_a_pause_from_the_phone_is_shown_as_the_phones(env):
    env.add("one")
    env.do("pause")
    section = queue_section(env.app, pause=True)

    note = section.body["pause_note"]
    validate_def(section.body, "section_body_queue")
    assert note["by"] == "the phone" and note["since"].endswith("Z")
    env.do("resume")
    assert "pause_note" not in queue_section(env.app, pause=True).body


def test_a_script_name_with_a_path_in_it_still_passes_the_contract(env):
    env.add("one")
    env.jobs.job_queue.name_next_pause("C:\\work\\gpu/night")
    env.jobs.job_queue.pause()

    body = queue_section(env.app, pause=True).body

    validate_def(body, "section_body_queue")
    assert "/" not in body["pause_note"]["by"] and "\\" not in body["pause_note"]["by"]


def test_two_thousand_waiting_jobs_are_bounded_and_counted(env):
    env.add(*(f"job-{number:04}" for number in range(2000)))

    section = queue_section(env.app)
    body = body_of(env)

    assert section.truncated is True
    assert len(body["queued"]) == 50 and body["queued_total"] == 2000
    assert [job["job"] for job in body["queued"][:2]] == ["job-0000", "job-0001"]


class Stats:
    """The duration history: a job of one stage took 90 s; nothing else is known."""

    def __init__(self, seconds: float | None) -> None:
        self.seconds = seconds

    def estimate_for_facts(self, _facts):
        return None if self.seconds is None else (self.seconds, False)


@pytest.mark.parametrize(
    "seconds, time, left",
    [
        (90.0, "about 2 min", "2 left · about 3 min"),
        (None, "time unknown", "2 left · time unknown"),
    ],
)
def test_the_chip_and_the_times_are_the_pcs_own_words(env, seconds, time, left):
    env.add("a", "b")
    env.app.duration_stats_service = Stats(seconds)
    waiting = env.jobs.job_queue.list_active_jobs_ordered()
    env.app.app_state = SimpleNamespace(
        runtime_status=None, running_job=None, queue_jobs=waiting, is_queue_paused=True
    )

    payload = envelope(queue_section(env.app, order=True), utc_now())

    validate_def(payload, "catalog_section")
    validate_def(payload["body"], "section_body_queue")
    body = payload["body"]
    assert body["chip"] == {"state": "Paused", "left": left} and body["moves"] is True
    assert [job["time"] for job in body["queued"]] == [time, time]
    older = body_of(env)
    assert not {"chip", "moves"} & set(older) and all("time" not in job for job in older["queued"])


def test_the_section_is_built_less_often_while_no_phone_has_been_there(env):
    source = QueueSectionSource(ControlContext(app=env.app, ledger=env.ledger), env.clock)
    assert [section.name for section in source()] == ["queue"]

    assert source() == ()
    env.clock.now += timedelta(seconds=61)
    assert [section.name for section in source()] == ["queue"]

    env.ledger.note_device_seen("phone-device-01", utc_text(env.clock()))
    assert [section.name for section in source()] == ["queue"]
    env.clock.now += timedelta(minutes=11)
    assert [section.name for section in source()] == ["queue"]
    assert source() == (), "ten minutes without the phone: quiet again"


def test_the_sync_worker_publishes_the_queue_section(env):
    env.add("one")
    context = ControlContext(app=env.app, ledger=env.ledger)
    env.sync._sections = SectionPublisher(section_sources(context, lambda: ()))

    env.sync.run_cycle()

    sent = [section for section in env.gateway.sections if section["name"] == "queue"]
    assert [job["job"] for job in sent[-1]["body"]["queued"]] == ["one"]


def _comfy_clip(job_id: str):
    from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config

    return make_pipeline_njr(
        job_id=job_id,
        stage_chain=[make_stage_config("video_workflow")],
        config={"video_workflow": {"video_execution": {"backend_id": "comfy"}}},
    )


def test_a_job_shows_plain_stage_names_and_a_clip_is_named_once(env):
    env.jobs.submit_njrs([_comfy_clip("clip")], SubmissionPolicy())
    env.add("image")

    clip, image = body_of(env)["queued"]

    assert clip["label"] == "Clip" and "video_workflow" not in clip["detail"]
    assert "Clip" not in clip["detail"]
    assert "New image" in image["detail"] and "txt2img" not in image["detail"]


def test_the_startup_hold_says_waiting_for_forge_only_while_an_image_job_waits(env):
    """BUG-FORGE-WAIT (2026-11-28): an idle PC said "Waiting for Forge" with nothing waiting for it."""

    env.jobs.job_queue.hold_webui_dispatch(reason="startup_unverified", incident_id="startup-t")
    assert body_of(env)["held"] == ""  # nothing queued: nothing waits for Forge

    env.jobs.submit_njrs([_comfy_clip("clip")], SubmissionPolicy())
    assert body_of(env)["held"] == ""  # a ComfyUI clip runs through the hold

    env.add("image")
    assert body_of(env)["held"] == "backend"


def test_a_refused_runtime_admission_is_shown_with_its_reason(env):
    env.add("image")
    reason = "more than one StableNew or WebUI is running; close the extra one"
    env.jobs.job_queue.hold_admission_dispatch(reason=reason)

    payload = envelope(queue_section(env.app, batch=True, runtime=True), utc_now())
    validate_def(payload, "catalog_section")
    validate_def(payload["body"], "section_body_queue")
    assert (payload["body"]["held"], payload["body"]["held_reason"]) == ("runtime", reason)

    # a gateway without queue_runtime_hold accepts neither the new value nor the reason
    older = body_of(env)
    assert older["held"] == "gpu" and "held_reason" not in older

    assert env.do("cancel", "image") and body_of(env)["queued"] == []


def test_a_webui_only_runtime_hold_is_not_shown_while_only_video_waits(env):
    env.jobs.job_queue.hold_admission_dispatch(reason="two WebUI trees", webui_only=True)
    env.jobs.submit_njrs([_comfy_clip("clip")], SubmissionPolicy())
    assert body_of(env)["held"] == ""

    env.add("image")
    assert body_of(env)["held"] == "gpu"  # the older gateway's wording, see above
