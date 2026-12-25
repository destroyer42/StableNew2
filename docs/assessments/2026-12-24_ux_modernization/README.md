# StableNew UX modernization assessment — 24 December 2026

A decision package for Rob. It proposes; it changes no code, data or deployed software.
**Approved on 24 December:** the direction (D1) and the first steps (D9): tranche 0, UXM-01 to 05, the UXM-10 design
and the UXM-17 mockups. They were handed to the orchestrator through the roadmap inbox. Nothing else is approved.
Revised on 24 December after a second review and Rob's question on ratings. Part 7 section 4.1 says what changed.

## Read in this order

| Part | File | For |
|---|---|---|
| 1 | [01_executive_decision_brief.md](01_executive_decision_brief.md) | The answer, the reasons, what is asked of you. Three pages |
| 7 | [07_decision_and_risk_register.md](07_decision_and_risk_register.md) | The thirteen decisions, the risks, both reviews, stop conditions |
| 3 | [03_target_ux_and_product_architecture.md](03_target_ux_and_product_architecture.md) | The design: four courses compared, recipe lifecycle and evidence levels, ratings as evidence, screens |
| 4 | [04_roadmap_and_work_packages.md](04_roadmap_and_work_packages.md) | Roadmap reconciliation and 28 cards in tranches 0 to 4 |
| 2 | [02_current_state_evidence_and_findings.md](02_current_state_evidence_and_findings.md) | The evidence behind every claim; the tester's 20 findings classified |
| 6 | [06_research_and_test_brief.md](06_research_and_test_brief.md) | Stands alone. Send it to the tester as it is |
| 5 | [05_documentation_reconciliation_plan.md](05_documentation_reconciliation_plan.md) | Stale documents and how they get corrected |

## What it rests on

| Item | Value |
|---|---|
| Repository | `destroyer42/StableNew2`, branch `main` |
| Commit assessed | `a3d868eb1` (#1423), which is the running app, 1.1.643 |
| The tester's audit | Made at `ca16ec57d` (#1398), 17 commits earlier |
| Phone | Recorded deploy `1127ce623` (22 December). The live build was not read |
| Label | **PARTIAL** under `docs/assessments/README.md`: not every control surface was checked |
| Method | Code, documents, the job table and, for counts, the rating log were read. No test, app, engine or phone was run |
| Review | Drafted by one model (Claude Fable 5.2) with self-critique. Then a second, outside review, whose points were checked against the code before use (part 7 section 4.1). Neither ran anything |

## Ids used

| Prefix | Meaning | Defined in |
|---|---|---|
| UX-01 to UX-20 | The tester's findings | His audit; classified in part 2 section 3 |
| S-01 to S-18 | Structural findings beyond the audit | Part 2 section 4 |
| J1 to J10 | The ten journeys | Part 2 section 6; part 3 section 7.4 |
| UXM-01 to UXM-32 | Proposed cards (28; the numbers have gaps) | Part 4 section 4 |
| RT-01 to RT-15 | The tester's tests | Part 6 |
| D1 to D13 | Decisions for Rob | Part 7 section 1 |
| R1 to R22 | Risks | Part 7 section 2 |

## The `evidence` folder

Raw reports from the read-only investigations, kept so a claim can be traced. They quote local paths and counts and
are not needed to read the parts. Where a part and a raw report differ, the part is the corrected version.
The folder is kept with the package on the PC and is not in the repository copy (part 5 section 6).

| File | Covers |
|---|---|
| `S1_video_findings.md`, `S2_image_and_settings_findings.md` | The tester's findings against the code |
| `S3_settings_precedence.md` | Where a setting comes from |
| `S4_experiment_to_production_inventory.md` | Recipes, Learning, lineage, what already exists |
| `S5_phone_and_parity.md`, `S6_desktop_shell.md` | The phone and the PC shell |
| `S7_roadmap_extraction.md`, `S8_engines_workers_farm.md` | The roadmap; engines, workers and the farm |
| `L1_deployed_versions.md`, `L2_usage_baselines.md` | Running versions; 30 days of job counts |
| `L3_cancelled_jobs.md` | Why picture jobs were cancelled (UXM-26 step 1, read after the approval) |
| `control_register_stats.txt` | Counts from the tester's control register |

## What was left alone

No repository file, branch, worktree, saved setting, job, recipe or deployed service was changed. Two lines were
added to the roadmap inbox pointing here, so the proposal is not lost.
