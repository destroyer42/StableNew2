"""Single-flight admission, yielding and outcome mapping for one AI request at a time.

Local AI yields to generation (owner decision D10). Admission refuses while a queue job is RUNNING, a GPU dispatch quarantine is
active, or generation activity cannot be read. An already-running request is terminated within one poll interval (the
watch interval plus the 50 ms ``run_bounded`` poll) when any of that appears, or when host memory cannot be read. Low host
RAM or commit headroom never refuses or stops a request (owner decision 2026-11-28): it is a warning in the outcome's
``details["memory_warnings"]`` and the request runs.
The service only *reads* generation activity through an injected provider: it adds no queue flag, claim path, lifecycle
state, history or job-cancellation authority. A job that claims in the instant between two polls can overlap the request
by at most one interval; that bounded residual is documented in ``docs/Subsystems/AiAssist/AI_ASSIST.md``.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from src.ai_assist.argv import RunLimits, Sampling
from src.ai_assist.attestation import attestation_covers
from src.ai_assist.contracts import (
    AiCancelToken,
    AssistOutcome,
    AssistRequest,
    OutcomeCode,
    RuntimeDetail,
    SuggestionKind,
)
from src.ai_assist.events import EventLog
from src.ai_assist.framing import FRAME_VERSION
from src.ai_assist.host import (
    GenerationActivity,
    GenerationActivityProvider,
    HostMemory,
    MemoryProbe,
    checked_activity,
    checked_memory,
    read_host_memory,
)
from src.ai_assist.image_review import parse_image_review, review_suggestion
from src.ai_assist.mac_preview import MacConsent, MacOffer
from src.ai_assist.manifests import (
    ModelRegistry,
    RuntimeManifest,
    Verification,
    verify_installation,
)
from src.ai_assist.observe import ChildObserver, default_cap_gib
from src.ai_assist.paths import events_path
from src.ai_assist.preview import (
    TRUST_CANDIDATE,
    TRUST_PREVIEW,
    TRUST_QUALIFIED,
    preview_enabled_for,
    trust_tier,
)
from src.ai_assist.remote import RemoteAssist, RemoteState
from src.ai_assist.remote_preview import RemoteApproval, RemoteSettings
from src.ai_assist.runtime import AiRuntime, remote_output_detail
from src.ai_assist.validators import validate_output
from src.utils.thread_registry import get_thread_registry

logger = logging.getLogger(__name__)

_GIB = 1024**3
#: Memory the request needs beyond the model file: KV cache, compute buffers and the OS (GiB). Below it is a warning.
MEMORY_MARGIN_GIB = 4.0
#: Guard while the child runs, mirroring the WAN-321F session limits (GiB). Record-only: crossing it warns, never stops.
GUARD_AVAILABLE_GIB = 0.25
GUARD_COMMIT_HEADROOM_GIB = 1.0
GUARD_CONSECUTIVE = 2


def admission_memory_warnings(memory: HostMemory, needed_gib: float) -> tuple[str, ...]:
    """What is below the old admission requirement (model size + ``MEMORY_MARGIN_GIB``); the request runs anyway."""

    warnings: list[str] = []
    if not memory.available_gib >= needed_gib:
        warnings.append(
            f"Low host RAM: {memory.available_gib:.1f} GiB is available, below the old {needed_gib:.1f} GiB "
            "requirement (model size plus margin). The request runs anyway."
        )
    if not memory.commit_headroom_gib >= needed_gib:
        warnings.append(
            f"Low commit headroom: {memory.commit_headroom_gib:.1f} GiB is left, below the old "
            f"{needed_gib:.1f} GiB requirement (model size plus margin). The request runs anyway."
        )
    return tuple(warnings)


def _failure_detail(
    detail: RuntimeDetail | None, code: OutcomeCode, reason: str = ""
) -> RuntimeDetail | None:
    """Runtime detail only for a request that produced no suggestion; the stdout head only when the output was malformed.

    ``reason`` is the outcome's own reason code; it travels with the detail so the review dialog can show why the output
    was rejected (AI-202c)."""

    if detail is None or code is OutcomeCode.SUGGESTION:
        return None
    if code is OutcomeCode.MALFORMED:
        return replace(detail, reason=reason)
    return replace(detail, stdout_head="", reason=reason)


@dataclass(frozen=True, slots=True)
class ServicePolicy:
    #: Qualification harness only: also accept a registered-but-unqualified model and runtime.
    allow_candidate: bool = False
    #: AI Assist Preview (owner decision D13): admit a candidate only while the operator's enablement record names its
    #: exact model SHA-256 and runtime build id. Production composition sets this; the harness does not need it.
    allow_preview: bool = False
    #: Require the operator's firewall attestation before any request runs (owner decision D8).
    strict_offline: bool = False
    watch_interval_seconds: float = 0.25
    #: Cap on the child tree's private memory (GiB); ``None`` derives it from the model size.
    process_memory_cap_gib: float | None = None
    #: How long the child may go unfound before the request stops (it cannot be bounded unseen).
    observe_grace_seconds: float = 3.0


@dataclass(frozen=True, slots=True)
class Submission:
    """Result of :meth:`AiAssistService.submit`: either an immediate refusal or an accepted, running request."""

    accepted: bool
    outcome: AssistOutcome | None = None
    token: AiCancelToken | None = None


@dataclass(slots=True)
class MemoryGuardRecord:
    """The running request's host-memory guard, record-only (owner decision 2026-11-28: warn and run anyway).

    Available RAM below ``GUARD_AVAILABLE_GIB`` or commit headroom below ``GUARD_COMMIT_HEADROOM_GIB`` for
    ``GUARD_CONSECUTIVE`` polls used to stop the request; now it is logged once and recorded, and the request runs."""

    low_samples: int = 0
    min_available_gib: float | None = None
    min_commit_headroom_gib: float | None = None
    _streak: int = 0
    warning: str = ""

    def observe(self, memory: HostMemory) -> None:
        self.min_available_gib = (
            memory.available_gib
            if self.min_available_gib is None
            else min(self.min_available_gib, memory.available_gib)
        )
        self.min_commit_headroom_gib = (
            memory.commit_headroom_gib
            if self.min_commit_headroom_gib is None
            else min(self.min_commit_headroom_gib, memory.commit_headroom_gib)
        )
        low = (
            memory.available_gib < GUARD_AVAILABLE_GIB
            or memory.commit_headroom_gib < GUARD_COMMIT_HEADROOM_GIB
        )
        self._streak = self._streak + 1 if low else 0
        self.low_samples += int(low)
        if self._streak >= GUARD_CONSECUTIVE and not self.warning:
            self.warning = (
                f"Host memory nearly ran out while the request ran ({memory.available_gib:.2f} GiB available, "
                f"{memory.commit_headroom_gib:.2f} GiB commit headroom; the old stop was below "
                f"{GUARD_AVAILABLE_GIB} GiB / {GUARD_COMMIT_HEADROOM_GIB} GiB). The request kept running."
            )
            logger.warning("AI Assist: %s", self.warning)

    def as_details(self) -> dict[str, Any]:
        return {
            "memory_guard": {
                "policy": "record_only",
                "low_samples": self.low_samples,
                "min_available_gib": self.min_available_gib,
                "min_commit_headroom_gib": self.min_commit_headroom_gib,
            }
        }


class _Watch:
    """Polled by ``run_bounded`` about every 50 ms; decides whether the running child must stop, and why."""

    def __init__(
        self,
        *,
        token: AiCancelToken,
        activity: GenerationActivityProvider,
        memory: MemoryProbe,
        clock: Callable[[], float],
        interval: float,
        observer: ChildObserver | None = None,
    ) -> None:
        self._observer = observer
        self._token = token
        self._activity = activity
        self._memory = memory
        self._clock = clock
        self._interval = interval
        self._last = clock()
        self._unreadable = 0
        self.guard = MemoryGuardRecord()
        self.outcome: tuple[OutcomeCode, str] | None = None

    def __call__(self) -> bool:
        # ``run_bounded`` treats an exception from this callable as "not cancelled" and would leave the child running, so
        # nothing may escape: any failure here is itself a reason to stop.
        try:
            return self._poll()
        except Exception:  # noqa: BLE001 - see above; fail closed
            logger.warning("AI assist watch failed; stopping the request", exc_info=True)
            self.outcome = (OutcomeCode.YIELDED_TO_GENERATION, "watch_error")
            return True

    def _poll(self) -> bool:
        if self.outcome is not None:
            return True
        if self._token.cancelled:
            self.outcome = (OutcomeCode.CANCELLED, "request_cancelled")
            return True
        if self._observer is not None and not self._observer.evidence.child_observed:
            # Until the child is found, look on every 50 ms poll: priority is applied as early as possible and a
            # short request is still observed.
            reason = self._observer.poll()
            if reason is not None:
                self.outcome = (OutcomeCode.RESOURCE_INSUFFICIENT, reason)
                return True
        now = self._clock()
        if now - self._last < self._interval:
            return False
        self._last = now
        activity = self._read_activity()
        if activity is None:
            self.outcome = (OutcomeCode.YIELDED_TO_GENERATION, "activity_unreadable")
            return True
        if activity.running_jobs > 0:
            self.outcome = (OutcomeCode.YIELDED_TO_GENERATION, "generation_running")
            return True
        if activity.gpu_quarantined:
            self.outcome = (OutcomeCode.YIELDED_TO_GENERATION, "gpu_quarantine")
            return True
        memory = self._read_memory()
        # Unreadable memory is not a number: it still stops the request after GUARD_CONSECUTIVE polls.
        self._unreadable = 0 if memory is not None else self._unreadable + 1
        if self._unreadable >= GUARD_CONSECUTIVE:
            self.outcome = (OutcomeCode.RESOURCE_INSUFFICIENT, "memory_unreadable")
            return True
        if memory is not None:
            self.guard.observe(memory)
        if self._observer is not None:
            reason = self._observer.poll()
            if reason is not None:
                self.outcome = (OutcomeCode.RESOURCE_INSUFFICIENT, reason)
                return True
        return False

    def _read_activity(self) -> GenerationActivity | None:
        try:
            return checked_activity(self._activity())
        except Exception:  # noqa: BLE001 - no answer is treated as a conflict, never as "idle"
            logger.warning("Generation activity could not be read; yielding", exc_info=True)
            return None

    def _read_memory(self) -> HostMemory | None:
        try:
            return checked_memory(self._memory())
        except Exception:  # noqa: BLE001 - an unreadable probe counts as a breach
            logger.warning("Host memory probe failed", exc_info=True)
            return None

    def cancelled_outcome(self) -> tuple[OutcomeCode, str]:
        return self.outcome or (OutcomeCode.CANCELLED, "request_cancelled")


def _sampling_for(request: AssistRequest, configured: Sampling) -> Sampling:
    """The two questions that turn a spoken sentence into a form are answered without chance (PHONE-AI-SAY): which
    action it asks for, and which settings before that action's first run. The same sentence then gets the same
    answer. Every other request is sampled as configured."""

    if request.pick_ids or request.kind is SuggestionKind.PHONE_ACTION or request.first_run:
        return replace(configured, temperature=0.0, presence_penalty=0.0)
    return configured


class AiAssistService:
    def __init__(
        self,
        *,
        root: Path,
        runtime_manifest: RuntimeManifest,
        registry: ModelRegistry,
        activity_provider: GenerationActivityProvider,
        memory_probe: MemoryProbe = read_host_memory,
        runtime: AiRuntime | None = None,
        policy: ServicePolicy = ServicePolicy(),  # noqa: B008 - frozen dataclass default
        limits: RunLimits = RunLimits(),  # noqa: B008
        sampling: Sampling = Sampling(),  # noqa: B008
        event_log: EventLog | None = None,
        remote: RemoteAssist | None = None,
        clock: Callable[[], float] = time.monotonic,
        worker_busy: Callable[[], bool] | None = None,
    ) -> None:
        self._root = root
        self._manifest = runtime_manifest
        self._registry = registry
        self._activity = activity_provider
        self._memory = memory_probe
        self._runtime = runtime or AiRuntime(root, clock=clock)
        self._policy = policy
        self._limits = limits
        self._sampling = sampling
        self._events = event_log or EventLog(events_path(root))
        self.remote = remote
        self._clock = clock
        #: Whether a touch-up holds the AI worker's GPU (RG-145: a touch-up always wins). Read before an image review is
        #: sent to the worker; an error from it counts as busy. ``None`` until the touch-up lane reports one.
        self._worker_busy = worker_busy
        self._lock = threading.Lock()
        self._active: tuple[str, AiCancelToken] | None = None
        #: The automatic look in flight (``look``). It is not the owner's request: it never makes the service ``busy``,
        #: and an admitted owner request cancels it and goes ahead without waiting for it to unwind.
        self._look: AiCancelToken | None = None
        self._worker: threading.Thread | None = None
        self._closed = False
        self._swept = False

    # -- public API ---------------------------------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        """Whether a request is admitted or its worker is still alive (the model selector refuses to switch then)."""

        with self._lock:
            return self._active is not None or (
                self._worker is not None and self._worker.is_alive()
            )

    def select_remote_model(self, approval: RemoteApproval) -> None:
        with self._lock:
            if self._closed or self.remote is None:
                raise ValueError("remote service unavailable")
            if self._active is not None or (self._worker is not None and self._worker.is_alive()):
                raise ValueError("request active")
            self.remote.select_model(approval)

    def run(self, request: AssistRequest, token: AiCancelToken | None = None) -> AssistOutcome:
        """Admit and run one request on the calling thread. Never raises for an operational failure."""

        token = token or AiCancelToken()
        admitted = self._admit(request, token)
        if isinstance(admitted, AssistOutcome):
            return self._record(request, admitted, None)
        return self._run_admitted(request, token, admitted)

    def submit(
        self,
        request: AssistRequest,
        on_done: Callable[[AssistOutcome], None],
        *,
        one_off: RemoteApproval | None = None,
        mac: MacOffer | None = None,
        confirmed: bool = False,
    ) -> Submission:
        """Admit synchronously; run on a tracked non-daemon worker. ``on_done`` is called only for an accepted request.

        ``one_off`` sends this request to another approved remote model without changing the selection, and never
        falls back to the local runtime. Only an explicit operator press sets it."""

        token = AiCancelToken()
        admitted = (
            self._admit(request, token)
            if one_off is None and mac is None and not confirmed
            else self._admit(request, token, one_off, mac, confirmed)
        )
        if isinstance(admitted, AssistOutcome):
            return Submission(False, self._record(request, admitted, None))

        def work() -> None:
            outcome = self._run_admitted(request, token, admitted, one_off is not None)
            try:
                on_done(outcome)
            except Exception:  # noqa: BLE001 - a failing listener must not leak into the service
                logger.warning("AI assist completion callback failed")

        try:
            # Publish the worker under the same lock as the shutdown fence. Shutdown cannot observe a reserved
            # request with no worker and return before that worker launches.
            with self._lock:
                if self._closed:
                    self._active = None
                    return Submission(
                        False,
                        AssistOutcome(
                            OutcomeCode.UNAVAILABLE, request.request_id, "service_closed"
                        ),
                    )
                self._worker = get_thread_registry().spawn(
                    target=work, name=f"AiAssist-{request.request_id}", purpose="AI assist request"
                )
        except Exception:  # noqa: BLE001 - e.g. the registry is shutting down: release the single-flight slot
            logger.warning("AI assist worker could not be started", exc_info=True)
            with self._lock:
                self._active = None
            refused = AssistOutcome(
                code=OutcomeCode.UNAVAILABLE,
                request_id=request.request_id,
                reason="worker_unavailable",
            )
            verification = admitted if isinstance(admitted, Verification) else None
            return Submission(False, self._record(request, refused, verification))
        return Submission(True, None, token)

    def look(
        self, request: AssistRequest, approval: RemoteApproval, *, keep_alive: int = 0
    ) -> AssistOutcome:
        """One automatic ``IMAGE_REVIEW`` (SMART-REVIEW-200) on the caller's own background thread. Never raises for an
        operational failure, and always gives way: it is refused while an owner request runs, and cancelled by one."""

        def refuse(code: OutcomeCode, reason: str) -> AssistOutcome:
            return AssistOutcome(code, request.request_id, reason)

        if request.kind is not SuggestionKind.IMAGE_REVIEW:
            return refuse(OutcomeCode.INVALID_REQUEST, "not_an_image_review")
        token = AiCancelToken()
        with self._lock:
            if self._closed or self.remote is None:
                return refuse(OutcomeCode.UNAVAILABLE, "service_closed")
            if (
                self._active is not None
                or self._look is not None
                or (self._worker is not None and self._worker.is_alive())
            ):
                return refuse(OutcomeCode.BUSY, "another_request_active")
            settings = self.remote.settings()
            if not (settings.preferred and approval in settings.approvals):
                return refuse(OutcomeCode.INTEGRITY_FAILED, "remote_approval_required")
            refusal = self._review_refusal(request, True)
            if refusal is not None:
                return refusal
            self._look = token
        try:
            return self._execute_remote(
                request,
                token,
                replace(settings, selection=approval.model),
                one_off=True,
                look_keep_alive=keep_alive,
            )
        finally:
            with self._lock:
                self._look = None

    def cancel_look(self) -> None:
        """Cancel the automatic look, if one is running. An owner request is never touched."""

        with self._lock:
            if self._look is not None:
                self._look.cancel()

    def cancel(self, request_id: str) -> bool:
        """Cancel this AI request only. No job, queue entry or repository row is touched. ``True`` if it was active."""

        with self._lock:
            if self._active is not None and self._active[0] == request_id:
                self._active[1].cancel()
                return True
        return False

    def begin_shutdown(self) -> None:
        """Fence new admission and cancel the owned request without waiting."""

        with self._lock:
            self._closed = True
            if self._active is not None:
                self._active[1].cancel()
            if self._look is not None:
                self._look.cancel()

        if self.remote is not None:
            self.remote.begin_shutdown()

    def shutdown(self, timeout: float = 10.0) -> bool:
        """Cancel any in-flight request and wait for it. ``True`` only when nothing is left running."""

        self.begin_shutdown()
        deadline = time.monotonic() + max(0.0, timeout)
        with self._lock:
            worker = self._worker
        if worker is not None and worker.is_alive():
            if worker is threading.current_thread():
                return False
            worker.join(max(0.0, deadline - time.monotonic()))
        remote_quiet = self.remote is None or self.remote.join(
            max(0.0, deadline - time.monotonic())
        )
        flush = getattr(self._events, "flush_pending", None)
        if callable(flush):
            flush()  # one last, non-waiting try for records kept after a busy log; it never raises on I/O
        with self._lock:
            return (
                remote_quiet
                and self._active is None
                and self._look is None
                and (worker is None or not worker.is_alive())
            )

    def _read_activity(self) -> GenerationActivity | None:
        try:
            return checked_activity(self._activity())
        except Exception:  # noqa: BLE001 - no answer is treated as a conflict, never as "idle"
            logger.warning("Generation activity could not be read; refusing", exc_info=True)
            return None

    def _read_memory(self) -> HostMemory | None:
        try:
            return checked_memory(self._memory())
        except Exception:  # noqa: BLE001 - an unreadable probe counts as a failed reading
            logger.warning("Host memory probe failed", exc_info=True)
            return None

    # -- admission ----------------------------------------------------------------------------------------------------

    def _admit(
        self,
        request: AssistRequest,
        token: AiCancelToken,
        one_off: RemoteApproval | None = None,
        mac: MacOffer | None = None,
        confirmed: bool = False,
    ) -> AssistOutcome | Verification | RemoteSettings | MacConsent:
        with self._lock:
            if self._closed:
                return AssistOutcome(OutcomeCode.UNAVAILABLE, request.request_id, "service_closed")
            if self._active is not None or (self._worker is not None and self._worker.is_alive()):
                return AssistOutcome(OutcomeCode.BUSY, request.request_id, "another_request_active")
            if mac is not None or confirmed or request.request_id.startswith("mac-pilot-"):
                if self.remote is not None and mac is not None and one_off is None:
                    consent = self.remote.mac.admit(mac, request, confirmed, token)
                    if consent is not None:
                        self._reserve(request, token)
                        return consent
                return AssistOutcome(
                    OutcomeCode.INVALID_REQUEST, request.request_id, "mac_consent_required"
                )
            settings = self.remote.settings() if self.remote is not None else RemoteSettings()
            if one_off is not None:
                if not (settings.preferred and one_off in settings.approvals):
                    return AssistOutcome(
                        OutcomeCode.INTEGRITY_FAILED,
                        request.request_id,
                        "remote_approval_required",
                        details={"provider": "remote"},
                    )
                settings = replace(settings, selection=one_off.model)
            if request.kind is SuggestionKind.IMAGE_REVIEW:
                refusal = self._review_refusal(request, settings.preferred)
                if refusal is not None:
                    return refusal
            admitted = settings if settings.preferred else self._admit_local(request)
            if not isinstance(admitted, AssistOutcome):
                if self.remote is not None:
                    self.remote.mac.deselect()
                self._reserve(request, token)
            return admitted

    def _reserve(self, request: AssistRequest, token: AiCancelToken) -> None:
        self._active = (request.request_id, token)
        if self._look is not None:
            self._look.cancel()  # the owner's ask goes first; the look is asked again later

    @staticmethod
    def _still_wanted(request: AssistRequest) -> bool:
        if request.is_current is None:
            return True
        try:
            return request.is_current() is True
        except Exception:  # noqa: BLE001 - an unreadable epoch is not "still current"
            logger.warning("AI Assist currency check failed; dropping the review")
            return False

    def _review_refusal(self, request: AssistRequest, remote: bool) -> AssistOutcome | None:
        """Refusals that apply to an image review before anything is sent. The caller holds the service lock.

        A stale request is dropped. Remote inference is independent of PC generation (D24), so a running job or a GPU
        quarantine does not stop a review, but a touch-up on the worker's own GPU does (RG-145; it always wins)."""

        if not self._still_wanted(request):
            return AssistOutcome(OutcomeCode.CANCELLED, request.request_id, "stale_request")
        if remote and self._worker_busy is not None:
            try:
                busy = self._worker_busy() is not False
            except Exception:  # noqa: BLE001 - an unreadable state is treated as busy, never as idle
                logger.warning("Worker touch-up state could not be read; yielding", exc_info=True)
                busy = True
            if busy:
                return AssistOutcome(
                    OutcomeCode.GENERATION_ACTIVE, request.request_id, "worker_touchup_running"
                )
        return None

    def _admit_local(self, request: AssistRequest) -> AssistOutcome | Verification:
        """Called with the service lock. Every local execution passes the same gates."""

        def refuse(code: OutcomeCode, reason: str) -> AssistOutcome:
            return AssistOutcome(code=code, request_id=request.request_id, reason=reason)

        if request.image_jpeg:
            # The local runtime has no vision path (invariant 10); a picture only ever goes to the remote worker.
            return refuse(OutcomeCode.UNAVAILABLE, "image_needs_remote")
        if not self._swept:
            # Once per service, before the first request: remove scratch directories (which hold prompt text) that a
            # hard kill or a locked file left behind. Age-gated, so another live request is never touched.
            self._swept = True
            self._runtime.sweep_stale_scratch()
        verification = verify_installation(
            self._root,
            self._manifest,
            self._registry,
            allow_candidate=self._policy.allow_candidate or self._policy.allow_preview,
        )
        if not verification.ok:
            assert verification.code is not None
            return refuse(verification.code, verification.reason)
        assert verification.entry is not None and verification.build is not None
        build = verification.build
        tier = trust_tier(verification.entry, verification.build)
        if tier != TRUST_QUALIFIED:
            if self._policy.allow_candidate:
                tier = TRUST_CANDIDATE
            elif self._policy.allow_preview and preview_enabled_for(
                self._root, verification.entry, verification.build
            ):
                tier = TRUST_PREVIEW
            else:
                # Fail closed: a missing, malformed or mismatched enablement record is "not enabled".
                return refuse(OutcomeCode.NOT_INSTALLED, "preview_not_enabled")
        verification = replace(verification, trust_tier=tier)
        if self._policy.strict_offline and not attestation_covers(
            self._root, build.build_id, build.executable
        ):
            # No record, a legacy record without coverage, or one that does not name this build and executable.
            return refuse(OutcomeCode.EGRESS_NOT_ATTESTED, "operator_attestation_missing")
        activity = self._read_activity()
        if activity is None:
            return refuse(OutcomeCode.GENERATION_ACTIVE, "activity_unreadable")
        if activity.running_jobs > 0:
            return refuse(OutcomeCode.GENERATION_ACTIVE, "generation_running")
        if activity.gpu_quarantined:
            return refuse(OutcomeCode.GENERATION_ACTIVE, "gpu_quarantine")
        assert verification.entry is not None
        needed = verification.entry.bytes / _GIB + MEMORY_MARGIN_GIB
        memory = self._read_memory()
        if memory is None:
            return refuse(OutcomeCode.RESOURCE_INSUFFICIENT, "memory_unreadable")
        # Warn, don't block (owner, 2026-11-28): low RAM or commit headroom is recorded and the request runs.
        warnings = admission_memory_warnings(memory, needed)
        for text in warnings:
            logger.warning("AI Assist: %s", text)
        if warnings:
            verification = replace(
                verification,
                details={**verification.details, "memory_warnings": list(warnings)},
            )
        return verification

    # -- execution ----------------------------------------------------------------------------------------------------

    def _run_admitted(
        self,
        request: AssistRequest,
        token: AiCancelToken,
        admitted: Verification | RemoteSettings | MacConsent,
        one_off: bool = False,
    ) -> AssistOutcome:
        try:
            if isinstance(admitted, Verification):
                return self._execute(request, token, admitted)
            return self._execute_remote(request, token, admitted, one_off)
        finally:
            if isinstance(admitted, RemoteSettings) and self.remote is not None:
                self.remote.set_active(None)
            with self._lock:
                self._active = None

    def _execute_mac(self, consent: MacConsent) -> AssistOutcome:
        """One attempt only. No local fallback, refusal resend, repair or raw output detail."""
        assert self.remote is not None
        request = consent.offer.request
        profile = consent.offer.profile
        details = {
            "provider": "remote",
            "worker": profile.worker,
            "trust_tier": TRUST_PREVIEW,
            "model_sha256": profile.digest,
            "model_name": profile.model,
            "runtime_build_id": f"mac-ollama-{profile.build_sha256}",
            "fallback": False,
            "attempts": 1,
        }
        result = self.remote.run(consent, request, consent.token, self._limits, self._sampling)
        code, reason, suggestion = result.code, result.reason, None
        if code is None:
            validated = validate_output(result.stdout, request)
            code, reason, suggestion = validated.code, validated.reason, validated.suggestion
        outcome = AssistOutcome(
            code,
            request.request_id,
            reason,
            suggestion=suggestion,
            elapsed_ms=result.elapsed_ms,
            details=details,
            mac_consent=consent,
        )
        outcome = self.remote.validate_delivery(outcome, final=False)
        return self._record(request, outcome, None, len(result.stdout) or None)

    def _execute_remote(
        self,
        request: AssistRequest,
        token: AiCancelToken,
        settings: RemoteSettings | MacConsent,
        one_off: bool = False,
        look_keep_alive: int | None = None,
    ) -> AssistOutcome:
        details: dict[str, Any] = {"provider": "remote"}
        try:
            if isinstance(settings, MacConsent):
                return self._execute_mac(settings)
            assert self.remote is not None
            look: dict[str, Any] = (
                {}
                if look_keep_alive is None
                else {"background": True, "keep_alive": look_keep_alive}
            )
            identity = settings.approval
            if identity is None:
                outcome = AssistOutcome(
                    OutcomeCode.INTEGRITY_FAILED,
                    request.request_id,
                    "remote_approval_required",
                    details={"provider": "remote"},
                )
                return self._record(request, outcome, None)
            details = {
                "provider": "remote",
                "trust_tier": TRUST_PREVIEW,
                "model_sha256": identity.digest,
                "model_name": identity.model,
                "runtime_build_id": f"ollama-{identity.version}",
                "fallback": False,
            }
            if one_off:
                details["one_off"] = True
            review = request.kind is SuggestionKind.IMAGE_REVIEW
            attempts, elapsed_ms, first_reason = 0, 0, ""
            while True:
                attempts += 1
                result = self.remote.run(
                    identity,
                    request,
                    token,
                    self._limits,
                    _sampling_for(request, self._sampling),
                    revision=settings.revision,
                    retry_reason=first_reason,
                    one_off=one_off,
                    **look,
                )
                # Local fallback is for a connection that failed before anything was generated (D25).
                # A picture never goes to the local runtime, so a review has nothing to fall back to.
                if (
                    result.reason == "remote_disconnected"
                    and attempts == 1
                    and not one_off
                    and not review
                ):
                    return self._fallback_local(request, token, settings)
                elapsed_ms += result.elapsed_ms
                if result.runtime_version:
                    details["runtime_build_id"] = f"ollama-{result.runtime_version}"
                code, reason = result.code, result.reason
                suggestion = None
                if code is None and review:
                    # Closed response/2 enums only; anything else is "no suggestion" (SMART-REVIEW-200).
                    parsed = parse_image_review(result.stdout)
                    code, reason = parsed.code, parsed.reason
                    if parsed.answer is not None:
                        suggestion = review_suggestion(request.request_id, parsed.answer)
                elif code is None:
                    validated = validate_output(result.stdout, request)
                    code, reason = validated.code, validated.reason
                    suggestion = validated.suggestion
                # One retry, only for a received answer that failed validation (ASSIST-FIX). A refusal is surfaced,
                # never retried (D5); a transport failure is never replayed (D25). A review is never retried: its
                # answer is a closed enum set with no instruction frame to tighten.
                if code is OutcomeCode.MALFORMED and result.stdout and attempts == 1 and not review:
                    if not token.cancelled:
                        first_reason = reason
                        continue
                break
            details["attempts"] = attempts
            if first_reason:
                details["first_reason"] = first_reason
            # Read before taking the lock: the caller's currency check is outside code and must never run under it.
            stale = review and not self._still_wanted(request)
            with self._lock:
                if token.cancelled:
                    code, reason, suggestion = OutcomeCode.CANCELLED, "request_cancelled", None
                elif not self.remote.permits(identity, one_off, settings.revision):
                    code, reason, suggestion = (
                        OutcomeCode.INTEGRITY_FAILED,
                        "remote_identity_mismatch",
                        None,
                    )
                elif stale:
                    # The ticket or epoch moved on while the worker answered: the answer is dropped, never delivered.
                    code, reason, suggestion = OutcomeCode.CANCELLED, "stale_result", None
            # The remote path had no runtime detail, so "Show runtime detail" was always empty for it. A refusal or
            # malformed answer now keeps its bounded raw output in memory only (never recorded; see RuntimeDetail).
            detail = (
                remote_output_detail(result.stdout, reason)
                if result.stdout and code in (OutcomeCode.REFUSED_BY_MODEL, OutcomeCode.MALFORMED)
                else None
            )
            outcome = AssistOutcome(
                code,
                request.request_id,
                reason,
                suggestion=suggestion,
                elapsed_ms=elapsed_ms,
                details=details,
                runtime_detail=detail,
                remote_revision=settings.revision,
            )
            return self._record(
                request, outcome, None, len(result.stdout) if result.stdout else None
            )
        except Exception:  # noqa: BLE001 - transport or validation exceptions could contain request text
            logger.warning("Remote AI Assist request failed unexpectedly")
            outcome = AssistOutcome(
                OutcomeCode.UNAVAILABLE,
                request.request_id,
                "remote_unexpected_error",
                details=details,
            )
            return self._record(request, outcome, None)

    def _fallback_local(
        self, request: AssistRequest, token: AiCancelToken, settings: RemoteSettings
    ) -> AssistOutcome:
        assert self.remote is not None
        with self._lock:
            if self._closed or token.cancelled:
                return self._record(
                    request,
                    AssistOutcome(
                        OutcomeCode.CANCELLED,
                        request.request_id,
                        "request_cancelled",
                    ),
                    None,
                )
            if self.remote.settings() != settings:
                return self._record(
                    request,
                    AssistOutcome(
                        OutcomeCode.INTEGRITY_FAILED,
                        request.request_id,
                        "remote_identity_mismatch",
                        details={"provider": "remote"},
                    ),
                    None,
                )
            admitted = self._admit_local(request)
        fallback = {"provider": "local", "fallback": True, "fallback_reason": "remote_disconnected"}
        if isinstance(admitted, AssistOutcome):
            return self._record(request, replace(admitted, details=fallback), None)
        self.remote.set_active(RemoteState.LOCAL_FALLBACK, settings.revision)
        return self._execute(request, token, admitted, fallback=fallback)

    def _execute(
        self,
        request: AssistRequest,
        token: AiCancelToken,
        verification: Verification,
        *,
        fallback: dict[str, Any] | None = None,
    ) -> AssistOutcome:
        started = self._clock()
        assert verification.entry is not None and verification.build is not None
        observer = ChildObserver(
            cap_gib=self._policy.process_memory_cap_gib
            or default_cap_gib(verification.entry.bytes),
            clock=self._clock,
            grace_seconds=self._policy.observe_grace_seconds,
        )
        watch = _Watch(
            token=token,
            activity=self._activity,
            memory=self._memory,
            clock=self._clock,
            interval=self._policy.watch_interval_seconds,
            observer=observer,
        )
        output_chars: int | None = None
        try:
            result = self._runtime.run_once(
                verification,
                request,
                self._limits,
                _sampling_for(request, self._sampling),
                watch,
                watch.cancelled_outcome,
                observe=observer.bind,
            )
            warnings = [
                *verification.details.get("memory_warnings", ()),
                *([watch.guard.warning] if watch.guard.warning else []),
            ]
            details: dict[str, Any] = {
                **observer.evidence.as_details(),
                **watch.guard.as_details(),
                **({"memory_warnings": warnings} if warnings else {}),
                "trust_tier": verification.trust_tier,
                "provider": "local",
                "model_sha256": verification.entry.sha256,
                "runtime_build_id": verification.build.build_id,
                "fallback": False,
                **(fallback or {}),
            }
            if type(result.exit_code) is int:
                details["exit_code"] = result.exit_code
            if result.code is not None:
                outcome = AssistOutcome(
                    code=result.code,
                    request_id=request.request_id,
                    reason=result.reason,
                    elapsed_ms=result.elapsed_ms,
                    details=details,
                    runtime_detail=(
                        replace(result.detail, reason=result.reason)
                        if result.detail is not None
                        else None
                    ),
                )
            else:
                output_chars = len(result.stdout)
                validated = validate_output(result.stdout, request)
                outcome = AssistOutcome(
                    code=validated.code,
                    request_id=request.request_id,
                    reason=validated.reason,
                    suggestion=validated.suggestion,
                    elapsed_ms=result.elapsed_ms,
                    details=details,
                    runtime_detail=_failure_detail(result.detail, validated.code, validated.reason),
                )
        except Exception:  # noqa: BLE001 - the request must always end in a typed outcome
            logger.exception("AI assist request failed unexpectedly")
            outcome = AssistOutcome(
                code=OutcomeCode.UNAVAILABLE,
                request_id=request.request_id,
                reason="unexpected_error",
                elapsed_ms=int((self._clock() - started) * 1000),
                details={
                    **(fallback or {}),
                    **(
                        {"memory_warnings": list(verification.details["memory_warnings"])}
                        if verification.details.get("memory_warnings")
                        else {}
                    ),
                },
            )
        return self._record(request, outcome, verification, output_chars)

    def record_user_action(self, request_id: str, kind: str, user_action: str) -> bool:
        """Append the content-free follow-up for one suggestion (AUDIT-09). Never raises; ``False`` if not written."""

        try:
            return self._events.append(
                {
                    "request_id": request_id,
                    "kind": SuggestionKind(kind).value,
                    "user_action": user_action,
                    "frame_version": FRAME_VERSION,
                }
            )
        except ValueError:
            logger.warning("AI assist follow-up record was refused")
            return False

    def record_phone_apply(self, suggestion_id: str) -> bool:
        """The phone queued values from a suggestion. Its id is phone input: nothing is written unless this PC's log
        holds a delivered suggestion for it."""

        request_id = f"phone-{suggestion_id}"
        for record in reversed(self._events.tail(sys.maxsize)):
            if record.get("request_id") == request_id and record.get("outcome") == "suggestion":
                return self.record_user_action(request_id, str(record.get("kind")), "applied")
        return False

    def _record(
        self,
        request: AssistRequest,
        outcome: AssistOutcome,
        verification: Verification | None,
        output_chars: int | None = None,
    ) -> AssistOutcome:
        record: dict[str, object] = {
            "request_id": request.request_id,
            "kind": request.kind.value,
            "frame_version": FRAME_VERSION,
            "outcome": outcome.code.value,
            "reason": outcome.reason,
            "elapsed_ms": outcome.elapsed_ms,
            "input_chars": request.input_chars(),
            "output_chars": output_chars,
            "request_digest": request.digest(),
            "strict_offline": self._policy.strict_offline
            and outcome.details.get("provider") != "remote",
        }
        if (
            verification is not None
            and verification.entry is not None
            and verification.build is not None
        ):
            record["model_sha256_prefix"] = verification.entry.sha256[:12]
            record["runtime_build_id"] = verification.build.build_id
            if verification.trust_tier in (TRUST_QUALIFIED, TRUST_PREVIEW):
                record["trust_tier"] = verification.trust_tier
        if outcome.details.get("provider") == "remote" and "model_sha256" in outcome.details:
            record["model_sha256_prefix"] = outcome.details["model_sha256"][:12]
            record["runtime_build_id"] = outcome.details["runtime_build_id"]
            record["trust_tier"] = TRUST_PREVIEW
        for key, field in (
            ("provider", "provider"),
            ("fallback", "fallback"),
            ("fallback_reason", "fallback_reason"),
            ("peak_tree_private_gib", "peak_private_gib"),
            ("priority_verified", "priority_verified"),
            ("child_observed", "child_observed"),
            ("exit_code", "exit_code"),
            ("attempts", "attempts"),
            ("first_reason", "first_reason"),
        ):
            if key in outcome.details:
                record[field] = outcome.details[key]
        if not self._events.append(record):
            # Not silent: the append already logged a warning; the outcome says so too, without failing the request.
            outcome.details["event_log_failed"] = True
        return outcome


__all__ = [
    "GUARD_AVAILABLE_GIB",
    "GUARD_COMMIT_HEADROOM_GIB",
    "MEMORY_MARGIN_GIB",
    "AiAssistService",
    "MemoryGuardRecord",
    "ServicePolicy",
    "Submission",
    "admission_memory_warnings",
]
