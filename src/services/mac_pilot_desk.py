"""Owner's switchboard for the Mac pilot (VIDEO-ADAPT-150I). Off by default.

Off builds nothing and contacts nothing. The Mac's address, user and key live only in the owner's
settings file outside the repository; StableNew stores that file's path and the approved values.
"""

from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Callable
from dataclasses import fields
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, cast

from src.queue.serial_attempt import IMAGE_TARGET, VIDEO_TARGET, AttemptConflict, AttemptState
from src.queue.serial_attempt_repository import read_attempt
from src.queue.serial_attempt_runtime import RELEASE_BUTTON, SerialRoute
from src.services.serial_pilot import (
    UNREADABLE_QUESTION,
    SerialPilot,
    held_mac_jobs,
    open_mac_jobs,
    release_mac_job,
    unreadable_mac_job,
)
from src.video.mac_ssh_forward import MacSettings, MacSshForward, check
from src.video.serial_mac_forward import MacApproval
from src.video.serial_result_collector import _no_links

if TYPE_CHECKING:
    from src.controller.job_service import JobService
    from src.queue.single_node_runner import SingleNodeJobRunner
    from src.services.mac_image_desk import MacImageDesk
    from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder

logger = logging.getLogger(__name__)

SETTING = "mac_pilot"
IMAGE_SETTING = "mac_image"
_OPEN_JOB = (
    "A Mac job is still open. It can only be collected with the approval values it was queued "
    "with, so they cannot change now. Finish, cancel or release that job first."
)

#: The private folder for unfinished Mac clips. It sits beside the output folder, never in it.
STAGING_NAME = "stablenew-mac-staging"


class UnreadableRecord(AttemptConflict):
    """The release needs a second answer; the text is the question."""


class StagingHold(AttemptConflict):
    """No private staging folder can be used. The text is for the owner and names no full path."""


def _device(path: Path) -> int:
    return path.stat().st_dev


def _open_to_others(path: Path) -> bool:
    """POSIX permission bits. Windows has none; a new folder gets an owner-only list there."""
    return os.name != "nt" and bool(path.stat().st_mode & 0o077)


def private_staging_root(output_root: Path) -> Path:
    """Make or reuse the private folder beside ``output_root``, on its volume. Never falls back."""
    output = output_root.resolve()
    staging = output.parent / STAGING_NAME
    if output == output.parent:
        raise StagingHold(
            "The output folder is the top of a drive, so there is no place beside it for unfinished "
            "Mac clips.\nChoose an output folder inside a folder, then restart StableNew."
        )
    if output.drive.startswith("\\\\"):
        raise StagingHold(
            "The output folder is on a network share, which the Mac pilot cannot use.\n"
            "Choose an output folder on a drive of this PC, then restart StableNew."
        )
    if os.path.normcase(output.name) == STAGING_NAME:
        raise StagingHold(
            f"The output folder has the name '{STAGING_NAME}', which StableNew needs for unfinished "
            "Mac clips.\nChoose another output folder, then restart StableNew."
        )
    try:
        try:
            staging.mkdir(mode=0o700)
        except FileExistsError:
            pass
        try:
            _no_links(staging)
            real = staging.is_dir()
        except ValueError:
            real = False
        if not real:
            raise StagingHold(
                f"'{STAGING_NAME}' beside the output folder is a link or a file, not a real folder.\n"
                "Move it away, then restart StableNew."
            )
        if _open_to_others(staging):
            raise StagingHold(
                f"'{STAGING_NAME}' beside the output folder is open to other users.\n"
                "Make it private to you, then restart StableNew."
            )
        if output.exists() and _device(staging) != _device(output):
            raise StagingHold(
                f"'{STAGING_NAME}' and the output folder are not on the same drive.\n"
                "Choose an output folder that is not a drive of its own, then restart StableNew."
            )
        with tempfile.TemporaryFile(dir=staging):
            pass
    except OSError:
        raise StagingHold(
            f"StableNew cannot make or write the folder '{STAGING_NAME}' beside the output folder.\n"
            "Allow writing there or choose another output folder, then restart StableNew."
        ) from None
    return staging


def parse_approval(text: str) -> MacApproval:
    """The ``name=value`` lines that the check proposes, with the owner's own memory minimum."""
    names = {field.name for field in fields(MacApproval)}
    values: dict[str, Any] = {}
    for line in filter(None, (raw.strip() for raw in text.splitlines())):
        name, _, value = (part.strip() for part in line.partition("="))
        if name not in names or name in values:
            raise ValueError(f"Unexpected or repeated approval line: {name}")
        values[name] = value if name.endswith("sha256") else int(value)
    if set(values) != names:
        raise ValueError(f"Missing approval values: {', '.join(sorted(names - set(values)))}")
    return MacApproval(**values)


class LazyPipeline:
    """The canonical runner, made only when a Mac pilot job runs."""

    def __init__(self, create: Callable[[], Any]) -> None:
        self._create = create

    def run_njr(self, *args: Any, **kwargs: Any) -> Any:
        return self._create().run_njr(*args, **kwargs)


class MacPilotDesk:
    """Every method may block on a file, the database or ssh: never call one on the Tk thread."""

    setting: ClassVar[str] = SETTING
    target: ClassVar[str] = VIDEO_TARGET
    name: ClassVar[str] = "Mac pilot"
    #: The picture controls, shown in the same window. Only the app sets them.
    picture: MacImageDesk | None = None

    def __init__(
        self,
        service: JobService,
        config: Any,
        pipeline: Any,
        builder: VideoWorkflowNjrBuilder,
        *,
        output_root: Path,
        staging_root: Path | None = None,
        connect: Callable[[MacSettings], MacSshForward] = MacSshForward,
        **pilot_options: Any,
    ) -> None:
        self.service = service
        self._config = config
        self._pipeline = pipeline
        self._builder = builder
        # The collector refuses junctions, and the owner's folders may sit behind one.
        # None (the app): the private folder beside the output folder, made only when switched on.
        self._staging = staging_root.resolve() if staging_root is not None else None
        self._output = output_root.resolve()
        self._connect = connect
        self._options = pilot_options
        self._hold = ""  # why a switched-on pilot could not start

    @property
    def _runner(self) -> SingleNodeJobRunner:
        """The live runner (it can be replaced). Serial reads are not on the general protocol."""
        return cast("SingleNodeJobRunner", self.service.runner)

    def stored(self) -> dict[str, Any]:
        raw = self._config.get_setting(self.setting, None)
        data = raw if isinstance(raw, dict) else {}
        return {
            "enabled": data.get("enabled") is True,
            "settings_path": str(data.get("settings_path") or ""),
            "approval": str(data.get("approval") or ""),
        }

    @property
    def _on(self) -> SerialRoute | None:
        """This desk's own route while it is on. The other Mac route is never looked at."""
        return self.service.job_queue.serial_routes.get(self.target)

    def attach(self) -> bool:
        """Build the pilot when the setting is on, and look once at a job left open. Else nothing."""
        stored = self.stored()
        if not stored["enabled"]:
            return False
        queue = self.service.job_queue
        self._hold = ""
        try:
            queue.serial_routes.switch(self.target, self._build(stored))
        except StagingHold as hold:
            self._hold = str(hold)
            raise
        if held_mac_jobs(queue, self.target):  # else the other route's desk reads its own
            self._runner.reconcile_serial()
        queue._notify_state_listeners()
        return True

    def _build(self, values: dict[str, Any]) -> SerialRoute:
        settings = MacSettings.load(values["settings_path"])
        approval = parse_approval(values["approval"])
        if (approval.listener_port, approval.destination_port) != (
            settings.listener_port,
            settings.comfy_port,
        ):
            raise ValueError("The approved ports differ from the Mac settings file")
        return SerialPilot(
            self._pipeline,
            self._builder,
            approval,
            lambda: self._connect(settings),
            self._staging or private_staging_root(self._output),
            self._output,
            enabled=True,
            **self._options,
        )

    def save(self, *, enabled: bool, settings_path: str, approval: str) -> None:
        values = {
            "enabled": enabled is True,
            "settings_path": settings_path.strip(),
            "approval": approval.strip(),
        }
        queue = self.service.job_queue
        if values == self.stored():
            if values["enabled"] and self._on is None:
                self.attach()  # it could not start with the app; same values, so an open job fits
            return
        if open_mac_jobs(queue, self.target):
            raise AttemptConflict(_OPEN_JOB)
        pilot = self._build(values) if values["enabled"] else None
        if not self._config.update_settings({self.setting: values}):
            raise OSError("The settings file could not be saved")
        queue.serial_routes.switch(self.target, pilot)
        self._hold = ""

    def check(self, settings_path: str) -> str:
        """Read-only, and only when the owner asks. Works while the pilot is off (setup)."""
        if open_mac_jobs(self.service.job_queue):
            raise AttemptConflict("A Mac job is open. Use Check again for it instead.")
        settings = MacSettings.load(settings_path.strip())
        lines: list[str] = []
        good = check(settings, out=lines.append, forward=self._connect(settings))
        return "\n".join(["The Mac is ready." if good else "The Mac is NOT ready.", *lines])

    def last_reason(self, job_id: str) -> str:
        """Why the last pass could not collect this job, or why the pilot is not running."""
        pilot = self._on
        text = self._hold if pilot is None else pilot.holds.get(job_id, "")
        return text.replace("\n", " ")

    def open_job(self) -> str:
        """The open job and what holds it, in at most two lines, or an empty string."""
        for job_id in open_mac_jobs(self.service.job_queue, self.target):
            try:
                state = read_attempt(self.service.job_queue.repository, job_id).state.value
            except AttemptConflict:
                state = "waiting in the queue"
            line = f"Open Mac job {job_id}: {state.replace('_', ' ')}"
            reason = self.last_reason(job_id)
            return f"{line}\n{reason}" if reason else line
        return self._hold

    def check_again(self) -> str:
        """Reads only; the queue worker does it. Says so when no read can ever settle the job."""
        queue = self.service.job_queue
        last = ""
        route, held = self._on, held_mac_jobs(queue, self.target)
        for job_id in held:
            last = last or self.last_reason(job_id)
            if route is None:
                if last:
                    raise AttemptConflict(f"The {self.name} is not running.\n{last}")
                raise AttemptConflict(
                    f"The {self.name} is not running, so nobody can ask the Mac. Press Save to start "
                    f"it, or look at ComfyUI on the Mac and press '{RELEASE_BUTTON}'."
                )
            if unreadable_mac_job(queue, job_id):
                raise AttemptConflict(
                    "StableNew cannot read its record of this Mac job, so there is nothing to look up. Look at "
                    f"ComfyUI on the Mac, then press '{RELEASE_BUTTON}'."
                )
            attempt = read_attempt(queue.repository, job_id)
            if attempt.state in (AttemptState.PREPARED, AttemptState.DISPATCH_UNKNOWN):
                if route.busy.locked():
                    raise AttemptConflict("StableNew is sending this job right now. Wait a moment.")
                if route.finds_lost_send:
                    continue  # a read can settle it: the picture helper can look up our own id
                raise AttemptConflict(
                    "The Mac never confirmed this job, so there is no result to look up, and it is "
                    "not sent again. Look at ComfyUI on the Mac, then press "
                    f"'{RELEASE_BUTTON}'."
                )
        if not held or not self._runner.recheck_serial():
            raise AttemptConflict(
                f"There is no open Mac job to look at, or the {self.name} is off."
            )
        thing = "picture" if self.target == IMAGE_TARGET else "clip"
        looking = f"Looking at the Mac again. The job updates by itself when the {thing} is there."
        return f"{looking}\nLast time: {last}" if last else looking

    def release(self, *, confirmed: bool, unreadable: bool = False) -> str:
        """``unreadable``: the owner also answered the second question, for a record nobody can read."""
        held = held_mac_jobs(self.service.job_queue, self.target)
        if not held:
            raise AttemptConflict("No sent Mac job to release. Cancel a waiting one in the queue.")
        for job_id in held:
            damaged = unreadable_mac_job(self.service.job_queue, job_id)
            if damaged and unreadable is not True:
                raise UnreadableRecord(UNREADABLE_QUESTION)
            release_mac_job(self.service.job_queue, job_id, confirmed=confirmed, unreadable=damaged)
        return "Released. The job is recorded as failed, was not sent again, and the queue goes on."


def start_mac_pilot(app: Any) -> MacPilotDesk | None:
    """Once at startup. Never raises; a broken setup leaves the pilot off and any open job held."""
    try:
        from src.app.runtime_stack import build_mac_pilot_desk

        desk: MacPilotDesk = build_mac_pilot_desk(app)
        app.mac_pilot_desk = desk
    except (AttributeError, ImportError, OSError, RuntimeError, TypeError, ValueError):
        logger.exception("Mac pilot settings are unavailable")
        return None
    try:
        desk.attach()
    except (AttemptConflict, OSError, ValueError, TypeError) as exc:
        why = exc if isinstance(exc, StagingHold) else type(exc).__name__
        logger.warning("Mac pilot stays off: %s", why)
    if desk.picture is not None:
        try:
            desk.picture.attach()
        except (AttemptConflict, OSError, ValueError, TypeError) as exc:
            logger.warning("Mac picture route stays off: %s", type(exc).__name__)
    return desk
