"""The review gateway sync worker (RG-120): one background thread, outbound only, no Tk.

Each cycle it sends what this PC owes the gateway (pairing offers, device revocations, acknowledgements not yet
delivered), pulls pending outbox records page by page, applies each through ``RecordApplier`` and acknowledges it,
stores Immich receipts once the gateway offers them (RG-130), publishes the PC's checkout and queue status for admin
phones (LAUNCH-UPDATE-2, once a ``RemoteUpdate`` is attached), and publishes a few new Output Library items. While a
job is running it publishes at most one item every ``BUSY_PUBLISH_SECONDS`` and never transcodes, so it does not
compete with generation. Registered rating sets (RG-170, ``review_gateway_ratings.py``) are sent and submitted
ratings applied once a ``RatingTaskSync`` is attached. PHONE-CONTROL catalog sections go to a gateway that takes
them; REVIEW-LANES's ``review_lists`` and ``lanes`` only to one that also lists ``review_lanes``.

PHONE-LATENCY: once started, phone records are read and applied by a second worker of their own, the outbox reader,
so a slow publish, a catalog section or a rating upload never delays a phone's request. It asks an ``outbox_wait``
gateway to hold its read until a record arrives, and polls an older gateway as before. Only one worker applies records
at a time (``_apply_lock``): in order, once, with the same ledger and acknowledgements. Without the reader (the hermetic
tests call ``run_cycle`` alone) the full cycle reads the outbox itself, as before.

The workers are registered with ``src/utils/thread_registry.py`` and stop on application shutdown. The desktop dialog
calls the public methods from the Tk thread; they only record intent and wake the worker, and ``status()`` returns an
immutable snapshot the dialog renders.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from threading import Event, Lock, Thread
from typing import Any

from src.app.phone_control.file_upload import UploadFetcher
from src.app.review_gateway_apply import ApplyDeferred, RecordApplier
from src.app.review_gateway_client import (
    GatewayClient,
    GatewayError,
    GatewayPinMismatch,
    GatewayRejected,
    GatewayUnauthorized,
    GatewayUnavailable,
    PinnedHttpsTransport,
    Transport,
)
from src.app.review_gateway_grants import device_grant
from src.app.review_gateway_protocol import (
    CLIP_REFUSALS,
    DETAILS,
    IN_PROGRESS,
    REASON_CODES,
    RECORD_KINDS,
    SCHEMA_VERSION,
    PairingOffer,
    ProtocolError,
    acknowledgement,
    device_revocation,
    display_code,
    encode_json,
    new_pairing_offer,
    parse_immich_receipt,
    parse_json,
    parse_outbox_page,
    parse_timestamp,
    utc_now,
    utc_text,
)
from src.app.review_gateway_publish import GatewayPublisher
from src.app.review_gateway_store import (
    Device,
    GatewaySettings,
    GatewaySettingsStore,
    SyncLedger,
    normalize_phone_address,
)
from src.app.review_gateway_use import READ_EVERY as USE_READ_SECONDS
from src.app.review_gateway_use import take_phone_use
from src.app.site_media_files import SiteOutputError
from src.utils import review_gateway_flags as gateway_flags
from src.utils.thread_registry import get_thread_registry

log = logging.getLogger(__name__)

SYNC_INTERVAL = 5.0
MAX_BACKOFF = 60.0
BUSY_PUBLISH_SECONDS = 30.0
#: ``pc_status`` is sent when it changes, and at least this often so an admin phone can tell the PC is there.
STATUS_HEARTBEAT_SECONDS = 60.0
#: After a gateway that does not offer the ``pc_status`` route yet, ask again this much later.
STATUS_UNSUPPORTED_SECONDS = 600.0
IDLE_PUBLISH_BATCH = 8
#: After a job completes, its outputs are looked for this long (the index needs a moment to see them).
FRESH_SECONDS = 30.0
#: How old an output may be and still count as the completed job's.
FRESH_OUTPUT_S = 15 * 60
#: VIDEO-INDEX-LIVE: at most this many output paths of finished jobs wait to be handed to the Output index.
FINISHED_OUTPUTS_LIMIT = 256
MAX_PAGES_PER_CYCLE = 10
PAGE_SIZE = 100
#: PHONE-PAIRING-TIGHTEN: when a phone this PC did not pair was removed, and how long the pairing dialog says so.
UNKNOWN_PHONE_KEY = "unknown_phone_removed_at"
UNKNOWN_PHONE_SHOWN = timedelta(days=7)
#: The outbox is read to its end, so requests waiting for the image backend (RG-160) never hide what follows them.
#: This only bounds a gateway whose cursor never ends.
#: PHONE-REWORK-KNOBS: the gateway feature that takes rework settings (descriptors, summary changes, item info).
SETTINGS_FEATURE = gateway_flags.REWORK_SETTINGS
#: PHONE-CONTROL: the gateway features that take control requests (and their answers) and catalog sections.
CONTROL_FEATURE = gateway_flags.CONTROL_REQUESTS
SECTIONS_FEATURE = gateway_flags.CATALOG_SECTIONS
#: REVIEW-LANES: only such a gateway takes the review_lists and lanes sections, and so the phone's new members.
LANES_FEATURE = gateway_flags.REVIEW_LANES
#: PHONE-BATCH PB-5: only such a gateway takes ``result.clip_batch.batch_id`` (and cancels a batch's waiting jobs).
QUEUE_BATCH_FEATURE = gateway_flags.QUEUE_BATCH
#: POISON-HOLD: without it, a held queue is reported as paused.
QUEUE_RUNTIME_HOLD_FEATURE = gateway_flags.QUEUE_RUNTIME_HOLD
#: BACKUP-C-ONLY-NOTICE: the gateway part that takes ``notices`` in ``pc_status`` (an older one would refuse it).
PC_NOTICES_FEATURE = gateway_flags.PC_NOTICES
#: PHONE-NOTIFY: the gateway takes ``pc_status.runs`` (when the last run finished).
PC_RUNS_FEATURE = gateway_flags.PC_RUNS
#: Only such a gateway takes ``worker_away`` as the reason the AI gave no answer (and the ``assist`` section).
ASSIST_READY_FEATURE = gateway_flags.ASSIST_READY
#: PHONE-AI-RETRY: only such a gateway takes ``result.assist.retry`` (the offer of the uncensored model).
ASSIST_RETRY_FEATURE = gateway_flags.ASSIST_RETRY
#: PHONE-AI-SAY: only such a gateway takes a ``phone_action`` answer.
ASSIST_SAY_FEATURE = gateway_flags.ASSIST_SAY
SOURCES_FEATURE = gateway_flags.SETTING_SOURCES
_CONTROL_DETAILS = frozenset(
    {"control_unavailable", "attest_required", "settings_stale", "assist_unavailable"}
)
#: The gateway feature of the per-category Continue clip refusals (``CLIP_REFUSALS``).
CLIP_REFUSALS_FEATURE = gateway_flags.CLIP_REFUSALS
MAX_OUTBOX_PAGES = 200
#: RG-160: the choice catalog is rebuilt this often, sent when it changed, and sent again this often so that a
#: rebuilt gateway gets it back.
CATALOG_BUILD_SECONDS = 15.0
CATALOG_RESEND_SECONDS = 600.0
#: After the PC answers a phone action, the phone is usually about to send the next step ("Queue" after the summary),
#: so for a short window only the outbox is read, every second, instead of every ``SYNC_INTERVAL``.
ACTION_FOLLOW_INTERVAL = 1.0
ACTION_FOLLOW_WINDOW = 60.0
#: PHONE-LATENCY: the gateway feature that holds the outbox read, and how long the reader asks it to.
WAIT_FEATURE = gateway_flags.OUTBOX_WAIT
#: PHONE-UPDATE-TOGGLE: the gateway takes a phone's update grant from the PC (``/sync/v1/device-grants``).
GRANTS_FEATURE = gateway_flags.DEVICE_GRANTS
#: PHONE-QUEUE-TOGGLE-GATEWAY: and its queue grant, over the same route. A gateway without this feature refuses the
#: ``queue`` member, so it is never sent one.
QUEUE_GRANTS_FEATURE = gateway_flags.DEVICE_GRANT_QUEUE
#: PHONE-NOTIFY: the gateway says how many phones get notifications and has a switch for all of them.
PUSH_FEATURE = gateway_flags.PUSH_SWITCH
PUSH_READ_SECONDS = 60.0
USE_FEATURE = gateway_flags.CONTROL_USE
OUTBOX_WAIT = 25.0
#: A held read that comes back empty sooner than this did not wait (a gateway that ignores ``wait``, or one with too
#: many readers): the next read is then ``ACTION_FOLLOW_INTERVAL`` later, never at once.
_HELD_AT_LEAST = 1.0

#: PHONE-CORE PP-1: the ledger's note of where phones open the phone app.
_PHONE_ADDRESS_KEY = "phone_address"

_MESSAGES = {
    "not_configured": "Not set up. Enter the gateway address, certificate fingerprint and sync secret.",
    "connecting": "Connecting to the review gateway…",
    "idle": "Synced.",
    "offline": "The review gateway is not reachable; decisions wait on the gateway.",
    "refused_secret": "The gateway refused the sync secret. Enter the secret from the gateway install.",
    "certificate_mismatch": "The gateway certificate does not match the saved fingerprint; nothing was sent.",
    "invalid_response": "The gateway sent a response outside the sync contract; it was ignored.",
    "evidence_unavailable": "Review evidence could not be saved; phone decisions wait and are retried.",
    "settings_unreadable": "Windows could not read the saved review gateway settings.",
    "error": "A sync step failed unexpectedly; it is retried. See the log.",
    "stopped": "Stopped.",
}


_REQUEST_KINDS = ("action_request", "control_request")
_STEPS = ("prepare", "confirm", "queue")


def _without_batch_id(receipt: Any) -> Any:
    """``receipt`` without ``result.clip_batch.batch_id``, which a gateway without ``queue_batch`` would refuse."""

    result = receipt.get("result") if isinstance(receipt, dict) else None
    if not isinstance(result, dict):
        return receipt
    found = result.get("clip_batch")
    if not isinstance(found, dict) or "batch_id" not in found:
        return receipt
    kept = {name: value for name, value in found.items() if name != "batch_id"}
    return {**receipt, "result": {**result, "clip_batch": kept}}


def _without_worker_away(receipt: Any) -> Any:
    """``receipt`` saying ``timed_out`` where the AI worker was away, for a gateway without ``assist_ready``."""

    result = receipt.get("result") if isinstance(receipt, dict) else None
    found = result.get("assist") if isinstance(result, dict) else None
    if (
        not isinstance(result, dict)
        or not isinstance(found, dict)
        or found.get("unavailable") != "worker_away"
    ):
        return receipt
    return {**receipt, "result": {**result, "assist": {**found, "unavailable": "timed_out"}}}


def _without_retry(receipt: Any) -> Any:
    """``receipt`` without the uncensored retry, which a gateway without ``assist_retry`` would refuse."""

    result = receipt.get("result") if isinstance(receipt, dict) else None
    found = result.get("assist") if isinstance(result, dict) else None
    if not isinstance(result, dict) or not isinstance(found, dict):
        return receipt
    kept = {name: value for name, value in found.items() if name != "retry"}
    if kept.get("unavailable") == "retry_gone":
        kept["unavailable"] = "no_answer"
    return {**receipt, "result": {**result, "assist": kept}}


def _without_say(receipt: Any) -> Any:
    """``receipt`` without a ``phone_action`` answer, which a gateway without ``assist_say`` would refuse."""

    result = receipt.get("result") if isinstance(receipt, dict) else None
    found = result.get("assist") if isinstance(result, dict) else None
    if (
        not isinstance(result, dict)
        or not isinstance(found, dict)
        or found.get("ask") != "phone_action"
    ):
        return receipt
    kept = {name: value for name, value in result.items() if name != "assist"}
    return {**receipt, "result": kept}


def _without_sources(receipt: Any) -> Any:
    """``receipt`` without the "what will run, and why" lines, which an older gateway would refuse (UXM-05)."""

    summary = receipt.get("action_summary") if isinstance(receipt, dict) else None
    if not isinstance(summary, dict) or "settings_sources" not in summary:
        return receipt
    kept = {name: value for name, value in summary.items() if name != "settings_sources"}
    return {**receipt, "action_summary": kept}


def _refusal_words(outcome: str, reason: str, receipt: Any) -> str:
    """PHONE-REFUSAL-REASON: the reason of a refusal as closed codes, and nothing else.

    ``reason`` is one of ``REASON_CODES`` and ``detail`` one of ``DETAILS`` (``none`` without one), else ``other``:
    never a name, a path or a prompt, and never compiler text.
    """

    if outcome != "refused":
        return ""
    code = reason if reason in REASON_CODES else "other"
    found = receipt.get("detail") if isinstance(receipt, Mapping) else None
    detail = found if isinstance(found, str) and found in DETAILS else "none"
    return f", reason={code}, detail={detail}"


def _log_request_timing(
    raw: Any, outcome: str, answered_s: float, reason: str = "", receipt: Any = None
) -> None:
    """PHONE-LATENCY: how long a phone request waited at the gateway and how long the PC took to answer it.

    Only the kind, the step, the outcome and two durations: never an id, a name, a path or a prompt. The wait is the
    gateway's ``created_at`` to now, so it includes any difference between the two clocks.

    PHONE-REFUSAL-REASON: a refused answer of any kind of record says why, in closed codes (``_refusal_words``), also
    when there is no timing to give (a decision, an admin request, a request whose time cannot be read). Applied and
    duplicate answers of a decision are not logged.
    """

    found_kind = raw.get("kind") if isinstance(raw, dict) else None
    kind = found_kind if isinstance(found_kind, str) else ""
    words = _refusal_words(outcome, reason, receipt)
    waited: float | None = None
    step = "record"
    if kind in _REQUEST_KINDS:
        request = raw.get(kind)
        params = request.get("params") if isinstance(request, dict) else None
        found = params.get("step") if isinstance(params, dict) else None
        step = found if found in _STEPS else "other"
        try:
            waited = (
                utc_now() - parse_timestamp(raw.get("created_at"))
            ).total_seconds() - answered_s
        except ProtocolError:
            waited = None
    if waited is None:
        if words:
            log.info(
                "Review gateway answered a phone %s (%s, refused)%s",
                kind.replace("_", " ") if kind in RECORD_KINDS else "record",
                step,
                words,
            )
        return
    log.info(
        "Review gateway answered a phone %s (%s, %s): read %.1f s after it reached the gateway, answered in %.2f s%s",
        kind.replace("_", " "),
        step,
        outcome if outcome in ("applied", "refused", "duplicate") else "other",
        max(0.0, waited),
        answered_s,
        words,
    )


@dataclass(frozen=True)
class SyncStatus:
    state: str = "not_configured"
    address: str = ""
    last_publish_at: str = ""
    last_pull_at: str = ""
    published: int = 0
    pending_publish: int = 0
    refused: int = 0
    devices: tuple[Device, ...] = ()
    pairing_code: str = ""
    pairing_expires_at: str = ""
    recent_refusals: tuple[tuple[str, str], ...] = field(default_factory=tuple)
    #: PHONE-UPDATE-TOGGLE: update grant changes the gateway has not acknowledged yet, and whether it is too old to
    #: take them (it needs its update; the changes wait and already count on this PC).
    grants_waiting: int = 0
    gateway_lacks_grants: bool = False
    #: PHONE-NOTIFY: the phones that get notifications (``None``: not known, or the gateway is too old), whether the
    #: gateway sends any, and a change of that it has not been told yet.
    notified_phones: int | None = None
    notify_allowed: bool = True
    notify_wanted: bool | None = None
    #: RATING-LOOP-2: rated sets the gateway still holds for this PC (``None``: not known, as with an older gateway),
    #: and when the last one was applied.
    ratings_waiting: int | None = None
    ratings_applied_at: str = ""
    #: TO-RATE-FLOW: when the gateway last took a whole rating step; "" before the first one in this run.
    ratings_reached_at: str = ""
    #: PHONE-PAIRING-TIGHTEN: when a phone this PC did not pair was last removed from the gateway; "" after a week.
    unknown_phone_removed_at: str = ""

    @property
    def message(self) -> str:
        return _MESSAGES.get(self.state, self.state)


class ReviewGatewaySync:
    def __init__(
        self,
        *,
        settings_store: GatewaySettingsStore,
        ledger: SyncLedger,
        publisher_factory: Callable[[], GatewayPublisher | None],
        applier: RecordApplier,
        busy: Callable[[], bool] = lambda: False,
        transport_factory: Callable[[GatewaySettings], Transport] = PinnedHttpsTransport,
        interval: float = SYNC_INTERVAL,
        monotonic: Callable[[], float] = time.monotonic,
        catalog: Any = None,
        sections: Any = None,
        lane_sections: Any = None,
    ) -> None:
        self._store = settings_store
        self._ledger = ledger
        self._publisher_factory = publisher_factory
        self._publisher: GatewayPublisher | None = None
        self._applier = applier
        #: The optional contract parts the gateway listed at its last health reply (quick cycles ask no health).
        self._gateway_features: frozenset[str] = frozenset()
        #: PHONE-UPDATE-TOGGLE: set by the first health answer; until then nothing is known of the gateway's features.
        self._features_known = False
        self._gateway_lacks_grants = False
        self._push_read_at = -PUSH_READ_SECONDS
        self._use_read_at = -USE_READ_SECONDS
        #: PHONE-UPLOAD: fetches and checks the phone's files on a thread of its own.
        self.uploads = UploadFetcher(ledger, self._stopped)
        self._busy = busy
        self._transport_factory = transport_factory
        self._interval = interval
        self._monotonic = monotonic
        self._wake = Event()
        self._stop = Event()
        self._lock = Lock()
        self._thread: Thread | None = None
        self._unsubscribe: Callable[[], None] | None = None
        self._status = SyncStatus()
        self._offer: PairingOffer | None = None
        self._settings: GatewaySettings | None = None
        self._settings_loaded = False
        self._last_busy_publish = -BUSY_PUBLISH_SECONDS
        self._fresh_until: float | None = None
        #: Output paths finished jobs named, until the worker hands them to the Output index (under ``_lock``).
        self._finished_outputs: list[str] = []
        self._backoff = 0.0
        self._follow_until = -1.0
        self._last_full_cycle = -interval
        self._status_source: Callable[[], dict[str, Any] | None] | None = None
        self._ratings: Any = None
        self._rework_ends: Any = None
        self._motions: Any = None
        self._last_status: dict[str, Any] | None = None
        self._last_status_at = 0.0
        self._status_retry_at = 0.0
        self._catalog = catalog
        self._sections = sections
        self._lane_sections = lane_sections
        self._forget_catalog()
        #: PHONE-LATENCY: the outbox reader's own thread, wake-up, backoff and the transport of its read in flight.
        self._apply_lock = Lock()
        self._reader: Thread | None = None
        self._reader_wake = Event()
        self._reader_backoff = 0.0
        self._reader_transport: Transport | None = None
        #: The last page held a request that waits (RG-160) or an update under way: it is asked again soon.
        self._waiting_records = False

    # -- Tk-thread API (records intent only) -----------------------------------------------------------------------

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            registry = get_thread_registry()
            self._unsubscribe = registry.add_shutdown_listener(self._signal_stop)
            self._thread = registry.spawn(
                target=self._run, name="Review gateway sync", purpose="Sync phone review gateway"
            )
            self._reader = registry.spawn(
                target=self._read_run,
                name="Review gateway outbox",
                purpose="Read and answer phone requests",
            )

    def _signal_stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self._reader_wake.set()
        transport = self._reader_transport
        abort = getattr(transport, "abort", None)
        if callable(abort):
            abort()  # a held outbox read ends now, not when the gateway answers it

    def stop(self, timeout: float = 2.0) -> None:
        self._signal_stop()
        for thread in (self._thread, self._reader):
            if thread is not None and timeout > 0:
                thread.join(timeout=timeout)
        if self._unsubscribe is not None:
            self._unsubscribe()

    def _reader_running(self) -> bool:
        reader = self._reader
        return reader is not None and reader.is_alive()

    def _stopped(self) -> bool:
        return self._stop.is_set()

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def notify_job_completed(self, outputs: Iterable[str] = ()) -> None:
        """Publish the finished job's outputs at once, even if the next job is already running. Any thread.

        ``outputs`` are the files the job's result names. They are only recorded here; the worker asks the Output
        index to probe them (VIDEO-INDEX-LIVE), so a movie is indexed although videos otherwise wait for idle.
        """

        paths = [path for path in outputs if isinstance(path, str) and path]
        if paths:
            with self._lock:
                self._finished_outputs = (self._finished_outputs + paths)[-FINISHED_OUTPUTS_LIMIT:]
        self._fresh_until = self._monotonic() + FRESH_SECONDS
        self._wake.set()

    def _hand_over_outputs(self) -> None:
        """Worker: pass the finished jobs' output paths to the Output index (which probes them on its own thread)."""

        if self._publisher is None:
            return
        with self._lock:
            paths, self._finished_outputs = self._finished_outputs, []
        if paths:
            self._publisher.prioritize(paths)

    def fresh_outputs_wanted(self) -> bool:
        until = self._fresh_until
        return until is not None and self._monotonic() < until

    def sync_now(self) -> None:
        self._backoff = 0.0
        self._reader_backoff = 0.0
        self._wake.set()
        self._reader_wake.set()

    def configure(self, address: str, fingerprint: str, secret: str) -> None:
        """Validate and save (raises ``ValueError`` with display text, ``OSError`` when Windows cannot save)."""

        settings = GatewaySettings.build(address, fingerprint, secret)
        self._store.save(settings)
        with self._lock:
            self._settings, self._settings_loaded = settings, True
            self._status = replace(self._status, state="connecting", address=settings.address)
            self._forget_push()
        self.sync_now()

    def forget(self) -> None:
        self._store.clear()
        self._ledger.set_meta({_PHONE_ADDRESS_KEY: ""})
        with self._lock:
            self._settings, self._settings_loaded = None, True
            self._status = replace(self._status, state="not_configured", address="")
            self._forget_push()

    def phone_address(self) -> str:
        """Where phones open the phone app (``https://host[:port]``), or "" until it is entered."""

        return self._ledger.get_meta(_PHONE_ADDRESS_KEY)

    def set_phone_address(self, text: str) -> str:
        """Check and keep it (raises ``ValueError`` with display text)."""

        address = normalize_phone_address(text)
        self._ledger.set_meta({_PHONE_ADDRESS_KEY: address})
        return address

    def stage_versions(self) -> str:
        """REVIEW-LANES: "Phone review: earlier stage versions": ``pair`` (with the final, the default) or
        ``final_only``."""

        return self._ledger.stage_versions()

    def set_stage_versions(self, mode: str) -> None:
        """Save it (raises ``ValueError`` for an unknown mode); the worker withdraws or sends at its next cycle."""

        self._ledger.set_stage_versions(mode)
        self._wake.set()

    def attach_remote_update(self, remote: Any) -> None:
        """LAUNCH-UPDATE-2: answer ``admin_request`` records through ``remote`` and publish its ``pc_status``.

        Called once on the Tk thread before the worker starts; without it admin requests are refused
        (``update_unavailable``) and no status is published.
        """

        self._applier.admin = remote
        self._status_source = remote.status_payload

    def attach_rating_tasks(self, ratings: Any) -> None:
        """RG-170: send registered rating sets and apply submitted ratings through ``ratings`` each full cycle.

        Called once on the Tk thread before the worker starts.
        """

        self._ratings = ratings

    def attach_rework_ends(self, ends: Any) -> None:
        """REWORK-FAILED-STUCK: report the reworks that failed or were cancelled. Called once, like the above."""

        self._rework_ends = ends

    def attach_motion_media(self, motions: Any) -> None:
        """PHONE-MOTION PM-2: send the Motion Library's movements, previews included, each full cycle.

        Called once on the Tk thread before the worker starts. Only a gateway that lists ``motion_media`` is sent any.
        """

        self._motions = motions

    def create_pairing(
        self, label: str = "", *, allow_queue: bool = True, allow_update: bool = False
    ) -> str:
        """Issue a single-use code; returns it for display. Only its salted hash leaves the PC.

        The phone may review and, unless ``allow_queue`` is off, queue the RG-140 phone actions. Queueing is a
        per-phone flag that is on by default (owner decision 2026-11-26, amending D6) and can be withdrawn later
        with ``set_queue``. ``allow_update`` makes this the dedicated remote-update offer (LAUNCH-UPDATE-2, D2): the
        phone also gets the ``admin`` grant. Since PHONE-UPDATE-TOGGLE (owner, 2026-12-21, amending D2) a paired phone's
        grant can also be turned on or off with ``set_update``. The PC-local "Allow remote update" switch must still be
        on before any request is run.
        """

        scopes = ("review", "queue") if allow_queue else ("review",)
        offer = new_pairing_offer(
            label=label, scopes=(*scopes, "admin") if allow_update else scopes
        )
        payload = offer.payload()
        self._ledger.add_offer(
            offer.offer_id,
            offer.scopes,
            offer.label,
            utc_text(offer.expires_at),
            encode_json(payload).decode(),
        )
        with self._lock:
            self._offer = offer
            self._status = replace(
                self._status,
                pairing_code=display_code(offer.code),
                pairing_expires_at=utc_text(offer.expires_at),
            )
        self.sync_now()
        return display_code(offer.code)

    def set_queue(self, device_id: str, allowed: bool) -> bool:
        """Grant or withdraw one phone's queueing here. The PC is the authority: a withdrawn phone's action requests
        are refused (``not_granted``) from the next record on, while its review continues. The gateway keeps its own
        copy of the grant and is sent the change on the next cycle."""

        changed = self._ledger.set_device_queue(device_id, allowed)
        self._refresh_status()
        if changed:
            self.sync_now()
        return changed

    def set_update(self, device_id: str, allowed: bool) -> bool:
        """PHONE-UPDATE-TOGGLE: grant or withdraw one phone's update (``admin``) scope. The PC is the authority: it
        counts here at once, gateway or not, and the gateway is sent the change (newest first wins) on the next
        cycle. ``False`` for a revoked or unknown phone. "Allow remote update" must still be on for any request."""

        changed = self._ledger.set_device_admin(device_id, allowed, utc_text(utc_now()))
        self._refresh_status()
        if changed:
            self.sync_now()
        return changed

    def set_notifications(self, allowed: bool) -> None:
        """PHONE-NOTIFY: turn notifications on or off for all phones. The gateway keeps the switch: the change is sent
        on the next cycle, and is lost if StableNew closes before the gateway could be reached."""

        with self._lock:
            self._status = replace(self._status, notify_wanted=allowed)
        self.sync_now()

    def remote_update_allowed(self) -> bool | None:
        """The PC-wide "Allow remote update" switch, or ``None`` when no remote update is attached."""

        service = getattr(self._applier.admin, "service", None)
        allowed = getattr(service, "allow_remote", None)
        return bool(allowed()) if callable(allowed) else None

    def revoke(self, device_id: str) -> bool:
        """Refuse the device here at once; the revocation is sent to the gateway on the next cycle."""

        revoked = self._ledger.revoke_device(device_id, utc_text(utc_now()))
        self._refresh_status()
        self.sync_now()
        return revoked

    def status(self) -> SyncStatus:
        with self._lock:
            return self._status

    # -- worker ----------------------------------------------------------------------------------------------------

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                self._wake.clear()
                try:
                    delay = self.run_cycle()
                except Exception as error:  # noqa: BLE001 - the worker must outlive one bad cycle
                    # Type only: an exception message may carry a path or response text.
                    log.error("Review gateway sync cycle failed (%s)", type(error).__name__)
                    delay = self._fail("error")
                self._wake.wait(delay)
        finally:
            with self._lock:
                self._status = replace(self._status, state="stopped")

    def _load_settings(self) -> GatewaySettings | None:
        with self._lock:
            if self._settings_loaded:
                return self._settings
        try:
            settings = self._store.load()
        except (OSError, ValueError):
            self._set_state("settings_unreadable")
            return None
        with self._lock:
            self._settings, self._settings_loaded = settings, True
        return settings

    def run_cycle(self) -> float:
        """One sync pass; returns the seconds to wait before the next. Public for hermetic tests."""

        settings = self._load_settings()
        if settings is None:
            if self.status().state != "settings_unreadable":
                self._set_state("not_configured")
            self._refresh_status()
            return self._interval
        client = GatewayClient(self._transport_factory(settings), settings.secret)
        self._hand_over_outputs()  # first, so the index probes while this cycle talks to the gateway
        now = self._monotonic()
        # PHONE-LATENCY: with the outbox reader running, records are its alone; this cycle never reads them.
        reads = not self._reader_running()
        quick = reads and now < self._follow_until and now - self._last_full_cycle < self._interval
        try:
            if quick:
                self._flush_owed(client)
                self._read_records(client)
                self._backoff = 0.0
                return self._next_delay()
            learned = client.health()
            if WAIT_FEATURE in learned and WAIT_FEATURE not in self._gateway_features:
                self._reader_wake.set()  # the reader's next read is held, from now on
            self._gateway_features = learned
            self._features_known = True
            self._flush_owed(client)
            if reads:
                self._read_records(client)
            self._pull_immich(client)
            self._sync_push(client)
            self._sync_use(client)
            self._send_status(client)
            self._send_catalog(client)
            if self._rework_ends is not None:
                self._rework_ends.step(client, cancel=self._stop)
            self._send_sections(client)
            self._publish(client)
            if self._ratings is not None:
                self._ratings.step(client, busy=self._busy(), cancel=self._stop)
            if self._motions is not None:
                self._motions.step(client, busy=self._busy(), cancel=self._stop)
            self.uploads.step(client)
            self._last_full_cycle = now
        except GatewayPinMismatch:
            return self._fail("certificate_mismatch")
        except GatewayUnauthorized:
            return self._fail("refused_secret")
        except GatewayUnavailable:
            return self._fail("offline")
        except (GatewayError, ProtocolError):
            return self._fail("invalid_response")
        except ApplyDeferred:
            return self._fail("evidence_unavailable")
        self._backoff = 0.0
        self._set_state("idle", address=settings.address)
        self._refresh_status()
        return self._next_delay() if reads else self._interval

    # -- the outbox reader (PHONE-LATENCY) -------------------------------------------------------------------------

    def _read_run(self) -> None:
        while not self._stop.is_set():
            self._reader_wake.clear()
            try:
                delay = self.read_outbox()
            except Exception as error:  # noqa: BLE001 - the reader must outlive one bad read
                log.error("Review gateway outbox read failed (%s)", type(error).__name__)
                delay = self._reader_fail("error")
            if delay > 0:
                self._reader_wake.wait(delay)

    def read_outbox(self) -> float:
        """One outbox read; returns the seconds to wait before the next. Public for hermetic tests.

        Against an ``outbox_wait`` gateway the read is held until a record arrives (``OUTBOX_WAIT``, or
        ``SYNC_INTERVAL`` while a request waits for the PC) and the next one follows at once. Otherwise it polls every
        ``SYNC_INTERVAL``, every ``ACTION_FOLLOW_INTERVAL`` after an answered phone action, as the full cycle did.
        """

        settings = self._load_settings()
        if settings is None:
            return self._interval
        transport = self._transport_factory(settings)
        self._reader_transport = transport
        if self._stop.is_set():  # a stop that came before ``abort`` could see this transport
            self._reader_transport = None
            return 0.0
        client = GatewayClient(transport, settings.secret)
        wait: float | None = None
        if WAIT_FEATURE in self._gateway_features:
            wait = self._interval if self._waiting_records else OUTBOX_WAIT
        started = self._monotonic()
        try:
            records = self._read_records(client, wait=wait)
        except GatewayPinMismatch:
            return self._reader_fail("certificate_mismatch")
        except GatewayUnauthorized:
            return self._reader_fail("refused_secret")
        except GatewayUnavailable:
            if self._stop.is_set():
                return 0.0  # ``stop`` cut the held read: closing is not the gateway going offline
            return self._reader_fail("offline")
        except (GatewayError, ProtocolError):
            return self._reader_fail("invalid_response")
        except ApplyDeferred:
            self._set_state("evidence_unavailable")
            return self._reader_fail("evidence_unavailable")
        finally:
            self._reader_transport = None
        self._reader_backoff = 0.0
        if wait is None:
            return self._next_delay()
        if records or self._monotonic() - started >= _HELD_AT_LEAST:
            return 0.0
        return ACTION_FOLLOW_INTERVAL

    def _reader_fail(self, state: str) -> float:
        """The reader waits and tries again; the full cycle reports the state on the dialog."""

        self._reader_backoff = min(
            MAX_BACKOFF, max(self._interval, self._reader_backoff * 2 or self._interval)
        )
        log.info("Review gateway outbox read paused: %s", state)
        return self._reader_backoff

    def _read_records(self, client: GatewayClient, *, wait: float | None = None) -> int:
        """Settle owed answers, then read, apply and answer the outbox; one worker at a time. Returns how many
        records the pages held."""

        with self._apply_lock:
            for owed in self._ledger.unsent_acknowledgements():
                self._acknowledge(client, owed.record_id, owed.outcome, owed.reason, owed.receipt)
            return self._pull(client, wait=wait)

    def _next_delay(self) -> float:
        if self._monotonic() < self._follow_until:
            return min(self._interval, ACTION_FOLLOW_INTERVAL)
        return self._interval

    def _fail(self, state: str) -> float:
        self._backoff = min(MAX_BACKOFF, max(self._interval, self._backoff * 2 or self._interval))
        log.info("Review gateway sync paused: %s", state)
        self._forget_catalog()  # sent again once the gateway is back
        self._set_state(state)
        self._refresh_status()
        return self._backoff

    def _flush_owed(self, client: GatewayClient) -> None:
        for offer_id, payload, expires_at in self._ledger.unsent_offers():
            live = parse_timestamp(expires_at) > utc_now()
            accepted = live and client.send_pairing_offer(parse_json(payload.encode()))
            self._ledger.mark_offer_sent(offer_id, dead=not accepted)
            if not accepted:
                with self._lock:
                    if self._offer is not None and self._offer.offer_id == offer_id:
                        self._offer = None
        for device_id, revoked_at in self._ledger.unsent_revocations():
            client.send_revocation(device_revocation(device_id, at=parse_timestamp(revoked_at)))
            self._ledger.mark_revocation_sent(device_id)
        self._flush_grants(client)

    def _flush_grants(self, client: GatewayClient) -> None:
        """Send each phone's newest update and queue grant change until the gateway answers it. An older gateway (no
        feature for that grant, or no route) keeps it waiting; everything else goes on."""

        ledger = self._ledger
        owed = (
            (GRANTS_FEATURE, "admin", ledger.unsent_grants(), ledger.mark_grant_sent),
            (
                QUEUE_GRANTS_FEATURE,
                "queue",
                ledger.unsent_queue_grants(),
                ledger.mark_queue_grant_sent,
            ),
        )
        if not self._features_known:
            return
        lacking = False
        for feature, scope, changes, settle in owed:
            if not changes:
                continue
            if feature not in self._gateway_features:
                lacking = True
                continue
            for device_id, allowed, seq, changed_at in changes:
                payload = device_grant(
                    device_id, seq=seq, at=parse_timestamp(changed_at), **{scope: allowed}
                )
                if client.send_device_grant(payload) is None:
                    lacking = True
                    break
                settle(device_id, seq)
        self._gateway_lacks_grants = lacking

    def _forget_push(self) -> None:
        """Another gateway, or none: what the last one said is not true of it (called under ``_lock``)."""

        self._push_read_at = -PUSH_READ_SECONDS
        self._status = replace(
            self._status, notified_phones=None, notify_allowed=True, notify_wanted=None
        )

    def _sync_push(self, client: GatewayClient) -> None:
        """PHONE-NOTIFY: send the owner's change of the switch at once, else read the gateway's state now and then."""

        wanted = self.status().notify_wanted
        if PUSH_FEATURE not in self._gateway_features:
            answer = None
        elif wanted is None and self._monotonic() - self._push_read_at < PUSH_READ_SECONDS:
            return
        else:
            answer = client.push_state(wanted)
            self._push_read_at = self._monotonic()
        with self._lock:
            status = self._status
            settled = (
                answer is None or status.notify_wanted == wanted
            )  # else changed again meanwhile
            self._status = replace(
                status,
                notified_phones=answer[0] if answer else None,
                notify_allowed=answer[1] if answer else True,
                notify_wanted=None if settled else status.notify_wanted,
            )

    def _sync_use(self, client: GatewayClient) -> None:
        """CONTROL-USE-COUNT: take the phones' control counts now and then."""

        if (
            USE_FEATURE in self._gateway_features
            and self._monotonic() - self._use_read_at >= USE_READ_SECONDS
        ):
            self._use_read_at = self._monotonic()
            take_phone_use(client)

    def _acknowledge(
        self,
        client: GatewayClient,
        record_id: str,
        outcome: str,
        reason: str,
        receipt: Any,
    ) -> None:
        """Send one answer. If the gateway refuses what the receipt holds, the outcome goes without it: one answer
        must never stop every record behind it."""

        try:
            client.acknowledge(
                acknowledgement(
                    record_id, outcome, reason_code=reason, receipt=self._for_gateway(receipt)
                )
            )
        except GatewayRejected:
            if not receipt:
                raise
            log.warning("The review gateway refused an answer's details; the outcome is sent alone")
            client.acknowledge(acknowledgement(record_id, outcome, reason_code=reason))
        self._ledger.mark_ack_sent(record_id)

    def _remove_unknown_phone(self, client: GatewayClient, device_id: str) -> None:
        """PHONE-PAIRING-TIGHTEN: the gateway lists a phone that no live offer of this PC paired. It is revoked there and
        the pairing dialog says so. Its records are refused here in any case. A phone in this PC's list is never
        revoked by this."""

        log.warning("Review gateway reported an enrollment for an offer this PC did not issue")
        if self._ledger.device(device_id) is not None:
            return
        now = utc_now()
        try:
            client.send_revocation(device_revocation(device_id, at=now))
        except (GatewayUnavailable, GatewayUnauthorized, GatewayPinMismatch):
            raise  # the whole cycle waits, and the next one finds the phone still listed
        except GatewayError as error:
            log.warning("The review gateway did not remove that phone: %s", error)
            return
        self._ledger.set_meta({UNKNOWN_PHONE_KEY: utc_text(now)})

    def _unknown_phone_removed_at(self) -> str:
        at = self._ledger.get_meta(UNKNOWN_PHONE_KEY)
        return at if at and utc_now() - parse_timestamp(at) < UNKNOWN_PHONE_SHOWN else ""

    def _pull(self, client: GatewayClient, *, wait: float | None = None) -> int:
        cursor: str | None = None
        seen = 0
        waiting = False
        for _ in range(MAX_OUTBOX_PAGES):
            if self._stop.is_set():
                break
            asked_at = utc_now()
            page = parse_outbox_page(client.outbox(cursor, PAGE_SIZE, wait=wait))
            seen += len(page.records)
            if cursor is None:
                listed = {device.device_id for device in page.enrolled_devices}
                if self._ledger.retain_active_devices(listed, utc_text(utc_now())):
                    log.info(
                        "Review gateway no longer lists a paired phone; it is refused here too"
                    )
            for device in page.enrolled_devices:
                if not self._ledger.bind_device(
                    device.device_id, device.offer_id, device.label, utc_text(device.enrolled_at)
                ):
                    self._remove_unknown_phone(client, device.device_id)
                elif device.last_seen_at is not None:
                    self._ledger.note_device_seen(device.device_id, utc_text(device.last_seen_at))
            if cursor is None:
                self._ledger.close_expired_offers(asked_at)
            unacknowledgeable = 0
            for raw in page.records:
                began = time.monotonic()
                result = self._applier.handle(raw)
                if result is None:
                    unacknowledgeable += 1
                    continue
                if result.outcome == IN_PROGRESS:
                    waiting = True
                    continue  # a remote update under way, or a deferred action: asked again next cycle
                if (
                    isinstance(raw, dict)
                    and raw.get("kind") in ("action_request", "control_request")
                    and result.outcome == "applied"
                ):
                    self._follow_until = self._monotonic() + ACTION_FOLLOW_WINDOW
                self._acknowledge(
                    client, result.record_id, result.outcome, result.reason, result.receipt
                )
                _log_request_timing(
                    raw, result.outcome, time.monotonic() - began, result.reason, result.receipt
                )
            if unacknowledgeable:
                log.warning(
                    "Review gateway sent %d record(s) without a valid record id", unacknowledgeable
                )
            self._ledger.set_meta({"last_pull_at": utc_text(utc_now())})
            cursor = page.next_cursor
            if not cursor:
                break
        self._waiting_records = waiting
        return seen

    def _send_status(self, client: GatewayClient) -> None:
        """Send ``pc_status`` when it changed or the heartbeat is due; an older gateway is asked again later."""

        source = self._status_source
        now = self._monotonic()
        if source is None or now < self._status_retry_at:
            return
        payload = source()
        if payload is None:
            return
        queue = payload.get("queue") or {}
        if (
            queue.get("state") == "held"
            and QUEUE_RUNTIME_HOLD_FEATURE not in self._gateway_features
        ):
            payload = {**payload, "queue": {**queue, "state": "paused"}}
        if "notices" in payload and PC_NOTICES_FEATURE not in self._gateway_features:
            payload = {key: value for key, value in payload.items() if key != "notices"}
        if "runs" in payload and PC_RUNS_FEATURE not in self._gateway_features:
            payload = {key: value for key, value in payload.items() if key != "runs"}
        comparable = {key: value for key, value in payload.items() if key != "published_at"}
        if (
            comparable == self._last_status
            and now - self._last_status_at < STATUS_HEARTBEAT_SECONDS
        ):
            return
        if not client.send_pc_status(payload):
            self._status_retry_at = now + STATUS_UNSUPPORTED_SECONDS
            log.info(
                "Review gateway does not accept the PC status yet; remote update stays unavailable"
            )
            return
        self._last_status, self._last_status_at = comparable, now

    def _for_gateway(self, receipt: Any) -> Any:
        """``receipt`` without what this gateway's schema would refuse the whole acknowledgement for."""

        if (
            receipt
            and CLIP_REFUSALS_FEATURE not in self._gateway_features
            and receipt.get("detail") in CLIP_REFUSALS
        ):
            receipt = {**receipt, "detail": "provenance_unverified"}
        result = (receipt or {}).get("result") or {}
        if (
            result.get("code") == "video_hdr"
            and gateway_flags.UPLOAD_REFUSAL_HDR not in self._gateway_features
        ):
            receipt = {**receipt, "result": {**result, "code": "video_unsupported"}}
        if receipt and QUEUE_BATCH_FEATURE not in self._gateway_features:
            receipt = _without_batch_id(receipt)
        if receipt and ASSIST_READY_FEATURE not in self._gateway_features:
            receipt = _without_worker_away(receipt)
        if receipt and ASSIST_RETRY_FEATURE not in self._gateway_features:
            receipt = _without_retry(receipt)
        if receipt and ASSIST_SAY_FEATURE not in self._gateway_features:
            receipt = _without_say(receipt)
        if receipt and SOURCES_FEATURE not in self._gateway_features:
            receipt = _without_sources(receipt)
        if receipt and CONTROL_FEATURE not in self._gateway_features:
            receipt = {
                name: value
                for name, value in receipt.items()
                if name not in ("result", "job_ids_truncated")
            }
            if receipt.get("detail") in _CONTROL_DETAILS:
                receipt["detail"] = "compile_failed"
        if not receipt or SETTINGS_FEATURE in self._gateway_features:
            return receipt
        kept = {name: value for name, value in receipt.items() if name != "settings"}
        if kept.get("detail") in ("setting_unknown", "setting_invalid"):
            kept["detail"] = (
                "compile_failed"  # tweak or motion words can be refused so, settings or not
            )
        summary = kept.get("action_summary")
        if summary:
            kept["action_summary"] = {
                k: v for k, v in summary.items() if k not in ("changes", "settings_resolved")
            }
        return kept

    def _send_sections(self, client: GatewayClient) -> None:
        if SECTIONS_FEATURE not in client.features:
            return
        if self._sections is not None:
            self._sections.step(client, self._monotonic(), self._stop)
        if self._lane_sections is not None and LANES_FEATURE in client.features:
            self._lane_sections.step(client, self._monotonic(), self._stop)

    def _forget_catalog(self) -> None:
        for sections in (self._sections, self._lane_sections, self._motions):
            if sections is not None:
                sections.forget()
        self._catalog_sent = ""
        self._catalog_sent_at = self._catalog_built_at = float("-inf")

    def _send_catalog(self, client: GatewayClient) -> None:
        """RG-160: tell the gateway what the phone may choose, when it takes it and something changed."""

        now = self._monotonic()
        if (
            self._catalog is None
            or gateway_flags.DEFERRED_ACTIONS not in client.features
            or now - self._catalog_built_at < CATALOG_BUILD_SECONDS
        ):
            return
        self._catalog_built_at = now
        try:
            payload = self._catalog.payload()
        except Exception as error:  # noqa: BLE001 - the phone's choices never stop its decisions
            log.warning("The phone choice list could not be built (%s)", type(error).__name__)
            return
        if SETTINGS_FEATURE not in client.features:
            payload = {k: v for k, v in payload.items() if k not in ("settings_version", "actions")}
        timeless = {k: v for k, v in payload.items() if k not in ("published_at", "models_as_of")}
        comparable = json.dumps(timeless, sort_keys=True)
        if (
            comparable == self._catalog_sent
            and now - self._catalog_sent_at < CATALOG_RESEND_SECONDS
        ):
            return
        if client.send_choice_catalog(payload):
            self._catalog_sent, self._catalog_sent_at = comparable, now

    def _pull_immich(self, client: GatewayClient) -> None:
        """Read the receipts added since last time; the cursor is kept once a page is stored."""

        cursor = self._ledger.get_meta("immich_cursor") or None
        for _ in range(MAX_PAGES_PER_CYCLE):
            if self._stop.is_set():
                return
            next_cursor = self._store_immich_page(client.immich_receipts(cursor))
            if next_cursor is None or next_cursor == cursor:
                return
            cursor = next_cursor
            self._ledger.set_meta({"immich_cursor": cursor})

    def _store_immich_page(self, page: Any) -> str | None:
        if page is None:
            return None
        if (
            not isinstance(page, dict)
            or set(page) - {"schema_version", "type", "receipts", "next_cursor"}
            or page.get("schema_version") != SCHEMA_VERSION
            or page.get("type") != "immich_receipt_page"
            or not isinstance(page.get("receipts"), list)
            or len(page["receipts"]) > 500
        ):
            raise ProtocolError("invalid_record")
        for raw in page["receipts"]:
            try:
                receipt = parse_immich_receipt(raw)
            except ProtocolError:
                continue
            published = self._ledger.published(receipt.item.library_id)
            if published is None or published["sha256"] != receipt.item.sha256:
                continue  # a receipt for an item this PC never published is not stored
            self._ledger.store_immich_receipt(
                receipt.record_id,
                receipt.item.library_id,
                receipt.item.sha256,
                receipt.status,
                receipt.immich_asset_id,
                receipt.album,
                receipt.favorite,
                receipt.error_code,
                utc_text(receipt.at),
                lane_album=receipt.lane_album,
            )
        next_cursor = page.get("next_cursor")
        if next_cursor is not None and (
            not isinstance(next_cursor, str) or not 0 < len(next_cursor) <= 256
        ):
            raise ProtocolError("invalid_record")
        return next_cursor

    def _publish(self, client: GatewayClient) -> None:
        if self._publisher is None:
            try:
                self._publisher = self._publisher_factory()
            except (SiteOutputError, OSError):
                log.info("Review gateway publishing is waiting for the Output folder")
                return
            if self._publisher is None:
                return
            self._hand_over_outputs()
        self._publisher.withdraw_unpublishable(client, self._stop)
        self._publisher.label_published(client, self._stop)
        self._publisher.label_stage_groups(client, self._stop)
        self._publisher.withdraw_earlier_versions(client, self._stop)
        busy = self._busy()
        if busy and self.fresh_outputs_wanted():
            since = int((utc_now().timestamp() - FRESH_OUTPUT_S) * 1_000_000)
            self._publish_batch(client, busy, IDLE_PUBLISH_BATCH, newer_than=since)
        now = self._monotonic()
        if busy and now - self._last_busy_publish < BUSY_PUBLISH_SECONDS:
            return
        if busy:
            self._last_busy_publish = now
        self._publish_batch(client, busy, 1 if busy else IDLE_PUBLISH_BATCH)
        send_copy = getattr(self._lane_sections, "send_deleted_copy", None)
        if send_copy is not None and not busy:
            send_copy(client, self._publisher, self._stop)

    def _publish_batch(self, client: GatewayClient, busy: bool, limit: int, **newer: int) -> None:
        assert self._publisher is not None
        try:
            result = self._publisher.publish(
                client,
                limit=limit,
                cancel=self._stop,
                allow_transcode=lambda: not self._busy(),
                hold_unlabelled_video=busy,
                **newer,
            )
        except (SiteOutputError, OSError):
            log.info("Review gateway publishing deferred: the Output index is unavailable")
            return
        if result.published:
            self._ledger.set_meta({"last_publish_at": utc_text(utc_now())})
        with self._lock:
            self._status = replace(self._status, pending_publish=result.pending)

    # -- status ----------------------------------------------------------------------------------------------------

    def _set_state(self, state: str, **changes: Any) -> None:
        with self._lock:
            self._status = replace(self._status, state=state, **changes)

    def _refresh_status(self) -> None:
        published = self._ledger.published_total()
        devices = tuple(self._ledger.devices())
        refusals = tuple(self._ledger.recent_refusals(10))
        refused = self._ledger.refusal_count()
        last_publish = self._ledger.get_meta("last_publish_at")
        last_pull = self._ledger.get_meta("last_pull_at")
        unknown_phone = self._unknown_phone_removed_at()
        grants_waiting = len(self._ledger.unsent_grants()) + len(self._ledger.unsent_queue_grants())
        ratings = self._ratings if self._settings is not None else None
        ratings_waiting = ratings.waiting if ratings is not None else None
        ratings_applied_at = ratings.last_applied_at if ratings is not None else ""
        ratings_reached_at = str(getattr(ratings, "reached_at", ""))
        with self._lock:
            offer = self._offer
            if offer is not None and offer.expires_at <= datetime.now(UTC):
                offer = self._offer = None
            if offer is not None and any(device.offer_id == offer.offer_id for device in devices):
                offer = self._offer = None
            self._status = replace(
                self._status,
                published=published,
                refused=refused,
                devices=devices,
                recent_refusals=refusals,
                pairing_code=display_code(offer.code) if offer is not None else "",
                pairing_expires_at=utc_text(offer.expires_at) if offer is not None else "",
                last_publish_at=last_publish,
                last_pull_at=last_pull,
                grants_waiting=grants_waiting,
                gateway_lacks_grants=self._gateway_lacks_grants and grants_waiting > 0,
                ratings_waiting=ratings_waiting,
                ratings_applied_at=ratings_applied_at,
                ratings_reached_at=ratings_reached_at,
                unknown_phone_removed_at=unknown_phone,
            )
