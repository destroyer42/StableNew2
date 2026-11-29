# StableNew orchestrated sessions

[AGENTS.md](../../../AGENTS.md) is the authority (section 7, token discipline). This page is the procedure for one session that
starts others, and it applies [AI_MODEL_SELECTION.md](../../AI_MODEL_SELECTION.md) to each child.

## Every child gets its own model and effort

An orchestrator (one session that starts others) applies this file to every child session and subagent it starts. A
child never inherits the orchestrator's model or effort by default; the brief sets both and names them, and the
child's report states what it ran on.

| Typical orchestrated task | Claude Code |
|---|---|
| Read-only lookup, inventory, log or ledger reading | Haiku 5.5 Medium |
| CI or test fix, doc, seed or fixture change, merge or restack help | Sonnet 5.5 Medium |
| Known-root-cause bug with clear evidence; a small UI change in an established pattern | Sonnet 5.5 Medium/High |
| A feature package inside known architecture | Sonnet 5.5 High |
| GPU or evaluation runs through existing harnesses (mostly waiting) | Sonnet 5.5 Medium |
| Protocol, persistence, sequence-admission or ownership design; large refactors | Opus 5.5 High |

Rework is the largest avoidable cost of parallel work. On 2026-11-28/29 every child inherited Opus at full effort, and
several phone packages ran in parallel that each added the same `REVIEW_GATEWAY.md` section and `STATUS.md` line. The
result was a chain of conflict merges and CI re-runs, plus 80-minute local full suites that hosted CI repeated anyway.
So:

- assign shared section numbers and `STATUS.md` lines (cap 150) before parallel packages start;
- run packages that touch the same core files one after another;
- children run focused suites plus `tools/ci/run_pr_gate.py`; hosted CI is the full-suite gate;
- do small merges, conflict fixes and publishing in the orchestrator rather than starting a session for them;
- check the plan's usage before a new tranche, and past about 60% of the weekly limit, finish what is in flight first.
