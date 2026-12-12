"""The checked-in Claude Code setup: the guard hook, the deny rules and the pinned agents.

The hook is exercised with sample input only; no git or gh command in this file is ever run.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude" / "hooks" / "guard_agent.py"
SETTINGS = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
HANDLER = SETTINGS["hooks"]["PreToolUse"][0]["hooks"][0]


def _bash() -> str | None:
    """Git Bash on Windows (never the WSL launcher in System32), bash elsewhere."""
    if os.name != "nt":
        return shutil.which("bash")
    git = shutil.which("git")
    if git:
        for parent in Path(git).parents:
            if (parent / "bin" / "bash.exe").is_file():
                return str(parent / "bin" / "bash.exe")
    return None


def _agent_call(**tool_input: str) -> str:
    return json.dumps({"tool_name": "Agent", "tool_input": tool_input})


ALLOWED = [
    _agent_call(subagent_type="explorer", prompt="Where is the queue? Never git push."),
    _agent_call(subagent_type="gate-runner", prompt="Run run_pr_gate in the worktree."),
    _agent_call(prompt="Review the diff. Do not run git push or commit."),
    json.dumps({"tool_name": "Read", "tool_input": {"file_path": "README.md"}}),
]
DENIED = [
    _agent_call(prompt="Fix the bug, then git push the branch."),
    _agent_call(prompt="Build it and open a draft PR."),
    _agent_call(subagent_type="fork", prompt="Continue on claude/some-branch."),
    _agent_call(prompt="Look around.", isolation="worktree"),
]
UNREADABLE = [
    "",
    "not json",
    "[]",
    '{"tool_name": "Agent"}',
    '{"tool_name": "Agent", "tool_input": "x"}',
]


def _run(command: list[str], payload: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT)}
    return subprocess.run(
        command, input=payload, capture_output=True, text=True, env=env, timeout=60
    )


def _as_script(payload: str) -> subprocess.CompletedProcess[str]:
    return _run([sys.executable, "-B", str(HOOK)], payload)


def _as_configured(payload: str) -> subprocess.CompletedProcess[str]:
    bash = _bash()
    if bash is None:
        pytest.skip("no bash to run the configured hook command")
    return _run([bash, "-c", HANDLER["command"]], payload)


@pytest.mark.parametrize("run", [_as_script, _as_configured])
@pytest.mark.parametrize("payload", ALLOWED)
def test_guard_agent_allows(run, payload) -> None:
    result = run(payload)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("run", [_as_script, _as_configured])
@pytest.mark.parametrize("payload", DENIED + UNREADABLE)
def test_guard_agent_blocks_with_a_message(run, payload) -> None:
    result = run(payload)
    assert result.returncode == 2
    assert result.stderr.startswith("Blocked: ")


def test_configured_hook_blocks_when_the_script_is_missing(tmp_path) -> None:
    bash = _bash()
    if bash is None:
        pytest.skip("no bash to run the configured hook command")
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path)}
    result = subprocess.run(
        [bash, "-c", HANDLER["command"]],
        input=ALLOWED[0],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert result.returncode == 2
    assert HANDLER["onFailure"] == "block"


# -- deny rules ---------------------------------------------------------------------------------------------------


def _pattern(rule: str) -> re.Pattern[str]:
    """Claude Code's documented wildcard matching: ``*`` is any text; a lone trailing `` *`` is optional."""
    if rule.endswith(":*"):
        rule = rule[:-2] + " *"
    optional_tail = rule.endswith(" *") and rule.count("*") == 1
    body = ".*".join(re.escape(part) for part in (rule[:-2] if optional_tail else rule).split("*"))
    return re.compile(body + (r"(?: .*)?" if optional_tail else ""), re.S)


def _denied(tool: str, command: str) -> bool:
    prefix = f"{tool}("
    return any(
        _pattern(rule[len(prefix) : -1]).fullmatch(command)
        for rule in SETTINGS["permissions"]["deny"]
        if rule.startswith(prefix)
    )


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "command",
    [
        "git push --force",
        "git push --force-with-lease origin claude/x",
        "git push origin claude/x -f",
        "git push origin +claude/x",
        "git -C ../wt push --force origin claude/x",
        "git push origin main",
        "git push -u origin main",
        "git push origin HEAD:main",
        "git push origin claude/x:refs/heads/main",
        "git push origin --delete claude/x",
        "git push -d origin claude/x",
        "git push origin :claude/x",
        "git rebase",
        "git rebase -i HEAD~3",
        "git pull --rebase origin main",
        "git commit --amend --no-edit",
        "git filter-branch --all",
        "gh pr merge 12 --admin",
        "gh pr merge 12 --squash --auto",
    ],
)
def test_deny_rules_cover(tool, command) -> None:
    assert _denied(tool, command)


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "command",
    [
        "git push",
        "git push -u origin claude/x",
        "git push origin claude/main-menu",
        "git push origin HEAD:claude/x",
        "git -C ../wt push origin claude/x",
        "git fetch origin main",
        "git merge origin/main",
        "git commit -m fix",
        "gh pr create --draft",
        "gh pr merge 12",
    ],
)
def test_deny_rules_leave_normal_work(tool, command) -> None:
    assert not _denied(tool, command)


def test_project_settings_carry_deny_rules_only() -> None:
    assert set(SETTINGS["permissions"]) == {"deny"}
    assert set(SETTINGS) == {"$schema", "permissions", "hooks"}


@pytest.mark.parametrize(
    ("name", "model"), [("gate-runner", "claude-sonnet-5-5"), ("explorer", "claude-haiku-5-5")]
)
def test_agents_pin_model_and_effort(name, model) -> None:
    lines = (ROOT / ".claude" / "agents" / f"{name}.md").read_text(encoding="utf-8").splitlines()
    front = lines[1 : lines.index("---", 1)]
    assert {f"name: {name}", f"model: {model}", "effort: medium"} <= set(front)
