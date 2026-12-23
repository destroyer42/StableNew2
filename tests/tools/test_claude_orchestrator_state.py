"""The orchestrator skill and its SessionStart hook (.claude/hooks/orchestrator_state.py).

The hook reads a state file made in ``tmp_path``; the real one on the PC is never opened.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pytestmark = pytest.mark.tool_nightly

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude" / "hooks" / "orchestrator_state.py"
SKILL = (ROOT / ".claude" / "skills" / "orchestrator" / "SKILL.md").read_text(encoding="utf-8")
SETTINGS = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
ENTRY = SETTINGS["hooks"]["SessionStart"][0]
WAVE_LINE = "I've finished this wave, recommend fresh Orchestrator."
SESSION = "11111111-2222-4333-8444-555555555555"
STATE = f"""# StableNew orchestrator state
Orchestrator: claude:{SESSION} / local_abc, since 2026-12-14T08:00-05:00

## Rob's standing answers
2026-12-14 | "yes \N{EN DASH} warn" | VIDEO-LIMITS-WARN
"""


def _bash() -> str | None:
    """Git Bash on Windows (never the WSL launcher in System32), bash elsewhere."""
    if os.name != "nt":
        return shutil.which("bash")
    git = shutil.which("git")
    for parent in Path(git).parents if git else ():
        if (parent / "bin" / "bash.exe").is_file():
            return str(parent / "bin" / "bash.exe")
    return None


def _run(command: list[str], payload: str, state: Path, project: Path = ROOT) -> str:
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project), "SN_ORCHESTRATOR_STATE": str(state)}
    env["SN_RATING_FOLDER"] = str(state.parent / "rating_tasks")  # never this PC's own sets
    result = subprocess.run(
        command, input=payload, capture_output=True, text=True, env=env, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    return result.stdout


def _as_script(payload: str, state: Path) -> str:
    return _run([sys.executable, "-B", str(HOOK)], payload, state)


def _as_configured(payload: str, state: Path) -> str:
    bash = _bash()
    if bash is None:
        pytest.skip("no bash to run the configured hook command")
    return _run([bash, "-c", ENTRY["hooks"][0]["command"]], payload, state)


def _context(output: str) -> str:
    body = json.loads(output)["hookSpecificOutput"]
    assert body["hookEventName"] == "SessionStart"
    return body["additionalContext"]


def _payload(session: str = SESSION, transcript: Path | str = "") -> str:
    return json.dumps(
        {"session_id": session, "transcript_path": str(transcript), "source": "compact"}
    )


@pytest.fixture
def state(tmp_path) -> Path:
    path = tmp_path / "orchestrator-state.md"
    path.write_text(STATE, encoding="utf-8")
    return path


def _transcript(tmp_path: Path, ages: list[timedelta]) -> Path:
    now = datetime.now(UTC)
    records = [{"type": "user", "message": 'the text "compact_boundary" in a chat'}]
    for age in ages:
        stamp = (now - age).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        records.append({"type": "system", "subtype": "compact_boundary", "timestamp": stamp})
    path = tmp_path / "transcript.jsonl"
    path.write_text("not json\n" + "\n".join(map(json.dumps, records)) + "\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("run", [_as_script, _as_configured])
def test_the_orchestrator_gets_its_state_back(run, state) -> None:
    context = _context(run(_payload(), state))
    assert STATE in context
    assert "compact 1 of this session" in context
    assert WAVE_LINE not in context


@pytest.mark.parametrize("run", [_as_script, _as_configured])
def test_other_sessions_and_bad_input_stay_silent(run, state, tmp_path) -> None:
    assert run(_payload(session="99999999-2222-4333-8444-555555555555"), state) == ""
    assert run(_payload(session=""), state) == ""
    assert run(_payload(), tmp_path / "missing.md") == ""
    for payload in ("", "not json", "[]"):
        assert run(payload, state) == ""


def test_a_session_named_elsewhere_in_the_file_is_not_the_orchestrator(state) -> None:
    worker = "99999999-2222-4333-8444-555555555555"
    state.write_text(f"{STATE}\n## Running\nAUDIT-1 | claude:{worker}\n", encoding="utf-8")
    assert _as_script(_payload(session=worker), state) == ""


@pytest.mark.parametrize(
    ("ages", "number", "due"),
    [
        ([timedelta(hours=1)], 2, False),
        ([timedelta(hours=2), timedelta(hours=1)], 3, True),
        # The record of the compaction being handled now may already be written; it is not counted twice.
        ([timedelta(hours=1), timedelta(seconds=1)], 2, False),
    ],
)
def test_the_third_compact_says_a_fresh_orchestrator_is_due(
    tmp_path, state, ages, number, due
) -> None:
    context = _context(_as_script(_payload(transcript=_transcript(tmp_path, ages)), state))
    assert f"compact {number} of this session" in context
    assert (WAVE_LINE in context) is due


def test_a_long_state_file_is_cut_with_a_note(state) -> None:
    state.write_text(STATE + "x" * 20_000, encoding="utf-8")
    context = _context(_as_script(_payload(), state))
    assert len(context) == 9000
    assert "cut here; read the rest in" in context[-400:]


def test_a_missing_script_never_holds_up_a_session(state, tmp_path) -> None:
    bash = _bash()
    if bash is None:
        pytest.skip("no bash to run the configured hook command")
    assert (
        _run([bash, "-c", ENTRY["hooks"][0]["command"]], _payload(), state, project=tmp_path) == ""
    )


def test_the_hook_runs_after_a_compaction_only() -> None:
    assert [entry["matcher"] for entry in SETTINGS["hooks"]["SessionStart"]] == ["compact"]


def test_the_skill_names_what_exists_and_the_agreed_lines() -> None:
    description = next(line for line in SKILL.splitlines() if line.startswith("description: "))
    assert "You are the new Orchestrator" in description
    assert f'"{WAVE_LINE}"' in SKILL
    assert "\nOrchestrator: claude:<session id>" in SKILL
    assert ".claude/skills/orchestrator/SKILL.md" in (ROOT / "CLAUDE.md").read_text(
        encoding="utf-8"
    )
    for name in re.findall(r"`((?:docs|\.claude)/[^`<]+\.(?:md|py))`", SKILL):
        assert (ROOT / name).is_file(), name


def test_rating_sets_that_need_attention_are_named_and_nothing_else(tmp_path: Path) -> None:
    state = tmp_path / "state.md"
    state.write_text(STATE, encoding="utf-8")
    payload = json.dumps({"session_id": SESSION})

    assert "To Rate" not in _as_script(payload, state)

    stuck = tmp_path / "rating_tasks" / "stuck-set.json"
    stuck.parent.mkdir()
    stuck.write_text("{}", encoding="utf-8")
    os.utime(stuck, (0, 0))
    context = json.loads(_as_script(payload, state))["hookSpecificOutput"]["additionalContext"]

    assert "- stuck-set: waiting to go to the phone" in context
