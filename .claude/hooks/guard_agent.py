"""PreToolUse guard for Agent (subagent) calls: work packages go to child sessions, never to subagents.

Owner decision (2026-12-07): every feature or fix package that ends in its own branch or PR is built in a
child session (``start_session`` with a brief from the brief skill), never in an Agent-tool subagent, a fork
included. A subagent runs inside the parent's context and turn, cannot be opened, steered or reviewed on its
own, and its report lands in the parent's context; the 2026-12-07 efficiency review found builder subagents
were the main remaining token leak.

The guard blocks an Agent call when the subagent type is not one of the read-only or purpose-built agents in
``ALLOWED_TYPES`` and the call looks like a package: it asks for its own worktree or remote copy
(``isolation``), or its prompt contains a package marker (``PACKAGE_MARKERS``: committing, pushing, opening a
PR, a ``claude/`` branch, ``git worktree add``, the PR gate). A marker right after a negation ("never push",
"do not run git push") does not count, so read-only reviews can say what they must not do. Lookups, research,
reviews and planning pass.

``evaluate()`` is the whole decision, so tests and the session-start health check call it in-process. As a
hook, exit code 2 blocks the call and shows stderr to Claude. It fails closed: unreadable input or an error
inside the guard blocks the call too (``.claude/settings.json`` covers a missing interpreter).
"""

from __future__ import annotations

import json
import re
import sys

sys.dont_write_bytecode = True

AGENT_TOOLS = {"agent", "task"}  # "Task" is the tool's older name
ALLOWED_TYPES = {
    "lookup",
    "explorer",
    "gate-runner",
    "explore",
    "plan",
    "claude-code-guide",
    "web-fetch",
    "statusline-setup",
}
ISOLATED = {"worktree", "remote"}
GIT = r"\bgit\s+(?:-C\s+\S+\s+)?"
PACKAGE_MARKERS = (
    (re.compile(GIT + r"commit\s+-", re.I), "runs git commit"),
    (
        re.compile(
            r"\bcommit\s+(?:your|the|these|all|its)\s+(?:changes|work|fix|edits)\b|\bcommit\s+locally\b",
            re.I,
        ),
        "asks for a commit",
    ),
    (re.compile(r"\byou\s+may\s+commit\b", re.I), "authorizes commits"),
    (re.compile(GIT + r"push\b|\bpush\s+(?:the|your|this)\s+branch\b", re.I), "asks for a push"),
    (re.compile(r"\bgh\s+pr\s+(?:create|ready|merge)\b", re.I), "opens or merges a pull request"),
    (
        re.compile(r"\bopen\s+(?:a|an|the)\s+(?:draft\s+)?(?:PR|pull\s+request)\b", re.I),
        "opens a pull request",
    ),
    (re.compile(GIT + r"worktree\s+add\b", re.I), "creates a worktree"),
    (re.compile(r"(?<![\w./\\-])claude/\w[\w.-]*", re.I), "names a claude/ branch"),
    (re.compile(r"\brun_pr_gate\b", re.I), "runs the PR gate"),
)
NEGATION = re.compile(r"\b(?:not|never|no|don't|dont|without|nor)\b[^.;:\n]*$", re.I)
NEGATION_REACH = 40  # characters before a marker searched for a negation on the same clause


def package_marker(prompt: str) -> str | None:
    """What makes the prompt look like a work package, or None."""
    for pattern, label in PACKAGE_MARKERS:
        for match in pattern.finditer(prompt):
            before = prompt[max(0, match.start() - NEGATION_REACH) : match.start()]
            if not NEGATION.search(before):
                return f"{label} ({match.group(0).strip()!r})"
    return None


def evaluate(tool_name: str, tool_input: dict) -> str | None:
    """The reason this call must be blocked, or None to let it run."""
    if tool_name.lower() not in AGENT_TOOLS:
        return None
    kind = str(tool_input.get("subagent_type") or "general-purpose").strip()
    if kind.lower() in ALLOWED_TYPES:
        return None
    isolation = str(tool_input.get("isolation") or "").strip().lower()
    if isolation in ISOLATED:
        why = f"asks for isolation {isolation!r}"
    else:
        why = package_marker(str(tool_input.get("prompt") or ""))
        if why is None:
            return None
    return (
        f"Blocked: this {kind} Agent call looks like a work package (it {why}). Feature and fix packages that "
        "end in their own branch or PR are built in a child session, never in an Agent subagent or fork: start "
        "one with mcp__ccd_session__start_session and a brief from the brief skill (split a large package into "
        "several sessions). Subagents are for results you need this turn that commit nothing: explorer, Explore, "
        "Plan, gate-runner, claude-code-guide, web-fetch, or a read-only research or review prompt. Rule: "
        "docs/ai/workflows/ORCHESTRATED_SESSIONS.md; hook: .claude/hooks/guard_agent.py."
    )


def block(reason: str) -> None:
    print(reason, file=sys.stderr)
    sys.exit(2)


def main() -> None:
    try:
        payload = json.load(sys.stdin)
        tool_name = payload["tool_name"]
        tool_input = payload["tool_input"]
        if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
            raise TypeError("tool_name must be a string and tool_input an object")
        reason = evaluate(tool_name, tool_input)
    except Exception as error:  # noqa: BLE001 - a guard that cannot judge must block, not allow
        block(
            f"Blocked: guard_agent could not check this call ({type(error).__name__}: {error}). "
            "Fix .claude/hooks/guard_agent.py or report it to the owner."
        )
        return
    if reason:
        block(reason)


if __name__ == "__main__":
    main()
