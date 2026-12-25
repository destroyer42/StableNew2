"""The folders the app really composes for the Mac pilot let the collector publish. No device."""

from __future__ import annotations

import os
import stat
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.app.runtime_stack import build_mac_pilot_desk
from src.queue.job_model import JobStatus
from src.queue.serial_attempt import (
    AttemptAcknowledgement,
    AttemptConflict,
    AttemptIdentity,
    AttemptState,
)
from src.services import mac_pilot_desk as module
from src.services import serial_attempt_service, serial_pilot
from src.services.mac_pilot_desk import (
    STAGING_NAME,
    LazyPipeline,
    MacPilotDesk,
    StagingHold,
    private_staging_root,
    start_mac_pilot,
)
from src.video import mac_ssh_forward as ssh
from src.video import serial_result_collector
from src.video.serial_result_collector import SerialResultCollector, verify_encoded_video
from src.video.serial_result_contract import PilotResultContract
from tests.app.test_mac_pilot_desk import (
    desk,  # noqa: F401 - pytest fixture
    join,
    prompts,
    render,
    send,
    state,
    turn_on,
)
from tests.video.test_mac_ssh_forward import env  # noqa: F401 - pytest fixture


def contract() -> PilotResultContract:
    identity = AttemptIdentity("job", "attempt_1", "mac_pilot", "a" * 64, "b" * 64, "c" * 64)
    return PilotResultContract(AttemptAcknowledgement(identity, "prompt_1"), "stablenew/pilot")


def link_folder(link: Path, target: Path) -> None:
    """A junction on Windows (no privilege needed), a symlink elsewhere."""
    target.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True
        )
    else:
        link.symlink_to(target, target_is_directory=True)


def slow_clock() -> float:
    """The link's 5 s limit is not under test here: a busy PC must not turn it into a failure."""
    return time.monotonic() / 10


def look(ns, done) -> None:
    """Press Check again until ``done``. A pass that loses its connection leaves the job held."""
    for _ in range(4):
        ns.desk.check_again()
        join(ns)
        if done():
            return


def completed(ns) -> bool:
    return ns.repo.get_job_model(ns.job_id).status == JobStatus.COMPLETED


def plain(text: str) -> bool:
    """Short enough for the window and free of folder paths and stack text."""
    lines = text.splitlines()
    return len(lines) <= 2 and len(text) <= 400 and "\\" not in text and "Traceback" not in text


@pytest.fixture
def composed(desk, tmp_path):  # noqa: F811 - pytest fixture
    """The desk exactly as the app builds it, over the fake Mac."""
    output = tmp_path / "home" / "output"
    output.mkdir(parents=True)
    desk.config.data["output_dir"] = str(output)
    create = desk.desk._pipeline._create
    desk.app = SimpleNamespace(
        job_service=desk.service,
        config_manager=desk.config,
        pipeline_controller=SimpleNamespace(
            _create_runtime_pipeline_runner=lambda **_own: create()
        ),
    )

    def connect(settings):
        return ssh.MacSshForward(settings, spawn=desk.env.spawn, clock=slow_clock)

    def compose():
        desk.desk = build_mac_pilot_desk(desk.app)
        desk.desk._connect = connect
        desk.desk._options = {"receipt_wait_seconds": 0.0, "clock": slow_clock}

    desk.compose, desk.output = compose, output
    compose()
    return desk


def test_composed_roots_are_accepted_by_the_real_collector(composed):
    turn_on(composed)
    pilot = composed.queue.serial_routes.get("mac_pilot")
    collector = SerialResultCollector(
        contract(), staging_root=pilot.staging_root, output_root=pilot.output_root
    )
    assert collector.publication_path.parent == composed.output.resolve()
    assert pilot.staging_root.parent == composed.output.resolve().parent


def test_composed_desk_collects_a_clip_and_leaves_the_old_inner_folder_alone(composed):
    old = composed.output / "mac_pilot_staging" / "serial-old"
    old.mkdir(parents=True)
    (old / "frame.png").write_bytes(b"kept")
    before = (old / "frame.png").stat().st_mtime_ns
    turn_on(composed)
    send(composed)
    render(composed)
    look(composed, lambda: completed(composed))
    assert completed(composed)
    assert len(list(composed.output.glob("serial-*/clip.mp4"))) == 1
    inner = [p.name for p in (composed.output / "mac_pilot_staging").rglob("*")]
    assert sorted(inner) == ["frame.png", "serial-old"]
    assert (old / "frame.png").read_bytes() == b"kept"
    assert (old / "frame.png").stat().st_mtime_ns == before


def test_off_creates_no_folder(composed):
    assert not composed.desk.attach()
    assert not (composed.output.parent / STAGING_NAME).exists()


def test_sibling_is_private_on_the_same_volume_and_reused(tmp_path):
    output = tmp_path / "output"
    output.mkdir()
    staging = private_staging_root(output)
    assert staging == tmp_path / STAGING_NAME and "stablenew" in staging.name
    assert staging.is_dir() and not staging.is_relative_to(output)
    assert staging.stat().st_dev == output.stat().st_dev
    if os.name != "nt":
        assert stat.S_IMODE(staging.stat().st_mode) == 0o700
    (staging / "earlier").mkdir()
    assert private_staging_root(output) == staging
    assert [p.name for p in staging.iterdir()] == ["earlier"]
    assert list(output.iterdir()) == []


def test_an_output_folder_at_the_drive_root_is_refused(tmp_path):
    with pytest.raises(StagingHold, match="top of a drive") as refused:
        private_staging_root(Path(tmp_path.anchor))
    assert plain(str(refused.value))


def test_a_parent_that_cannot_be_written_is_refused(tmp_path, monkeypatch):
    output = tmp_path / "output"
    output.mkdir()

    def denied(self, *args, **kwargs):
        raise PermissionError(13, "Access is denied", str(self))

    monkeypatch.setattr(Path, "mkdir", denied)
    with pytest.raises(StagingHold, match="beside the output folder") as refused:
        private_staging_root(output)
    assert plain(str(refused.value)) and tmp_path.name not in str(refused.value)
    assert list(output.iterdir()) == []


@pytest.mark.parametrize("case", ["link", "file"])
def test_a_staging_path_that_is_a_link_or_a_file_is_refused(tmp_path, case):
    output = tmp_path / "output"
    output.mkdir()
    elsewhere = tmp_path / "elsewhere"
    if case == "link":
        link_folder(tmp_path / STAGING_NAME, elsewhere)
    else:
        (tmp_path / STAGING_NAME).write_bytes(b"")
    with pytest.raises(StagingHold, match=STAGING_NAME) as refused:
        private_staging_root(output)
    assert plain(str(refused.value))
    assert not elsewhere.exists() or not list(elsewhere.iterdir())


def test_another_volume_is_refused(tmp_path, monkeypatch):
    output = tmp_path / "output"
    output.mkdir()
    monkeypatch.setattr(module, "_device", lambda path: path.name)
    with pytest.raises(StagingHold, match="same drive"):
        private_staging_root(output)


def test_a_shared_existing_folder_is_refused(tmp_path, monkeypatch):
    (tmp_path / STAGING_NAME).mkdir()
    (tmp_path / STAGING_NAME).chmod(0o777)
    if os.name == "nt":  # no such bits here: stand in for the answer
        monkeypatch.setattr(module, "_open_to_others", lambda path: True)
    with pytest.raises(StagingHold, match="other users"):
        private_staging_root(tmp_path / "output")


def test_an_open_job_says_why_the_pilot_cannot_start(composed, caplog):
    turn_on(composed)
    send(composed)
    composed.queue.serial_routes.switch("mac_pilot", None)
    staging = composed.output.parent / STAGING_NAME
    staging.rename(staging.with_name("moved"))
    staging.write_bytes(b"")
    restarted = start_mac_pilot(composed.app)
    assert restarted is not None and composed.queue.serial_routes.get("mac_pilot") is None
    shown = restarted.open_job()
    assert composed.job_id in shown and STAGING_NAME in shown and plain(shown)
    with pytest.raises(AttemptConflict, match=STAGING_NAME):
        restarted.check_again()
    assert STAGING_NAME in caplog.text and str(composed.output.parent) not in caplog.text
    # Nothing was given up: the job is still held, and is collected once the folder is right.
    assert state(composed) == AttemptState.ACKNOWLEDGED
    staging.unlink()
    staging.with_name("moved").rename(staging)  # it also holds the picture the job was sent with
    render(composed)
    composed.compose()
    assert composed.desk.attach()
    join(composed)
    if not completed(composed):
        look(composed, lambda: completed(composed))
    assert completed(composed)


@pytest.mark.parametrize(
    ("error", "words"),
    [
        (PermissionError(13, "denied", "private/clip"), "free space"),
        (ValueError("private/clip"), "did not pass"),
        (RuntimeError("private/clip"), "FFmpeg"),
    ],
)
def test_each_refusal_has_its_own_advice_and_never_the_raw_error(error, words):
    line = serial_pilot._collect_refusal(error)
    assert words in line and "Check again" in line and plain(line)
    assert "private/clip" not in line and "denied" not in line


def test_a_refused_collection_says_what_to_do(composed, monkeypatch, caplog):
    turn_on(composed)
    send(composed)
    render(composed)

    def refuse(*_):
        raise PermissionError(13, "denied", "private/clip")

    with monkeypatch.context() as patch:
        patch.setattr(SerialResultCollector, "collect", refuse)
        look(composed, lambda: "free space" in composed.desk.open_job())
    assert state(composed) == AttemptState.RECEIPT_READY
    shown = composed.desk.open_job()
    assert "free space" in shown and plain(shown)
    assert "free space" in caplog.text and "private/clip" not in caplog.text
    assert "free space" in composed.desk.check_again()
    join(composed)
    if not completed(composed):
        look(composed, lambda: completed(composed))
    assert completed(composed)
    assert composed.desk.open_job() == ""


def test_a_job_sent_by_the_old_composition_is_explained_then_collected(composed):
    """The reported fault: staging inside the output folder. The guard still refuses it and now
    says so; after the restart the same job is collected, never sent again."""
    built = composed.desk
    composed.desk = MacPilotDesk(
        composed.service,
        composed.config,
        LazyPipeline(built._pipeline._create),
        built._builder,
        staging_root=composed.output / "mac_pilot_staging",
        output_root=composed.output,
        connect=built._connect,
        receipt_wait_seconds=0.0,
        clock=slow_clock,
    )
    turn_on(composed)
    send(composed)
    assert state(composed) == AttemptState.ACKNOWLEDGED
    shown = composed.desk.open_job()
    assert "output folder" in shown and plain(shown)
    old = sorted((composed.output / "mac_pilot_staging").rglob("*"))
    assert [p.name for p in old if p.is_file()] == ["prepared.png"]
    render(composed)
    composed.queue.serial_routes.switch("mac_pilot", None)
    composed.compose()
    assert composed.desk.attach()
    join(composed)
    if not completed(composed):
        look(composed, lambda: completed(composed))
    assert completed(composed) and prompts(composed) == 1
    assert sorted((composed.output / "mac_pilot_staging").rglob("*")) == old


def test_reopening_publication_without_ffprobe_explains_hold(composed, monkeypatch):
    turn_on(composed)
    send(composed)
    render(composed)

    def defer_history(*_):
        raise AttemptConflict("Simulated interruption before History commit")

    with monkeypatch.context() as patch:
        patch.setattr(serial_attempt_service, "finish_attempt", defer_history)
        look(composed, lambda: any(composed.output.glob("serial-*/clip.mp4")))
    assert len(list(composed.output.glob("serial-*/clip.mp4"))) == 1
    assert state(composed) == AttemptState.RECEIPT_READY
    connections = len(composed.env.spawned)

    with monkeypatch.context() as patch:
        patch.setattr(serial_result_collector, "verify_encoded_video", verify_encoded_video)
        patch.setattr(serial_result_collector, "resolve_ffprobe_executable", lambda: None)
        composed.desk.check_again()
        join(composed)
        assert "FFprobe" in composed.desk.open_job()
        assert state(composed) == AttemptState.RECEIPT_READY
        assert len(composed.env.spawned) == connections

    look(composed, lambda: completed(composed))
    assert completed(composed) and prompts(composed) == 1
    assert len(list(composed.output.glob("serial-*/clip.mp4"))) == 1
    assert len(composed.env.spawned) == connections
