"""LEARN-LOOP LOOP-3 on the PC: Learning's cards on the phone.

Hermetic, on the P6 rig (``test_phone_control_learning.py``): the phone request goes through the real RG-140 steps
against a fake gateway that checks every payload against the schema; the evidence, profile store and job repository
are temp files and the runner is never called. No backend, model, GPU or display.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import learned, registry
from src.app.phone_control.plan import SectionSource
from src.app.phone_control.sections import SectionPublisher, envelope
from src.generation_profiles.contract import KIND_LEARNING, ProfileRef
from src.generation_profiles.service import GenerationProfileService
from src.generation_profiles.store import GenerationProfileStore
from src.gui.controllers.learning_loop_loader import LearningLoop
from src.learning import learning_digest
from src.learning import proposal_decisions as acts
from src.queue.job_model import Job
from tests.app.test_phone_control_learning import LearningEnv, refused
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tests.helpers.review_gateway_fakes import validate_def
from tests.learning_v2.intelligence_fixtures_830 import MODEL, rating_rows, resolver, write_log


class LoopEnv(LearningEnv):
    """The P6 rig, with the profile service the desktop's model picker uses."""

    def __init__(self, tmp_path: Path, monkeypatch: Any) -> None:
        super().__init__(tmp_path, monkeypatch)
        # P6's rig stands in its own model identity; the cards here resolve names as LOOP-2's tests do.
        self.profile_store = GenerationProfileStore(tmp_path / "profiles")
        self.profiles = GenerationProfileService(
            self.profile_store, resolver(), research=lambda: ()
        )
        self.told = 0
        self.app.generation_profiles = SimpleNamespace(
            service=self.profiles, catalogs=lambda: {}, notify_changed=self._tell
        )
        self.identity = self.profiles.resolve(MODEL).identity.key

    def _tell(self) -> None:
        self.told += 1

    # -- evidence ---------------------------------------------------------------------------------------------

    def append(self, rows: list[dict[str, Any]]) -> None:
        extra = write_log(self.records.with_name("more.jsonl"), rows).read_text("utf-8")
        with self.records.open("a", encoding="utf-8") as handle:
            handle.write(extra)

    def controlled(self) -> None:
        """Controlled ratings strong enough for a make-default card (steps 40)."""

        self.append(rating_rows("exp-1"))

    def observed(self) -> None:
        """Keep and Delete decisions where CFG 7 is kept far more often than CFG 5."""

        rows: list[dict[str, Any]] = []
        for number, (cfg, kept, deleted) in enumerate(((7.0, 36, 4), (5.0, 6, 34))):
            job_id = f"observed-{number}"
            record = make_pipeline_njr(
                job_id=job_id,
                stage_chain=[make_stage_config(model=MODEL, steps=30, cfg_scale=cfg)],
            )
            job = Job(
                job_id=job_id,
                snapshot={"normalized_job": record.to_dict()},
                created_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1),
            )
            job._normalized_record = record  # type: ignore[attr-defined]
            self.repository.record_job_submission(job)
            rows.extend(
                {
                    "primary_model": MODEL,
                    "primary_steps": 30,
                    "metadata": {
                        "record_kind": "review_disposition",
                        "artifact_sha256": hashlib.sha256(f"{job_id}-{i}".encode()).hexdigest(),
                        "review_disposition": "retain" if i < kept else "discard",
                        "image_path": f"C:/out/{job_id}-{i}.png",
                        "source_job_id": job_id,
                    },
                }
                for i in range(kept + deleted)
            )
        self.append(rows)

    # -- the phone --------------------------------------------------------------------------------------------

    def section(self) -> dict:
        """The section as it would be sent, checked against the wire contract."""

        [found] = learned.LearnedSectionSource(self.context, learned.HANDLER)()
        payload = envelope(found, datetime(2026, 11, 30, tzinfo=UTC))
        validate_def(payload, "catalog_section")
        validate_def(payload["body"], "section_body_learned")
        return payload["body"]

    def loop_cards(self) -> tuple:
        return learned.loop_for(self.context).load().proposals

    def card(self, kind: str) -> dict:
        return next(card for card in self.section()["cards"] if card["kind"] == kind)

    def ask(self, card_id: str, step: str, **params: Any) -> tuple[dict, dict]:
        record = self.control("learned", {"proposal": card_id}, step=step, **params)
        return record, self.answer(record)

    def act(self, card: dict, act: str, step: str = "prepare") -> tuple[dict, dict]:
        return self.ask(card["id"], step, act=act, revision=card["revision"])

    def confirmed(self, prepared: dict, ack: dict) -> dict:
        assert ack["outcome"] == "applied", ack
        summary = ack["receipt"]["action_summary"]
        return self.answer(self.confirm_control(prepared, summary["revision"]))

    def decisions(self) -> tuple[acts.ProposalDecision, ...]:
        return acts.read_decisions(self.records)

    def favorite(self) -> ProfileRef | None:
        return self.profile_store.favorite_for(self.identity)


@pytest.fixture
def env(tmp_path, monkeypatch):
    environment = LoopEnv(tmp_path, monkeypatch)
    environment.pair()
    yield environment
    environment.close()


def why(ack: dict, control: str = "learned") -> str:
    return ack["receipt"]["result"][control]["why"]


# -- cards --------------------------------------------------------------------------------------------------------


def test_each_card_says_what_will_change_why_and_on_how_much_evidence(env):
    env.controlled()

    card = env.card("make_default")

    assert card["title"] and "the recipe for test.safetensors" in card["will"]
    assert "Undo" in card["will"]
    assert card["why"]
    assert "controlled ratings in" in card["evidence"]
    assert card["acts"] == ["accept", "not_now", "never"]
    assert "\\" not in json.dumps(env.section()) and "C:" not in json.dumps(env.section())


def test_observational_evidence_only_offers_a_test_never_make_default(env):
    env.observed()

    section = env.section()

    observed = [c for c in section["cards"] if c["evidence_class"] == "observational"]
    assert observed, section
    assert all("accept" not in c["acts"] for c in observed if c["kind"] == "test_this")
    assert not [c for c in observed if c["kind"] == "make_default"]
    card = env.card("test_this")
    assert card["acts"] == ["test", "not_now", "never"] and card["test"]["variable"] == "cfg_scale"

    _record, ack = env.act(card, "accept")

    assert refused(ack) == "operation_unsupported" and env.favorite() is None


# -- accept, journal, Undo ----------------------------------------------------------------------------------------


def test_accept_is_confirmed_then_the_journal_shows_the_change_at_once(env):
    env.controlled()
    card = env.card("make_default")

    prepared, ack = env.act(card, "accept")

    assert ack["outcome"] == "applied" and env.favorite() is None and env.decisions() == ()
    assert ack["receipt"]["action_summary"]["title"] == "Make it the default"

    done = env.confirmed(prepared, ack)

    assert done["outcome"] == "applied" and done["receipt"]["result"]["learned"]["act"] == "accept"
    assert env.favorite().kind == KIND_LEARNING and env.told == 1
    [row] = env.decisions()
    assert (row.decision, row.channel) == (acts.ACCEPTED, "phone")
    assert row.receipt == prepared["record_id"].replace("-", "")
    section = env.section()
    [change] = section["changes"]
    assert change["undo"] and change["proposal"] == card["id"] and "recipe" in change["headline"]
    assert "not enough yet" in change["keep"]
    assert not [c for c in section["cards"] if c["kind"] == "make_default"]


def test_undo_is_confirmed_and_puts_the_previous_favourite_back(env):
    env.controlled()
    env.confirmed(*env.act(env.card("make_default"), "accept"))
    [change] = env.section()["changes"]

    prepared, ack = env.ask(change["proposal"], "prepare", act="undo", decision=change["id"])

    assert env.favorite() is not None
    done = env.confirmed(prepared, ack)
    assert done["outcome"] == "applied" and env.favorite() is None and env.told == 2
    newest, original = env.section()["changes"]
    assert not newest["undo"] and not original["undo"]

    _record, again = env.ask(change["proposal"], "prepare", act="undo", decision=change["id"])
    assert refused(again) == "choice_unavailable" and "already undone" in why(again)


# -- stale cards and replays --------------------------------------------------------------------------------------


def test_a_stale_card_is_refused_and_says_why(env):
    env.controlled()
    card = env.card("make_default")

    _record, ack = env.ask(card["id"], "prepare", act="accept", revision="0" * 24)

    assert refused(ack) == "choice_unavailable" and "changed since this card" in why(ack)
    _record, gone = env.ask("prp-" + "0" * 16, "prepare", act="accept", revision=card["revision"])
    assert "no longer offered" in why(gone)
    assert env.decisions() == () and env.favorite() is None


def test_a_favourite_changed_after_the_summary_refuses_the_confirm(env):
    env.controlled()
    prepared, ack = env.act(env.card("make_default"), "accept")
    saved = env.profile_store.save_custom(
        "Mine", env.profiles.resolve(MODEL).identity, {"steps": 22}, profile_id="custom-mine"
    )
    env.profiles.set_favorite(MODEL, saved.ref)

    done = env.confirmed(prepared, ack)

    assert refused(done) and "changed since this card" in why(done)
    assert env.favorite().profile_id == "custom-mine" and env.decisions() == ()


def test_a_replayed_confirm_changes_nothing_more(env):
    env.controlled()
    prepared, ack = env.act(env.card("make_default"), "accept")
    summary = ack["receipt"]["action_summary"]
    confirm = env.confirm_control(prepared, summary["revision"])
    assert env.answer(confirm)["outcome"] == "applied"

    # The same record again, then a second confirm of the same prepare: one admission either way.
    env.gateway.outbox.append(dict(confirm))
    env.sync.run_cycle()
    second = env.answer(env.confirm_control(prepared, summary["revision"]))

    assert second["outcome"] == "duplicate"
    assert len(env.decisions()) == 1 and env.told == 1


def test_a_confirm_cut_off_before_it_was_answered_is_not_applied_twice(env):
    """A restart between the write and the ledger: the decision row's receipt answers the retry."""

    env.controlled()
    prepared, ack = env.act(env.card("make_default"), "accept")
    summary = ack["receipt"]["action_summary"]
    receipt = prepared["record_id"].replace("-", "")
    [card] = [c for c in env.section()["cards"] if c["kind"] == "make_default"]
    loop = learned.loop_for(env.context)
    loop.accept(
        learned.current_card(loop, card["id"], card["revision"]),
        channel="phone",
        receipt=receipt,
    )

    done = env.answer(env.confirm_control(prepared, summary["revision"]))

    assert done["outcome"] == "applied", done
    assert "Already done" in done["receipt"]["result"]["learned"]["message"]
    assert len(env.decisions()) == 1


# -- Not now, Never, Noted ----------------------------------------------------------------------------------------


def test_not_now_is_one_tap_and_a_replay_writes_one_row(env):
    env.controlled()
    card = env.card("make_default")

    record, ack = env.act(card, "not_now", step="queue")
    env.gateway.outbox.append(dict(record))
    env.sync.run_cycle()

    assert ack["outcome"] == "applied" and ack["receipt"]["result"]["learned"]["act"] == "not_now"
    [row] = env.decisions()
    assert row.decision == acts.NOT_NOW and row.channel == "phone"
    section = env.section()
    assert section["hidden"] == 1 and card["id"] not in [c["id"] for c in section["cards"]]
    assert env.favorite() is None


def test_never_is_confirmed_first(env):
    env.controlled()
    card = env.card("make_default")
    prepared, ack = env.act(card, "never")
    assert env.decisions() == ()

    env.confirmed(prepared, ack)

    assert [row.decision for row in env.decisions()] == [acts.NEVER]
    assert card["id"] not in [c["id"] for c in env.section()["cards"]]


def test_a_prompt_note_is_noted_in_one_tap_and_changes_no_setting(env, monkeypatch):
    note = learning_digest.Proposal(
        proposal_id="prp-" + "a" * 16,
        kind="prompt_note",
        title="Embedding makes a difference on test.safetensors",
        reasons=("observed",),
        changes="Records that you noted it. No PromptPack or setting changes.",
        fingerprint="b" * 24,
        evidence_class="observational",
        limitation="observed",
        model=MODEL,
        factor="Embedding",
        evidence="80 of your Keep and Delete decisions",
    )
    digest = learning_digest.Digest(proposals=(note,))
    monkeypatch.setattr(LearningLoop, "_digest", lambda _self: digest)
    card = env.card("prompt_note")
    assert card["acts"] == ["accept", "not_now", "never"]

    _record, ack = env.act(card, "accept", step="queue")

    assert ack["outcome"] == "applied", ack
    assert env.favorite() is None and env.told == 0
    assert [row.kind for row in env.decisions()] == ["prompt_note"]


def test_restore_brings_back_the_cards_put_aside_and_a_second_restore_says_nothing_is_hidden(env):
    env.controlled()
    card = env.card("make_default")
    env.act(card, "not_now", step="queue")
    assert env.section()["hidden"] == 1

    _record, ack = env.ask("all", "queue", act="restore")

    assert ack["outcome"] == "applied", ack
    assert [row.decision for row in env.decisions()][-1] == acts.RESTORED
    section = env.section()
    assert section["hidden"] == 0 and card["id"] in [c["id"] for c in section["cards"]]
    _record, again = env.ask("all", "queue", act="restore")
    assert again["outcome"] != "applied"


def test_never_is_refused_on_a_finish_or_close_card_and_its_card_offers_no_never(env, monkeypatch):
    finish = learning_digest.Proposal(
        proposal_id="prp-" + "c" * 16,
        kind="finish_or_close",
        title="Finish or close the open test",
        reasons=("open",),
        changes="Closes the finished test.",
        fingerprint="d" * 24,
        evidence_class="controlled",
        limitation="",
        model=MODEL,
        factor="cfg_scale",
        targets=("exp-open",),
    )
    digest = learning_digest.Digest(proposals=(finish,))
    monkeypatch.setattr(LearningLoop, "_digest", lambda _self: digest)
    card = env.card("finish_or_close")
    assert "never" not in card["acts"]

    _prepared, ack = env.act(card, "never")

    assert ack["outcome"] != "applied", ack
    assert env.decisions() == ()


# -- Test it ------------------------------------------------------------------------------------------------------


def named_card(card: dict) -> dict:
    return {"id": card["id"], "revision": card["revision"]}


def test_test_it_prepares_through_learning_and_queues_only_on_confirm(env):
    env.observed()
    card = env.card("test_this")

    prepared, ack = env.ask_test(card=named_card(card))

    assert ack["outcome"] == "applied", ack
    summary = ack["receipt"]["action_summary"]
    assert any(line.startswith("For the Learned card:") for line in summary["lines"]), summary
    assert env.decisions() == () and env.admitted() == []

    done = env.confirm(prepared, ack)

    assert done["outcome"] == "applied" and done["receipt"]["job_ids"], done
    [row] = env.decisions()
    assert (row.kind, row.decision, row.channel) == ("test_this", acts.ACCEPTED, "phone")
    assert row.test_experiment_id == done["receipt"]["result"]["learning_experiment"]["experiment"]
    assert row.receipt == prepared["record_id"].replace("-", "")
    assert not [
        c for c in env.section()["cards"] if c["kind"] == "test_this"
    ]  # queued test: card leaves
    assert env.favorite() is None

    again = env.confirm(prepared, ack)
    assert again["outcome"] == "duplicate" and len(env.decisions()) == 1


@pytest.mark.parametrize(
    ("change", "detail", "says"),
    [
        ({"revision": "0" * 24}, "choice_unavailable", "changed since this card"),
        ({"values": [4, 5, 6, 7, 8, 9], "images_per_value": 3}, "setting_invalid", "at most 16"),
        ({"model": "other.safetensors"}, "operation_unsupported", "not made with"),
    ],
    ids=["a stale card", "too many pictures", "another model"],
)
def test_test_it_is_refused_with_the_reason_before_anything_is_frozen(env, change, detail, says):
    env.observed()
    card = env.card("test_this")
    named = named_card(card)
    extra = dict(change)
    if "revision" in extra:
        named["revision"] = extra.pop("revision")
    if "model" in extra:
        other = extra.pop("model")
        from tests.learning.test_phone_experiment_p6 import picture_record

        env.source = picture_record(
            config={"model": other, "width": 1024, "height": 1024},
            stage_chain=(
                make_stage_config(
                    stage_type="txt2img",
                    model=other,
                    steps=30,
                    cfg_scale=7.0,
                    sampler_name="Euler",
                    scheduler="Normal",
                ),
            ),
        )

    _record, ack = env.ask_test(card=named, **extra)

    assert refused(ack) == detail, ack
    assert says in why(ack, "learning_experiment")
    assert env.decisions() == () and env.admitted() == []
    assert list(env.store.root.rglob("*.json")) == []


# -- publishing ---------------------------------------------------------------------------------------------------


class _Client:
    def __init__(self, *features: str) -> None:
        self.features = features
        self.sent: list[str] = []

    def send_catalog_section(self, name: str, payload: dict) -> bool:
        validate_def(payload, "catalog_section")
        self.sent.append(name)
        return True


def test_the_section_goes_only_to_a_gateway_that_lists_learning_loop(env):
    env.controlled()
    sources = registry.CONTROLS["learned"].section_sources(env.context)
    # LEARN-PHONE-OPEN: a second source for a gateway that also lists learning_open (the first then stands down).
    assert [source.feature for source in sources] == ["learning_loop", "learning_open"]
    older, newer = _Client("catalog_sections"), _Client("catalog_sections", "learning_loop")
    newest = _Client("catalog_sections", "learning_loop", "learning_open")

    SectionPublisher(sources).step(older, 0.0)
    SectionPublisher(sources).step(newer, 0.0)
    SectionPublisher(sources).step(newest, 0.0)

    assert older.sent == [] and newer.sent == ["learned"] and newest.sent == ["learned"]
    assert isinstance(sources[0], SectionSource)


def test_an_act_publishes_the_section_again_before_it_is_due(env):
    env.controlled()
    publisher = SectionPublisher(registry.CONTROLS["learned"].section_sources(env.context))
    client = _Client("catalog_sections", "learning_loop")
    publisher.step(client, 0.0)
    publisher.step(client, 1.0)
    assert client.sent == ["learned"]

    env.act(env.card("make_default"), "not_now", step="queue")
    # The act marks the section due; the registry's handler is the one the publisher asks.
    publisher.step(client, 2.0)

    assert client.sent == ["learned", "learned"]


def test_no_application_means_no_learned_section(env):
    assert learned.HANDLER.section_sources(SimpleNamespace(app=None)) == ()


# -- the PC's own Test it (LEARNED-3) ----------------------------------------------------------------------------


def _own_start(env):
    from src.app.phone_control.learning_start import Start

    for path in env.root.rglob("*.png"):
        if hashlib.sha256(path.read_bytes()).hexdigest() == env.sha:
            return Start(env.library_id, env.sha, "job-1", "", path)
    raise AssertionError("the published picture is not under the output root")


def _tester(env):
    from src.app.phone_control.learning_test_pc import PcTester

    start = _own_start(env)
    finder = SimpleNamespace(starts_of=lambda _proposal: [start])
    return PcTester(env.context, finder)  # type: ignore[arg-type]


def test_the_pc_test_starts_from_a_picture_that_was_scrubbed_when_sent(env):
    """The phone library names an item by the digest of the bytes it SENT; the PC's file has its own digest."""

    from src.app.phone_control.learning_start import Start
    from src.app.phone_control.learning_test_pc import PcTester, PcTestRefused

    env.observed()
    proposal = next(p for p in env.loop_cards() if p.kind == "test_this")
    resources = {
        "models": ["test.safetensors"],
        "samplers": ["Euler", "DPM++ 2M"],
        "schedulers": ["Normal"],
        "vaes": [],
    }
    own = _own_start(env)
    public = hashlib.sha256(b"the scrubbed bytes").hexdigest()
    assert public != env.sha

    def tester(start):
        return PcTester(env.context, SimpleNamespace(starts_of=lambda _proposal: [start]))  # type: ignore[arg-type]

    scrubbed = Start(env.library_id, public, "job-1", "", own.path, env.sha)
    test = tester(scrubbed).prepare(proposal, 0, resources)
    # The same test as the phone would freeze from this picture: its identity comes from the file, not the wire.
    assert test.experiment_id == tester(own).prepare(proposal, 0, resources).experiment_id

    # Checked against the public digest alone, the untouched file would be called changed.
    with pytest.raises(PcTestRefused):
        tester(Start(env.library_id, public, "job-1", "", own.path)).prepare(proposal, 0, resources)


def test_the_pc_prepares_a_test_from_a_start_picture_and_queues_nothing_until_admitted(env):
    from src.app.phone_control.learning_test_pc import PcTestRefused

    env.observed()
    proposal = next(p for p in env.loop_cards() if p.kind == "test_this")
    tester = _tester(env)
    resources = {
        "models": ["test.safetensors"],
        "samplers": ["Euler", "DPM++ 2M"],
        "schedulers": ["Normal"],
        "vaes": [],
    }

    test = tester.prepare(proposal, 0, resources)

    assert any("pictures" in line for line in test.lines) and env.admitted() == []
    recorded: list[tuple] = []
    words = tester.admit(test, lambda *args: recorded.append(args))
    assert "queued" in words and env.admitted()
    assert recorded and recorded[0][0] is proposal and recorded[0][1] == test.experiment_id

    with pytest.raises(PcTestRefused, match="lists were not read"):
        tester.prepare(proposal, 0, None)
    empty = SimpleNamespace(starts_of=lambda _proposal: [])
    from src.app.phone_control.learning_test_pc import PcTester

    with pytest.raises(PcTestRefused):
        PcTester(env.context, empty).prepare(proposal, 0, resources)  # type: ignore[arg-type]
