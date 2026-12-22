"""MAC-AI2. A simulated authenticated channel, no sockets, processes or real evidence."""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, replace
from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.ai_assist.contracts import AiCancelToken, AssistRequest, OutcomeCode, SuggestionKind
from src.ai_assist.mac_preview import ChannelBinding, DispatchProof, MacProfile
from src.ai_assist.paths import events_path
from src.ai_assist.remote import RemoteAssist, RemoteState
from src.ai_assist.remote_preview import (
    SETTINGS_NAME,
    disable_remote_preview,
    enable_remote_preview,
    read_remote_settings,
    write_remote_approval,
)
from src.ai_assist.remote_transport import PORT, TransportFailure
from src.controller.app_controller_services.ai_assist_integration import AiAssistIntegration

from .test_phone_action import request as phone_request
from .test_remote_preview import APPROVAL, REWRITE, Worker, assist_request

# Deliberately identical Ollama version, model, digest and answer model reference on both workers.
PROFILE = MacProfile(
    "1" * 64, "mac-forward", PORT + 1, "2" * 64, "3" * 64, APPROVAL.digest, 4096, 7
)
ANSWER = "A tiny blue paper boat on a still pond, soft sunrise light."
JPEG = b"\xff\xd8" + b"0" * 16


class Forward:
    def __init__(self):
        self.opens = []
        self.posts = []
        self.gets = []
        self.initial = {}
        self.dispatch = {}
        self.proof = {}
        self.response = {}
        self.version = PROFILE.version
        self.models = [{"name": PROFILE.model, "digest": PROFILE.digest}]
        self.model = PROFILE.model_reference
        self.output = json.dumps(REWRITE | {"positive": ANSWER})
        self.before = lambda: None
        self.after = lambda: None
        self.error = None

    @contextmanager
    def connect(self, profile, selection, token, timeout):
        assert profile == PROFILE and timeout > 0
        self.opens.append(profile)
        if self.error:
            raise self.error
        self.bound = ChannelBinding(profile, selection, "lease-1", time.monotonic(), True, True)
        yield self

    def binding(self):
        return replace(self.bound, **self.initial)

    def metadata(self, path, timeout, limit):
        assert timeout > 0 and 0 < limit <= 128 * 1024
        self.gets.append(path)
        assert path in ("/api/version", "/api/tags")
        data = {"version": self.version} if path == "/api/version" else {"models": self.models}
        return 200, json.dumps(data).encode()

    def generate(self, release, timeout, limit):
        assert timeout > 0 and 0 < limit <= 256 * 1024
        self.before()
        now = time.monotonic()
        proof = DispatchProof(
            replace(self.bound, **self.dispatch), now, True, True, now, True, True, True, 4096
        )
        self.release = release
        self.last_proof = replace(proof, **self.proof)
        self.posts.append(json.loads(release(self.last_proof)))
        self.after()
        data = {"model": self.model, "response": self.output, "done": True}
        return (
            replace(self.bound, verified_at=time.monotonic(), **self.response),
            200,
            json.dumps(data).encode(),
        )


@pytest.fixture
def rig(installation, monkeypatch):
    root = installation.root
    (root / SETTINGS_NAME).write_text(
        json.dumps({"schema": 1, "preferred": True, "approval": asdict(APPROVAL)})
    )
    ct, mac = Worker(), Forward()
    remote = RemoteAssist(root, transport=ct, mac_connector=mac.connect)
    # Drive health synchronously. Every CT call is countable.
    monkeypatch.setattr(remote, "start_monitor", lambda: None)
    queued = Queue()
    owner = AiAssistIntegration(
        lambda: None,
        queued.put,
        root=root,
        remote=remote,
        runtime_manifest=installation.manifest,
        registry=installation.registry,
    )
    local = Mock(side_effect=AssertionError("no local admission for pilot"))
    monkeypatch.setattr(owner.service, "_admit_local", local)
    outcomes = []
    remote.mac.approve(PROFILE)
    yield SimpleNamespace(
        root=root,
        owner=owner,
        mac=mac,
        ct=ct,
        remote=remote,
        local=local,
        queued=queued,
        outcomes=outcomes,
    )
    assert owner.shutdown()
    local.assert_not_called()


def start(rig, offer=None):
    offer = offer or rig.owner.mac_offer()
    submission = rig.owner.submit_mac(offer, rig.outcomes.append, confirmed=True)
    assert submission.accepted
    return offer


def deliver(rig):
    invoke = rig.queued.get(timeout=5)
    rig.owner.service._worker.join(5)
    invoke()
    return rig.outcomes.pop()


def attempt(rig):
    start(rig)
    return deliver(rig)


def assert_ct_works(rig):
    assert rig.ct.calls == []
    assert rig.owner.submit(assist_request(), rig.outcomes.append).accepted
    assert deliver(rig).ok
    assert [name for name, body in rig.ct.calls if body] == ["/api/generate"]


def test_legacy_off_by_default_consent_exact_payload_and_no_retention(rig, caplog):
    path = rig.root / SETTINGS_NAME
    original = path.read_bytes()
    assert RemoteAssist(rig.root, transport=rig.ct).mac.offer() is None
    assert read_remote_settings(rig.root).approval == APPROVAL
    offer = rig.owner.mac_offer()
    assert (offer.profile.model, offer.profile.digest, offer.profile.version) == (
        APPROVAL.model,
        APPROVAL.digest,
        APPROVAL.version,
    )
    for text in (
        "Mac",
        str(PROFILE.listener_port),
        PROFILE.model,
        PROFILE.digest,
        PROFILE.peer_sha256,
        PROFILE.build_sha256,
        offer.request.positive_text,
    ):
        assert text in offer.disclosure
    assert not rig.owner.submit_mac(offer, Mock(), confirmed=False).accepted
    assert not rig.owner.submit_mac(offer, Mock(), confirmed=True).accepted
    assert not rig.owner.submit(offer.request, Mock()).accepted
    assert not rig.mac.opens
    offer = start(rig)
    outcome = deliver(rig)
    assert outcome.ok and outcome.suggestion.positive_text == ANSWER
    assert outcome.details["worker"] == "mac" and not outcome.details["fallback"]
    assert outcome.mac_consent is None
    assert not rig.owner.submit_mac(offer, Mock(), confirmed=True).accepted
    assert rig.mac.opens == [PROFILE] and rig.mac.gets == ["/api/version", "/api/tags"]
    (body,) = rig.mac.posts
    assert set(body) == {"model", "prompt", "format", "stream", "think", "options"}
    assert body["model"] == APPROVAL.model_reference and body["stream"] is False
    assert offer.request.positive_text in body["prompt"]
    assert "images" not in body and "attachments" not in body
    assert "private authored" not in str(body)
    assert path.read_bytes() == original
    log = events_path(rig.root).read_text() + caplog.text
    assert "mac-ollama-" in log
    for secret in (ANSWER, offer.request.positive_text, PROFILE.peer_sha256, PROFILE.tunnel_id):
        assert secret not in log
    with pytest.raises(TransportFailure):
        rig.mac.release(rig.mac.last_proof)
    assert_ct_works(rig)


def test_no_connector_no_approval_and_local_only_hold(rig, monkeypatch):
    rig.remote.mac.approve(None)
    assert rig.owner.mac_offer() is None
    rig.remote.mac.approve(PROFILE)
    monkeypatch.setattr(rig.remote.mac, "_connect", None)
    assert attempt(rig).reason == "remote_mac_held"
    stale = rig.owner.mac_offer()
    disable_remote_preview(rig.root)
    assert not rig.owner.submit_mac(stale, Mock(), confirmed=True).accepted
    assert rig.owner.mac_offer() is None
    assert not rig.mac.opens and not rig.ct.calls


@pytest.mark.parametrize(
    "change",
    [
        lambda r: replace(r, positive_text="operator text"),
        lambda r: replace(r, negative_text="C:/private/file.png"),
        lambda r: replace(r, target_policy_id="attachment.jpg"),
        lambda r: replace(r, request_id="phone-copy"),
        lambda r: phone_request(),
        lambda r: AssistRequest(
            r.request_id, SuggestionKind.IMAGE_REVIEW, image_jpeg=JPEG, is_current=lambda: True
        ),
        lambda r: AssistRequest(
            r.request_id, SuggestionKind.MOTION_PHRASE, image_jpeg=JPEG, positive_text="motion"
        ),
        lambda r: replace(r),
    ],
)
def test_only_minted_desktop_fixture_may_use_consent(rig, change):
    offer = rig.owner.mac_offer()
    result = rig.owner.service.submit(change(offer.request), Mock(), mac=offer, confirmed=True)
    assert not result.accepted and result.outcome.code is OutcomeCode.INVALID_REQUEST
    assert not rig.mac.opens and not rig.ct.calls


@pytest.mark.parametrize(
    "change",
    [
        {"host": "localhost"},
        {"listener_port": PORT},
        {"listener_port": 65536},
        {"worker": "ct110"},
        {"peer_sha256": ""},
        {"launch_sha256": "unknown"},
        {"platform": "linux"},
        {"version": "latest"},
        {"model": "other:cloud"},
        {"minimum_free_bytes": 0},
        {"revision": False},
    ],
)
def test_profile_has_no_unpinned_or_shared_endpoint(change):
    with pytest.raises(ValueError):
        replace(PROFILE, **change)


@pytest.mark.parametrize(
    ("stage", "change"),
    [
        ("initial", {"strict_host_check": False}),
        ("initial", {"loopback_only": False}),
        ("initial", {"verified_at": 0}),
        ("initial", {"channel_id": ""}),
        ("initial", {"profile": replace(PROFILE, peer_sha256="b" * 64)}),
        ("dispatch", {"profile": replace(PROFILE, listener_port=PORT + 2)}),
        ("dispatch", {"profile": replace(PROFILE, build_sha256="c" * 64)}),
        ("dispatch", {"profile": replace(PROFILE, launch_sha256="d" * 64)}),
        ("dispatch", {"profile": replace(PROFILE, tunnel_id="replacement")}),
        ("dispatch", {"profile": replace(PROFILE, digest="e" * 64)}),
        ("dispatch", {"profile": replace(PROFILE, revision=8)}),
        ("dispatch", {"selection": 99}),
        ("dispatch", {"channel_id": "replacement"}),
        ("dispatch", {"verified_at": 0}),
        ("dispatch", {"strict_host_check": False}),
        ("proof", {"egress_denied": None}),
        ("proof", {"egress_denied": False}),
        ("proof", {"egress_checked_at": 0}),
        ("proof", {"egress_checked_at": float("nan")}),
        ("proof", {"ephemeral": False}),
        ("proof", {"render_idle": False}),
        ("proof", {"render_idle": None}),
        ("proof", {"inference_idle": False}),
        ("proof", {"inference_idle": None}),
        ("proof", {"reserved": False}),
        ("proof", {"idle_checked_at": 0}),
        ("proof", {"idle_checked_at": float("inf")}),
        ("proof", {"usable_bytes": 4095}),
        ("proof", {"usable_bytes": None}),
    ],
)
def test_unproven_channel_egress_or_occupancy_withholds_even_the_body(rig, stage, change):
    setattr(rig.mac, stage, change)
    assert not attempt(rig).ok
    assert not rig.mac.posts and not rig.ct.calls
    if stage == "initial":
        assert not rig.mac.gets
    else:
        assert rig.mac.gets == ["/api/version", "/api/tags"]


@pytest.mark.parametrize(
    "case",
    ["wrong_version", "other_patch", "absent", "duplicate", "bad_digest", "offline", "revoke"],
)
def test_no_pull_no_cloud_no_post_on_failed_preflight(rig, case):
    if case == "wrong_version":
        rig.mac.version = "other"
    elif case == "other_patch":  # the Mac stays pinned to one exact build
        rig.mac.version = PROFILE.version + "0"
    elif case == "absent":
        rig.mac.models.clear()
    elif case == "duplicate":
        rig.mac.models *= 2
    elif case == "bad_digest":
        rig.mac.models[0]["digest"] = "f" * 64
    elif case == "offline":
        rig.mac.error = TransportFailure("disconnected")
    else:
        rig.mac.before = lambda: rig.remote.mac.approve(None)
    assert not attempt(rig).ok
    assert set(rig.mac.gets) <= {"/api/version", "/api/tags"}
    assert not rig.mac.posts
    assert_ct_works(rig)


def change_selection(rig, action, request_id):
    if action == "switch":
        rig.remote.mac.deselect()
    elif action == "revoke":
        rig.remote.mac.approve(None)
    elif action == "revision":
        rig.remote.mac.approve(replace(PROFILE, revision=8))
    elif action == "same_pins":
        rig.remote.mac.approve(PROFILE)
    elif action == "disable_enable":
        disable_remote_preview(rig.root)
        enable_remote_preview(rig.root)
    else:
        assert rig.owner.cancel(request_id)


@pytest.mark.parametrize("stage", ["response", "queued"])
@pytest.mark.parametrize(
    "action", ["switch", "revoke", "revision", "same_pins", "disable_enable", "cancel"]
)
def test_stale_identical_pins_never_deliver(rig, stage, action):
    arrived, resume = threading.Event(), threading.Event()

    def pause():
        arrived.set()
        assert resume.wait(5)

    if stage == "response":
        rig.mac.after = pause
    offer = start(rig)
    try:
        if stage == "response":
            assert arrived.wait(5)
            assert rig.remote.mac.running is offer and rig.remote.state() is RemoteState.RECOVERING
            assert not rig.owner.service.submit(assist_request(), Mock()).accepted
        else:
            invoke = rig.queued.get(timeout=5)
            rig.owner.service._worker.join(5)
            assert rig.remote.mac.running is None
        change_selection(rig, action, offer.request.request_id)
    finally:
        resume.set()
    if stage == "queued":
        invoke()
        outcome = rig.outcomes.pop()
    else:
        outcome = deliver(rig)
    assert outcome.code is (
        OutcomeCode.CANCELLED if action == "cancel" else OutcomeCode.INTEGRITY_FAILED
    )
    assert outcome.suggestion is None and outcome.runtime_detail is None
    assert len(rig.mac.posts) == 1
    assert_ct_works(rig)


@pytest.mark.parametrize(
    "case",
    ["response_lost", "cancel", "model", "channel", "build", "malformed", "refusal", "exception"],
)
def test_ambiguous_or_invalid_reply_no_replay_and_new_idle_required(rig, case, caplog):
    def finish():
        if case == "response_lost":
            raise TransportFailure("response_lost")
        if case == "cancel":
            rig.owner.cancel(rig.remote.mac.running.request.request_id)
        if case == "exception":
            raise TransportFailure("private error content")

    rig.mac.after = finish
    if case == "model":
        rig.mac.model = "other"
    if case == "channel":
        rig.mac.response = {"channel_id": "replacement"}
    if case == "build":
        rig.mac.response = {"profile": replace(PROFILE, build_sha256="d" * 64)}
    if case == "malformed":
        rig.mac.output = "broken"
    if case == "refusal":
        rig.mac.output = json.dumps(
            {"schema": REWRITE["schema"], "status": "refused", "refusal_reason": "Declined"}
        )
    outcome = attempt(rig)
    assert not outcome.ok and outcome.runtime_detail is None
    assert rig.owner.refusal_retry_model(outcome) is None
    assert len(rig.mac.posts) == 1 and not rig.ct.calls
    assert "private error content" not in events_path(rig.root).read_text() + caplog.text
    if case in ("cancel", "response_lost"):
        rig.mac.after = lambda: None
        rig.mac.proof = {"idle_checked_at": rig.mac.last_proof.idle_checked_at}
        assert attempt(rig).reason == "remote_mac_held" and len(rig.mac.posts) == 1
        rig.mac.proof = {}
        assert attempt(rig).ok and len(rig.mac.posts) == 2
    assert_ct_works(rig)


def test_late_health_and_ct_queued_delivery_cannot_cross_a_revision(rig):
    rig.remote._probe(APPROVAL, AiCancelToken())
    old = rig.remote.settings()
    old_number = rig.remote._probe_number
    assert rig.owner.submit(assist_request(), rig.outcomes.append).accepted
    invoke = rig.queued.get(timeout=5)
    rig.owner.service._worker.join(5)
    write_remote_approval(rig.root, APPROVAL)
    assert rig.remote.state() is RemoteState.RECOVERING
    rig.remote._probe(APPROVAL, AiCancelToken())
    rig.remote._publish_health(old_number, APPROVAL, old.revision, RemoteState.UNAVAILABLE)
    assert rig.remote.state() is RemoteState.READY
    invoke()
    assert rig.outcomes.pop().code is OutcomeCode.INTEGRITY_FAILED
    assert attempt(rig).ok
    assert rig.remote.state() is RemoteState.READY and len(rig.mac.posts) == 1


def test_desktop_pilot_prompts_each_time_and_review_is_ephemeral(rig, monkeypatch):
    from src.gui import ai_preview_dialog as gui

    dialog = SimpleNamespace(
        _owner=rig.owner,
        _pilot_id=None,
        _pilot_button=Mock(),
        result_var=Mock(),
        winfo_exists=lambda: True,
    )
    dialog._pilot_done = lambda outcome: gui.AiPreviewDialog._pilot_done(dialog, outcome)
    ask, review = Mock(side_effect=[False, True]), Mock()
    monkeypatch.setattr(gui.messagebox, "askyesno", ask)
    monkeypatch.setattr(gui.messagebox, "showinfo", review)
    gui.AiPreviewDialog._pilot(dialog)
    assert not rig.mac.opens and not dialog._pilot_id
    gui.AiPreviewDialog._pilot(dialog)
    assert dialog._pilot_id and ask.call_count == 2 and ask.call_args.kwargs["default"] == "no"
    assert PROFILE.digest in ask.call_args.args[1]
    rig.queued.get(timeout=5)()
    assert dialog._pilot_id is None and review.call_args.args[1] == ANSWER
    assert len(rig.mac.posts) == 1 and not rig.ct.calls


def test_stale_offer_cannot_be_redirected_or_replayed(rig):
    first, second = rig.owner.mac_offer(), rig.owner.mac_offer()
    assert not rig.owner.submit_mac(first, Mock(), confirmed=True).accepted
    assert not rig.owner.submit_mac(
        replace(second, profile=replace(PROFILE, revision=9)), Mock(), confirmed=True
    ).accepted
    assert not rig.mac.opens
    start(rig, second)
    assert deliver(rig).ok and len(rig.mac.posts) == 1
    assert not rig.owner.submit_mac(second, Mock(), confirmed=True).accepted


def test_late_mac_metadata_cannot_publish_or_use_a_new_selection(rig, monkeypatch):
    rig.remote._probe(APPROVAL, AiCancelToken())
    original = rig.mac.metadata

    def switch(path, *args):
        answer = original(path, *args)
        if path == "/api/tags":
            rig.remote.mac.approve(PROFILE)
        return answer

    monkeypatch.setattr(rig.mac, "metadata", switch)
    assert attempt(rig).code is OutcomeCode.INTEGRITY_FAILED
    assert rig.remote.state() is RemoteState.READY and not rig.mac.posts
    assert all(body is None for _, body in rig.ct.calls)


def test_duplicate_release_and_unsolicited_response_fail_closed(rig, monkeypatch):
    original = rig.mac.generate

    def duplicate(release, timeout, limit):
        answer = original(release, timeout, limit)
        release(rig.mac.last_proof)
        return answer

    monkeypatch.setattr(rig.mac, "generate", duplicate)
    assert attempt(rig).code is OutcomeCode.INTEGRITY_FAILED
    assert len(rig.mac.posts) == 1
    monkeypatch.setattr(rig.mac, "generate", lambda *_: (rig.mac.bound, 200, b"{}"))
    assert not attempt(rig).ok and len(rig.mac.posts) == 1 and not rig.ct.calls
