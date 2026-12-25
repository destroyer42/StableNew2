# StableNew Architecture v2.6

Status: Canonical, Binding
Updated: 2026-09-13
Decision: MVP architecture reconciliation plus approved post-v2.6 image-backend target

## 0. Purpose and truth model

This document defines the architecture StableNew is converging on for its MVP
and records approved near-term architecture targets that must not be mistaken
for already-implemented behavior. It is intentionally narrower than earlier
v2.6 designs and is grounded in the parts of the repository that have
demonstrated stable behavior.

Every architectural statement is one of three things:

- a **preserved invariant**, which new code must obey immediately;
- a **target contract**, whose remaining implementation gap is named in this
  document and scheduled in the active roadmap; or
- an **approved post-v2.6 target**, which is binding direction for future work
  but must not be treated as implemented before its acceptance contract closes.

Documentation must never imply that a target contract is already implemented.
The gap register in section 13 is authoritative until the corresponding PR is
completed and verified.

## 1. Architecture decision

StableNew will not make the current code the architecture merely because it
runs, and it will not preserve the earlier PromptPack-only model merely because
it was documented. The selected approach is an evidence-based amendment:

1. retain the queue-first NJR/runner spine that has worked;
2. reduce NJR to an immutable execution envelope;
3. move mutable lifecycle state to queue/history records;
4. make PromptPack one typed source of intent rather than a universal identity;
5. keep execution in one process for MVP;
6. use one repository boundary backed by SQLite;
7. limit MVP video to native SVD XT;
8. remove compensating adapters and duplicate paths as each replacement lands.

The failed child-runtime-host migration from March 2026 is historical evidence,
not a foundation to finish. The recovery baseline and exact commit evidence are
recorded in the active roadmap and Git history for `PR-MVP-000`.

Approved for the first post-v2.6 image architecture change: still-image
execution will use **one typed image backend per image NJR**. A1111/WebUI was the first
and, until `PR-IMG-FORGE-120`, the default production image backend and must preserve
accepted behavior behind that boundary (new work now defaults to managed Forge, section 7.2.1). Per-stage backend composition and ComfyUI-centric image
execution remain possible future options, but neither is part of the first
backend-neutralization PR.

## 2. Canonical runtime

The single production path is:

`Intent Surface -> Typed Intent DTO -> Compiler -> NJR -> JobService -> Queue -> PipelineRunner.run_njr -> Typed Stage Handler -> Artifacts -> History/Learning/Diagnostics`

Preserved invariants:

- all fresh execution is submitted to the queue;
- `Run Now` means enqueue with immediate-start policy, not direct execution;
- `NormalizedJobRecord` (NJR) is the only public executable envelope;
- `PipelineRunner.run_njr(...)` is the only public production runner entry;
- StableNew owns orchestration, persistence, artifacts, history, and diagnostics;
- a backend executes a typed request and does not define a parallel job model;
- replay and retry re-enter the same NJR/queue/runner path;
- GUI code captures intent and presents projections; it does not build backend
  payloads, write queue state, or invoke the runner.

`DIRECT`, alternate runner entrypoints, raw workflow dictionaries as public
contracts, and live legacy fallbacks are forbidden.

## 3. Intent and compiler boundary

An intent surface owns user-facing draft data only. Active source kinds are:

- `prompt_pack`
- `image_edit`
- `reprocess`
- `history_replay`
- `learning`
- `video_workflow`
- `cli`
- `training`

Each surface has a typed intent DTO and a compiler. A compiler validates intent,
resolves defaults and model references, expands deterministic variants, and
emits one or more NJRs. A compiler may call shared normalization services, but
it must not enqueue or execute work itself.

The old pack-shaped `PipelineRunRequest` is not the generic application
submission contract and was removed by `PR-MVP-030`. `JobService.submit_njrs`
accepts complete NJRs plus the small `SubmissionPolicy` (priority and optional
immediate-start preference). A multi-NJR call is admitted all-or-none:
`JobRepository.record_job_submissions` commits the whole batch in one SQLite
transaction, `JobQueue.submit_many` then projects every new job as runnable in one
step, and only afterwards are submitted/queue-updated events emitted and the runner
started. An admission failure leaves none of the batch durable, runnable or announced.
Runner startup errors after admission are logged separately; admitted job identities
are returned and their durable state is retained, without an automatic startup retry.
`JobQueue` serializes each admission's durable commit and runnable projection together,
so concurrent submissions retain the repository's FIFO order. Queue operations that
rewrite the complete durable order (move up/down/front/back) use the same admission
boundary, so an order is never derived from a projection that lags committed rows.
Repository observers may read the queue during admission; the projection lock is held
only for the projection step.

### 3.1 Single assembly boundary (P4-2)

`src/pipeline/njr_compiler.py` is the only module that assembles a `NormalizedJobRecord`
(`compile_njr`) or gives an existing one a new identity (`derive_njr`). The record's own read
path (`NormalizedJobRecord.from_dict` and `migrate_legacy_njr`) is the only other constructor.
Source planners keep cardinality and source-specific preparation (CLI, Pipeline tab, PromptPack,
reprocess and video, Learning, training, history and sequence replay) and hand the core one
envelope-shaped `NjrDraft` per record; the core is not a configuration IR, takes no service,
registry handle or configuration manager, calls only neutral seams, and names no model family.

A draft declares how far its values were prepared, in one of three policy states:

| `PolicyState` | Meaning | Used by |
|---|---|---|
| `RAW` | A merged image configuration. The core runs effective-config preparation, the model compile policy, the stage-conditional ADetailer step, backend-option normalization and intent canonicalization once, in a fixed order. | Pipeline tab |
| `EFFECTIVE` | The planner already ran the shared steps it runs today, in its own order; the core only assembles. | CLI, PromptPack, reprocess family (Review, Photo Optimize, edits, native SVD, Comfy Video Workflow, sequences, Movie Clips), training, ordinary Learning, non-txt2img Learning variants |
| `FROZEN` | Values come from a validated frozen snapshot. The core never transforms them and verifies that the declared values are reproduced. | Learning arms (Model Comparison, Two-Axis Grid, Prompt x Model Matrix) |

A draft also lists, in order, the post-construction checks its route runs (`CompileCheck`:
exact-profile NJR admission, operation compatibility, retired execution), so each route keeps
its own refusal order and timing. A derivation (`NjrDerivation`) carries a new `job_id` and any
of source, workload, stages and provenance over a parent; replay, Regenerate with Changes,
checkpoint resume and sequence resume use it, with `history_lineage` for the parent link.

`tests/system/test_njr_construction_guard.py` fails when a construction or a
`replace(..., job_id=...)` re-identification appears outside this module and a short, commented
list of exact files, or when a model-family name appears here. Known and deliberate: PromptPack
applies the model compile policy once per configuration shape (nested per prepared prompt, flat
per record), so "once per record" does not hold for that route; unifying the two applications
is an open design decision recorded in `docs/archive/work_packages/P4-2_unified_njr_compiler_migration.md`.

## 4. NormalizedJobRecord

### 4.1 Responsibility

NJR answers: **what immutable work was authorized?** It does not answer: **what
happened while that work ran?**

The v2.6 MVP NJR core contains:

| Field | Contract |
|---|---|
| `schema_version` | Explicit NJR schema version |
| `job_id` | Stable unique execution identity |
| `workload_kind` | `image`, `video`, or `training` |
| `source` | Typed source descriptor |
| `workload` | Typed, immutable workload execution specification |
| `stages` | Ordered, validated stage descriptions |
| `output_plan` | Stable output naming/routing intent, not produced paths |
| `provenance` | Reproducibility inputs, versions, seeds, and parent lineage |

The source descriptor contains:

- `kind` from the supported source-kind set;
- optional `id` and `revision` appropriate to that kind;
- optional parent job/artifact references.

`source.id` is required when `source.kind == "prompt_pack"`. It is not required
for unrelated source kinds. A generic `prompt_pack_id` requirement is forbidden.

### 4.2 Immutability and serialization

An NJR is immutable after submission. Changes create a new NJR with explicit
lineage. Serialization must round-trip every core and workload-specific field;
silent omission is a contract failure. Schema upgrades are explicit, tested,
and one-way at the repository boundary.

The existing workload-level `backend_options` field is the approved carrier for
backend-specific immutable execution selection. PR-IMG-100 must not add a new
top-level NJR field solely to select an image backend unless implementation
evidence proves the existing contract insufficient and Rob explicitly approves
that architecture change.

### 4.3 State that is not NJR

The following are mutable runtime facts and belong to queue/history execution
records, not NJR:

- status and progress;
- created, queued, started, finished, and updated timestamps;
- retry count and retry policy state;
- errors and cancellation state;
- produced output paths, thumbnails, and result summaries;
- worker/runtime ownership and transient diagnostics.

### 4.4 Global prompt intent

Global Positive/Negative text and enablement are run intent, frozen at
Preview/compilation and carried in the NJR (`global_positive_prompt`,
`global_negative_prompt`, `pipeline.apply_global_positive_txt2img`, and the
stage-consistent `apply_global_negative_*` flags, with
`global_prompt_policy_source = frozen_njr`).

- The visible checkbox and text drive work compiled now; Save persists only the
  cross-session default through ConfigManager. Saved text lives in the per-user
  `GlobalPrompts` directory (`%LOCALAPPDATA%\StableNew\GlobalPrompts` on Windows,
  `STABLENEW_GLOBAL_PROMPT_DIR` override; never the repository `presets`
  directory), and the enabled flags remain settings state. Defaults with nothing
  saved: Positive off and empty, Negative on with the code-defined default text.
- PromptPack, generic/manual and Learning compilation overlay the current
  policy onto the compiled config (Add-to-Job snapshots do not own it); Learning
  freezes it once into the experiment snapshot inherited by every variant.
- The executor applies the frozen terms and does not read GUI state or the mutable
  GlobalPrompts files for modern NJRs. Replay reuses the parent's frozen policy.
- Historical NJRs without frozen policy use an explicit
  `legacy_runtime_fallback`; replay of those is not bit-identical.

### 4.5 Learning LoRA-strength evidence

A `LoRA Strength` variant is compiled into the NJR's executable positive prompt
(`src/learning/lora_variant.py`): the selected LoRA's token is replaced by exactly
one `<lora:name:weight>` (none at 0.0), unrelated LoRAs are untouched, and the
result is validated before batch admission. `lora_override` is descriptive only.
At completion the executed `final_prompt` readback must show the requested weight
and the same backend launch profile as the first variant; otherwise the variant
is uncontrolled (`lora_strength_mismatch`, `lora_readback_unavailable`,
`backend_restart_boundary`) and, together with the seed check, is excluded from
recommendations. Historical LoRA-strength ratings lacking that proof are
non-evidentiary at read time.

## 5. Queue, repository, and history

`JobRepository` is the single persistence boundary for jobs and execution
records. Its canonical MVP backend is SQLite.

- Queue is a projection of repository records in runnable states.
- History is a projection of terminal execution records.
- The GUI observes application-level projections; it does not read persistence
  files directly.
- Repository transactions own lifecycle transitions and durable results.
- Queue workers operate in the StableNew process: one slot, or two with the setting in section 5.2.
- Application shutdown fences queue admission first: `JobQueue.fence_dispatch()` is checked under the lock that makes a
  claim atomic with its durable transition, so no QUEUED job can newly acquire RUNNING ownership afterwards. The fence is
  process-lifetime (never persisted); pending jobs stay durably QUEUED and resume under the startup auto-run policy.
- The shared `JobRepository` is closed only after every queue worker has definitively quiesced
  (`SingleNodeJobRunner.is_quiescent()`); a worker that cannot quiesce within the bound is reported and the repository
  is left open rather than closed underneath it.

On process restart, persisted `QUEUED` work remains runnable with its durable
queue order. Persisted `RUNNING` work has an execution-outcome ambiguity because
the process may have exited after dispatch; it must never be automatically
requeued or replayed. StableNew records that old execution as terminal
action-required `FAILED` history with the structured
`INTERRUPTED_RESTART_ACTION_REQUIRED` reason, preserving available immutable NJR,
lineage, timestamps, execution evidence, results, and artifact references.
`FAILED` is the existing lifecycle encoding and does not prove backend
generation failed. The GUI/history renders this repository projection as
`Interrupted` and exposes only explicit recovery actions. Explicit Replay
creates a new immutable NJR/job identity with parent lineage; the old record is
not converted back to ordinary queued work. Portable artifact provenance,
sidecars, and GUI state remain evidence or presentation, never lifecycle
authority.

Existing JSON/JSONL state is migration input only. The migration is backup-first,
offline, idempotent, and conflict-reporting. There is no live JSON fallback after
cutover. Legacy files remain untouched until import validation succeeds, then
are retained as recoverable backups according to the migration runbook.

### 5.1 Named worker per job: this PC, or the approved Mac (off by default)

**Worker (FARM-1A; owner approved, 24 December 2026).** Each job runs on one
named worker. A job that names none is this PC's: same claim, same NJR
fingerprint. A Mac job freezes a versioned `worker_choice` beside its consent;
both hold the job id. A Mac job from before it has the consent only and still
counts. The video pilot and the picture route may both be registered
(`JobQueue.serial_routes`, a lookup and no scheduler); each needs its own switch
and approval, and registering contacts nothing. The job's choice picks the route
for the send, the stored attempt picks it for every read. Windows stays sole
owner of queue, SQLite, History and final media, with **one job per worker, and
one in total** unless section 5.2 is switched on. No automatic choice or new
machine. The database refuses a second running row for one worker (both Mac
routes are one worker; an unreadable row counts for both). One in total is the
queue's rule.

A Mac job never falls back to this PC. Off, unapproved or unsuitable: refused at
Queue with the reason. Route off or approval changed after Queue or a restart:
held before the claim. An unreadable choice runs nowhere. A copy or replay is
refused and must be confirmed again. A Mac that cannot be reached before the send
puts the job back to waiting: nothing was sent, other jobs pass it, and it is
tried again after 30 s, doubling to 10 minutes. A Mac that answers but is not
ready fails the job, with nothing sent.

**Recovery and cancel contract.** The parts marked *not built* are rules for
FARM-6 and MAC-HOLD-LEFT, not behaviour of today.

- Built: intent is durable before the one send. An unknown outcome stays unknown
  and holds the slot over close and restart; only reads follow. The owner's
  confirmed release ends the attempt as `released` with a failed job, and a
  released attempt can never publish. Cancel removes a waiting Mac job; it cannot
  recall a sent one. While each computer has a job (section 5.2) it also ends a
  claimed one without a send mark, in one transaction the send mark cannot pass,
  and for a sent one the PC stops looking; the job stays open.
- *Not built*, cancel of a sent job: the cancel is stored first, then one
  interrupt goes to this attempt's prompt only. Until the Mac confirms, the job
  reads "cancel not confirmed" and holds the slot.
- Built, reports only: an attempt that has not moved for 30 minutes or is open for
  2 hours (`src/queue/mac_hold_watch.py`) is named in the hold line, the log and
  the phone's "job trouble" alert. *Not built*: "release and replay as a new job",
  with a warning that the Mac may make the result twice.
- Built, forced release: an attempt record that cannot be read holds the slot until
  the owner answers a second question, on the PC or the phone. The job fails, its
  old record stays in the result, and it is never sent again.

The first serial Mac pilot was approved on 2026-12-19. Only a prepared synthetic image and registered request may eventually
leave Windows; only the exact receipt and frames return as results. On
2026-12-21 Rob approved the offline design for an operator-managed private
SSH forward to Mac loopback. Configuration, live access, qualification and
activation remain separate.

The foundation is an additive, versioned `serial_attempt` in existing job
execution metadata. Its immutable identity binds job, attempt, target alias,
NJR fingerprint, prepared-input and request digests. A revision fence guards
writes in the repository transaction. Dispatch intent is durable before any
submission; unknown outcomes never return to dispatch. Acknowledgement
pins the prompt ID. Pending attempts retain their worker's slot across close and
restart; generic lifecycle writes cannot requeue, cancel or publish them.
Recovery preserves their RUNNING row before ordinary interrupted-job recovery.
Receipt reads use the same authorized target and acknowledgement, never submit.
Completion requires trusted validated publication evidence and commits attempt,
result and History together; repeated completion does not rewrite History.
No new table, job status, scheduler, endpoint, credential or process authority.

`SerialAttemptService` and `SerialMacLink` require explicit construction and
opt-in. Only a confirmed PC summary can admit a Mac job: the fixed synthetic clip,
or one picture whose exact request can be built.
Queue accepts the displayed warnings and freezes the target and approval digest.
The existing worker enters `run_njr` before local runtime preparation. Only
the winner of the durable intent transition can send the verified graph and
synthetic bytes once. A complete matching acknowledgement pins the prompt.
The worker reads bounded receipts and frames and uses the Windows collector.
Startup and explicit recheck are read-only toward the Mac. Pending work fences
older writable opens through the existing repository version check. Ordinary
jobs stay local. No credentials or process control.

150H adds `MacSshForward` (`src/video/mac_ssh_forward.py`): one Windows OpenSSH
process per connector with a pinned single-key known_hosts file, one dedicated
key, BatchMode, no agent, password or config, and one loopback forward to
ComfyUI. It starts the stdlib helper `tools/mac_node/stablenew_mac_node.py`,
the pinned sampler (its file digest is `sampler_sha256`). Model hashes come
from a helper cache keyed by path, size, mtime, inode and small content samples
(no device number: macOS renumbers volumes at a restart). Any drop, timeout,
oversize or truncation ends that connector: no reconnect, at most one submit.
The key line forces that one helper command.

150I adds `MacPilotDesk`, off by default: off builds no connector and contacts
nothing. Every dispatch gets one fresh connector and every later read pass
another, always closed; only a dispatch submits. Approval values cannot change
while a Mac job is queued or open. A confirmed owner release ends any
unfinished attempt as `released` with a failed job, in one fenced transaction;
it never contacts the Mac, resends or requeues. "Check again" is one more
read pass on the queue worker. The phone's Queue tab offers the same two.

The trusted connector must attest the actual channel, strict SSH host-key pin,
both loopback sockets and exact Mac target independently of response data.
Recheck the MPS runtime build and launch, loader file hashes and required
`object_info` ports and choices against approved pins on each exchange. A
Windows monotonic window covers the oldest sample through response close
(five seconds in the offline adapter). No cached readiness or host reservation.

Capacity authority is a separately pinned, operator-controlled Mac sampler
on that authenticated channel, outside Comfy. Require current macOS kernel
memory pressure to be normal and conservative available unified bytes
([Mach free pages](https://github.com/apple-oss-distributions/xnu/blob/main/osfmk/mach/vm_statistics.h#L134-L155)
excluding speculative pages, times host page size, after
the operator reserve) to meet the explicitly approved minimum. Require idle
render and inference workloads. These capacity checks gate dispatch only:
receipt and frame reads start no work, so they keep every identity, runtime,
node, model and sampler pin but need no headroom or idle Mac. Unknown counters, stale evidence, channel
drift or disconnect hold the attempt. Windows RAM, CUDA and nominal Mac
capacity cannot substitute. No real pins or limits ship here.
See the [MacBook handoff](work_packages/MACBOOK_handoff.md).

### 5.2 One slot per worker (default off)

Owner approved, 24 December 2026: staged two-worker work, off by default. The
setting can be switched on since FARM-2C-3 (a text in `NOT_READY` refuses it
again); its first use is a watched pilot with the owner's own yes.

- A worker is a computer that renders; `local` is this PC. A slot is a worker's
  one place for a running job. Routes to the same computer share its slot.
- `JobService`, `JobQueue`, the repository and History stay single. A slot is a
  thread of the one runner, not a queue.
- `claim_next_job` is the only claim path: at most one RUNNING row per worker,
  and one in total while the setting is off.
- A slot takes the first eligible job frozen for its worker, in stored order. No
  job is moved to another worker.
- Holds for this PC's engines, models and graphics card act on `local` only.
  Pause, the update hold and the shutdown fence act on every slot. An open
  external attempt holds its own worker's slot.
- Cancel names a job; the main Stop means the job of this PC. Closing the application re-queues the `local` job and
  leaves a dispatched attempt for reconciliation.
- Automatic choice of a worker is not part of this decision.

## 6. Runner and stage execution

`PipelineRunner.run_njr(...)` validates the envelope, creates a run plan, and
delegates to typed internal handlers. One public entrypoint does not require one
monolithic implementation.

Permitted internal handlers include image, video, and training handlers. They:

- receive typed input derived from NJR;
- report progress and results through runner-owned callbacks/contracts;
- return canonical artifact/result descriptions;
- do not mutate the NJR;
- do not own queue state or history persistence;
- do not accept GUI objects or source-authoring DTOs.

Backend/runtime adapters may contain backend-specific payloads, model controls,
process/lifecycle logic, progress integrations, and result translation. Those
backend details must not become the public StableNew runner contract.

Section 5.2 is the only approved form of work on a second machine. A child
runtime host, daemon, distributed scheduler, further worker or automatic
placement requires a new architecture decision.

## 7. Image execution and PromptPack

PromptPack is the primary authored image source, not the identity of every job.
Its canonical storage is one versioned JSON document containing prompts,
negative prompts, authoring metadata, matrix definitions, and defaults.
The current native PromptPack schema version is `1`; `pack_data` owns authored
prompt and Matrix data, while `preset_data` owns saved generation defaults.
Native discovery, validation, deterministic atomic save, flattened interchange,
and offline pair migration are owned by `src/promptpacks/storage.py`.

TXT and TSV are import/export interchange formats only. They are not paired
runtime authorities and are never consulted after NJR construction. Migration
from legacy paired files must report conflicts instead of silently choosing one
side.

The canonical still-image stage order is:

`txt2img -> optional img2img/refine -> optional adetailer -> optional upscale`

Only stages implemented and covered by the MVP golden path may be advertised as
MVP-supported.

WebUI ownership is explicit. **MANAGED WebUI:** StableNew may control lifecycle
only when `WebUIProcessManager` owns and tracks the process it launched.
**EXTERNAL WebUI:** StableNew may connect and use API, progress, and interrupt,
but must not infer process ownership from endpoint, PID, or port health and must
never automatically adopt, terminate, restart, or launch a second process as
recovery. Ambiguous generation after a dispatched POST is never automatically
replayed. Working-directory, executable-name, command-line, and orphan/reparented
process heuristics are also not ownership proof. The same rule applies to
secondary managed runtimes such as ComfyUI: only the manager that launched the
current process/session may terminate it or its proven descendants.

The existing WebUI outage coordinator confirms typed endpoint-loss evidence with a fresh configured-endpoint
probe and holds WebUI-dependent queue claims. Retained current-launch ownership permits recovery after an
owned child exits; process liveness is never a substitute for ownership. One incident shares one bounded
recovery budget, including executor recovery already attempted. Release requires fresh readiness and matching
runtime identity. An unknown dispatched outcome is terminal/action-required; a whole job can return to QUEUED
only when no earlier output or stage checkpoint proves execution (both current `phase="exit"` and historical
`event="exit"` records count). GUI health observation runs off Tk and projects this same coordinator, without
an independent automatic restart watchdog. See
`docs/Subsystems/Runtime/PR-QUEUE-WEBUI-172_Dead_Forge_Endpoint_Cascade_Repair.md`.

### 7.1 Current v2.6 implementation

The first accepted production still-image path is A1111/WebUI-centric (managed Forge is the new-work default since
`PR-IMG-FORGE-120`, section 7.2.1). A1111-specific
payload construction, checkpoint/VAE synchronization, extension semantics,
progress, cancellation, stall handling, and managed/external runtime ownership
remain accepted production behavior, now behind the implemented image backend
boundary on `main`.

### 7.2 Implemented post-v2.6 boundary — PR-IMG-100

The selected course of action is **one typed image backend per image NJR**.
Backend selection is immutable authorized workload state under the existing
`backend_options` layer. Newly compiled image NJRs must explicitly record the
selected image backend after PR-IMG-100; historical v2.6 image NJRs with no
explicit image backend resolve deterministically to the A1111 backend through
one bounded compatibility rule.

The first backend remains `a1111_webui` and supports the existing accepted image
stages. PR-IMG-100 introduces a StableNew-owned image backend capability/request/
result/interface/registry boundary below `PipelineRunner.run_njr` and wraps the
existing A1111 executor/client behavior rather than rewriting it.

The implemented modules are `src/image_backends/image_backend_types.py`,
`src/image_backends/image_backend_registry.py`, and
`src/image_backends/a1111_webui_backend.py`. A1111 payload/config translation is
adapter-private; the runner sends a neutral request. New image build paths
normalize an explicit backend identity (originally `a1111_webui`; now the configured new-work default, section
7.2.1), while historical missing or blank
identity resolves once to A1111 without mutating persisted NJRs. The legacy
`AppController.run_txt2img_once` event shim now submits through the canonical
queue path and no longer calls a direct runner shortcut.

### 7.2.1 Current default — PR-IMG-FORGE-120

Two durable image backends, `a1111_webui` and `forge_webui`, sit behind the one-backend-per-image-NJR boundary and share
ONE WebUI-family runtime slot (one configured endpoint, one `WebUIProcessManager`). **New work defaults to
`forge_webui`** (`NEW_IMAGE_BACKEND_DEFAULT_ID`) when `webui_runtime_identity` is unset; an explicit `a1111_webui` is the
supported rollback. The historical compatibility rule is unchanged and deliberately separate: a persisted image NJR with
no backend identity resolves to `a1111_webui` (`LEGACY_MISSING_IMAGE_BACKEND_ID`) and is never reinterpreted or mutated;
replay clones the persisted record. An unrecognized or unreadable backend configuration fails closed; there is no
fallback between the backends and no dynamic per-job runtime switching (a mismatched job is refused before dispatch by the
runtime identity guard). The default Forge runtime is the canonical managed install described by
`config/managed_forge_runtime.json`, whose launch profile has one authority, `src/utils/managed_forge_runtime.py`. The
default endpoint is identity-aware (Forge `127.0.0.1:7871`, A1111 `127.0.0.1:7860`). Installation stays an explicit operator
action and external runtimes are never adopted, killed or restarted. Backend capabilities are typed on the adapter
(`ImageBackendCapabilities`): Forge declares no Hypernetwork support, so such work is refused before dispatch and the
UI does not present it, while the A1111 backend keeps it.

The `diffusers` image backend (PR-IMG-120) may host multiple model families.
Ideogram 4 NF4 is its first, selected by an exact immutable profile and run in a
contained child per job; Ideogram is a model family, not the public backend
architecture. Backend/runtime, model family,
and model identity must remain separate concepts.

The `comfyui` image backend (PR-IMG-COMFY-100) runs frozen still-image graphs on
StableNew's own managed ComfyUI. Its first family is Qwen-Image 2.1 (base and
Turbo int8 profiles, `txt2img` only, one image per NJR). It leases the GPU through
`prepare_for("comfy")`, uses only a ComfyUI that StableNew launched and owns,
dispatches one prompt per job (never replayed) and releases the owned runtime
after each job. Comfy's queue and history stay private to the adapter, and its
graph catalog is separate from the video workflow registry.

An image NJR whose selected backend does not support every requested image stage
must fail deterministically before backend dispatch. The first backend-neutral
implementation does **not** silently fall back to A1111 per stage.

Per-stage backend composition (COA C) is deferred. It may later support explicit
cross-backend chains, but requires its own acceptance contract for artifact
handoff, capability negotiation, resource lifecycle, replay, and provenance.
ComfyUI-centric image execution (COA D) is also deferred. ComfyUI may later be
an image execution backend, but it may not replace StableNew's compiler, NJR,
queue, runner, artifact, history, replay, cancellation, or process authorities.

The binding PR-IMG-100 acceptance contract is
`docs/Subsystems/Image/PR-IMG-100_Backend-Neutral_Image_Execution.md`.

## 8. Video execution

Video uses the same outer path and NJR lifecycle as image work. Video-specific
intent and execution types are legitimate typed boundaries, not NJR substitutes.

The production video backends are **native Stable Video Diffusion XT (SVD XT)** and the
Comfy workflows the catalog marks `approved` (owner decision D2, 2026-10-20; today only
Wan2.2 TI2V-5B 1.2.0). The SVD model is not bundled. Setup must provide:

- an explicit download/install path;
- license and usage notice;
- capability and model preflight;
- memory-conscious defaults, offload, and chunking appropriate for a 12 GB GPU;
- a deterministic smoke workflow and actionable failure messages.

Comfy workflows that are not `approved`, LTX, multi-shot sequencing, stitching, and
secondary-motion systems are post-MVP. Existing code for them may remain quarantined during
recovery but must not be on the MVP execution path or presented as MVP-ready.

Raw backend workflow JSON is private to its backend adapter. It must not leak
into NJR core, controllers, GUI state, queue records, or history as a public
StableNew contract.

Video execution is routed by an explicit, capability-checked contract (PR-VID-120): a
semantic task (`image_to_video`), semantic controls, an explicit `backend_id` and an optional
versioned workflow, carried in the immutable stage config as a `video_execution` block and resolved
by one resolver (`src/video/video_execution_resolver.py`) before any backend is called. Stage names
no longer own backend selection; they survive only as a bounded legacy bridge for historical
records. See `docs/Subsystems/Video/PR-VID-120_Neutral_Video_Execution_Contract.md`.

Workflow governance has three states: `approved` runs normally, `experimental` runs only when the job's
immutable `video_execution.experimental_opt_in` is true (never a global switch), and `disabled` never runs.
A workflow may declare an observe-only resource-readiness policy that is checked before dispatch and never
stops, adopts or restarts any process. See `docs/Subsystems/Video/PR-VID-130_Wan22_Experimental_Vertical_Slice.md`.

Image and video backend registries remain separate unless later evidence proves
a shared runtime abstraction is materially simpler without weakening typed
image/video contracts. PR-IMG-100 must not create a premature universal backend
registry merely because video already uses typed backend adapters.

Before dispatching generation, the A1111, Comfy and native-SVD backends each ask one narrow,
StableNew-owned coordinator (`RuntimeTransitionCoordinator.prepare_for`,
`src/services/runtime_transition_service.py`) to release conflicting GPU-heavy residency that
StableNew itself owns (PR-RUNTIME-100). It is not a second process manager or lifecycle authority:
`WebUIProcessManager`, `ComfyProcessManager` and `SVDService` remain the sole owners of their own
release/start operations. A configured live or occupied A1111/Comfy endpoint without a live
StableNew-owned handle is externally observed, never adopted, stopped or restarted, and blocks the
conflicting job with operator guidance instead. Nothing is
restarted after a job; the next job's own backend acquires what it needs as before. See
`docs/Subsystems/Runtime/PR-RUNTIME-100_Owned_Runtime_Transition_Policy.md`.

## 9. Training execution

Training is a valid typed NJR workload and may delegate to a runner-owned local
subprocess. External trainer tools do not define queue records or public job
models. Training is not an MVP release gate unless the active roadmap is amended
by the owner.

## 10. Artifacts, replay, and learning

Artifacts carry stable job identity, workload kind, stage identity, source
provenance, model/config fingerprints, seeds where applicable, and parentage.
Produced paths and mutable inspection state live in execution results.

Photo Optimize sidecars own photo draft settings, archive visibility and copies of
canonical job artifacts, never job lifecycle state. Each selected photo retains its
own effective stages, decoded Auto geometry or explicit Custom dimensions, model,
VAE and configuration. A Photo Optimize service partitions intent by stage plan and
delegates grouping/NJR construction to the existing `ReprocessJobBuilder`; all NJRs
cross one whole-request `submit_reprocess_njrs` preflight and `JobService` admission.
`WorkspacePaths` places managed photo files at
`<configured output root>/PhotoOptimize/workspace`. Output-run discovery, recursive
artifact scanning and rebalancing exclude this workspace. Legacy migration copies
and verifies assets without deleting originals or rewriting queued NJRs/history;
only current managed paths are redirected after a complete copy. Archive controls
change photo visibility without deleting source files or canonical history.

Replay creates or hydrates a valid NJR, records parent lineage, and submits it
through `JobService`. Learning consumes canonical artifacts and history; it does
not modify PromptPacks or NJRs in place.

Designed Learning experiments are image-stage intent that freeze an effective
preview baseline before admission. Their durable experiment ID, variant ID, and
frozen executed configuration travel through ordinary immutable NJRs and rating
records. The experiment planner compiles all variants before exactly one normal
`JobService.submit_njrs` call; SQLite queue/history retain the only lifecycle
authority for each independent job. Controlled experiment ratings are causal
only for the deliberately varied field. Review/curation is observational/manual
evidence; incomplete historical rows remain readable but are excluded from
recommendation inference.

The requested seed is frozen before NJR admission; actual backend seed vectors
are established from the first successful variant and must match subsequently
before ratings count as controlled evidence. Ordinary PromptPack experiments inspect
canonical Matrix tokens in the selected row, resolve only referenced slots, and
freeze the first canonical combination without mutating or fanning out the pack;
pack Matrix configuration is recorded as unused when the row references no
tokens. Explicit Prompt Slot experiments instead freeze operator-selected fixed slot values
and one ordered text alternative at a time through the same canonical token/intent machinery.
They materialize ordinary Learning NJRs and require observed execution prompt proof for
controlled conclusions; their text ratings cannot become executable-setting recommendations
or generation profiles. Learning-only filenames are
bounded presentation labels with source, row, model, timestamp, variant, and
sample identity.

Editable Designed Experiment Working Draft state belongs to existing UI/session
persistence. `LearningExperimentStore` remains the single durable experiment
store, and default library admission begins only after at least one immutable
experiment job successfully crosses queue admission. The same entry then tracks
execution and sample review. Experiment conclusions derive from persisted sample
ratings and controlled-validity evidence; unsaved drafts and uncontrolled seed
comparisons cannot produce a causal winner.

Scanner-owned discovered groups are explicitly classified and project total,
available, and missing artifacts. Done and Dismiss are distinct durable statuses
that remain suppressed during ordinary rescans and rebuilds until explicitly
restored. Missing-reference cleanup may remove scanner or explicitly confirmed
legacy references, but it never deletes artifact/manifest files or touches
controlled and imported worksets. Staged Curation may project
RecommendationEngine evidence for one selected candidate and target stage;
confirmation applies an allowlisted patch only to the isolated derived-job config
before the existing compiler/NJR/JobService path. It does not mutate Pipeline
cards, PromptPacks, source artifacts, original NJRs, or historical experiments.

Learning resource-backed variables consume the live `AppStateV2.resources`
projection through one Learning-owned accessor; Learning does not query WebUI
independently or create a second resource authority. Learning output grouping is
scoped by durable experiment identity while human-readable folder and artifact
labels remain bounded presentation text. The experiment review workspace is a
projection over canonical variant/image references and ratings, not a second
history or artifact store.

### Local asset identity versus live WebUI resources

`src.assets.AssetRegistry` is the single offline local-file identity boundary
for supported A1111-compatible assets. SHA-256 identifies content; paths and
filenames are locations/aliases. Its user-local cache is an optimization, not
an authority, and it never contacts A1111 or mutates an NJR. The independent
`WebUIResourceService` remains the read-only projection of what a running
A1111 exposes. Local existence and runtime availability must not be conflated.

Safetensors-header metadata is content evidence and stays associated with
SHA-256 identity. Local `.civitai.info` sidecars are location-scoped
enrichment: a sidecar belongs to the one file location it was read from, not
to the shared content identity, so identical bytes at two locations with
disagreeing sidecars remain two distinct pieces of evidence rather than one
collapsed value. `src.assets.compatibility` derives a conservative,
observational `CompatibilityProfile` (a narrow model family plus its exact
provenance, or an explicit `unknown`/`conflicting` state) from that embedded
and sidecar evidence; it is factual evidence only, never a recommendation,
ranking, or compatibility-enforcement authority.

A backend-neutral image boundary does not create a new artifact or history
authority. Backend results must normalize into the existing canonical artifact
and execution-result contracts. Backend identity/model-family information may be
persisted as authorized workload/provenance and backend result metadata, but it
must not become a second lifecycle database.

Native-SVD MP4 artifacts carry embedded portable provenance under
`stablenew.video-provenance.v2.6`. It preserves, when available, the video
artifact and job identity, complete SVD execution/configuration/result and
actual preprocess/postprocess provenance, source-content identity and verified
StableNew source-generation provenance, current NJR and parent lineage, and
payload/media-stream verification hashes. Embedded provenance is immutable
artifact audit/recovery evidence, not queue or mutable lifecycle authority and
not a second history database. SQLite remains the live
queue/repository/history authority; filesystem paths are references, not
durable identity. Portable metadata does not authorize replay or automatically
restore history, and metadata survival is not guaranteed after third-party
transcoding or stripping.

## 11. Application and GUI ownership

Application services coordinate compilers, repository operations, queue policy,
and runner lifecycle. Controllers remain thin adapters between GUI events and
application services. GUI state may cache display projections but may not become
a second source of execution truth.

Shared presentation policy is independent of the Tk host: content visibility
lives in `src/state/content_visibility.py`, Review workflow policy and its data
contracts in `src/review/workflow_adapter.py`, and configuration projection in
`src/gui_v2/adapters/config_adapter_v26.py` against `ConfigProjectionState`.
These modules import no Tk-owned GUI modules; the config adapter projects the
existing draft-state owner and delegates config-layer semantics to the pipeline
contract. Rendering, dialogs and event handling remain in `src/gui/`.

The MVP remains a single-process desktop application. Threaded work must marshal
UI changes onto the GUI thread and expose bounded cancellation/error behavior.

AI Assist runs before Intent as an operator-invoked authoring service. The application-scoped service owns
single-flight admission, provider selection, cancellation, deterministic validation and provenance. Local requests
may spawn a pinned, CPU-only llama.cpp child under the existing strict-offline and D10 controls. Approved Remote
Preview defaults to CT 110 through the operator-managed SSH forward. It may overlap desktop generation. Only a
confirmed CT 110 disconnect before dispatch permits gated local fallback. The offline Mac pilot uses the same
service for one consented synthetic text fixture. No production connector is installed. A trusted connector must
reserve the Mac against rendering and bind the actual dispatch channel to the approved profile, including the SSH
peer, listener, launch, build and model. After possible dispatch even a cancellation requires newer idle proof.
Neither worker has queue or generation authority. See [AI Assist](Subsystems/AiAssist/AI_ASSIST.md#14-remote-preview-and-provider-policy-pr-ai-remote-310).


The Windows Operator Site phone connector is an opt-in, application-owned HTTPS
client. Sites supplies the signed-in browser identity or admits the backend with
its Site-wide service credential. The Worker requires a separate enrolled host
credential on the connector routes and signed-in visitor identity everywhere
else. A phone grant binds one Site owner and one browser cookie to browse access and
separate rating, native Review and queue submission permissions. Device enrollment
has a 30-day absolute limit. The eight-hour browser inactivity lease is bound to the
enrolled connector process instance. Presence expires within 30 seconds of its last
heartbeat. An explicit browser reconnect under the same valid grant authorizes a
fresh lease after expiry or process replacement. Windows stores the host and Site
credentials and approved folder identity in current-user DPAPI. Connector and hosted
relay use existing native output readers and rating writers. Opt-in phone queue
operations use the frozen native Preview, JobService and native receipt path.

The phone connector checks the authenticated Worker version and capabilities before enrollment,
restored presence, and credential replacement. Its versioned mutation URLs are rejected by v25.
The v2 Worker also verifies the route and version header, and v2 browser authorization can bind
only to v2 connector presence. A temporary refusal preserves saved enrollment and fences native
calls. In the browser, desktop, hosted viewer and phone events update only their owning connection
and selection generation. A pending receipt can be reconciled only under the owning authorization;
the native queue and repository still resolve admission. See the
[Operator Site runbook](runbooks/stablenew_operator_site.md)

Approved design, partly built (owner decisions D1–D9, 2026-11-25; the gateway service of RG-110, the PC sync worker of
RG-120 and the Immich upload of RG-130 exist, phone actions do not, nothing is deployed): a self-hosted **phone review gateway** replaces
the hosted relay for phone review. It is a separate deployable (`services/review_gateway/`) in its own Proxmox
container with no GPU, reached by the phone only over Tailscale. It is a projection and outbox, never an authority. The
PC syncs to it outbound only: a sync worker publishes items from the Output Library index by library id and SHA-256, and
pulls Keep, Delete, Favorite and later action requests, which it validates and applies through the native review,
archive and `PhoneQueueAdmission` → `JobService.submit_njrs` paths. The gateway uploads keepers to Immich. A later
touch-up lane (D8) dispatches compiled jobs from the one queue to Forge on the AI worker through the PC's SSH forward;
it changes queue concurrency and needs owner approval of the amended invariant text first. Contract, decisions and
security controls: [RG-100](work_packages/RG-100_phone_review_gateway.md); sync payloads:
[`stablenew.review-gateway-sync.v1`](schemas/stablenew.review-gateway-sync.v1.json). As built:
[Review Gateway](Subsystems/ReviewGateway/REVIEW_GATEWAY.md).

The queue stack is constructed in one place: `src/app/runtime_stack.py` builds the
`JobRepository`, `JobQueue`, `SingleNodeJobRunner` and `JobService`, called from
`JobExecutionController` and `PipelineController` in their existing order. The frozen
`RuntimeStack` record it returns names and verifies these identities and holds no
lifecycle, process, cancellation or pause/auto-run state. `AppController` has no second
wiring and fails closed when no service exists. The test-mode repository rule
(`PYTEST_CURRENT_TEST` selects `:memory:`) lives in `resolve_job_repository_location()`
and is temporary compatibility debt, not the target design; lifting construction into
the application bootstrap is a separate decision.

Capability-aware backend/model selection may later change what image settings a
GUI presents, but GUI surfaces may only express intent/configuration and render
projections; they may never build A1111, Diffusers, ComfyUI, or model-family
payloads directly.

## 12. Forbidden patterns

- requiring PromptPack identity for non-PromptPack jobs;
- mutable execution/result fields on NJR;
- queue and history persistence with competing authorities;
- live dual-read or dual-write migration modes;
- GUI-built prompts, normalized configs, or backend payloads;
- direct fresh runner invocation;
- runner fallback to legacy job/config dictionaries;
- using video workflow DTOs as alternate executable identities;
- image backend selection inferred from a model name when an explicit backend
  identity is required;
- implicit per-stage fallback from one image backend to another;
- model-family branches such as Ideogram/FLUX/Qwen embedded in generic runner
  orchestration instead of backend/model-family adapters;
- import-time network calls, worker startup, or repository mutation;
- untracked production modules hidden by broad `.gitignore` rules;
- reviving the failed child runtime host during MVP recovery.

## 13. Current implementation gap register

Audit date: 2026-09-13. These gaps mean the target contract is not yet fully
implemented:

| Gap | Status | Current evidence | Closing roadmap item |
|---|---|---|---|
| Repository completeness | **Closed 2026-09-05** | All imported `src/state/` modules and focused tests are tracked; the root ignore rule is anchored; a tracked-files-only worktree passed completeness, compile, import, and 42 focused tests | `PR-MVP-000` |
| NJR scope | **Closed 2026-09-07** | `NormalizedJobRecord` is a frozen eight-field value; nested JSON is recursively frozen; canonical serialization is complete; explicit legacy reads discard lifecycle and output facts; builders, replay, snapshots, services, and runner no longer mutate NJR | `PR-MVP-020` |
| Source identity | **Closed 2026-09-07** | All enabled source families emit complete NJRs; only `source.kind == "prompt_pack"` carries PromptPack identity, while replay, reprocess, learning, SVD, video, and training preserve their typed source metadata | `PR-MVP-030` |
| Submission DTO | **Closed 2026-09-07** | `JobService.submit_njrs(records, policy)` is the fresh submission boundary; the pack-shaped `PipelineRunRequest`, generic builder branch, and callback-heavy preview adapter are removed | `PR-MVP-030` |
| Persistence | **Closed 2026-09-07** | `JobRepository` transactionally owns immutable NJR snapshots and mutable lifecycle state in SQLite; queue/history are projections; conservative restart recovery preserves queued work and records ambiguous running work as terminal action-required history without automatic replay; the offline importer is dry-run, backup-first, idempotent, conflict-reporting, validated, and rollback-rehearsed | `PR-MVP-040` / `PR-MVP-080` |
| PromptPack format | **Closed 2026-09-08** | Versioned schema-1 JSON is the sole discovered and compiled PromptPack authority; save/reload, Matrix expansion, preview/queue, explicit TXT/TSV interchange, and backup-first semantic pair migration are covered without a live text fallback | `PR-MVP-050` |
| Test truth | **Closed 2026-09-06** | One strict pytest authority, isolated collection/smoke runners, a positive required list, and a Ruff 0.14.9 non-increasing baseline gate pass on supported interpreters | `PR-MVP-010` |
| Video scope | **Closed 2026-09-12 / ACCEPTED** | Native SVD XT is the selected and accepted MVP video backend; its queue-first path, geometry, artifacts, and replay lineage are proven | `PR-MVP-070` |
| Operator readiness | Open | Readiness projection/UI and runtime hardening are integrated; the Windows runtime/bootstrap baseline, real local native SVD XT square-source run through the public production runner, replay lineage, separate artifact generation, cancellation, real portrait `832x1216 -> 640x960` source-aware production acceptance, duration-preserving RIFE interpolation semantics with real compatibility-runtime proof, portable native-SVD MP4 provenance with isolated-copy recovery proof, and conservative interrupted-running restart recovery are accepted. Remaining open work is queue/history action-state and no-op cleanup plus final operator-facing/CI/integration closeout | `PR-MVP-080` |
| Release proof | Open | No clean-checkout, end-to-end image/video MVP acceptance record exists | `PR-MVP-090` |
| Backend-neutral image execution | **Complete / accepted / integrated** | One typed image backend per NJR is implemented with explicit identity normalization, historical A1111 compatibility, registry/capability enforcement, neutral runner requests, adapter-private A1111 translation, fake-backend queue/SQLite proof, four-stage adapter parity, and bounded real A1111 acceptance | `PR-IMG-100` |

Closing a row requires implementation evidence and tests. Updating prose alone
does not close a gap. The backend-neutral image row begins only after the v2.6
MVP/release rows are accepted and integrated.

## 14. Change control

Material architecture changes require Rob's approval, an update to this file,
and verification against repository truth. Codex determines the concrete file
scope and implementation details from the approved outcome. Compatibility
bridges must have a removal condition and may not create a second live
execution path.

The approved PR-IMG-100 architecture is defined more precisely in
`docs/Subsystems/Image/PR-IMG-100_Backend-Neutral_Image_Execution.md`. Any
implementation discovery that requires per-stage backend composition, a new NJR
core field, a new persistence authority, a new public runner, or replacement of
StableNew orchestration with ComfyUI/another runtime is a new material decision
and requires owner review before implementation.

This amendment preserves version v2.6 because it records the accepted post-release
image boundary now integrated into `main`; further backend qualification remains
an explicit product-owner decision.
