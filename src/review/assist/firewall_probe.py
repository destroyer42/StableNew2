"""Read-only probe for the local vision model's outbound-block firewall rule (SMART-REVIEW-200 section 4.2, SR200-3).

The owner adds one Windows Firewall rule by hand (section 4.1): an outbound Block rule on the pinned ``b11960-cpu-vision``
executable. This module only *looks* for it, so Smart Review can show whether the second fence is in place. It warns and
never blocks: it disables no control, refuses no request, changes no firewall setting and never runs elevated.

* The query is one closed ``powershell.exe`` argument list (resolved under ``System32`` as ``src/app/live_update.py``
  does). The program path travels in an environment variable, never inside the script text. No dependency is added.
* :func:`parse_probe_output` turns the recorded/real JSON into a :class:`FirewallProbeResult`; it is pure and is what the
  tests drive. The rule counts only when it is Enabled, Outbound and Block, names the runtime path (environment variables
  expanded, case-insensitive) and covers an enabled firewall profile.
* :class:`FirewallProbe` runs the query off the Tk thread (a tracked ``ThreadRegistry`` thread), caches the result for
  the session and re-runs it on :meth:`FirewallProbe.check_again`. Its callback runs on that worker thread: the dialog must
  marshal it to Tk (``after``).

States are ``present``, ``absent`` and ``unknown``. A disabled rule, a rule that is not an outbound Block and a disabled
firewall profile are ``absent`` (the fence is not in place); ``reason`` says which. A timeout, a non-Windows host, a
third-party firewall that hides the policy store or any PowerShell error is ``unknown``. SR200-4 places
:func:`banner_for` in the dialog; the strings are the section 4.2 texts.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any

from src.utils.thread_registry import ThreadRegistry

logger = logging.getLogger(__name__)

RUNTIME_BUILD_ID = "b11960-cpu-vision"
MANIFEST_PATH = Path(__file__).resolve().parents[3] / "config" / "managed_ai_runtime.json"
PROGRAM_ENV = "STABLENEW_FW_PROGRAM"
PROBE_TIMEOUT_SECONDS = 10.0
_OUTPUT_LIMIT = 512 * 1024

STATE_PRESENT = "present"
STATE_ABSENT = "absent"
STATE_UNKNOWN = "unknown"
STATES = (STATE_PRESENT, STATE_ABSENT, STATE_UNKNOWN)

# Reason codes (diagnostics and the suggestion record; the banner text depends only on the state).
REASON_RULE_FOUND = "rule_found"
REASON_RULE_MISSING = "rule_missing"
REASON_RULE_DISABLED = "rule_disabled"
REASON_RULE_NOT_OUTBOUND_BLOCK = "rule_not_outbound_block"
REASON_PROFILE_DISABLED = "profile_disabled"
REASON_PROFILE_NOT_COVERED = "profile_not_covered"
REASON_NOT_WINDOWS = "not_windows"
REASON_NO_POWERSHELL = "powershell_unavailable"
REASON_TIMEOUT = "timeout"
REASON_QUERY_FAILED = "query_failed"
REASON_BAD_OUTPUT = "unreadable_output"
REASON_PROFILES_UNREADABLE = "profiles_unreadable"
REASON_RUNTIME_UNKNOWN = "runtime_not_configured"

# Section 4.2 banner texts, word for word.
TEXT_PRESENT = "Firewall rule found"
TEXT_ABSENT = "No firewall block rule for the local vision model. It still runs. Add the rule from the runbook."
TEXT_UNKNOWN = "Couldn't check the firewall rule"
CHECK_AGAIN_LABEL = "Check again"

SEVERITY_QUIET = "quiet"
SEVERITY_AMBER = "amber"
SEVERITY_GREY = "grey"

_PROFILE_NAMES = ("Domain", "Private", "Public")
_CONNECTION_TO_PROFILE = {
    "domainauthenticated": "Domain",
    "domain": "Domain",
    "private": "Private",
    "public": "Public",
}

#: Fixed query text. It holds no caller data; the program path is read from ``$env:STABLENEW_FW_PROGRAM``.
POWERSHELL_SCRIPT = "; ".join(
    [
        "$ErrorActionPreference = 'Stop'",
        "$target = [Environment]::ExpandEnvironmentVariables($env:STABLENEW_FW_PROGRAM)",
        "$rules = @()",
        "foreach ($f in @(Get-NetFirewallApplicationFilter -PolicyStore ActiveStore)) {"
        " $p = [string]$f.Program;"
        " if ($p -and ([Environment]::ExpandEnvironmentVariables($p) -ieq $target)) {"
        " foreach ($r in @(Get-NetFirewallRule -AssociatedNetFirewallApplicationFilter $f -PolicyStore ActiveStore)) {"
        " $rules += [pscustomobject]@{ Program = $p; Enabled = [string]$r.Enabled;"
        " Direction = [string]$r.Direction; Action = [string]$r.Action; Profile = [string]$r.Profile } } } }",
        "$profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore | ForEach-Object {"
        " [pscustomobject]@{ Name = [string]$_.Name; Enabled = [string]$_.Enabled } })",
        "$active = @(); try { $active = @(Get-NetConnectionProfile | ForEach-Object { [string]$_.NetworkCategory }) }"
        " catch { $active = @() }",
        "ConvertTo-Json -Compress -Depth 4 ([pscustomobject]@{ rules = @($rules); profiles = @($profiles);"
        " active = @($active) })",
    ]
)


@dataclass(frozen=True)
class RunResult:
    code: int
    out: str
    err: str = ""


#: ``(argv, timeout_seconds, environment) -> RunResult``; may raise ``subprocess.TimeoutExpired`` or ``OSError``.
Runner = Callable[[Sequence[str], float, Mapping[str, str]], RunResult]


@dataclass(frozen=True)
class FirewallProbeResult:
    state: str
    reason: str
    program: str = ""


@dataclass(frozen=True)
class FirewallBanner:
    """What the Smart Review panel shows for a state. It is information only: nothing here gates a control."""

    state: str
    severity: str
    text: str
    reason: str = ""
    action_label: str = CHECK_AGAIN_LABEL


_BANNERS = {
    STATE_PRESENT: (SEVERITY_QUIET, TEXT_PRESENT),
    STATE_ABSENT: (SEVERITY_AMBER, TEXT_ABSENT),
    STATE_UNKNOWN: (SEVERITY_GREY, TEXT_UNKNOWN),
}


def banner_for(result: FirewallProbeResult | None) -> FirewallBanner:
    """The banner for a result; ``None`` (not yet checked) shows the grey "couldn't check" text."""

    state = result.state if result is not None and result.state in _BANNERS else STATE_UNKNOWN
    severity, text = _BANNERS[state]
    return FirewallBanner(
        state=state, severity=severity, text=text, reason=result.reason if result else ""
    )


# -- paths ---------------------------------------------------------------------------------------------------------------


def runtime_program_path(
    *,
    environ: Mapping[str, str] | None = None,
    manifest_path: Path | None = None,
    home_dir: Path | None = None,
) -> str | None:
    """The production AI root's ``b11960-cpu-vision`` executable path (a Windows path on any host), or ``None``."""

    env = os.environ if environ is None else environ
    try:
        manifest = json.loads((manifest_path or MANIFEST_PATH).read_text(encoding="utf-8"))
        builds = manifest["builds"]
        executable = next(b["executable"] for b in builds if b.get("build_id") == RUNTIME_BUILD_ID)
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None
    if not isinstance(executable, str) or not executable:
        return None
    configured = env.get("STABLENEW_AI_DIR")
    if configured:
        root = PureWindowsPath(configured)
    else:
        local = env.get("LOCALAPPDATA")
        base = (
            PureWindowsPath(local)
            if local
            else PureWindowsPath(home_dir or Path.home()) / "AppData" / "Local"
        )
        root = base / "StableNew" / "ManagedAi"
    return str(root / "runtimes" / RUNTIME_BUILD_ID / executable)


_ENV_REF = re.compile(r"%([^%]+)%")


def normalize_program(path: str, environ: Mapping[str, str]) -> str:
    """Expand ``%VAR%`` references (case-insensitive names), unify separators and fold case, for comparing programs."""

    lowered = {str(k).lower(): str(v) for k, v in environ.items()}

    def expand(match: re.Match[str]) -> str:
        return lowered.get(match.group(1).lower(), match.group(0))

    expanded = _ENV_REF.sub(expand, path.strip().strip('"'))
    return re.sub(r"[\\/]+", "\\\\", expanded).rstrip("\\").casefold()


# -- parsing -------------------------------------------------------------------------------------------------------------

_ENUM_TEXT = {"1": "true", "0": "false", "2": "outbound", "4": "block"}


def _text(value: object) -> str:
    text = str(value).strip().casefold()
    return _ENUM_TEXT.get(text, text)


def _as_list(value: object) -> list[Any]:
    if value is None or value == "":
        return []
    return value if isinstance(value, list) else [value]


def _rule_profiles(value: object) -> set[str]:
    names = {
        part.strip().casefold() for part in str(value).replace(";", ",").split(",") if part.strip()
    }
    if not names or "any" in names or "all" in names or "-1" in names or "2147483647" in names:
        return {name.casefold() for name in _PROFILE_NAMES}
    return names


def parse_probe_output(
    text: str,
    program: str,
    *,
    environ: Mapping[str, str] | None = None,
) -> FirewallProbeResult:
    """Decide the state from the query's JSON. Never raises; anything unreadable is ``unknown``."""

    env = os.environ if environ is None else environ

    def unknown(reason: str) -> FirewallProbeResult:
        return FirewallProbeResult(STATE_UNKNOWN, reason, program)

    def result(state: str, reason: str) -> FirewallProbeResult:
        return FirewallProbeResult(state, reason, program)

    try:
        data = json.loads(text.lstrip("\ufeff").strip())
    except ValueError:
        return unknown(REASON_BAD_OUTPUT)
    if not isinstance(data, dict):
        return unknown(REASON_BAD_OUTPUT)

    profiles: dict[str, bool] = {}
    for entry in _as_list(data.get("profiles")):
        if isinstance(entry, dict) and entry.get("Name"):
            profiles[str(entry["Name"]).strip().casefold()] = _text(entry.get("Enabled")) == "true"
    if not profiles:
        return unknown(REASON_PROFILES_UNREADABLE)

    wanted = normalize_program(program, env)
    matched = [
        entry
        for entry in _as_list(data.get("rules"))
        if isinstance(entry, dict)
        and normalize_program(str(entry.get("Program", "")), env) == wanted
    ]
    if not matched:
        return result(STATE_ABSENT, REASON_RULE_MISSING)
    enabled = [r for r in matched if _text(r.get("Enabled")) == "true"]
    if not enabled:
        return result(STATE_ABSENT, REASON_RULE_DISABLED)
    blocking = [
        r
        for r in enabled
        if _text(r.get("Direction")) == "outbound" and _text(r.get("Action")) == "block"
    ]
    if not blocking:
        return result(STATE_ABSENT, REASON_RULE_NOT_OUTBOUND_BLOCK)

    active = {
        _CONNECTION_TO_PROFILE[name]
        for name in (_text(item) for item in _as_list(data.get("active")))
        if name in _CONNECTION_TO_PROFILE
    }
    known_active = {name.casefold() for name in active}
    relevant = known_active or set(profiles)
    covered: set[str] = set()
    for rule in blocking:
        covered |= _rule_profiles(rule.get("Profile")) & relevant
    protected = {name for name in covered if profiles.get(name, False)}
    # The active profile(s) must all be fenced; with no readable active profile, one enabled covered profile is enough.
    fenced = relevant <= protected if known_active else bool(protected)
    if fenced:
        return result(STATE_PRESENT, REASON_RULE_FOUND)
    if any(not profiles.get(name, False) for name in covered):
        return result(STATE_ABSENT, REASON_PROFILE_DISABLED)
    return result(STATE_ABSENT, REASON_PROFILE_NOT_COVERED)


# -- running -------------------------------------------------------------------------------------------------------------


def _powershell() -> str:
    system_root = os.environ.get("SystemRoot") or r"C:\Windows"
    candidate = Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(candidate) if candidate.is_file() else ""


def probe_command(powershell: str) -> list[str]:
    """The closed argument list: fixed flags and the fixed script, nothing from the caller."""

    return [
        powershell,
        "-NoProfile",
        "-NonInteractive",
        "-NoLogo",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        POWERSHELL_SCRIPT,
    ]


def default_runner(argv: Sequence[str], timeout: float, env: Mapping[str, str]) -> RunResult:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(env),
        timeout=timeout,
        creationflags=flags,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    return RunResult(completed.returncode, completed.stdout, completed.stderr)


def probe_firewall(
    *,
    runner: Runner | None = None,
    program: str | None = None,
    system_name: str | None = None,
    environ: Mapping[str, str] | None = None,
    powershell: str | None = None,
    timeout: float = PROBE_TIMEOUT_SECONDS,
) -> FirewallProbeResult:
    """Run the read-only query once, blocking up to ``timeout``. Call it off the Tk thread. Never raises."""

    import platform

    env = dict(os.environ if environ is None else environ)
    target = program if program is not None else runtime_program_path(environ=env)
    if (system_name or platform.system()) != "Windows":
        return FirewallProbeResult(STATE_UNKNOWN, REASON_NOT_WINDOWS, target or "")
    if not target:
        return FirewallProbeResult(STATE_UNKNOWN, REASON_RUNTIME_UNKNOWN)
    shell = powershell if powershell is not None else _powershell()
    if not shell:
        return FirewallProbeResult(STATE_UNKNOWN, REASON_NO_POWERSHELL, target)
    run = runner or default_runner
    try:
        completed = run(probe_command(shell), timeout, {**env, PROGRAM_ENV: target})
    except subprocess.TimeoutExpired:
        return FirewallProbeResult(STATE_UNKNOWN, REASON_TIMEOUT, target)
    except Exception:  # noqa: BLE001 - a probe failure must never reach the dialog as an exception
        return FirewallProbeResult(STATE_UNKNOWN, REASON_QUERY_FAILED, target)
    if completed.code != 0:
        return FirewallProbeResult(STATE_UNKNOWN, REASON_QUERY_FAILED, target)
    if len(completed.out) > _OUTPUT_LIMIT:
        return FirewallProbeResult(STATE_UNKNOWN, REASON_BAD_OUTPUT, target)
    return parse_probe_output(completed.out, target, environ=env)


ResultCallback = Callable[[FirewallProbeResult], None]


class FirewallProbe:
    """Session cache around :func:`probe_firewall`. The Tk thread calls :meth:`start` / :meth:`check_again` and reads
    :attr:`result`; the query itself runs on a ``ThreadRegistry`` thread and ``on_result`` is called there."""

    def __init__(self, *, probe: Callable[[], FirewallProbeResult] | None = None) -> None:
        self._probe = probe or probe_firewall
        self._lock = threading.Lock()
        self._result: FirewallProbeResult | None = None
        self._running = False

    @property
    def result(self) -> FirewallProbeResult | None:
        with self._lock:
            return self._result

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def banner(self) -> FirewallBanner:
        return banner_for(self.result)

    def start(self, on_result: ResultCallback | None = None) -> bool:
        """Check once per session: a cached result is delivered at once, a check in flight is not duplicated.

        Returns ``True`` when a new check was started."""

        cached = self.result
        if cached is not None:
            if on_result is not None:
                on_result(cached)
            return False
        return self._spawn(on_result)

    def check_again(self, on_result: ResultCallback | None = None) -> bool:
        """The **Check again** button: discard nothing until the new answer arrives; ignored while one is running."""

        return self._spawn(on_result)

    def _spawn(self, on_result: ResultCallback | None) -> bool:
        with self._lock:
            if self._running:
                return False
            self._running = True
        try:
            ThreadRegistry().spawn(
                self._work,
                args=(on_result,),
                name="SmartReviewFirewallProbe",
                purpose="Read-only Windows Firewall rule check for Smart Review",
            )
        except Exception:  # noqa: BLE001 - registry closed (shutting down): nothing to show
            with self._lock:
                self._running = False
            return False
        return True

    def _work(self, on_result: ResultCallback | None) -> None:
        try:
            result = self._probe()
        except Exception:  # noqa: BLE001
            result = FirewallProbeResult(STATE_UNKNOWN, REASON_QUERY_FAILED)
        with self._lock:
            self._result = result
            self._running = False
        if on_result is not None:
            try:
                on_result(result)
            except Exception:  # noqa: BLE001 - a UI callback must not kill the worker
                logger.warning("Smart Review firewall probe callback failed", exc_info=True)
