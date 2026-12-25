"""The one construction site for the application's queue stack, and a read-only record of it (P3-2A).

``JobRepository``, ``JobQueue``, ``SingleNodeJobRunner`` and ``JobService`` are constructed here and nowhere else in the
running application. The owners that hold their dependencies (``JobExecutionController``, ``PipelineController``) call
these functions at the same point and in the same order they constructed the objects before, so recovery of interrupted
jobs, callback registration and the startup gate do not move.

``RuntimeStack`` is a frozen record of identities. It owns no lifecycle, process, cancellation or pause/auto-run state
and holds no production flag; it exists so one object can state, and verify, which repository, queue, runner and
service make up the stack. Two things stay out of this module on purpose: the full composition-root move into
``build_v2_app`` (a later decision) and any process manager.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.queue.job_database_backup import OFF_DISK_DIR, failed_check_warning
from src.queue.job_model import Job, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.single_node_runner import SingleNodeJobRunner
from src.state.workspace_paths import workspace_paths

if TYPE_CHECKING:
    from src.app.review_gateway_sync import ReviewGatewaySync
    from src.controller.job_execution_controller import JobExecutionController
    from src.controller.job_history_service import JobHistoryService
    from src.controller.job_service import JobService
    from src.queue.serial_attempt_runtime import SerialRecoveryAdapters, SerialRoute


class RuntimeCompositionError(RuntimeError):
    """The runtime stack is inconsistent or could not be assembled; the application fails closed."""


def resolve_job_repository_location() -> str | Path:
    """The one rule for the application repository location.

    ``:memory:`` under pytest (hermetic tests never open the operator's database), otherwise the workspace repository.
    The environment test is temporary compatibility debt (OD-4), kept here so it exists once.
    """

    return ":memory:" if os.environ.get("PYTEST_CURRENT_TEST") else workspace_paths.job_repository()


def _open_application_repository(location: str | Path) -> JobRepository:
    """A database too damaged to open never reaches the background check, so name the newest backup here (AUDIT-02)."""

    try:
        return JobRepository(location)
    except sqlite3.OperationalError:  # locked or unreachable, not damage
        raise
    except sqlite3.DatabaseError as exc:
        logging.getLogger(__name__).critical(
            "%s", failed_check_warning(Path(location), str(exc), OFF_DISK_DIR)
        )
        raise


def build_queue_stack(
    *,
    repository: JobRepository | None = None,
    queue: JobQueue | None = None,
    runner: SingleNodeJobRunner | None = None,
    run_callable: Callable[[Job], dict[str, Any]],
    on_status_change: Callable[[Job, JobStatus], None],
    poll_interval: float,
    serial_recovery: SerialRecoveryAdapters | None = None,
    serial_routes: tuple[SerialRoute, ...] = (),
) -> tuple[JobRepository, JobQueue, SingleNodeJobRunner]:
    """Complete the repository, queue and runner triple, building only what was not supplied.

    Order is repository, then queue (which recovers interrupted jobs on construction), then runner.
    """

    if queue is not None and repository is None:
        repository = queue.repository
    if repository is None:
        repository = _open_application_repository(resolve_job_repository_location())
    # N1b: completed runs in this repository are observed-execution evidence (read-only, off the Tk thread).
    from src.history.observed_execution import install_for_repository

    install_for_repository(repository)
    if queue is None:
        queue = JobQueue(repository=repository)
    from src.queue.serial_attempt_runtime import reconcile_serial_attempts

    if queue.repository is not repository:
        raise RuntimeCompositionError("Recovery requires the queue's authoritative repository")
    if serial_recovery is not None and serial_recovery.enabled and runner is not None:
        raise RuntimeCompositionError("Serial recovery must precede runner construction")
    for route in serial_routes:
        if route.enabled is not True:
            continue
        if runner is not None or serial_recovery is not None:
            raise RuntimeCompositionError("Serial pilot requires a single recovery owner")
        queue.serial_routes.switch(route.target_id, route)
    reconcile_serial_attempts(queue, serial_recovery)
    if runner is None:
        runner = SingleNodeJobRunner(
            queue, run_callable, poll_interval=poll_interval, on_status_change=on_status_change
        )
    if queue.serial_routes:
        runner.reconcile_serial()
    return repository, queue, runner


@dataclass(frozen=True, slots=True, eq=False)
class RuntimeStack:
    """Identities of the one queue stack. Read-only; no behavior beyond ``verify``."""

    repository: JobRepository
    queue: JobQueue
    job_service: JobService
    history_service: JobHistoryService | None
    job_execution_controller: JobExecutionController

    @property
    def runner(self) -> Any:
        """The service's live runner (read through, so a coordinated runner replacement is never stale)."""

        return self.job_service.runner

    @property
    def webui_outage(self) -> Any:
        return getattr(self.job_service, "webui_outage", None)

    @property
    def gpu_loss(self) -> Any:
        return getattr(self.job_service, "gpu_loss", None)

    def verify(self) -> None:
        """Raise ``RuntimeCompositionError`` unless the controller, service, queue and repository agree."""

        service, controller = self.job_service, self.job_execution_controller
        problems = []
        if self.queue.repository is not self.repository:
            problems.append("queue does not project from the stack repository")
        if controller.get_queue() is not self.queue or service.job_queue is not self.queue:
            problems.append("controller and service do not share the stack queue")
        if (
            controller.get_history_store() is not self.repository
            or service.history_store is not self.repository
        ):
            problems.append("controller and service do not share the stack repository")
        runner: Any = controller.get_runner()  # protocol-typed on the service side
        if runner is not service.runner:
            problems.append("controller and service use different runners")
        history = self.history_service
        if history is not None and (
            history._queue is not self.queue or history._history is not self.repository
        ):
            problems.append("history service is not bound to the stack queue and repository")
        if problems:
            raise RuntimeCompositionError("; ".join(problems))


def assemble_runtime_stack(
    job_controller: JobExecutionController,
    job_service: JobService | None,
    history_service: JobHistoryService | None,
) -> RuntimeStack:
    """Record the stack around ``job_controller``, constructing the one ``JobService`` unless one was injected.

    A service built here is verified. An injected service (tests, harnesses) is recorded as given and left untouched:
    stand-ins need not expose every attribute, so ``verify`` is not forced on them.
    """

    repository = job_controller.get_history_store()
    queue = job_controller.get_queue()
    injected = job_service is not None
    if job_service is None:
        from src.controller.job_service import JobService

        runner: Any = job_controller.get_runner()
        job_service = JobService(
            queue,
            runner,
            repository,
            history_service=history_service,
            require_normalized_records=True,
        )
    stack = RuntimeStack(
        repository=repository,  # type: ignore[arg-type]
        queue=queue,
        job_service=job_service,
        history_service=history_service,
        job_execution_controller=job_controller,
    )
    if not injected:
        stack.verify()
    return stack


def _gateway_video_controller(app: Any) -> Any:
    """The application's Video Workflow controller, or ``None`` when it has none or cannot make one."""

    getter = getattr(app, "get_video_workflow_controller", None)
    if not callable(getter):
        return None
    try:
        return getter()
    except Exception as error:  # noqa: BLE001 - phone harvest is then refused; the sync still runs
        logging.getLogger(__name__).warning(
            "Phone harvest is unavailable (%s)", type(error).__name__
        )
        return None


def _gateway_actions(app: Any, ledger: Any, root: Path, records: Path) -> Any:
    """RG-140 phone actions over the running application, or ``None`` when it has no job repository."""

    from src.app.phone_control.plan import ControlContext
    from src.app.review_gateway_actions import AppActionCompiler, GatewayActions, admission_claim
    from src.app.site_media_files import SiteOutputError
    from src.app.site_phone_admission import admit_phone_records
    from src.app.site_phone_preview_host import PhonePreviewHost
    from src.app.site_phone_queue import PhoneQueueView, gateway_owner
    from src.controller.app_controller_services.pack_model_batch_service import batch_identity
    from src.controller.submission_policy_v26 import SubmissionPolicy
    from src.queue.job_model import JobPriority
    from src.review.review_lineage import repository_of

    repository = repository_of(app)
    if repository is None:
        return None

    def admit(owner: str, receipt: str, compiled: Any, warnings: Any, runs_next: bool) -> list[str]:
        jobs = app.job_service  # read through: it may be replaced
        view = PhoneQueueView(repository, jobs)

        def admit_records(records: Any) -> list[str]:
            return admit_phone_records(
                jobs,
                view,
                owner,
                receipt,
                compiled.kind,
                tuple(records),
                warnings,
                reprocess=compiled.reprocess,
                # D8 first step: touch-ups run after the current job, ahead of NORMAL work (the existing priority).
                policy=SubmissionPolicy(
                    priority=JobPriority.HIGH if runs_next else JobPriority.NORMAL
                ),
                claim=admission_claim(compiled),
                provenance=compiled.provenance,
                submit=compiled.submit,
            )

        if compiled.build is None:
            return admit_records(compiled.records)
        # V1-6: building a Storyboard take writes it, so a request already admitted is answered first.
        existing = view.receipt(owner, receipt)
        if existing["state"] == "admitted":
            return list(existing["job_ids"])
        if jobs.queue.is_dispatch_fenced():
            raise SiteOutputError("app_shutting_down")
        return list(compiled.build(admit_records))

    def admitted(owner: str, receipt: str) -> list[str]:
        found = PhoneQueueView(repository, app.job_service).receipt(owner, receipt)
        return list(found["job_ids"]) if found["state"] == "admitted" else []

    host = PhonePreviewHost(app, repository, records)
    context = ControlContext(
        app,
        host,
        repository,
        root,
        records,
        ledger,
        # PHONE-MOTION: resolved here, on the composing (Tk) thread; the sync thread never creates it.
        video=_gateway_video_controller(app),
        batch_of_job=_gateway_batch_of_job(app, batch_identity),
    )
    compiler = AppActionCompiler(
        host,
        repository,
        root,
        context=context,
    )

    def admission_gate(token: str) -> Any:
        # IDLE-GPU-100 IG-1: idle-batch (LOW) jobs wait while this request is compiled and admitted (30 s bound).
        queue = getattr(getattr(app, "job_service", None), "job_queue", None)
        gate = getattr(queue, "priority_admission", None)
        return gate(token) if callable(gate) else nullcontext()

    def suggestion_applied(suggestion_id: str) -> None:
        assist = getattr(app, "ai_assist", None)
        if assist is not None:
            assist.record_phone_apply(suggestion_id)

    return GatewayActions(
        ledger,
        compiler,
        admit,
        owner_of=gateway_owner,
        admitted=admitted,
        context=context,
        admission_gate=admission_gate,
        suggestion_applied=suggestion_applied,
    )


def _gateway_catalog(app: Any, ledger: Any, records: Path) -> Any:
    """RG-160: what the phone may choose, read from the running application (``None`` without a repository)."""

    from src.app.review_gateway_catalog import ChoiceCatalog
    from src.app.site_phone_preview_host import PhonePreviewHost
    from src.app.site_phone_video import gateway_video_label
    from src.image_backends.model_policy_warnings import shown_warning_for
    from src.review.review_lineage import repository_of

    repository = repository_of(app)
    if repository is None:
        return None
    host = PhonePreviewHost(app, repository, records)
    return ChoiceCatalog(
        ledger,
        models=host.gateway_models,
        warning_of=shown_warning_for,
        video=gateway_video_label,
        samplers=host.gateway_samplers,
    )


def _gateway_sections(app: Any, catalog: Any, root: Path, records: Path, ledger: Any) -> Any:
    """PHONE-CONTROL: the catalog sections the phone reads (``None`` without a repository)."""

    from src.app.phone_control.plan import ControlContext
    from src.app.phone_control.sections import SectionPublisher, section_sources
    from src.app.site_phone_preview_host import PhonePreviewHost
    from src.review.review_lineage import repository_of

    repository = repository_of(app)
    if repository is None or catalog is None:
        return None
    host = PhonePreviewHost(app, repository, records)
    context = ControlContext(
        app, host, repository, root, records, ledger, video=_gateway_video_controller(app)
    )
    try:  # LEARNED-2: the PC's Suggestions pane shows the same proven start pictures as the phone
        from src.app.phone_control import learning_start

        finder = learning_start.line_provider(context)
        app.learned_start_lines = finder
        app.learned_starts = (
            finder  # the phone's loop and the PC's loop both hide a model card it cannot test
        )
        from src.app.phone_control.learning_test_pc import PcTester

        app.learned_tester = PcTester(context, finder)  # LEARNED-3: the pane's Test it
    except AttributeError:
        pass
    return SectionPublisher(section_sources(context, catalog.sampler_names))


def _gateway_lane_sections(app: Any, ledger: Any, lanes: Any, root: Path, records: Path) -> Any:
    """REVIEW-LANES: the review_lists and lanes sections (published only to a gateway that takes them)."""

    from src.app.review_gateway_lanes import (
        LaneSections,
        LedgerLaneFacts,
        job_outputs_reader,
        lane_section_sources,
    )
    from src.review.review_lineage import repository_of
    from src.review.review_lists import load_review_lists

    facts = LedgerLaneFacts(ledger, root, job_outputs_reader(lambda: repository_of(app)))
    facts.can_harvest = _gateway_video_controller(app) is not None  # PHONE-MOTION
    facts.can_frame = (
        repository_of(app) is not None
    )  # CLIP-REVIEW CR-4: the phone actions need the repository
    return LaneSections(lane_section_sources(lanes, records, facts, load_review_lists), facts)


def _gateway_batch_of_job(app: Any, identity: Any) -> Any:
    """LEARN-JOIN: the batch stamped on a phone decision, read when it is applied (``None`` without a repository)."""

    from src.review.review_lineage import batch_of_job_reader, repository_of

    def read(job_id: str) -> Any:
        repository = repository_of(app)
        return batch_of_job_reader(repository, identity)(job_id) if repository is not None else None

    return read


def _gateway_job_of_clip(app: Any) -> Any:
    """DATA-HOLES: the job that made a clip a phone decision is about (the repository when there is one)."""

    from src.review.clip_job import clip_decision_job
    from src.review.review_lineage import repository_of

    return lambda path: clip_decision_job(path, repository=repository_of(app))


def _gateway_take_marker(app: Any, root: Path) -> Any:
    """PHONE-AGAIN-TAKES-2: ``path -> setter of the mark of the Storyboard take that clip is`` (``None``: no take)."""

    from src.app.site_phone_continue import phone_storyboard_service, published_clip_job
    from src.controller.take_again import mark_take, take_of_job
    from src.review.review_lineage import repository_of

    def marker(path: Path) -> Any:
        repository = repository_of(app)
        service = phone_storyboard_service(repository, root, lambda: app.job_service)
        job = published_clip_job(service.job_repository(), path)
        if take_of_job(service, job) is None:
            return None
        return lambda mark: mark_take(service, job, mark)

    return marker


def _gateway_video_of_job(app: Any) -> Any:
    """CLIP-REVIEW: the engine and workflow of the job that made a rated clip."""

    from src.review.clip_review import video_of_job_reader
    from src.review.review_lineage import repository_of

    return video_of_job_reader(lambda: repository_of(app))


def _runner_busy(app: Any) -> bool:
    """A job runs on any computer. Updates and restarts wait for all of them (FARM-2A)."""
    runner = getattr(getattr(app, "job_service", None), "runner", None)  # may be replaced
    running = getattr(runner, "running_jobs", None)
    return bool(callable(running) and running())


def build_review_gateway_sync(
    app: Any,
    *,
    state_dir: Path | None = None,
    records_path: Path | None = None,
    settings_store: Any = None,
    transport_factory: Any = None,
) -> ReviewGatewaySync:
    """Compose the phone review gateway sync worker (RG-120) around the running application; nothing starts here.

    The worker reads the Output Library index (never the job database) and writes review evidence and archive moves
    through the native services. Phone actions (RG-140) from a device with the ``queue`` grant are compiled by the
    existing Preview and follow-up compilers and admitted only through ``admit_phone_records`` into
    ``JobService.submit_njrs``; without a job repository they are refused. ``app`` is the application controller;
    Discard refuses (fails closed) when its job queue is unreadable.
    """

    from src.app.review_gateway_apply import RecordApplier
    from src.app.review_gateway_clip_groups import clip_group_reader
    from src.app.review_gateway_motions import MotionMediaSync, library_of
    from src.app.review_gateway_origin import job_input_reader
    from src.app.review_gateway_publish import (
        GatewayPublisher,
        job_batch_reader,
        job_info_reader,
    )
    from src.app.review_gateway_ratings import RatingTaskSync
    from src.app.review_gateway_sources import job_stage_reader
    from src.app.review_gateway_store import GatewaySettingsStore, SyncLedger
    from src.app.review_gateway_sync import ReviewGatewaySync as Sync
    from src.app.site_media_files import SiteOutputError
    from src.app.site_output_library import OutputLibrary
    from src.controller.app_controller_services.pack_model_batch_service import batch_identity
    from src.learning.learning_paths import get_learning_records_path
    from src.review.archive import active_input_paths, configured_output_root, job_queue_of
    from src.review.review_lineage import repository_of
    from src.video.storyboard_import import recorded_output_paths

    root = configured_output_root(getattr(app, "_config_manager", None))
    try:
        root = root.resolve(strict=True)
    except OSError:
        pass  # publishing waits until the Output folder exists; decisions then resolve nothing
    ledger = SyncLedger(state_dir / "ledger.sqlite3" if state_dir is not None else None)
    store = settings_store or GatewaySettingsStore(
        state_dir / "settings.dpapi" if state_dir is not None else None
    )
    queue = job_queue_of(app)

    def unreadable() -> set[str]:
        raise RuntimeError("the job queue is not reachable")

    active = (lambda: active_input_paths(queue)) if queue is not None else unreadable
    records = records_path or get_learning_records_path(create_parent=False)
    applier = RecordApplier(
        ledger,
        root,
        records,
        active_inputs=active,
        actions=_gateway_actions(app, ledger, root, records),
        batch_of_job=_gateway_batch_of_job(app, batch_identity),
        job_of_clip=_gateway_job_of_clip(app),
        video_of_job=_gateway_video_of_job(app),
        take_marker=_gateway_take_marker(app, root),
    )

    def busy() -> bool:
        return _runner_busy(app)

    owner: list[Sync] = []

    def require_active() -> None:
        if owner and owner[0].stopping:
            raise SiteOutputError("output_folder_not_shared")

    def publisher() -> GatewayPublisher | None:
        if not root.is_dir():
            return None
        library = OutputLibrary(
            root, "review-gateway", require_active, preview_idle=lambda: not busy()
        )
        repository = repository_of(app)
        # N5: the inbox groups an image by the named batch its job was queued in (read-only snapshot lookup).
        batch_of = job_batch_reader(repository, batch_identity) if repository is not None else None
        # PHONE-FAST: and shows an output beside the input image its job started from.
        input_of = job_input_reader(repository) if repository is not None else None
        # NAME-INFO: and says how each output was made ("More info").
        info_of = job_info_reader(repository, batch_identity)
        # REVIEW-LANES: and pairs a job's stage versions of one picture (read-only snapshot lookup).
        stage_of = job_stage_reader(repository) if repository is not None else None
        # CLIP-REVIEW CR-3: and a clip's variants (a phone variants batch, or its re-run family), looked up by id.
        clip_group_of = (
            clip_group_reader(repository, batch_identity) if repository is not None else None
        )
        return GatewayPublisher(
            library,
            ledger,
            batch_of=batch_of,
            input_of=input_of,
            info_of=info_of,
            stage_of=stage_of,
            clip_group_of=clip_group_of,
        )

    extra = {"transport_factory": transport_factory} if transport_factory is not None else {}
    catalog = _gateway_catalog(app, ledger, records)
    sync = Sync(
        settings_store=store,
        ledger=ledger,
        publisher_factory=publisher,
        applier=applier,
        busy=busy,
        catalog=catalog,
        sections=_gateway_sections(app, catalog, root, records, ledger),
        lane_sections=_gateway_lane_sections(app, ledger, applier.lanes, root, records),
        **extra,
    )
    owner.append(sync)
    # RG-170: sittings registered beside the ledger are published to the phone; submitted ratings come back.
    # LEARNING-DAILY-TEN: and once a day the sync worker makes one of about ten recent pictures.
    from src.app.daily_ten_source import daily_ten_of, prepare_for

    rating_folder = ledger.path.parent / "rating_tasks"
    daily = daily_ten_of(app, folder=rating_folder, records=records)
    sync.attach_rating_tasks(RatingTaskSync(rating_folder, ledger, prepare=prepare_for(daily)))
    # REWORK-FAILED-STUCK: a rework that failed or was cancelled gives its picture back, undecided.
    from src.app.review_gateway_rework_ends import ReworkEnds
    from src.queue.failure_triage import triage_failure

    def failure_label(entry: Any) -> str:
        return triage_failure(
            error_message=entry.error_message,
            envelope=entry.error_envelope,
            result=entry.result if isinstance(entry.result, dict) else None,
        ).label

    sync.attach_rework_ends(
        ReworkEnds(ledger, applier.lanes, lambda: repository_of(app), failure_label)
    )
    # PHONE-MOTION PM-2: the Motion Library's movements and their previews, through the one Video Workflow controller
    # (resolved here, on the composing thread; a store of its own would lose the desktop's changes).
    sync.attach_motion_media(
        MotionMediaSync(
            ledger.path.parent / "motion_previews", library_of(_gateway_video_controller(app))
        )
    )
    # PHONE-FAST: a finished job's outputs reach the phone without waiting for the busy-queue rate.
    # VIDEO-INDEX-LIVE: the handler names the files the job's result records, so its movie is probed (on the Output
    # index thread) while the next job runs. It reads only the in-memory result: nothing here touches a file.
    jobs = getattr(app, "job_service", None)
    register = getattr(jobs, "register_completion_handler", None)
    if callable(register):

        def completed(job: Any, _result: Any) -> None:
            sync.notify_job_completed(recorded_output_paths(getattr(job, "result", None)))

        register(completed)
    if app is not None:
        app.review_gateway_sync = (
            sync  # TO-RATE-FLOW: the PC's "nothing to rate" says when it is out of touch
        )
    return sync


def build_live_update_service(
    app: Any,
    *,
    state_dir: Path | None = None,
    repo_root: Path | None = None,
    launch_updater: Callable[[Any], None] | None = None,
) -> Any:
    """Compose the live update service (LAUNCH-UPDATE-1) around the running application; nothing starts here.

    The checkout is the one this process runs from. The preflight compares ``origin`` with the expected repository,
    asks GitHub whether it signed the target commit (SAFE-UPDATE; desktop and phone requests alike) and runs the
    launcher's read-only environment check with this interpreter. The only queue effect is the in-memory
    update hold; the busy probe counts the runner's current job and any RUNNING job in the queue. Without a queue that
    supports the hold the service refuses every update (``queue_unavailable``).
    """

    import sys

    from src.app import live_update as lu
    from src.app.live_update_service import LiveUpdateService
    from src.review.archive import job_queue_of

    root = repo_root or lu.REPO_ROOT
    git = lu.subprocess_git(root)
    env_check = lu.environment_check(
        root,
        python=Path(sys.executable),
        read_file=lambda sha, path: lu.read_target_file(git, sha, path),
    )

    signature_check = lu.github_signature_check()

    def preflight(expected_sha: str | None) -> lu.Preflight:
        return lu.preflight(
            git,
            expected_sha=expected_sha,
            expected_origin=lu.EXPECTED_ORIGIN,
            env_check=env_check,
            signature_check=signature_check,
        )

    queue = job_queue_of(app)

    def busy() -> bool:
        if _runner_busy(app):
            return True
        lister = getattr(queue, "list_jobs", None)
        return bool(callable(lister) and lister(status_filter=JobStatus.RUNNING))

    hold = queue if callable(getattr(queue, "hold_dispatch_for_update", None)) else None
    return LiveUpdateService(
        store=lu.LiveUpdateStore(state_dir or lu.default_state_dir()),
        preflight=preflight,
        queue=hold,
        busy=busy,
        launch_updater=launch_updater or lu.launch_updater_process,
        repo_root=root,
        pid=os.getpid(),
    )


def build_remote_update(app: Any, service: Any, *, spawn: Callable[..., None] | None = None) -> Any:
    """Compose the phone side of a live update (LAUNCH-UPDATE-2) around a ``LiveUpdateService``; nothing starts here.

    The status probe reads the same checkout as the service, under the service's Git lock. The queue view is counts
    only: idle, running, paused or held (runtime admission), and how many jobs wait.
    """

    from src.app import live_update as lu
    from src.app.live_update_remote import CheckoutProbe, RemoteUpdate
    from src.review.archive import job_queue_of

    queue = job_queue_of(app)

    def queue_state() -> tuple[str, int]:
        if queue is None:
            return "unknown", 0
        queued = len(queue.list_jobs(status_filter=JobStatus.QUEUED))
        if _runner_busy(app) or queue.list_jobs(status_filter=JobStatus.RUNNING):
            return "running", queued
        paused = getattr(queue, "is_paused", None)
        if callable(paused) and paused():
            return "paused", queued
        held = getattr(queue, "is_admission_held", None)
        return ("held" if callable(held) and held() is True else "idle"), queued

    from src.app.phone_runs import build_run_watch

    runs = build_run_watch(app, queue, service.store.directory)
    if spawn is None:
        probe = CheckoutProbe(lu.subprocess_git(service.repo_root), git_lock=service.git_lock)
        return RemoteUpdate(service, checkout=probe, queue_state=queue_state, runs=runs)
    probe = CheckoutProbe(
        lu.subprocess_git(service.repo_root), git_lock=service.git_lock, spawn=spawn
    )
    return RemoteUpdate(service, checkout=probe, queue_state=queue_state, spawn=spawn, runs=runs)


#: Per-user setting that turns the idle-batch inbox on (IDLE-GPU-100 IG-3). Off unless it is exactly ``True``.
BATCH_INBOX_SETTING = "batch_inbox_enabled"
#: Per-user setting: the absolute folders a batch may name sources in. Absent: the output root only.
BATCH_INBOX_ROOTS_SETTING = "batch_inbox_source_roots"


def _setting(manager: Any, key: str) -> Any:
    getter = getattr(manager, "get_setting", None)
    if not callable(getter):
        return None
    try:
        return getter(key, None)
    except Exception:  # noqa: BLE001 - an unreadable setting is an absent one
        logging.getLogger(__name__).warning("Setting %s is unreadable", key, exc_info=True)
        return None


def batch_inbox_enabled(config_manager: Any) -> bool:
    return _setting(config_manager, BATCH_INBOX_SETTING) is True


def build_batch_inbox_service(
    app: Any,
    *,
    config_manager: Any,
    inbox_root: Path | None = None,
    rating_folder: Path | None = None,
) -> Any:
    """Compose the idle-batch inbox service (IG-3) around the running application, or ``None``; nothing starts here.

    With the per-user setting off (the default) this returns ``None`` before importing or building anything, so the
    stack is exactly what it is without the inbox. When on, batches are planned by the surfaces' own builders and
    admitted only through ``JobService.submit_njrs`` at ``LOW`` priority. Nothing here contacts a backend or downloads.
    """

    if not batch_inbox_enabled(config_manager):
        return None
    jobs = getattr(app, "job_service", None)
    if jobs is None:
        return None
    from src.app.batch_inbox.continuation import ClipContinuer
    from src.app.batch_inbox.planning import (
        EvalSuiteRunPlanner,
        ImageRecipePlanner,
        VideoWorkflowPlanner,
        workflow_asset_kinds,
    )
    from src.app.batch_inbox.schema import (
        INTENT_EVAL_SUITE_RUN,
        INTENT_IMAGE_RECIPE,
        INTENT_VIDEO_WORKFLOW,
    )
    from src.app.batch_inbox.service import BatchInboxService
    from src.app.batch_inbox.store import InboxStore, default_inbox_root
    from src.app.site_phone_continue import phone_storyboard_service
    from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
    from src.generation_profiles.contract import KIND_CUSTOM, ProfileRef
    from src.generation_profiles.startup import available_model_names
    from src.review.archive import configured_output_root
    from src.utils.atomic_io import atomic_write_json
    from src.video.video_eval_run import EVAL_OUTPUT_FOLDER, RUN_MANIFEST_NAME, build_run_manifest
    from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder

    output_root = configured_output_root(config_manager)
    stored_roots = _setting(config_manager, BATCH_INBOX_ROOTS_SETTING)
    if isinstance(stored_roots, list) and all(isinstance(item, str) for item in stored_roots):
        source_roots: tuple[str, ...] = tuple(stored_roots)
    else:
        source_roots = (str(output_root),)

    def model_folders(spec: Any) -> Any:
        from src.video.comfy_process_manager import build_default_comfy_process_config
        from src.video.workflow_asset_integrity import model_folders as comfy_model_folders

        config = build_default_comfy_process_config(config_manager)
        if config is None:
            return None  # no local Comfy configured: the check cannot be made here
        return comfy_model_folders(
            tuple(config.command or ()), config.working_dir, extra_kinds=workflow_asset_kinds(spec)
        )

    def plan_suite(suite: Any) -> Any:
        return app.get_video_workflow_controller().plan_eval_suite(suite)

    def write_manifest(plan: Any, job_ids: tuple[str, ...]) -> None:
        path = output_root / EVAL_OUTPUT_FOLDER / plan.run_id / RUN_MANIFEST_NAME
        if path.exists():
            return  # the same run id after a restart: the manifest is already written
        manifest = build_run_manifest(plan)
        for entry, job_id in zip(manifest["jobs"], job_ids, strict=True):
            entry["job_id"] = job_id  # the inbox ids the jobs are admitted under
        atomic_write_json(path, manifest, indent=2, sort_keys=True)

    def find_profile(recipe: str, revision: int) -> Any:
        return app.generation_profiles.service.store.load(ProfileRef(KIND_CUSTOM, recipe, revision))

    def offered_models() -> Any:
        return available_model_names(getattr(getattr(app, "app_state", None), "resources", None))

    stats = getattr(app, "duration_stats_service", None)
    estimate = None
    if stats is not None:

        def estimate(record: Any) -> Any:
            return stats.get_estimate_for_chain(tuple(record.stage_chain_labels))

    builder = VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(),
        output_dir_provider=lambda: str(output_root),
    )

    def storyboards() -> Any:
        return phone_storyboard_service(
            getattr(jobs, "history_store", None), output_root, lambda: jobs
        )

    planners: dict[str, Any] = {
        INTENT_VIDEO_WORKFLOW: VideoWorkflowPlanner(
            builder,
            model_folders=model_folders,
            continuer=ClipContinuer(storyboards, output_root=output_root),
        ),
        INTENT_EVAL_SUITE_RUN: EvalSuiteRunPlanner(plan_suite, manifest_sink=write_manifest),
        INTENT_IMAGE_RECIPE: ImageRecipePlanner(
            find_profile, offered_models, output_dir=lambda: str(output_root)
        ),
    }
    root = inbox_root or default_inbox_root()
    on_done, on_pass = _batch_sittings(app, rating_folder, root)
    return BatchInboxService(
        InboxStore(root),
        jobs,
        planners,
        source_roots=source_roots,
        estimate=estimate,
        on_done=on_done,
        on_pass=on_pass,
    )


def _batch_sittings(app: Any, rating_folder: Path | None, inbox_root: Path) -> Any:
    """IG-5/IG-7: ``(on_done, on_pass)``: register a finished batch's To Rate sitting, then hand over its verdict."""

    from src.app.batch_inbox.outcome import OUTCOME_FOLDER, BatchOutcomes, app_commit
    from src.app.batch_inbox.rating_sitting import BatchRatingSittings
    from src.app.review_gateway_lanes import job_outputs_reader
    from src.review.review_lanes import default_index_path
    from src.review.review_lineage import repository_of

    def folder() -> Path | None:
        if rating_folder is not None:
            return rating_folder
        try:
            return default_index_path().parent / "rating_tasks"
        except OSError:
            return None  # no local application data: no sitting is registered

    sittings = BatchRatingSittings(folder, job_outputs_reader(lambda: repository_of(app)))

    def job_entry(job_id: str) -> Any:
        repository = repository_of(app)
        return None if repository is None else repository.get_job(job_id)

    outcomes = BatchOutcomes(
        inbox_root / OUTCOME_FOLDER,
        folder,
        job_entry,
        commit=app_commit(Path(__file__).resolve().parents[2]),
    )

    def on_done(batch: Any, job_ids: Any) -> None:
        outcomes.finished(batch, job_ids, sittings(batch, job_ids))

    return on_done, outcomes.collect


def build_mac_pilot_desk(app: Any) -> Any:
    """The owner's Mac pilot switchboard (VIDEO-ADAPT-150I). Contacts nothing."""

    from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
    from src.review.archive import configured_output_root
    from src.services.mac_pilot_desk import LazyPipeline, MacPilotDesk
    from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder

    config = getattr(app, "config_manager", None) or getattr(app, "_config_manager", None)
    if config is None:
        from src.utils.config import ConfigManager

        config = ConfigManager()
    output_root = Path(configured_output_root(config)).absolute()
    # The Mac's own pipeline runner, never the PC job's: with two slots both can be at work.
    own_runner = partial(app.pipeline_controller._create_runtime_pipeline_runner, own=True)
    desk = MacPilotDesk(
        app.job_service,
        config,
        LazyPipeline(own_runner),
        VideoWorkflowNjrBuilder(
            workflow_registry=DefaultWorkflowRegistryPort(),
            output_dir_provider=lambda: str(output_root),
        ),
        output_root=output_root,
    )
    from src.services.mac_image_desk import LazyRunner, MacImageDesk

    desk.picture = MacImageDesk(
        app.job_service,
        config,
        LazyRunner(own_runner),
        # What the owner sees in the Preview panel, untouched. Reading it compiles nothing.
        shown=lambda: list(getattr(getattr(app, "app_state", None), "preview_jobs", None) or []),
    )
    return desk


def start_batch_inbox(app: Any, *, config_manager: Any = None) -> Any:
    """Start the idle-batch inbox when its per-user setting is on; ``None`` (and nothing started) when it is off.

    Called once at startup, after the stack is built. Failures are logged and leave the app running without it.
    """

    log = logging.getLogger(__name__)
    try:
        manager = (
            config_manager
            or getattr(app, "config_manager", None)
            or getattr(app, "_config_manager", None)
        )
        if manager is None:
            from src.utils.config import ConfigManager

            manager = ConfigManager()
        service = build_batch_inbox_service(app, config_manager=manager)
        if service is None:
            return None
        from src.queue.resource_peaks import ResourcePeakObserver

        runner = getattr(getattr(app, "job_service", None), "runner", None)
        bind = getattr(runner, "set_resource_observer", None)
        if callable(bind):
            # Observation only: peak VRAM/RAM is recorded on each job's result, never acted on.
            bind(ResourcePeakObserver())
        record_commit = getattr(runner, "set_app_commit", None)
        if callable(record_commit):
            from src.app.batch_inbox.outcome import app_commit

            record_commit(app_commit(Path(__file__).resolve().parents[2]))
        service.start()
        from src.controller.app_controller_services.batch_inbox_actions import (
            BatchInboxPanelCommands,
        )

        # The Queue panel's batch rows and commands (IG-4) find the inbox here; with the setting off there is none.
        app.batch_inbox_panel = BatchInboxPanelCommands(app, service)
        log.info("Idle-batch inbox started at %s", service.store.root)
        return service
    except Exception:  # noqa: BLE001 - the inbox is optional; the app must still start
        log.exception("The idle-batch inbox is unavailable")
        return None
