# StableNew coding and testing v2.6

Status: Active
Updated: 2026-09-12

This file is the concise development and verification authority. Architecture
rules live in `ARCHITECTURE_v2.6.md`; current priorities live in `STATUS.md` and
the active roadmap.

## Coding principles

- Deliver coherent product outcomes, not disconnected file edits.
- Preserve the canonical path:
  `Intent -> Compiler -> NJR -> JobService -> Queue/Repository -> PipelineRunner.run_njr -> Handler`.
- Use typed DTOs at architectural boundaries. Avoid open-ended dictionaries as
  public compiler, controller, service, or runner contracts.
- Keep NJRs immutable and free of status, errors, progress, retries, timestamps,
  and produced artifact paths.
- Keep GUI presentation thin, non-blocking, and GUI-thread safe.
- Keep controllers focused on coordination rather than backend payload building.
- Keep compilers deterministic and free of queue, runner, GUI, persistence, or
  network side effects.
- Keep backend-specific payloads inside backend adapters.
- Remove superseded compatibility paths when replacement behavior is proven.
- Avoid import-time network, process, model/GPU, GUI-loop, or repository writes.
- Preserve unrelated working-tree changes.

## Supported Python

The sole supported StableNew application/native-SVD interpreter is standard-GIL
CPython 3.14.x (`requires-python = ">=3.14,<3.15"`). Readiness and the Windows
bootstrap accept only 3.14.x and reject 3.12, 3.13, 3.15+ and the free-threaded
build; mypy and the lint targets use 3.14. Free-threaded Python and the
experimental JIT are not enabled.
A local run on another interpreter can provide diagnostic evidence but cannot
replace required CI. The contract covers StableNew's own environment, not the
separately owned A1111/ComfyUI runtimes.

## Test configuration

`pyproject.toml` is the only pytest configuration authority. Do not add a
second `pytest.ini`, `tox.ini`, or setup-file pytest configuration.
Hosted PR and main censuses use the same complete file partition and skip
ceilings. Reused evidence cannot supersede a failed or unfinished real full run;
the affected full run must pass before reuse resumes (details in
`docs/Subsystems/Testing/TESTING_AND_CI.md`).

Tests are grouped by purpose:

- unit/contract tests for models, validation, compilers, serializers, and pure
  services;
- integration tests for compiler-to-queue-to-runner-to-history behavior;
- headless GUI tests for view/controller wiring and thread boundaries;
- system/safety tests for architecture, repository completeness, CI truth, and
  runtime-state hygiene;
- semantic GUI operator journeys (`tools/operator_journey`; local, display-required);
- opt-in real-backend acceptance for WebUI, SVD, models, and hardware.

There is no `tests/journeys` lane. Deterministic canonical-path coverage uses
`tests/helpers/njr_queue_harness.py::run_njr_via_queue` (NJR -> `JobService` -> SQLite ->
`PipelineRunner.run_njr`, HTTP transport mocked) from `tests/integration`. A test that calls
controller submission directly is a controller/integration test, never a "journey". Process
tests that inspect host process lists (`tests/system/test_shutdown_no_leaks.py`) are opt-in
local checks (`STABLENEW_RUN_SHUTDOWN_LEAK_TEST=1`) and never run in CI.

Every test must be deterministic for fixed inputs. Use temporary state,
artifact, cache, and output roots. Do not use real networks, WebUI, models,
GPUs, persistent user data, or GUI displays in the required gate.

Adaptive Refinement's YuNet contracts use mocked native inference for required
geometry/failure tests, plus a repository-asset hash/license test. Native CPU
inference requires the declared core OpenCV/NumPy capability; an absent optional
capability is reported explicitly. Offline real-photo qualification uses the
separate `tools/qualification/refine150/qualify_cpu.py` driver and caller-owned
reference images. See `docs/Subsystems/Image/PR-REFINE-150_YuNet_Face_Detection.md`.

GUI modal tests use the isolated `tk_root` fixture so masterless Tk variables
and widgets share one Tcl interpreter, even when another test keeps a root alive.
Scheduled callback failures must close the modal wait and reach pytest; error
popups and desktop browser/viewer dispatch must be mocked at the owning test seam.
Tk can catch pytest's signal-mode timeout exception inside a callback. Each census
shard therefore keeps its 300-second per-test budget and adds a 40-minute job
deadline, so a stall fails the job; it is never converted into a skipped or passing test.

## Standard gate

Run targeted tests first, then:

```text
python tools/ci/run_pr_gate.py
```

The command fails fast while delegating to the existing completeness,
controller-surface, Ruff, mypy, isolated-collection, and required-smoke
authorities. Each underlying script remains directly usable for diagnosis, and
CI keeps separate steps for clear failure reporting.

CI runs the full census daily at 07:00 UTC. PR validation plans also record
the affected-test selector's shadow counts and fallback reason. The `required`
and `full-suite` job summaries show misses via `tools/ci/affected_shadow.py`;
these measurements never select tests or change a check verdict.

Before starting the sequence it preflights the obvious local prerequisites
(Ruff, mypy, and pytest). Missing prerequisites are reported as a `TOOLING
BLOCKER` before downstream gates run; a failing gate after preflight is reported
as a `SOURCE/TEST FAILURE`. Reuse passing focused results while the relevant
files are unchanged, and do not repeat expensive acceptance checks for docs-only
changes. For phased PRs, use bounded implementation/proof, edge/lifecycle, and
acceptance/closeout phases with a checkpoint between phases unless continuous
execution is explicitly authorized.

## Validation levels

- **Level 1 - focused development validation.** Run these commands from the
  repository root with the pinned project Python. In Windows PowerShell, use
  the active environment's `python` or replace `python` below with
  `& .\.venv\Scripts\python.exe` if the environment is in `.venv`. Run these
  checks independently of the optional commit-time hooks.
  1. After a coherent batch of Python edits, run
     `python -m ruff check --force-exclude -- <paths>` with the edited Python
     paths (including new files, quoted if they contain spaces). Then run
     `python tools/ci/run_ruff_ratchets.py` to catch formatting and exception
     regressions against the same baseline as CI before running tests.
  2. When changes can affect application types, run
     `python tools/ci/run_mypy_ratchet.py` once the implementation is coherent,
     ahead of the final gate. This checks the import graph with the same strict
     settings and per-file baseline as CI.
  3. Run the deterministic tests relevant to the changed behavior with
     `python -m pytest -q <targets>`.
- **Level 2 - final local PR gate.** Near final verification run
  `python tools/ci/run_pr_gate.py` once. It remains the local authority for
  repository completeness, the controller ratchet, Ruff, the mypy smoke, isolated
  collection and the required positive-list smoke. Its pytest gates print one
  compact line on success and the complete pytest output on failure. Reuse
  exact-source green evidence; do not rerun it after docs-only edits.
- **Level 3 - GitHub CI with a blocking full census (PR-DEVEX-CI-160).** Each pull-request
  head runs one workflow on Python 3.14. `tools/ci/validation_plan.py` only separates
  documentation-only changes from executable ones: docs-only changes take a cheap path with no
  Python environment, and every executable change runs the required gate (repository quality
  plus the small cross-boundary contract suite in `tools/ci/run_required_smoke.py`) and then
  the full census. There is no per-lane routing: every active test file runs for every
  executable change. The census also runs on every push to main (a commit that bypasses a PR is
  never untested), on main Monday/Wednesday/Friday and on `workflow_dispatch`. A docs-only
  follow-up commit over a head whose `required` and `full-suite` checks are green reuses that
  evidence. Feature-branch pushes do not start a duplicate run, stacked PRs are covered, and a
  newer head cancels the superseded run. Physical GPU/A1111/Forge/Comfy/SVD behavior is never
  claimed by hosted CI; it stays opt-in local acceptance. See
  `docs/Subsystems/Testing/PR-DEVEX-CI-110_Risk_Proportionate_CI.md` for the historical routing
  design this replaced. A separate advisory workflow (`.github/workflows/pr_evidence_advisory.yml`)
  checks the PR body's completion-evidence fields; it never reruns the census and is not part of
  the integration verdict.
  The `windows` job (audit P1-3) runs the OS-dependent platform contract on a Windows runner
  (`python tools/ci/run_windows_lane.py`, an explicit positive target list): process containment and
  ownership, atomic replacement and sharing violations, Windows paths and JSON-escaped backslashes,
  SQLite on NTFS, the production construction path and a Tk construction smoke. It runs as three
  timing-weighted `windows-shard` jobs (`--shards 3 --index I`); `windows` is their aggregate. It
  never masks a failure; it does not replace opt-in GPU/Forge/SVD hardware qualification. The shards run on
  pushes to main, nightly and manual runs; a pull request runs them only for the lane's own files
  (CI-WINDOWS-POSTMERGE; `docs/Subsystems/Testing/TESTING_AND_CI.md` section 6), and `windows` still reports.
  The full census executes in deterministic file-level shards (PR-DEVEX-CENSUS-140):
  five independent `full-suite-shard` jobs (own runner, Python process, Xvfb and
  JUnit) partition the active test files by recorded duration, and the
  aggregate `full-suite` job fails closed unless every active file is assigned to
  exactly one shard, every shard artifact is present and every shard passed. Census elapsed
  time means the slowest shard's wall, not the sum of worker times. For a complete local census
  run `python tools/ci/run_sharded_census.py` (two isolated worker checkouts by
  default). See `docs/Subsystems/Testing/PR-DEVEX-CENSUS-140_Parallel_Sharded_Full_Census.md`.

Use `python -m pytest -q <targets>` for focused changed behavior. Run
real-backend acceptance only when the PR outcome requires it. Do not claim a
full green suite when environment-dependent tests were not executed.

Evidence reuse: exact-SHA green focused or required evidence remains reusable
while the relevant source is unchanged. A docs-only commit does not require
repeating real GPU/WebUI acceptance or other expensive runtime checks. Run the
prescribed gate when source changes or a current CI result is required; do not
normalize dependencies in a documentation PR.

## Work-package efficiency and acceptance truth

Acquire the repository authorities, exact branch/SHA, worktree state, and
relevant symbols once, then reuse that context through the bounded task. A
StableNew work package records its execution profile and model/reasoning
recommendation, assesses controller/coordinator surface risk when applicable,
and states a token-efficient validation plan. Stop at the requested outcome or
after the defined checkpoint; a passing result does not authorize the next
roadmap phase. Report manual/runtime evidence separately from deterministic
tests and required CI, and do not claim a broader green result than was run.
Use `docs/CODEX_WORK_PACKAGE_TEMPLATE.md` for the standard closeout shape.

## Integration verdict

GitHub required CI must pass before integration: the `required` gate (once, on Python 3.14) and, for
every executable change, the `full-suite` census verdict. Both are blocking checks; no job
masks its failure. The census runs each shard once to completion (no `--maxfail`) with
`pytest-timeout` and a quiet summary (`-q -rfE --tb=short`). A failure is a signal to fix the
test or the code, never to re-run until green: a flaky test is repaired or quarantined with
an owner and an expiry (`tests/quarantine/README.md`; `tests/system/test_quarantine_policy.py` enforces
the deadline), not ignored. Tests must isolate host
state: PromptPacks via `STABLENEW_PROMPTPACK_DIR`/injected `packs_dir`, runtime transitions via
fake owner managers, and never read or write the owner's real data.

## Skips and retired tests

The [optional-capability contract](Subsystems/Testing/Optional_Capability_Contract_v2.6.md)
defines base Linux, video I/O, PowerShell and Windows integration obligations.
Reports identify enabled profiles and unsupported capabilities; dependency
absence must not be confused with a passing optional profile.

Active deterministic test suites must not preserve removed architecture or
deferred/unimplemented product behavior through unconditional permanent skips.
Obsolete tests are retired, current behavior is tested against its current
authority, and genuine environment/optional/real-backend conditions use
explicit predicates or opt-ins. A missing expected current surface fails the
test; it is never converted into a skip. Deferred product behavior is recorded
in documentation, not as a placeholder test. This does not require zero skips
repository-wide: Tk genuinely unavailable, Windows-only structures, optional
dependencies, qualification-source environment variables, and explicit
real-process/real-backend opt-ins remain legitimate. See
`docs/Subsystems/Testing/PR-TEST-TRUTH-210_Pre_Forge_Execution_and_Test_Truth.md`.

## Repository completeness

Every imported production module must be tracked in Git. Source packages may
not be hidden by broad ignore patterns. The completeness gate compares tracked
and working-tree source and fails on missing or untracked Python modules.

## Collection and smoke

Collection runs in an isolated disposable directory and must not change the
repository. The required smoke runner uses an exact positive list covering:

- repository completeness and architecture enforcement;
- CI configuration truth;
- runtime-state hygiene and workspace routing;
- the queue-first core run path;
- queued execution and error handling.

Adding a test to required smoke is a deliberate reliability decision, not a
way to approximate the entire historical suite.

## Lint and types

Ruff 0.14.9 is pinned and v2.6 is raw-Ruff clean. `ruff check .` is the sole
lint authority in both the local PR gate and required CI; the former
non-increasing baseline was retired by PR-MVP-090. Every touched source file
must remain raw-Ruff clean.

`tools/ci/run_mypy_smoke.py` checks the typed architecture seams.
`tools/ci/run_mypy_ratchet.py` (audit P1-4) runs the project's strict mypy over all of
`src` as a per-file ratchet against `tools/ci/mypy_baseline.json`: no file may have more
errors than its baseline, a file with none stays clean, and an improvement must be locked
in with `python tools/ci/run_mypy_ratchet.py --update`. The existing debt is therefore
tolerated and cannot grow; reduce it by fixing errors, never by raising the baseline.
`tools/ci/run_ruff_ratchets.py` (audit P1-5) applies the same ratchet idea to formatting and
swallowed failures, using the pinned ruff and `tools/ci/ruff_ratchet_baseline.json`: a file that
`ruff format` would change cannot be added to the unformatted set (new and touched-then-formatted
files stay formatted; format with `python tools/ci/format_changed.py`, never `ruff format` on a folder or an old file, and run `--update` to drop a file that became formatted), and
per-file counts of `BLE001` (blind `except Exception`), `S110` (`except: pass`) and `S112`
(`except: continue`) in `src` may not exceed the baseline. New code cannot add a swallowed failure.
To keep counts identical on every machine the run uses `--no-site-packages`,
`--platform linux` and `--python-version 3.14`, and ignores unresolved-import errors, so
third-party values are `Any` and the ratchet measures StableNew's own typing.

## Controller-surface ratchet

`tools/ci/check_controller_surface.py` counts physical lines in top-level
controllers and in the other files its baseline names (`module_ceilings`: the
executor). Checked-in ceilings fail on growth, and a reduction also requires
lowering the ceiling in the same PR so the improvement becomes permanent. A
600-line guardrail blocks new oversized top-level controllers.

Tests build `AppController` with `make_test_app_controller`
(`tests/helpers/app_controller_factory.py`), never with `AppController.__new__`.

When feature work materially touches a ratcheted controller, assess whether the
changed responsibility can move into `app_controller_services/`,
`pipeline_controller_services/`, or another cohesive service boundary. A
feature PR need not rewrite the controller wholesale, but increasing a ceiling
requires an explicitly approved architecture exception.

## Runtime and GUI testing

- Fake runtime ports must match the production protocol.
- Queue tests assert enqueue-before-run and stable NJR snapshots.
- Replay tests assert a new job identity and parent lineage.
- Failure tests assert durable terminal state and no legacy fallback.
- GUI tests must be headless-safe, non-blocking, and free of worker-thread
  widget mutation.
- Replace timing sleeps with events, fakes, bounded polling, or explicit state
  transitions.
- Close threads, clients, loggers, temporary servers, and process handles.
- Process-lifecycle tests may terminate only test-owned disposable processes.
  Mock `atexit.register` and restore cleanup globals/state so pytest never exits
  with a real runtime-cleanup callback armed.
- Runtime-transition tests use fake owner managers and cache services. They must
  prove owner-bound release, external-runtime immutability, action-required and
  release-failure blocking through the ordinary queue/runner path; they never
  acquire a real GPU-heavy runtime merely to exercise coordination.

## Semantic GUI operator journeys

- Drive the real Tk widgets (`tools/operator_journey/tk_driver.py`); never call a
  controller submission method, JobService, runner, executor, or generation
  endpoint to start work, and do not use screen coordinates, OCR, or pixel
  matching. Observation of controller/repository/runtime state is allowed.
- Run every journey in a disposable workspace (`OperatorWorkspace`): it redirects
  `workspace_paths`, `ConfigManager` defaults, PromptPack/output env, and the
  cwd, drops test-mode env switches, and a `UserDataGuard` fails the run if
  protected data or tracked Git files change.
- A journey also redirects Offline AI Assist's per-user directory (`STABLENEW_AI_DIR`) to a disposable
  `OperatorWorkspace.ai_assist_dir` and restores the previous value. Under the spy, exactly two checked-in
  manifests (`config/managed_ai_runtime.json`, `config/ai_model_registry.json`) may be *read*; every other read,
  every write (including to those two) and every listing under a protected directory is still a violation.
- Reads and directory listings of the operator's real `output/` tree are isolation
  violations (not only writes); default scan/diagnostic roots must come from
  `workspace_paths`, never a repo-root constant. Drive the app under `mainloop`
  (`TkDriver(use_mainloop=True)`) when production callbacks touch widgets from
  worker threads, and answer native message boxes only through `DialogSeam`.
- Journey modules must be import-safe before the workspace is active: do not
  eagerly import production GUI/controller/app/pipeline modules (they bind
  mutable state/config paths at import). Import them only after
  `OperatorWorkspace.activate()`, and keep deterministic coverage of this boundary.
- Backends: `--backend fake` for deterministic checks; `--real-backend` only by
  explicit opt-in, never in required CI. Never adopt, start, kill, or restart
  A1111; wait for it to be idle instead of interrupting foreign work. Use the
  checkpoint A1111 already has loaded (a mismatch is a HOLD, not a switch) and
  verify afterwards that the active checkpoint is unchanged.
- Synchronize on observable state with bounded waits (StableNew needs ~15-30 s
  to connect to WebUI); every timeout must report evidence.
- Each run publishes `evidence.json` and `summary.txt` (SHA, backend, model, LoRA,
  seed, job/experiment IDs, per-variant seed and prompt readback, artifacts,
  manifests, controlled-evidence result, captured GUI/thread/log errors, verdict).
  Run journeys as subprocesses from tests so pytest's autouse WebUI stubs do not
  alter production behavior.

## Job persistence and legacy migration

- Use a temporary SQLite database for repository, queue, history, and restart tests.
- Test lifecycle writes transactionally and assert the persisted projection after reopening.
- Treat JSON/JSONL queue/history files only as explicit offline importer fixtures.
- Run the importer without `--apply` first; real imports must create backups and validate.
- Follow `docs/runbooks/sqlite_job_migration.md` for operator migration and rollback.

## Real-backend acceptance

Real WebUI/SVD tests require explicit opt-in and must record:

- command and interpreter;
- relevant dependency/model versions;
- target hardware and memory settings;
- pass/fail/skip counts;
- artifact location and inspected metadata;
- timeout/cancellation behavior;
- any environment blocker.

Real-backend checks never run during collection and never silently download
models or alter user data.

## Current evidence

Current exact collection and smoke counts are taken from the latest required CI run or
the applicable acceptance report (`STATUS.md` records the enforced gates and baselines,
not per-run counts). The full census is a
blocking merge gate (PR-DEVEX-CI-160); a red census on main is repaired before further
feature work. Update the recorded evidence only after comparable required CI or a
documented acceptance run.

Runtime-transition tests must inject endpoint-presence probes and use temporary
state: a test must not inherit a developer's live A1111 or Comfy endpoint. Cover
both an owned manager release and a configured external/ambiguous endpoint that
blocks before backend dispatch without any lifecycle mutation.

## Change review

Before completion, verify:

- the requested behavior is actually delivered;
- architecture ownership remains clear;
- obsolete code/tests/docs were removed where safe;
- migration and rollback are safe when data changes;
- targeted and standard gates were run as applicable;
- the working tree contains only intended changes;
- `STATUS.md` reflects any material direction or verification change;
- known failures and environment blockers are reported precisely.
