"""FARM-PHONE-WORKER-CHOICE: the phone chooses the computer for a pack run. The real queue, ledger, admission and Mac
picture route; the Mac is a fake and nothing is ever sent to it here."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.app.phone_control import mac_hold, registry, run_pack
from src.app.phone_control.plan import CompiledAction, ControlContext, ControlHandler
from src.app.phone_control.sections import envelope
from src.app.phone_control.worker_choice import RUNS_ON_MAC, WorkerChoiceHandler
from src.app.review_gateway_protocol import utc_now
from src.app.site_phone_queue import PhoneQueueView
from src.controller.app_controller_services.dispatch_hold_status import (
    MAC_AWAY_WORDS,
    ROUTE_OFF_WORDS,
)
from src.pipeline.policy_warnings import ACCEPTED_WARNINGS_KEY
from src.queue.job_model import JobStatus
from src.queue.serial_attempt import (
    CHOICE_KEY,
    CONSENT_KEY,
    AttemptConflict,
    chosen_worker,
    worker_of_job,
)
from src.services.mac_image_consent import WARNING
from src.services.mac_image_desk import MacImageDesk
from src.services.worker_choice import NO_MAC
from tests.app.test_mac_image_route import (  # noqa: F401 - stack is a fixture
    JOB,
    stack,
)
from tests.app.test_phone_control_flow import ControlEnv, _summary
from tests.app.test_phone_control_queue import refused
from tests.helpers.review_gateway_fakes import validate_def
from tests.services.test_mac_image_request import _record

LORA = "a boat <lora:thing:1>"


class PackRun(ControlHandler):
    """A pack run that compiles these records, made fresh each time as the real one does."""

    def __init__(self) -> None:
        self.changes: list[dict] = [{}]

    def compile(self, context, request, item, seeds) -> CompiledAction:
        assert "worker" not in request.params  # the run itself never learns of the choice
        records = tuple(
            _record(**{"job_id": f"draft-{n}", **c}) for n, c in enumerate(self.changes)
        )
        return CompiledAction(
            records,
            ("One row.",),
            (),
            ("run", str(len(records))),
            reprocess=False,
            kind="promptpack",
            title="Run a pack",
        )


class Settings:
    def __init__(self) -> None:
        self.on = True

    def get_setting(self, _name, _default=None):
        return {"enabled": self.on}


@pytest.fixture
def phone(tmp_path, stack):  # noqa: F811
    run = PackRun()
    env = ControlEnv(tmp_path / "phone", controls={"run_pack": WorkerChoiceHandler(run)})
    env.pair()
    stack.service.job_queue.pause()  # what is queued stays there to be looked at
    settings = Settings()
    desk = MacImageDesk(stack.service, settings, None, shown=lambda: [_record()])
    app = SimpleNamespace(mac_pilot_desk=SimpleNamespace(picture=desk), job_service=stack.service)
    env.jobs = stack.service
    env.view = PhoneQueueView(stack.service.job_queue.repository, stack.service)
    env.actions._context = ControlContext(app=app, ledger=env.ledger)
    env.run, env.mac, env.desk, env.app, env.settings = run, stack, desk, app, settings
    yield env
    env.close()


def waiting(env) -> list:
    return env.mac.service.job_queue.list_active_jobs_ordered()


def switch_off(env) -> None:
    env.mac.service.job_queue.serial_routes.switch("mac_image", None)


def why(ack: dict) -> str:
    return ack["receipt"]["result"]["run_pack"]["why"]


def choose(env, worker: str = "mac") -> tuple[dict, dict]:
    asked = env.control("run_pack", rows=[1], worker=worker)
    return asked, env.answer(asked)


def stored(job) -> tuple[dict, dict]:
    """The stored job without its own id, and the part of its provenance that says where it runs."""
    text = json.dumps(job._normalized_record.to_dict(), default=str)
    rest = json.loads(text.replace(job.job_id, "ID"))
    # Admission stamps the app's version on every phone job; the PC's record here never went through the compiler.
    rest["provenance"].pop("app_version", None)
    metadata = rest["provenance"].pop("metadata")
    return rest, {key: metadata[key] for key in (CHOICE_KEY, CONSENT_KEY)}


def test_the_phones_choice_makes_the_pcs_job(phone) -> None:
    assert phone.desk.queue(phone.desk.preview(), confirmed=True) == [JOB]
    asked, ack = choose(phone)
    summary = _summary(ack)
    assert RUNS_ON_MAC in summary["lines"]
    assert summary["warnings"][0]["code"] == WARNING.code
    assert len(waiting(phone)) == 1  # asking queued nothing
    done = phone.answer(phone.confirm_control(asked, summary["revision"]))
    assert done["outcome"] == "applied"
    pc, mine = waiting(phone)
    assert done["receipt"]["job_ids"] == [mine.job_id]
    assert stored(mine) == stored(pc)
    assert mine.priority == pc.priority and worker_of_job(mine) == "mac"
    assert WARNING.code in str(mine._normalized_record.extra_metadata[ACCEPTED_WARNINGS_KEY])
    assert not phone.mac.mac.calls and not phone.mac.local


def test_a_second_confirm_queues_no_second_job(phone) -> None:
    asked, ack = choose(phone)
    revision = _summary(ack)["revision"]
    phone.answer(phone.confirm_control(asked, revision))
    phone.answer(phone.confirm_control(asked, revision))
    assert len(waiting(phone)) == 1


def test_a_run_that_waited_is_checked_when_it_is_admitted(phone) -> None:
    asked = phone.control("run_pack", rows=[1], worker="mac", step="queue")
    ack = phone.answer(asked)
    assert ack["outcome"] == "applied", ack
    [job] = waiting(phone)
    assert worker_of_job(job) == "mac"
    phone.answer(
        phone.control(
            "run_pack", record_id=asked["record_id"], rows=[1], worker="mac", step="queue"
        )
    )
    assert len(waiting(phone)) == 1  # the same record again


def test_a_waiting_run_the_mac_no_longer_takes_is_refused_and_never_runs_here(phone) -> None:
    switch_off(phone)
    ack = phone.answer(phone.control("run_pack", rows=[1], worker="mac", step="queue"))
    assert refused(ack)[1] == "setting_invalid"
    with pytest.raises(AttemptConflict) as pc:
        phone.desk.preview()
    assert why(ack) == str(pc.value) and not waiting(phone)


def test_a_route_that_goes_off_before_the_confirm_queues_nothing(phone) -> None:
    asked, ack = choose(phone)
    switch_off(phone)
    done = phone.answer(phone.confirm_control(asked, _summary(ack)["revision"]))
    assert done["outcome"] == "refused" and "switched off" in why(done)
    assert not waiting(phone)


def test_a_job_the_pc_would_refuse_is_refused_in_the_same_words(phone) -> None:
    phone.run.changes = [{"positive_prompt": LORA}]
    phone.desk._shown = lambda: [_record(positive_prompt=LORA)]
    with pytest.raises(AttemptConflict) as pc:
        phone.desk.preview()
    _, ack = choose(phone)
    assert refused(ack)[1] == "setting_invalid" and why(ack) == str(pc.value)
    _, plain = choose(
        phone, "pc"
    )  # the check step says it beforehand, and this PC still takes the run
    said = plain["receipt"]["result"]["run_pack"]["worker"]
    assert said == {"chosen": "pc", "mac": False, "why": str(pc.value)}


def test_more_than_one_job_is_not_for_the_mac(phone) -> None:
    phone.run.changes = [{}, {}]
    _, ack = choose(phone)
    assert "makes 2 jobs" in why(ack) and not waiting(phone)


def test_this_pc_is_the_default_and_makes_an_ordinary_job(phone) -> None:
    asked, ack = choose(phone, "pc")
    said = ack["receipt"]["result"]["run_pack"]["worker"]
    assert said == {"chosen": "pc", "mac": True, "why": ""}
    phone.answer(phone.confirm_control(asked, _summary(ack)["revision"]))
    [job] = waiting(phone)
    assert worker_of_job(job) == "local" and chosen_worker(job._normalized_record) == ""


def test_an_older_phone_is_told_nothing(phone) -> None:
    ack = phone.answer(phone.control("run_pack", rows=[1]))
    assert ack["outcome"] == "applied" and "result" not in ack["receipt"]


def offered(env) -> bool:
    handler = env.actions._controls["run_pack"]
    [source] = handler.section_sources(env.actions._context)
    [section] = source.build()
    payload = envelope(section, utc_now())
    validate_def(payload, "catalog_section")
    validate_def(payload["body"], "section_body_worker_choice")
    return payload["body"]["offered"]


def test_with_the_farm_off_there_is_no_choice(phone) -> None:
    assert offered(phone)
    phone.settings.on = False
    switch_off(phone)
    assert not offered(phone)
    _, ack = choose(phone, "pc")
    assert ack["outcome"] == "applied" and "result" not in ack["receipt"]
    phone.app.mac_pilot_desk = None
    assert not offered(phone)
    _, ack = choose(phone)
    assert why(ack) == NO_MAC


def test_a_held_mac_job_says_why_on_its_row(phone) -> None:
    phone.desk.queue(phone.desk.preview(), confirmed=True)
    [job] = waiting(phone)
    queue = phone.mac.service.job_queue
    assert job.status is JobStatus.QUEUED and mac_hold.waiting_note(queue, job) == ""
    queue.serial_routes.wait("mac_image")
    assert mac_hold.waiting_note(queue, job) == MAC_AWAY_WORDS
    switch_off(phone)
    assert mac_hold.waiting_note(queue, job) == ROUTE_OFF_WORDS


def test_the_real_pack_run_has_the_choice() -> None:
    handler = registry.CONTROLS["run_pack"]
    assert isinstance(handler, WorkerChoiceHandler) and handler.inner is run_pack.HANDLER
