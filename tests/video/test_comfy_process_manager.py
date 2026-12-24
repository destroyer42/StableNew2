from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from src.utils.config import ConfigManager
from src.utils.process_observation import observe_tree_activity
from src.video.comfy_healthcheck import ComfyHealthCheckTimeout
from src.video.comfy_process_manager import (
    ComfyLaunchFailed,
    ComfyProcessConfig,
    ComfyProcessManager,
    ComfyStartupError,
    build_default_comfy_process_config,
)
from src.video.managed_comfy_runtime import plan_comfy_launch


class _DummyProcess:
    def __init__(self, pid: int = 54321) -> None:
        self.pid = pid
        self._returncode = None

    def poll(self):
        return self._returncode


class _FakeManaged:
    """Stands in for ManagedProcess so lifecycle logic is tested without spawning anything."""

    instances: list[_FakeManaged] = []

    def __init__(self, command, **kwargs) -> None:
        self.command = list(command)
        self.kwargs = kwargs
        self.process = None
        self.stopped = False
        self.contained = True
        self._stdout: list[str] = []
        self._stderr: list[str] = []
        _FakeManaged.instances.append(self)

    @property
    def pid(self):
        return None if self.process is None else self.process.pid

    def start(self):
        self.process = _DummyProcess()
        return self.process

    def stop(self, *, grace_seconds: float = 5.0) -> None:
        self.stopped = True
        if self.process is not None:
            self.process._returncode = 0

    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def stdout_tail(self):
        return list(self._stdout)

    def stderr_tail(self):
        return list(self._stderr)

    def wait_output_drained(self, timeout: float) -> bool:
        return True


@pytest.fixture(autouse=True)
def _reset_fake_managed():
    _FakeManaged.instances.clear()
    yield
    _FakeManaged.instances.clear()


def _manager(config: ComfyProcessConfig) -> ComfyProcessManager:
    return ComfyProcessManager(config, process_factory=_FakeManaged)


def fake_comfy_source(root: Path, cli_args: str) -> tuple[str, ...]:
    """On-disk ``main.py`` and ``comfy/cli_args.py`` with the given text. Nothing executes them."""

    parser = root / "comfy" / "cli_args.py"
    parser.parent.mkdir(parents=True, exist_ok=True)
    parser.write_text(cli_args, encoding="utf-8")
    main = root / "main.py"
    main.write_text("from comfy.cli_args import args\n", encoding="utf-8")
    return (sys.executable, str(main))


def fake_comfy_command(root: Path, *switches: str) -> tuple[str, ...]:
    """Minimal on-disk parser declarations. The test process factory never executes them."""

    return fake_comfy_source(
        root,
        "".join(f"parser.add_argument({flag!r}, action='store_true')\n" for flag in switches),
    )


def test_new_launch_adds_workflow_and_managed_contract_flags(tmp_path) -> None:
    from src.video.managed_comfy_runtime import (
        build_managed_launch_command,
        load_managed_comfy_contract,
    )

    contract = load_managed_comfy_contract()
    install = tmp_path / contract.install_dir_name
    workflow_flag = "--workflow-flag"
    command = build_managed_launch_command(
        contract, install_dir=install, runtime_dir=tmp_path / "runtime", port=8188
    )
    interpreter = Path(command[0])
    interpreter.parent.mkdir(parents=True)
    interpreter.touch(mode=0o755)
    fake_comfy_command(install / "source", *contract.required_flags, workflow_flag)
    base = command[:-1]  # preserve the first existing flag and add only what is missing
    manager = _manager(ComfyProcessConfig(command=base))

    manager.start(required_flags=(workflow_flag, contract.required_flags[0]))

    (child,) = _FakeManaged.instances
    assert child.command == [*command, workflow_flag]
    assert manager.running_command == tuple(child.command)
    assert manager.verified_launch_flags == (*contract.required_flags, workflow_flag)
    assert manager.config.command == base
    manager.stop()
    assert manager.running_command == manager.verified_launch_flags == ()


@pytest.mark.parametrize("already_present", [False, True])
def test_incompatible_comfy_fails_before_start(tmp_path, already_present) -> None:
    flag = "--disable-pinned-memory"
    command = list(fake_comfy_command(tmp_path))
    if already_present:
        command.append(flag)
    manager = _manager(ComfyProcessConfig(command=command))

    with pytest.raises(
        ComfyStartupError, match="cli_args.py does not support --disable-pinned-memory"
    ):
        manager.start(required_flags=(flag,))

    assert _FakeManaged.instances == []


@pytest.mark.parametrize("flag_in_argv", [False, True])
def test_running_comfy_without_verified_flags_is_left_alone(tmp_path, flag_in_argv) -> None:
    flag = "--disable-pinned-memory"
    command = list(fake_comfy_command(tmp_path, flag))
    if flag_in_argv:
        command.append(flag)
    manager = _manager(ComfyProcessConfig(command=command))
    process = manager.start()

    with pytest.raises(ComfyStartupError, match="running StableNew-owned ComfyUI lacks"):
        manager.ensure_running(required_flags=(flag,))

    (child,) = _FakeManaged.instances
    assert child.process is process and not child.stopped
    assert (flag in manager.running_command) is flag_in_argv
    assert manager.verified_launch_flags == ()


def test_legacy_configured_flag_blocks_start_even_without_a_workflow_requirement(tmp_path) -> None:
    command = [
        *fake_comfy_command(tmp_path, "--disable-auto-launch"),
        "--disable-auto-launch",
        "--disable-pinned-memory",
    ]
    manager = _manager(ComfyProcessConfig(command=command))

    with pytest.raises(ComfyStartupError, match="does not support --disable-pinned-memory"):
        manager.start()

    assert _FakeManaged.instances == []
    assert manager.config.command == command
    manager.config.command = command[:-1]
    manager.start()
    assert _FakeManaged.instances[0].command == command[:-1]


#: ComfyUI registers its attention switches this way (0.38.0 ``comfy/cli_args.py``).
GROUPED_CLI_ARGS = """\
import argparse

parser = argparse.ArgumentParser()
parser.add_argument("--disable-pinned-memory", action="store_true")
attn_group = parser.add_mutually_exclusive_group()
attn_group.add_argument("--use-ck-attention", action="store_true", help="Use Comfy Kitchen.")
attn_group.add_argument("--use-sage-attention", action="store_true")
tuning = parser.add_argument_group("tuning")
tuning.add_argument("--tuned", "--tuned-alias", action="store_true")
"""


def test_flags_registered_on_parser_groups_are_supported(tmp_path) -> None:
    command = fake_comfy_source(tmp_path, GROUPED_CLI_ARGS)
    required = (
        "--disable-pinned-memory",
        "--use-ck-attention",
        "--use-sage-attention",
        "--tuned",
        "--tuned-alias",
    )

    # The interpreter path is re-resolved; the entrypoint and the appended switches are the proof.
    assert plan_comfy_launch(command, None, required)[1:] == (command[1], *required)


@pytest.mark.parametrize(
    "extra_cli_args",
    [
        pytest.param("", id="not-registered-anywhere"),
        pytest.param(
            "attn_group.add_argument('--use-missing-attention', type=int)\n", id="no-store-true"
        ),
        pytest.param(
            "other = make_group()\nother.add_argument('--use-missing-attention', action='store_true')\n",
            id="receiver-not-a-parser-group",
        ),
        pytest.param(
            "attn_group = make_group()\n"
            "attn_group.add_argument('--use-missing-attention', action='store_true')\n",
            id="group-name-rebound",
        ),
        pytest.param(
            "later.add_argument('--use-missing-attention', action='store_true')\n"
            "later = parser.add_mutually_exclusive_group()\n",
            id="used-before-bound",
        ),
        pytest.param(
            "names = ['--use-missing-attention']\n"
            "attn_group.add_argument(*names, action='store_true')\n",
            id="flag-not-a-constant",
        ),
    ],
)
def test_flag_not_registered_as_store_true_on_a_parser_group_is_refused(
    tmp_path, extra_cli_args
) -> None:
    command = fake_comfy_source(tmp_path, GROUPED_CLI_ARGS + extra_cli_args)

    with pytest.raises(ValueError, match="does not support --use-missing-attention"):
        plan_comfy_launch(command, None, ("--use-ck-attention", "--use-missing-attention"))

    assert plan_comfy_launch(command, None, ("--use-ck-attention",))[1:] == (
        command[1],
        "--use-ck-attention",
    )


def test_comfy_process_manager_start_invokes_the_managed_process_with_config() -> None:
    cfg = ComfyProcessConfig(
        command=["python", "main.py"],
        working_dir="C:/ComfyUI",
        env_overrides={"A": "1"},
    )
    manager = _manager(cfg)

    process = manager.start()

    (managed,) = _FakeManaged.instances
    assert process is managed.process
    assert manager.owns_process is True
    assert managed.command == ["python", "main.py"]
    assert managed.kwargs["cwd"] == "C:/ComfyUI"
    assert managed.kwargs["env"]["A"] == "1"
    assert managed.kwargs["label"] == "comfy"
    assert manager.contained is True


@pytest.mark.parametrize("endpoint_state", ["healthy", "occupied"])
def test_comfy_start_refuses_any_occupied_configured_endpoint(monkeypatch, endpoint_state) -> None:
    monkeypatch.setattr(
        "src.video.comfy_process_manager.probe_comfy_endpoint",
        lambda *_args, **_kwargs: endpoint_state,
    )
    manager = _manager(
        ComfyProcessConfig(command=["python", "main.py"], base_url="http://127.0.0.1:8188")
    )

    with pytest.raises(ComfyStartupError):
        manager.start()

    assert _FakeManaged.instances == []
    assert manager.owns_process is False


def test_comfy_start_free_endpoint_launches_once_and_owned_stop_works(monkeypatch) -> None:
    monkeypatch.setattr(
        "src.video.comfy_process_manager.probe_comfy_endpoint",
        lambda *_args, **_kwargs: "free",
    )
    manager = _manager(
        ComfyProcessConfig(command=["python", "main.py"], base_url="http://127.0.0.1:8188")
    )

    manager.start()
    assert manager.owns_process is True
    assert manager.restart(wait_ready=False) is True
    assert len(_FakeManaged.instances) == 2
    assert _FakeManaged.instances[0].stopped is True
    manager.stop()
    assert _FakeManaged.instances[1].stopped is True
    assert manager.owns_process is False


def test_comfy_process_manager_ensure_running_uses_healthcheck(monkeypatch) -> None:
    manager = _manager(ComfyProcessConfig(command=["python", "main.py"]))
    manager.start()
    start_mock = mock.Mock()
    manager.start = start_mock
    manager.check_health = mock.Mock(return_value=True)

    assert manager.ensure_running() is True
    start_mock.assert_not_called()


def test_comfy_process_manager_healthcheck_uses_configured_timeout_and_poll(monkeypatch) -> None:
    observed: dict[str, object] = {}

    def wait(base_url: str, *, timeout: float, poll_interval: float) -> bool:
        observed.update(base_url=base_url, timeout=timeout, poll_interval=poll_interval)
        return True

    monkeypatch.setattr("src.video.comfy_process_manager.wait_for_comfy_ready", wait)
    manager = ComfyProcessManager(
        ComfyProcessConfig(
            command=["python", "main.py"],
            base_url="http://127.0.0.1:9000",
            startup_timeout_seconds=30.0,
            poll_interval_seconds=0.25,
        )
    )

    assert manager.check_health() is True
    assert observed == {
        "base_url": "http://127.0.0.1:9000",
        "timeout": 30.0,
        "poll_interval": 0.25,
    }


@pytest.mark.parametrize(
    ("return_code", "expected_process_state"),
    [(None, "process=alive"), (23, "process=exited (return code 23)")],
)
def test_owned_comfy_startup_failure_reports_bounded_process_diagnostics(
    monkeypatch, return_code, expected_process_state
) -> None:
    manager = _manager(
        ComfyProcessConfig(
            command=["python", "main.py"],
            base_url="http://127.0.0.1:9000",
            startup_timeout_seconds=30.0,
        )
    )
    manager.start()
    managed = _FakeManaged.instances[0]
    managed.process = _DummyProcess(pid=24680)
    managed.process._returncode = return_code
    managed._stdout.extend(["starting"] + ["x" * 300])
    managed._stderr.append("launcher warning")

    def timeout(*_args, **_kwargs) -> bool:
        raise ComfyHealthCheckTimeout("not ready")

    monkeypatch.setattr("src.video.comfy_process_manager.wait_for_comfy_ready", timeout)

    with pytest.raises(ComfyLaunchFailed) as caught:  # the type the queue's hold reads
        manager.check_health()

    message = str(caught.value)
    assert "pid=24680" in message
    assert expected_process_state in message
    assert "endpoint=http://127.0.0.1:9000" in message
    # The configured 30 s is raised to the owned cold-start floor (VID-CLIP-372); the message states what was used.
    assert "timeout_seconds=180.0" in message
    assert "stdout_tail=['starting', '" in message
    assert "stderr_tail=['launcher warning']" in message
    assert "x" * 241 not in message


def test_comfy_process_manager_captures_output_tails_from_a_real_child() -> None:
    code = "import sys; print('ready'); print('serving'); print('warn', file=sys.stderr)"
    manager = ComfyProcessManager(ComfyProcessConfig(command=[sys.executable, "-c", code]))
    try:
        manager.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (
            manager.get_stdout_tail() == ["ready", "serving"]
            and manager.get_stderr_tail() == ["warn"]
        ):
            time.sleep(0.05)
        assert manager.get_stdout_tail() == ["ready", "serving"]
        assert manager.get_stderr_tail() == ["warn"]
    finally:
        manager.stop()
    # The tails survive stop() for post-mortem diagnostics.
    assert manager.get_stdout_tail() == ["ready", "serving"]


def test_a_real_child_that_exits_early_reports_its_code_and_last_lines_at_once() -> None:
    code = (
        "import sys; e = sys.stderr; print('loading', file=e); print(file=e);"
        "print(chr(27) + '[31mRuntimeError: no GPU' + chr(27) + '[0m', file=e); sys.exit(3)"
    )
    manager = ComfyProcessManager(
        ComfyProcessConfig(command=[sys.executable, "-c", code], base_url="http://127.0.0.1:9")
    )
    started = time.monotonic()
    try:
        manager.start()
        with pytest.raises(ComfyLaunchFailed) as caught:
            manager.check_health()
    finally:
        manager.stop()
    assert time.monotonic() - started < 30  # not the 180 s limit
    assert "exited (return code 3)" in str(caught.value)
    assert "stderr_tail=['loading', 'RuntimeError: no GPU']" in str(caught.value)


class _Clock:
    """Virtual time for both modules, and a server that starts to answer at the given second."""

    def __init__(self, monkeypatch, *, server_up_at: float, ready_at: float) -> None:
        self.now = 0.0
        self.server_up_at, self.ready_at = server_up_at, ready_at
        fake_time = SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep)
        monkeypatch.setattr("src.video.comfy_healthcheck.time", fake_time)
        monkeypatch.setattr("src.video.comfy_process_manager.time", fake_time)
        monkeypatch.setattr("src.video.comfy_healthcheck._probe_json_endpoint", self.probe)

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def probe(self, url: str, *, timeout: float) -> Exception | None:
        up_at = self.ready_at if url.endswith("/object_info") else self.server_up_at
        if self.now >= up_at:
            return None
        self.now += 1.0
        return ConnectionError("not answering")


def _starting_manager(monkeypatch, activity) -> ComfyProcessManager:
    manager = _manager(ComfyProcessConfig(command=["python", "main.py"]))
    monkeypatch.setattr(manager, "_start_exit_watch", lambda *_args: None)
    monkeypatch.setattr(manager, "_observe_activity", activity)
    manager.start()
    return manager


NEVER = float("inf")


@pytest.mark.parametrize("sign", ["disk", "output"])
def test_a_slow_start_that_still_works_is_waited_for(monkeypatch, sign) -> None:
    clock = _Clock(monkeypatch, server_up_at=500, ready_at=550)

    def activity(_pid):
        if sign == "disk":
            return (0, int(clock.now), 0)
        _FakeManaged.instances[0]._stderr.append(f"import {clock.now}")
        return None  # counters unreadable: the output alone counts

    manager = _starting_manager(monkeypatch, activity)
    assert manager.check_health() is True
    assert 550 <= clock.now < 560


@pytest.mark.parametrize(
    ("server_up_at", "stops_working_at", "ends_after", "ends_before"),
    [
        (NEVER, 20, 180, 185),  # hung early: the normal limit, no longer
        (NEVER, 300, 355, 370),  # hung later: one stall window after the last work
        (NEVER, NEVER, 900, 905),  # busy for ever: the hard limit
        (10, NEVER, 180, 185),  # server up but never ready: the normal limit
        (400, NEVER, 520, 525),  # the same after a slow start: the grace for /object_info
    ],
)
def test_a_start_that_never_gets_ready_ends_in_bounded_time(
    monkeypatch, server_up_at, stops_working_at, ends_after, ends_before
) -> None:
    clock = _Clock(monkeypatch, server_up_at=server_up_at, ready_at=NEVER)
    manager = _starting_manager(
        monkeypatch, lambda _pid: (int(min(clock.now, stops_working_at)), 0, 0)
    )
    with pytest.raises(ComfyLaunchFailed, match="process=alive"):
        manager.check_health()
    assert ends_after <= clock.now <= ends_before


def test_a_runtime_that_already_served_gets_the_normal_limit(monkeypatch) -> None:
    clock = _Clock(monkeypatch, server_up_at=10, ready_at=10)
    manager = _starting_manager(monkeypatch, lambda _pid: (int(clock.now), 0, 0))
    assert manager.check_health() is True
    clock.server_up_at = clock.ready_at = NEVER
    since = clock.now
    with pytest.raises(ComfyLaunchFailed):
        manager.check_health()
    assert clock.now - since <= 185
    assert manager.owns_process is True  # it served, so a later failed check is not a failed start


@pytest.mark.parametrize(
    ("server_up_at", "exit_code", "state"),
    [
        (NEVER, 3, "process=exited (return code 3)"),
        (NEVER, None, "process=alive"),
        (10, None, "process=alive"),
    ],
    ids=["exits", "never-answers", "answers-never-ready"],
)
def test_a_failed_start_leaves_no_owned_process(
    monkeypatch, server_up_at, exit_code, state
) -> None:
    _Clock(monkeypatch, server_up_at=server_up_at, ready_at=NEVER)
    launch = _FakeManaged.start

    def start(managed):
        process = launch(managed)
        process._returncode = exit_code
        managed._stderr.append("out of memory")
        return process

    monkeypatch.setattr(_FakeManaged, "start", start)
    manager = _manager(ComfyProcessConfig(command=["python", "main.py"]))
    monkeypatch.setattr(manager, "_start_exit_watch", lambda *_args: None)
    monkeypatch.setattr(manager, "_observe_activity", lambda _pid: None)

    with pytest.raises(ComfyLaunchFailed) as caught:
        manager.ensure_running()

    (managed,) = _FakeManaged.instances
    assert managed.stopped is True
    assert manager.owns_process is False
    assert state in str(caught.value)
    assert "stderr_tail=['out of memory']" in str(caught.value)


def test_a_running_child_that_never_got_ready_is_replaced_and_its_successor_stopped(
    monkeypatch,
) -> None:
    clock = _Clock(monkeypatch, server_up_at=NEVER, ready_at=NEVER)
    manager = _starting_manager(monkeypatch, lambda _pid: (int(clock.now), 0, 0))

    # The manager's own stop must not read as "someone stopped this start".
    with pytest.raises(ComfyLaunchFailed, match="did not become ready"):
        manager.ensure_running()

    assert [managed.stopped for managed in _FakeManaged.instances] == [True, True]
    assert manager.owns_process is False


def test_tree_activity_changes_when_a_process_works() -> None:
    before = observe_tree_activity(os.getpid())
    deadline = time.process_time() + 1.2
    while time.process_time() < deadline:
        pass
    after = observe_tree_activity(os.getpid())
    assert before is not None and after is not None
    assert after[0] > before[0]
    assert observe_tree_activity(2**31 - 5) is None


def test_a_failed_launch_is_reported_as_a_startup_error_and_leaves_no_owner() -> None:
    manager = ComfyProcessManager(
        ComfyProcessConfig(command=[str(Path("definitely") / "missing" / "comfy.exe")])
    )
    with pytest.raises(ComfyLaunchFailed):
        manager.start()
    assert manager.owns_process is False


def test_build_default_comfy_process_config_reads_settings(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("STABLENEW_COMFY_AUTOSTART", raising=False)
    manager = ConfigManager(presets_dir=tmp_path / "presets")
    manager.save_settings(
        {
            "comfy_base_url": "http://127.0.0.1:9000",
            "comfy_workdir": str(tmp_path / "ComfyUI"),
            "comfy_command": ["python", "main.py"],
            "comfy_autostart_enabled": True,
            "comfy_health_total_timeout_seconds": 45.0,
        }
    )

    config = build_default_comfy_process_config(manager)

    assert config is not None
    assert config.base_url == "http://127.0.0.1:9000"
    assert config.command == ["python", "main.py"]
    assert config.autostart_enabled is True
    assert config.startup_timeout_seconds == 45.0


def test_build_default_comfy_process_config_autostarts_when_command_configured(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.delenv("STABLENEW_COMFY_AUTOSTART", raising=False)
    manager = ConfigManager(presets_dir=tmp_path / "presets")
    manager.save_settings(
        {
            "comfy_base_url": "http://127.0.0.1:9000",
            "comfy_workdir": str(tmp_path / "ComfyUI"),
            "comfy_command": ["python", "main.py"],
            "comfy_health_total_timeout_seconds": 45.0,
        }
    )

    config = build_default_comfy_process_config(manager)

    assert config is not None
    assert config.autostart_enabled is True


def test_serves_ready_needs_a_passed_health_check_of_this_child(monkeypatch) -> None:
    clock = _Clock(monkeypatch, server_up_at=1, ready_at=1)
    manager = _starting_manager(monkeypatch, lambda _pid: (int(clock.now), 0, 0))
    assert manager.serves_ready() is False  # launched, never answered
    assert manager.check_health() is True
    assert manager.serves_ready() is True
    assert manager.serves_ready(required_flags=("--never-launched-with-this",)) is False
    manager.stop()
    assert manager.serves_ready() is False
