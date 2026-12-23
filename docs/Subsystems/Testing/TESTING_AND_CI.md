# Testing and CI

Status: living document, edit in place
Owner area: how a change is validated (`.github/workflows/`, `tools/ci/`, `tests/`, `pyproject.toml`, `requirements-dev.txt`, the root `conftest`)

How to keep this true:
- Change this file in the same PR that changes a workflow, gate script, ratchet, baseline policy, marker, root-conftest guard or the quarantine rule. Edit the existing row or sentence.
- No per-PR sections, dates, test counts or baseline totals (`python tools/ci/ci_truth.py --ratchets` prints totals). History is `git log` and section 18.
- Labels: **[V]** read in code when written; **[A]** from `docs/audits/2026-10-16_repo_audit_and_roadmap.md` or `STATUS.md`, not re-checked (GitHub-side settings such as branch protection cannot be read from the repository).

## 1. Scope

Validation: what hosted CI runs and requires, how to run it locally, the test tree, hermeticity, ratchets, the flake policy. Product behavior is not defined here; the canonical path (`Intent -> Compiler -> NJR -> JobService -> Queue/Repository -> PipelineRunner.run_njr -> Handler -> Artifacts/History`) is what tests drive. Operating rules live only in `AGENTS.md` sections 5 and 6; validation levels in `docs/StableNew_Coding_and_Testing_v2.6.md` ("Validation levels").

Hosted CI proves deterministic behavior on Linux plus an OS-dependent slice on Windows. It never proves GPU, Forge, A1111, Comfy or SVD behavior; that stays opt-in, local and owner-authorized (`STATUS.md` Holds).

## 2. What CI enforces today

One workflow, `.github/workflows/ci.yml` [V]. Triggers: `pull_request` (every base; body edits and ready-marking never rerun it), `push` to `main`, `workflow_dispatch`, daily cron 07:00 UTC. Only newer PR heads cancel running runs. `main` pushes run one at a time; the newest waiting replaces older ones; events group apart. Token reads `contents`, `checks` (`required` adds `actions`); actions SHA-pinned. Python 3.14.

| Job | Runner / limit | Runs when | Role |
|---|---|---|---|
| `required` | ubuntu, 20 min | always | Plans the change, then the cheap docs path or the full gate (section 4). Protection identity. |
| `full-suite-shard` (0 to 4), or `pr-tests` for a selection | ubuntu + Xvfb, 40 min | executable change | Its share of the test files (sections 3, 5). `fail-fast: false`. |
| `full-suite` | ubuntu, 10 min | executable change, `always()` once `required` succeeded | Verdict on the test jobs and side lanes. Protection identity. |
| `windows-shard` (0 to 2) | windows-latest, 20 min | main, nightly, manual; PRs per section 6 | A third of it. |
| `windows` | ubuntu, 5 min | as `full-suite` | Verdict on the shards. Protection identity. |

Required checks on `main`: `required`, `full-suite`, `windows`; PR required, force-push and deletion blocked, owner may bypass [A]. A docs-only run skips the shard, `full-suite` and `windows` jobs; skipped counts as passed [A].

Not gates [V]: `pr_evidence_advisory.yml` runs `tools/ci/check_pr_evidence.py` on the PR body's completion-evidence record (`AGENTS.md` section 8, `.github/pull_request_template.md`) as an unprivileged `pull_request` job with no secrets; findings are warnings and exit 0 (malformed event: 2); it checks fields are filled and consistent, never that evidence exists. `shutdown_leak_manual.yml` is `workflow_dispatch` on `self-hosted` (no runner registered [A]).

`continue-on-error` appears nowhere in `ci.yml` (asserted by `tests/system/test_ci_truth_sync_v2.py`). PR and main runs use the same commands and ceilings [V].

## 3. The validation plan: docs-only cheap path and evidence reuse

`tools/ci/validation_plan.py` (standard library only) is the one routing policy (`python tools/ci/validation_plan.py --files a.md b.py` prints the plan).

- `is_documentation(path)`: `.md .rst .txt .png .jpg .jpeg .gif .svg .pdf`, `LICENSE`, `CODEOWNERS`; never under `src/ tests/ config/ presets/ packs/ data/ tools/ci/ .github/workflows/ .github/actions/`; `.txt` only under `docs/`.
- A PR whose changed files (`base...head`, deletions included) are all documentation is `docs_only`: `required` runs only `git diff --check`, `check_repository_completeness.py`, `check_controller_surface.py`, `ci_truth.py` under system `python3` (section 8). Anything else is executable. Partial harness manifests fail hosted verification.
- Test selection (CI-PR-AFFECTED, pull requests only; `tools/ci/pr_selection.py`): the always-run list `tools/ci/always_run.json` plus the affected tests (`affected_tests.py`). Everything runs for an unknown path, a data file no test names, conftests, dependencies, `.github/`, `tools/ci/` (except `*_baseline.json`), a selector error, or over four shards. Exceptions with named tests: `affected_tests.COVERED_BY`; deleted modules run importers.
- The list guards queue, saved data, ratings, phone access, contracts; a missing file fails a test.
- Lane routing (CI-SPEED-2/3, pull requests only): `phone_e2e`, `ffmpeg_lane`, `windows_lane` run only when `true`. Gateway static files and the phone journeys' lock run only `phone_e2e`; gateway code runs all; `src/` and `tools/` run FFmpeg. A `tests/` module joins the lanes that import it (`lane_imports.py`). Windows: section 6. Other lanes also run for what it cannot resolve, `tests/` data, `.github/`, `tools/ci/`, dependency or lock files, `pyproject.toml`, any `conftest.py`, unknown paths.
- `full-suite` and `windows` still report: a required lane must be `success`, a skipped one `skipped`, else they fail. A PR run that left out tests or a lane is `partial`: no tested-tree record, and evidence needs all five `full-suite-shard` jobs, so main runs its tests.
- Main pushes classify against the newest commit with full-test evidence (`main_evidence.py`); a red or unfinished full run, missing evidence or a lookup error forces a full run; schedule/manual runs always run the census.
- Reuse: `tree_evidence.py` (the identical tree passed all three checks on a same-repository PR within 7 days) and `previous_evidence.py` (a docs-only `synchronize` over green evidence runs only the cheap checks plus `git diff --check <before> <head>`; unknown, failed or in-flight evidence refuses reuse). Contract: `DOCS_ONLY_EVIDENCE_REUSE.md`.

## 4. The `required` gate, step by step

`python tools/ci/run_pr_gate.py` runs `GATE_STEPS` fail-fast; CI runs the same scripts separately, except the last two (below). It first preflights `mypy`, `pytest`, `ruff`: a missing tool exits 2 with `TOOLING BLOCKER`; a failing step prints `SOURCE/TEST FAILURE at <step>` [V].

| # | Step | Script / command | Enforces |
|---|---|---|---|
| 1 | Completeness | `tools/ci/check_repository_completeness.py` | Every `src/**/*.py` is tracked, parses, and every static `src.*` import exists. |
| 2 | Controller surface | `tools/ci/check_controller_surface.py` | Line limits for every `src` file (section 7). |
| 3 | Ruff | `ruff check .` | Raw zero, `pyproject.toml` rules. No baseline. |
| 4 | mypy smoke | `tools/ci/run_mypy_smoke.py` | Typed seams in `MYPY_SMOKE_TARGETS`, strict. |
| 5 | mypy ratchet | `tools/ci/run_mypy_ratchet.py` | Per-file errors over `src` vs `mypy_baseline.json`. |
| 6 | Ruff ratchets | `tools/ci/run_ruff_ratchets.py` | Formatting, blind/silent excepts, complexity. |
| 7 | Architecture ratchets | `tools/ci/run_architecture_ratchets.py` | AST counts per `src` file (section 7). |
| 8 | Controller Tk boundary | `tools/ci/check_controller_tk_boundary.py` | Zero tolerance (section 7a). |
| 9 | Isolated collection | `tools/ci/run_collection_gate.py` | `pytest --collect-only` of `tests/` in a temp cwd; fails on a collection error or repository change. |
| 10 | Required smoke | `tools/ci/run_required_smoke.py` | Pytest `-x -q` over `REQUIRED_SMOKE_TARGETS` and `CONTRACT_GATE_TARGETS`. |

CI then fails if `git diff --exit-code` or `git status --porcelain --untracked-files=all` is non-empty. That check cannot see ignored files, so steps 9, 10 and the Windows lane also fingerprint `GUARDED_RUNTIME_PATHS` (section 9).

A PR that modifies or deletes a test file then runs `tools/ci/coverage_guard.py`: it fails when a public function of the controller-surface modules (`coverage_guard.py manifest`) ran in the old tests and in no remaining test importing it, unless a commit says `Coverage-Drop: <module or module::name> -- <reason>`. A search past ten minutes only warns.

`REQUIRED_SMOKE_TARGETS` is repository truth, architecture guards and the production run path (`tests/system/`, the SQLite repository, the core run path, `tests/golden`, host isolation). `CONTRACT_GATE_TARGETS` is the small cross-boundary suite by invariant (construction identity, backend contract and foreign-backend fail-closed, replay gets a new identity, only owned runtimes mutated, ambiguous generation POSTs never replayed, CI policy tests). Entries are explicit node IDs, added by editing the tuple. Keep it small; feature behavior belongs to the census.

Pytest configuration is `pyproject.toml` only (no `pytest.ini`): `addopts` `-ra --strict-markers --strict-config --import-mode=importlib`, `--ignore` for `tests/legacy`, `tests/quarantine`, `tests/scripts`; `testpaths = ["tests"]`.

**Rules and skips before the push.** The last two local steps: `rule_tests.py` runs the private-reach ceiling and the `SOURCE_WIDE` list check, plus the phone-page rule tests when the change touches the page, its tests or `comfy_nodes/`. `changed_skips.py --local` compares the skips of changed test files with their versions at the fork point and fails when a group rose by more than its ceiling in `skip_baseline.json` did (FFmpeg and Windows-only groups only warn on this PC). A pull request that runs selected tests runs the same comparison, failing for every group, in `pr-tests (0)`.

## 5. The census and its sharding

The census is every active test file: `tools/ci/census_shards.py` `active_test_files` mirrors pytest selection (`testpaths`, `test_*.py`, `norecursedirs`, `DEFAULT_COLLECTION_EXCLUDES`).

- Partition: whole files, longest-processing-time-first by integer-millisecond weight (`tools/ci/census_weights.py`): recorded duration in the committed `tools/ci/census_timings.json` plus 60 ms per file, or the median for an unknown file. Identical on Linux and Windows. A missing manifest degrades to uniform weights; a corrupt one fails closed. Refresh with `census_shards.py refresh-timings` from a complete green census; `check-timings` reports unmeasured and stale records; `simulate` predicts shard walls.
- `run-shard` runs pytest via an `@argsfile` with `-q -rfE --tb=short --timeout=300`, no `--maxfail`, writing `census-shard-<i>.{xml,manifest.json,result.json}`; CI wraps it in `GabrielBB/xvfb-action` (its first `run:` line must be the executable, not a comment).
- `verify` (job `full-suite`) fails closed on a missing shard artifact, a manifest `plan_digest` differing from the current plan, an unassigned or doubly assigned file, a JUnit record outside its shard, a non-zero shard exit, or a missing plan, and prints a merged summary. A selection passes only on a PR and with the whole always-run list.
- `tool_nightly` (tool and CI tests): runs nightly, manually, and on a PR that reaches it (`nightly_policy.py`), not on main; left out is never passed.
- The plan sets the shard count: 5 for a full run, 2 to 4 for a selection. The 300 s test timeout can be lost in a Tk callback; the 40-minute job limit is the backstop.

Locally: `python tools/ci/run_sharded_census.py [--workers 2]` (a detached `git worktree` per worker, with uncommitted changes, as shared-tree workers trip each other's writes; `--shared-tree` skips that). `python tools/ci/census_shards.py plan --shards 5 --index 0` inspects one shard.

## 6. The Windows lane

`run_windows_lane.py` runs `WINDOWS_LANE_TARGETS`, a positive list, in three `windows-shard` jobs by census timings (checked by `test_ci_windows_lane.py`).

Main pushes, nightly and manual runs run them. A PR does only for the lane's own files (`WINDOWS_OWN_*`, `WINDOWS_GUARD` in `validation_plan.py`): targets and what they import from `tests/`, process, path, SQLite and Tk start-up code, and the CI and dependency files that define the lane. `windows` still reports: shards the plan left out pass it; a failed or cancelled needed one fails it. A Windows-only break elsewhere shows on main after merge.

## 7. Ratchets and how baselines change

A ratchet lets recorded debt shrink and never grow. A regression (a file absent from the baseline must be zero) and an unrecorded improvement both fail (run `--update`), so a PR that fixes debt locks it in.

| Ratchet | Baseline (`tools/ci/`) | Measured | Update |
|---|---|---|---|
| mypy | `mypy_baseline.json` | strict errors per `src` file | `run_mypy_ratchet.py --update` |
| format | `ruff_ratchet_baseline.json` (`format.files`) | files `ruff format --check .` would change; others must be formatted | `format_changed.py`, not `ruff format .`; `run_ruff_ratchets.py --update` after formatting one |
| blind/silent excepts | same (`rules.counts`) | per `src` file `BLE001`, `S110`, `S112` | `run_ruff_ratchets.py --update` |
| complexity | same | functions over `C901` 25 per `src` file; `noqa` does not exempt: split | same |
| architecture | `architecture_baseline.json` | `daemon=True`; `threading.Thread(` outside `src/utils/thread_registry.py`; `src/utils` importing a higher layer; `src/controller` importing `src.gui`; `src/ai_assist` importing outside `ai_assist`, `utils`, `prompting`; non-atomic writes outside `src/utils/atomic_io.py` and `NON_ATOMIC_WRITE_ALLOWLIST`; `except Exception`, bare `except:` | `run_architecture_ratchets.py --update` |
| file size | `controller_surface_baseline.json` | physical lines: a ceiling per listed controller and per `src` file that had 1,500+; any other `src` file 800 (other controllers `new_controller_limit`) | `check_controller_surface.py --update` (only lowers or drops) |

Policy [V: script messages, `AGENTS.md` section 4]: `--update` is for deliberate improvements; when a count regresses, fix the code, never raise the baseline. Raising a controller ceiling needs architecture approval; a split that only moves lines into a new file is not decomposition (audit C5) [A]. Counts are reproducible only with the versions pinned in `requirements-dev.txt`; run ratchets from the repository root with the project interpreter (`python -m ruff` for the ruff ratchets).

### 7a. Controller-to-Tk import boundary

`python tools/ci/check_controller_tk_boundary.py` walks the static import graph of `src` and fails when a `src/controller` module can reach `tkinter` at import time. It ignores imports inside functions and classes and under `TYPE_CHECKING`; package `__init__` modules and `try`/`if` branches count conservatively. Separate from the `controller_gui_imports` ratchet. `--inventory-tk` lists every `src` module importing `tkinter` directly. `tests/tools/test_presentation_policy_boundary_720.py` and `tests/gui_v2/test_shared_presentation_policy_720.py` keep the shared presentation-policy modules free of such a path.

## 8. The `ci_truth` guard and documentation checks

`python tools/ci/ci_truth.py` (standard library only) exits 1 and prints each problem. It runs on the docs-only path and, via `tests/system/test_ci_truth_sync_v2.py` and `test_status_contract.py`, in the smoke or census. It enforces [V]:

- `docs/StableNew_Coding_and_Testing_v2.6.md` defines Level 1/2/3, names Python 3.14, points to `python tools/ci/run_pr_gate.py`; `AGENTS.md` points to the gate.
- `STATUS.md`: at most 150 lines, none of the banned markers (`STATUS_BANNED_MARKERS`), every backticked token starting with `docs/ src/ tools/ tests/ scripts/ config/ constraints/` must exist (globs allowed); any ratchet figure it states must equal the baseline totals; no line over `STATUS_MAX_LINE_BYTES`. `docs/CODEX_MAP.md`: at most 60 lines, same path rule.
- Rule-bridge files are line-capped (`CLAUDE.md` 40, `.github/copilot-instructions.md` 12, `docs/AGENT_OPERATING_MODEL.md` 160, `docs/AI_MODEL_SELECTION.md` 90), name `AGENTS.md` and may not restate its rules.
- `.github/pull_request_template.md` matches the `check_pr_evidence.py` schema; `AGENTS.md` keeps the **Completion evidence** rule.
- Workflow contract: the advisory workflow's code lines equal `ADVISORY_CANONICAL` exactly (unprivileged `pull_request`, read-only token, SHA-pinned actions, one job of at most 10 minutes, no secret or write scope), so changing it changes `ci_truth.py` in the same diff. `ci.yml` lists no `edited`, `ready_for_review`, `types:` or `pull_request_target`.

Trap: the dead-reference scan treats every whitespace-free backticked token with a repo prefix as a path, so a pytest node ID in `STATUS.md` or `docs/CODEX_MAP.md` fails it. It does not scan living subsystem documents (see section 17). `tests/tools/test_code_map.py` fails when `docs/CODE_MAP.md` differs from `python tools/generate_code_map.py`; regenerate after adding, moving or re-documenting a module.

## 9. Environment and pins

- CPython 3.14 standard-GIL only (`requires-python >=3.14,<3.15`); use the project interpreter explicitly. `pip install -r requirements.txt -r requirements-dev.txt`.
- `requirements-dev.txt` is the one authority for gate tools (exact pins). `requirements.txt` and the Windows constraints hold no test tools; Forge and Comfy have their own constraints. `tests/system/test_dev_environment_pins.py` keeps `requirements-dev.txt`, the `pyproject.toml` dev extra, `.pre-commit-config.yaml`, the constraints and the workflows in step, forbids unpinned `pip install` in workflows and checks every imported third-party module is declared. A pin upgrade is its own reviewed change.
- Optional extras (`requirements-svd.txt`, `requirements-postprocess.txt`) are not installed in CI; tests needing them use `tests/helpers/optional_deps.py` and skip with a reason.
- `run_collection_gate.py` runs pytest with `-c pyproject.toml --rootdir <repo> -p no:cacheprovider`, `--basetemp` and cwd outside the repo, `PYTHONHASHSEED=0`, `STABLENEW_NO_WEBUI=1`, `STABLENEW_TEST_MODE=1`, `MPLBACKEND=Agg`. It hashes every Git-visible file plus `GUARDED_RUNTIME_PATHS` (`output`, `runs`, `temp`, `tmp`, `manifests`, `logs`, `test_output`, `data/webui_cache.json`, `tmp_prompt_pack_probe*`, root `*.log`) before and after and fails naming changed paths.

## 10. Running validation locally

| Goal | Command |
|---|---|
| Focused (Level 1) | Early Ruff, applicable mypy ratchet and targeted pytest per the [Level 1 workflow](../../StableNew_Coding_and_Testing_v2.6.md#validation-levels) |
| Final local gate (Level 2) | `python tools/ci/run_pr_gate.py` once, near the end; reuse exact-source green evidence; no rerun after docs-only edits |
| Before pushing executable changes | `python tools/ci/run_pr_gate.py --parity` |
| Full census / Windows lane | `python tools/ci/run_sharded_census.py` / `python tools/ci/run_windows_lane.py` |
| Docs-only checks | `git diff --check`, then `check_repository_completeness.py`, `check_controller_surface.py`, `ci_truth.py` in `tools/ci/` |
| Hosted verdict (Level 3) | the PR's `required`, `full-suite`, `windows` checks |

The default gate does not run the census, the Windows lane or `ci_truth.py` directly, so green does not predict a green `full-suite`. `--full [--workers N]` appends `run_sharded_census.py` (default 2 workers, one isolated checkout each, about 13 minutes); the Windows lane stays hosted-only.

**CI parity (`--parity`).** [V] The gate runs with `STABLENEW_TESTS_CI_PARITY=1` (hides FFmpeg, FFprobe, RIFE, `nvidia-smi`, as on the hosted runner), then `tools/ci/affected_tests.py` (`--base`, default `origin/main`; `--list` prints the selection) runs: changed test files; tests under a changed folder `conftest.py`; tests importing a changed module (directly, via a `tests` helper or a split-out facade); tests naming a changed file; and source-wide tests (10a). `HOSTED_RUNNER_SKIPS` (Windows-only golden-path journeys) is left out. A change to `WHOLE_SUITE_FILES` (`pyproject.toml`, the requirements files, `tests/conftest.py`) prints a NOTE to run `--full --parity`. An early warning: it can miss a distant dependent and cannot reproduce Linux paths or fonts.

### 10a. How the gate picks source-wide tests

A source-wide test reads every file of a folder (for example walks `src/`), so a change there can break it with no import to follow. `affected_tests.py` lists them in `SOURCE_WIDE` (test file to the path prefixes it reads; `GIT_PATH_SCANS` for git-pathspec scans; `harness_policy.SOURCE_SCANS` adds folder tops). `source_wide_triggers` keeps a test only if it is an active census file and a changed path starts with one of its prefixes; those tests join the `--parity` selection. Read the dict, not this file. A test that walks `src` and is in neither list fails `tests/tools/test_ci_affected_tests.py`.

### 10b. The slow-test warning (CI-GATE-WARN)

`split_by_cost` sorts the triggered source-wide tests by recorded hosted time in `census_timings.json`: over `SLOW_SCAN_SECONDS` (10) is slow and is not run; at or under 10 s, or unrecorded, runs. When a change reaches slow tests, `affected_tests.py` prints a `WARNING: source-wide tests ... were NOT run` and the `python -m pytest <the slow files>` command. It does not fail the gate, and the hosted census still runs them; run the printed command before pushing, or risk a red `full-suite`.

### 10c. Quiet local runs and hidden test windows (Windows)

[V] Every command-line pytest session, `run_pr_gate.py` step and census worker runs through `tools/ci/quiet_run.py`: on a private desktop `StableNewTests` (Tk windows never reach the operator's screen or focus), in a below-normal-priority, kill-on-close job object. `tests/conftest.py` relaunches the session from `pytest_configure` (3 s; nested runs inherit `STABLENEW_QUIET_RUN=1`); if the desktop cannot be created it warns once and runs visibly. `STABLENEW_TESTS_CORES=efficiency` limits it to a hybrid CPU's efficiency cores. Hosted CI and non-Windows are unchanged. Opt out with `STABLENEW_TESTS_VISIBLE=1`; the physical lane (`STABLENEW_DESKTOP_LANE=1`) uses the real desktop.

`tests/helpers/hidden_test_windows.py` gives every `tk.Tk` and `tk.Toplevel` `-alpha 0` (mapped, never visible). Map the root with `show_test_root(root, width, height)` then `root.update_idletasks()`. Guard: `tests/safety/test_hidden_test_windows.py`.

## 11. Test layout (`tests/`)

| Directory | Contents / role |
|---|---|
| `tests/system/` | Repository-truth and policy tests: completeness, architecture, the NJR assembly guard (`test_njr_construction_guard.py`: no `NormalizedJobRecord(` construction or re-identification outside `njr_compiler.py` and an exact-count allow-list), CI truth, pins, quarantine policy, status/rules contracts, construction identity. Mostly in the smoke. |
| `tests/tools/` | Tests of `tools/`: all `tools/ci` policy and the offline qualification/acceptance harnesses (fakes only). |
| `tests/safety/` | Import-isolation and process-safety guards (no Tk in controllers/adapters/utils, backend isolation, runtime-state hygiene). |
| `tests/integration/` | Canonical-path tests with fake inference: `run_njr_via_queue` in `tests/helpers/njr_queue_harness.py` (NJR -> `JobService` -> SQLite -> `run_njr`, HTTP mocked). |
| `tests/gui_v2/`, `controller/`, `app/` | View/controller wiring, thread boundaries, bootstrap. Tk needed; CI uses Xvfb. |
| `tests/golden/` | Golden NJR snapshots (`njr/*.json`), one per builder and production-active compile route; the diff is the review artifact. Regenerate with `STABLENEW_UPDATE_GOLDEN=1 pytest tests/golden`, on unchanged source only. `refusals_*.json` freeze each route family's refusal; `test_njr_golden_ownership.py` fails on an orphaned or missing snapshot. |
| `tests/compat/`, `data/`, `fixtures/`, `regression/`; `helpers/`, `mocks/` | Data and snapshot regression tests; shared test code (section 12), not collected. Other `tests/<subsystem>/` folders hold subsystem tests. |
| `tests/quarantine/` | Excluded from pytest, the collection gate and the census. |

Operator-only code is not under `tests/`: `tools/qualification/`, `tools/acceptance/`, `tools/operator_journey/` (`--real-backend` is an explicit flag) are never part of the production path or CI.

### 11a. Golden-path desktop journeys (`tools/operator_journey`)

`python -m tools.operator_journey --suite golden-paths --journey image|video|learning|all|advanced [--mode simulated|readiness|physical] [--desktop-driver tk|windows] [--plan FILE] [--evidence-dir DIR]` runs the journeys IMG-01, VID-01 and LRN-01 (plus six advanced ones; most simulated-only, VID-02 HOLD without Blender).

- `simulated` (default): real GUI, compiler, NJR, JobService, SQLite queue, `run_njr`, handler, History; loopback fakes only at the API boundary. No GPU, model or runtime.
- `readiness`: read-only preflight of a frozen plan; PASS, HOLD or NO-GO per gate.
- `physical`: only from a frozen plan with current owner authorization, after a typed confirmation `RUN <first 12 digest characters>`. **Never from CI, startup or pytest**; an agent never authorizes or launches one.

Verdicts `PASS`, `FAIL`, `HOLD` (prerequisite missing), `NO-GO` (unsafe); exit codes 0 to 3, 4 for a refused combination. Visual quality stays `PENDING_OPERATOR_REVIEW`. The `tk` driver (default, the only headless one) fires widget callbacks; `windows` sends real `SendInput` events; neither calls a controller submission method.

Plans freeze targets and limits under a SHA-256 digest (`--build-plan OUT --plan-spec SPEC`); authorization is a separate block naming digest, journeys and a future `expires_at`. `PlanGate` observes `JobService.submit_njrs` and declines any NJR differing from the frozen target (NO-GO). Device loss, OOM, timeout or any retry stops a run NO-GO; a generation POST is never retried; afterwards a teardown check (`teardown_deadline_seconds`, default 60; `tools/qualification/owned_tree.py`) must find every owned process and port gone, else HOLD. Evidence goes outside Git to `reports/operator_journeys/<stamp>_golden-paths_<mode>/`; never commit screenshots, media, credentials or large logs. The workspace redirects operator stores to a temp directory; `UserDataGuard` and `AccessSpy` fail a journey that touches operator-owned state.

Tests: `tests/tools/test_golden_path_*.py` (deterministic contracts, components, advanced, offline VID-02, IMG-03 physical). `test_golden_path_journeys.py` runs the simulated journeys in subprocesses (`journey` marker; Tk display required; Windows only, Linux skips it; pins each verdict). Its Windows desktop lane is opt-in (`STABLENEW_DESKTOP_LANE=1`, about 5 minutes, never CI) and mandatory for local acceptance of harness changes. No physical-GPU test exists under pytest.

### 11c. Cross-workflow qualification campaign

`tools/qualification/system840/` (runbook `docs/runbooks/qual_system_840.md`) is operator-only control: a capability ledger, frozen plans, authorization and typed-launch gates, evidence and comparator. Tests (`tests/tools/test_qual840_*.py`) are deterministic and CPU-only; the package refuses physical dispatch under CI and pytest. After a reviewed edit to `ledger.v1.json` run `python -m tools.qualification.system840 ledger --check --live`.

### 11d. GPU and engine test runs: record usage, stop only on failure

Owner rule (2026-11-28): "If it works, it works." A GPU, engine or model run (qualification, physical lanes, eval runs, ad hoc scripts) finds out whether the workload completes on this PC, even at maximum usage.

- **Record, don't stop.** Peak VRAM, host-RAM low, peak commit and time near maximum go in the evidence. A VRAM line, RAM floor or commit ceiling is never an abort.
- **Stop or fail only on a real failure:** OOM or another raised error, process crash, device loss (`nvlddmkm`, the GPU-loss quarantine), or a hang past the wall-clock timeout. Unreadable telemetry is an evidence gap.
- **No paper exclusions.** An engine or size that "should not fit" is "not yet tried". A freeze is a finding to report.
- Production matches: every VRAM and RAM check warns with the figure and threshold and runs the job; a real OOM names the warning (`src/utils/memory_warnings.py`). A physical run follows `AGENTS.md` section 5.

## 12. Hermetic seams: fakes, helpers and autouse guards

Root `tests/conftest.py` [V] applies to every test:

- GC is disabled for the session and `gc.collect` is a no-op off the main thread, preventing a Tcl "async handler deleted by the wrong thread" abort.
- `_isolate_process_global_runtime_state` drops the shared GUI work pool, clears `ThreadRegistry` and the `SystemWatchdogV2` slot, restores excepthooks. `_pin_host_runtime_autostart_off` sets `STABLENEW_WEBUI_AUTOSTART=0`, `STABLENEW_COMFY_AUTOSTART=0`, `STABLENEW_GPU_HOST_PROBE=0`. `_configure_job_watchdog_explicitly` sets `STABLENEW_WATCHDOG_ENABLED=0`; enforcement tests pass an enabled `WatchdogConfig` with fake providers.
- `_never_create_real_process_containers_for_webui_managers` replaces `build_process_container` with a recording container so a manager test never owns a real job object whose `stop_webui()` could kill a live Forge; containment tests override it with test-owned children.
- `_isolate_global_prompt_user_state`, `_isolate_photo_optimize_workspace` and `_mock_webui_discovery` (`STABLENEW_NO_WEBUI=1`, `STABLENEW_TEST_MODE=1`, WebUI cache in `tmp_path`, `SDWebUIClient.check_api_ready` returns `False` except for `tests/test_api_client.py`).
- Checkout write guard (`tests/helpers/checkout_write_guard.py`): an audit hook fails the test that changes the checkout's `output/`, `outdir/`, `test_output/` or `MagicMock/` (writes, `mkdir`, rename, truncate, delete, `sqlite3.connect` except `mode=ro`/`mode=memory`). It never raises (a refused write once opened a modal dialog that hung every shard). Not seen: `dir_fd` names, native writes, `ATTACH`, links, child processes. A test resolving a relative path uses `isolated_cwd`. Covered by `tests/safety/test_checkout_write_guard.py`.
- Host isolation (`tests/helpers/host_isolation.py`): a connection from the test process to a loopback port an operator runtime uses (A1111 7860, Forge 7871, ComfyUI 8188 and 8000, Ollama 11434, any port in the operator's `settings.json` or `STABLENEW_*_BASE_URL`) is refused as if nothing listened, unless the test bound it itself; child processes are not covered. `STABLENEW_SETTINGS_DIR` is a temp directory per test. `STABLENEW_TESTS_ALLOW_LIVE_RUNTIMES=1` opts out for a deliberate manual run. Covered by `tests/safety/test_host_isolation.py`.
- Fixtures: `isolated_cwd`, `tk_root` (skips without Tk or a display), `tk_pump`, `stubbed_job_service`, `stubbed_job_service_with_queue`, `build_v2_app_with_stubs`; directory conftests in `tests/api`, `controller`, `gui_v2`, `integration` stub the runtime probes and UI state files.

No root guard blocks all network access (only the ports above), forces `tmp_path` for all writes or patches `src.utils.atomic_io` [V]. Selected cancellation tests opt into `forbid_host_runtime_access` (`tests/helpers/runtime_isolation.py`): selected-path assurance, not a universal guard. Remaining test-mode accommodations stay; production `JobWatchdog` has no test-mode branch. Do not infer production equivalence from test flags.

Shared seams (`tests/helpers/`): `FakeWebUITransport` (`fake_webui_transport.py`; replaces `requests.Session.request`; `flavor` `forge` or `a1111`; `.generation_calls`, `.paths(method)`); `run_njr_via_queue` (real `JobService` + SQLite + `run_njr`, only HTTP mocked); `njr_factory.py`; `pipeline_fakes.py`, `fake_pipeline_runner.py`; `isolated_image_backends`; `job_service_di_test_helpers.py` with `src/queue/stub_runner.py`; `make_test_app_controller` (the one way to build an `AppController`, never `AppController.__new__`); `gui_harness_v2.py`, `tk_root_factory.py`, `tests/mocks/webui_mock_*.py`.

## 13. Markers, skips and writing a test

Declared markers (`--strict-markers`): `golden_path`, `gp*`, `gui`, `integration`, `journey`, `slow`, `snapshot_regression`, `tool_nightly`. No `-m` is passed. No marker separates real-backend tests; safety rests on tests not contacting one and on explicit opt-in drivers.

Skips must be explicit predicates (Tk or display unavailable, Windows-only, missing optional capability, opt-in environment variable). A missing current surface fails the test; a permanent skip for removed architecture is retired (`docs/StableNew_Coding_and_Testing_v2.6.md` "Skips and retired tests").

A new test: deterministic; `tmp_path` roots; no real network, WebUI, model, GPU, display or user data; poll terminal state, not `sleep`; drive queue behavior through `JobService` and assert the stored record (`docs/Subsystems/Testing/KNOWN_PITFALLS_QUEUE_TESTING.md`); close threads, clients and servers; fixed IDs.

### Adding a test for a new refusal

A refusal raises before any dispatch; prove both halves:
1. Build the offending intent through the real compiler or `njr_factory` and run it through `run_njr_via_queue` (or the backend `validate_njr_intent` for a pure refusal).
2. Assert the failure (`entry.status is JobStatus.FAILED` and an `error_message` fragment, or `pytest.raises(<specific error>)`), then that nothing was sent: `transport.generation_calls == []` and no option or module write. Pattern: `test_conflicting_klein_work_fails_before_any_runtime_call_or_generation` in `tests/integration/test_pr_img_116_klein_canonical_path.py`.
3. Parametrize over sibling construction paths when the rule lives in the compiler (`tests/system/test_construction_identity_contract.py`).
4. If the invariant is cross-subsystem, add the node ID to `CONTRACT_GATE_TARGETS` in `tools/ci/run_required_smoke.py`.

## 14. Flaky and environment-dependent tests: quarantine policy

The census blocks, so a test that fails then passes without a code change is repaired, not retried; CI has no rerun [V]. If it cannot be fixed in the same PR, move it into `tests/quarantine/` (ignored by pytest) with this exact first line:

`# quarantined: YYYY-MM-DD; owner: <name>; expires: YYYY-MM-DD; reason: <why>`

A quarantine lasts at most 30 days; `tests/system/test_quarantine_policy.py` fails once it expires or the header is malformed: fix, extend deliberately, or delete. A file with no behavioral protection is deleted; the directory holds only a README today. Never weaken an assertion, widen a tolerance or add a skip to turn a flaky test green (`AGENTS.md` section 6). Avoid assuming `%LOCALAPPDATA%`, a Tk geometry, a wall-clock-derived ID, the host's A1111/Comfy being absent, or a relative output path (audit A8/A9) [A].

## 15. Invariants

1. Tests, gates and CI never start, adopt, restart or kill an external A1111/Forge/Comfy process or touch a GPU; physical work belongs to a package's own acceptance run (`STATUS.md` Holds).
2. Tests must not make the repository dirty; CI checks `git status` clean and the fingerprint covers ignored runtime paths in the pytest gates.
3. One routing policy: `tools/ci/validation_plan.py`. No path rules in the workflow; main always runs everything.
4. One pytest configuration authority: `pyproject.toml`.
5. Ratchets never go up silently: fix the code; a lowered baseline is committed with the improvement; a raised controller ceiling needs architecture approval.
6. Positive lists (`REQUIRED_SMOKE_TARGETS`, `CONTRACT_GATE_TARGETS`, `WINDOWS_LANE_TARGETS`) are edited deliberately and every entry must exist.
7. Workflows stay SHA-pinned with a read-only token; no workflow runs fork code with secrets [A: `STATUS.md`].
8. Rules live in `AGENTS.md`; this file adds procedure only.

## 16. Known debt and traps

- Stale comment [V]: `tools/ci/run_required_smoke.py` (line 45) still says feature behavior "belongs to the affected lanes".
- The census does not use the pollution-detecting runner [V]; a census-only leak is caught by the write guard in its four folders, else by the post-job clean check, which ignores ignored files. Some tests still write the checkout's ignored `state/`, `data/learning/`, `reports/`, `logs/` [V].
- A test that opens a modal dialog on Linux hangs until the job timeout: `--timeout` uses the signal method, which cannot interrupt Tk [V].
- The smoke runs pytest with `-x`; the census does not, so a smoke failure hides later ones. Read the `-rfE` short summary and the JUnit summary first.
- GUI tests are brittle and use private attributes and shims (audit D8) [A]; prefer presenter/view-contract tests without Tk. Do not grow the smoke with feature tests (audit A2) [A].
- Windows-only defects (job objects, `os.replace` sharing, long paths) show only in the `windows` job.

## 17. Changing CI or the gates today

- New test: put it next to its subsystem; it joins the census automatically. If it guards data: `always_run.json`. Add it to a positive list only for the reasons in sections 4 and 6, and to `SOURCE_WIDE` if it reads a whole folder (10a).
- New workflow step or job: SHA-pinned actions, explicit `timeout-minutes`, read-only permissions; update `tests/system/test_ci_truth_sync_v2.py` and `docs/StableNew_Coding_and_Testing_v2.6.md`. Changing a required check name changes branch protection (owner decision).
- New ratchet: follow `run_architecture_ratchets.py` (pure `ast`, schema-versioned baseline, `--update`), add a step to `GATE_STEPS` in `tools/ci/run_pr_gate.py` and to `ci.yml`, and a test in `tests/tools/`.
- Dev tool pin change: edit `requirements-dev.txt` and the `pyproject.toml` dev extra together, then recompute every baseline the tool affects.
- Docs-only changes need no local gate beyond `python tools/ci/ci_truth.py` and the path check; any `.json`, `.yml`, `.py`, `config/` or `tests/` file in the diff makes the PR executable. Path check for living documents: extract backticked tokens starting with a repo prefix and assert each exists (ignore `::` suffixes and `*` globs).

## 18. Evidence records

Per-PR records in `docs/Subsystems/Testing/` are history and may describe superseded designs; the code and this file win.

- `docs/StableNew_Coding_and_Testing_v2.6.md`: validation levels referenced by `ci_truth.py`.
- `docs/Subsystems/Testing/`: the `PR-DEVEX-*` and `PR-TEST-TRUTH-*` records (sharding, contract gate, skip policy), `KNOWN_PITFALLS_QUEUE_TESTING.md`, `Optional_Capability_Contract_v2.6.md`, `E2E_Golden_Path_Test_Matrix_v2.6.md`.
- `docs/audits/2026-10-16_repo_audit_and_roadmap.md` (A1-A10, D8, B2 behind today's gates).
