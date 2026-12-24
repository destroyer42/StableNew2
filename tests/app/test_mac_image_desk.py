"""MAC-PROMPTPACK-IMAGE, package 5: the switch, the SSH connector and the owner's words.

The Mac's own picture helper runs in this process behind a fake transport. No ssh, no device, no host.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import shlex
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.app.phone_control.queue_ops import _mac_cancel
from src.app.runtime_stack import build_queue_stack
from src.controller.app_controller_services.dispatch_hold_status import describe_dispatch_hold
from src.controller.job_service import JobService
from src.gui.mac_pilot_dialog import MacPicturePanel
from src.gui.view_contracts.background_work import BackgroundWorkRunner
from src.pipeline.pipeline_runner import PipelineRunner
from src.queue.job_model import JobStatus
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import AttemptConflict, AttemptState
from src.queue.serial_attempt_repository import read_attempt
from src.queue.serial_attempt_runtime import mac_picture_words
from src.services import mac_image_ssh as ssh
from src.services.mac_image_consent import CHECKPOINT_FILES, CHECKPOINT_SHA256
from src.services.mac_image_desk import LazyRunner, MacImageDesk
from src.services.mac_image_route import MacImageRoute
from src.services.mac_pilot_desk import BOTH_ON, MacPilotDesk, start_mac_pilot
from src.video.serial_mac_forward import MacLinkHold
from tests.services.test_mac_image_request import JOB, _png, _record
from tools.mac_node import stablenew_mac_image as helper


class FakeComfy:
    """What the helper asks ComfyUI on the Mac."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.sent: list[str] = []
        self.running: list = []
        self.history: dict = {}
        self.finish = True

    def __call__(self, port: int) -> FakeComfy:
        return self

    def get(self, path: str):
        if path == "/queue":
            return {"queue_running": self.running, "queue_pending": []}
        if path == "/system_stats":
            return {"system": {"comfyui_version": "x"}, "devices": [{"type": "mps"}]}
        if path.startswith("/history/"):
            return self.history
        name = path.rsplit("/", 1)[1]
        return {name: {"input": {"required": {"ckpt_name": [list(CHECKPOINT_FILES)]}}}}

    def send(self, graph: dict, prompt_id: str) -> None:
        self.sent.append(prompt_id)
        if not self.finish:
            self.running = [[0, prompt_id, graph]]
            return
        folder, _, stem = graph["9"]["inputs"]["filename_prefix"].rpartition("/")
        name = f"{stem}_00001_.png"
        (self.root / "output" / folder).mkdir(parents=True, exist_ok=True)
        (self.root / "output" / folder / name).write_bytes(_png())
        image = {"filename": name, "subfolder": folder, "type": "output"}
        self.history[prompt_id] = {
            "prompt": [0, prompt_id, graph],
            "status": {"status_str": "success", "completed": True},
            "outputs": {"9": {"images": [image]}},
        }


class FakeProcess:
    """An ssh process whose far end is the real helper's ``serve``."""

    def __init__(self, mac, argv: list[str]) -> None:
        args = helper.parser().parse_args(shlex.split(argv[-1])[2:])
        args.comfy_root, args.staging = str(mac.comfy.root), str(mac.staging)
        far_in, near_out = os.pipe()
        near_in, far_out = os.pipe()
        self.stdin, self.stdout = os.fdopen(near_out, "wb"), os.fdopen(near_in, "rb")

        def far_end() -> None:
            with os.fdopen(far_in, "rb") as stdin, os.fdopen(far_out, "wb") as stdout:
                with contextlib.suppress(OSError):  # a dropped connection ends the helper
                    helper.serve(args, stdin, mac.wrap(stdout))

        self._thread = threading.Thread(target=far_end, daemon=True)
        self._thread.start()

    def poll(self):
        return None if self._thread.is_alive() else 0

    def terminate(self) -> None:
        pass  # closing stdin ends it, as it ends the helper

    kill = terminate

    def wait(self, timeout: float) -> int:
        self._thread.join(timeout)
        if self._thread.is_alive():
            raise subprocess.TimeoutExpired("fake", timeout)
        return 0


class Rewrite:
    """The far end's stdout, with one chosen change to every answer after the greeting."""

    def __init__(self, stream, change) -> None:
        self._stream, self._change, self._writes = stream, change, 0

    def write(self, data: bytes) -> None:
        self._writes += 1
        self._stream.write(self._change(data) if self._writes > 1 else data)

    def flush(self) -> None:
        self._stream.flush()


class Config:
    def __init__(self) -> None:
        self.data: dict = {}

    def get_setting(self, key, default=None):
        return self.data.get(key, default)

    def update_settings(self, updates):
        self.data.update(updates)
        return True


@pytest.fixture
def mac(tmp_path, monkeypatch):
    comfy = FakeComfy(tmp_path / "comfy")
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(helper, "Comfy", comfy)
    monkeypatch.setattr(
        helper,
        "checkpoint",
        lambda args: {"file": args.checkpoint_file, "sha256": CHECKPOINT_SHA256},
    )
    known, key = tmp_path / "known_hosts", tmp_path / "id_image"
    pinned = base64.b64encode(b"pinned-key").decode()
    known.write_text(f"mac.test ssh-ed25519 {pinned}\n", encoding="ascii")
    key.write_text("not a real key", encoding="ascii")
    values = {
        "host": "mac.test",
        "user": "pilot",
        "ssh_port": 22,
        "key_file": str(key),
        "known_hosts_file": str(known),
        "remote_python": "/usr/bin/python3",
        "helper_path": "/opt/image/stablenew_mac_image.py",
        "comfy_root": "/opt/comfy",
        "comfy_port": 8188,
        "checkpoint_file": CHECKPOINT_FILES[0],
        "staging": "/opt/image/staging",
    }
    path = tmp_path / "mac-image.json"
    path.write_text(json.dumps(values), encoding="utf-8")
    ns = SimpleNamespace(comfy=comfy, staging=staging, path=str(path), values=values, spawned=[])
    ns.wrap = lambda stream: stream
    ns.settings = ssh.MacImageSettings.load(path)

    def spawn(argv):
        ns.spawned.append(argv)
        return FakeProcess(ns, argv)

    ns.connect = lambda settings=ns.settings: ssh.MacImageSsh(settings, spawn=spawn)
    return ns


@pytest.fixture
def app(mac, tmp_path, monkeypatch):
    monkeypatch.setattr(PipelineRunner, "_pack_folder_cache", {})
    repo = JobRepository(tmp_path / "jobs.sqlite")
    _, queue, runner = build_queue_stack(
        repository=repo,
        run_callable=lambda job: pytest.fail("a Mac picture must never render on this PC"),
        on_status_change=lambda *_: None,
        poll_interval=0.02,
    )
    ns = SimpleNamespace(mac=mac, config=Config(), repo=repo, queue=queue, runner=runner)
    ns.shown = [_record(path_output_dir=str(tmp_path / "output"))]
    ns.output = tmp_path / "output"
    ns.service = JobService(queue, runner, repo, require_normalized_records=True)
    ns.desk = MacImageDesk(
        ns.service,
        ns.config,
        LazyRunner(lambda: object.__new__(PipelineRunner)),
        shown=lambda: ns.shown,
        connect=mac.connect,
        model_sha256=lambda _name: CHECKPOINT_SHA256,
        receipt_wait_seconds=0.0,
    )
    yield ns
    runner.stop()
    repo.close()


def approval_text(app) -> str:
    checked = app.desk.check(app.mac.path).splitlines()
    assert checked[0] == "The Mac is ready."
    return "\n".join(line for line in checked if line.split("=")[0] in ssh.APPROVAL_LINES)


def turn_on(app) -> None:
    text = approval_text(app)
    app.mac.spawned.clear()
    app.desk.save(enabled=True, settings_path=app.mac.path, approval=text)


def join(app) -> None:
    for thread in app.runner.active_worker_threads():
        thread.join(30)
    assert app.runner.is_quiescent()


def send(app) -> None:
    assert app.desk.queue(app.desk.preview(), confirmed=True) == [JOB]
    assert app.service.run_next_now()
    join(app)


def test_off_builds_contacts_and_writes_nothing(app) -> None:
    assert app.desk.attach() is False and app.queue.serial_pilot is None
    off = {"enabled": False, "settings_path": "", "approval": ""}
    assert app.desk.stored() == off and app.desk.open_job() == ""
    app.desk.save(**off)  # Save with nothing changed
    assert app.config.data == {}  # no new key in the settings file
    with pytest.raises(AttemptConflict, match="switched off"):
        app.desk.preview()
    assert not app.mac.spawned and not app.mac.comfy.sent
    summary = app.queue.dispatch_summary()
    assert summary["held_serial"] == 0 and mac_picture_words(app.queue) == ""
    assert describe_dispatch_hold(app.queue) == ""


def test_startup_with_an_empty_or_a_broken_setting_leaves_the_slot_empty(app) -> None:
    made: list[int] = []
    shell = SimpleNamespace(
        job_service=app.service,
        config_manager=app.config,
        pipeline_controller=SimpleNamespace(_create_runtime_pipeline_runner=lambda: made.append(1)),
    )
    app.config.data["output_dir"] = str(app.output)
    before = dict(app.config.data)
    desk = start_mac_pilot(shell)
    assert isinstance(desk.picture, MacImageDesk) and app.queue.serial_pilot is None
    assert app.config.data == before
    app.config.data["mac_image"] = {"enabled": True, "settings_path": "x", "approval": "broken"}
    assert start_mac_pilot(shell) is not None and app.queue.serial_pilot is None and not made


def test_a_confirmed_picture_goes_to_the_mac_once_and_lands_here(app) -> None:
    turn_on(app)
    assert isinstance(app.queue.serial_pilot, MacImageRoute)
    assert not app.mac.spawned  # switching on contacts nothing
    preview = app.desk.preview()
    assert "seed" in preview.summary() and "free memory" in preview.summary()
    with pytest.raises(AttemptConflict, match="summary"):
        app.desk.queue(preview, confirmed=False)
    assert app.repo.count() == 0 and not app.mac.spawned
    send(app)
    assert app.repo.get_job_model(JOB).status == JobStatus.COMPLETED
    assert len(app.mac.comfy.sent) == 1 and len(list(app.output.rglob("*.png"))) == 1


@pytest.mark.parametrize("count", [0, 2])
def test_only_one_shown_job_can_be_sent(app, count) -> None:
    turn_on(app)
    app.shown = app.shown * count
    with pytest.raises(AttemptConflict, match=f"shows {count} jobs"):
        app.desk.preview()


def test_both_settings_on_refuses_both(app) -> None:
    turn_on(app)
    app.queue.serial_pilot = None  # the next start
    app.config.data["mac_pilot"] = {"enabled": True, "settings_path": "x", "approval": "y"}
    video = MacPilotDesk(app.service, app.config, None, None, output_root=app.output)
    for desk in (video, app.desk):
        with pytest.raises(AttemptConflict, match="both switched on"):
            desk.attach()
        assert app.queue.serial_pilot is None and desk.open_job() == BOTH_ON
    video.save(enabled=False, settings_path="x", approval="y")
    app.desk.save(**app.desk.stored())  # Save for the other one starts it
    assert isinstance(app.queue.serial_pilot, MacImageRoute)
    with pytest.raises(AttemptConflict, match="Switch it off first"):
        video.save(enabled=True, settings_path="x", approval="y")


def test_an_unanswered_send_is_explained_on_desk_and_phone(app) -> None:
    turn_on(app)

    def lose_the_answer(data: bytes) -> bytes:
        if b'"acknowledgement"' in data:
            raise OSError("private transport details")
        return data

    app.mac.wrap = lambda stream: Rewrite(stream, lose_the_answer)
    send(app)
    assert read_attempt(app.repo, JOB).state == AttemptState.DISPATCH_UNKNOWN
    words = mac_picture_words(app.queue, JOB)
    assert "got no clear answer" in words and "never sends it again" in words
    phone = _mac_cancel(app.queue.get_job(JOB), words)
    assert words in str(phone)
    app.service.submit_njrs([_record(job_id="waiting")])
    assert "got no clear answer" in describe_dispatch_hold(app.queue)
    assert "got no clear answer" in app.desk.open_job()
    # The Mac did get it. Check again looks our id up, collects the picture and sends nothing.
    app.mac.wrap = lambda stream: stream
    app.queue.pause()  # the waiting PC job must not start in this test
    assert "picture" in app.desk.check_again()
    end = time.monotonic() + 30
    while app.queue._serial_attempt_ids and time.monotonic() < end:
        time.sleep(0.02)
    assert app.repo.get_job_model(JOB).status == JobStatus.COMPLETED
    assert len(app.mac.comfy.sent) == 1 and mac_picture_words(app.queue, JOB) == ""


def test_a_mac_that_forgot_the_send_keeps_the_job_and_says_so(app) -> None:
    turn_on(app)
    app.mac.comfy.send = lambda graph, prompt_id: (_ for _ in ()).throw(OSError("lost"))
    send(app)
    for record in app.mac.staging.iterdir():
        record.unlink()  # the helper's own memory of it is gone too
    assert app.runner.reconcile_serial()
    join(app)
    assert read_attempt(app.repo, JOB).state == AttemptState.DISPATCH_UNKNOWN
    assert "does not prove it was never sent" in mac_picture_words(app.queue, JOB)
    assert "Released" in app.desk.release(confirmed=True)
    assert app.repo.get_job_model(JOB).status == JobStatus.FAILED


def test_a_mac_that_gets_busy_at_the_last_check_ends_the_job_plainly(app, monkeypatch) -> None:
    turn_on(app)
    looks: list[int] = []
    describe = helper.describe

    def busy_later(args, comfy):
        looks.append(1)
        return {**describe(args, comfy), "render_idle": len(looks) == 1}

    monkeypatch.setattr(helper, "describe", busy_later)
    send(app)
    row = app.repo.get_job_model(JOB)
    assert len(looks) == 2 and row.status == JobStatus.FAILED
    assert "Nothing was sent to the Mac" in row.error_message
    assert not app.mac.comfy.sent and not app.queue._serial_attempt_ids


def deadline() -> float:
    return time.monotonic() + 5


def grown(data: bytes) -> bytes:
    return data.replace(b'"length":', b'"length":9')


@pytest.mark.parametrize(
    "change", [grown, lambda data: data.replace(b'"description"', b'"picture"'), lambda _: b"{}\n"]
)
def test_an_answer_outside_the_agreed_form_breaks_the_channel(mac, change) -> None:
    mac.wrap = lambda stream: Rewrite(stream, change)
    link = mac.connect()
    with pytest.raises(MacLinkHold, match="dropped, truncated or oversized"):
        link.observe(deadline=deadline())
    with pytest.raises(MacLinkHold, match="no reconnection"):
        link.observe(deadline=deadline())
    assert len(mac.spawned) == 1


def test_a_picture_over_the_limit_is_not_read(app) -> None:
    turn_on(app)
    send(app)
    (prompt_id,) = app.mac.comfy.sent
    with app.mac.connect() as link:
        channel = link.observe(deadline=deadline()).channel_id
        name = "ignored.png"
        whole = link.picture(channel, prompt_id, name, limit=len(_png()), deadline=deadline())
        assert whole == _png()
        with pytest.raises(MacLinkHold, match="oversized"):
            link.picture(channel, prompt_id, name, limit=len(_png()) - 1, deadline=deadline())


def test_an_unknown_id_is_none_and_the_helpers_words_stay_private(mac) -> None:
    unknown = "00000000-0000-0000-0000-000000000000"
    with mac.connect() as link:
        channel = link.observe(deadline=deadline()).channel_id
        assert link.lookup(channel, unknown, deadline=deadline()) is None
        with pytest.raises(MacLinkHold) as caught:
            link.receipt(channel, unknown, deadline=deadline())
        assert "Unknown prompt id" not in str(caught.value)
        with pytest.raises(MacLinkHold, match="changed"):
            link.lookup("another-channel", unknown, deadline=deadline())


def test_the_connection_has_no_forward_and_the_key_line_allows_only_the_helper(
    mac, monkeypatch
) -> None:
    argv = ssh.image_ssh_argv(mac.settings, "chan-1", "ssh")
    assert "-L" not in argv and "StrictHostKeyChecking=yes" in argv and "BatchMode=yes" in argv
    line = ssh.image_key_line(mac.settings, "ssh-ed25519 AAAAC3Nz comment")
    assert line.startswith('restrict,command="') and line.endswith(" stablenew-image")
    assert "port-forwarding" not in line and "permit" not in line
    served: list = []
    monkeypatch.setattr(helper, "serve", lambda args: served.append(args) or 0)
    forced = shlex.split(line.split('command="')[1].split('" ssh-ed25519')[0])[2:]
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", argv[-1])
    assert helper.main(forced) == 0 and served[0].channel == "chan-1"
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", argv[-1].replace("/opt/comfy", "/etc"))
    assert helper.main(forced) == 2 and len(served) == 1


def test_settings_and_approval_are_complete_and_exact(app) -> None:
    text = approval_text(app)
    for wrong in (text + "\nextra=1", "\n".join(text.splitlines()[1:]), text + "\n" + text):
        with pytest.raises(ValueError):
            ssh.parse_image_approval(wrong, 8188)
    path = Path(app.mac.path)
    for change in ({"checkpoint_file": "other.safetensors"}, {"extra": 1}):
        path.write_text(json.dumps({**app.mac.values, **change}), encoding="utf-8")
        with pytest.raises(ValueError):
            ssh.MacImageSettings.load(path)


@pytest.mark.gui
def test_the_picture_tab_asks_before_it_queues(tk_root) -> None:
    calls: list = []
    preview = SimpleNamespace(summary=lambda: "the frozen consent text")
    desk = SimpleNamespace(
        stored=lambda: {"enabled": True, "settings_path": "", "approval": ""},
        open_job=lambda: "",
        preview=lambda: preview,
        queue=lambda shown, *, confirmed: calls.append((shown, confirmed)),
    )
    asked, answers = [], [False, True]
    panel = MacPicturePanel(
        tk_root,
        desk,
        runner=BackgroundWorkRunner(
            spawn=lambda _name, work: work(), dispatch=lambda callback: callback()
        ),
        ask=lambda _title, text: asked.append(text) or answers.pop(0),
    )
    panel.send_clip()
    assert asked == ["the frozen consent text"] and not calls
    assert panel.status.get() == "Nothing was sent."
    panel.send_clip()
    assert calls == [(preview, True)] and "in the queue" in panel.status.get()
    panel.destroy()
