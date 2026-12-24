# IDLE-GPU-100 — Idle batch inbox: idle-time GPU batches through the app's own queue (design, approved 2026-12-08)

Status: open

The owner approved the direction on 2026-12-07 (decision 8: an idle-GPU runner, `LOW` priority, a local
intent inbox). The owner approved this design on 2026-12-08, all five decisions as recommended (section 8). IG-1 (queue
eligibility) is built; IG-2 is next. The slices in section 9 carry the code, tests and authority-document edits.

## 1. The owner's rule and what it asks of the system

The owner's standing authority (2026-12-07), verbatim:

> "whenever the queue is empty if there is stuff that needs to be run, go ahead and start on it. Inbetween runs, check
> if there is anything that's been sent from the phone that's waiting to be queued, run that first, and then when empty
> queue, run the next run or batch and check again. There's a lot of time day and night when the GPU is free, and other
> times I keep it busy. Adapt to my schedule and timing."

What it requires:

| Clause | Requirement |
|---|---|
| "whenever the queue is empty ... go ahead and start" | Batch work starts on its own when no owner work waits, with nobody watching. |
| "check ... the phone ... run that first" | Phone and desktop work is claimed before the next batch job. |
| "run the next run or batch and check again" | One batch job at a time; the check repeats before every batch job. |
| "other times I keep it busy" | Owner work waits at most for the batch job already running. |
| "Adapt to my schedule and timing" | Idle is detected, not scheduled; section 5 and section 8 set how far it adapts. |

Today nothing outside the app can do this. Harnesses build their own stack or call a backend (section 6), and a second
stack beside the open app is reported as `duplicate_process`, severity `poisoned`
(`src/pipeline/runtime_admission.py:595-603`). The rule needs a way **into the one existing queue**.

## 2. Design: a batch is a list of intents, picked up by the running app

### 2.1 Shape

A **batch** is one JSON file: a header (identity, reason, authorization, review plan) and a list of **intents**. An
intent is the request a person would make on a surface ("run case 3 of this eval suite", "make this clip with workflow W
at version V from this image"), never a built job: no NJR, no stage chain, no backend payload.

```
writer (harness / session / owner)
  -> %LOCALAPPDATA%\StableNew\batch-inbox\incoming\<id>.batch.json   (atomic rename, section 7)
  -> BatchInboxService (inside the running app; new, src/app/batch_inbox/)
       validate -> plan each intent with the surface's existing planner -> NjrDraft -> compile_njr
       -> JobService.submit_njrs(records, SubmissionPolicy(priority=JobPriority.LOW))
  -> Queue/Repository -> PipelineRunner.run_njr -> Handler -> Artifacts/History   (unchanged)
```

- **No second queue, runner, history or compiler.** The service is an admission client like the phone: it ends in
  `JobService.submit_njrs`, and every record is assembled by `compile_njr` (`src/pipeline/njr_compiler.py:357`), the only
  assembly boundary (`docs/ARCHITECTURE_v2.6.md` 3.1). Each intent kind maps to the planner its surface already uses,
  which hands `compile_njr` an `NjrDraft`; video already reaches it through `ReprocessJobBuilder`
  (`src/video/video_workflow_njr_builder.py:1139`). The service never calls a runner, a handler or a backend, and
  never touches the GUI: no GUI-to-backend path is added.
- **Closed intent kinds (v1).** `eval_suite_run` (suite file and digest, optional case and arm filter; planned by
  `VideoEvalRunService.plan` in `src/video/video_eval_run.py`, the Video Eval panel's path), `video_workflow` (catalog
  workflow id and version, form fields, source images; the Video Workflow builder) and `image_recipe` (recipe name and
  revision, prompt, seed, size, optional source, and since MATRIX-M6 one mask, outpaint or ControlNet block; the Pipeline tab's builder). An unknown kind refuses the batch.
- **Batch membership.** Every record carries the existing `stablenew.batch.v1` descriptor in provenance metadata (key
  `batch`, read by `batch_identity` and `resolve_batch_membership`), with a new `BatchKind.INBOX` beside `review`,
  `video_workflow` and `selected_retry` (`src/queue/batch_membership.py:40`). History, the phone's batch cancel (PB-5)
  and `batch_projection` then see one batch with no new store. The batch's header (reason, review plan, authorization
  reference) is frozen into the same descriptor so a job explains itself in History.
- **Deterministic job ids.** Each record's id is minted from `(batch_id, batch digest, intent index)`, as phone ids are
  minted from the device and prepare record. A repeated admission (restart, re-read file) finds the ids in the
  repository and admits nothing twice.
- **Admission in windows.** The service admits a few intents at a time and tops up as they finish (decision OD-4), and
  only one batch is active at a time: the next batch starts when the current one has nothing left to admit ("run the
  next run or batch").

### 2.2 Like and unlike phone admission

Phone admission (`src/app/runtime_stack.py:200-221`, `admit_phone_records` in `src/app/site_phone_admission.py:146`):

| | Phone request | Inbox batch |
|---|---|---|
| Entry | Gateway outbox record; prepare, then confirm | Local file, validated on pickup |
| Compile and admit | Surface planners, `compile_njr`, `submit_njrs` per request | The same, per window |
| Priority | `HIGH` (`runs_next`) or `NORMAL` | Always `LOW` |
| Idempotence | Deterministic ids, `receipt` | Deterministic ids, lookup by id |
| Warnings | Queue tap freezes `accepted_warnings`, `surface: phone` | Declared or one tap (OD-5), `surface: batch_inbox` |
| Cap | `MAX_PHONE_JOBS = 250` | OD-4 |
| Shutdown | `app_shutting_down` when fenced | Same; the file waits for the next start |

## 3. Ordering: why phone and desktop work always run first

**The key.** `JobQueue` keeps a heap of `(-priority, counter, job_id)` (`src/queue/job_queue.py:143`); `claim_next_job`
takes the smallest eligible key (`_pop_next_eligible_locked`, `job_queue.py:400`). With `JobPriority`
`LOW = 0`, `NORMAL = 1`, `HIGH = 2` (`src/queue/job_model.py:26-29`) the first key element is `0`, `-1` or `-2`. Any
eligible `NORMAL` or `HIGH` job therefore sorts before every `LOW` job whatever its counter; `LOW` jobs keep FIFO order
among themselves. `LOW` is unused in `src/` today, so batch work is the only `LOW` work and cannot be confused with
anything.

**Properties that keep it true** (checked against the code):

1. Reorders stay inside a priority: `move_up`/`move_down` swap "same priority only", `move_to_front`/`move_to_back`
   work "within its priority level" (`job_queue.py:1010-1064`), and phone `run_next` is front of its own priority
   (REVIEW_GATEWAY section 15). Nothing raises a queued job's priority.
2. Restart restores each row with its persisted priority (`_restore_repository_projection`, `job_queue.py:139-143`).
3. Re-queue on close puts the job ahead of queued jobs **of its priority** (QUEUE_AND_RUNTIME section 5); return to queue
   goes to the back of its priority.
4. A running job is never pre-empted. So the **worst wait for phone or desktop work is the rest of one batch job**,
   plus any runtime switch (ComfyUI releasing VRAM before Forge runs). OD-4 bounds a batch job's expected length.

**Two gaps to close in slice IG-1:**

- **Overtaking a held higher-priority job.** Holds are eligibility flags; held jobs are skipped and independent work stays
  claimable (`job_queue.py:108-110`). While Forge cold-starts for a queued phone fix (WebUI hold), an `INDEPENDENT_VIDEO`
  batch job is eligible and would be claimed, so the fix waits a whole batch job for a transient hold. Rule: a `LOW` job
  is ineligible while any higher-priority job is QUEUED and held only by the WebUI or startup hold. The GPU quarantine
  and the update hold already hold everything; a batch hold (section 4) holds only its own batch.
- **The phone confirm in flight.** The PC reads the phone outbox by long poll (REVIEW_GATEWAY section 27), so a request
  arrives within about a second, but compile and admission take a moment. Rule: while a confirmed phone request is
  being compiled and admitted, `LOW` jobs are ineligible, bounded at 30 s so a stuck compile never stalls batches.

Both are eligibility rules in `_is_held_locked` (`job_queue.py:338`): no status, no reorder, no edit of a queued job
(QUEUE_AND_RUNTIME invariant 5).

**`SubmissionPolicy.start_when_idle`** (`src/controller/submission_policy_v26.py`) is the desktop **Run now** flag
(`pipeline_controller.py:1438`), not "start when the queue is idle". After admission, `submit_njrs` calls
`run_next_now` when it is set and no worker is running (`job_service.py:497`), and that claims the head of the queue by
priority, not the submitted job, even with auto-run off. Batches never set it: they rely on the ordinary
`_start_runner_after_admission`, so they run only when auto-run is on and the queue is not paused. Otherwise they wait,
and the desktop and phone say so. The inbox never overrides Pause or auto-run.

**RG-145 interaction.** The touch-up lane is built after this runner: its slices follow IG-1 to IG-9. It shares two
things with this design:
- the priority bands, phone `HIGH`, then desktop `NORMAL`, then batch `LOW`;
- the section 5 GPU-busy guard, which reads the same signal.

Once the lane is in, eligible phone fixes may run on the AI worker while a batch job runs on the PC, so they no longer
wait behind a batch. A batch job must never be eligible for the lane's claim. The lane's filter (phone fixes only, its
OD-6) already excludes batch jobs, and IG-1 adds a test for that. This doc designs no part of the lane.

## 4. Hold, cancel, visibility and results

**One batch row.** The desktop Queue panel and the phone's `queue` section show a batch as one row: label, the one-line
reason, counts (waiting, running, done, failed, not yet admitted), state (`running`, `waiting for your work`, `held`,
`deferred: <reason>`, `needs your OK`, `done`) and priority `LOW`. Expanding it lists its jobs as today.

**Hold and resume.** A new persisted eligibility flag, the set of held inbox batch ids, stored in repository settings
beside `queue_paused`. Held jobs stay QUEUED in place, the service stops topping up, and the running job finishes.
Desktop: Hold, Resume and Cancel on the batch row, and **Hold all batches** as one switch. Phone: `queue_op` gains
`hold` and `resume` with `target.batch`, next to PB-5's existing `cancel` for `target.batch`
(`src/app/phone_control/queue_ops.py:237`), with the same prepare and confirm, identity and refusal codes.

**Cancel.** One action: removes the batch's waiting jobs via `remove_queued_jobs` (as PB-5 does) and marks the record
cancelled so no further intents are admitted. The running job continues unless the owner taps Stop.

**Phone queue state.** Decision 9 puts the rating loop and batch visibility first among the phone changes. To the phone,
each inbox batch is one visible, holdable item: the `queue` section gains a `batches` list (id, label, reason, counts,
state, held flag, defer reason), and `hold`, `resume` and `cancel` are available for each batch. This doc does not design
the phone UI. Rollout is gateway first, then the PC, as section 15 says: an older gateway refuses the new field, and the
PC then sends the section without it.

**Results in To Rate.** The header's review plan is `rating` (a blind `pairs` or `scores` sitting) or `outputs`
(ordinary publishing). When the batch is done, the service registers the sitting with `register_rating_task()`
(`src/video/video_eval_rating_task.py`), titled with the batch label and with the reason as its one line ("Why: limit
test, Animate 1.3.0 at 121 frames").

**Evidence write-back (interface only).** Under decision 3, a qualification counts as "usable" only when it has both:
- one canonical-path run that recorded VRAM and RAM peaks;
- one owner PASS or keep, with `rated_by` and the sitting id.

So a batch that declares a `capability` must also declare a rating review; the validator refuses it otherwise. Each of
its jobs records peak VRAM and RAM on the job record (IG-3). After the sitting is fully rated, the existing
`record-outcome` command writes one `blind_sitting_outcome` row:
- the command is in `tools/review_gateway_rating.py`, with `--supports profile:NAME@REV` or `workflow:ID@VERSION`;
- the row is defined in `src/learning/sitting_outcomes.py`.

The service then hands the batch to a `BatchOutcomeSink` protocol:
`record(batch_id, job_ids, peaks, sitting_id, rated_by, verdict, supports, capability)`. The writes to
`tools/qualification/system840/ledger.v1.json` belong to the LEDGER-RECONCILE package, which is being built in parallel.
This doc fixes only the protocol and its inputs.

## 5. Optional guard: "GPU busy elsewhere"

**Purpose.** Some idle StableNew time is not idle GPU time: a game, a video editor or another AI tool. The guard
**defers** starting the next batch job while the GPU is busy outside StableNew. It never refuses a batch, never stops a
running job and never touches the other program (owner rule N1, warn don't block; QUEUE_AND_RUNTIME invariant 6).

**Signal.** `nvidia-smi --query-compute-apps=pid,process_name,used_memory` plus `--query-gpu=utilization.gpu`, sampled
every 15 s only while a `LOW` job is next and eligible. Busy elsewhere means a compute process that is not StableNew, not
a process a StableNew manager launched (ComfyUI, Forge, the managed AI runtime) and not on an ignore list, **and** GPU
utilization above 30% across 60 s with no StableNew job running. On defer, `LOW` jobs get an in-memory eligibility flag
with the reason ("GPU in use by `<exe>`"), re-checked every 60 s and shown with **Run anyway** (one batch job).

**False positives and limits.**

- Compositor, browsers and chat apps are graphics (`G`) processes: only compute (`C`, `C+G`) counts, with utilization.
- A resident but idle model server holds VRAM, not compute: VRAM alone never defers. WDDM often hides per-process
  `used_memory`; the guard does not need it.
- No `nvidia-smi` (CI, a driver update): the guard is inactive, logs it once, and batches run.
- A program between bursts can look idle; the guard decides only before a claim.

It is optional and off by default until the owner turns it on (it is part of OD-2).

## 6. Harness migration

The 13 direct-backend harnesses and the roughly 22 tools that build their own stack fall into four classes.
- **Convert**: the harness keeps its plan, digest and report, but writes a batch file instead of running jobs. It reads
  results back by job id from the repository, never as the newest N.
- **App closed**: the harness keeps its own stack or backend, and keeps its existing refusal to run while the app is open.
- **Retire**: follows the retirement conditions in `tools/qualification/README.md`.

TEST-OVERHAUL may delete these harnesses, so they are treated as retired and not migrated: `wan321f`, `vid170`, `vid181`,
`vid184`/`184r`/`184s`, `vid192` and `img110r`. The following are kept: `system840`, `vl220`/`240`/`242`, `ai111` and
`cont3_svi_ref`.

| Class | Harnesses | Decision | Why |
|---|---|---|---|
| A. Own stack, app planners, no queue-behaviour test | `acceptance/eval_suite_acceptance`, `lim_video_acceptance`, `img_116_klein`, `img_156_zimage`, `img_comfy_381_compare`, `img_forge_100_acceptance`, `img_forge_120_default`, `seq330_sequence_acceptance`, `vid324_frames_out`; `qualification/img_bakeoff`, `adetailer_study`, `zimage_img2img`, `zimage_bf16_lora`, `char_lib_cls1`, `anim_long`, `cont3_svi_ref`, `img_forge_100`, `img154b` | **Convert**, one per package | They already use app builders and `submit_njrs`; only the stack is duplicated. |
| B. Own stack that tests the stack itself | `acceptance/vid190_queue_recycling`, `image_model_smoke`, `tools/operator_journey/` | **App closed** | They measure queue, runtime or GUI behaviour, so they need their own stack. |
| C. Direct Comfy for a catalog workflow | `fun354` (Fun Control is a catalog workflow) | **Convert** to `video_workflow` intents; keep the executor until Fun Control is promoted or rejected | Comparable results need the app's real path; frozen verdicts stay. |
| D. Direct backend, no queue job | `ai111`, `ai230`, `vl220`/`240`/`242` (AI Assist and vision, Ollama), `img115`, `img154`, `img_backend_qual_100` (backend drivers), `system840` (ledger tool, no GPU) | **App closed** or not GPU work; retire per README when qualification closes | Not NJR jobs, or below the queue. With the guard on, their GPU use defers batches. |
| E. Libraries | `vid110`, `vid160b`, `vid160c` | **Retire** when dependents retire | Nothing new runs through them. |

### 6.1 First batches

The inbox must handle these first, in this order. **Downloads always need the owner's approval first, and the runner
never triggers one.** At planning, an intent whose model, node or weights are missing refuses the batch with
`model_missing`, naming the file. No intent kind and no planner fetches anything.

| Batch | Intents | Notes |
|---|---|---|
| (a) The 11 GPU limit tests from the limits audit, including K5 | `video_workflow`, `image_recipe` or `eval_suite_run`, one per test | Every job records peaks (decision 3). A test that only a direct backend can express stays app closed and is listed as such in the IG-8 conversion. |
| (b) The SVI CONT-3 reference screen (`tests/qualification` `cont3_svi_ref`) | Converted class A harness | Review is `rating`, so the screen is sent for phone rating. |
| (c) CAM-343, the Wan camera-control evaluation | `eval_suite_run` | Written only after the owner approves the download. |
| (d) The Qwen-Image-Edit evaluation (P5-8 / MODEL-EDIT-800) | `image_recipe` with a source image, or `eval_suite_run` | Written only after the owner approves the download. |
| (e) Smart Review evaluations: LFM3-VL on the CPU, and Qwen vision on the GPU container's Ollama | Not inbox work in v1, because they are not NJR jobs | They must not use the PC's 4070, so they never compete with a batch for it, and the guard ignores them. LFM3-VL on the CPU does share host RAM with a large video batch job, so the job's RAM peak includes it; run them apart from video limit tests. Qwen on the container shares the AI worker with the RG-145 lane, not with batches. |

Peak VRAM and RAM on the job record (observation only, per the 2026-11-28 rule) land in IG-3, before any of these run.

**POISON-HOLD.** That package makes a poisoned runtime (such as `duplicate_process`) hold the queue instead of failing
jobs: it removes the damage a stray second stack does; this design removes the reason to start one. Batch jobs held
that way stay QUEUED and count as waiting. App-closed harnesses keep their own refusal.

## 7. Inbox format and safety

**Location.** `%LOCALAPPDATA%\StableNew\batch-inbox\` (per-user data, beside `Settings` and `review-gateway`; never the
repository): `incoming\`, `state\` (one record per batch), `rejected\` (file plus `<id>.reason.json`), `done\`.

**Schema** `stablenew.batch-inbox.v1`:

```json
{"schema": "stablenew.batch-inbox.v1", "batch_id": "lim-video-2026-12-08", "label": "LIM-VIDEO re-run",
 "reason": "limit test, Animate 1.3.0 at 121 frames", "created_by": "tools.acceptance.lim_video_acceptance",
 "authorization": {"kind": "standing_idle_gpu", "reference": "owner rule 2026-12-07"},
 "plan_digest": "sha256:...", "accepted_warnings": ["experimental_workflow"],
 "review": {"kind": "rating", "sitting": "pairs"}, "supports": "", "capability": null,
 "intents": [{"kind": "video_workflow", "workflow": "wan22_animate_v1", "version": "1.3.0",
              "fields": {"frames": 121}, "sources": ["C:\\Users\\<user>\\qual\\subjects\\a.png"]}]}
```

**Continuing a clip.** `fields.continue_from` (a clip in the output folder) replaces `sources`; `workflow` and
`version` are the clip's own, and only `prompt`, `negative_prompt`, `seed`, `frames`, `smooth`, `loras` may
join it. It builds the PC's Continue job.

**Rules.**

- **Versioning.** `schema` is required and exact. An unknown major version is rejected with `schema_unsupported`; a
  newer minor version adds only optional fields, which an older app refuses by name rather than ignoring.
- **Atomic handoff.** Writers create `<id>.batch.json.tmp` in `incoming\` and `os.replace` it to `<id>.batch.json` (same
  volume, atomic). The app reads only `*.batch.json`, takes each file once by moving it into `state\` before planning,
  and writes its own state with `src/utils/atomic_io.py`.
- **Duplicates.** Identity is `batch_id` plus the SHA-256 of the canonical file. Same id and digest: no-op. Same id and a
  different digest: `batch_conflict`, rejected (as `task_conflict` for rating tasks). Job ids are deterministic
  (section 2.1), so the repository is a second guard.
- **Malformed or hostile files.** JSON only (no YAML, pickle, module paths, shell arguments or URLs), at most 1 MiB, UTF-8,
  unknown keys refused, every string bounded (prompts as REVIEW_GATEWAY section 16: 4,000 and 2,000 characters), at most
  OD-4's intent count. Source paths must be absolute local paths under a configured allow-list of roots; UNC, device
  (`\\?\`, `\\.\`) and relative paths are refused, and links are resolved before the root check. Files are checked
  readable at admission. Ids match `[a-z0-9][a-z0-9._-]{0,63}`. A rejected file goes to `rejected\` with a closed
  reason code; one bad intent rejects the whole batch (all or none).
- **Authorization.** `standing_idle_gpu` (the owner rule above) or `owner_plan` (an owner-approved plan, named by digest).
  A batch has no other power: it cannot raise priority, override Pause, attest a licence (LTX-2.5 intents are refused,
  as `eval_suite_acceptance` does), skip a warning (OD-5) or fetch a model (`model_missing`, section 6.1). A
  `capability` without a `rating` review is refused (section 4).
- **Restart.** QUEUED batch jobs survive in the repository; on start the service re-reads `state\`, finds admitted ids
  and resumes topping up. A job RUNNING at a crash is terminal and action-required (invariant 4), never replayed; a
  clean close re-queues it (invariant 9). While the app is closed, files simply wait in `incoming\`.

## 8. Owner decisions

### OD-1. The inbox: a folder or a local socket

- **What:** how a writer hands a batch to the running app.
- **Current state:** there is no inbox. The Operator Site loopback bridge (`src/app/site_queue_bridge.py`) exists for the
  site, not for batches.
- **Options:** (a) **Folder**: atomic rename into `incoming\`; the app scans every 10 s and writes status into
  `state\`. (b) **Local socket**: a loopback endpoint with a per-user token; the writer gets an immediate answer.
- **Tradeoffs:** (a) works while the app is closed, needs no port, token or listener, and survives restarts; pickup
  takes up to 10 s. (b) answers at once but adds a listener, a credential and an "app must be running" failure.
- **Recommendation:** **(a)**. Latency does not matter for idle work, and a folder adds no listener.
- **Owner answer (2026-12-08):** as recommended.

### OD-2. Batches while the owner is using the desktop

- **What:** whether a batch job may start while someone is at the PC.
- **Current state:** the queue runs whatever is eligible; nothing reads desktop activity.
- **Options:** (a) **Yes**: priority alone decides; the owner's queued work always goes first. (b) **Defer while the
  StableNew window had input in the last N minutes** (N = 5). (c) **Defer on any system input** (`GetLastInputInfo`,
  N = 10). Each may add the section 5 GPU guard.
- **Tradeoffs:** (a) uses the most GPU time; an owner job queued just after a batch job starts waits up to one batch
  job. (b) avoids that while composing in StableNew but idles the GPU while they browse. (c) also yields to gaming, but
  idles the GPU whenever anyone touches the PC.
- **Recommendation:** **(a) with the GPU guard on**, plus **Hold all batches** for a deliberate session.
- **Owner answer (2026-12-08):** as recommended.

### OD-3. Nightly only, or any idle time

- **What:** when batches may run.
- **Current state:** GPU runs need an operator.
- **Options:** (a) **Any idle time.** (b) **Nightly window only** (for example 23:00-07:00). (c) **Any idle time with
  optional quiet hours**, off by default (heat or fan noise).
- **Tradeoffs:** (a) follows the rule as written. (b) wastes daytime idle hours the owner named. (c) is (a) plus an
  escape hatch that costs one setting.
- **Recommendation:** **(c)**, quiet hours off by default.
- **Owner answer (2026-12-08):** as recommended.

### OD-4. How much a single batch may queue

- **What:** the size of a batch, how much of it sits in the queue at once, and how long one job may be.
- **Current state:** phone requests cap at 250 jobs (`MAX_PHONE_JOBS`); harness plans run from 5 to about 30 jobs.
- **Options:** (a) **Whole batch at once**, at most 250 intents. (b) **Window**: at most 250 intents per file, at most 10
  queued at once, topped up as they finish. (c) (b) plus a **per-job estimate warning**: an intent the existing
  estimates put over 20 minutes is shown as such and held for one owner tap.
- **Tradeoffs:** (a) is simplest but floods both queue lists with up to 250 `LOW` rows. (b) keeps the queue short and
  makes "next batch" mean the next file; it needs top-up and restart reconciliation (IG-3). (c) keeps the "one batch
  job" wait bound meaningful; the tap is an opt-in, not a refusal (N1).
- **Recommendation:** **(c)**: 250 intents, a window of 10, the 20-minute estimate warning.
- **Owner answer (2026-12-08):** as recommended.

### OD-5. Warnings in a batch

- **What:** how a batch records the opt-in that N1 requires (for example an experimental workflow).
- **Current state:** `submit_njrs` refuses an experimental workflow without a recorded opt-in; desktop and phone record it
  with the Queue tap.
- **Options:** (a) **Declared**: warnings listed in `accepted_warnings` under an owner-approved plan (`owner_plan`) are
  the opt-in; any other warning holds the batch as "needs your OK" for one tap on the desktop or phone. (b) **Always a
  tap**: every batch with any warning waits for the owner. (c) **The standing rule covers all warnings.**
- **Tradeoffs:** (a) runs approved plans unattended and shows surprises; (b) stalls overnight batches on routine
  warnings; (c) makes the rule an opt-in the owner never saw.
- **Recommendation:** **(a)**.
- **Owner answer (2026-12-08):** as recommended.

## 9. Build plan

Each slice is its own work package in a fresh child session and worktree (ORCHESTRATED_SESSIONS.md), run one after
another where they touch the queue. IG-1 to IG-5 are hermetic: no GPU, backend or gateway contact. The inbox stays off
by default until IG-9.

| Slice | Scope | Acceptance | Test scope | Model / effort |
|---|---|---|---|---|
| IG-1 Queue eligibility | Built 2026-12-08 (QUEUE_AND_RUNTIME sections 3 and 12): held-batch set, `LOW` eligibility gates, `held_batch` and `deferred_low` | Claim order as section 3 | `tests/queue/` | Opus 5.5 High |
| IG-2 Inbox format | Built: `src/app/batch_inbox/` schema, validator, pickup, state store | Every section 7 rule | `tests/app/batch_inbox/` | Sonnet 5.5 High |
| IG-3 Planning and admission | Built: planners for the three kinds, `BatchKind.INBOX`, `LOW` admission, peaks on the job record, `model_missing`, setting off by default | Admits once; no download path | `tests/app/`, `tests/queue/` | Opus 5.5 High |
| IG-4 Desktop | Built: Queue panel batch row, Hold, Resume, Cancel, Hold all, defer reason | One row; actions via `JobService` | `tests/gui/` | Sonnet 5.5 Medium/High |
| IG-5 Phone and To Rate | Built: `queue.batches`, `queue_op` `hold` and `resume` for `target.batch`, sitting on completion | Older gateway or PC degrades per section 15 | `tests/review_gateway_service/` | Sonnet 5.5 High |
| IG-6 GPU guard (optional) | Section 5 signal adapter, in-memory defer flag, Run anyway, no-`nvidia-smi` path | Defers, never refuses; inactive without `nvidia-smi` | `tests/app/batch_inbox/` | Sonnet 5.5 High |
| IG-7 Evidence sink | `BatchOutcomeSink` protocol, the `record-outcome --supports` call, hand-off to LEDGER-RECONCILE's writer | A rated batch hands peaks, sitting id, `rated_by` and verdict once | `tests/learning/` | Sonnet 5.5 Medium (after LEDGER-RECONCILE) |
| IG-8 Harness conversion | `eval_suite_acceptance --to-inbox`, then section 6.1's (a) and (b), then class A and C by need; never the TEST-OVERHAUL list | Valid batch written, results read by id | That harness's `tests/tools/` | Sonnet 5.5 Medium each |
| IG-9 First live batch | Turn the setting on and run a three-job batch under the standing idle-GPU authority; the owner restarts the live app; record peaks and the phone's view | Batch runs only while the queue is idle; a phone fix queued mid-batch runs next; Hold and Cancel work from the phone | Evidence note (9.1) | Sonnet 5.5 Medium |

### 9.1 IG-9 live evidence (2026-12-11)

App 1.1.34 at `2905a41b`, setting on. Batch `limits-item5-c91f919d38b6` (`limits_item5 --emit-batch`, plan digest `c91f919d`) held 4 jobs, not 3: no Custom image recipe exists to bind, and the video arms come in pairs. Written to `incoming\` 19:18:37 local, logged "received" once at 19:18:43, state `done`, file in `done\`, nothing in `rejected\`. The queue was empty throughout; the job database shows no other job from emit to the last end. Times local; all four `completed`, priority 0, each started as the previous ended.

| Job | Run | Start-end | s | Peak VRAM / RAM MiB |
|---|---|---|---|---|
| `32aa4cb8` | A14B cold | 19:18:43-19:20:56 | 133 | 9510 / 34776 |
| `b95323ae` | A14B warm | 19:20:56-19:21:06 | 10 | 4581 / 32696 |
| `5d6fb274` | TI2V-5B cold | 19:21:06-19:23:09 | 124 | 11896 / 32773 |
| `1028b624` | TI2V-5B again | 19:23:09-19:24:51 | 101 | 10896 / 24557 |

The warm run's 10 s and 4.6 GiB peak suggest ComfyUI reused its cached result for identical inputs, so it is no warm-time figure. No limit was changed (`--report`: V34 `needs_baseline`, others `no_data`).

**Not shown (owner, not checked yet):** a phone fix queued mid-batch running next, Hold, Resume, and Cancel from the phone; the phone's batch list. No phone job ran, so "waits while other work waits" is untested. **Gap:** the phone can Hold and Resume a batch but not Cancel it (`queue.js`); it cancels waiting jobs one by one. Image arms did not run.

RG-145's slices follow IG-9. Section 6.1's batches (c) and (d) wait on the owner's download approvals as well as on IG-9.
