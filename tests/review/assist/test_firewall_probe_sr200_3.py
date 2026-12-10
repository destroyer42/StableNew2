"""SR200-3: the read-only firewall probe parses recorded PowerShell output and never runs real PowerShell."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path, PureWindowsPath

import pytest

from src.review.assist import firewall_probe as fp

FIXTURES = Path(__file__).parent / "fixtures" / "firewall"
ENV = {"LOCALAPPDATA": r"C:\Users\tester\AppData\Local", "SystemRoot": r"C:\Windows"}
PROGRAM = r"C:\Users\tester\AppData\Local\StableNew\ManagedAi\runtimes\b11960-cpu-vision\llama-mtmd-cli.exe"


def fixture(name: str) -> str:
    return (FIXTURES / f"{name}.json").read_text(encoding="utf-8")


def parse(name: str) -> fp.FirewallProbeResult:
    return fp.parse_probe_output(fixture(name), PROGRAM, environ=ENV)


def fake_runner(out: str = "", code: int = 0, *, raises: BaseException | None = None):
    calls: list[tuple[list[str], float, dict[str, str]]] = []

    def run(argv, timeout, env):
        calls.append((list(argv), timeout, dict(env)))
        if raises is not None:
            raise raises
        return fp.RunResult(code, out, "")

    run.calls = calls  # type: ignore[attr-defined]
    return run


def probe(runner, **kwargs) -> fp.FirewallProbeResult:
    return fp.probe_firewall(
        runner=runner,
        program=PROGRAM,
        system_name="Windows",
        environ=ENV,
        powershell=r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
        **kwargs,
    )


# -- parsing recorded output ---------------------------------------------------------------------------------------------


def test_present_rule_found() -> None:
    result = parse("present")
    assert (result.state, result.reason) == (fp.STATE_PRESENT, fp.REASON_RULE_FOUND)


def test_absent_when_no_rule_names_the_program() -> None:
    result = parse("absent")
    assert (result.state, result.reason) == (fp.STATE_ABSENT, fp.REASON_RULE_MISSING)


def test_disabled_rule_is_absent() -> None:
    result = parse("rule_disabled")
    assert (result.state, result.reason) == (fp.STATE_ABSENT, fp.REASON_RULE_DISABLED)


def test_disabled_profile_is_absent() -> None:
    result = parse("profile_disabled")
    assert (result.state, result.reason) == (fp.STATE_ABSENT, fp.REASON_PROFILE_DISABLED)


def test_allow_or_inbound_rule_is_not_a_fence() -> None:
    result = parse("allow_rule")
    assert (result.state, result.reason) == (fp.STATE_ABSENT, fp.REASON_RULE_NOT_OUTBOUND_BLOCK)


def test_rule_for_another_profile_does_not_cover_the_active_one() -> None:
    result = parse("other_profile")
    assert (result.state, result.reason) == (fp.STATE_ABSENT, fp.REASON_PROFILE_NOT_COVERED)


def test_environment_variables_and_case_are_matched_and_a_single_active_name_is_read() -> None:
    result = parse("env_var_path")
    assert result.state == fp.STATE_PRESENT


def test_numeric_enums_are_understood() -> None:
    payload = {
        "rules": [
            {"Program": PROGRAM, "Enabled": 1, "Direction": 2, "Action": 4, "Profile": "Any"}
        ],
        "profiles": [{"Name": "Private", "Enabled": 1}],
        "active": [],
    }
    assert (
        fp.parse_probe_output(json.dumps(payload), PROGRAM, environ=ENV).state == fp.STATE_PRESENT
    )


def test_no_active_profile_falls_back_to_any_enabled_profile() -> None:
    payload = json.loads(fixture("present"))
    payload["active"] = []
    payload["profiles"][1]["Enabled"] = "False"  # Private off, Domain and Public still on
    assert (
        fp.parse_probe_output(json.dumps(payload), PROGRAM, environ=ENV).state == fp.STATE_PRESENT
    )
    for entry in payload["profiles"]:
        entry["Enabled"] = "False"
    assert (
        fp.parse_probe_output(json.dumps(payload), PROGRAM, environ=ENV).reason
        == fp.REASON_PROFILE_DISABLED
    )


@pytest.mark.parametrize("text", ["", "not json", "[]", '{"rules": []}', "\x00"])
def test_unreadable_output_is_unknown(text: str) -> None:
    assert fp.parse_probe_output(text, PROGRAM, environ=ENV).state == fp.STATE_UNKNOWN


# -- running with a fake runner ------------------------------------------------------------------------------------------


def test_runner_present_and_call_shape() -> None:
    runner = fake_runner(fixture("present"))
    result = probe(runner)
    assert result.state == fp.STATE_PRESENT
    ((argv, timeout, env),) = runner.calls
    assert timeout == 10.0
    assert argv[0].lower().endswith("powershell.exe")
    assert argv[1:] == [
        "-NoProfile",
        "-NonInteractive",
        "-NoLogo",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        fp.POWERSHELL_SCRIPT,
    ]
    assert env[fp.PROGRAM_ENV] == PROGRAM
    # Closed query: the path never enters the script text, and the script only reads.
    assert PROGRAM not in fp.POWERSHELL_SCRIPT
    assert "-PolicyStore ActiveStore" in fp.POWERSHELL_SCRIPT
    for verb in ("New-", "Set-", "Remove-", "Enable-", "Disable-", "Start-Process", "RunAs"):
        assert verb not in fp.POWERSHELL_SCRIPT


def test_runner_absent_and_disabled_states() -> None:
    assert probe(fake_runner(fixture("absent"))).state == fp.STATE_ABSENT
    assert probe(fake_runner(fixture("rule_disabled"))).reason == fp.REASON_RULE_DISABLED
    assert probe(fake_runner(fixture("profile_disabled"))).reason == fp.REASON_PROFILE_DISABLED


def test_timeout_is_unknown() -> None:
    result = probe(fake_runner(raises=subprocess.TimeoutExpired("powershell", 10)))
    assert (result.state, result.reason) == (fp.STATE_UNKNOWN, fp.REASON_TIMEOUT)


def test_nonzero_exit_and_os_error_are_unknown() -> None:
    assert probe(fake_runner("", 1)).reason == fp.REASON_QUERY_FAILED
    assert probe(fake_runner(raises=OSError("no"))).reason == fp.REASON_QUERY_FAILED
    assert probe(fake_runner("x" * (600 * 1024))).reason == fp.REASON_BAD_OUTPUT


def test_non_windows_host_never_runs_anything() -> None:
    runner = fake_runner(fixture("present"))
    result = fp.probe_firewall(runner=runner, program=PROGRAM, system_name="Linux", environ=ENV)
    assert (result.state, result.reason) == (fp.STATE_UNKNOWN, fp.REASON_NOT_WINDOWS)
    assert runner.calls == []


def test_missing_powershell_is_unknown() -> None:
    result = fp.probe_firewall(
        runner=fake_runner(fixture("present")),
        program=PROGRAM,
        system_name="Windows",
        environ=ENV,
        powershell="",
    )
    assert (result.state, result.reason) == (fp.STATE_UNKNOWN, fp.REASON_NO_POWERSHELL)


def test_runtime_path_comes_from_the_manifest_and_the_ai_root(tmp_path: Path) -> None:
    assert fp.runtime_program_path(environ=ENV) == PROGRAM
    override = {"STABLENEW_AI_DIR": str(tmp_path)}
    assert fp.runtime_program_path(environ=override) == str(
        PureWindowsPath(tmp_path) / "runtimes" / "b11960-cpu-vision" / "llama-mtmd-cli.exe"
    )
    missing = tmp_path / "none.json"
    assert fp.runtime_program_path(environ=ENV, manifest_path=missing) is None
    other = tmp_path / "m.json"
    other.write_text(
        json.dumps({"builds": [{"build_id": "x", "executable": "a.exe"}]}), encoding="utf-8"
    )
    assert fp.runtime_program_path(environ=ENV, manifest_path=other) is None
    assert fp.probe_firewall(
        runner=fake_runner(""), system_name="Windows", environ={}, powershell="p.exe"
    ).state in {fp.STATE_UNKNOWN}


# -- banners -------------------------------------------------------------------------------------------------------------


def test_banner_texts_are_the_section_4_2_texts() -> None:
    present = fp.banner_for(fp.FirewallProbeResult(fp.STATE_PRESENT, fp.REASON_RULE_FOUND))
    absent = fp.banner_for(fp.FirewallProbeResult(fp.STATE_ABSENT, fp.REASON_RULE_MISSING))
    unknown = fp.banner_for(fp.FirewallProbeResult(fp.STATE_UNKNOWN, fp.REASON_TIMEOUT))
    assert (present.severity, present.text) == ("quiet", "Firewall rule found")
    assert (absent.severity, absent.text) == (
        "amber",
        "No firewall block rule for the local vision model. It still runs. Add the rule from the runbook.",
    )
    assert (unknown.severity, unknown.text) == ("grey", "Couldn't check the firewall rule")
    assert fp.banner_for(None).state == fp.STATE_UNKNOWN
    assert absent.action_label == "Check again"
    assert set(vars(absent)) == {
        "state",
        "severity",
        "text",
        "reason",
        "action_label",
    }  # nothing gates a control


# -- session cache, off-thread ---------------------------------------------------------------------------------------------


def test_probe_runs_off_the_calling_thread_caches_and_checks_again() -> None:
    main = threading.current_thread()
    seen: list[threading.Thread] = []
    answers = [
        fp.FirewallProbeResult(fp.STATE_ABSENT, fp.REASON_RULE_MISSING),
        fp.FirewallProbeResult(fp.STATE_PRESENT, fp.REASON_RULE_FOUND),
    ]

    def query() -> fp.FirewallProbeResult:
        seen.append(threading.current_thread())
        return answers[len(seen) - 1]

    cache = fp.FirewallProbe(probe=query)
    assert cache.result is None and cache.banner.state == fp.STATE_UNKNOWN

    def run(starter) -> fp.FirewallProbeResult:
        done = threading.Event()
        box: list[fp.FirewallProbeResult] = []
        assert starter(lambda r: (box.append(r), done.set())) is True
        assert done.wait(5)
        return box[0]

    assert run(cache.start).state == fp.STATE_ABSENT
    assert seen[0] is not main
    # Cached: no second query, the cached answer is delivered synchronously.
    delivered: list[fp.FirewallProbeResult] = []
    assert cache.start(delivered.append) is False
    assert delivered == [answers[0]] and len(seen) == 1
    assert run(cache.check_again).state == fp.STATE_PRESENT
    assert cache.banner.state == fp.STATE_PRESENT and len(seen) == 2


def test_check_again_is_ignored_while_a_check_is_running() -> None:
    release = threading.Event()
    started = threading.Event()

    def query() -> fp.FirewallProbeResult:
        started.set()
        release.wait(5)
        return fp.FirewallProbeResult(fp.STATE_UNKNOWN, fp.REASON_TIMEOUT)

    cache = fp.FirewallProbe(probe=query)
    done = threading.Event()
    assert cache.start(lambda _r: done.set()) is True
    assert started.wait(5) and cache.running
    assert cache.check_again() is False
    release.set()
    assert done.wait(5)


def test_a_raising_probe_becomes_unknown() -> None:
    def query() -> fp.FirewallProbeResult:
        raise RuntimeError("boom")

    cache = fp.FirewallProbe(probe=query)
    done = threading.Event()
    cache.start(lambda _r: done.set())
    assert done.wait(5)
    assert cache.result is not None and cache.result.state == fp.STATE_UNKNOWN
