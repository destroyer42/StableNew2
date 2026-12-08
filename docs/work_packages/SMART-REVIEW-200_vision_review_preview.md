# SMART-REVIEW-200 — Vision models in Smart Review under Preview

Status: open

Docs only. This package designs how two vision models already on hand give Smart Review suggestions under the Preview
tier, and how the owner's keep/discard choices become their qualification evidence. It changes no code, runs no model
and downloads nothing. The edits it proposes to `AI_ASSIST.md` and `STATUS.md` are text for the owner to approve
(section 7). The only edit this package makes outside itself is the link from the AI Assist subsystem doc.

## 1. Owner direction and lift method

The owner, 2026-12-07:

> "There are vision models LFM3 and Qwen, that just need to be qualified and connected with Smart Review. Let's see if
> we can make these AI features useful and meaningful, especially with all the work that's gone into them. If it's only
> a hold, then let's lift it and drive on with making something productive."

Lift method, **Preview now, firewall later**:

- Smart Review connects under Preview to **LFM3-VL-2B** (CPU, on the PC) and to a **Qwen vision model** (Ollama, on the
  GPU container). Both sit behind owner enablement.
- The owner's keep/discard choices become the qualification evidence.
- The protected ETW canary is dropped. Instead, the owner adds one Windows Firewall outbound block rule for the CPU
  runtime. The app checks for the rule and **warns** when it is missing. It never blocks.

What this replaces: D12b (`PR-AI-111_Offline_Qualification.md` "Physical boundary and remaining authorizations"), which required a separate package with frozen
corpora, arms and stage plus a passing live ETW canary capture before any CPU inference session. Nothing else in the
AI invariants is relaxed. AI still adds no queue, runner, history or compiler authority. Suggestions stay advisory and
are never defect proof.

## 2. Inventory

| Area | What exists | Reusable | Missing | Dead or stale |
| --- | --- | --- | --- | --- |
| Smart Review | `src/gui/smart_review_dialog.py` and `src/review/assist/`. SAM 2.1 segmentation and Florence-2 captions run in a contained Transformers child (`providers.py`, `worker.py`, `local_files_only`). | Tickets, staleness, epoch and SHA-256 source identity (`session.py`, `identity.py`). Enablement (`AssistEnablement`). Availability reasons. The 3x3 overlay drawing (`geometry.py`, `masks.py`). | An "AI look" capability that returns a verdict and findings. Any yield to generation: the child has no D10-style check. | None. |
| Remote Text Preview | `src/ai_assist/remote_preview.py`, `remote.py`, `remote_transport.py`, `image.py`. Ollama 0.40.16 on the AI worker container, reached through the SSH-forwarded loopback endpoint and pinned by `config/ai_worker_manifest.json`. Approvals are bound to the endpoint, version, name and digest (D23/D27). | The transport and digest-bound approvals. `image.py` already makes the 512 px, metadata-stripped JPEG of at most 256 KiB. `remote.py` already refuses `image_model_unsupported` for any model not in `VISION_MODELS`, which is `{qwen3.5:4b-q4_K_M}`. | An image-review task. The only picture task today is `MOTION_PHRASE`. **No picture has ever been sent to the worker** (`ASSIST-FIX_ai_assist_answers.md`: "Image support is still unverified"). | `lfm3:1.7b` on the worker is text-only, so it cannot be a vision arm. |
| VL-220 harness | `tools/qualification/vl220/`: `driver.py`, `visual_argv.py` (closed `llama-mtmd-cli.exe` vocabulary with `--mmproj`), `eval2.py`, `eval2_scoring.py`, `review_export.py`. | The argv vocabulary, admission checks (pinned bytes, GGUF headers, build, license) and the response/2 parser and scorer. These are the specification for a product adapter. | A product-side adapter. Product code must not import `tools/`. | It has never run. |
| VL-240 export | `tools/qualification/vl240/` exports Review dispositions and inspections as labels. | Label extraction and source digests. | Positive labels: `clean_confirmed` is always false and `subject_count` is null today (VL-242 §2). | None. |
| VL-242 | `tools/qualification/vl242/` (`plan`, `stats`, `gates`, `analysis`, `report`) and `PR-AI-VL-242_Two_Tier_Evaluation_Contract.md`. Defines `stablenew.vl220.response/2`: verdict `clean`/`defective`; 1–6 findings when defective; categories Face, Hands, Anatomy, Composition, Rendering artifact, General / local issue; a 3x3 region or `whole_image`; `subject_count`; a closed refusal list. | The response schema as the product contract. Wilson statistics and gate evaluation for the evidence report. | Gate values. VL-242 §6 gates are proposed and wait on owner approval. | None. |
| AI-111 | `tools/qualification/ai111/` covers offline qualification and the ETW capture. | Plan and digest tooling for any later formal text qualification. | None. | **The ETW canary path is dead for this lane.** Its tools stay in place but no longer gate anything here. |
| Preview tier | `AI_ASSIST.md` §1 D13/D14/D16/D19. Enablement is bound to the model SHA-256 and the build id. The operator's request authorizes inference. Preview never sets `qualified`. D16/D19 require strict offline plus a firewall attestation bound to the build id and executable. | The enablement record, the binding to build id and digest, and the never-qualified rule. | A Preview path for a visual candidate. Invariant 10 forbids local image invocation outside the VL-220 harness. | None. |
| D12b | `PR-AI-111_Offline_Qualification.md`, "Physical boundary and remaining authorizations" (not granted). | None. | None. | Replaced by this package (section 7). |
| Catalog and runtime | `config/ai_visual_candidates.json` pins `LFM3-VL-2B-Q4_K_M.gguf` and the F16 `mmproj`, with `image_invocation_approved: true`. `config/managed_ai_runtime.json` has `b11960-cpu-vision` (`llama-mtmd-cli.exe`). It uses the same pinned `llama-b11960-bin-win-cpu-x64.zip` as `b11960-cpu`. | All of it. The vision runtime needs no new download. | `b11960-cpu-vision` is in no model's `compatible_builds`. The candidate is not imported into the production AI root. | `AI_ASSIST.md` §13 still says `image_invocation_approved` is false. The catalog has said true since the 2026-11-14 approval. |
| Review evidence | `src/review/review_evidence.py` writes digest-bound disposition and inspection records through the one `LearningRecordWriter`. `src/review/review_lists.py` holds the delete and keep reasons. `src/review/archive.py` maps discards into the central `_archive/`. | All of it, unchanged. | A suggestion record and a read-only joiner. | None. |
| Phone | `src/app/phone_control/assist.py` sends text-only AI help through `AppController.ai_assist.submit` (REVIEW_GATEWAY §20). The §19 chip rows sit beside an image that takes at least 75% of the height. | The assist route and the chip row. | Suggestion chips. | None. |

## 3. Model choice

**Neither model needs a download.** Both are already on owner-controlled storage and pinned by digest. The approval the
owner gives is for **use**: importing the LFM3-VL files into the AI root and acknowledging the license. That step is a
local copy, not a download. Latency figures are estimates. Neither model has been run on a picture.

| | LFM3-VL-2B (local CPU, fast arm) | Qwen3.5-4B (worker GPU, remote arm) |
| --- | --- | --- |
| Exact identity | `LFM3-VL-2B-Q4_K_M.gguf` (1,099,627,808 bytes, sha256 `56dac2e1…5f21eb`) plus `mmproj-LFM3-VL-2B-F16.gguf` (378,996,032 bytes, sha256 `1d8e6e58…0b1e`), from `LiquidAI/LFM3-VL-2B-GGUF` at revision `1add221a…8849`. Full values are in `config/ai_visual_candidates.json`. | Ollama tag `qwen3.5:4b-q4_K_M`, manifest digest `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04` (`config/ai_worker_manifest.json`). It is the only member of `VISION_MODELS`. |
| Size and quantization | 1.48 GB of files. Q4_K_M weights with an F16 projector. | About 3.3–3.4 GB, Q4_K_M with the vision tower included. The abliterated variant of the same base is 3,315,333,475 bytes. The default tag's size has not been re-measured here. |
| License | LFM Open License v1.0. It needs an acknowledgement, which the owner gave for the text LFM3 on 2026-10-29 for personal, non-commercial use below the revenue threshold. That acknowledgement must be repeated for the VL files, which carry their own license-text hash. | Apache-2.0 (Qwen3.5 base). |
| Runtime | `b11960-cpu-vision`, `llama-mtmd-cli.exe`, from the already-pinned b11960 CPU zip. | Ollama 0.40.16 on the GPU container, `OLLAMA_MAX_LOADED_MODELS=1`, `NUM_PARALLEL=1`. |
| Fit | An estimated 2.5 GB of RAM (VL-242 §4). The desktop has 47.8 GiB and the laptop 38.8 GiB, so both fit with a wide margin. Uses no VRAM. | An estimated 4–5 GB of the worker's 8 GB with a short context. It cannot stay loaded beside a Forge touch-up (section 6). |
| Expected latency per image | An estimated 4–15 s warm on CPU (VL-242's figure is about 4 s), plus a 3–5 s model load when cold. Thread count is the main lever. | An estimated 3–8 s warm. The measured text replay averaged 3.6 s per case (104 cases, 373 s). The picture adds encoder time. Expect 10–20 s more when the model must load. |
| Role | Private and offline. It runs on the PC with no network, on request. It never sends a picture anywhere. | Free while the PC GPU generates (D24). Its response is better on composition. The picture leaves the PC, over the SSH tunnel to the owner's own container only. |

**Alternatives held for later, not proposed now.** The abliterated Qwen3.5-4B is already on the worker and its tag lists
vision, but it is not in `VISION_MODELS`. It could be added if the default Qwen refuses explicit images too often (OD-6).
Gemma 4 12B (AI-VL-230 deep tier, 6,975,879,296 bytes, Apache-2.0) stays a harness comparator. Its estimated 8+ GB RAM
working set and slower CPU speed do not suit a Review click. No larger Qwen tag is proposed, because it would not fit
beside a touch-up on the 8 GB GPU.

## 4. The firewall rule

### 4.1 The rule the owner adds once

The owner runs this in an elevated PowerShell after slice 2 has imported the runtime into the production AI root. The
hash check comes first so the rule names the pinned binary.

```powershell
$exe = Join-Path $env:LOCALAPPDATA 'StableNew\ManagedAi\runtimes\b11960-cpu-vision\llama-mtmd-cli.exe'
(Get-FileHash -Algorithm SHA256 $exe).Hash.ToLower()   # expect the llama-mtmd-cli.exe value in config/managed_ai_runtime.json
New-NetFirewallRule -DisplayName 'StableNew llama.cpp b11960 CPU vision outbound block' -Direction Outbound -Action Block -Profile Any -Program $exe
```

This matches the evaluation-root rule in `docs/runbooks/ai_visual_evaluation.md` except for the path, which is the
production AI root used by `docs/runbooks/ai_assist_preview_activation.md`. One rule covers the one executable. The
closed argv has no download or server flags, so the rule is a second fence, not the only one.

### 4.2 The app check (warns, never blocks)

- **Where it runs:** a new read-only probe in `src/review/assist/`, not `src/ai_assist`. That keeps the AI import
  boundary unchanged. It follows `src/app/live_update.py` and resolves `powershell.exe` under `System32` with a closed
  argument list. It needs no new dependency, because pywin32 is not in requirements.
- **The query:** `Get-NetFirewallApplicationFilter -PolicyStore ActiveStore` finds the filters whose program, with
  environment variables expanded, equals the runtime path case-insensitively. The probe then checks that a matching rule
  is `Enabled`, `Outbound` and `Block`, and `Get-NetFirewallProfile -PolicyStore ActiveStore` shows that the active
  profile is enabled. It has a 10 s timeout and runs off the Tk thread when the panel opens. The result is cached for
  the session and refreshed by **Check again**.
- **States and what each shows:**
  - `present`: a quiet "Firewall rule found".
  - `absent`: an amber banner in the Smart Review panel: "No firewall block rule for the local vision model. It still
    runs. Add the rule from the runbook."
  - `unknown` (timeout, a third-party firewall, a policy-store error): a grey "Couldn't check the firewall rule".
- **What it never does:** disable the button, refuse a request or change a firewall setting. It never runs elevated.
- **What it records:** the state goes into each local suggestion record (section 5.3), so the evidence shows which
  outputs ran with the fence in place.

The remote Qwen arm needs no rule. Its egress is the approved SSH tunnel by design.

## 5. Behaviour and data flow

### 5.1 What the owner sees

- **Desktop, Smart Review dialog.** A new **AI look** section sits beside Segment and Caption, with an arm selector:
  **Local (LFM3-VL, private)** or **Worker (Qwen)**. The default is Worker while a job runs and Local when the PC is idle
  (OD-3). The result shows a verdict chip (**Looks clean** or **Possible issues**) and up to six findings. Each finding
  shows its category and its 3x3 region drawn on the existing overlay. Every result carries the fixed label
  "Preview — unverified AI suggestion", plus the model and the time it took. **Send to inspection** pre-fills the
  existing Inspect & Improve form (AI-VL-243) with the finding's category and region. The owner still confirms.
- **Desktop, Review tab.** A small suggestion badge appears on the current image when a suggestion exists. It never
  reorders, filters or auto-discards anything.
- **Phone (last slice, after the rating loop).** One chip in the existing second chip row, for example **AI: hands?**
  or **AI: clean**. It never sits over the picture and never adds a third row (REVIEW_GATEWAY §19). Tapping it opens a
  sheet with the findings. The phone sends no picture. It shows suggestions that the PC computed.
- **Refusals and errors** show as "No suggestion (model declined)" or as the existing availability reason. They are
  never shown as a clean verdict.

### 5.2 Data flow

1. The owner asks, through **AI look** or, if OD-2 allows, the opt-in pre-look of new outputs. The request carries the
   image SHA-256 that `identity.py` already computes. The Smart Review ticket and epoch drop stale results.
2. Smart Review calls the one AI authority, `AiAssistService` through `AppController.ai_assist`, with a new
   `IMAGE_REVIEW` task. It does not launch llama.cpp itself.
   - **Remote:** `remote.py` sends the `image.py` JPEG to the approved Qwen model, which must be in `VISION_MODELS`. This
     reuses the MOTION_PHRASE transport.
   - **Local:** a product visual adapter in `src/ai_assist` builds a closed argv modelled on `visual_argv.py`. That is
     the only place `--mmproj` may appear. It runs `llama-mtmd-cli.exe` through the managed runtime runner after admission
     against `config/ai_visual_candidates.json` (pinned bytes, build and license acknowledgement).
3. The response is parsed against `stablenew.vl220.response/2` and validated against its closed enums. Free text is
   discarded, so only enums reach the UI and the record.
4. A suggestion record is appended (5.3). The original image file is never opened for writing.

### 5.3 From keep/discard to qualification evidence and Learning

- **Suggestion record.** One append-only Learning record per answered request, written through the existing
  `LearningRecordWriter`. It holds the image SHA-256; the arm; the model identity (GGUF SHA-256 and build id, or the
  Ollama name and digest); the verdict, finding categories and regions; the refusal code; latency; the firewall state
  for the local arm; and whether the suggestion was **shown before the rating** or held back (OD-4). It stores no
  prompt text, no picture and no free text.
- **Join.** A read-only joiner pairs suggestions with the owner's later disposition records by image digest. Digest
  rather than path means an `_archive/` move does not break the join. Delete reasons map to categories:

  | Response category | Counts as agreement with these delete reasons |
  | --- | --- |
  | Face | `face`, `eyes` |
  | Hands | `hands` |
  | Anatomy | `anatomy` |
  | Composition | `composition` |
  | Rendering artifact | `artifacts` |
  | General / local issue | `objects`, `background`, `other` |

  A keep, and especially a keep with `great_face`, `good_hands` or `composition_good`, counts as evidence against a
  defect in that category. A discard for `ugly`, `duplicate` or `prompt`, or with no reason, is **taste, not defect**, so
  it is excluded from defect scoring. A saved inspection (AI-VL-243) outranks a disposition when both exist.
- **Report.** A new `vl242`-style report command reads the joined rows. It gives per-arm, per-category agreement with
  Wilson intervals (`tools/qualification/vl242/stats.py`), refusal rate and latency percentiles. Gate evaluation reuses
  `gates.py` once the owner approves gate values (OD-5). Qualification is measured **only on suggestions held back
  until after the rating**. Shown suggestions measure usefulness instead: how often a shown finding was followed by a
  matching discard or a Send to inspection.
- **Learning.** Joined rows enter Learning at the observational tier only, like Retain/Discard soft scores
  (PR-REVIEW-LEARN-622). The token-only summary in `src/learning/ai_evidence_summary.py` can later carry per-model
  agreement. No Learning output changes a recipe or setting.
- **Unchanged.** Ratings never rewrite image files (PR #327). Discards go only to the one central `_archive/`. Smart
  Review never moves, deletes or tags a file on a suggestion's word.

## 6. Interactions

- **RG-145 touch-up lane** (`docs/work_packages/RG-145_touchup_lane_rule.md`, OD-5 there). A touch-up runs Forge on the
  same 8 GB worker GPU that Ollama uses, and Qwen cannot stay loaded beside it. The rule is: **a touch-up always
  wins.** AI-look requests to the worker yield while a touch-up is running and use `keep_alive: 0`, which drops Qwen from
  VRAM after each sweep batch. That matches RG-145 options (b) and (c) and needs no new GPU arbiter. While the worker is
  busy, the Worker arm reports "Worker GPU busy (touch-up)" and offers Local.
- **Idle-GPU runner** (IDLE-GPU-100, in progress, not merged). Its batch work is LOW-priority NJRs on the PC queue. AI
  look is not a queue job, so it adds nothing to that queue and cannot delay a NORMAL or HIGH job. The Worker arm uses
  the container GPU and does not compete with PC batches (D24). The **Local** arm meets D10, which refuses local AI
  while any job is RUNNING. With the idle runner keeping the queue busy, Local would rarely run. OD-3 decides whether
  the CPU-only vision arm may run alongside generation at reduced priority. The idle runner's own "GPU busy elsewhere"
  guard is unaffected: an idle Ollama's VRAM never defers a PC batch.
- **Phone order.** The rating loop ships first. Phone suggestion chips are the last slice, depend on the rating loop's
  chip rows, and never delay rating work. If chips cost picture height on the e2e height check, they move into the
  info sheet.

## 7. Amendment text to propose (not applied)

### 7.1 `docs/Subsystems/AiAssist/AI_ASSIST.md`

- **§1, new decision after D27:**

  > **D28 (owner, 2026-12-07; SMART-REVIEW-200).** Visual Preview for Smart Review. An enabled visual candidate in
  > `config/ai_visual_candidates.json` with `image_invocation_approved` may answer Smart Review image-review requests
  > under Preview. Locally that means LFM3-VL-2B on `b11960-cpu-vision`. Remotely it means a model in `VISION_MODELS`
  > through the D23/D27 approval. The visual candidate stays out of `config/ai_model_registry.json` and the text
  > selector. Answers are unverified suggestions in `stablenew.vl220.response/2` enums. They never set `qualified` and
  > never move, rewrite or discard a file. Qualification evidence comes from the owner's keep/discard and inspection
  > records joined to suggestions that were held back until after rating. D12b and the protected ETW canary no longer
  > gate visual or text Preview qualification. For local visual Preview, the D16/D19 firewall attestation is replaced
  > by the owner's outbound block rule for the runtime executable. The app checks for that rule and warns, never
  > blocks, when it is absent.

- **§7, line on D14 evidence limits:** add "D28 visual Preview evidence is owner-disposition agreement, not a
  harness score. It qualifies only against owner-approved VL-242 gates."
- **§8, invariant 10:** replace "local image invocation exists only in the VL-220 harness" with "local image
  invocation exists only in the VL-220 harness and in the D28 product visual adapter. Each uses its own closed argv
  builder, and `--mmproj` stays forbidden in the text argv."
- **§10, ETW paragraph:** add "The ETW canary is retired as a Preview qualification gate (D28). Its tools remain for
  optional diagnostics."
- **§13:** correct "`image_invocation_approved` … false" to say it has been true since the owner's 2026-11-14 approval.
  Add "Smart Review visual Preview: SMART-REVIEW-200."

### 7.2 `STATUS.md` (one line)

Replace "Text qualification remains held on D12b and a fresh protected ETW canary, with LFM3-1.7B held from S2
onward" with:

> D12b and the ETW canary no longer hold AI qualification (owner, 2026-12-07). Smart Review connects LFM3-VL-2B on
> the PC CPU and Qwen3.5-4B vision on the AI worker under Preview, behind owner enablement and a warned-not-required
> firewall rule. The owner's keep/discard choices on held-back suggestions are the qualification evidence
> (SMART-REVIEW-200). LFM3-1.7B text stays Preview-only until it has in-use evidence of its own.

## 8. Build slices

Each slice fits one Sonnet High child session: one PR, its own tests, docs updated in the same PR. Slices 1–3 are
independent of each other. Slice 4 needs 1 and 3. Slice 5 needs 4. Slice 6 needs 2. Slice 7 needs 5 and the phone
rating loop.

1. **SR200-1 Remote image review task.** Add `IMAGE_REVIEW` to the AI Assist service and `remote.py`. It reuses
   `image.py`, is limited to `VISION_MODELS`, parses response/2 with closed enums, and honours the D24 and touch-up
   yield. A one-picture live check on a stock frame runs only with the owner's OK in that session.
   *Accept:* unit tests cover the payload size and metadata stripping, a non-vision model refusal, a malformed or
   refused answer giving "no suggestion", and a stale-epoch drop. Amendments 7.1 D28 and invariant 10 are applied
   word for word, with the owner's approval. The `ai_assist_forbidden_imports` ratchet stays green.
2. **SR200-2 Local visual adapter.** Add a product closed-argv builder for `llama-mtmd-cli.exe`, admission against the
   catalog, `b11960-cpu-vision` in the candidate's compatible builds, the import from staging into the AI root after a
   hash check, a license acknowledgement prompt, and D10 behaviour per OD-3.
   *Accept:* argv golden tests show `--mmproj` only here and no network flags. Admission fails closed on a wrong hash,
   build or missing acknowledgement. A fake-runner test covers the timeout and teardown. No model runs in CI.
3. **SR200-3 Firewall probe.** Add the read-only probe and its banner states (4.2).
   *Accept:* a parser test against recorded PowerShell output covers present, absent, disabled-rule, disabled-profile,
   timeout and non-Windows cases. The banner never disables a control. The probe runs off the Tk thread.
4. **SR200-4 Smart Review AI look.** Add the dialog section, arm selector, verdict and findings, the overlay regions,
   the Preview label and Send to inspection pre-fill.
   *Accept:* GUI tests with a fake service cover each state, including refusal, busy worker, firewall absent and a stale
   result. Inspection still needs the owner's confirm. No file is written.
5. **SR200-5 Suggestion record, joiner and report.** Add the record builder, hold-back assignment (OD-4), the
   digest joiner with the section 5.3 mapping, and a `vl242` report command.
   *Accept:* tests cover an archived file joining by digest, taste reasons excluded, inspection outranking
   disposition, only held-back rows reaching qualification statistics, and the record holding enums only.
6. **SR200-6 Owner enablement and runbook.** Add enablement bound to the model and runtime digests in **AI Preview…**,
   and a runbook section with the 4.1 commands. Apply the 7.2 STATUS line and the remaining 7.1 text.
   *Accept:* an enablement mismatch shows as unavailable. The runbook commands match the config hashes. Doc ratchets
   stay green.
7. **SR200-7 Phone chip.** Add one suggestion chip in the second row and a findings sheet.
   *Accept:* phone e2e passes the image-height check (at least 75%) with the chip present, the phone sends no picture,
   and no third chip row appears.

## 9. Owner decisions

**OD-1. Approve use of the two models.**
- *What:* import LFM3-VL-2B (files already downloaded and verified) into the AI root, acknowledge its license, and
  enable Qwen3.5-4B for pictures.
- *State:* both are on disk. Neither has seen a picture. No download is needed.
- *Options:* (a) approve both; (b) approve only Qwen, so the worker only and nothing local; (c) approve only LFM3-VL,
  so it stays private and never leaves the PC.
- *Tradeoffs:* (a) gives a private arm and an arm that is free while the PC is busy, and lets the report compare them.
  (b) skips the license step but every picture goes to the worker and competes with touch-ups. (c) keeps every picture
  on the PC but rarely runs while the idle runner is busy, unless OD-3 allows it.
- *Recommendation:* **(a).**

**OD-2. When the AI looks.**
- *What:* whether inference happens only on a click or also as an opt-in pre-look of new outputs.
- *State:* Preview authorizes inference on the operator's explicit request.
- *Options:* (a) on request only; (b) on request, plus an owner-enabled pre-look toggle that sweeps new outputs on the
  worker at the lowest priority.
- *Tradeoffs:* (a) is the strict Preview reading but produces little evidence and needs a click per image. (b) gives
  suggestions ready when the owner reviews on the phone, and enough rows to qualify. The toggle counts as the standing
  request, and it costs worker GPU time.
- *Recommendation:* **(b)**, toggle off by default, worker arm only.

**OD-3. Local arm while a job runs.**
- *What:* whether D10 also refuses the CPU-only vision arm.
- *State:* D10 refuses local AI while any job is RUNNING.
- *Options:* (a) keep D10, so Local runs only when the queue is empty; (b) allow Local on an explicit click at
  below-normal priority with capped threads (for example 4) and a warning when free RAM is under 8 GiB; (c) offer only
  the Worker arm while a job runs.
- *Tradeoffs:* (a) is safest, but with the idle runner Local almost never runs. (b) is useful and fits the owner's
  warn-don't-block preference, at some risk of slower generation on CPU-heavy stages. (c) is simple but loses the
  private option when the owner most uses Review.
- *Recommendation:* **(b)**, with Worker as the default arm while a job runs.

**OD-4. Showing suggestions versus clean evidence.**
- *What:* a suggestion shown before rating anchors the owner's choice and weakens it as evidence.
- *State:* there is no suggestion UI yet.
- *Options:* (a) always show; (b) never show until after rating; (c) hold back a fixed random 25% per image digest,
  showing those right after the rating is saved.
- *Tradeoffs:* (a) is the most useful but gives no clean qualification signal. (b) is the cleanest evidence but adds
  nothing to review. (c) costs a quarter of the help and gives unbiased evidence plus a usefulness measure.
- *Recommendation:* **(c).**

**OD-5. Gate values.**
- *What:* the numbers a model must reach before Smart Review may label its suggestions as qualified.
- *State:* VL-242 §6 gates are proposed and unapproved.
- *Options:* (a) adopt the VL-242 §6 proposals as written; (b) set gates after the first 200 held-back rows show the
  base rates.
- *Tradeoffs:* (a) is fast and was designed for this schema, but on harness labels. (b) fits the real discard mix but
  delays any qualified label.
- *Recommendation:* **(b)**. Nothing in this package needs a qualified label to be useful.

**OD-6. Explicit images and the worker model.**
- *What:* what happens if the default Qwen refuses many explicit outputs.
- *State:* only `qwen3.5:4b-q4_K_M` is in `VISION_MODELS`. The abliterated variant is installed and its tag lists
  vision.
- *Options:* (a) count refusals as "no suggestion" and route those images to Local; (b) also approve the abliterated
  variant as a second vision arm after its own one-picture check.
- *Tradeoffs:* (a) changes nothing but leaves gaps on the worker. (b) closes the gaps but adds an arm to compare and
  approve.
- *Recommendation:* **(a) now.** Decide (b) when the report shows the refusal rate.

**OD-7. Firewall attestation.**
- *What:* whether the existing D19 attestation command stays.
- *State:* D19 requires an attestation bound to the build and executable before local Preview.
- *Options:* (a) drop it, so the live check (4.2) alone warns; (b) keep it as an optional "I added the rule" record
  beside the live check.
- *Tradeoffs:* (a) is the simplest, one less step. (b) keeps an audit line but duplicates the check.
- *Recommendation:* **(a).**
