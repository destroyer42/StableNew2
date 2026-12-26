"""PHONE-CONTROL P0a on the PC: control requests through the RG-140 steps, admitted through the real JobService.

Hermetic: the fake gateway validates every PC payload against the schema, admission goes through
``admit_phone_records`` into a real ``JobService`` and repository, and the runner must never be called. A fake handler
stands for a package's own; the real registry still refuses every control until its package lands.
"""

from __future__ import annotations

import json
import uuid
from types import MappingProxyType

import pytest

from src.app.phone_control import registry
from src.app.phone_control.descriptors import entry, setting_set
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    StillWorking,
)
from src.app.review_gateway_actions import AppActionCompiler, GatewayActions, admission_claim
from src.app.review_gateway_apply import RecordApplier
from src.app.review_gateway_protocol import CONTROLS, ActionInput
from src.app.site_phone_admission import admit_phone_records
from src.app.site_phone_queue import PHONE_SUBMISSION, gateway_owner
from src.controller.submission_policy_v26 import SubmissionPolicy
from src.pipeline.phone_settings_provenance import PHONE_CONTROL_KEY
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from src.queue.job_model import JobPriority
from tests.app.test_review_gateway_actions import Env
from tests.helpers.job_helpers import make_test_njr
from tests.helpers.review_gateway_fakes import validate_def

PACK = {"pack": "0123456789abcdef", "digest": "c" * 64}


class FakeHandler(ControlHandler):
    """A package's handler: compiles ``jobs`` records, or applies a change that is not a job."""

    def __init__(self) -> None:
        self.jobs = 1
        self.queue_position = ""
        self.title = "Run a pack"
        self.applied: list[str] = []
        self.requests: list = []
        self.items: list = []
        self.fail: Exception | None = None
        self.is_ready = True
        self.apply_only = False
        self.result: dict | None = None
        self.adjustable: dict | None = None
        self.lines: tuple = ("Two rows.",)

    def ready(self, context, request) -> bool:
        return self.is_ready

    def compile(self, context, request, item, seeds) -> CompiledAction:
        self.requests.append(request)
        self.items.append(item)
        if self.fail is not None:
            raise self.fail
        apply = None
        records: tuple = tuple(make_test_njr(prompt="private prompt") for _ in range(self.jobs))
        if self.apply_only:
            records = ()

            def apply(receipt_id: str) -> dict:
                self.applied.append(receipt_id)
                return {}

        return CompiledAction(
            records,
            self.lines,
            (),
            (self.title, str(self.jobs)),
            reprocess=False,
            kind="promptpack",
            title=self.title,
            apply=apply,
            queue_position=self.queue_position,
            settings=dict(request.settings),
            settings_version=request.settings_version or 1,
            result=self.result,
            adjustable=self.adjustable,
        )


class ControlEnv(Env):
    def __init__(self, tmp_path, controls=None) -> None:
        super().__init__(tmp_path)
        self.gateway.features = ["rework_settings", "control_requests", "catalog_sections"]
        self.handler = FakeHandler()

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
                submit=compiled.submit,
            )

        self.actions = GatewayActions(
            self.ledger,
            self.compiler,
            admit,
            owner_of=gateway_owner,
            clock=self.clock,
            admitted=lambda owner, receipt: self.view.receipt(owner, receipt)["job_ids"],
            controls=controls or dict.fromkeys(CONTROLS, self.handler),
        )
        self.applier = RecordApplier(
            self.ledger,
            self.root,
            tmp_path / "learning.jsonl",
            active_inputs=set,
            actions=self.actions,
        )
        self.sync._applier = self.applier

    def control(self, control: str, target=None, *, key=None, record_id=None, **params) -> dict:
        record = {
            "record_id": record_id or str(uuid.uuid4()),
            "idempotency_key": key or uuid.uuid4().hex,
            "device_id": "phone-device-01",
            "created_at": "2026-11-28T21:31:00.000Z",
            "kind": "control_request",
            "control_request": {
                "control": control,
                "target": PACK if target is None else target,
                "params": {"step": "prepare", **params},
            },
        }
        validate_def(record, "outbox_record")
        self.gateway.outbox.append(record)
        return record

    def confirm_control(self, prepared: dict, revision: str, **extra) -> dict:
        request = prepared["control_request"]
        return self.control(
            request["control"],
            request["target"],
            step="confirm",
            prepared_record=prepared["record_id"],
            summary_revision=revision,
            **extra,
        )


@pytest.fixture
def env(tmp_path):
    environment = ControlEnv(tmp_path)
    environment.pair()
    yield environment
    environment.close()


def _summary(ack: dict) -> dict:
    return ack["receipt"]["action_summary"]


def _metadata(env) -> dict:
    return env.admitted()[0].provenance.metadata


def test_a_prepare_shows_the_summary_and_admits_nothing(env):
    ack = env.answer(env.control("run_pack", rows=[1, 2], settings={"steps": 30}))

    assert ack["outcome"] == "applied"
    summary = _summary(ack)
    assert (summary["action"], summary["title"], summary["job_count"]) == (
        "run_pack",
        "Run a pack",
        1,
    )
    assert summary["queue_position"] == "last"
    assert summary["lines"] == ["Two rows.", "Joins the end of the queue."]
    assert env.submitted == []


def test_a_confirm_admits_once_through_submit_njrs_with_its_provenance(env):
    prepared = env.control(
        "run_pack",
        rows=[1],
        settings={"steps": 30},
        settings_version=2,
        recipe={"id": "custom-soft", "revision": 3},
    )
    revision = _summary(env.answer(prepared))["revision"]

    ack = env.answer(env.confirm_control(prepared, revision))

    assert ack["outcome"] == "applied" and len(ack["receipt"]["job_ids"]) == 1
    [(records, policy)] = env.submitted
    assert policy.priority is JobPriority.NORMAL
    metadata = records[0].extra_metadata
    assert metadata[PHONE_SUBMISSION]["kind"] == "promptpack"
    assert metadata[PHONE_CONTROL_KEY] == {
        "surface": "phone",
        "kind": "control_request",
        "name": "run_pack",
        "settings": {"steps": 30},
        "settings_version": 2,
        "clamped": [],
        "recipe": {"id": "custom-soft", "revision": 3},
        "deferred": False,
    }
    # The confirm compiled what the prepare remembered.
    assert dict(env.handler.requests[-1].params) == {"rows": [1]}
    env.runner.run_njr.assert_not_called()

    again = env.answer(env.confirm_control(prepared, revision))
    assert again["outcome"] == "duplicate" and len(env.submitted) == 1
    replayed = compile_replay_intent(ReplayIntent(records[0]))
    assert replayed.extra_metadata[PHONE_CONTROL_KEY]["name"] == "run_pack"


def test_a_summary_that_changed_is_shown_again(env):
    prepared = env.control("run_pack", rows=[1])
    revision = _summary(env.answer(prepared))["revision"]
    env.handler.jobs = 3

    ack = env.answer(env.confirm_control(prepared, revision))

    assert (ack["outcome"], ack["reason_code"]) == ("refused", "summary_changed")
    assert _summary(ack)["job_count"] == 3 and env.submitted == []


def test_another_request_or_recipe_is_another_revision(env):
    plain = _summary(env.answer(env.control("run_pack", rows=[1])))
    other_rows = _summary(env.answer(env.control("run_pack", rows=[2])))
    with_recipe = _summary(
        env.answer(env.control("run_pack", rows=[1], recipe={"id": "custom-x", "revision": 1}))
    )

    assert len({plain["revision"], other_rows["revision"], with_recipe["revision"]}) == 3


@pytest.mark.parametrize(
    "change",
    [
        {"target": {"pack": "f" * 16, "digest": "c" * 64}},
        {"control": "recipe_delete", "target": {"recipe": "custom-x"}},
    ],
)
def test_a_confirm_for_another_target_or_control_applies_nothing(env, change):
    prepared = env.control("run_pack", rows=[1])
    revision = _summary(env.answer(prepared))["revision"]
    other = {**prepared, "control_request": {**prepared["control_request"], **change}}

    ack = env.answer(env.confirm_control(other, revision))

    assert (ack["outcome"], ack["reason_code"]) == ("refused", "prepare_required")
    assert env.submitted == []


def test_a_queue_op_confirm_may_not_name_another_op(env):
    env.handler.apply_only = True
    prepared = env.control("queue_op", {"job": "ab" * 16}, op="cancel")
    revision = _summary(env.answer(prepared))["revision"]

    refused = env.answer(env.confirm_control(prepared, revision, op="pause"))
    assert refused["reason_code"] == "prepare_required" and env.handler.applied == []

    done = env.answer(env.confirm_control(prepared, revision, op="cancel"))
    assert done["outcome"] == "applied" and len(env.handler.applied) == 1


def test_a_change_that_queues_nothing_is_applied_once(env):
    env.handler.apply_only = True
    prepared = env.control("recipe_delete", {"recipe": "custom-x"})
    summary = _summary(env.answer(prepared))
    assert (summary["job_count"], summary["queue_position"]) == (0, "none")
    assert summary["lines"] == ["Two rows."]

    ack = env.answer(env.confirm_control(prepared, summary["revision"]))

    assert ack["outcome"] == "applied" and "job_ids" not in ack["receipt"]
    assert env.handler.applied == [prepared["record_id"].replace("-", "")]
    again = env.answer(env.confirm_control(prepared, summary["revision"]))
    assert again["outcome"] == "duplicate" and len(env.handler.applied) == 1
    assert env.submitted == []


def test_a_queued_control_is_admitted_on_arrival_and_never_twice(env):
    record = env.control("run_pack", step="queue", rows=[1])

    ack = env.answer(record)

    assert ack["outcome"] == "applied" and len(ack["receipt"]["job_ids"]) == 1
    assert _metadata(env)[PHONE_CONTROL_KEY]["deferred"] is True
    # A restart before the acknowledgement: the same record is answered with the same jobs.
    with env.ledger._transaction() as db:  # the outcome alone is forgotten
        db.execute("DELETE FROM records WHERE record_id = ?", (record["record_id"],))
    env.gateway.outbox.append(record)
    env.handler.fail = ActionRefused("compile_failed")  # it must not be compiled again
    again = env.answer(record)

    assert again["receipt"]["job_ids"] == ack["receipt"]["job_ids"]
    assert len(env.submitted) == 1


def test_a_queued_control_waits_while_its_handler_is_not_ready(env):
    env.handler.is_ready = False
    env.control("run_pack", step="queue", rows=[1])

    env.sync.run_cycle()

    assert env.gateway.acks == [] and env.handler.requests == []


def test_a_handler_still_working_leaves_the_record_unanswered(env):
    env.handler.fail = StillWorking()
    record = env.control(
        "assist", {"item": {"library_id": env.library_id, "sha256": env.sha}}, ask="rework_advice"
    )

    env.sync.run_cycle()
    assert env.gateway.acks == [] and env.ledger.outcome(record["record_id"]) is None

    env.handler.fail = None
    env.handler.apply_only = True
    env.handler.result = {}
    assert env.answer(record)["outcome"] == "applied"


def test_an_item_target_is_resolved_and_hashed_like_an_actions(env):
    item = {"library_id": env.library_id, "sha256": env.sha}
    values = {"variable": "cfg_scale", "values": [5, 7], "images_per_value": 1}

    env.answer(env.control("learning_experiment", {"item": item}, **values))
    assert env.handler.items == [(env.image, env.sha)]

    wrong = env.answer(
        env.control("learning_experiment", {"item": {**item, "sha256": "0" * 64}}, **values)
    )
    assert wrong["reason_code"] == "digest_mismatch" and len(env.handler.items) == 1


def test_a_phone_without_the_queue_grant_is_refused(tmp_path):
    environment = ControlEnv(tmp_path)
    try:
        environment.pair(allow_queue=False)
        ack = environment.answer(environment.control("run_pack", rows=[1]))
        assert (ack["outcome"], ack["reason_code"]) == ("refused", "not_granted")
        assert environment.handler.requests == []
    finally:
        environment.close()


def test_a_large_run_is_warned_about_and_its_job_list_cut(env):
    env.handler.jobs = 201
    prepared = env.control("run_pack", rows=[1])
    summary = _summary(env.answer(prepared))
    assert summary["job_count"] == 201
    assert summary["lines"][0] == "This queues 201 jobs."

    ack = env.answer(env.confirm_control(prepared, summary["revision"]))

    assert len(ack["receipt"]["job_ids"]) == 64 and ack["receipt"]["job_ids_truncated"] is True
    assert len(env.admitted()) == 201


def test_a_refusal_may_carry_the_new_descriptors(env):
    descriptors = {"action": "run_pack", "settings_version": 4, "settings": []}
    env.handler.fail = ActionRefused("settings_stale", settings=descriptors)

    ack = env.answer(env.control("run_pack", rows=[1]))

    assert (ack["reason_code"], ack["receipt"]["detail"]) == (
        "action_unavailable",
        "settings_stale",
    )
    assert ack["receipt"]["settings"] == descriptors


# -- what is reserved ---------------------------------------------------------------------------------------------


def test_the_registry_names_a_handler_for_every_control():
    assert set(registry.CONTROLS) == set(CONTROLS)
    assert isinstance(registry.CONTROLS, MappingProxyType)


#: Controls whose package has landed; each has its own tests.
LANDED = {
    "queue_op",
    "lane_op",
    "assist",
    "run_pack",
    "learning_experiment",
    "learning_proposal",
    "learned",
    "pose_set",
    "pack_words_save",
    "character_plan",
    "character_pictures",
    "character_reference",
    "character_angles",
    "lora_labels",
    "nightly_check",
}


@pytest.mark.parametrize("control", sorted(CONTROLS - LANDED))
def test_every_control_is_unavailable_until_its_package_lands(control):
    handler = registry.CONTROLS[control]

    assert handler.ready(ControlContext(), None) is True  # refused at once, never left waiting
    with pytest.raises(ActionRefused) as refused:
        handler.compile(ControlContext(), None, None, lambda: 1)
    assert refused.value.detail == "control_unavailable"
    assert handler.setting_sets(ControlContext()) == []


@pytest.mark.parametrize(
    "action, options, detail",
    [
        # The clip actions are PHONE-CONTROL P4's (tests/app/test_phone_control_clips.py).
        ("prompt_edit", ActionInput(), "control_unavailable"),
        ("fix_face", ActionInput(variants=("denoise", (0.1, 0.2))), "control_unavailable"),
        ("more_like_this", ActionInput(settings=(("steps", 3),)), "setting_unknown"),
    ],
)
def test_what_a_package_has_not_brought_is_refused(tmp_path, action, options, detail):
    compiler = AppActionCompiler(host=None, repository=None, output_root=tmp_path)

    with pytest.raises(ActionRefused) as refused:
        compiler.compile(action, tmp_path / "x.png", "a" * 64, (), options)

    assert refused.value.detail == detail


def test_a_reserved_action_is_answered_unavailable(env):
    class Refusing:
        def compile(self, *args):
            raise ActionRefused("control_unavailable")

    env.actions._compiler = Refusing()

    ack = env.answer(env.request("prompt_edit"))

    assert (ack["outcome"], ack["reason_code"], ack["receipt"]["detail"]) == (
        "refused",
        "action_unavailable",
        "control_unavailable",
    )


# -- provenance of item actions -------------------------------------------------------------------------------------


def test_an_untouched_action_records_no_control_block(env):
    prepared = env.request("fix_face")
    revision = _summary(env.answer(prepared))["revision"]

    env.answer(env.confirm(prepared, revision))

    assert PHONE_CONTROL_KEY not in _metadata(env)


def test_an_action_that_names_a_recipe_records_it_and_keeps_it_through_the_confirm(env):
    recipe = {"id": "custom-soft", "revision": 2}
    prepared = env.request(
        "fix_face", recipe=recipe, assist={"suggestion_id": "suggestion-0001"}, settings_version=1
    )
    revision = _summary(env.answer(prepared))["revision"]

    env.answer(env.confirm(prepared, revision))

    block = env.admitted()[0].extra_metadata[PHONE_CONTROL_KEY]
    assert block["kind"] == "action_request" and block["name"] == "fix_face"
    assert block["recipe"] == recipe and block["assist"] == {"suggestion_id": "suggestion-0001"}
    assert env.compiler.inputs[-1].recipe == ("custom-soft", 2)
    assert "private" not in json.dumps(block)


def test_each_variants_job_records_its_place(env):
    env.compiler.ready = lambda action: True
    record = env.request(
        "more_like_this",
        step="queue",
        count=2,
        variants={"key": "engine", "values": ["a14b", "ltx"]},
    )

    env.answer(record)

    assert [job.extra_metadata[PHONE_CONTROL_KEY]["variants"] for job in env.admitted()] == [
        {"key": "engine", "index": 1, "of": 2},
        {"key": "engine", "index": 2, "of": 2},
    ]


@pytest.mark.parametrize("action", ["rerun_clip", "prompt_edit"])
def test_a_packages_new_action_is_compiled_by_its_handler(env, action):
    """The package decides how many jobs it makes and where they go; a variant is one job each."""

    class Compiler:
        def ready(self, name):
            return True

        def compile(self, name, path, digest, seeds, options):
            assert len(seeds) == 1  # a fresh seed, which the handler may use
            records = tuple(make_test_njr() for _ in options.variants[1])
            return CompiledAction(
                records, ("Clips.",), (), (name,), reprocess=False, kind="video", title="Again"
            )

    env.actions._compiler = Compiler()
    variants = {"key": "engine", "values": ["a14b", "ltx", "wan"]}
    prepared = env.request(action, variants=variants)
    summary = _summary(env.answer(prepared))
    assert (summary["title"], summary["job_count"], summary["queue_position"]) == (
        "Again",
        3,
        "last",
    )

    ack = env.answer(env.confirm(prepared, summary["revision"], action))

    assert ack["outcome"] == "applied" and len(ack["receipt"]["job_ids"]) == 3
    assert [
        job.extra_metadata[PHONE_CONTROL_KEY]["variants"]["index"] for job in env.admitted()
    ] == [
        1,
        2,
        3,
    ]


# -- what a package may get wrong must not stop the sync ---------------------------------------------------------------


@pytest.mark.parametrize("where", ["refusal", "prepare", "changed"])
def test_a_set_built_by_the_builder_reaches_the_phone_in_the_receipts_shape(env, where):
    """A receipt's ``settings`` names ``action``; the builder's set names ``target``. The gateway takes only the first."""

    built = setting_set("run_pack", [entry("steps", "Steps", "integer")], version=4, hint="h")
    expected = {
        "action": "run_pack",
        "settings_version": 4,
        "hint": "h",
        "settings": built["settings"],
    }
    if where == "refusal":
        env.handler.fail = ActionRefused("settings_stale", settings=built)
        ack = env.answer(env.control("run_pack", rows=[1]))
    else:
        env.handler.adjustable = built
        prepared = env.control("run_pack", rows=[1])
        ack = env.answer(prepared)
        if where == "changed":
            env.handler.jobs = 2
            ack = env.answer(env.confirm_control(prepared, _summary(ack)["revision"]))

    assert ack["receipt"]["settings"] == expected


def test_a_receipt_the_gateway_refuses_is_sent_again_without_it(env):
    env.gateway.refuse_receipts = True
    first = env.control("run_pack", rows=[1])
    second = env.control("run_pack", rows=[2])

    env.sync.run_cycle()

    acks = {ack["record_id"]: ack for ack in env.gateway.acks}
    assert set(acks) == {first["record_id"], second["record_id"]}
    assert all("receipt" not in ack and ack["outcome"] == "applied" for ack in acks.values())
    assert env.sync.status().state == "idle"


def test_a_long_summary_keeps_the_line_that_says_where_it_runs(env):
    env.handler.lines = tuple(f"Row {n}." for n in range(12))
    env.handler.jobs = 201

    lines = _summary(env.answer(env.control("run_pack", rows=[1])))["lines"]

    assert len(lines) == 8 and lines[0] == "This queues 201 jobs."
    assert lines[-1] == "Joins the end of the queue."


@pytest.mark.parametrize("member", ["identity", "result", "adjustable"])
def test_an_answer_that_cannot_be_written_is_refused_not_raised(env, member):
    setattr(env.handler, "title" if member == "identity" else member, object())
    if member == "result":
        env.handler.result = {"value": object()}
    elif member == "adjustable":
        env.handler.adjustable = {"target": "run_pack", "settings_version": 1, "settings": object()}

    ack = env.answer(env.control("run_pack", rows=[1]))

    assert (ack["outcome"], ack["receipt"]["detail"]) == ("refused", "compile_failed")


def test_a_packages_handler_may_leave_its_waiting_action_for_later(env, tmp_path):
    asked = []

    class NotYet(ControlHandler):
        def ready(self, context, request) -> bool:
            asked.append(request)
            return False

    env.actions._compiler = AppActionCompiler(
        host=None,
        repository=None,
        output_root=tmp_path,
        extensions={"rerun_clip": NotYet(), "make_video": NotYet()},
    )
    for record in (
        env.request("rerun_clip", step="queue"),
        env.request("make_video", step="queue", settings={"length": 3}),
    ):
        env.sync.run_cycle()
        assert env.ledger.outcome(record["record_id"]) is None

    assert [request.action for request in asked] == ["rerun_clip", "make_video"]
    assert env.actions.ready("make_video") is True  # a plain one never asks the package
