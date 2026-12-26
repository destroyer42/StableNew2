# StableNew orchestrated sessions

[AGENTS.md](../../../AGENTS.md) is the authority (section 7, token discipline). This page is the procedure for one session that
starts others; the [orchestrator skill](../../../.claude/skills/orchestrator/SKILL.md) says how that session takes over,
keeps its state and stops; its [traps page](ORCHESTRATOR_TRAPS.md) lists what goes wrong. It applies [AI_MODEL_SELECTION.md](../../AI_MODEL_SELECTION.md) to each child.

## Every child gets its own model and effort

Default: Sonnet 5.6 or Opus 5.6 at Medium; Haiku 5.5 for really simple jobs; Low for docs, small fixes, scripts and GPU
runs; High only for tricky work such as the queue, saved data or the Mac (owner, 2026-12-21).

An orchestrator applies the model matrix to every child session and subagent it starts. A
child never inherits the orchestrator's model or effort by default; the brief sets both and names them, and the
child's report states what it ran on. For Codex children use the [Codex column](../../AI_MODEL_SELECTION.md#selection-matrix-starting-heuristic)
by difficulty, including for handoffs from Claude. Check availability before launch and record substitutions.

| Typical orchestrated task | Claude Code |
|---|---|
| Read-only lookup, inventory, log or ledger reading | Haiku 5.5 Medium |
| CI or test fix, doc, seed or fixture change, merge or restack help | Sonnet 5.6 Low |
| Known-root-cause bug with clear evidence; a small UI change in an established pattern | Sonnet 5.6 Medium |
| A feature package inside known architecture | Sonnet 5.6 Medium |
| GPU or evaluation runs through existing harnesses, CI watching, other script-running jobs (mostly waiting) | Sonnet 5.6 Low |
| Protocol, persistence, sequence-admission or ownership design; large refactors | Opus 5.6 High |

Rework is the largest avoidable cost of parallel work. On 2026-11-28/29 every child inherited Opus at full effort, and
several phone packages ran in parallel that each added the same `REVIEW_GATEWAY.md` section and `STATUS.md` line. The
result was a chain of conflict merges and CI re-runs, plus 80-minute local full suites that hosted CI repeated anyway.
So:

- keep 5 to 10 package sessions running (owner, 2026-12-25); one whose pull request is in CI makes room for the next;
- build every work package that ends in its own branch or PR in a child session, never in an Agent-tool subagent or fork
  (split a large package across several sessions); the repository's `.claude/hooks/guard_agent.py` hook blocks Agent calls that
  look like a package;
- assign shared section numbers and `STATUS.md` lines (cap 150) before parallel packages start;
- run packages that touch the same core files one after another;
- children run focused suites plus `tools/ci/run_pr_gate.py`; hosted CI is the full-suite gate. The gate goes through
  the repository's `.claude/agents/gate-runner.md` agent where the child can start one; otherwise the child sends the
  gate's output to a file and reads only the verdict and the failures, never the whole log;
- children search large documents (`REVIEW_GATEWAY.md`, `IMAGE_PIPELINE.md`, `VIDEO_PIPELINE.md`, design documents) for
  the sections their package needs instead of reading them whole, and briefs name those sections;
- do small merges, conflict fixes and publishing in the orchestrator rather than starting a session for them;
- check the plan's usage before a new tranche, and from 85% of the weekly limit, finish what is in flight first.

## Keep the orchestrator context small

Every turn re-reads the whole conversation; cached tokens are cheaper but still count toward plan usage. On 2026-11-29 an
orchestrator at 80% of a 1M context re-read about 800k tokens per turn, even for one-line CI updates. The PC's sessions
therefore compact by themselves, in a 240k window.

The orchestrator does not hand over at a token limit (owner, 2026-12-14). It stays in its session, lets auto-compact run and
keeps everything needed to continue in its state file, which a hook prints again after each compact. It recommends a fresh
orchestrator when a wave of packages is finished, or after about three compacts.

Two habits keep the turn count down. Stop a background subagent (`TaskStop`) as soon as its report has arrived: one that
still has background work of its own re-sends its report, and each re-send costs the orchestrator a full re-read (one
package re-sent its report five times on 2026-12-04). And keep the replies to interim notices to a line.

## Keep child sessions small too

In the week to 2026-11-29, child sessions used about three-quarters of all tokens, and the busiest re-read 280k-540k
tokens per turn, as much as the orchestrator. A session cannot start a compaction itself; it happens automatically near
204,000 tokens. So:

- one work package per child session; archive it after its PR merges instead of reusing it for unrelated follow-ups;
- a package session does not stop at 200,000 tokens (owner, 2026-12-22). At about 180,000 it commits and writes a progress
  note (done, left, failing test, next step), lets the automatic compaction run, reads the note and finishes. A new session
  takes over only after a second compaction, or when what is left is really a separate job. Estimated from two days and 192
  package sessions, a hand-over cost about 55% more than compacting, because the new session reads everything again.
  Every brief states this, and says: push, report and end your turn; don't watch CI. A brief also gives a short
  read list with `path:line` ranges, not whole documents. When a child reports, check its context (`get_usage` with its
  session id). Send CI failures and review comments back only to a child under 120k. Past 120k, start a fresh session
  with a hand-over note (branch, PR, the failing test or remaining step) instead;
- fix a small CI failure (a few lines) in the orchestrator rather than waking a large child for it.

Shared rules every brief carries (the orchestrator pastes them in):

- Tests must not load the whole PC. On 2026-12-13 busy loops held the CPU at 100%. Bound CPU work, sleep in polling
  loops, and use no unbounded worker pools.
- Connectors stay denied (user-level denies saved no tokens on 2026-12-18 and were removed; this is for if they return).
  1) A package that needs a connector is named when the wave is proposed; the owner's yes covers lifting that one deny.
  2) Lift it only for that task and re-add the deny as soon as the task reports done.
  3) A child that finds it needs one stops and reports it; the orchestrator relays it and the owner decides.
  4) Chrome and computer-use need a fresh yes every time, even inside a wave yes.

## Keep the plan in the roadmap, not in a chat

`docs/roadmap/ROADMAP.md` has one row for every open piece of proposed work; its top lines say how rows are added and closed.

- Work proposed, or left over when a package ends, gets an inbox line in the same turn, and reports name what they left.
- Before starting a package, read its row and its prompt there, not an older note. Package sessions do not edit the folder.
- At the end of a wave, the orchestrator empties the inbox into rows and closes what merged, then names the roadmap commit
  in its state file. That file holds only what the roadmap cannot: running sessions, approvals in the owner's words, traps.

## Merge order: re-run CI after a related merge

A clean trial merge shows the text combines, not that the code still works. On 2026-11-29 two PRs each passed CI and
merged minutes apart, and together broke main: one added an object built without `__init__`, the other added a field
set only in `__init__`. When a PR touches a file or module that another PR has changed on `main` since its CI ran,
merge `main` into it and let CI pass again before merging. `python tools/orchestrator/merge_order.py` names those PRs.
