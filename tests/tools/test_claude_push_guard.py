"""The push guard (.claude/hooks/guard_push.py): no push whose target is main, wherever it is run from.

Nothing is pushed: each sample is text handed to the guard, which only reads temporary repositories with no remote.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.tool_nightly

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude" / "hooks" / "guard_push.py"
SETTINGS = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
(ENTRY,) = [
    entry for entry in SETTINGS["hooks"]["PreToolUse"] if entry["matcher"] == "Bash|PowerShell"
]
HANDLER = ENTRY["hooks"][0]
TOOLS = ["Bash", "PowerShell"]

_spec = importlib.util.spec_from_file_location("guard_push", HOOK)
assert _spec and _spec.loader
guard_push = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard_push)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, timeout=60)


@pytest.fixture(scope="module")
def repos(tmp_path_factory) -> dict[str, Path]:
    """Repositories on main, on a feature branch that tracks main, and detached."""
    base = tmp_path_factory.mktemp("repos")
    made: dict[str, Path] = {}
    for name in ("main", "feature", "detached", "upstream", "matching", "configured"):
        repo = base / name
        repo.mkdir()
        _git(repo, "init", "-q", "-b", "main")
        _git(
            repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x", "--allow-empty"
        )
        _git(repo, "config", "push.default", "simple")
        _git(repo, "branch", "claude/other")
        if name != "main":
            _git(repo, "switch", "-q", "-c", "claude/x")
            _git(repo, "config", "branch.claude/x.remote", "origin")
            _git(repo, "config", "branch.claude/x.merge", "refs/heads/main")
        made[name] = repo
    _git(made["detached"], "switch", "-q", "--detach")
    _git(made["upstream"], "config", "push.default", "upstream")
    _git(made["matching"], "config", "push.default", "matching")
    _git(made["configured"], "config", "remote.origin.push", "refs/heads/claude/x:refs/heads/main")
    return made


def _verdict(tool: str, command: str, cwd: Path) -> str | None:
    return guard_push.evaluate(tool, {"command": command}, str(cwd))


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    "command",
    [
        "git push",
        "git push origin",
        "git push -u origin",
        "git push origin HEAD",
        "git push origin @",
        "git push origin main",
        "git push origin HEAD:main",
        "git push origin claude/x:refs/heads/main",
        "git push origin heads/main",
        "git -c core.x=1 push",
        "git -c core.x=1 push --force origin claude/x",
        "git -c core.x=1 -c core.y=2 push -f",
        "git push -uf origin claude/x",
        "git push --forc origin claude/x",
        "git push --force-with-lease origin claude/x",
        "git push origin +claude/x",
        "git push origin :claude/x",
        "git push --delete origin claude/x",
        "git push --all origin",
        "git push --mirror",
        "git push origin $BRANCH",
        "git fetch && git push",
        "git status; git push origin HEAD 2>&1 | tail -3",
        'GH_TOKEN="$(gh auth token --user someone)" git push',
        'echo "$(git push)"',
        "/usr/bin/git push",
    ],
)
def test_denied_on_main(repos, tool, command) -> None:
    assert _verdict(tool, command, repos["main"])


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    "command",
    [
        "git push -u origin claude/x",
        "git push origin claude/main-menu",
        "git push origin HEAD:claude/x",
        "git push origin main:claude/x",
        "git push origin --tags",
        "git push origin tag v1",
        "git -c core.x=1 push origin claude/x",
        "git switch claude/other && git push origin HEAD",
        "git checkout -b claude/new && git push -u origin HEAD",
        "git checkout claude/other; git push",
        "git stash push -m wip",
        "git log --grep push",
        "echo 'git push origin main'",
        "git commit -m 'never git push origin main'",
        "gh pr create --title push",
    ],
)
def test_allowed_on_main(repos, tool, command) -> None:
    assert _verdict(tool, command, repos["main"]) is None


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    "command",
    [
        "git push",
        "git push origin",
        "git push origin HEAD",
        "git push -u origin HEAD 2>&1",
        "git push -o ci.variable=1 origin HEAD",
    ],
)
def test_head_of_a_feature_branch_is_allowed(repos, tool, command) -> None:
    assert _verdict(tool, command, repos["feature"]) is None


@pytest.mark.parametrize(
    ("name", "command"),
    [
        ("detached", "git push"),
        ("detached", "git push origin HEAD"),
        ("upstream", "git push"),
        ("upstream", "git push origin HEAD"),
        ("upstream", "git push origin claude/x"),
        ("matching", "git push"),
        ("configured", "git push"),
        ("feature", "git checkout main && git push"),
        ("feature", "git switch main; git push origin HEAD"),
    ],
)
def test_denied_because_of_the_repository(repos, name, command) -> None:
    assert _verdict("Bash", command, repos[name])


def test_the_directory_the_command_moves_to_decides(repos) -> None:
    main, feature = repos["main"].as_posix(), repos["feature"].as_posix()
    for command in (
        f"git -C {main} push",
        f"cd {main} && git push",
        f'bash -c "cd {main}; git push"',
    ):
        assert _verdict("Bash", command, repos["feature"]), command
    for command in (
        f"git -C {feature} push",
        f"cd '{feature}' && git push",
        f"(cd {main}); git -C ../feature push",
    ):
        assert _verdict("Bash", command, repos["feature" if "(" in command else "main"]) is None, (
            command
        )
    assert _verdict("PowerShell", f"Set-Location -Path '{main}'; git push", repos["feature"])
    assert _verdict("PowerShell", f"Set-Location '{feature}'; git push", repos["main"]) is None


def test_an_unknown_directory_is_refused_only_when_the_branch_decides(repos) -> None:
    assert _verdict("Bash", 'cd "$WT" && git push', repos["feature"])
    assert _verdict("Bash", 'cd "$WT" && git push origin claude/x', repos["feature"]) is None


def test_multi_line_commands(repos) -> None:
    heredoc = (
        "git commit -F - <<'EOF'\nit's done\ngit push origin main\nEOF\ngit push origin claude/x"
    )
    assert _verdict("Bash", heredoc, repos["main"]) is None
    assert _verdict("Bash", heredoc + "\ngit push", repos["main"])
    here_string = "git commit -m @'\nit's done\ngit push origin main\n'@\ngit push origin claude/x"
    assert _verdict("PowerShell", here_string, repos["main"]) is None
    assert _verdict("Bash", "git push \\\n  origin main", repos["feature"])
    assert _verdict("PowerShell", "git push `\n  origin main", repos["feature"])


def test_other_tools_and_other_commands_pass(repos) -> None:
    assert (
        guard_push.evaluate("Read", {"command": "git push origin main"}, str(repos["main"])) is None
    )
    assert _verdict("Bash", 'echo "unclosed', repos["main"]) is None


def test_an_unreadable_push_is_refused(repos) -> None:
    assert _verdict("Bash", 'git push origin "claude/x', repos["feature"])


def _payload(command: str, cwd: Path) -> str:
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)})


@pytest.mark.parametrize(
    ("raw", "code"),
    [("", 0), ("not json", 0), ("not json git push", 2), ('{"tool_name": "x", "push": 1}', 2)],
)
def test_unreadable_input_blocks_only_a_push(raw, code) -> None:
    result = subprocess.run(
        [sys.executable, str(HOOK)], input=raw, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == code, result.stderr


def _bash() -> str | None:
    """Git Bash on Windows (never the WSL launcher in System32), bash elsewhere."""
    git = shutil.which("git") if os.name == "nt" else None
    if git is None:
        return None if os.name == "nt" else shutil.which("bash")
    found = [parent / "bin" / "bash.exe" for parent in Path(git).parents]
    return next((str(path) for path in found if path.is_file()), None)


def _configured(payload: str, project: Path) -> subprocess.CompletedProcess[str]:
    bash = _bash()
    if bash is None:
        pytest.skip("no bash to run the configured hook command")
    return subprocess.run(
        [bash, "-c", HANDLER["command"]],
        input=payload,
        capture_output=True,
        text=True,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
        timeout=60,
    )


def test_the_configured_hook_allows_and_blocks(repos) -> None:
    assert _configured(_payload("git push", repos["feature"]), ROOT).returncode == 0
    denied = _configured(_payload("git push", repos["main"]), ROOT)
    assert denied.returncode == 2
    assert "main is checked out" in denied.stderr


def test_the_configured_hook_fails_closed_for_pushes_only(tmp_path, repos) -> None:
    assert _configured(_payload("git push", repos["feature"]), tmp_path).returncode == 2
    assert _configured(_payload("git status", repos["main"]), tmp_path).returncode == 0
    assert "onFailure" not in HANDLER  # it would block every shell command, not only pushes
