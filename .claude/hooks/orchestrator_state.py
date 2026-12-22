"""SessionStart hook (matcher ``compact``): give the StableNew orchestrator its state file back after a compaction.

The state file lives on the PC (``~/qual/orchestrator-state.md``, or ``SN_ORCHESTRATOR_STATE``) and is never committed: this
repository is public. ``.claude/skills/orchestrator/SKILL.md`` says what it holds. The hook prints it only to the session
its ``Orchestrator:`` line names, so package sessions stay quiet. It adds the rating sets that need attention. It writes nothing, and on any problem it prints nothing
and exits 0: it must never hold up a session.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

#: Claude Code cuts hook context at about 10,000 characters.
MAX_CHARS = 9000
#: From this compact on, the orchestrator is told to close its wave at the next natural stop.
COMPACTS_PER_WAVE = 3
#: A compact record this young belongs to the compaction being handled now (it may be on disk already, or not yet).
CURRENT = timedelta(minutes=2)


def state_path() -> Path:
    return Path(
        os.environ.get("SN_ORCHESTRATOR_STATE") or Path.home() / "qual" / "orchestrator-state.md"
    )


def names_session(state: str, session_id: str) -> bool:
    owner = next((line for line in state.splitlines() if line.startswith("Orchestrator:")), "")
    return bool(session_id) and session_id in owner


def compact_number(transcript: str, now: datetime) -> int:
    """Which compact of this session this is, counted from the records in its transcript."""
    earlier = 0
    try:
        with open(transcript, "rb") as lines:
            for line in lines:
                if b'"compact_boundary"' not in line:
                    continue
                try:
                    record = json.loads(line)
                    if (
                        record.get("type") != "system"
                        or record.get("subtype") != "compact_boundary"
                    ):
                        continue
                    at = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00"))
                    earlier += now - at > CURRENT
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    except OSError:
        pass
    return earlier + 1


def rating_lines() -> list[str]:
    """RATING-LOOP-1: unread and stuck rating sets (``tools/rating_inbox.py``); nothing on any problem."""
    try:
        source = Path(__file__).resolve().parents[2] / "tools" / "rating_inbox.py"
        spec = importlib.util.spec_from_file_location("sn_rating_inbox", source)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module  # dataclasses look their module up here
        spec.loader.exec_module(module)
        return module.hook_lines()
    except Exception:  # noqa: BLE001  (fail open: the state matters more than these lines)
        return []


def message(state: str, path: Path, compact: int) -> str:
    head = (
        f"You are the StableNew orchestrator, and this was compact {compact} of this session. Before you act, read the "
        "orchestrator skill again (.claude/skills/orchestrator/SKILL.md on origin/main) and check the state below against "
        "GitHub and the session list. GitHub wins over this file; this file wins over the chat summary.\n"
    )
    if compact >= COMPACTS_PER_WAVE:
        head += (
            "A fresh orchestrator is due: at the next natural stop, close the wave as the skill says and tell Rob "
            '"I\'ve finished this wave, recommend fresh Orchestrator."\n'
        )
    head += "".join(f"{line}\n" for line in rating_lines())
    head += f"\n--- {path} ---\n"
    cut = f"\n[cut here; read the rest in {path}, then shorten the file]"
    room = MAX_CHARS - len(head)
    return head + (state if len(state) <= room else state[: room - len(cut)] + cut)


def main() -> None:
    payload = json.load(sys.stdin)
    path = state_path()
    state = path.read_text(encoding="utf-8")
    if not names_session(state, payload.get("session_id") or ""):
        return
    now = datetime.now(timezone.utc)  # noqa: UP017  (datetime.UTC needs Python 3.11; the launcher accepts 3.10)
    compact = compact_number(payload.get("transcript_path") or "", now)
    context = message(state, path, compact)
    print(
        json.dumps(
            {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}}
        )
    )


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001  (fail open: a missing or unreadable file must not hold up a session)
        pass
