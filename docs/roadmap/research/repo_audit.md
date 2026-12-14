# StableNew repo audit and ranked recommendations

Read of the repository on 12 December 2026. A dated record: [ROADMAP.md](../ROADMAP.md) has the current state.

StableNew's core engine is sound and well guarded, but the project now builds far faster than it proves, and the machinery around the code (CI, one-off tools, documents, per-PR ceremony) is growing faster than the product.

This is a static read of `main` at commit `e16baa58` (PR #815). Nothing was run: no tests, no app, no GPU. Figures are measured from the code and git history unless marked as an estimate.

## At a glance

| Area | Verdict | Why |
| --- | --- | --- |
| Project structure | Mixed | The one job path really is the only path, and Tk stays inside `src/gui`. Packages do not form layers, and the biggest files are now GUI views that no size ceiling covers. |
| CI | Trustworthy, heavy | Fail-closed and deterministic. Every code change runs about 65 minutes of tests across 11 jobs, then runs them again after merge. |
| Tests | Good | About 20,300 tests, mostly real behaviour with fakes only at the edge. A fifth of test time checks one-off tools, and nothing measures coverage. |
| Feature building | Costly | A median PR touches 11 files and adds 711 lines. About a third of added lines are product code. |
| Tech debt and dead code | Clean core, heavy edges | Very little dead or copied code in `src`. The debt is 83k lines of one-off tools, leftovers from retired work, and complexity that nothing caps. |
| Claude Code and agents | Disciplined, under-mechanised | Small always-loaded context and careful model choice. Guardrails are prose plus files on one PC, and the documents run to about 2 million tokens. |
| How StableNew runs | Strong core, unproven edges | Crash-safe queue, contained processes, deep diagnostics. A 5 GB job database with no backup, and 4 of 59 capabilities proven on real hardware. |
| AI inside the product | Careful, unproven | One client, strict output checks, private by design. No model is qualified and nothing records whether suggestions get used. |

## Three patterns behind most findings

1. **Building outruns proving.** 292 PRs merged in the last 14 days, about 21 a day. The qualification ledger shows 4 of 59 capabilities USABLE, and `STATUS.md` lists feature after feature as not tried on a phone, not GPU-verified or tested with fakes only.
2. **The scaffolding grows faster than the product.** Of 198,948 lines added by the last 200 PRs, 28% went to `src` and 5% to the phone service. Tests took 41%, tools 15% and docs 9%.
3. **The guardrails watch last quarter's problems.** Size ceilings cover five files. Those shrank (`app_controller.py` from 7,540 to 3,889 lines) while `video_workflow_tab_frame_v2.py` grew from 1,252 to 4,095 with no ceiling. The blind-exception baseline fell while the real count rose.

## Project structure

**What works**

- The canonical path holds in code. `.run_njr(` is called from three files only, `submit_njrs` always goes through `JobService`, and `src/pipeline` never imports `src.gui`.
- Tk is contained: all 197 modules that import tkinter sit under `src/gui`, plus two entry files.
- The phone's PC side (`src/app/phone_control`) is the best-structured part: a 73-line registry, handlers that return a compiled action, and a gateway that never imports `src/`.
- Most files are small: 765 of 1,250 source files are 300 lines or fewer.

**What to fix**

- 27 files are 1,500 lines or more, and 72 files of 1,000 or more hold 27% of `src`. Four were created above 1,500 lines in the last two months.
- 26 of the 29 packages form one import cycle, held apart at run time by 672 function-local imports. Two small modules cause much of it: `src/controller/runtime_state.py` (imported by video, pipeline and queue) and `src/gui/learning_state.py` (18 sites in `src/learning`).
- Tk-free screen logic has three homes: `src/gui_v2`, `src/gui/view_contracts` and `src/gui/controllers`.
- Naming residue: 125 files end in `_v2` and only 3 have an older sibling. `src/app/site_*` belongs to the Operator Site that is marked to retire, yet 14 phone modules import it.

## CI

**What works**

- Deterministic sharding that fails closed on a missing shard or unassigned file, a cheap path for docs-only changes, SHA-pinned actions and a read-only token.
- A real Windows lane and a real-browser phone lane.
- No retry plugin and an empty quarantine with an enforced expiry, so a flaky test cannot hide.
- Ratchets that do shrink recorded debt: strict mypy errors fell from 1,691 to 1,324 since 16 October.

**What to fix**

- **Run cost.** The timing file records 3,885 seconds of tests (7 December). A code change runs the gate, 5 Linux shards, 3 Windows shards and the phone lane. My estimate is 22 to 25 minutes of waiting per push. In October the same gate took 11 to 12 minutes.
- **Everything runs twice.** The full suite runs on the PR and again on the push to `main`, even when the merged code is identical.
- **No routing.** `ci.yml` says every test file runs for every code change. A one-line GUI fix runs all video and qualification tests.
- **No dependency cache.** Ten jobs reinstall everything each run.
- **Blind spots.** 56 test files skip themselves when FFmpeg is missing, and CI never installs it. There is no limit on skipped tests, so a broken display could turn about 1,100 GUI tests into green skips (inferred).
- **CI does not test the shipped versions.** It installs loose version floors, not the Windows pins in `constraints/`.
- **Config drift.** `requirements.txt` lists pytest as a runtime need, black is configured but unused, pre-commit runs mypy differently from CI, and `pyproject.toml` says MIT while `STATUS.md` says all rights reserved.

The repo is public, so hosted minutes are probably free. The cost is waiting time for you and for agents.

## Tests

**What works**

- Real end-to-end tests of the canonical path, for example `tests/integration/test_pr_img_forge_100_canonical_path.py`, which fakes only the HTTP call.
- Mostly behaviour tests: 35% use real temporary stores and 13% use any mock.
- `tests/conftest.py` blocks network calls to live backends and writes into the checkout.

**What to fix**

- `tests/tools` holds 3,085 tests and 21% of recorded test time. Most of it covers one-off qualification harnesses.
- Tests lean on internals: 1,449 accesses to private tab attributes in `tests/gui_v2`, 576 patches of private names, and 402 test files that import other test files. This makes splitting the big files expensive.
- 36 files that take over 15 seconds each account for 32% of test time.
- 577 of 1,873 test files are named after PR ids, so finding the tests for a feature means searching.
- 105 source modules (19.5k lines, 52 of them GUI) are never imported by any test, and nothing measures coverage.

## Feature building

**What works**

- Tests ship with features: the median PR adds 1.4 test lines per product line.
- The phone forms are described by the PC and drawn by the phone, so many rules are written once.

**What to fix**

- **Size.** Median PR: 11 files and 711 added lines. One in ten: 29 files and 2,484 lines. Phone PRs (59 of the last 200) have a median of 20 files.
- **The phone contract is typed in by hand in five to seven places per feature**: the 1,662-line codec, an 8,674-line schema file, a feature list in the gateway, a mirrored list in a test, `REVIEW_GATEWAY.md` and `STATUS.md`. In PR #814 about 12 of 30 files were this bookkeeping.
- **Video settings travel as an untyped dictionary with three separate producers** (the desktop tab, the phone and the batch inbox). PR #757 changed one default and touched 28 files.
- **Conflict magnets.** Of the last 200 PRs, 65 touch the generated `docs/CODE_MAP.md`, 50 touch `REVIEW_GATEWAY.md` and 49 touch `STATUS.md`. 44 of 556 recent commits only merge `main` back into a branch.

## Tech debt and dead code

**What works**

- Dead code is small: about 2,200 unreferenced lines, 0.5% of `src`.
- Almost no copy-paste: 5 clone groups among 5,354 functions.
- One atomic-write helper used by 109 files, one settings loader, 4 TODO markers.
- Retirement is a written process with three waves already run.

**What to fix**

- **One-off tools.** `tools/` holds 462 files and 128k lines. Only 87 files are reachable from the app, scripts or CI. Up to 285 files (83k lines) are reachable only from tests or work-package notes, with 121 test files (51k lines) that exist to test them.
- **Complexity has no cap.** 546 functions exceed complexity 20 and 97 exceed 40. `run_adetailer` in `executor.py` is 782 lines at complexity 123. One commit packed a list onto two lines to stay under the line ceiling.
- **The exception ratchet flatters.** Its baseline fell from 1,414 to 1,112, while `except Exception` in `src` rose from 1,639 to 1,770 and `noqa` exemptions rose from 86 to 511. 407 handlers are a bare `pass`.
- **Leftovers.** `design/qt_widgets` (282 files, 17 MB, Qt is parked), HunyuanVideo code (retired, still wired into the catalog), the context router (marked to be deleted), seven `.github/agents` files from the old multi-agent flow, and seven `src` modules that only tests import.
- **Your prompt packs are in a public repo.** `packs/` has 68 tracked files, 34 of them `.bak` copies, in a folder `.gitignore` says never to track.
- **Growth.** Since 16 October `src` went from 593 to 1,250 files, tools from 191 to 462 and tests from 930 to 1,974.

## Claude Code and agents

**What works**

- `CLAUDE.md` is 2.2 KB and points at one authority, `AGENTS.md`, shared by Claude Code, Codex and Copilot.
- Eight small skills load on demand, and a 5.8 KB task map tells a session where to start.
- Token rules come from measurement: the session policy notes that about 93% of tokens were cache re-reads and sets a fresh session per package.
- Model choice is deliberate. In the last 30 days commit credits read Sonnet 5.5 918, Opus 5.5 413 and Fable 5.2 8.

**What to fix**

- **Guardrails are prose.** No `.claude/settings.json`, hooks or agent definitions are tracked. The docs refer to a `guard_agent.py` hook, a `gate-runner` agent and an allow-list that live at user level on your PC, so they are not versioned and a cloud or fresh-machine session does not get them. I could not see those files.
- **`AGENTS.md` is 16.9 KB and loaded every session.** Section 5 states the merge rule three times, with later paragraphs overriding earlier ones.
- **Skills describe generic process**, not the repeated repo jobs that cost the most discovery: adding a phone control, a video workflow or a model profile.
- **Stale pieces.** The `technology-research` skill still names 12 GB VRAM and 32 GB RAM. `.agents/skills` duplicates one `.claude` skill.
- **Document weight.** 8.3 MB of markdown, about 2 million tokens, with 56 work packages marked open. `REVIEW_GATEWAY.md` is 251 KB against its own 40 KB cap.
- **Per-PR ceremony.** The PR template has 12 sections including measured tokens, and the model table is meant to be reviewed every ten merged PRs, which is twice a day at this pace. The usage data sits in PR bodies with no running total.
- **Branches.** 324 remote branches, 239 of them already merged.

## How StableNew runs

**What works**

- Crash-safe job store: write-ahead logging, full sync, guarded state changes. A job interrupted by a crash becomes action-required and is never replayed.
- GUI thread discipline: no sleeps or network calls anywhere in `src/gui`, and worker results arrive through one pump.
- Each launched backend sits in its own Windows job object with kill-on-close. External Forge or Comfy processes are never adopted or killed.
- Deep diagnostics: exception hooks, a UI-stall watchdog, GPU survivor telemetry, per-job VRAM and RAM peaks.
- Security basics are sound: no `shell=True`, pickle or unsafe YAML in `src`, loopback-only listeners, TLS and pinned certificates for phone sync.

**What to fix**

- **The job database is a single point of failure.** Your own storage note records `jobs.sqlite3` at 5.04 GB and 58,192 jobs, growing about 590 MB a week. I found no backup, integrity check, compaction or pruning in `src`.
- **Every progress tick is a durable write.** The runner polls every 0.5 seconds and `update_progress` commits each tick to disk under the state lock. The runtime doc records 4.3 to 4.6 second holds of this call.
- **Built versus proven.** The ledger: 4 USABLE, 12 partially qualified, 29 not tested. AI is 0 of 12, video 1 of 22, image 3 of 25. The counterweight is 58k real jobs, so common paths are well exercised. The rare fault paths are the unproven ones.
- **Memory headroom.** Recorded free RAM fell to 1.2 GB and once to 0.01 GB, and nothing pauses the queue. Paging at that level can look like a hang or a lost GPU (inferred), which muddies the riser diagnosis.
- **Startup.** `src.main` pulls in 923 of 1,250 modules before the window shows, and lazy tabs are unfinished. The docs record 1.2 to 4.9 second startup stalls.
- **Shutdown and update.** Hard exit on a hung shutdown is off by default, so a stuck worker could leave an invisible process and block relaunch (inferred). Live update rolls back only if the new build exits, not if it hangs.

## AI inside the product

**What works**

- One `AiAssistService` serves desktop, phone and the automatic look.
- Output is constrained by schema and validated without repair, and model text can never reach records as instructions.
- No fight for VRAM: the LLM runs on a separate worker box or on CPU.
- Private by design: loopback only, pictures shrunk to 512 px and stripped of metadata, a content-free event log.
- The AI look has a sound test design: a quarter of answers stay hidden until you rate.

**What to fix**

- **Weight versus evidence.** About 22k lines of AI code in `src`, 22.6k lines of AI tools and 24k lines of AI tests, with zero qualification verdicts.
- **No record of use.** The event log has no applied, undone or ignored field, so nobody can tell whether suggestions help.
- **AI ignores the app's own evidence.** Rework advice does not see Learning's results. `src/learning/ai_evidence_summary.py` has only test callers.
- **Two provider paths.** Every measurement I found was on the remote worker. The local CPU path carries an 11.6k-line harness and lists five unverified basics.
- **Four places pin models**, and the Ollama version is pinned exactly in code, so a worker update could switch all AI off until a PR lands (inferred).
- Learning itself is statistics over your ratings. No model runs in it, which is a reasonable choice.

## Recommendations

Value is High, Medium or Low. Effort is agent work: S is half a day or less, M is one to three days, L is a week or more. Rows are in priority order. Reply in the chat with the numbers you accept, and I will design work packages for those only.

### Do first: high value, small effort

| # | Recommendation | Value | Effort | Evidence |
| --- | --- | --- | --- | --- |
| 1 | Keep job progress in memory and write it at most every 5 to 10 seconds and on state changes | High | S | `job_repository.update_progress` commits every 0.5 s tick under the state lock |
| 2 | Back up the job database daily or at close, and run an integrity check on open | High | S to M | 5.04 GB, 58,192 jobs, no backup or check in `src` |
| 3 | Point the ratchets at today's growth: ceilings for all 27 files of 1,500 lines or more, a cap of about 800 lines on new files, a complexity ceiling, and a count of every `except Exception` including `noqa` | High | S | Video tab 1,252 to 4,095 lines; `run_adetailer` complexity 123; exemptions 86 to 511 |
| 4 | In CI, skip the repeat full run on push to `main` when the identical code already passed on the PR, and cache dependencies | High | S | `ci.yml` runs on every push to `main`; 523 merges in 30 days; no cache in ten jobs |
| 5 | Close CI blind spots: fail when skipped tests pass a limit, and install FFmpeg on one shard | Medium to High | S | 56 test files skip without FFmpeg; no skip limit |
| 6 | Check the Claude Code setup into the repo: `.claude/settings.json` with deny rules and hooks, and `.claude/agents` for the gate runner and a read-only explorer with cheap models pinned | High | S | Nothing tracked; guardrails are prose plus user-level files on one PC |
| 7 | Take `packs/` out of the public repo and settle the licence line | Medium | S | 68 tracked files in a gitignored folder; MIT in `pyproject.toml` versus all rights reserved. Old copies stay in git history |
| 8 | Sweep leftovers in one PR: HunyuanVideo code, the context router, `.github/agents`, the duplicate skill, old A1111 scripts, test-only modules, confirmed dead definitions; move `design/qt_widgets` to an archive branch; delete the 239 merged branches | Medium | S | About 6 to 8k lines, 280 files and 17 MB |
| 9 | Log what happens to each AI suggestion (applied, undone, ignored, prompt version) without its content | High | S | No such field in `src/ai_assist/events.py`. Needs your OK to widen the content rule D7 |
| 10 | A weekly reliability report from the job database and log: failure rate by backend, workflow and model, stalls, memory peaks | High | S to M | 58k jobs recorded and nothing totals them |
| 11 | Cache the phone Learning reads the way PR #813 cached Storyboards | Medium | S | `DiscoveredReviewStore.list_handles` rescans every group from 6 call sites |
| 12 | Clean config and dependencies: test tools out of `requirements.txt`, drop black, one pin authority, pre-commit calls the gate scripts, drop `--showlocals` | Medium | S | Three different mypy setups; unused markers and ignores |
| 13 | Pause between jobs when free RAM is under a floor, and re-baseline after the 64 GB upgrade | Medium | S | Free RAM recorded at 1.2 GB and 0.01 GB |
| 14 | Harden shutdown and update: hard exit by default once the database is closed, and roll back an update that starts but never reports healthy | Medium | S | `STABLENEW_HARD_EXIT_ON_SHUTDOWN_HANG` defaults to 0; rollback only on exit |

### Next: high value, medium effort

| # | Recommendation | Value | Effort | Evidence |
| --- | --- | --- | --- | --- |
| 15 | Run only affected tests on PRs, with the full suite nightly and on `main`, and move harness tests to their own lane | High | M | Routing was built then dropped; `tests/tools` is 21% of test time. Risk: a distant break shows up a day late |
| 16 | Retire finished one-off harnesses and their tests, keeping the verdict notes | High | M | Up to 83k tool lines and 51k test lines; first wave 15 to 25k each. Already your open decision 2 |
| 17 | Generate the phone contract from one source: schema, feature list and test list from the codec, with a removal rule for feature flags | High | M | 5 to 7 hand edits per phone feature; 45 flags in 17 days. Risk: gateway and PC version skew |
| 18 | Split the big live documents and remove conflict magnets: `REVIEW_GATEWAY.md` per feature with an index, one status fragment per PR, and stop committing the generated code map | Medium to High | M | 251 KB document; 65, 50 and 49 of 200 PRs touch the three files |
| 19 | Add recipe skills for repeated repo jobs (phone control, video workflow, model profile, condensing a doc) and rewrite `AGENTS.md` section 5 as one current rule | Medium to High | S to M | Skills are generic today; merge rule stated three times |
| 20 | Prove what is built: fault drills on the real PC and the not-tested rows worked through by the idle-GPU runner, with a cap on unproven features in flight | High | M plus your time | 4 of 59 USABLE; 29 not tested. You decided on 7 December to have no work-in-progress cap |
| 21 | After 2, prune and compact the job database and finish storing repeated results once | High | M | About 590 MB a week; already your open decision 9 |
| 22 | For AI: run the look report after two weeks and keep or cut on the numbers, feed Learning's results into rework advice, and pin worker models in one place | Medium to High | S to M | No verdicts yet; `ai_evidence_summary.py` unused; four pin locations |
| 23 | Faster startup: stagger the background scans and build tabs lazily | Medium | M | 923 of 1,250 modules load at start; recorded stalls of 1.2 to 4.9 s |
| 24 | Total agent token usage automatically from merged PRs, and drop the measurement step for narrow PRs | Medium | S | Data sits in PR bodies with no ledger |
| 25 | A weekly coverage run on `main` that reports per package and gates nothing | Medium | S | Coverage is configured but never run |
| 26 | Start real layering: move the two shared state modules to a leaf package and ratchet the import rules | Medium | S to M | 26 of 29 packages in one cycle |

### Larger bets

| # | Recommendation | Value | Effort | Evidence |
| --- | --- | --- | --- | --- |
| 27 | One typed video intent built by shared Tk-free code for the desktop tab, phone and batch inbox | High | L | Three producers of an untyped dictionary; PR #757 touched 28 files |
| 28 | Give tabs a small public test interface and shared test helpers, so tests stop reaching into internals | Medium | M to L | 1,449 private accesses in `tests/gui_v2`. Enables 27 and 29 |
| 29 | Split the executor's stage functions into per-stage modules behind golden tests | Medium | L | Two functions over 700 lines. Risk: this is the core path |
| 30 | Untangle and retire the Operator Site: rename the shared `site_*` modules into the gateway, then delete the Site-only set | Medium | M to L | 29 files and 10k lines; about 3.4k look Site-only |
| 31 | Make the remote worker the only AI provider and archive the local CPU path with its harness | Medium | M | 11.6k-line harness, five unverified basics. Reverses an earlier decision and loses the offline option |

### Not recommended now

- Rewriting git history to drop 58 MB of old snapshot zips. A force-push is not worth it.
- Natural-language job creation on the phone. Plan requests were 11 of 18 malformed with the small model under the old contract.
- Automatic video identity gates. They need a face model and labelled data first.

## What I could not check

- **Anything that needs running.** Test results, real timings, coverage, freezes, memory behaviour and model quality.
- **GitHub's side.** Real CI durations and failure rates, PR bodies with the measured token lines, and branch protection. Access to GitHub's API was blocked in this session, so CI cost figures are estimates from the repo's own timing file.
- **Your user-level Claude Code files.** The hook, agent and allow-list that the docs mention are not in the repo.
- **The one-off tools count is an upper bound.** Subsystem documents were not counted as live references.

## Checks only your desktop can run

- Startup cost: `python -X importtime -m src.main`.
- Database health: `python tools/job_repository_report.py`, and an integrity check on a copy.
- Crash recovery: end StableNew in Task Manager mid-job, then confirm Forge and Comfy stop and the job shows action-required.
- Shutdown: `scripts\run_shutdown_diag.ps1`, and close the app during a live job.
- After the riser swap and RAM upgrade: rerun the Z-Image with ADetailer job and read the recorded memory peaks.
