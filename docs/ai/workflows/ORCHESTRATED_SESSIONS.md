# StableNew orchestrated sessions

[AGENTS.md](../../../AGENTS.md) is the authority (section 7, token discipline). This page is the procedure for one session that
starts others, and it applies [AI_MODEL_SELECTION.md](../../AI_MODEL_SELECTION.md) to each child.

## Every child gets its own model and effort

An orchestrator applies the model matrix to every child session and subagent it starts. A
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

## Keep the orchestrator context small

Every turn re-reads the whole conversation; cached tokens are cheaper but still count toward plan usage. On 2026-11-29 an
orchestrator at 80% of a 1M context re-read about 800k tokens per turn, even for one-line CI updates. A long-running
orchestrator asks the owner to `/compact`, or hands off to a fresh orchestrator with a short brief (open PRs, sessions in
flight, pending owner items), at about 40-50% context instead of waiting for the automatic compact near 97%. Everything
needed to continue lives in the repository, PR bodies and handoff notes.

## Keep child sessions small too

In the week to 2026-11-29, child sessions used about three-quarters of all tokens, and the busiest re-read 280k-540k
tokens per turn, as much as the orchestrator. A session cannot compact itself, so the orchestrator manages this:

- one work package per child session; archive it after its PR merges instead of reusing it for unrelated follow-ups;
- when a child reports, check its context (`get_usage` with its session id). Under about 40%, send CI failures and
  review comments back to it. Past about 50% with real work left, have it commit its work in progress, then start a
  fresh session with a short brief (branch, PR, the failing test or remaining step);
- fix a small CI failure (a few lines) in the orchestrator rather than waking a large child for it.

## Merge order: re-run CI after a related merge

A clean trial merge shows the text combines, not that the code still works. On 2026-11-29 two PRs each passed CI and
merged minutes apart, and together broke main: one added an object built without `__init__`, the other added a field
set only in `__init__`. When a PR touches a file or module that another PR has changed on `main` since its CI ran,
merge `main` into it and let CI pass again before merging.
