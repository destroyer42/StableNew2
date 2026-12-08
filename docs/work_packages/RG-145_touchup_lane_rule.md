# RG-145 — Touch-up lane: the amended single-machine rule (proposal for owner approval)

Status: open

Status: **proposal, not approved, not built.** Docs only. This note holds the exact replacement text for the
single-node, same-process rule in `AGENTS.md`, `docs/ARCHITECTURE_v2.6.md` and the `STATUS.md` Baseline, the
rules the touch-up lane must keep, the open owner decisions and the build plan. It edits none of those three files:
the owner approves the text first, and the first implementation slice applies it word for word.

## Objective

- **Owner outcome:** a phone **Fix face**, **Fix hands** or **Fix both** runs on the AI worker's RTX 4070 (8 GB,
  CT 110 on the Proxmox host) while the PC's GPU is busy, so it no longer waits behind desktop work. Nothing else
  about the job changes: it is compiled, admitted, recorded, cancelled and shown exactly as it is today.
- **Why now:** D8 (RG-100, 2026-11-25) approved the direction. Its dependencies are in place: RG-140's phone fixes are
  admitted at `JobPriority.HIGH` through `submit_reprocess_njrs` (`docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md`
  section 7), and N9's lock split keeps projection reads off the repository lock
  (`docs/Subsystems/Runtime/QUEUE_AND_RUNTIME.md` section 3). The stated precondition, CT 110 RAM for Forge (about
  16 GB), is met: **the owner raised CT 110 to 24 GiB (owner, 2026-12-04).**
- **In scope:** this note and one line of record in [RG-100](RG-100_phone_review_gateway.md).
- **Exclusions:** no code; no edit to `AGENTS.md`, `docs/ARCHITECTURE_v2.6.md` or `STATUS.md`; no contact with CT 110,
  Proxmox, the gateway or any running service.

## Verified start state and evidence

Repository `destroyer42/StableNew2`, branch `claude/rg145-rule` from `origin/main` at `b34dd000`, isolated worktree.
Task start 2026-12-04T06:59:16-05:00.

| Fact | Evidence |
|---|---|
| One worker thread runs one job at a time. | `src/queue/single_node_runner.py`; `QUEUE_AND_RUNTIME.md` section 5 ("At most one job runs at a time") |
| `claim_next_job` is the only claim; eligibility is decided under the queue lock by `_pop_next_eligible_locked`, which sets held entries aside without moving them. | `src/queue/job_queue.py` (`_pop_next_eligible_locked`, `claim_next_job`) |
| `cancel_running_job` already accepts a `job_id`; `pause_running_job` and the controller's cancel commands still assume one running job. | `src/queue/job_queue.py`; `src/controller/pipeline_controller_services/queue_commands.py` |
| Holds are eligibility flags decided from the frozen NJR only (`classify_job`). | `src/queue/backend_dependency.py`; `QUEUE_AND_RUNTIME.md` section 3 |
| A dispatched POST with no definite answer raises `DispatchOutcomeUnknown` and is never re-sent. | `src/api/http_transport.py`; `QUEUE_AND_RUNTIME.md` invariant 4 |
| `RuntimeTransitionCoordinator.prepare_for` runs inside a job's backend `execute()` and releases StableNew-owned residency on the PC. | `src/services/runtime_transition_service.py`; `QUEUE_AND_RUNTIME.md` section 10 |
| Forge's detectors are limited to the managed runtime's accepted set; new ADetailer jobs are localized-only and verify that pixels outside the detected regions equal the input before the artifact is written (needs the managed companion extension). | `src/api/forge_client.py` (`_get_default_adetailer_models`); `STATUS.md` Image generation; `docs/Subsystems/Image/IMAGE_PIPELINE.md` section 6 |
| The PC reaches CT 110 only by the operator-managed SSH forward as the restricted `ai-tunnel` user (today `127.0.0.1:11435` to Ollama). RG-100 plans `-L 127.0.0.1:17860:127.0.0.1:7860` for Forge. CT 110's firewall is to allow SSH from the PC only. | `docs/runbooks/ai_assist_preview_activation.md`; RG-100 "Data flow and network" and S13; [DEPLOY-110FW](DEPLOY-110FW_ai_worker_firewall.md) |
| The worker GPU is shared with Ollama (`OLLAMA_MAX_LOADED_MODELS=1`). | RG-100 "Touch-up lane"; [DEPLOY-PROXMOX](DEPLOY-PROXMOX_containers.md) |
| Forge on CT 110 is to be deployed like the gateway (release per commit, `ai-worker-deploy`, health check, rollback); its trigger is decided in RG-145. | DEPLOY-PROXMOX "CT 110 (AI worker)" and decision 8 |

Not verified (no access from this session, by design): CT 110's actual allocation, GPU visibility, Forge presence and
the `ai-tunnel` key options. The 24 GiB figure is the owner's statement.

## 1. Proposed replacement text (old → new)

Every change is the smallest wording that permits the lane. The sentences that make the PC's repository the only
queue, history, lifecycle and cancellation authority stay exactly as they are; the new text repeats them for the lane
so nobody reads the exception as loosening them.

### 1.1 `AGENTS.md` section 2 (the rule)

**Old:**

> - MVP execution is same-process and single-node. Production video backends
>   are native SVD XT and the Comfy workflows the catalog marks `approved`

**New:**

> - MVP execution is same-process and single-node, with one exception, the
>   touch-up lane (RG-145): a face or hand fix (the ADetailer face or hand pass,
>   or both, on an existing image, and nothing else) whose frozen NJR is
>   eligible may have its backend call run by Forge on the one named AI worker
>   (CT 110), reached only through the PC's SSH forward. The job is compiled
>   into an immutable NJR and admitted through `JobService.submit_njrs` on the
>   PC; the PC's SQLite repository stays the only queue, lifecycle,
>   cancellation and history authority. A second worker thread in the StableNew
>   process claims only those jobs through `claim_next_job`, one at a time, and
>   calls `PipelineRunner.run_njr`; the PC writes, hashes and records every
>   artifact and which machine ran it. The worker never admits, queues, keeps
>   history or runs any other job kind, and an ambiguous dispatch is never
>   re-sent or re-run elsewhere. Rules:
>   `docs/work_packages/RG-145_touchup_lane_rule.md`. Production video backends
>   are native SVD XT and the Comfy workflows the catalog marks `approved`

(The rest of that bullet is unchanged. The bullet above it, "Do not create a second queue, history, lifecycle,
cancellation, or process authority", is unchanged.)

### 1.2 `docs/ARCHITECTURE_v2.6.md`

Section 1, item 5. **Old:** `5. keep execution in one process for MVP;`
**New:** `5. keep execution in one process for MVP, except the touch-up lane's backend call (section 5);`

Section 5, bullet. **Old:**

> - Queue workers operate in the StableNew process for MVP.

**New:**

> - Queue workers operate in the StableNew process for MVP. There are at most
>   two: the desktop worker and the touch-up lane worker (RG-145). Both are
>   lanes of the one queue: one repository, one priority and FIFO order, one
>   Pause, one shutdown fence, the same holds, and the same `claim_next_job`.
>   The lane worker claims only eligible face or hand fixes, runs at most one at
>   a time, and sends that job's backend call to Forge on the AI worker (CT 110)
>   through the PC's SSH forward. A running job is cancelled by its job id.
>   Which machine ran a job is an execution fact recorded in its execution
>   record and artifact provenance, never in the NJR. Rules:
>   [RG-145](work_packages/RG-145_touchup_lane_rule.md).

Section 6, last paragraph. **Old:**

> A child runtime host, daemon, distributed scheduler, or multi-node executor is
> post-MVP work and requires a new architecture decision.

**New:**

> A child runtime host, daemon, distributed scheduler, or multi-node executor is
> post-MVP work and requires a new architecture decision. The touch-up lane
> (section 5) is none of these: the AI worker's Forge is a backend endpoint for
> one handler operation and holds no queue, schedule, admission or history.

Section 12, one added bullet (after "reviving the failed child runtime host during MVP recovery."):

> - a queue, admission, history or job state on the AI worker, or remote
>   execution of anything but the touch-up lane's face or hand fix.

Section 11, the RG-100 paragraph. **Old:** `A later touch-up lane (D8) dispatches compiled jobs from the one queue to
Forge on the AI worker through the PC's SSH forward; it changes queue concurrency and needs owner approval of the
amended invariant text first.` **New:** `The touch-up lane (D8, RG-145, section 5) runs eligible face and hand fixes
from the one queue on Forge on the AI worker through the PC's SSH forward.`

### 1.3 `STATUS.md` Baseline

Applied in the slice that ships the lane (the Baseline states what is true, not what is approved).

**Old:** `- Single-node, same-process execution. Production video backends: ...`
**New:** `- Single-node, same-process execution, except the touch-up lane (RG-145): an eligible face or hand fix admitted
on the PC may run its Forge call on the AI worker (CT 110) through the SSH forward; the PC's repository stays the only
authority. Production video backends: ...`

### 1.4 Matching living-document text (no approval wording of its own)

The same slice updates `docs/Subsystems/Runtime/QUEUE_AND_RUNTIME.md` section 5 ("At most one job runs at a time"
becomes "at most one job per worker; at most two workers") and invariants 1, 3 and 9. `CLAUDE.md` is unchanged: its
"no second queue, runner, history authority" sentence still holds, because the lane adds a worker thread on the same
claim and the same `run_njr`, not a runner.

## 2. The rules the lane keeps

### 2.1 Eligibility (decided once, from the frozen NJR)

A job is **lane-eligible** only when all of these hold. A pure function, `classify_touchup_lane(njr)`, beside
`classify_job` in `src/queue/backend_dependency.py`, decides it from the frozen NJR alone (never model names, GUI
state, settings or the network), the same way the WebUI hold is decided:

1. The stage chain is exactly one ADetailer stage (face pass, hand pass, or both) on an existing image: the
   `fix_face`, `fix_hands` and `fix_both` re-work that `submit_reprocess_njrs` admits. No txt2img, img2img re-work,
   upscale, outpaint, ControlNet, video, training, Learning arm or multi-stage chain.
2. Its image backend identity is `forge_webui`. The worker's Forge must prove the same identity (section 2.3), so this
   is a choice of endpoint for the same backend, not a backend change (ARCHITECTURE section 12, "implicit fallback
   from one image backend to another", is not touched).
3. The checkpoint used by the inpaint pass is SD 1.5 or SDXL class by its exact profile or family record. FLUX,
   Qwen-Image, Z-Image, Klein, Ideogram and every Comfy model stay on the PC (8 GB, and D8's "Flux-class models stay
   on the desktop").
4. Detectors are from the managed runtime's accepted set (`accepted_detector_names()`; today the `face_yolov8n` and
   `hand_yolov8n` family), and the job is localized-only (so the PC's outside-pixel check applies, section 2.6).
5. The NJR's provenance records its origin as eligible (owner decision OD-6: phone only, or desktop Review too).

The NJR carries **eligibility**, which is frozen. It never carries **where it ran**, which is a runtime fact
(ARCHITECTURE section 4.3, "worker/runtime ownership").

### 2.2 Dispatch

- **Two workers, one queue.** `runtime_stack.py` constructs a second `SingleNodeJobRunner` instance bound to the lane
  (`lane="touchup_remote"`), with the same run callable and the same `PipelineRunner.run_njr`. It is constructed only
  when the lane is enabled in settings (off until the physical check passes). No other construction site.
- **One claim.** `claim_next_job(lane=...)`: the desktop worker's claim is unchanged except as OD-2 decides; the lane
  worker's claim skips, without moving, every entry that is not lane-eligible (the existing skip in
  `_pop_next_eligible_locked`), so priority and FIFO order are the queue's own. The claim stays atomic with Pause, the
  shutdown fence, the WebUI hold and the GPU quarantine (QUEUE invariant 3).
- **At most one running job per worker.** The lane never runs two jobs at once, and sends at most one request to the
  worker's Forge at a time.
- **Before dispatch (inside the handler, on the PC):** a fresh readiness and identity proof of the worker endpoint
  (section 2.3); the input image re-read and its SHA-256 compared with the NJR's frozen input digest; the checkpoint
  and detectors present on the worker with matching SHA-256 (from the worker manifest, section 2.3). Any failure here is
  **definitely undispatched**: the job returns to QUEUED under its own identity (`return_undispatched_to_queue`, the
  existing `safe_to_requeue` evidence) and the lane takes a lane hold (section 2.5).
- **No local runtime transition.** The lane's backend call must not call `RuntimeTransitionCoordinator.prepare_for`
  for PC residency: running a touch-up on the worker must never release the PC's Forge, Comfy or SVD cache. The
  lane's endpoint has its own transition target that releases nothing on the PC.
- **What crosses:** the compiled ADetailer stage payload and the input image bytes, through
  `127.0.0.1:17860` on the PC. Never a phone payload, a PC path, a prompt in a log at INFO, or a credential.
  `save_images` is false, so the worker keeps no output.

### 2.3 Worker identity, assets and readiness

- **Identity:** the worker's Forge proves the pinned Forge Neo identity the PC uses (version, and the managed
  companion extension that makes ADetailer localized-only), with the same probe as QUEUE invariant 7. A mismatch is
  refused, with no fallback to another identity on the worker.
- **Assets:** `services/ai_worker/forge_manifest.json` lists, per eligible checkpoint and detector, its file name and
  SHA-256 (the owner reads them once on CT 110; a PR records them, as DEPLOY-3 does for Ollama). The PC compares the
  NJR's checkpoint and detector hashes with the manifest and with what the worker's Forge lists. A job whose files are
  not on the worker is not dispatched there.
- **Readiness:** `GET /sdapi/v1/options` (the deployer's health check) through the forward, fresh before each
  dispatch, plus the identity proof. A readiness epoch or an old proof is a trigger, never proof (QUEUE invariant 8).

### 2.4 Cancellation and pause

- Cancel is by **job id** everywhere (`cancel_running_job(job_id=...)` exists; `JobService.cancel_current` and the
  controller commands gain the job id). Cancelling the lane's job never touches the desktop job and the reverse.
- A lane cancel sets the job's `CancelToken` and sends Forge's supported `POST /sdapi/v1/interrupt` to the worker
  endpoint. The worker's Forge is not a StableNew-launched process: StableNew never restarts, stops or kills it
  (AGENTS section 5). The durable CANCELLED and the "Stopping..." display work as today (owner decision 12).
- **Cancel and Return** on a lane job follows the existing dispatch-evidence rule (QUEUE invariant 13), unchanged.
- **Pause** is the one whole-queue Pause: both workers stop claiming; neither running job is cancelled.
- **Shutdown:** the fence stops both claims; each running job is re-queued for app close (owner decision
  2026-11-27), and the lane worker also sends a best-effort interrupt; both workers must be quiescent before the
  repository closes. A crash or kill leaves both RUNNING rows to `recover_interrupted_jobs` (FAILED, action required).

### 2.5 Ambiguous dispatch, outages and fallback

- **Ambiguous POST, no replay.** Once the generation POST is sent, a timeout, a dropped forward or any answer that is
  not definite (`DispatchOutcomeUnknown`) makes the job FAILED with the existing action-required envelope
  (`generation_outcome: ambiguous`, `automatic_replay: false`). It is never re-sent to the worker and never re-run on
  the PC. Running it again is a deliberate Replay or a new phone action (a new NJR with lineage).
- **Definite failure after dispatch** (Forge answered with an error, for example CUDA out of memory): FAILED with that
  reason, as on the PC today; no automatic second attempt anywhere (OD-4).
- **Outage containment.** A lane hold, `_touchup_worker_hold`, an in-memory eligibility flag beside `_webui_hold`,
  applies only to the lane worker's claims. It is set by a failed readiness, identity or asset check, or by an
  ambiguous dispatch, and released only by a fresh readiness and identity proof, throttled like `maybe_release`. It
  never fails, drops, reorders or edits a queued job (QUEUE invariant 5). The desktop worker and every other job are
  unaffected.
- **Fallback to the PC's GPU** is decided by OD-2. Under every option it applies only to jobs that were never
  dispatched to the worker. The PC's GPU quarantine holds both lanes (`_GPU_FREE_STAGES` stays empty), so a PC device
  loss stops the lane too; that is the conservative reading and keeps the quarantine rule unchanged.

### 2.6 Artifact return, hash verification and lineage

- Forge returns the image in the HTTP response. The PC decodes it, computes its SHA-256, runs the existing
  localized-only check (pixels outside the detected regions equal the input) and only then writes the artifact under
  `Reprocess`, through the same writer as a PC run. A result that fails decoding or the outside-pixel check is FAILED
  and no file is written.
- The worker never writes to the PC and holds no copy (`save_images` false).
- Lineage is unchanged: the Review re-work compile records the parent artifact; Replay and phone receipts work as
  today.

### 2.7 Provenance (which machine ran it)

The execution record (repository execution metadata, not the NJR) and the artifact's provenance sidecar or PNG info
gain one block:

`execution_host = {lane: "touchup_remote" | "desktop", worker: "ct110-ai-worker" | "pc", backend_identity, forge_version,
checkpoint_sha256, detector_sha256s, fallback_reason?}`

The worker label is a fixed, non-secret name; no address, host name or user name is stored. History, the desktop's job
detail and the phone receipt show "Ran on AI worker" or "Ran on PC" (and why, after a fallback).

### 2.8 Security

- **No public exposure.** Forge on CT 110 binds `127.0.0.1:7860` only: no `--listen`, no
  `--enable-insecure-extension-access`, no `--share` (S13). Nothing serves it on the LAN, the tailnet or a proxy.
- **One path in:** the PC's existing operator-managed SSH forward as `ai-tunnel`, whose key the owner limits to the
  Ollama and Forge loopback ports (`permitopen`), with CT 110's firewall allowing SSH from the PC only (DEPLOY-110FW).
  The gateway container has no route to the worker. Whether that SSH connection travels over the LAN or the tailnet is
  OD-3; under both, Forge itself is never on a network interface.
- **No secrets in the repository.** The repository is public: addresses stay placeholders (`<ct110-ip>`), the tunnel
  key lives only on the PC, the worker endpoint is per-user settings. The manifest holds only versions, file names and
  hashes.
- **Least content:** the worker receives the compiled stage and one image; prompts are not logged at INFO on either side
  (N11).

### 2.9 Explicitly NOT allowed

- A second queue, scheduler or job list anywhere, including on the worker.
- Admission, compilation or priority decided on the worker, or a job sent to the worker by anything but the lane
  worker's handler (the gateway, the phone and AI Assist never reach Forge).
- History, job state, results or outputs kept on the worker.
- Any other job kind on the worker: txt2img, img2img re-work, Another model, Aspect ratio, upscale, video, training,
  Learning, ControlNet, FLUX-class or Comfy work.
- More than one worker, more than one running job per worker, or more than two workers.
- Re-sending or re-running an ambiguous dispatch, on the worker or the PC.
- StableNew starting, stopping, restarting or reconfiguring the worker's Forge or Ollama (deploys are owner-run or
  through the approved deployer).
- Storing where a job ran in the NJR, or choosing the worker by model name or GUI state.

## 3. Open owner decisions

| # | Decision | Options | Recommendation |
|---|---|---|---|
| OD-1 | Approve the text of section 1 as written. | Approve; approve with edits; reject. | Approve. It names the one exception and repeats the authority rules for it. |
| OD-2 | Who runs an eligible fix, and what happens when CT 110 is down or the job is not eligible there. | (a) **Wait:** only the lane runs fixes; while the worker is down they stay queued. (b) **First free, PC fallback:** both workers may claim an eligible fix in queue order; the lane worker takes it when the PC is busy, the PC takes it when the PC is free first or the worker is held; recorded with `fallback_reason`. (c) **Refuse:** a fix is refused at admission while the worker is down. | **(b).** It is never slower than today (fixes already run next on the PC at HIGH), needs no lane-hold timeout, and the receipt says where it ran. (a) can strand fixes for hours; (c) loses requests the phone already confirmed. |
| OD-3 | The network under the SSH forward. | (a) LAN, as approved in RG-100 and DEPLOY-110FW (firewall: SSH from the PC only). (b) Tailnet: CT 110 joins Tailscale and the PC's task targets its tailnet name. | **(a)**, with the brief's "Tailscale only" read as "never exposed beyond a private, authenticated path". Both PC and CT 110 are on the home LAN; (b) adds an agent and an identity to the GPU container for no new reach. Choose (b) if you want the worker reachable only over the tailnet even from the LAN. |
| OD-4 | A definite failure on the worker after dispatch (for example out of memory). | (a) FAILED; the phone offers "Try on PC" (a new NJR with lineage). (b) Automatic new NJR on the PC. | **(a).** Consistent with "no automatic re-run of dispatched work"; (b) would be a new exception to that rule. |
| OD-5 | Sharing the worker GPU with Ollama. | (a) Take turns with no coordination; measure in the physical check. (b) Before each touch-up the PC asks Ollama to unload (`keep_alive: 0`). (c) Pause AI Assist remote calls while a touch-up runs. | **(a)** first, then (b) only if the physical check shows out-of-memory failures. (b) and (c) add cross-service coordination to the handler. |
| OD-6 | Which origins are eligible. | (a) Phone fixes only. (b) Phone fixes and the desktop Review's face/hand fix. | **(a)** for the first build (the narrowest change and the stated need); (b) later is a one-line eligibility change with no new rule. |
| OD-7 | How Forge is deployed to CT 110. | (a) Console only: `pct exec 110 -- /usr/local/sbin/ai-worker-deploy <sha>` (DEPLOY-PROXMOX option A). (b) Also an SSH-triggered deploy from the PC (option B, a new forced-command key). | **(a).** Forge changes rarely; (b) adds a root-reachable key on the PC. Revisit after a few deploys. |

## 4. Build plan

Each slice is its own work package in a fresh session and isolated worktree. Slices 1–4 are hermetic: no network,
WebUI, model or GPU; fakes for HTTP and the worker. The lane stays off in settings until slice 5.

| Slice | Scope | Acceptance | Test scope | Class / model |
|---|---|---|---|---|
| RG-145-1 | Apply section 1 to `AGENTS.md` and `ARCHITECTURE_v2.6.md`; lane-aware queue: `classify_touchup_lane`, `claim_next_job(lane=...)`, per-worker running bookkeeping, cancel and pause by job id through `JobService` and the controller commands, shutdown re-queue and quiescence for two workers, `_touchup_worker_hold`. No remote code; the second worker is never constructed in production. `QUEUE_AND_RUNTIME.md` updated. | Two workers never claim the same job; Pause, the fence, the WebUI hold and the GPU quarantine stop both claims atomically; cancelling one running job leaves the other; app close re-queues both; restart with two RUNNING rows records both as interrupted; the lane worker never claims an ineligible job; the desktop worker follows OD-2. | `tests/queue/`, `tests/controller/` (job service, shutdown), the runtime-stack allowlist test; PR gate with `--parity`. | Architectural; Claude Code Opus 5.5 High; Codex GPT-6 Astra High |
| RG-145-2 | Remote endpoint for the Forge image backend: lane endpoint `127.0.0.1:17860`, readiness and identity probe, manifest asset check, no PC runtime transition, dispatch with `save_images` false, `DispatchOutcomeUnknown` handling, interrupt on cancel, decode, SHA-256, outside-pixel check, `execution_host` provenance. | Every outcome class against a fake transport: ready, identity mismatch, missing asset, refused connection before send (requeued, held), timeout after send (FAILED ambiguous, never re-sent), Forge error (FAILED), tampered outside pixels (FAILED, no file), success (artifact written once with provenance). The PC's `RuntimeTransitionCoordinator` is never called by the lane. | `tests/image_backends/`, `tests/api/`, `tests/pipeline/` focused; PR gate with `--parity`. | Architectural; Opus 5.5 High; GPT-6 Astra High |
| RG-145-3 | Composition and surfaces: settings flag and endpoint (per-user), `runtime_stack.py` builds the lane worker when enabled, OD-2 fallback, Operator Readiness "Touch-up worker" row, History and phone receipt show where it ran. | Phone fix admitted → lane runs it → receipt and History say AI worker; worker held → PC runs it with `fallback_reason` (or as OD-2 decides); an ambiguous lane job is never run on the PC; flag off builds exactly today's stack. | `tests/app/` (runtime stack, phone admission), gateway receipt tests; PR gate with `--parity`. | Standard-high; Opus 5.5 High; GPT-6 Astra High |
| RG-145-4 | Worker deploy: `services/ai_worker/forge/` (pinned Forge Neo commit, hash-pinned venv, loopback-only unit, companion extension), `forge_manifest.json`, `ai-worker-deploy` from the DEPLOY-1 deployer core with the options health check and rollback, `tools/ai_worker_check` reads Forge through the tunnel; runbook with the owner-run steps (install, `-L 127.0.0.1:17860:127.0.0.1:7860`, `permitopen`). | Deployer tests as in DEPLOY-PROXMOX (main ancestry, rollback, archive members); the unit file has no `--listen`; manifest parses; the check reports drift against a fake. | `tests/review_gateway_service/` deployer style, `tests/tools/`; PR gate. | Architectural (root on a trust boundary); Opus 5.5 High; GPT-6 Astra High |
| RG-145-5 | **One physical check, which needs its own explicit owner authorization of its exact plan** (`docs/runbooks/qual_system_840.md` section 2), after the owner-run deploy: with the PC busy on a video job, 10 phone fixes (face, hands, both) run on the worker; one fallback with the worker stopped; Ollama called during a touch-up; VRAM and RAM on CT 110 recorded. Then `STATUS.md` Baseline (section 1.3) and the lane's default. | Fixes finish on the worker while the PC job runs; artifacts, hashes and provenance correct; fallback recorded; no out-of-memory, or OD-5 revisited. Evidence: demonstration, not qualification. | Physical, owner-run; no hosted CI change. | Standard; Sonnet 5.5 High; GPT-6.1 Sol High |

## Execution class and model recommendation

- This note: Architectural, docs only. **Model recommendation:** Claude Code Opus 5.5 High; Codex GPT-6 Astra High
  (protocol, ownership and sequence-admission design). Expected usage: a few million cache-read tokens.
- Slices: as in the table.

## Surface assessment

- This note: no controller or coordinator code.
- Later slices: `src/queue/job_queue.py`, `src/queue/single_node_runner.py`, `src/queue/backend_dependency.py`,
  `src/controller/job_service*.py`, `src/controller/pipeline_controller_services/queue_commands.py`,
  `src/app/runtime_stack.py`, the Forge backend and client. No ratcheted controller should grow; composition stays in
  `runtime_stack.py`.
- Architecture authority changed: **proposed only.** It changes when the owner approves section 1 and RG-145-1
  applies it.

## Acceptance and evidence

- Accepted outcome for this note: the proposed text, rules, decisions and plan exist for owner review; RG-100 records
  the 24 GiB precondition.
- Evidence mode: documentation inspection against the code and documents named under "Verified start state".
- Qualification claim: N/A. Not demonstrated: anything at runtime.

## Token-Efficient Validation Plan

`python tools/ci/run_pr_gate.py` for this docs-only change (no `--parity`). Each slice runs its focused tests, then
the gate with `--parity` when it touches code.

## Stop conditions

- Any slice needs a second repository, history, admission or cancellation authority, or a queue on the worker.
- The lane needs the NJR to record where a job ran, or a backend identity other than `forge_webui`.
- An ambiguous dispatch could reach the PC's GPU or a second attempt.
- The worker's Forge must listen on a network interface, or the PC must accept an inbound connection.
- The physical check needs any action beyond its authorized plan.

## Documentation impact

- On approval (RG-145-1): `AGENTS.md` section 2, `docs/ARCHITECTURE_v2.6.md` sections 1, 5, 6, 11 and 12 exactly as
  section 1; `docs/Subsystems/Runtime/QUEUE_AND_RUNTIME.md` sections 5 and 12.
- RG-145-3: `docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md` (receipt), `docs/CODEX_MAP.md`.
- RG-145-4: `docs/runbooks/ai_assist_preview_activation.md` (the forward), DEPLOY-PROXMOX's CT 110 section.
- RG-145-5: `STATUS.md` Baseline as section 1.3.

## Completion report

Filled in at closeout in the PR body per `AGENTS.md` section 8.
