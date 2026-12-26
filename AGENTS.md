# StableNew repository operating contract

## 1. Repository authority

StableNew is a local desktop application for reproducible image and video
generation. Its authoritative remote is
`https://github.com/destroyer42/StableNew2.git`; `main` is the default
long-lived branch, the current release line is v2.6 MVP recovery, and
`STATUS.md` states current priorities; its per-area lines are in `docs/status/`.

Current checkout, branch, HEAD, and diff are primary truth and precede
interpretation from repository-local authorities. The durable authority chain
is this file, `STATUS.md` and the area file for your work, then the relevant `docs/CODEX_MAP.md`, relevant
architecture/testing authority, and `docs/roadmap/ROADMAP.md` for sequencing. Historical chats,
old branches, stale planning files, snapshots, archives, and memory never
override current repository evidence; use them only for a specific historical
question.

## 2. Runtime and architecture invariants

The canonical outer path is:

`Intent -> Compiler -> NJR -> JobService -> Queue/Repository -> PipelineRunner.run_njr -> Handler -> Artifacts/History`

- Fresh work is queued. Run Now enqueues with immediate-start policy; it never
  directly executes work.
- `NormalizedJobRecord` is the immutable, versioned executable envelope.
- `JobService.submit_njrs` is the application submission boundary.
- `PipelineRunner.run_njr` is the sole public production runner entry.
- `JobRepository` backed by SQLite owns immutable NJR snapshots and mutable
  lifecycle state; queue and history are repository projections. Do not create
  a second queue, history, lifecycle, cancellation, or process authority.
- Replay creates a new NJR identity with parent lineage on the same path.
  PromptPack identity exists only for PromptPack-sourced work.
- GUI captures intent and renders projections; it does not build backend
  payloads, mutate queue persistence, or call the runner. Controllers
  coordinate services; pipeline modules compile and execute typed work; backend
  details remain behind adapters.
- Execution has one authority: the Windows process, its `JobService` and its one
  SQLite repository, which own queue, History and final media. By default one job
  runs at a time; with the two-slot setting on, one on this PC and one on the Mac
  (architecture section 5.2). A job runs only on the worker frozen in it, never on
  another as a fallback.
  Production video backends
  are native SVD XT and the Comfy workflows the catalog marks `approved`
  (owner decision D2, 2026-10-20); an `experimental` workflow runs only with
  the job's own recorded opt-in, never a global switch, and that opt-in is the
  operator's Queue on a summary that showed the workflow's warning. The
  approved set is stated in `docs/Subsystems/Video/VIDEO_PIPELINE.md`
  section 1.1.
- **Warn, don't block** (owner decision N1, 2026-11-25). A governance,
  qualification or recognition status (experimental, unqualified, unverified)
  on something the operator can select is a warning, not a refusal. Preview and
  the Queue summary present each warning as typed data
  (`src/pipeline/policy_warnings.py`: why it is shown and what makes it work)
  that every surface, the phone included, shows the same way. Selecting Queue
  on that summary is the job's recorded opt-in: the accepted warnings are
  frozen in the NJR provenance. For a phone request made while the PC is away
  (RG-160), the one tap on "Queue when the PC is back" is that opt-in, warnings
  the compile finds included, and the receipt lists them (owner decision
  2026-11-27). `JobService.submit_njrs` refuses an
  experimental workflow that has no recorded opt-in; no other warning refuses a
  job, and dispatch never refuses for policy. Real blocks stay refusals:
  missing, unreadable or changed files and inputs; an operation the backend
  cannot perform; unproven process ownership or launch flags; host or device
  limits that can destabilize the machine; device-loss quarantine and outage
  holds; retired or disabled entries; security boundaries. A block is reported
  as early as it can be known. Dispatch re-checks only what can change while a
  job waits.
- Do not add parallel job models, runner entrypoints, live legacy fallbacks, or
  compatibility layers without a named removal condition. Prefer deleting
  proven-obsolete compatibility code.

Material changes require Rob's approval and a coherent architecture update.

## 3. Product-owner and agent authority

Rob owns product intent, priorities, user-visible behavior, and approval of
material architecture or production decisions. Agents determine normal
technical discovery, implementation detail, testing, repair, documentation
impact, and PR preparation within an approved outcome. Stop for a decision
that would materially change behavior, data safety, runtime ownership,
compatibility, security, supported hardware/platform scope, or irreversible
shared external state.

**Prefer a real test to an opinion** (owner's standing decision). Where running
something can settle a question, run it, within the limits in section 5, and
record the result in the PR or the document that answers the question.

**Rating sets are about six items** (owner's standing decision). Use more only
when a set has to show that one side is better than the other, and as many as
its pass rule needs. What each item must show: `src/video/rating_set_rules.py`.

Classify work as Narrow, Standard, or Architectural. If discovery proves a
higher class, stop and recommend escalation instead of silently broadening
scope. Every authored PR or bounded work package records its execution class, a
one-line **Model recommendation** (Claude Code and Codex model + effort per
`docs/AI_MODEL_SELECTION.md`, and a preferred host only when one materially fits
better), a Controller Surface Assessment when controller/coordinator code may be
touched, and a Token-Efficient Validation Plan. Prefer the largest coherent
package that shares one outcome, stays in understood architecture, and validates
together.

Stop for an owner decision when evidence reveals a choice that materially
changes product-visible behavior not resolved by the request, canonical runtime
ownership or an architecture invariant, user-data migration or deletion
semantics, compatibility policy, a security boundary, supported hardware or
platform scope, or irreversible shared state. Do not stop for file selection,
refactoring needed for correctness, test selection, implementation detail, or
repair of failures caused by the authorized change.

## 4. Ownership, determinism, and runtime safety

Use `docs/CODEX_MAP.md` to locate the relevant task surface (and the module map
made first by `python tools/generate_code_map.py` to find any module), then inspect only
the implementation required for the approved outcome. `src/gui/` owns Tk
presentation, `src/gui_v2/` toolkit-neutral adapters/view models,
`src/controller/` coordination/lifecycle adapters, `src/pipeline/` compiler,
NJR, runner, and stages, `src/queue/` and `src/history/` execution-state
projections, `src/video/` typed video adapters, and `src/learning/`
post-execution consumption. `src/state/` remains tracked; `tools/` and
`scripts/` are not application-logic homes.

Keep GUI work non-blocking and marshal widget updates to the GUI thread. Avoid
import-time network, process, GPU/model, GUI-loop, or filesystem side effects.
Keep randomization and compilation deterministic for fixed inputs. Assess
ratcheted controllers instead of increasing a ceiling without explicit
architecture approval; lower the checked-in ceiling when a controller shrinks.

## 5. User-work and external-state protection

**Without asking.** Inspect Git state before changing files. Use a short-lived branch and one coherent work package;
once branch/SHA/worktree and scope are verified, the active coding session may create/switch to the authorized feature
branch, edit, validate and commit locally without a separate Release session. Preserve unrelated user changes,
PromptPacks, generated outputs and untracked user data; never reset, overwrite or delete them. Under the owner's standing
authorizations below a session may also push a feature branch, publish a PR, merge it and run a GPU job. Auto Approve /
Full Access changes capability, not the scope of authorization. The owner's local allow-list lets `git push`,
`gh pr create` and `gh pr merge` run without a prompt and keeps `gh pr update-branch` on prompt; the checked-in
`.claude/settings.json` denies force-push, direct push to `main`, remote branch deletion, history rewrite and
`gh pr merge` with `--admin`. The allow-list is capability, not authorization.

**Owner's standing authorizations.**
- Merge (2026-12-05): "for low risk or moderate certainty tasks, you have the authority to push, publish, and merge when CI is
  green." Confirmed the same day: "Yes blanket merge authority overrides." Repeated 2026-12-18: "You have merge authority. Keep things moving."
  No PR needs to be named and no per-PR instruction is needed. Work that is high risk or low certainty is outside it and is asked about first.
  A PR the owner has said he reviews is not merged until he has.
  Since 2026-12-25 this covers any PR once its whole diff has been read and it is green, auto-merge included.
- GPU runs, idle (2026-12-07): "whenever the queue is empty if there is stuff that needs to be run, go ahead and start on it.
  Inbetween runs, check if there is anything that's been sent from the phone that's waiting to be queued, run that first".
  Its three limits: start only on an empty app queue, phone submissions first, never beside a live job.
- GPU runs, any session or PR (2026-12-18): "I approve any session or PR that needs the GPU to run/validate/test anything."
  One GPU job at a time. No per-plan go-ahead is needed. Tests, gates and CI stay hermetic and never use a GPU.
  It includes pausing the queue and, if needed, closing the app, then restarting and resuming.
  This does not widen anything else: a run still obeys the hold list in `STATUS.md`, resource limits and the stop policy of its harness.
- Before and after a GPU run, use `python tools/queue_control.py` to check idle, pause and resume.
- App and phone updates (2026-12-25): as needed when `main` is green, between the parts of a GPU run, closing and restarting
  the app for it. No other deployment is covered.

**Protected actions** need current explicit owner authorization naming the action and its target:
force-push or history rewrite, direct push to `main`, remote branch deletion, tag/release, deployment, destructive
migration, secrets or credentials, a material architecture decision, and any other irreversible or shared action. A
repository policy may prescribe procedure or automation but cannot authorize the action. The merge authority above
covers integration to `main` of a PR that meets the conditions under "How to merge"; it covers none of the others, and
the app and phone updates above are the only standing deployment authority.

**How to merge.** Merge with `gh pr merge <number>`; never `--admin`, `[skip ci]` or a CI bypass. Auto-merge (owner, 2026-12-22):
once the whole diff is reviewed and nothing else holds the PR, `gh pr merge <number> --squash --auto --match-head-commit <sha>`
lets GitHub merge it when the three checks are green. Keep it off for a PR that must wait for another PR, a decision or the
owner's own review. A new commit on the branch needs a new review: turn it off first with `--disable-auto`. A
docs-only PR needs no `[skip ci]`: the `required`, `full-suite` and `windows` checks are the branch-protection
identities and a skipped run leaves them unreported, so wait for the cheap docs-only run; all three must be green.
Immediately before merging, turning auto-merge on, or any other authorized protected action, fail closed: the authorization and target are
unambiguous; local and remote refs, ancestry, worktree and aggregate diff still match the accepted outcome and its
exclusions; required CI and verifier/security findings are still valid; unrelated user work is preserved. On drift,
missing evidence or ambiguity, stop and report. Never force-push, choose an alternate ref, bypass CI, widen scope or
infer authority. Feature-branch publication rechecks the exact HEAD and aggregate diff the same way; an approved
outcome authorizes its normal implementation file scope without an owner file list, and unexpected changes stop publication.

StableNew may control lifecycle only for a process its appropriate process
manager launched and owns. An external A1111/Comfy process may use supported
API, health/progress observation, and A1111 interrupt/cancellation, but is
never adopted, terminated, killed, or restarted automatically; ambiguous
dispatched generation POSTs are never automatically replayed inside a running application.
Two owner decisions let the next start run an interrupted job again, whole: a normal
application close re-queues the running job (2026-11-27), and after a crash or kill a job runs
again only when its row proves that it had made nothing yet and that no backend can still be
working on it (nothing sent, or sent to a process StableNew owned, which died with it)
(2026-12-22). Any output, an external backend, missing proof or a second interruption leaves
the job failed for the operator (`src/queue/interrupted_recovery.py`). Do not change
external hardware, GPU, firmware, model, backend, or configuration state unless
the approved work package explicitly authorizes that action.

## 6. Validation authority

`pyproject.toml` is the sole pytest configuration authority. Add deterministic
regression coverage when practical; use temporary state/artifact roots and no
real network, WebUI, model, GPU, or GUI display unless explicitly opt-in.
Add no test without a real assertion, and none that only pins a constant or label
(`tools/ci/assertion_warnings.py` warns about the first).
Start with focused validation, run `python tools/ci/run_pr_gate.py` when the
repository policy requires it, and treat the required GitHub Python 3.14 CI job
as the integration verdict. Never weaken tests, skip failures, or change
acceptance to obtain green results. Informational failures and unrelated debt
do not broaden the work package.

Reuse accepted exact-SHA evidence while relevant source is unchanged; docs-only
work does not invalidate source/runtime evidence. If a prescribed local tool is
missing, report a tooling blocker once rather than rebuilding unrelated
environments. Inspect the final scoped diff and run `git diff --check`.

After accepted implementation and before the next functional phase, verify the
exact SHA/diff and applicable validation/CI, decide whether canonical truth
changed, and update only affected authorities (`STATUS.md`, architecture,
roadmap, code map, testing guidance, or this file). Do not update docs merely
to narrate a commit.
Live documents have CI-enforced byte budgets; at a trigger, condense as [docs/DOC_BUDGET.md](docs/DOC_BUDGET.md) says.

## 7. Agent operating-model pointer

Product/engineering assessments start at [docs/assessments/README.md](docs/assessments/README.md):
Lightweight, Focused, or Comprehensive, with v1.2 critical-control and
method-diverse challenge requirements. Dated reports support decisions; they
do not supersede `STATUS.md` or authorize implementation or publication.

`docs/AGENT_OPERATING_MODEL.md` defines how work is done: the single-lane default
workflow (one primary Claude Code or Codex session; specialists optional),
worktree ownership, context and session policy, the review and repair protocol,
security triggers and PR-ready criteria. It adds procedure and never restates the
rules above. `docs/AI_MODEL_SELECTION.md` owns model/effort selection and the
calibration rule. Provider bridges such as `CLAUDE.md` and
`.github/copilot-instructions.md` point to this root contract; they do not
replace it. Provider-specific orchestration is an implementation detail, not a
repository authority.

### Work-package session boundaries and token discipline

**Every new work package starts in a fresh top-level Claude Code or Codex session.** Do not carry an accumulated coding
conversation across unrelated PRs. When a new package arrives in an existing session, close the old package and hand
off its contract, branch, exact SHA, accepted evidence, open findings and authorization limits to a new session.
Resetting session context never authorizes resetting Git history, deleting files, losing user work or restarting an
application.

Within each package, acquire relevant repository context once; reuse accepted unchanged exact-SHA evidence; avoid
repetitive broad searches and verbose CI/log reads; run focused validation before the prescribed late gate; wait on
long-running checks without repeated polling; conduct one aggregate review and bounded repair; and stop when acceptance
is met. Record the task-start timestamp and all participating session IDs before discovery, and report measured usage
under `docs/AI_MODEL_SELECTION.md`. Investigate usage exceeding the prescribed 3x threshold. Procedural details remain
in `docs/AGENT_OPERATING_MODEL.md`.

**Orchestrated child sessions and subagents choose their own model and effort.** An orchestrator never lets a child
inherit its own frontier model by default: every brief sets the lowest model and effort likely to finish including retries. Name both using
`docs/AI_MODEL_SELECTION.md` and follow `docs/ai/workflows/ORCHESTRATED_SESSIONS.md`. Parallel packages never edit the same shared
lines: the orchestrator assigns `REVIEW_GATEWAY.md` section numbers and `STATUS.md` lines before starting them, and
packages that touch the same core files run one after another. Children run focused tests plus the PR gate; hosted CI
is the full-suite gate. Before starting a new tranche, check the plan's usage; once it reaches 85% of the weekly limit,
finish and publish what is in flight before starting more.

## 8. Completion report

Keep it concise: outcome, branch/SHA, evidence, architecture effect, unresolved
risk, and the next decision if one remains, plus one `Model / usage` line (host,
actual model, effort, repair passes, result, and the tokens measured by
`tools/usage_report.py`; once a PR is open, its `--pr <number>` writes them). A Narrow package reports model and effort. Its measurement window and measured tokens are
optional. Never estimate a missing value or convert tokens to a price.

**Completion evidence** keeps four things apart: *implementation* (the code or
documentation delivered), *demonstration* (tests or observed workflow behavior
that support the claimed outcome), *qualification* (a formally accepted,
identity-applicable verdict from the existing qualification authority) and
*unverified or held* behavior (missing evidence, environmental limits, negative
outcomes, pending owner authorization). They are report categories, not job
states or a second qualification registry. A PR is complete when its evidence
meets its authorized acceptance scope; deterministic tests, documentation
inspection or simulation suffice where that is the scope, and physical GPU
qualification is not a universal PR requirement. Claim QUALIFIED only with the
applicable qualification authority and owner-accepted evidence; passing CI or a
standalone artifact never grants qualification. Name each evidence source and
its SHA or other identity, its known limits and any unresolved decision. The
record is the PR template's **Acceptance and evidence boundary** section.
