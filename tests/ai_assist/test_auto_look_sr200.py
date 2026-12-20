"""SMART-REVIEW-200: the automatic look. Fakes only: no worker, no Ollama, no gateway and no GPU is ever contacted."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.ai_assist.contracts import (
    AssistOutcome,
    AssistRequest,
    AssistSuggestion,
    ImageReviewAnswer,
    ImageReviewFinding,
    OutcomeCode,
    SuggestionKind,
)
from src.ai_assist.remote_preview import (
    DEFAULT_MODEL,
    ENDPOINT,
    REVIEW_VISION_MODELS,
    RUNTIME_VERSION,
    UNCENSORED_MODEL,
    VISION_MODELS,
    RemoteApproval,
)
from src.app.review_gateway_protocol import utc_text
from src.app.review_gateway_store import SyncLedger
from src.controller.app_controller_services import auto_look, auto_look_files
from src.controller.app_controller_services.ai_assist_integration import AiAssistIntegration
from src.controller.app_controller_services.auto_look import (
    BACKOFF_SECONDS,
    GIVE_WAY_SECONDS,
    IDLE_SECONDS,
    KEEP_ALIVE_SECONDS,
    MAX_ATTEMPTS,
    MAX_FALLBACK_FAILURES,
    AutoLook,
)
from src.controller.app_controller_services.auto_look_files import (
    PLACE_FILE,
    SWITCH_FILE,
    PublishedLedger,
    load_switch,
    save_switch,
)
from src.learning.learning_record import LearningRecordWriter
from src.review.ai_looks import ARM_DEFAULT, ARM_UNCENSORED, look_for, read_looks
from src.review.review_evidence import EvidenceIndex, save_disposition

QWEN = RemoteApproval(ENDPOINT, DEFAULT_MODEL, "a" * 64, RUNTIME_VERSION)
UNCENSORED = RemoteApproval(ENDPOINT, UNCENSORED_MODEL, "c" * 64, RUNTIME_VERSION)
DECLINED = (OutcomeCode.REFUSED_BY_MODEL, "refused_declined")
UNREADABLE = (OutcomeCode.REFUSED_BY_MODEL, "refused_image_unreadable")
AWAY = (OutcomeCode.UNAVAILABLE, "remote_disconnected")
MALFORMED = (OutcomeCode.MALFORMED, "not_json")
TIMEOUT = (OutcomeCode.TIMEOUT, "request_timeout")


def suggested(request: AssistRequest, answer: ImageReviewAnswer) -> AssistSuggestion:
    return AssistSuggestion("fake", request.kind, request.request_id, image_review=answer)


class FakeService:
    """Answers "clean" unless told otherwise; ``answers`` is used up first, ``by_model`` next."""

    def __init__(self) -> None:
        self.asks: list[tuple[str, bytes, int]] = []
        self.answers: list[tuple[OutcomeCode, str]] = []
        self.by_model: dict[str, tuple[OutcomeCode, str]] = {}
        self.cancelled = 0
        self.during = lambda: None

    @property
    def models(self) -> list[str]:
        return [model for model, _picture, _keep in self.asks]

    def look(self, request: AssistRequest, approval: RemoteApproval, *, keep_alive: int = 0):
        assert request.kind is SuggestionKind.IMAGE_REVIEW and request.is_current()
        self.asks.append((approval.model, request.image_jpeg, keep_alive))
        self.during()
        told = self.answers.pop(0) if self.answers else self.by_model.get(approval.model)
        if told is not None:
            return AssistOutcome(told[0], request.request_id, told[1])
        answer = ImageReviewAnswer("clean", (), "1")
        suggestion = suggested(request, answer)
        return AssistOutcome(
            OutcomeCode.SUGGESTION, request.request_id, suggestion=suggestion, elapsed_ms=4200
        )

    def cancel_look(self) -> None:
        self.cancelled += 1


class Desk:
    """The owner's PC: an output folder, the phone ledger, the records file, and an automatic look over them."""

    def __init__(self, folder: Path) -> None:
        self.output = folder / "output"
        self.output.mkdir()
        self.records = folder / "records" / "learning_records.jsonl"
        self.records.parent.mkdir()
        self.settings_dir = folder / "settings"
        self.ledger = SyncLedger(folder / "ledger.sqlite3")
        self.ledger.set_meta({"made": "yes"})
        self.service = FakeService()
        self.remote = SimpleNamespace(preferred=True, approvals=(QWEN, UNCENSORED))
        self.now = 1000.0
        self._n = 0
        self.look = self.restart()

    def restart(self) -> AutoLook:
        self.look = AutoLook(
            self.service,
            lambda: self.remote,
            output_root=lambda: self.output,
            records_path=self.records,
            ledger=PublishedLedger(self.ledger.path),
            settings_dir=self.settings_dir,
            clock=lambda: self.now,
        )
        return self.look

    def publish(self, *, minutes: float = 1, kind: str = "image", sent: str = "", **more) -> str:
        """A new picture sent to the phone ``minutes`` from now; returns the digest of the file on this PC."""

        self._n += 1
        name = f"shape_{self._n}.png"
        Image.new("RGB", (32, 32), (self._n, 80, 160)).save(self.output / name)
        # Windows stamps a file up to 16 ms behind time.time(), so a picture written right after the look's start
        # could carry an earlier time than that start and be skipped as backlog. Put it clearly after.
        written = time.time() + 1.0
        os.utime(self.output / name, (written, written))
        digest = hashlib.sha256((self.output / name).read_bytes()).hexdigest()
        at = utc_text(datetime.now(UTC) + timedelta(minutes=minutes))
        state = more.get("state", "published")
        self.ledger.mark_published(f"id{self._n}", "v", name, sent or digest, kind, state, at)
        if sent:
            self.ledger.set_public_digest(f"id{self._n}", sent, digest)
        return digest

    def run(self, steps: int = 30) -> list[float]:
        """Steps until the look has nothing to do at once."""

        waits = []
        for _ in range(steps):
            waits.append(self.look.step())
            if waits[-1]:
                break
        return waits

    def looked(self) -> dict[tuple[str, str], str]:
        return {key: look.outcome for key, look in read_looks(self.records).items()}


@pytest.fixture
def desk(tmp_path):
    made = Desk(tmp_path)
    yield made
    made.ledger.close()


@pytest.fixture
def started(desk) -> Desk:
    assert desk.run() == [IDLE_SECONDS]  # the first run: it starts at "now"
    return desk


# ---------------------------------------------------------------------------------------------------------- the switch


def test_the_switch_is_on_when_it_was_never_set_and_off_when_its_file_is_damaged(tmp_path) -> None:
    assert load_switch(tmp_path) is True
    save_switch(False, tmp_path)
    assert load_switch(tmp_path) is False
    save_switch(True, tmp_path)
    assert load_switch(tmp_path) is True
    good = (tmp_path / SWITCH_FILE).read_text(encoding="utf-8")
    for damaged in (
        "",
        "{",
        "[]",
        "true",
        good.replace("true", "1"),
        good.replace("true", '"yes"'),
        good.replace("v1", "v2"),
        good.replace("}", ', "enabled": true}'),
        " " * 3000 + good,
    ):
        (tmp_path / SWITCH_FILE).write_text(damaged, encoding="utf-8")
        assert load_switch(tmp_path) is False, damaged[:40]


def test_off_stops_new_looks_and_cancels_the_running_one(started) -> None:
    started.publish()
    assert started.look.set_enabled(False) == ""
    assert started.service.cancelled == 1 and started.look.state_text() == "Off."
    started.run()
    assert not started.service.asks
    assert started.restart().enabled is False

    # On again: what arrived while it was off is not looked at; what arrives next is.
    started.look.set_enabled(True)
    (started.output / "shape_1.png").touch()
    started.run()
    after = started.publish(minutes=5)
    started.run()
    assert (after, ARM_DEFAULT) in started.looked()


def test_a_cancelled_look_is_no_longer_current_once_the_switch_is_off(started) -> None:
    started.publish()
    seen = []
    real = started.service.look

    def look(request, approval, **more):
        started.look.set_enabled(False)
        seen.append(request.is_current())
        return AssistOutcome(OutcomeCode.CANCELLED, request.request_id, "cancelled")

    started.service.look = look
    started.run()
    started.service.look = real
    assert seen == [False] and not started.looked() and started.look.state_text() == "Off."


def test_a_switch_that_cannot_be_saved_says_so_and_still_holds(started, monkeypatch) -> None:
    def broken(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(auto_look, "save_switch", broken)
    assert "could not be saved" in started.look.set_enabled(False)
    assert started.look.enabled is False


# ----------------------------------------------------------------------------------------------------- which pictures


def test_the_first_run_skips_the_backlog(desk) -> None:
    for n in range(3):
        desk.publish(minutes=-10 + n)
    assert desk.run() == [IDLE_SECONDS] and not desk.service.asks
    new = desk.publish()
    desk.run()
    assert desk.looked() == {(new, ARM_DEFAULT): "suggestion"}


def test_a_damaged_place_starts_at_now_and_not_at_the_backlog(started) -> None:
    started.publish(minutes=-5)
    (started.settings_dir / PLACE_FILE).write_text("{", encoding="utf-8")
    started.restart()
    assert started.run() == [IDLE_SECONDS] and not started.service.asks


def test_the_newest_picture_is_first_and_videos_and_unsent_items_are_skipped(started) -> None:
    older, newer = started.publish(minutes=1), started.publish(minutes=2)
    started.publish(minutes=3, kind="video")
    started.publish(minutes=4, state="skipped")
    started.run()
    rows = list(read_looks(started.records))
    assert rows == [(newer, ARM_DEFAULT), (older, ARM_DEFAULT)]


def test_the_first_picture_of_a_day_of_1100_still_gets_its_look(started) -> None:
    """The busiest day so far: 1,100 newer pictures (here already gone from the disk) must not push it out."""

    first, later = started.publish(minutes=1), datetime.now(UTC) + timedelta(minutes=2)
    for n in range(1100):
        at = utc_text(later + timedelta(seconds=n))
        digest = hashlib.sha256(str(n).encode()).hexdigest()
        started.ledger.mark_published(
            f"b{n}", "v", f"gone_{n}.png", digest, "image", "published", at
        )
    started.run()
    assert set(started.looked()) == {(first, ARM_DEFAULT)}


def test_an_old_file_sent_to_the_phone_again_is_still_backlog(started) -> None:
    started.publish()
    os.utime(started.output / "shape_1.png", (1_000_000, 1_000_000))
    assert started.run() == [IDLE_SECONDS] and not started.service.asks


def test_a_picture_skipped_first_and_sent_later_is_looked_at(started) -> None:
    """Why the place is the ledger's publish time and not its row number: the row keeps its old number."""

    late = started.publish(minutes=1, state="skipped")
    started.publish(minutes=2)
    started.run()
    assert len(started.looked()) == 1
    at = utc_text(datetime.now(UTC) + timedelta(minutes=3))
    started.ledger.mark_published("id1", "v", "shape_1.png", late, "image", "published", at)
    started.run()
    assert (late, ARM_DEFAULT) in started.looked()


def test_a_picture_the_owner_already_rated_is_skipped(started) -> None:
    rated, waiting = started.publish(), started.publish(minutes=2)
    writer = LearningRecordWriter(started.records)
    save_disposition(writer, image_path=started.output / "shape_1.png", disposition="retain")
    started.run()
    assert set(started.looked()) == {(waiting, ARM_DEFAULT)}
    assert (rated, ARM_DEFAULT) not in started.looked()


def test_the_same_bytes_are_asked_about_once_and_a_restart_repeats_nothing(started) -> None:
    digest = started.publish()
    at = utc_text(datetime.now(UTC) + timedelta(minutes=2))
    started.ledger.mark_published("copy", "v", "shape_1.png", digest, "image", "published", at)
    second = started.publish(minutes=3)
    started.look.step()
    started.restart()  # closed after the first of two pictures
    started.run()
    assert len(started.service.asks) == 2
    (
        started.settings_dir / PLACE_FILE
    ).unlink()  # even without its place, the records say what was asked
    started.restart()
    started.run()
    assert set(started.looked()) == {(digest, ARM_DEFAULT), (second, ARM_DEFAULT)}
    assert len(started.service.asks) == 2


def test_the_row_is_keyed_on_the_digest_the_owners_decision_carries(started) -> None:
    """The phone may know a picture by scrubbed bytes; the owner's decision row holds the digest of the file here."""

    digest = started.publish(sent="d" * 64)
    started.run()
    assert set(started.looked()) == {(digest, ARM_DEFAULT)}
    path = started.output / "shape_1.png"
    row = save_disposition(
        LearningRecordWriter(started.records), image_path=path, disposition="retain"
    )
    assert row.metadata["artifact_sha256"] == digest == started.ledger.file_digest("id1", "d" * 64)
    assert EvidenceIndex.read(started.records).disposition("", digest).disposition == "retain"
    assert look_for(digest, started.records).status == "suggestion"


def test_a_changed_missing_or_broken_file_is_never_sent(started) -> None:
    for n, minutes in ((1, 1), (2, 2), (3, 3)):
        started.publish(minutes=minutes)
        assert (started.output / f"shape_{n}.png").is_file()
    Image.new("RGB", (9, 9)).save(started.output / "shape_1.png")
    (started.output / "shape_2.png").unlink()
    broken = started.output / "shape_3.png"
    broken.write_bytes(b"not a picture")
    digest = hashlib.sha256(b"not a picture").hexdigest()
    at = utc_text(datetime.now(UTC) + timedelta(minutes=4))
    started.ledger.mark_published("id3", "v", "shape_3.png", digest, "image", "published", at)
    assert started.run()[-1] == IDLE_SECONDS
    assert not started.service.asks and not started.looked()


def test_the_picture_sent_is_the_reduced_jpeg(started) -> None:
    started.publish()
    started.run()
    assert started.service.asks[0][1].startswith(b"\xff\xd8")


def test_without_a_phone_library_it_waits_quietly(started, caplog) -> None:
    started.look._ledger = PublishedLedger(started.output / "absent.sqlite3")
    with caplog.at_level(logging.INFO):
        for _ in range(5):
            assert started.look.step() == BACKOFF_SECONDS[1]
    assert started.look.state_text() == "Waiting for the phone library."
    assert len([r for r in caplog.records if "Automatic AI look" in r.message]) == 1
    assert not (started.output / "absent.sqlite3").exists()


# -------------------------------------------------------------------------------------------------- it always gives way


@pytest.mark.parametrize("code", [OutcomeCode.CANCELLED, OutcomeCode.BUSY])
def test_a_look_the_owner_interrupted_is_asked_again_later(started, code) -> None:
    digest = started.publish()
    started.service.answers = [(code, "owner")] * 5
    for _ in range(
        5
    ):  # more often than MAX_ATTEMPTS: an interruption is not a failure of the picture
        assert started.look.step() == GIVE_WAY_SECONDS
    assert started.look.state_text() == "Waiting while you use the AI." and not started.looked()
    started.run()
    assert started.looked() == {(digest, ARM_DEFAULT): "suggestion"}


@pytest.mark.parametrize(
    "answer, state",
    [
        (AWAY, "Waiting for the worker."),
        ((OutcomeCode.UNAVAILABLE, "remote_health_http"), "Waiting for the worker."),
        ((OutcomeCode.GENERATION_ACTIVE, "worker_touchup_running"), "touch-up on the worker"),
        ((OutcomeCode.INTEGRITY_FAILED, "remote_digest_mismatch"), "not the approved one"),
    ],
)
def test_a_worker_that_cannot_answer_is_asked_less_and_less_without_a_log_flood(
    started, answer, state, caplog
) -> None:
    digest = started.publish()
    started.service.by_model[DEFAULT_MODEL] = answer
    with caplog.at_level(logging.INFO):
        waits = [started.look.step() for _ in range(7)]
    assert tuple(waits) == (*BACKOFF_SECONDS, BACKOFF_SECONDS[-1], BACKOFF_SECONDS[-1])
    assert state in started.look.state_text() and not started.looked()
    ours = [r for r in caplog.records if r.name == auto_look.__name__]
    assert len(ours) <= 14 and not any(r.levelno >= logging.WARNING for r in ours)
    started.service.by_model.clear()
    started.run()
    assert started.looked() == {(digest, ARM_DEFAULT): "suggestion"}


def test_nothing_is_asked_while_preview_is_off_or_the_default_model_is_not_approved(
    started,
) -> None:
    started.publish()
    started.remote.preferred = False
    started.run()
    assert "Remote Preview is off" in started.look.state_text()
    started.remote.preferred, started.remote.approvals = True, (UNCENSORED,)
    started.run()
    assert "not approved" in started.look.state_text() and not started.service.asks


@pytest.mark.parametrize("answer, word", [(TIMEOUT, "timeout"), (MALFORMED, "malformed")])
def test_a_picture_that_keeps_failing_is_given_up_with_a_reason(started, answer, word) -> None:
    bad, good = started.publish(minutes=2), started.publish(minutes=1)
    started.service.answers = [answer]
    started.look.step()
    started.look.step()  # the other picture is not held up by the failing one
    assert started.looked() == {(good, ARM_DEFAULT): "suggestion"}
    started.service.answers = [answer] * (MAX_ATTEMPTS - 1)
    for _ in range(MAX_ATTEMPTS - 1):
        started.look.step()
    assert started.looked()[(bad, ARM_DEFAULT)] == word
    count = len(started.service.asks)
    started.run()
    assert len(started.service.asks) == count


def test_the_model_stays_loaded_only_while_another_picture_is_ready_for_it(started) -> None:
    for minutes in (1, 2, 3):
        started.publish(minutes=minutes)
    started.run()
    assert [keep for *_rest, keep in started.service.asks] == [
        KEEP_ALIVE_SECONDS,
        KEEP_ALIVE_SECONDS,
        0,
    ]


def test_an_answer_that_could_not_be_saved_is_saved_later_and_not_asked_again(
    started, monkeypatch
) -> None:
    digest = started.publish()
    real = auto_look.append_look

    def busy(*_args):
        raise TimeoutError("another writer")

    monkeypatch.setattr(auto_look, "append_look", busy)
    assert started.look.step() in BACKOFF_SECONDS and started.look.step() in BACKOFF_SECONDS
    assert "could not be saved" in started.look.state_text()
    monkeypatch.setattr(auto_look, "append_look", real)
    started.run()
    assert started.looked() == {(digest, ARM_DEFAULT): "suggestion"}
    assert len(started.service.asks) == 1


# --------------------------------------------------------------------------------------------- the uncensored fallback


def test_a_declined_picture_goes_to_the_uncensored_model_once_and_both_are_recorded(
    started,
) -> None:
    first, second = started.publish(minutes=2), started.publish(minutes=1)
    started.service.by_model[DEFAULT_MODEL] = DECLINED
    started.run()
    assert (
        started.service.models == [DEFAULT_MODEL] * 2 + [UNCENSORED_MODEL] * 2
    )  # one model change
    assert started.looked() == {
        (first, ARM_DEFAULT): "declined",
        (second, ARM_DEFAULT): "declined",
        (first, ARM_UNCENSORED): "suggestion",
        (second, ARM_UNCENSORED): "suggestion",
    }
    rows = read_looks(started.records)
    assert rows[(first, ARM_UNCENSORED)].model_digest == UNCENSORED.digest


def test_the_uncensored_model_declining_too_is_the_end(started) -> None:
    digest = started.publish()
    started.service.by_model = {DEFAULT_MODEL: DECLINED, UNCENSORED_MODEL: DECLINED}
    started.run()
    started.restart()
    started.run()
    assert started.service.models == [DEFAULT_MODEL, UNCENSORED_MODEL]
    assert started.looked()[(digest, ARM_UNCENSORED)] == "declined"


def test_without_its_own_approval_the_uncensored_model_is_never_asked(started) -> None:
    digest = started.publish()
    started.remote.approvals = (QWEN,)
    started.service.by_model[DEFAULT_MODEL] = DECLINED
    started.run()
    assert started.service.models == [DEFAULT_MODEL]
    assert started.looked() == {(digest, ARM_DEFAULT): "declined"}


@pytest.mark.parametrize("answer", [UNREADABLE, TIMEOUT, MALFORMED, AWAY])
def test_only_a_decline_starts_the_fallback(started, answer) -> None:
    started.publish()
    started.service.by_model[DEFAULT_MODEL] = answer
    for _ in range(MAX_ATTEMPTS + 2):
        started.look.step()
    assert UNCENSORED_MODEL not in started.service.models


def test_an_uncensored_model_that_keeps_failing_is_stopped_for_the_session(started) -> None:
    digests = [started.publish(minutes=n) for n in range(1, MAX_FALLBACK_FAILURES + 3)]
    started.service.by_model = {DEFAULT_MODEL: DECLINED, UNCENSORED_MODEL: MALFORMED}
    for _ in range(30):
        started.look.step()
    assert started.service.models.count(UNCENSORED_MODEL) == MAX_FALLBACK_FAILURES
    failed = [look for look in read_looks(started.records).values() if look.arm == ARM_UNCENSORED]
    assert {look.outcome for look in failed} == {"malformed"} and not any(x.verdict for x in failed)
    assert "not asked again until a restart" in started.look.state_text()
    assert all((digest, ARM_DEFAULT) in started.looked() for digest in digests)


def test_an_uncensored_model_that_is_not_the_approved_one_is_not_asked_twice(started) -> None:
    started.publish(), started.publish(minutes=2)
    mismatch = (OutcomeCode.INTEGRITY_FAILED, "remote_digest_mismatch")
    started.service.by_model = {DEFAULT_MODEL: DECLINED, UNCENSORED_MODEL: mismatch}
    for _ in range(8):
        started.look.step()
    assert started.service.models.count(UNCENSORED_MODEL) == 1


def test_motion_ideas_still_accept_only_the_default_vision_models() -> None:
    assert UNCENSORED_MODEL not in VISION_MODELS
    assert REVIEW_VISION_MODELS == VISION_MODELS | {UNCENSORED_MODEL}


# --------------------------------------------------------------------------------------------------- record and lifetime


def test_the_record_and_the_place_hold_no_file_name_or_path(started) -> None:
    started.publish()
    started.service.answers = []
    started.run()
    kept = started.records.read_text(encoding="utf-8") + (
        started.settings_dir / PLACE_FILE
    ).read_text(encoding="utf-8")
    assert "shape_" not in kept and started.output.parent.name not in kept
    assert set(json.loads((started.settings_dir / PLACE_FILE).read_text())) == {
        "schema",
        "at",
        "since",
    }


def test_a_defective_answer_is_recorded_with_its_categories_and_regions(
    started, monkeypatch
) -> None:
    digest = started.publish()
    answer = ImageReviewAnswer("defective", (ImageReviewFinding("Hands", "left"),), "2")

    def look(request, _approval, **_more):
        suggestion = suggested(request, answer)
        return AssistOutcome(OutcomeCode.SUGGESTION, request.request_id, suggestion=suggestion)

    monkeypatch.setattr(started.service, "look", look)
    started.run()
    row = read_looks(started.records)[(digest, ARM_DEFAULT)]
    assert (row.verdict, row.findings, row.subject_count) == (
        "defective",
        (("Hands", "left"),),
        "2",
    )


def test_shutdown_stops_the_thread_and_cancels_a_running_look(started) -> None:
    started.publish()
    running, release = threading.Event(), threading.Event()

    def during() -> None:
        running.set()
        assert release.wait(20)

    started.service.during = during
    started.service.by_model[DEFAULT_MODEL] = (OutcomeCode.CANCELLED, "shutdown")
    started.service.cancel_look = release.set
    started.look.start()
    assert running.wait(20)
    started.look.begin_shutdown()
    assert started.look.join(20) and not started.looked()


def test_an_unexpected_error_is_waited_out_and_never_names_a_file(started, caplog) -> None:
    def broken(*_args):
        started.look._stop.set()
        raise RuntimeError("secret_name.png")

    started.look._ledger = SimpleNamespace(newer_than=broken)
    started.look._wake.set()
    with caplog.at_level(logging.INFO):
        started.look._work()
    assert "RuntimeError" in caplog.text and "secret_name" not in caplog.text


def test_the_integration_owns_one_look_and_closes_it_first() -> None:
    events = []
    look = SimpleNamespace(
        begin_shutdown=lambda: events.append("look stops"),
        join=lambda _timeout: events.append("look joined") or True,
    )
    owner = AiAssistIntegration.__new__(AiAssistIntegration)
    owner._lock = threading.RLock()
    owner._closed = False
    owner.auto_look = None
    owner.quiescent = None
    owner.service = SimpleNamespace(
        begin_shutdown=lambda: events.append("service stops"),
        shutdown=lambda _timeout: events.append("service closed") or True,
    )
    assert owner.attach_auto_look(look) and not owner.attach_auto_look(look)
    assert owner.shutdown(1.0) is True
    assert events == ["service stops", "look stops", "look joined", "service closed"]
    owner.auto_look = None
    assert not owner.attach_auto_look(look)  # closed


def test_starting_without_ai_assist_or_with_a_failure_leaves_the_app_running(monkeypatch) -> None:
    assert auto_look.start_auto_look(SimpleNamespace()) is None
    assert (
        auto_look.start_auto_look(SimpleNamespace(ai_assist=SimpleNamespace(service=None))) is None
    )

    def broken(*_args, **_more):
        raise RuntimeError("no")

    monkeypatch.setattr(auto_look, "AutoLook", broken)
    app = SimpleNamespace(ai_assist=SimpleNamespace(service=object()))
    assert auto_look.start_auto_look(app) is None


def test_the_ledger_is_opened_read_only(desk, monkeypatch) -> None:
    opened = []
    real = auto_look_files.sqlite3.connect
    monkeypatch.setattr(
        auto_look_files.sqlite3, "connect", lambda *a, **k: opened.append(a[0]) or real(*a, **k)
    )
    assert PublishedLedger(desk.ledger.path).newer_than("", 5) == []
    assert opened and all(uri.endswith("?mode=ro") for uri in opened)
