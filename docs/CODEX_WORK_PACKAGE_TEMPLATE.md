# Codex Work Package Template

Use this template for a bounded StableNew implementation, validation, or
documentation closeout. Keep the scope narrow and preserve the repository
authorities and exact start state.

## Objective

- Outcome:
- In scope:
- Explicit exclusions:

## Execution class and model recommendation

- Execution class: Narrow / Standard / Architectural
- Execution location: Local / Cloud
- Model recommendation (one line each, per `docs/AI_MODEL_SELECTION.md`): Claude Code model + effort; Codex model + effort
- Preferred host and why (only if one materially fits better; otherwise stay in the current session):
- Expected usage (order of magnitude, for example "about 10M cache-read, 60k output"):
- Separable hard part worth delegating to a stronger model (only if clearly separable):

## Exact start state and authorities

- Task-start timestamp with timezone (record before discovery), participating host/session IDs and package/shared-session boundary:
- Repository and branch:
- Required start SHA:
- Remote feature SHA / `origin/main`:
- Worktree state:
- Canonical docs consulted:

## Surface assessment

- Source/test/tool/config files allowed to change:
- Controller or coordinator surface touched: Yes / No
- Controller Surface Assessment:
- Architecture authority or invariant changed: Yes / No

## Acceptance and evidence reuse

- Required behavior/evidence:
- Completion evidence expected (the PR template's Acceptance and evidence boundary fields; rule in `AGENTS.md`
  section 8): evidence mode, evidence identity, qualification claim or N/A, what will not be demonstrated:
- Existing qualification or test harness to reuse (before proposing a new orchestration tool):
- Existing exact-SHA evidence reused:
- New manual or runtime evidence:
- Known blockers or non-blocking debt:
- Existing non-blocking CI/review debt to ignore unless caused by this package:
- Review/Repair Budget: one batched repair/reverification cycle for confirmed
  current in-scope findings; stale/duplicate/already-fixed findings authorize no
  edits and consume no cycle.
- Physical/External Evidence Freeze (when applicable):
- Stop condition after the allowed repair/reverification cycle:

## Qualification record (only when the package qualifies, measures or opens a model, engine or workflow)

- End the record with **Not tested, therefore not limits**: each value the run did not exercise, and the cheapest test
  that would (C CPU only, G a GPU run, S an owner blind sitting). A value excluded only because it was not tested is a
  backlog item, never a sentence in the envelope.
- A new or changed profile or catalog version adds its limit records in the same pull request (`MODEL_PROFILES.md`
  section 15, `VIDEO_PIPELINE.md` section 13): origin, evidence or `unknown`, the pin and host class measured on, and
  when to look again. A limit whose origin is qualification or resource warns or swaps; it refuses only with a stated
  `refusal_reason`.

## Help pages (every package that touches a setting or feature)

- A new or changed setting or feature changes its page in `help/` in the same pull request; run
  `python tools/help_wiki.py build` (`help/README.md`).

## Token-Efficient Validation Plan

1. Run focused changed-behavior checks.
2. Reuse unchanged exact-SHA evidence and avoid redundant expensive checks.
3. Run the prescribed gate only when source changes or a current CI verdict is
   required.
4. Verify the final diff, remote state, and working tree.

## Stop conditions

- Higher execution class or architecture decision discovered:
- A materially new blocking failure class remains or appears after the one
  allowed batched repair and independent reverification:
- Scope begins expanding into the next roadmap phase:

## Documentation impact

- `STATUS.md` (current state only: change a line when a baseline, hold, decision or direction changed; never add a PR bullet):
- Roadmap:
- Architecture:
- `CODEX_MAP.md`:
- Coding/testing:
- `AGENTS.md` (the only place rules live):

## Completion report

- Parent/final SHA:
- Files changed:
- Validation and CI:
- Main unchanged:
- Working tree clean:
- Ready for next phase: Yes / No
- Model / usage (host, actual model, effort, repair passes, result, exact start/end window and the line from
  `tools/usage_report.py --since <task-start> --until <end-after-closeout> --session <claude:ID|codex:ID> --line`;
  repeat session filters as needed; label project/shared-session totals and missing telemetry, never claim unsupported PR attribution;
  a Narrow package reports model and effort, and its measurement window and measured tokens are optional):
