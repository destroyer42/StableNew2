# StableNew AI model selection

Last reviewed: 2026-12-23

The single authority for choosing a coding model and effort. `AGENTS.md`, the work-package template and the agent
files point here instead of copying it. This is a starting heuristic, not a routing rule and not authority to act
(capability is separate from owner authorization).

## What every package records

- **Before:** record `Model recommendation` in the PR body/work package: Claude Code and Codex model + effort, why that tier
  should finish the whole package, and **expected usage** (e.g. "about 10M cache-read, 60k output"). Name a preferred host only
  when one materially fits better; otherwise stay in the current session and keep its context.
- **Measurement boundary:** record an ISO 8601 timestamp with timezone **before repository discovery** and host/session IDs.
  End after final closeout; include implementation, delegated work, review and repair. Do not commit to start measurement.
- **After:** one line in the completion report, `Model / usage`: host, actual model, effort, repair passes, result
  (PASS / FAIL / BLOCKED), exact measurement window and the measured tokens from
  `python tools/usage_report.py --since <task-start> --until <closeout-end> --session codex:<id> --line`.
  Repeat `--session claude:<id>` or `--session codex:<id>` for all participating sessions; run on the machine holding the logs.
  Tokens only: never estimate missing telemetry or convert to a price. The PR body is the record; no commit just for this line.
  With the PR open, `python tools/usage_report.py --pr <number>` writes it from this session's records (rerun after later work);
  the weekly ledger (`tools/ci/usage_ledger.py`) totals these lines, and the PR evidence check fails without one.
- A **package-specific measurement** needs a documented start/end boundary, all participating sessions and no unrelated work inside it.
  `--session` selects an exact host-qualified union; `--match` still filters cwd (default `stablenew`; `--match ''` disables it; still pass `--since` or `--since-commit`).
  IDs: Claude `sessionId` (including subagent streams sharing it); Codex `session_meta.payload.id`; absent IDs use filename stems.
  JSON `rows[].sessions` lists participants and `selected_sessions` the filter. Include separate subagent IDs when recorded.
- A **project-wide time window** includes every matching session; label it accordingly. A **shared session** needs an independently
  supported time/session boundary for an exact PR total. Never reconstruct historical PR totals or allocate tokens proportionally.
- `--since-commit` retains **post-commit** semantics: starts at committer time, omitting earlier discovery/implementation.
  `--until-commit` ends at committer time. Neither defines full-package usage. Windows include the start and exclude the end.
- Streaming reads use event timestamps, irrespective of mtime; tokens belong to the response/counter event, not generation times.
  Missing/inaccessible/malformed telemetry is unavailable, not proven zero. Unlogged models are `unknown`, never the recommendation.
  Logs still being written may omit final response/closeout. Claude chunks deduplicate within each session/log stream.
- Codex deltas follow each event's active model. **Token events are not responses**: legacy JSON `requests` has `request_unit`;
  `token_events` counts Codex events and `responses` is null. Reasoning is reported separately **within output**, never added again.

## Selection matrix (starting heuristic)

Claude Code: Sonnet 5.6 or Opus 5.6 at Medium by default, Haiku 5.5 for really simple jobs, Low for docs, small fixes, scripts and GPU runs, High only for tricky work. Verify availability; track repair cost and rereads.

| StableNew work profile | Codex default | Claude Code default |
|---|---|---|
| Git/status/docs cleanup/mechanical validation | GPT-6.2 Sol Low | Haiku 5.5 Medium, or Sonnet 5.6 Low |
| Narrow known-root-cause bug | GPT-6.2 Sol Medium | Sonnet 5.6 Low/Medium |
| Normal substantial known-architecture PR | GPT-6.2 Sol Medium | Sonnet 5.6 Medium |
| Difficult bounded lifecycle/persistence/concurrency/cross-file PR | GPT-6.3 Astra Medium | Sonnet 5.6 High or Opus 5.6 High, based on risk |
| Material architecture/ownership ambiguity | GPT-6.3 Astra High | Opus 5.6 High; optional Fable 5.2 High assessment when justified and available |
| Very large well-specified repo-wide autonomous work | GPT-6.3 Astra Medium | Opus 5.6 Medium, High if tricky; Fable 5.2 is an optional exception, not the default |
| Routine independent verification | GPT-6.2 Sol Medium | Sonnet 5.6 Medium |
| High-risk verification/security review | GPT-6.3 Astra High | Opus 5.6 High |

## Orchestration and frontier escalation

Use one primary session per coherent package. When orchestration materially helps, prefer Opus 5.6 and the [orchestrator prompt](ai/prompts/OPUS_ORCHESTRATOR.md).
For known architecture, prefer Sonnet 5.6 or the least costly tier likely to finish the whole package, counting retries, rediscovery, delegation and verification.
For exceptional design questions, the [shared review](ai/workflows/DESIGN_REVIEW.md) supports a bounded Fable 5.2 High assessment when available and authorized.
Temporary access can expire. Keep Opus as the ordinary frontier design option and honor owner decision boundaries. Paid credits require explicit authorization.
Cross-host work needs a supported mechanism or operator handoff with exact SHA, scope, accepted evidence, unresolved findings and authorization limits.
These are provisional recommendations. Provider benchmarks and limited trials can justify experiments. StableNew comparison uses PR outcomes below.
See [Anthropic’s supported models and effort levels](https://platform.claude.com/docs/en/build-with-claude/effort).

## Effort and delegation

For Codex use the release priors above pending local calibration. Try [Terra 6.1 Low](https://developers.openai.com/api/docs/models/gpt-6.1-terra) for screenshot triage.
[Sol 6.2](https://openai.com/index/introducing-gpt-6-2-astra-sol/) gained 5.3 points over Sol 6.1 on GDPval v2. The 22% output reduction there was Astra 6.2 vs Astra 6.
[Astra 6.3 Medium](https://openai.com/index/introducing-gpt-6-3-astra/) led the reported medium-effort coding comparisons including Terminal-Bench 4.1.
Prefer Sol High for a bounded reasoning miss, Astra Medium when a missed invariant would force costly rework. Reserve XHigh or above for documented High failures.
Benchmark tokens cannot predict local savings. Include failed attempts and verification when comparing accepted packages.
Delegate a separable hard part only when the benefit justifies fresh context. Prefer the productive session when switching offers little gain.
Orchestrators set every child's model and effort explicitly: [orchestrated sessions](ai/workflows/ORCHESTRATED_SESSIONS.md).

## Keeping the table honest

The matrix is a prior. The PR history is the evidence, and it is read from merged PR bodies and follow-up commits, not from a
separate ledger file. Review it after every ten merged PRs, or when a new model family or price change lands. Change a row only on
a pattern, never on a single outlier, and move one step at a time:

- **Raise a row** when at least 2 of the last 5 PRs in that class needed 2 or more repair passes, or ended FAIL or BLOCKED,
  at that tier.
- **Try lowering a row** when the last 5 PRs in that class were clean (at most one repair pass) at that tier; try the lower tier on
  the next PR of that class only, and keep it if that one is also clean.
- A "repair pass" is a commit pushed to the PR after its first full CI run or review, made to fix a defect in that PR (not a scope
  change or a rebase).
- With fewer than 5 comparable PRs, keep new release choices provisional and make no further calibration change.

Compare each PR's expected usage with the measured line. Investigate any PR whose measured output or cache-read tokens are more
than 3 times the expectation (or less than a third of it): the cause is usually a mis-sized package, repeated discovery,
or a session that carried too much context, and it points to a fix in the recommendation, the package size, or the session policy.
Compare cache-read, output, fresh input and cache-write categories separately, after checking measurement completeness and scope.
Token ratios are not financial-cost ratios; missing telemetry does not establish a low-usage result.
