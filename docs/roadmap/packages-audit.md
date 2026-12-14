# Audit packages (AUDIT-15 to AUDIT-29)

Open prompts only, kept word for word. State and what each one waits on: [ROADMAP.md](ROADMAP.md). A prompt leaves this
file when its row closes; git history keeps it. Every child's token line is 200,000; where a prompt says less, this wins.
Check paths and line numbers against current `main` before sending.


## Shared rules for AUDIT-15 to AUDIT-26 (append to every package prompt, word for word)

```
Rules for this session (shared by every AUDIT-15 to AUDIT-26 package):
- AGENTS.md governs. Where this prompt and the repository's rules disagree, the repository wins: stop and report.
- Make your own fresh worktree from current origin/main, on a branch named claude/<package id in lower case>. Never work in or touch the owner's running checkout, his job database, his packs or his output folders.
- Record the start time and session id before any discovery, as docs/AI_MODEL_SELECTION.md asks. End with the Model / usage line from python tools/usage_report.py.
- A "Needs" line names earlier work. Check that each item is on main before you start (git log --oneline origin/main, searched for its id). If one is missing, stop and report. Do not build around it.
- Open the files named under "Open first" before anything else. Line numbers are from 12 December 2026 and may have moved, so find things by name. Search docs/CODE_MAP.md and docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md for what you need and never read them whole. If docs/CODE_MAP.md is not in the checkout, make it with python tools/generate_code_map.py.
- Docs: docs/doc_budget.json lists frozen docs. They may shrink and never grow, and several have no room left. STATUS.md is at its 150-line cap: add no line, and edit a line only where this package changes what it states. Write no new work-package document unless this prompt names one. If you touched a document, run python tools/ci/doc_budget.py before the gate.
- Baselines (tools/ci/*_baseline.json and tools/ci/census_timings.json) change only through their own tool's update command, never by hand, and only where this prompt says so.
- Tests, gates and CI stay hermetic. Run nothing on a GPU, start no Forge, Comfy or AI worker, send nothing to a model, and open no real job database. Where a step needs the owner's PC, write it as numbered steps for him and say so in the PR.
- Deploy nothing. Delete no user data. Rename no required check.
- Validation: focused tests first (the ones named here plus those for what you touched), then one run of python tools/ci/run_pr_gate.py with its output sent to a file. Read only the verdict and the failures. Hosted CI is the full-suite verdict. No local full suite.
- If the work needs a decision this prompt did not settle, a wider scope than it names, or a third repair pass, stop and report.
- Push the branch and open a PR from the repository template. Merge only if this prompt says the standing rule applies, and then only as AGENTS.md section 5 allows: the required, full-suite and windows checks green, plain gh pr merge, never --auto, --admin or a CI skip.
- End with a report of at most 150 words: PR number, gate verdict, what only the owner's PC can confirm, any decision you need, and files you changed that were not named here.
```

## Packages AUDIT-15 to AUDIT-26

### AUDIT-15A. Daily full run on main and a shadow record of affected-test selection (recommendation 15, part 1)

```
Work package AUDIT-15A: daily full run on main and a shadow record of affected-test selection. Class: Standard, CI configuration. Model recommendation: Claude Code Sonnet 5.5, high effort.
Needs: AUDIT-03 and AUDIT-05 merged (both change .github/workflows/ci.yml and the gate; AUDIT-05 also changes tools/ci/census_shards.py).
Outcome: main gets a full run of every test each day, and every pull request run records which tests the import-graph selector would have picked and what it would have missed. Pull requests still run everything. No check changes its meaning.
Open first: .github/workflows/ci.yml, tools/ci/validation_plan.py, tools/ci/affected_tests.py, tools/ci/harness_policy.py, tests/tools/test_ci_validation_plan.py, tests/system/test_ci_truth_sync_v2.py, tests/tools/test_ci_affected_tests.py, and finding A3 only in docs/audits/2026-10-16_repo_audit_and_roadmap.md (near line 135).
Design:
- History you must respect: affected-test routing was built on 2026-10-04 (ded8408a) and removed on 2026-10-16 (d0ed3016, PR-DEVEX-CI-160) because it was slower than the full run and missed importers. This package measures. It does not bring routing back.
- Schedule: the cron in ci.yml runs Monday, Wednesday and Friday at 07:00 UTC. Make it daily at 07:00 UTC. tests/tools/test_ci_validation_plan.py pins the cron text, so change the pin with it.
- Shadow record: for pull_request events, run the selector in tools/ci/affected_tests.py over the changed files inside the existing plan step, and write into the plan file: how many tests it selected, how many the full run holds, and the reason whenever the selector would fall back to everything. It falls back for an unknown path, a root file, a workflow, tools/ci, a conftest, pyproject, a requirements file, a file it cannot parse, an empty selection and any event that is not a pull request.
- Miss report: a small script with no dependencies, tools/ci/affected_shadow.py, reads the plan file and the shard results and lists two things in the job summary: failed tests outside the selection, and test files the pull request edited outside the selection. It never fails a job.
- Change no job name, add nothing to the required checks, and add no "types:" to the triggers (tools/ci/ci_truth.py rejects it). What runs stays the full set: docs/Subsystems/Testing/TESTING_AND_CI.md section 15 item 3 forbids path-based selection in the workflow, and that rule stays.
- TESTING_AND_CI.md is frozen with about 146 bytes of room. Change the cadence wording in place without growing the file.
Tests: the three test files above, plus a new test for the miss report on fixture files.
Merge: the owner reviews (CI configuration). Say in the PR how he reads the miss reports after two weeks.
```

### AUDIT-15B. Pull requests run affected tests only (recommendation 15, part 2)

```
Work package AUDIT-15B: pull requests run affected tests only. Class: Architectural, CI configuration. Model recommendation: Claude Code Opus 5.5, high effort.
Needs: AUDIT-15A merged, at least two weeks of its miss reports, and a line the orchestrator adds below that begins "Owner answers:". Without that line, stop.
Outcome: pull request shards run only the selected tests, everything still runs on main each day and whenever the selector falls back, and the rule texts say so.
Open first: the files AUDIT-15A names, tools/ci/census_shards.py, tools/ci/census_timings.json, tools/ci/tree_evidence.py, tools/ci/run_pr_gate.py, tests/system/test_pr_gate.py, tests/tools/test_ci_harness_policy.py, tests/tools/test_ci_census_shards.py, tests/tools/test_ci_tree_evidence.py.
Design:
- This reverses PR-DEVEX-CI-160. Three texts state the opposite today and change in this PR: TESTING_AND_CI.md section 15 item 3, docs/StableNew_Coding_and_Testing_v2.6.md near line 132 ("There is no per-lane routing"), and tests/tools/test_ci_validation_plan.py (test_the_plan_has_no_lane_routing_left_to_rot and the check that "affected:" is not in the workflow).
- Open the PR as a draft first, with a plan in its description: each pinned test you will change and why, the fall-back list, and the miss rate AUDIT-15A measured. Then build.
- One routing policy only: selection is decided in tools/ci/validation_plan.py, never by paths in the workflow file.
- The full-suite check keeps its name and stays required. Renaming a required check changes branch protection, which is the owner's.
- The owner's answers decide: whether tests that import tools/operator_journey join the harness lane, whether the phone browser tests run on every change or only for gateway changes, and what miss rate is acceptable.
- tools/ci/census_timings.json is refreshed from full runs only, never from a selected run. A push to main may reuse pull request evidence (AUDIT-04, tools/ci/tree_evidence.py) only when that evidence was a full run.
- When the selector falls back, the run is the full set. Never an empty or partial run that reports green.
Tests: every test file named above stays green with its pins changed on purpose, plus tests for each fall-back case.
Merge: the owner reviews. Do not merge under the standing rule.
```

### AUDIT-16B. Retire one more harness family the owner releases (recommendation 16)

```
Work package AUDIT-16B: retire one more harness family the owner releases. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Needs: AUDIT-16A merged, and a line the orchestrator adds below that begins "Family for this run:" with the family's letter and the owner's own words closing its condition. Without that line, stop. One family per run, one run at a time.
Outcome: the named family is retired by the retention rule in tools/qualification/README.md, with verdict notes kept.
Open first: the files AUDIT-16A names, plus tests/system/test_njr_construction_guard.py (its allow-list near lines 85 to 104 names harness files).
Families and their written conditions on 12 December 2026:
- B, Z-Image October set: tools/qualification/img151, img153, img154, img154b and tools/acceptance/img_156_zimage_acceptance.py. Condition: "Z-Image qualification closes". STATUS.md still calls Z-Image shutdown and repeated-run stability unresolved.
- C, GUI port set: tools/qualification/gui_port_740, gui_port_742, gui_seam_743. Condition: a Qt package replaces its contract tests, or the owner closes the Qt option. STATUS.md says Qt is parked, which is not closed.
- D, Animate-2 September set: tools/qualification/vid170, vid181, vid184, vid184r, vid184s, vid192. Condition: "Wan-Animate-2 is promoted or rejected".
Design:
- Follow AUDIT-16A's steps for the one family named.
- Imports cross families: vid160b and vid160c are kept only because B and D import them, img115 is imported by img154b, and img_156 imports img_116. Retire a shared piece only when its last importer goes in this same run. Otherwise leave it and say so.
- The ledger cites paths inside vid184s, and a frozen document describes PR-VID-184. Repoint citations and grow no frozen document.
- Remove the family's entries from the allow-list in tests/system/test_njr_construction_guard.py.
Tests: as AUDIT-16A, plus tests/system/test_njr_construction_guard.py.
Merge: the owner reviews.
```

### AUDIT-17. Removal rule for phone feature flags (recommendation 17, the part the phone redesign does not cover)

```
Work package AUDIT-17: removal rule for phone feature flags. Class: Standard, compatibility policy. Model recommendation: Claude Code Sonnet 5.5, high effort.
Needs: PHONE-UX-29 merged (the phone contract from one source, from the phone redesign), and a line the orchestrator adds below that begins "Owner answers:" giving the age in days after which a rollout flag is retired and what the PC does when the gateway is too old to list a retired flag. Without both, stop.
Outcome: every phone feature flag has an added date and a kind, a test fails when a rollout flag outlives its age while the PC still branches on it, and the first batch of old flags is retired on the PC.
Open first: the single contract source PHONE-UX-29 created, services/review_gateway/review_gateway/sync_app.py (FEATURES, near line 108), tests/review_gateway_service/test_sync_api.py, src/app/phone_control/sections.py (the without= variants near line 207), src/app/review_gateway_sync.py (the receipt strippers near line 838).
Design:
- On 12 December 2026 there were 46 flag names, all added within 16 days and none ever removed, about 37 constants in 18 PC files, about 42 membership checks and 12 legacy variants.
- Each flag gets an added date and a kind, rollout or permanent, in the one contract source. Nothing else holds a second copy.
- A service test fails when a rollout flag is older than the owner's age and the PC still has a branch for a gateway without it. Its message says: retire it or mark it permanent.
- Retiring a flag means removing the PC's check, its legacy variant and its stripper. The gateway keeps listing every name, so an older PC keeps working.
- What the PC does with a gateway too old to list a retired flag is the owner's answer. Build exactly that and nothing wider.
- Retire at most ten flags here, oldest first. List the rest in the PR.
- The rule's text goes where PHONE-UX-30 put the as-built pages, or in REVIEW_GATEWAY.md if those do not exist yet. docs/runbooks/review_gateway.md has no room.
Tests: tests/review_gateway_service/test_sync_api.py, the phone control tests for each retired flag, and the new age test.
Merge: the owner reviews. Deploy nothing.
```

### AUDIT-18A. Stop committing the generated code map (recommendation 18)

```
Work package AUDIT-18A: stop committing the generated code map. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, medium effort.
Needs: nothing from the first 14. It edits tools/ci/ci_truth.py, so do not run it beside another package that does.
Outcome: docs/CODE_MAP.md is made on demand and no longer committed, so pull requests stop colliding on it. On 12 December 2026 it was 136 KB and 62 of the last 200 pull requests touched it.
Open first: tools/generate_code_map.py, tests/tools/test_code_map.py, tools/ci/run_required_smoke.py (near line 17, it lists the map's test file), tools/ci/ci_truth.py (near lines 52 and 189), .gitattributes, .gitignore, docs/doc_budget.json, and only the lines that name the map in AGENTS.md (near 102), docs/CODEX_MAP.md (line 4), docs/AGENT_OPERATING_MODEL.md (near 72) and docs/Subsystems/Testing/TESTING_AND_CI.md (near 148, frozen).
Design:
- Remove the file from Git and ignore it at the same path, so a session that makes it locally leaves the checkout clean. CI has a step that fails on a dirty checkout.
- Replace test_the_committed_code_map_is_current with a test that renders the map from the tree into a temporary folder and checks that it renders and is stable. Keep the other tests in that file.
- Every text that tells a reader to open the map now tells them to make it first with python tools/generate_code_map.py. The dead-reference scan in ci_truth.py fails on a backticked docs/ path that does not exist: prefer rewording the references, and only if that cannot work give the scan this one named generated path.
- Document budget: if total_budget in docs/doc_budget.json counted the map, lower it by the map's size through the budget tool and say so in the PR. Do not leave slack that nothing earned.
- TESTING_AND_CI.md may not grow. Shorten its line or keep its length.
Tests: tests/tools/test_code_map.py, tests/system/test_ci_truth_sync_v2.py, and the document budget check.
Merge: the owner reviews (it changes a line of AGENTS.md and the document budget).
```

### AUDIT-18B. Status by area in small files (recommendation 18)

```
Work package AUDIT-18B: status by area in small files. Class: Standard, governance text. Model recommendation: Claude Code Sonnet 5.5, high effort.
Needs: a line the orchestrator adds below that begins "Owner answers:" accepting or changing the design here. Without it, stop.
Outcome: two pull requests that report on different areas no longer edit the same lines of STATUS.md. On 12 December 2026 the file sat at its 150-line cap and 50 of the last 200 pull requests touched it, mostly rewriting one long bullet in place.
Open first: STATUS.md, tools/ci/ci_truth.py (the STATUS caps near lines 30 to 35 and the dead-reference scan), docs/doc_budget.json, docs/DOC_BUDGET.md, tools/ci/doc_budget.py, and only the lines that point at STATUS.md in AGENTS.md and CLAUDE.md.
Design, unless the owner's answers change it:
- STATUS.md stays the named authority and keeps direction, holds and safety constraints, the open owner decisions with their numbers, and "Keeping this file true".
- The per-area lines for active and built work move to one small file per area under docs/status/, for example image, video, phone, review, learning, ai, runtime and tooling. STATUS.md links each in one line. Nothing is generated, so every file reads without a tool.
- The rule "No per-PR bullets" stays and covers the area files: a PR edits the existing line for its area.
- Caps: each area file gets a line cap and a byte cap in tools/ci/ci_truth.py beside the STATUS caps, because a docs-only change runs only that check. Record each new file in the document budget with python tools/ci/doc_budget.py --record.
- Move text word for word. Change no statement while moving it. The PR shows a table of old line to new place.
- AGENTS.md and CLAUDE.md pointers that say to read STATUS.md gain "and the area file for your work". CLAUDE.md has a 40-line cap and stood at 37.
Tests: tests/system/test_ci_truth_sync_v2.py and the document budget check, plus tests for the new caps.
Merge: the owner reviews.
```

### AUDIT-19B. Recipe skill for a phone control (recommendation 19)

```
Work package AUDIT-19B: recipe skill for a phone control. Class: Narrow. Model recommendation: Claude Code Sonnet 5.5, medium effort.
Needs: AUDIT-19A merged, and PHONE-UX-13 and PHONE-UX-29 from the phone redesign merged. Those two change how a phone control is added, so a recipe written before them would be wrong within days. If the owner tells the orchestrator to go ahead sooner, the orchestrator says so in a line below.
Outcome: one skill, .claude/skills/add-phone-control/SKILL.md, in the same form as the three from AUDIT-19A.
Open first: one skill from AUDIT-19A for form, tools/ci/ci_truth.py near line 206, and the newest merged PHONE-UX pull request that added or moved a control (git log --oneline origin/main, searched for PHONE-UX).
Design:
- Take the worked example from after the redesign, not before it. The older examples are bb18c272 (PHONE-RERUN, PR 780, 20 files) and 2905a41b (MORE-INFO-2, PR 794, 23 files): use them only to list which layers a control touches (gateway, sync, PC handler, phone screen, labels, tests).
- The skill names the one contract source, the labels file and the test hooks the redesign introduced, and the phone build rules checked by tests/review_gateway_service/test_static_rules.py.
- At most 80 lines. It restates no rule from AGENTS.md.
Tests: tests/system/test_ci_truth_sync_v2.py and the cheap required checks.
Merge: standing rule applies.
```

### AUDIT-19C. AGENTS.md section 5 as one current rule, with one rule for GPU runs (recommendations 19 and 20)

```
Work package AUDIT-19C: AGENTS.md section 5 as one current rule, with one rule for GPU runs. Class: Standard, governance text. Model recommendation: Claude Code Sonnet 5.5, high effort.
Needs: nothing from the first 14. If the owner gave a ruling on GPU runs, the orchestrator adds it below in a line that begins "Owner answers:".
Outcome: section 5 states the merge and protected-action rule once, as it stands today, and every other copy agrees with it. Texts that disagree about who may start a GPU run are brought to one wording. No behaviour changes.
Open first: AGENTS.md section 5 (lines 117 to 175), CLAUDE.md lines 24 to 35, STATUS.md (the two idle-GPU lines and the last line of "Holds and safety constraints"), tools/qualification/README.md lines 1 to 12, docs/runbooks/qual_system_840.md section 2.
Design:
- Section 5 has five paragraphs and gives the merge rule three times. The current rule is the owner's blanket merge authority of 2026-12-05. Rewrite the section as: what a session may do without asking, the protected actions that need the owner by name, and how to merge.
- Keep the heading and its number. A dozen or more files cite "AGENTS.md section 5".
- Keep every quoted owner sentence word for word with its date. Keep the list of protected actions complete.
- GPU runs: AGENTS.md (near line 164) gives "a GPU run" as an example of an action reserved by name, and tools/qualification/README.md and the runbook's section 2 ask for fresh owner authorization of each plan. STATUS.md records the owner's standing idle-GPU authority of 2026-12-07 and says physical runs need no per-plan go-ahead under it: only on an empty app queue, phone submissions first, never beside a live job. Unless the owner's answers say otherwise, bring the other texts to STATUS.md's wording, with its three limits.
- The last line of "Holds and safety constraints" in STATUS.md still says never to merge without explicit owner approval. Edit it in place to agree with section 5. Add no line.
- CLAUDE.md has a 40-line cap and stood at 37. Shorten its copy to a pointer if you can.
- The PR body carries the full new section 5, a table of every old sentence marked kept, merged or dropped with the reason, and the sentence "No behaviour changes". If any row would change what a session may do, stop and report instead.
Tests: tests/system/test_ci_truth_sync_v2.py and the cheap required checks. No test pins the section's text.
Merge: the owner reviews. This PR must not merge under the rule it rewrites.
```

### AUDIT-20C. Rated batches write their outcome to the ledger (recommendation 20)

```
Work package AUDIT-20C: rated batches write their outcome to the ledger. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, medium effort.
Needs: nothing from the first 14. First check that it is not already built or in flight: search main and the open branches for BatchOutcomeSink. If you find it, stop and report "already done" or "in flight" with the branch.
Outcome: when the owner rates a finished idle-GPU batch, its peaks, sitting id, who rated it and the verdict reach the capability ledger once, through the ledger's own writer. This is step IG-7 in the repository's own plan, which STATUS.md lists as next.
Open first: docs/work_packages/IDLE-GPU-100_idle_batch_inbox.md (the IG-7 row near line 357 and the section it points to), src/app/batch_inbox/rating_sitting.py, src/app/batch_inbox/service.py, tools/qualification/system840/ledger.py, docs/runbooks/qual_system_840.md.
Design:
- Build what the plan's IG-7 row says: a BatchOutcomeSink protocol, the record-outcome call with its supports argument, and the hand-off to the ledger writer.
- A batch hands its outcome exactly once. A second rating of the same batch changes nothing and says so.
- Only a rated batch writes. An unrated or failed batch writes nothing.
- No ledger row becomes usable from this code alone: the ledger's own rules decide the state.
Tests: tests/learning/ as the plan names, tests/app/batch_inbox/ and the ledger tests.
Merge: standing rule applies.
```

### AUDIT-21C. Offline trim-and-compact tool, only what the owner approved (recommendation 21)

```
Work package AUDIT-21C: offline trim-and-compact tool, only what the owner approved. Class: Architectural, destructive migration. Model recommendation: Claude Code Opus 5.5, high effort.
Needs: AUDIT-14 and AUDIT-21A merged, and text the orchestrator adds below under "Approved design:" with the owner's own words authorizing it. Without that text, stop.
Outcome: one command-line tool the owner runs himself with the app closed. It does exactly what the approved design says and nothing more.
Open first: the approved design below, src/queue/job_database_backup.py, src/queue/job_repository.py (open, close and table definitions only), tools/job_repository_report.py, src/queue/job_hygiene_report.py.
Design:
- Dry run by default. Changing anything needs an explicit flag and the path to the id list the owner approved.
- It refuses to run while the app holds the database, takes a backup first with the existing backup code and stops if the backup fails, runs the integrity check after compacting, and prints sizes before and after and the path of the backup.
- The app never calls it. No test, gate or CI job runs it on a real database: tests build small fixture databases in a temporary folder.
- It touches only what the approved design names. Anything the design did not settle is a stop.
Tests: fixture databases covering each approved action, a refused run while a second connection holds the file, a failed backup, and a restore from the backup.
Merge: the owner reviews. Only the owner runs the tool on his data.
```

### AUDIT-22C. Accept a range of worker versions, only on the owner's yes (recommendation 22)

```
Work package AUDIT-22C: accept a range of worker versions. Class: Standard, security boundary. Model recommendation: Claude Code Opus 5.5, high effort.
Needs: AUDIT-22A merged, and a line the orchestrator adds below that begins "Owner answers:" saying yes and which range. Without it, stop.
Outcome: a worker update inside the approved range no longer stops all remote AI. Today the approval requires one exact runtime version, so after an update every remote call fails with an identity mismatch and stored approvals read as damaged.
Open first: the single pin source from AUDIT-22A, src/ai_assist/remote_preview.py (the approval check), src/ai_assist/remote.py (the probe), and in docs/Subsystems/AiAssist/AI_ASSIST.md only decision D27 and the approval identity section (search for them; the document is frozen with about 84 bytes of room).
Design:
- The range lives in the one pin source. The probe still reports the exact version, and the record of each call still stores it.
- Anything outside the range fails closed exactly as today. The model names stay exact.
- An approval stored under an older exact version inside the range reads as valid, not damaged.
- This amends a recorded decision. Change its text in place without growing the document, and quote the owner's answer in the PR.
Tests: in range, below range, above range, a stored old approval, and a worker that reports no version.
Merge: the owner reviews.
```

### AUDIT-23B. Stagger background scans at startup (recommendation 23)

```
Work package AUDIT-23B: stagger background scans at startup. Class: Standard. Model recommendation: Claude Code Sonnet 5.5, high effort.
Needs: AUDIT-23A merged and AUDIT-14 merged (shutdown must still find and stop every background task). If the owner pasted his numbers, the orchestrator adds them below under "Startup numbers:".
Outcome: background scans start one after another once the window is up, instead of together during startup. The stalls recorded in the repository ran from 1.2 to 4.9 seconds.
Open first: docs/work_packages/STARTUP-STALL_startup_and_ui_stalls.md, src/main.py, src/app_factory.py, src/gui/widgets/lora_picker_panel.py (LoRA discovery near line 76), src/controller/app_controller_services/shutdown_coordinator.py.
Design:
- Candidates, to confirm against the numbers: LoRA discovery, the Site index, the gateway publish, GPU telemetry and the readiness checks.
- One small scheduler starts them in a fixed order with a gap, after first paint. Each can be cancelled, and shutdown cancels whatever has not run.
- For each scan you delay, show that nothing needs its result sooner: the screen shows a waiting state and fills in when the scan lands.
- No widget is touched off the main thread.
- Put the before and after tables from AUDIT-23A's tool in the PR if the owner's numbers are there. Otherwise say what he should measure.
Tests: order and spacing, cancel on shutdown, and each delayed consumer's waiting state.
Merge: standing rule applies.
```

### AUDIT-24A. Weekly usage totals from merged pull requests (recommendation 24)

```
Work package AUDIT-24A: weekly usage totals from merged pull requests. Class: Standard, CI configuration. Model recommendation: Claude Code Sonnet 5.5, medium effort.
Needs: AUDIT-03, AUDIT-05 and AUDIT-12 merged (they change the CI tests this package extends).
Outcome: once a week, and on demand, a job totals the token usage recorded in merged pull requests by model, effort and class. The same script runs locally. Nothing is committed.
Open first: tools/ci/check_pr_evidence.py (USAGE_FIELDS, _check_usage, split_sections and _fields: reuse the parser), .github/pull_request_template.md (the "Model / usage" section), docs/AI_MODEL_SELECTION.md near line 72 (totals are not kept in a separate ledger file), tests/tools/test_pr_evidence.py, tests/system/test_ci_truth_sync_v2.py, tests/tools/test_ci_validation_plan.py, docs/Subsystems/Testing/TESTING_AND_CI.md near line 379 (rules for a new workflow job).
Design:
- tools/ci/usage_ledger.py reads merged pull request bodies through the GitHub REST API, paged by number, parses the usage section with the checker's own parser so there is one schema, and prints a table and JSON: tokens by week, model, effort and class, with pull requests marked UNAVAILABLE counted apart. It takes --since.
- A new workflow file, not a job in ci.yml: weekly and on demand, read-only permissions for contents and pull requests, the default token only, actions pinned by SHA, an explicit timeout. It writes the job summary and one artifact. It is not a required check.
- The usage line is not in squash commit messages, so the API is the only source. Never estimate a missing value or turn tokens into a price.
Tests: the script on fixture bodies, including a malformed section, and the workflow rules the CI tests already enforce.
Merge: the owner reviews (CI configuration and a token permission).
```

### AUDIT-24B. Narrow pull requests skip the token measurement (recommendation 24)

```
Work package AUDIT-24B: narrow pull requests skip the token measurement. Class: Standard, governance text. Model recommendation: Claude Code Sonnet 5.5, high effort.
Needs: AUDIT-24A merged (same checker file). If the owner gave his own wording, the orchestrator adds it below in a line that begins "Owner answers:".
Outcome: a Narrow package reports its model and effort and may leave out the measurement window and measured tokens. Standard and Architectural packages are unchanged. The owner wrote the current policy, so the wording is his.
Open first: AGENTS.md lines 228 to 229 and 242 to 245, docs/AI_MODEL_SELECTION.md (at its 90-line cap), .github/pull_request_template.md lines 37 to 45, tools/ci/check_pr_evidence.py (_check_usage), docs/CODEX_WORK_PACKAGE_TEMPLATE.md lines 96 to 97, .claude/skills/completion-report/SKILL.md step 3, docs/AGENT_OPERATING_MODEL.md near line 145, tests/system/test_ci_truth_sync_v2.py (near lines 343 to 372), tests/tools/test_pr_evidence.py.
Design:
- Default wording unless the owner gave his own: "A Narrow package reports model and effort. Its measurement window and measured tokens are optional."
- The checker needs to know the class from the PR body before it can relax the two fields. The template records it under its "Execution class" heading: read it from there. If the checker cannot read it reliably in that form, fix that first and say so.
- Change every place named above so they agree. docs/AI_MODEL_SELECTION.md may not gain a line.
- AUDIT-24A's totals show Narrow pull requests without numbers as "not measured (Narrow)", apart from UNAVAILABLE.
Tests: the two test files above, with cases for Narrow with and without numbers and Standard without numbers, which still fails.
Merge: the owner reviews.
```

### AUDIT-25. Weekly coverage report on main (recommendation 25)

```
Work package AUDIT-25: weekly coverage report on main. Class: Standard, CI configuration. Model recommendation: Claude Code Sonnet 5.5, medium effort.
Needs: AUDIT-12 merged (it is: pytest-cov is pinned in requirements-dev.txt) and AUDIT-05 merged (it changes tools/ci/census_shards.py).
Outcome: once a week, and on demand, a job measures test coverage on main and reports it per package. It gates nothing.
Open first: pyproject.toml (the two tool.coverage tables near lines 145 to 165), tools/ci/census_shards.py (the run-shard command), tools/ci/coverage_guard.py (coverage already runs inside the required job for pull requests that change tests), tests/system/test_dev_environment_pins.py, tests/system/test_ci_truth_sync_v2.py, tests/tools/test_ci_validation_plan.py, docs/Subsystems/Testing/TESTING_AND_CI.md near line 379.
Design:
- A new workflow file, not jobs in ci.yml: adding jobs there breaks the pinned job list and would distort the shard timings. Weekly and on demand, read-only permissions, actions pinned by SHA, explicit timeouts, dependency caching as the CI tests require. Linux only.
- Run the same five shards as the full run, each under coverage, through the run-shard command. A combine job merges the data. Set relative_files in the coverage settings so shard data combines.
- tools/ci/coverage_report.py, standard library only, turns the combined data into one table per top-level package under src/ and writes it to the job summary and an artifact.
- A shard that produces no data fails the job. Never report a partial number as the total.
- No threshold, no required check, no comment on pull requests. Branch coverage stays off in this first version: say so in the PR.
- Coverage runs must never feed tools/ci/census_timings.json.
Tests: the report script on fixture data, and the workflow rules the CI tests already enforce.
Merge: the owner reviews (CI configuration).
```

### AUDIT-26. Move the two shared state modules to a leaf package (recommendation 26)

```
Work package AUDIT-26: move the two shared state modules to a leaf package. Class: Architectural, package boundaries. Model recommendation: Claude Code Sonnet 5.5, high effort.
Needs: AUDIT-03 merged (same ratchet tool and baselines). Run alone: it rewrites imports in about 160 files, so no other package may be open while it is.
Outcome: src/controller/runtime_state.py and src/gui/learning_state.py live in src/state/, every importer points there, and a ratchet stops src/state from importing the rest of src.
Open first: the two modules, the contents of src/state/, tools/ci/run_architecture_ratchets.py, tools/ci/architecture_baseline.json, tools/ci/ruff_ratchet_baseline.json (one of the two files has an entry near line 425), AGENTS.md section 2 (compatibility layers) and section 4.
Design:
- Both modules use only the standard library. On 12 December 2026 runtime_state was imported by about 30 statements in 29 source files, and outside controller and gui only CancelToken and CancellationError were used. learning_state was imported by 26 statements in 24 files, 17 of them in src/learning. Tests add about 40 statements in 37 files and 86 in 74.
- No shim and no re-export stays behind: AGENTS.md section 2 forbids a compatibility layer without a removal condition. Rewrite every importer, tests included, in this one PR.
- Be honest about the gain. By a static estimate this move does not shrink the 26-package import cycle. The PR promises removed edges (pipeline to controller, queue to controller, image backends to controller, most of learning to gui) and no new ones. Do not claim a smaller cycle unless the tool shows it.
- Ratchets: record the removed edges with python tools/ci/run_architecture_ratchets.py --update, because an unrecorded improvement also fails. Add the rule that src/state imports nothing from src outside itself. Update the ruff baseline through its own tool.
- docs/Subsystems/Learning/LEARNING.md names the old path (near lines 66 and 1261) and is frozen with 24 bytes of room. The new path is two characters longer in each place: check the budget.
- If docs/CODE_MAP.md is still committed, regenerate it in the same PR.
Tests: the architecture and ruff ratchets, and the focused tests for controller, gui and learning. Hosted CI is the verdict for the rest.
Merge: the owner reviews.
```

## How the two lanes run (AUDIT-28 and 29)

| Lane | Packages, in order | Model and effort | Merge |
|---|---|---|---|
| 28, video tab test interface | 28A, then 28B, then 28C | Sonnet 5.5 medium | Standing rule (tests only, low risk) |
| 29, executor split | 29A, then 29B, then 29C | 29A Opus 5.5 high, 29B Sonnet 5.5 high, 29C Opus 5.5 high | Rob reviews each (core image path) |

- The two lanes touch different files (tests/gui_v2 and tests/helpers against src/pipeline and tests/pipeline), so one child from each lane can run at the same time. Inside a lane, run one child at a time: each package lowers a ceiling or moves code that the next one builds on.
- Expected usage (estimates, cache read): 28A 4 to 6M, 28B 4 to 6M, 28C 3 to 5M, 29A 8 to 12M, 29B 6 to 10M, 29C 8 to 12M.
- No package uses extra high effort, following the token rules of 13 December. The CODE-HEALTH plan suggested extra high for slice 8's thread work; 29A asks for Opus 5.5 high and a separate verify-change pass instead.

## Overlap with work already running (AUDIT-28 and 29)

- **AUDIT-26 (layering, 15 to 26 set):** it moves src/controller/runtime_state.py into src/state, and src/pipeline/executor.py imports CancellationError from it (line 114). Do not run a 29 package while AUDIT-26 is open. Whichever merges second rebases; the conflict is one import line.
- **AUDIT-15A and 15B (test routing):** 28 adds one helper imported by many video tab tests. No shared files, but if 15B's affected-test selection is live, a change to that helper selects all video tab tests. That is correct behaviour, not a conflict.
- **AUDIT-23C (lazy tabs):** the video tab stays built at startup, so no overlap.
- **PHONE-UX packages:** none touch src/pipeline/executor.py or the desktop video tab tests. tests/gui_v2/test_phone_clip_parity.py (in 28C) is the one shared-looking file; it is a PC-side test.
- **Video feature work (STORY-MIX, CAM-343 and others):** these regularly edit the same video tab tests that 28 migrates (STORY-MIX-1 edited test_v1_6_continue_panel.py). Before each 28 child starts, the orchestrator checks for an open PR on the files in its list and waits if there is one.
- **Image work on executor.py:** 28 commits touched it in the last month. Before each 29 child starts, the orchestrator checks for an open PR that changes src/pipeline/executor.py and waits if there is one.
- **The CODE-HEALTH plan:** 29A is slice 8 of docs/work_packages/CODE-HEALTH_appcontroller_executor_review.md, which Rob approved for later on 28 November 2026 ("PRs 1–6 now, 7–8 later"). Slices 1 to 6 are merged. Slice 7 (the AppController sidebar contract) is not part of this and stays unstarted.

## Shared rules for AUDIT-28 and AUDIT-29 (append to every package prompt, word for word)

```
Rules for this session (shared by every AUDIT-28 and AUDIT-29 package):
- AGENTS.md governs. Where this prompt and the repository's rules disagree, the repository wins: stop and report.
- Read AGENTS.md by section: grep its headings and read sections 5, 7 and 8 only. Do not read it whole.
- Never read a file over about 400 lines whole. Grep for the name you need, then read that line range. Read each file once and keep notes in your reply instead of re-reading. src/pipeline/executor.py and src/gui/views/video_workflow_tab_frame_v2.py are each over 4,000 lines.
- Make your own fresh worktree from current origin/main, on a branch named claude/<package id in lower case>. Never work in or touch the owner's running checkout, his job database, his packs or his output folders.
- Record the start time and session id before any discovery, as docs/AI_MODEL_SELECTION.md asks. Record the Model / usage line from python tools/usage_report.py at closeout, after the PR is open, so it covers the whole session.
- A "Needs" line names earlier work. Check that each item is on main before you start (git log --oneline origin/main, searched for its id). If one is missing, stop and report. Do not build around it.
- Open the files named under "Open first" before anything else. Line numbers are from 13 December 2026 (commit 2b027ed3) and may have moved, so find things by name.
- Docs: docs/doc_budget.json lists frozen docs. They may shrink and never grow. docs/work_packages/CODE-HEALTH_appcontroller_executor_review.md is frozen. STATUS.md is at its 150-line cap: add no line. Write no new work-package document. If you touched a document, run python tools/ci/doc_budget.py before the gate.
- Baselines (tools/ci/*_baseline.json and tools/ci/census_timings.json) change only through their own tool's update command, never by hand, and only where this prompt says so. Never raise a ceiling to make the work fit: if it does not fit, stop and report.
- Behaviour does not change. Where a test's assertion would have to change for reasons other than how it reaches the code, stop and report.
- Tests, gates and CI stay hermetic. Run nothing on a GPU, start no Forge, Comfy or AI worker, and open no real job database.
- Validation: the focused tests named here first, then one run of python tools/ci/run_pr_gate.py in the foreground with its output sent to a file. Wait for it in the same turn. Read only the verdict and the failures. Hosted CI is the full-suite verdict. No local full suite.
- If the work needs a decision this prompt did not settle, a wider scope than it names, or a third repair pass, stop and report. Accept no new scope in this session: an extra piece needs its own package.
- Push the branch and open a PR from the repository template. Merge only if this prompt says the standing rule applies, and then only as AGENTS.md section 5 allows: the required, full-suite and windows checks green, plain gh pr merge, never --auto, --admin or a CI skip.
- Send no interim messages. Report once, when the PR is open or when you are blocked, in at most 150 words: PR number, gate verdict, any decision you need, and files you changed that were not named here.
```

## Packages AUDIT-28 and AUDIT-29

### AUDIT-28A. A test driver for the video tab, first six files and a ceiling (recommendation 28, part 1)

```
Work package AUDIT-28A: a test driver for the video tab. Class: Standard, tests only. Model recommendation: Claude Code Sonnet 5.5, medium effort. Expected usage: about 4 to 6M cache read.
Needs: nothing.
Outcome: video tab tests reach the tab through one driver in tests/helpers instead of its private names, so the later move of logic out of the tab (audit recommendation 27) changes one helper, not dozens of tests. A test stops the count of private reaches from growing.
Open first: tests/helpers/make_video_313.py (make_app and make_window), tests/gui_v2/test_vux3_source_card.py (28 private reaches), tests/gui_v2/test_vux2_make_bar.py (26), tests/gui_v2/test_pr_vid_ux_313_make_video.py (25), tests/gui_v2/test_video_workflow_experiment_ui.py (19), tests/gui_v2/test_pr_vid_ux_360_task_first.py (18), tests/gui_v2/test_video_workflow_motion_prep_ui.py (17). In src/gui/views/video_workflow_tab_frame_v2.py, read only the list of public methods (grep "^    def [a-z]") and the private names the six files use.
Design:
- New tests/helpers/video_tab_driver.py with a VideoTabDriver that wraps one VideoWorkflowTabFrameV2. It offers named operations and reads, for example submit(), queue(), set_text(widget, value), run_summary(), batch_session(), card(card_id), pins(), queue_route(), select_workflow(workflow_id), refresh_summary(). Name them for what a test does, not for the private they wrap.
- Prefer the tab's public methods where one exists (select_task, select_view, visible_card_ids, get_video_workflow_state, set_source_image_path, set_source_bundle, apply_make_video_defaults and the others). Reach a private name only inside the driver, one small method per need.
- Across all tests at 2b027ed3: 356 reaches of tab._ in 41 files, over 94 private names. The most used: _on_submit 52, _set_text_value 21, _run_summary 17, _refresh_workspace_summary 14, _batch_session 13, _driver_host 12, _cards 11, _pins 10, _row_widgets 8, _queue_route 8. Cover what the six files need plus these ten.
- Migrate the six files above. Each test keeps its name, its steps and its assertions; only the way it reaches the tab changes. A test that checks internal state the driver cannot offer as a plain read stays as it is: list it in the PR.
- New tests/system/test_video_tab_private_reach_ceiling.py: counts tab._ reaches in test files that import VideoWorkflowTabFrameV2, video_workflow_tab_frame_v2 or make_video_313, outside video_tab_driver.py, and fails above a ceiling constant written in the test. Set the constant to the count after your migration. A comment says it may only go down.
- No change under src/. If the driver seems to need one, stop and report. The tab is at its file-size ceiling of 4,080 lines and must not grow.
Tests: the six migrated files pass with the same number of tests as before; the ceiling test passes; tests/gui_v2 files that import make_video_313 still pass.
Merge: standing rule applies.
```

### AUDIT-28B. Move the next twelve video tab test files to the driver (recommendation 28, part 2)

```
Work package AUDIT-28B: move the next twelve video tab test files to the driver. Class: Standard, tests only. Model recommendation: Claude Code Sonnet 5.5, medium effort. Expected usage: about 4 to 6M cache read.
Needs: AUDIT-28A merged.
Outcome: the twelve files below reach the video tab only through VideoTabDriver, and the ceiling falls by what they removed.
Open first: tests/helpers/video_tab_driver.py, tests/system/test_video_tab_private_reach_ceiling.py, then the files (reach counts at 2b027ed3): tests/gui_v2/test_workspace_layout_resilience_v2.py (16), test_vid_ux_384_layout.py (15), test_v1_6_continue_panel.py (15), test_vux7_driver_card.py (14), test_recipe_rows_rc3.py (13), test_v1_rerun_with_tweaks_ui.py (12), test_v1_follow_driver_panel.py (12), test_pr_vid_motion_354_convert_dialog.py (10), test_focused_operator_workspace_110.py (10), test_pr_vid_motion_420_alignment_ui.py (9), test_v1_prompt_motion_panel.py (8), test_recipe_bar_rc2.py (8). All under tests/gui_v2.
Design:
- Same rules as AUDIT-28A: tests keep their names, steps and assertions; prefer the tab's public methods; add driver methods named for what a test does.
- The layout and scroll tests (workspace_layout_resilience, vid_ux_384_layout) reach frames such as _body_frame, _body_scroll, _media_scroll and _header_frame. Give the driver read-only accessors for these under one clearly named group, for example layout_parts(). Do not make them public on the tab.
- Lower the ceiling constant to the new count.
- No change under src/. If one seems needed, stop and report.
Tests: the twelve files pass with the same number of tests; the ceiling test passes.
Merge: standing rule applies.
```

### AUDIT-28C. Move the remaining video tab test files to the driver (recommendation 28, part 3)

```
Work package AUDIT-28C: move the remaining video tab test files to the driver. Class: Standard, tests only. Model recommendation: Claude Code Sonnet 5.5, medium effort. Expected usage: about 3 to 5M cache read.
Needs: AUDIT-28B merged.
Outcome: every video tab test reaches the tab through VideoTabDriver, and the ceiling is the count of what is deliberately left.
Open first: tests/helpers/video_tab_driver.py, tests/system/test_video_tab_private_reach_ceiling.py, then list the files that still reach tab._ with: grep -rlE "\btab\._" tests, limited to files that import VideoWorkflowTabFrameV2, video_workflow_tab_frame_v2 or make_video_313. At 2b027ed3 that was 23 files with 1 to 7 reaches each (76 in all), among them test_video_workflow_motion_readiness_ui.py, test_pr_vid_ux_311_runtime_strip.py, test_pr_vid_seq_331a_sequence_ui.py, test_pr_vid_cam_343_hidden_camera_field.py, test_video_workflow_batch_ui.py and test_phone_clip_parity.py.
Design:
- Same rules as AUDIT-28A and 28B.
- Also check for the same tab reached under other names (for example frame._ or t._ on a VideoWorkflowTabFrameV2). Migrate those you find in these files and widen the ceiling test's pattern to count them, in the same PR.
- Where a reach is left on purpose (a test of a private helper's own logic), keep it, name it in the PR, and set the ceiling to what is left.
- No change under src/.
Tests: every changed file passes with the same number of tests; the ceiling test passes at its new value.
Merge: standing rule applies.
```

### AUDIT-29A. The generation dispatcher, CODE-HEALTH slice 8 (recommendation 29, part 1)

```
Work package AUDIT-29A: the generation dispatcher (slice 8 of the CODE-HEALTH plan). Class: Architectural, behaviour-preserving. Model recommendation: Claude Code Opus 5.5, high effort, with an independent verify-change pass (the repository's .claude/skills/verify-change) before the PR is marked ready. Expected usage: about 8 to 12M cache read.
Needs: no open PR that changes src/pipeline/executor.py (check with git log and the open PR list), and AUDIT-26 either merged or not running.
Outcome: the WebUI image dispatch and its progress poll thread live in their own module, src/pipeline/generation_dispatcher.py, which owns the poll worker, its three Events and the stall and cancel state, and receives per-run state explicitly. src/pipeline/executor.py shrinks by about 700 to 800 lines.
Open first: docs/work_packages/CODE-HEALTH_appcontroller_executor_review.md, by section only: section 5 (the executor bullets "Per-run state" and "The poll thread"), section 7 (row 8), section 11 (what not to do) and section 18 (slice 5, the pattern to follow). In src/pipeline/executor.py, by grep: _generate_images (near line 1470), _generate_images_with_recovery (1474), _poll_progress_loop (1651), _generate_images_with_progress (2048), the stall constants near lines 185 to 200. Then src/pipeline/runtime_admission.py (how slice 5 passed ports), tools/ci/controller_surface_baseline.json (executor ceiling 4,856).
Design:
- Characterization first, committed before the move and passing on the old code: a deterministic fake-clock test of stall, then interrupt, then restart ordering, from the thread's point of view, plus the cancel path. Use the existing harness from tests/pipeline/test_stage_artifact_characterization_ch2.py where it fits.
- Move the four functions above and the poll-loop helpers they alone use into src/pipeline/generation_dispatcher.py, unchanged in behaviour. The dispatcher keeps no state from one run to the next. The client, the job id, the status sink, the cancel token, the process manager and the snapshots reach it as ports read at call time, as RuntimeAdmission does.
- Existing patches must keep working without editing the tests. Tests patch these executor module names, and the dispatcher must see a patched value: time (15 patches), get_global_webui_process_manager (23), collect_gpu_snapshot (14), collect_process_risk_snapshot (3), STALL_INTERRUPT_THRESHOLD_BY_STAGE (13), PROGRESS_STALL_THRESHOLD_SEC (13), STALL_INTERRUPT_THRESHOLD_SEC (11), POST_INTERRUPT_STALL_GRACE_SEC (3), POST_PROGRESS_RESPONSE_STALL_THRESHOLD_SEC (2), _capture_webui_tail (3). Bind them through the executor module at call time, the way slice 5 did. Tests also patch these Pipeline methods, so they stay on Pipeline as one-line seams: _generate_images (7) and _generate_images_with_progress (5).
- Keep as they are: _progress_lock (removing it is a behaviour question), the one-second teardown wait, the restart started from the poll thread, and the small window where _active_managed_stall_escalation and _dispatch_cancel_token are assigned after submit. List anything else odd you find in the PR; fix nothing.
- New file limits from AUDIT-03: a new src file may not pass 800 lines. If the dispatcher would, stop and report. Lower the executor's file-size ceiling and, if they fall, its mypy and broad-except entries, through each check's own update command. The dispatcher's complexity entries come from the same update command and must equal the moved functions' old entries; no other entry changes.
- Docs: CODE-HEALTH_appcontroller_executor_review.md is frozen. Change only its Status line at the top to say slice 8 is done in this PR, in the same number of bytes or fewer (shorten the wording around it). Put the before and after table and the found-not-fixed list in the PR body.
Tests: the new characterization test; tests/pipeline/test_executor_progress_polling.py, test_pr_harden_009_r1d_managed_stall_policy.py, test_pr_harden_009_r1a_txt2img_cancellation.py, test_pr_harden_009_r2_img2img_cancellation.py, test_adetailer_progress_semantics.py, test_stage_admission_sequence_characterization_ch5.py and test_stage_artifact_characterization_ch2.py, all unchanged.
Merge: wait for the owner's review.
```

### AUDIT-29B. Move txt2img, img2img, upscale and SVD stage bodies into their own modules (recommendation 29, part 2)

```
Work package AUDIT-29B: move four stage bodies into their own modules. Class: Standard, behaviour-preserving. Model recommendation: Claude Code Sonnet 5.5, high effort. Expected usage: about 6 to 10M cache read.
Needs: AUDIT-29A merged, and no open PR that changes src/pipeline/executor.py.
Outcome: run_txt2img_stage, run_img2img_stage, run_upscale_stage and run_svd_native_stage each live in their own module under a new package src/pipeline/stages/, and Pipeline keeps a one-line forward for each with the same signature. The WebUI and SVD backends and the tests call Pipeline exactly as before.
Open first: docs/work_packages/CODE-HEALTH_appcontroller_executor_review.md section 11 only, and section 8's last paragraph (the family branches stay). In src/pipeline/executor.py by grep: run_txt2img_stage (near line 3081, 729 lines), run_img2img_stage (3811), run_svd_native_stage (4160), run_upscale_stage (4282, 506 lines), and _admit_stage (991). Then the callers, src/image_backends/webui_family_backend.py and src/video/svd_native_backend.py, and src/pipeline/stage_artifact_writer.py.
Design:
- First, for each of the four stages, add a characterization test that records the exact payload sent to the fake client and the artifacts written, on the slice 2 harness (tests/pipeline/test_stage_artifact_characterization_ch2.py). Commit and pass these on the old code before moving anything.
- Move each body unchanged into src/pipeline/stages/txt2img.py, img2img.py, upscale.py and svd_native.py as a function that takes the Pipeline as its first argument. Do not copy the admission preamble: each body keeps its single _admit_stage call. The Z-Image, Flux1, SDXL refiner and ControlNet branches inside txt2img move with the body as they are; moving them out is decision 14 and not part of this.
- Tests patch executor module names that these bodies use, above all save_image_from_base64 (58 patches), load_image_to_base64, ConfigManager, atomic_write_json, render_embedding_invocation, app_config, Image and _validate_webui_payload. The moved code must see a patched value without editing tests: look these names up through the executor module at call time, as slice 5 did.
- Each new module must stay at or under 800 lines (AUDIT-03). txt2img is the tight one. If any would pass 800, stop and report; do not split the function.
- Lower the executor's ceilings, and record the new files' complexity and broad-except entries, through each check's own update command. The moved functions' entries must equal their old ones.
- Docs: no change.
Tests: the four new characterization tests; every test under tests/pipeline that names one of the four stages; the tests for the WebUI family backend and the SVD native backend; test_stage_admission_sequence_characterization_ch5.py, unchanged.
Merge: wait for the owner's review.
```

### AUDIT-29C. Move ADetailer into its own module and break up run_adetailer (recommendation 29, part 3)

```
Work package AUDIT-29C: ADetailer in its own module, with run_adetailer broken into phases. Class: Architectural, behaviour-preserving. Model recommendation: Claude Code Opus 5.5, high effort, with an independent verify-change pass before the PR is marked ready. Expected usage: about 8 to 12M cache read.
Needs: AUDIT-29B merged, and no open PR that changes src/pipeline/executor.py or ADetailer.
Outcome: run_adetailer (782 lines, complexity 123 in the audit) and run_adetailer_stage live in src/pipeline/stages/adetailer.py. run_adetailer is a short function that calls a few named phase functions, and no function in the module passes about 200 lines. Pipeline keeps one-line forwards with the same signatures.
Open first: src/pipeline/stages/ as AUDIT-29B left it (follow its pattern), run_adetailer (near line 2297 of executor.py) and run_adetailer_stage (near 4790), read by line range. tests/pipeline/test_adetailer_progress_semantics.py and the other tests that name run_adetailer (10 files).
Design:
- Characterization first, as in AUDIT-29B: for each branch of run_adetailer the tests can reach (face and hand passes, Z-Image's locked shift, the built-in face mask minimum, skip and failure paths), record the payloads sent to the fake client and the artifacts written. Commit and pass them on the old code.
- Then move both functions to the new module, looking up patched executor names at call time as AUDIT-29B did.
- Then, in a separate commit, split run_adetailer along its natural phases (for example: prepare inputs, per-detector pass, merge and write). Pass state between phases as arguments and return values, not new attributes on the Pipeline. Keep the order of every call to the client, the status sink and the artifact writer exactly as before; the characterization tests prove it.
- Recent ADetailer fixes are behaviour to keep, not to tidy: 3f79d466 (Z-Image passes at the locked shift) and 54d0072c (face minimum mask ratio 0.0).
- The module must stay at or under 800 lines. If it cannot without changing behaviour, stop after the move and report.
- Lower the executor's ceilings and record the new module's entries through each check's own update command. Complexity entries for the new module will be lower than the old one; record them, do not copy the old number.
- Docs: no change.
Tests: the new characterization tests, the ten files that name run_adetailer, test_adetailer_progress_semantics.py, test_stage_artifact_characterization_ch2.py and test_stage_admission_sequence_characterization_ch5.py, all unchanged.
Merge: wait for the owner's review.
```

## Left out on purpose

- Test interfaces for tabs other than the video tab. The video tab tests hold about a quarter of the private reaches in tests/gui_v2 (356 of about 1,426) and are the ones recommendation 27 needs. Other tabs can follow the same pattern later as their own packages.
- CODE-HEALTH slice 7 (AppController's sidebar and stage-card state). Rob approved it for later, it is not part of recommendation 29, and its plan says it may not be worth its risk.
- Moving the image family branches out of run_txt2img_stage (CODE-HEALTH decision 14 and P4-5). 29B moves them with the body and changes nothing in them.

## Not pinned down

- Whether a 29 package can keep every moved module under 800 lines. txt2img and ADetailer are close, and the packages stop rather than raise a ceiling.
- The exact count of private reaches, since tests that name the tab something other than tab were not counted. 28C widens the count.
- Expected usage figures are estimates from the first 14 packages' measured runs, not measurements.
