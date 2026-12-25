"""150I. The owner's Mac switchboard end to end over MacSshForward and the fake ssh. No device."""

from __future__ import annotations

import time
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest

from src.app.runtime_stack import build_queue_stack
from src.controller.app_controller_services.dispatch_hold_status import describe_dispatch_hold
from src.controller.app_controller_services.stopping_display import StoppingDisplay
from src.controller.job_service import JobService
from src.controller.pipeline_controller_services import queue_commands
from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.pipeline.pipeline_runner import PipelineRunner
from src.queue.job_model import JobStatus
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import AttemptConflict, AttemptState
from src.queue.serial_attempt_repository import read_attempt
from src.services.mac_pilot_desk import LazyPipeline, MacPilotDesk, parse_approval, start_mac_pilot
from src.utils.atomic_io import atomic_write_bytes
from src.video import mac_ssh_forward as ssh
from src.video.serial_mac_forward import MacLinkHold
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from tests.helpers.serial_pilot import pilot_job
from tests.video.test_mac_ssh_forward import approval as pins
from tests.video.test_mac_ssh_forward import (
    env,  # noqa: F401 - pytest fixture
    observe,
)
from tests.video.test_serial_result_collector import png
from tools.mac_node import stablenew_mac_node as node

BUSY = {
    "sysctl": "4\n",
    "vm_stat": "Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free: 1.\n",
    "ps": "/Applications/Ollama.app/Contents/MacOS/ollama\n",
}


class Config:
    def __init__(self):
        self.data = {}

    def get_setting(self, key, default=None):
        return self.data.get(key, default)

    def update_settings(self, updates):
        self.data.update(updates)
        return True


def answer_limit(monkeypatch, seconds):
    for module in ("serial_mac_forward", "serial_mac_link", "mac_ssh_forward"):
        monkeypatch.setattr(f"src.video.{module}.OBSERVATION_SECONDS", seconds)


@pytest.fixture
def desk(env, tmp_path, monkeypatch):  # noqa: F811 - pytest fixture
    # Every fake SSH connection starts a Python process, which a loaded machine does not always do within the app's
    # 5 s. Only a limit against hanging here; the test of the limit itself puts the 5 s back.
    answer_limit(monkeypatch, 60.0)
    monkeypatch.setattr(
        "src.video.frames_out.export_image_sequence_video",
        lambda **kw: atomic_write_bytes(kw["output_path"], b"synthetic encoder evidence"),
    )
    monkeypatch.setattr("src.video.serial_result_collector.verify_encoded_video", lambda *_: None)
    with env.new() as link:
        approved = pins(observe(link)[1])
    monkeypatch.setattr(ssh.MacSettings, "load", classmethod(lambda cls, path: env.settings))
    output = tmp_path / "output"
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(), output_dir_provider=lambda: str(output)
    )
    ns = SimpleNamespace(env=env, config=Config(), links=[], opened=[])
    ns.text = "\n".join(f"{k}={v}" for k, v in asdict(approved).items())

    def connect(settings):
        ns.links.append(ssh.MacSshForward(settings, spawn=env.spawn))
        return ns.links[-1]

    def start():
        repo = JobRepository(tmp_path / "jobs.sqlite")
        _, queue, runner = build_queue_stack(
            repository=repo,
            run_callable=lambda job: {"success": True},
            on_status_change=lambda *_: None,
            poll_interval=0.02,
        )
        ns.opened.append((repo, runner))
        ns.repo, ns.queue, ns.runner = repo, queue, runner
        ns.service = JobService(queue, runner, repo, require_normalized_records=True)
        ns.desk = MacPilotDesk(
            ns.service,
            ns.config,
            LazyPipeline(lambda: object.__new__(PipelineRunner)),
            builder,
            staging_root=tmp_path / "private",
            output_root=output,
            connect=connect,
            receipt_wait_seconds=0.0,
        )
        ns.desk.attach()

    ns.start = start
    start()
    env.spawned.clear()
    yield ns
    for repo, runner in reversed(ns.opened):
        runner.stop()
        repo.close()


def join(ns):
    for thread in ns.runner.active_worker_threads():
        thread.join(30)
    assert ns.runner.is_quiescent()


def turn_on(ns):
    ns.desk.save(enabled=True, settings_path="mac.json", approval=ns.text)


def send(ns):
    pilot = ns.queue.serial_routes.get("mac_pilot")
    preview = pilot.preview()
    (ns.job_id,) = pilot.queue_preview(ns.service, preview, confirmed=True)
    assert ns.service.run_next_now()
    join(ns)
    return preview


def render(ns):
    """ComfyUI on the Mac finished the clip."""
    (item,) = ns.env.comfy["pending"]
    ns.env.comfy["pending"].clear()
    prefix = item[2]["11"]["inputs"]["filename_prefix"]
    folder, _, stem = prefix.rpartition("/")
    target = ns.env.root / "output" / folder
    target.mkdir(parents=True, exist_ok=True)
    names = [f"{stem}_{i:05d}_.png" for i in range(1, 18)]
    for name in names:
        (target / name).write_bytes(png())
    images = [{"type": "output", "filename": n, "subfolder": folder} for n in names]
    ns.env.comfy["history"][item[1]] = {
        "prompt": item,
        "outputs": {"11": {"images": images}},
        "status": {"status_str": "success", "completed": True, "messages": []},
    }


def state(ns):
    return read_attempt(ns.repo, ns.job_id).state


def closed(ns):
    return all(link._proc is None for link in ns.links) and all(
        proc.poll() is not None for proc in ns.env.procs
    )


def prompts(ns):
    return ns.env.comfy["posts"].count("/prompt")


def test_off_builds_and_contacts_nothing(desk):
    assert (
        desk.queue.serial_routes.get("mac_pilot") is None
        and not desk.links
        and not desk.env.spawned
    )
    assert desk.desk.open_job() == ""
    with pytest.raises(AttemptConflict):
        desk.desk.check_again()
    turn_on(desk)
    assert not desk.env.spawned  # saving contacts nothing either
    desk.desk.save(enabled=False, settings_path="mac.json", approval=desk.text)
    assert desk.queue.serial_routes.get("mac_pilot") is None


def test_startup_builds_the_desk_off_and_survives_a_broken_setup(desk):
    config = desk.config
    config.data["output_dir"] = str(desk.env.root.parent / "app_output")
    made = []
    app = SimpleNamespace(
        job_service=desk.service,
        config_manager=config,
        pipeline_controller=SimpleNamespace(
            _create_runtime_pipeline_runner=lambda **_own: made.append(1)
        ),
    )
    started = start_mac_pilot(app)
    assert started is app.mac_pilot_desk and desk.queue.serial_routes.get("mac_pilot") is None
    config.data["mac_pilot"] = {"enabled": True, "settings_path": "x", "approval": "broken"}
    assert start_mac_pilot(app) is not None and desk.queue.serial_routes.get("mac_pilot") is None
    assert not made and not desk.env.spawned
    assert start_mac_pilot(SimpleNamespace()) is None


def test_fresh_connector_per_pass_and_collection_from_a_busy_mac(desk):
    turn_on(desk)
    send(desk)
    assert state(desk) == AttemptState.ACKNOWLEDGED and len(desk.links) == 1
    # The render is done, the model stays loaded, another job and another AI program run (item 2, F13).
    render(desk)
    desk.env.comfy["running"].append([0, "other", {}, {}, []])
    desk.env.state.update(BUSY)
    # The first look loses its connection; the next one is not stuck with it (item 1).
    desk.env.state.update(fault="drop", after=3)
    desk.desk.check_again()
    join(desk)
    assert state(desk) == AttemptState.ACKNOWLEDGED and closed(desk)
    desk.env.state["fault"] = None
    desk.desk.check_again()
    join(desk)
    assert desk.repo.get_job_model(desk.job_id).status == JobStatus.COMPLETED
    assert len(desk.links) == 3 and prompts(desk) == 1 and closed(desk)


def test_dispatch_still_refuses_a_busy_mac(desk):
    turn_on(desk)
    desk.env.state.update(BUSY)
    send(desk)
    row = desk.repo.get_job_model(desk.job_id)
    assert row.status == JobStatus.FAILED and row.execution_metadata.serial_attempt is None
    assert prompts(desk) == 0 and closed(desk)


def test_restart_collects_with_a_new_connector(desk):
    turn_on(desk)
    send(desk)
    render(desk)
    desk.runner.stop()
    desk.repo.close()
    desk.start()
    join(desk)
    assert desk.repo.get_job_model(desk.job_id).status == JobStatus.COMPLETED
    assert prompts(desk) == 1 and closed(desk)


def test_slow_helper_fits_and_a_too_slow_connection_waits_before_any_attempt(desk, monkeypatch):
    answer_limit(monkeypatch, 5.0)
    turn_on(desk)
    desk.env.state.update(slow_connect=1.0, slow_answer=0.5)
    started = time.monotonic()
    send(desk)
    assert state(desk) == AttemptState.ACKNOWLEDGED
    assert time.monotonic() - started > 2.0
    desk.desk.release(confirmed=True)
    desk.env.comfy["pending"].clear()
    desk.env.state.update(slow_connect=6.0)
    send(desk)
    row = desk.repo.get_job_model(desk.job_id)
    assert row.status == JobStatus.QUEUED and row.execution_metadata.serial_attempt is None
    assert row.error_message is None
    assert prompts(desk) == 1 and closed(desk)


def stop_after_begin(monkeypatch):
    """The Mac answers after ``begin`` but refuses, so the attempt stays prepared. (A lost Mac gives it back.)"""

    def refuse(*_args, **_kwargs):
        raise MacLinkHold("Mac forward changed")

    monkeypatch.setattr("src.video.serial_mac_link.SerialMacLink.dispatch", refuse)


@pytest.mark.parametrize("after", [1, 2])
def test_a_mac_lost_before_the_send_lets_the_job_wait(desk, after):
    """1: during the preflight. 2: after ``begin``, so a prepared attempt is taken back."""
    turn_on(desk)
    desk.env.state.update(fault="drop", after=after)
    send(desk)
    row = desk.repo.get_job_model(desk.job_id)
    assert row.status == JobStatus.QUEUED and row.execution_metadata.serial_attempt is None
    assert row.started_at is None and prompts(desk) == 0 and closed(desk)
    assert "the Mac cannot be reached" in describe_dispatch_hold(desk.queue)
    assert desk.queue.claim_next_job() is None


@pytest.mark.parametrize("held", ["prepared", "dispatch_unknown", "acknowledged", "receipt_ready"])
def test_owner_release_frees_the_queue_and_never_resends(desk, tmp_path, monkeypatch, held):
    turn_on(desk)
    if held == "prepared":
        stop_after_begin(monkeypatch)
    if held == "dispatch_unknown":
        monkeypatch.setattr(ssh.MacSshForward, "_post_upload", lambda *_: None)
    send(desk)
    if held in ("acknowledged", "receipt_ready"):
        if held == "receipt_ready":
            render(desk)
            monkeypatch.setattr(
                "src.video.serial_result_collector.SerialResultCollector.collect",
                lambda *_: (_ for _ in ()).throw(ValueError("disk")),
            )
        else:
            desk.env.comfy["pending"].clear()  # ComfyUI restarted: "Unknown prompt" for good
        desk.desk.check_again()
        join(desk)
    assert state(desk).value == held
    sent = prompts(desk)
    desk.queue.submit(pilot_job(tmp_path, "local", None))
    assert desk.queue.claim_next_job() is None
    with pytest.raises(AttemptConflict):
        desk.desk.release(confirmed=False)
    with (
        desk.queue.serial_routes.get("mac_pilot").busy,
        pytest.raises(AttemptConflict, match="right now"),
    ):
        desk.desk.release(confirmed=True)
    assert state(desk).value == held
    contacts = len(desk.links)
    desk.desk.release(confirmed=True)
    row = desk.repo.get_job_model(desk.job_id)
    assert row.status == JobStatus.FAILED and state(desk) == AttemptState.RELEASED
    assert "not sent again" in row.error_message
    assert desk.queue.claim_next_job().job_id == "local"
    assert prompts(desk) == sent and len(desk.links) == contacts
    with pytest.raises(AttemptConflict):
        desk.desk.release(confirmed=True)


@pytest.mark.parametrize("held", ["prepared", "dispatch_unknown", "acknowledged"])
def test_remove_and_cancel_say_what_to_press_and_check_again_is_honest(desk, monkeypatch, held):
    turn_on(desk)
    if held == "prepared":
        stop_after_begin(monkeypatch)
    if held == "dispatch_unknown":
        monkeypatch.setattr(ssh.MacSshForward, "_post_upload", lambda *_: None)
    send(desk)
    assert state(desk).value == held
    log = []
    controller = SimpleNamespace(
        _job_service=desk.service, _app_state=SimpleNamespace(append_operator_log_line=log.append)
    )
    for back in (False, True):
        queue_commands.cancel_running_job(controller, return_to_queue=back)
    assert len(log) == 2 and all("release this job" in line for line in log)
    assert desk.queue.remove(desk.job_id) is None
    assert desk.queue.remove_many([desk.job_id]).running == (desk.job_id,)
    shown = []
    StoppingDisplay(
        current_runner_job=lambda: desk.queue.get_job(desk.job_id),
        publish_running_job=shown.append,
        schedule_later=lambda *_: False,
    ).begin()
    assert not shown and state(desk).value == held
    contacts = len(desk.links)
    if held == "acknowledged":
        desk.desk.check_again()
        join(desk)
        assert len(desk.links) == contacts + 1
        return
    with pytest.raises(AttemptConflict, match="never confirmed.*release this job"):
        desk.desk.check_again()
    with (
        desk.queue.serial_routes.get("mac_pilot").busy,
        pytest.raises(AttemptConflict, match="right now"),
    ):
        desk.desk.check_again()
    assert len(desk.links) == contacts


@pytest.mark.parametrize("way_out", ["save", "release"])
def test_a_pilot_that_could_not_start_still_has_a_way_out(desk, monkeypatch, way_out):
    turn_on(desk)
    send(desk)
    render(desk)
    desk.runner.stop()
    desk.repo.close()
    with monkeypatch.context() as broken:
        broken.setattr(ssh.MacSettings, "load", lambda *_: (_ for _ in ()).throw(OSError("gone")))
        with pytest.raises(OSError):
            desk.start()
        assert (
            desk.queue.serial_routes.get("mac_pilot") is None
            and state(desk) == AttemptState.ACKNOWLEDGED
        )
        with pytest.raises(AttemptConflict, match="not running.*Save"):
            desk.desk.check_again()
        if way_out == "release":
            desk.desk.release(confirmed=True)
    if way_out == "save":
        turn_on(desk)
        join(desk)
    row = desk.repo.get_job_model(desk.job_id)
    assert row.status == (JobStatus.COMPLETED if way_out == "save" else JobStatus.FAILED)
    assert prompts(desk) == 1 and not desk.queue._serial_attempt_ids


def test_approval_cannot_change_while_a_mac_job_is_open(desk):
    turn_on(desk)
    send(desk)
    pilot, stored = desk.queue.serial_routes.get("mac_pilot"), desk.desk.stored()
    other = desk.text.replace("minimum_available_bytes=1024", "minimum_available_bytes=2048")
    assert other != desk.text
    for enabled, text in ((True, other), (False, desk.text)):
        with pytest.raises(AttemptConflict, match="still open"):
            desk.desk.save(enabled=enabled, settings_path="mac.json", approval=text)
    with pytest.raises(AttemptConflict, match="Check again"):
        desk.desk.check("mac.json")
    assert desk.queue.serial_routes.get("mac_pilot") is pilot and desk.desk.stored() == stored
    desk.desk.release(confirmed=True)
    desk.desk.save(enabled=True, settings_path="mac.json", approval=other)


def test_check_works_while_off_and_shows_the_measured_memory(desk):
    text = desk.desk.check("mac.json")
    assert text.startswith("The Mac is ready.") and "Pages free" in text
    assert str(100000 * 16384 - 1024) in text
    assert desk.queue.serial_routes.get("mac_pilot") is None and prompts(desk) == 0 and closed(desk)


def test_approval_text_is_complete_and_exact(desk):
    assert asdict(parse_approval(desk.text))["minimum_available_bytes"] == 1024
    for bad in ("", desk.text + "\nextra=1", desk.text.replace("listener_port", "other")):
        with pytest.raises(ValueError):
            parse_approval(bad)


def test_key_line_allows_only_the_helper(env, monkeypatch):  # noqa: F811 - pytest fixture
    settings = replace(env.settings, inference_processes=("ollama", "LM Studio"))
    line = ssh.authorized_key_line(settings, "ssh-ed25519 AAAAC3Nz comment")
    options, _, command = line.partition('command="')
    assert options.startswith("restrict,port-forwarding,")
    assert f'permitopen="127.0.0.1:{settings.comfy_port}"' in options
    command = command.split('" ssh-ed25519 ')[0]
    setup = (ssh.HELPER_SOURCE.parent / "SETUP.md").read_text(encoding="utf-8")
    assert 'command="<python> <helper> forced' in setup and "key-line --settings" in setup
    served = []
    monkeypatch.setattr(node, "serve", lambda args: served.append(args) or 0)
    forced = node.shlex.split(command)[2:]
    asked = ssh.ssh_argv(settings, "chan-1")[-1]
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", asked)
    assert node.main(forced) == 0
    assert served[0].channel == "chan-1" and served[0].comfy_root == settings.comfy_root
    for wrong in ("", "rm -rf /", asked.replace("/opt/comfy", "/etc")):
        monkeypatch.setenv("SSH_ORIGINAL_COMMAND", wrong)
        try:
            assert node.main(forced) == 2
        except SystemExit as exc:  # argparse refused the words themselves
            assert exc.code == 2
    assert len(served) == 1
