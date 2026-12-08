# PHONE-BATCH: batch clips and batch fixes from the phone (design)

Status: open

Status: design accepted by the owner 2026-12-01 (section 10: OD-B1 to OD-B11 as recommended). Slice status: **PB-1
built** on branch `claude/phone-batch-pb1` (phone only, REVIEW_GATEWAY section 41; no feature contributes to Do ▾ yet, so it
is hidden until a PC offers an action); **PB-2 built** on branch `claude/phone-batch-pb2` (REVIEW_GATEWAY section 42); **PB-3a built** on branch `claude/phone-batch-pb3a` (REVIEW_GATEWAY section 43); **PB-3b built** on branch `claude/phone-batch-pb3b` (REVIEW_GATEWAY section 44); **PB-4 built** on branch `claude/pb-4` (REVIEW_GATEWAY section 41.1; phone only); **PB-5 built** on branch `claude/pb-5` (REVIEW_GATEWAY section 44.1; the gateway needs a redeploy).
Written by Claude Code, Sonnet 5.5, from the repository on 2026-11-30 (branch base `de1a2afc`). Nothing was run
against the app, a phone, the gateway, ComfyUI or the GPU. One model wrote it; section 9 is self-critique, not an
independent review.

## 0. Summary

Owner request (2026-11-30): select several pictures in the gallery and make a clip from each with the same settings; in
Rework, select several and apply **Fix face**, **Fix hands**, **Fix both** or **Tweak prompt**; when a whole batch has
the same problem, move through it quickly and queue the work together.

| Package | What the owner gets | Needs | Estimate (product + tests, lines) |
|---|---|---|---|
| **PB-1** Select many | Long press in a run, a batch group or a lane; **Do ▾** on the selection | none | 280 + 180 |
| **PB-2** Batch Make clips | One clip sheet for N pictures; N jobs, one group | PB-1 | 750 + 450 |
| **PB-3a** Batch fixes | One fix and one settings sheet for the selection | PB-1 | 320 + 250 |
| **PB-3b** Batch Tweak prompt | Add, remove, replace words; preview per picture | PB-3a | 520 + 350 |
| **PB-4** Step-through (optional) | Full screen, one tap per item, queue at the end | PB-2, PB-3 | 350 + 200 |
| **PB-5** Cancel a batch's waiting jobs (optional) | One button instead of cancelling one at a time | PB-2 or PB-3 | 200 + 150 |

No new queue, runner, store or compiler. Every job is compiled by an existing compiler and admitted through
`admit_phone_records` → `JobService.submit_njrs` (fixes through `submit_reprocess_njrs`, which ends there).

## 1. What exists today (checked in code)

Paths: `static/` is `services/review_gateway/review_gateway/static/`.

| Capability | Where | Limit that matters here |
|---|---|---|
| Batch select in a run grid and a `batch:<id>` group: long press, **Select all**, **Select undecided**, **Delete ▾**, **Keep ▾**, **Apply to N**, one Undo | `static/features/inbox/select.js` | Decisions only, at most 500. The code is inside the `inbox` feature, so no other feature can import it |
| Lane list select: a **Select** button (no long press), **Select all**, **Move to…**, **Mark done**, **Delete** | `static/features/lanes/lanes.js` | No actions; at most 500 |
| **Fix all N**: N prepares (4 at a time), one combined summary, N confirms; **Rate these N** | `static/features/lanes/fix.js` | Waiting Rework items only, each its **own** decided fix, no settings sheet (uses the last-used settings), at most 50 |
| Clip variants: one picture, 2 to 4 values of one setting, one `stablenew.batch.v1` descriptor, one admission | `src/app/phone_control/clips.py` `_make_video`, `clip_assembly.py` | One source picture |
| A control compiles many jobs and admits them in one call | `run_pack.py`; `GatewayActions._admit_compiled` | At most 250 jobs per admission (`MAX_PHONE_JOBS`); a receipt lists the first 64 job ids |
| A control resolves a list of items itself and re-hashes each | `lane_ops.py` `_resolve` | Target is `{lane, items ≤ 50}` |
| One `action_request` per item: prepare, confirm with the revision, or `queue` for an away PC | `src/app/review_gateway_actions.py` | Gateway holds at most 1,000 unanswered requests per phone |
| Prompt edit of one picture: whole new prompt, **Regenerate** (same seed) or **Rework** (img2img), term diff | `src/app/phone_control/prompt_edit.py` | No add / remove / replace operations |
| **Tweak prompt** adds up to 200 characters to one picture's prompt | `AppActionCompiler._prompt_tweak` | Add only |
| Publisher groups items by the named batch in `provenance.metadata.batch` | `review_gateway_publish.py` `job_batch_reader` | Only a batch with a `name` |
| A phone rework result is placed beside its original | gateway `store.py` (`parent`); `REWORK_ACTIONS` | Overrides any batch group of the result |
| Waiting jobs are cancelled one at a time from the Queue tab | `phone_control/queue_ops.py` | No batch cancel |
| Desktop Review re-works one or many; the desktop Video Workflow tab batches up to 25 sources | `review_batch_service.py`, `video_workflow_batch.py` | Desktop only |

Four facts that shape the design:

1. **There is no per-picture motion suggestion today.** With **Motion words** empty, the clip gets the chosen motion
   preset's phrase (none without a preset). What differs per picture is the **prompt**: with the Prompt field empty
   each clip uses its own picture's recorded prompt. The only per-picture motion suggestion is the AI ask **Motion
   ideas ▸ Suggested**, one picture at a time, which the owner picks from. See OD-B7.
2. **Every phone fix already carries a Review batch of one.** `prepare_review_batch` writes `review_batch` and
   `batch_id` on each job. Adding `metadata.batch` to such a job makes History read it as **ambiguous** and drop it from
   every batch (`src/queue/batch_membership.py`). Fix batches must not use that key.
3. **There is no usable clip time estimate.** `estimate_seconds` groups history by stage chain only, so engines and
   lengths are mixed, and it has no video figure (it would assume 30 s).
4. Page files have caps (core 300 lines, features 400, hard 500) and a feature imports only its own folder and
   `core/`. `features/clips/sheets.js` is already 379 lines.

## 2. Rules for all packages

- **Phone layout.** A screen that shows a picture or clip gives it at least 75% of the height under the header, with at
  most two thin chip rows. Sheets open in place. Grids and lane lists keep one bottom bar of one line.
- **Warn and run.** Size, time, queue length and experimental engines are shown; none refuses. Only real blocks refuse
  (missing or changed file, unsupported operation, the licence tick, the transport bounds).
- **Per item.** One item that cannot be done never stops the others. Skipped items are named with the reason.
- **Nothing is queued by selecting.** Only **Queue** on a summary, or **Queue when the PC is back** (RG-160).
- **Cap:** 50 items per action batch (OD-B1). With more selected, the bar says "Actions take 50 at a time"; the first
  50 in screen order are sent and the rest stay selected.
- **Public repo.** Fixtures use made-up ids and placeholder pictures; no addresses and no explicit material.
- **Rollout.** Gateway first, then the PC. A new health feature per package; an older side shows today's screens.

## 3. PB-1: Select many in a lane

### 3.1 Flow

- **One gesture everywhere:** long press starts selecting, taps add or take away, ✕ stops. Run grids already do it;
  lane lists gain the long press and keep their **Select** button.
- **Header:** "N selected", **Select all**, and **Select undecided** (grid) or **Select waiting** (lane). In a batch
  group or a run, Select all means every item of that screen; in a lane it means every listed item, pages included.
- **Bar:** one line. Grid: **Delete ▾ · Do ▾ · Keep ▾**. Lane: **Move to… · Do ▾ · Mark done · Delete**.
- **Do ▾** opens a sheet in place, only on a phone with the `queue` grant. Each entry says how many it applies to:

```
┌──────────────────────────────┐
│ Do with 14 selected          │
│ Make clips            12 of 14│   2 are clips
│ Fix face              11 of 14│
│ Fix hands             11 of 14│   1 model can't, 2 are clips
│ Fix both              11 of 14│
│ Tweak prompt          12 of 14│
│ Step through ›               │   PB-4
│                      [Cancel]│
└──────────────────────────────┘
```

- Counted out on the phone: clips (for picture actions), items already waiting for the same action, and what a lane
  item lists as `unavailable`. A grid item does not carry that list, so the PC refuses it per item later.
- A stage group acts on its final. Selection stays when a sheet is cancelled and ends when something is queued.
- Selecting across two screens or two runs is not offered.

### 3.2 Contract, files, tests

Phone only; no wire change.

| File | Change |
|---|---|
| `static/core/select.js` (new) | Selection state and the long-press handling, moved from `inbox/select.js` |
| `static/core/slots.js` | New slot `select.actions` (adding a slot is a core change) |
| `static/features/inbox/select.js`, `inbox.js` | Use `core/select.js`; add **Do ▾** |
| `static/features/lanes/lanes.js`, CSS | Long press, **Do ▾**, **Select waiting** |
| `tests/phone_e2e/test_batch_select.py` (new) | Long press in grid, batch group and lane; scrolling does not select; Select all spans lane pages; counts exclude clips, waiting and unavailable; no **Do ▾** without `queue`; bar is one line at 375×812 and 412×915 |

Existing `test_run_grid.py`, `test_review_lanes_view.py` and `test_core_registry.py` stay green. With no contributor,
**Do ▾** is hidden, so PB-1 alone changes only the lane long press.

Estimate: about 280 product (150 of it moved) and 180 test lines.

## 4. PB-2: Batch Make clips

### 4.1 Flow

1. Select pictures, **Do ▾ → Make clips**.
2. The **Make a clip** sheet, titled "Make 12 clips", with the same fields: engine, length, motion preset, motion
   words, prompt (under Advanced), seed, smoothing, helper LoRAs, licence tick where the engine needs it. **Motion
   ideas** opens saved and kept phrases; the per-picture AI **Suggested** list is not offered. No "Try variants".
3. A line under Prompt: "Empty: each picture's own prompt". Typed words: "The same prompt for all 12 pictures".
4. **Ask the PC** → one summary:

```
Make 11 clips                       (1 of 12 skipped)
Wan2.2 A14B full picture · 5.1 s · Gentle motion
Each picture's own prompt · new seed each · smoothing on
Skipped: 1 has no recorded prompt            [See which ▸]
About 1 h 20 min of GPU time · runs after 3 queued jobs
⚠ warnings, each once
[Cancel]                                          [Queue 11]
```

5. Receipt: "11 clips admitted. They arrive as one group." with **Open Queue**.

With the PC away: **Queue when the PC is back** saves one `queue` step; skipped items and warnings show on its receipt.

### 4.2 Contract

One new control, **`clip_batch`**, rather than N item actions: the jobs are admitted all at once, there is one summary,
one revision, one waiting record and one thing to cancel.

| Member | Value |
|---|---|
| `target` | `{items: [{library_id, sha256}]}`, 1 to 50, unique (a new branch of `control_target`) |
| `params.step` | `prepare`, `confirm`, `queue` |
| `params.settings` | The `make_video` set and the helper keys, checked per picture as today. `variants` is refused |
| `receipt.result.clip_batch` | `{item_count, queued_count, skipped: [{library_id, sha256, detail}] (≤ 50), estimate_s?}` |

**Compile.** For each item: resolve and re-hash it (`_resolve`, moved out of `lane_ops.py` to be shared), then the same
per-clip code as `_make_video` (extracted, not copied), so equal values give the job a single **Make a clip** gives.

**Seed** (OD-B3). Absent: each picture gets its own new seed. A number: that seed for every picture. Drawn seeds stay
out of the revision, as today.

**Length and engine** resolve per picture against the one chosen engine, so every clip has the same length. The default
engine is the recommended one; each picture's crop warning is its own and warnings are merged.

**Batch descriptor.** Every job carries `stablenew.batch.v1`: `batch_kind: video_workflow`, one `batch_id`,
`source_index` the position in the selection, `source_count` the number selected (a skipped item leaves a gap), `name`
"Clips: <preset or engine> · N pictures". The name must **not** begin with "Clip variants", which opens the variant
compare view. History shows one Video Workflow batch; the inbox one group (clips have no rework parent). No prompt
words go into the name. Because the batch is named, Learning's decision rates will count it as a batch row, as they
already do for clip variants.

**Warnings.** A summary carries at most 8, and Queue records every compiled warning as accepted, so 50 per-picture
crop warnings would be accepted unseen. The handler therefore folds warnings of one kind into one entry ("5 pictures
will be cropped by more than 5%") before the summary, and refuses nothing for them. Known limit, shared with pack runs
and variants: each job records the whole batch's warnings, not only its own.

**Admission.** One `admit_phone_records` call, `NORMAL` priority, end of the queue, deterministic job ids from the
receipt. All compiled jobs are admitted or none. Consecutive clips of one engine run back to back, so the A14B warm
hold applies from the second clip.

**Refusals.**

| Scope | Examples | Effect |
|---|---|---|
| Item | `choice_unavailable`, `source_changed`, `not_an_image`, `prompt_required`, `compile_failed` | Listed in `skipped`; the others queue |
| Whole request | `setting_invalid`, `setting_unknown`, `attest_required`, `video_unavailable`, every item skipped | Nothing queued, reason shown |

The skipped list is part of the compiled identity: if it differs at confirm, the answer is `summary_changed` with the
new summary.

**Licence tick** (LTX-2.5, OD-B8): one tick, with the picture count beside the sentence; recorded on each job.

**Time warning.** `estimate_s` is the median run time of recently completed jobs with the same workflow id and frame
count, times the job count. With fewer than 3 samples the summary says "No time estimate yet". Over 1 hour it is
shown as a warning line; it never refuses. It travels in `result`, not in the summary lines, so a changed median does
not force a second confirm.

**Cost of compiling.** The compile runs on the PC's outbox reader. A single Make Video prepare took a median 0.14 s
(2026-11-29, section 27 of the gateway document), so 50 is about 7 s for prepare and again for confirm, during which
other phone requests wait. Preparing also writes each prepared source, as a single prepare does.

### 4.3 Files, tests, size

| File | Change | Lines |
|---|---|---|
| `src/app/phone_control/clip_batch.py` (new) | Handler: resolve, compile per item, summary, descriptor | 220 |
| `clips.py`, `lane_ops.py`, `registry.py` | Extract the per-clip compile and item resolver; register | 80 |
| Clip time estimate (new small module over the job repository) | Bounded read, no write | 70 |
| `review_gateway_protocol.py`, schema, gateway `contract.py` / `store.py` | Control, target, params, result; feature `clip_batch` | 160 |
| `static/features/clips/batch.js` (new), `sheets.js` | The sheet takes one item or many; keep both under the cap | 220 |

Tests (`tests/app/test_phone_control_clip_batch.py`, `tests/phone_e2e/test_batch_clips.py`, hermetic): one picture in a
batch of one equals the single Make Video job except ids, seed and descriptor; one admission for N; History membership
is one `video_workflow` batch; the name is not a variant group; per-item refusals leave the rest; all refused queues
nothing; confirm after a file changed answers `summary_changed`; resent confirm admits once; `queue` step; 51 items
refused by the codec; experimental opt-in recorded on every job and no accepted warning is missing from the summary;
per-picture prompt used when the field is empty;
estimate absent with too few samples; older gateway or PC shows no **Make clips**.

Estimate: about 750 product and 450 test lines.

## 5. PB-3: Batch fixes and Tweak prompt in Rework

Available wherever PB-1 selects, the Rework lane included. **Fix all N** stays: it runs each item's own decided fix.

### 5.1 PB-3a: Fix face, Fix hands, Fix both

1. **Do ▾ → Fix hands** opens one settings sheet from the offline descriptors (catalog `actions`): each field reads
   "As each picture has it"; only changed fields are sent. Last-used values are filled in, as today.
2. N `prepare` requests, 4 at a time, then one combined summary: "11 jobs · Fix hands · runs next", changed settings,
   warnings once, and the items that cannot be fixed with the PC's reason.
3. **Queue 11** sends 11 `confirm`s, each naming its own prepared record and revision. One answered `summary_changed`
   is not queued and gets **Check ▸**, exactly as Fix all.

With the PC away: N `queue` steps in the phone outbox, skipping items already waiting for that fix.

Fixes stay at `HIGH` priority, so 50 of them run ahead of queued normal work, such as a pack run. The summary says
"Runs before N queued jobs" (OD-B9).

**Batch reference.** `params.batch: {id (uuid), index, count}`, optional on `prepare` and `queue`, kept with the
prepare in the PC's ledger so the confirm compiles with it. On the PC:

- `prepare_review_batch` takes an optional batch id and count, so the N jobs share one `review_batch.batch_id` and
  History shows one **Review** batch. Without them it behaves as today.
- The reference is recorded in the job's `phone_control` provenance.
- `metadata.batch` is **not** written (section 1, fact 2).

**Inbox:** no new group. Each result sits beside its original for the Keep original / Keep rework compare, as today.

| File | Change |
|---|---|
| `static/features/batch/` (new) | Contributes the fix entries to `select.actions`; settings sheet; the ask/summary/confirm loop |
| `static/features/lanes/fix.js` | **Fix all** hands its items to the same loop over a bus event |
| `review_gateway_protocol.py`, schema, gateway | `params.batch`; feature `phone_batch` |
| `review_gateway_actions.py`, `site_phone_preview_host.py`, `review_batch_service.py` | Keep and pass the reference |

Tests: N requests with their own revisions; changed settings reach every job; one refused item leaves the rest; a
changed summary is not queued; offline saves N once each; shared Review batch id and unambiguous membership; an
untouched single fix queues the same job as before; Fix all still works. Estimate: 320 product (about half moved from
`fix.js`), 250 test.

### 5.2 PB-3b: Tweak prompt across different prompts

Every picture has its own prompt, so the batch sends **edits**, not a replacement prompt. The PC applies them to each
picture's recorded prompt; the phone never rewrites prompts itself.

| Setting key (on `prompt_edit`) | Meaning |
|---|---|
| `replace_from`, `replace_to` | Replace a word or phrase wherever it appears as whole words; one pair |
| `remove` | Comma-separated terms to take out |
| `add` | Comma-separated terms to add at the end |
| `negative_add` | Terms to add to the negative prompt |

Rules (`src/review/prompt_ops.py`, pure):

1. Order: replace, then remove, then add.
2. A prompt is read as comma-separated terms. Matching ignores case and a term's weight wrapper, so `(blue eyes:1.2)`
   matches "blue eyes" and keeps its weight when replaced.
3. **Remove takes whole terms only.** "eyes" does not cut into "bright blue eyes"; the preview says "inside a longer
   phrase: left as it is", and Replace is the tool for that.
4. Add skips a term already there.
5. `<…>` tags are never matched or changed. The new words follow the file-tag rule of section 12 of the gateway
   document.
6. A picture the edits do not change is refused `no_change`; one whose result would exceed 4,000 characters is refused,
   never cut. A model that takes no negative prompt reports "set by this model".
7. `positive` / `negative` (whole replacement) are refused together with these keys.

**Mode** (OD-B10): default leaves `mode` unnamed, so each picture takes **Regenerate** (same seed, so only the words
differ) where its history allows and **Rework** (img2img of this picture) otherwise. Choosing a mode applies it to all;
a picture that cannot is refused with the reason. The summary counts both kinds.

**Preview per picture.** Each prepare returns that picture's resulting prompts as an extra descriptor member
(`preview`, beside the recorded `value`) and the existing term diff:

```
Tweak 9 prompts          6 new pictures, same seed · 3 reworks
▫ + sharp eyes  − blurry                         [✓]  ▸ full prompt
▫ + sharp eyes  ("blurry" not found)             [✓]  ▸
▫ No change: already there                        —
▫ Not possible: its seed was not recorded         —
[Edit words]                        [Cancel]      [Queue 8]
```

Unticking a row leaves it out. **Queue** sends one confirm per ticked row.

**Inbox and History.** These results do not replace their originals (a prompt edit is not put into compare), so they
would land in N run folders. The job records `phone_batch: {schema: "stablenew.phone-batch.v1", batch_id, name}` and the
publisher's batch reader uses it for the inbox group, ahead of any `batch` the source carried. Name:
"Tweaked prompts · N pictures", never the words. History groups only the rework-mode jobs (the shared Review batch);
regenerated ones are not a History batch, because adding a batch kind is not worth it here.

Files: `prompt_ops.py` (new, 130), `prompt_edit.py` (+70), publisher reader (+30), protocol/schema (+40),
`static/features/batch/tweak.js` (new, 250). Tests: a table for the rules (weights, tags, whole words, order, no
change, limit); each picture's own prompt is the base; preview equals the compiled job's prompt; confirm equals
prepare; mixed modes; untick; inbox group formed; `prompt_edit` without these keys unchanged. Estimate: 520 product,
350 test. An older PC answers `setting_unknown`, shown as "Update the PC app".

## 6. PB-4 (optional): Step-through

Select, **Do ▾ → Step through** (or **Step through** on a run or lane with nothing selected: its first 50).

```
┌──────────────────────────────────┐
│ ‹ 4 / 20 · 3 marked        [Done]│  header
│                                  │
│     the picture, full screen     │  at least 75%; tap = zoom
│                                  │
│ [Face][Hands][Both][Tweak][Clip] │  row 1: one tap marks and moves on
│ [‹ Back]        [No action  ›]   │  row 2
└──────────────────────────────────┘
```

- A tap **marks** and advances. A mark can be changed by going back. One action per item.
- Nothing is sent while stepping. Marks are kept on the phone and survive a reload.
- **Done** lists the counts ("Fix hands 7 · Fix face 3 · Clip 4"). Each action kind then gets its PB-2 or PB-3 settings
  sheet and summary, one after another; each can be skipped. The kinds share one batch reference where section 5 uses
  one; clips make their own clip group.
- Keep and Delete are not on this screen: triage already does them, and mixing a decision into a work list would need
  its own Undo.

Files: `static/features/batch/step.js` (new) and CSS; no wire or PC change. Tests: heights at both sizes; marks
survive reload; nothing sent before **Done**; each kind reaches its sheet with exactly its items. Estimate: 350
product, 200 test.

## 7. Undo, and PB-5 (optional)

A decision can be held and undone because nothing has run. A queued batch cannot: some jobs may already be running or
finished.

| Stage | What takes it back |
|---|---|
| Before **Queue** | Cancel; nothing exists |
| Waiting for the PC (offline) | Cancel the request or requests, as today |
| Admitted, not started | Queue tab, one at a time; **PB-5** adds **Cancel waiting jobs of this batch** |
| Running or finished | Nothing is undone: stop the running job from the Queue tab; delete results by review |

**PB-5:** `queue_op` gains `target: {batch}` with `op: cancel`, prepare and confirm. The PC finds the queued jobs by the
batch id in their provenance and uses `remove_queued_jobs`, which never touches a started job. The summary says how
many are waiting, running and done. Offered on the batch receipt and on a batch group. Estimate: 200 product, 150
test.

*Built*: REVIEW_GATEWAY section 44.1. As designed; the gateway lists the feature `queue_batch`.

Known limit: a picture sent for rework stays marked ↻ if its job is later cancelled (the mark is derived from the phone
request, not the job). It can still be decided from the grid. Clearing the mark on cancel is not designed here.

## 8. Order, overlap and models

- Order: PB-1, PB-3a, PB-2, PB-3b, then PB-4 and PB-5 if wanted. PB-3a is the smallest useful step.
- **Run one at a time with** PHONE-MOTION PM-3 (it edits the Make a clip sheet, `clips.py` and the schema) and
  CLIP-REVIEW CR-2 to CR-4 (the gateway page and schema). Batch **Follow a movement** is not designed here; if PM-3
  lands first, **Make clips** keeps to prompt-only engines.
- The orchestrator assigns the `REVIEW_GATEWAY.md` section numbers. No `STATUS.md` edit until a package closes.
- Each phone-visible package goes to the staging gateway, with seeded fixtures, before the owner's phone.
- Execution class: Standard (existing paths). Model recommendation per package: PB-1 and PB-4 Sonnet 5.5 Medium
  (Codex GPT-6.1 Sol Medium); PB-2, PB-3 and PB-5 Sonnet 5.5 High (GPT-6.1 Sol High).
- Controller surface: PB-3a touches `review_batch_service.py` (one optional argument); no ratcheted controller grows.
- Validation: focused tests above, then `python tools/ci/run_pr_gate.py`; no GPU, ComfyUI or model.

## 9. Risks and weak points

| Risk | Mitigation |
|---|---|
| A wrong setting now costs N jobs | One summary with the count and time; PB-5; start with a small selection |
| A large confirm blocks the outbox reader for several seconds | Cap 50; measure on staging before raising it |
| One `summary_changed` makes a whole clip batch confirm again | Cheap: the new summary is one tap. Fix batches stay per item |
| The estimate is a median of different pictures and a cold start is not in it | Labelled "about"; omitted with too few samples |
| Term rules miss prompts written as sentences | Replace works on phrases; the preview shows every result before queueing |
| 50 `HIGH` fixes starve a queued pack run | Said in the summary; OD-B9 |
| Not verified: long press on a lane row against the phone's own gestures; compile time for 50 | Check on staging and the real phone |

## 10. Owner decisions (all accepted as recommended, 2026-12-01)

| ID | Question | Decision |
|---|---|---|
| **OD-B1** | Cap per batch | **50 per action** (as Fix all and Rate these N; the desktop clip batch stops at 25); Keep and Delete stay at 500 |
| **OD-B2** | Does a batch land as one inbox group | **Clips and tweaked prompts: yes. Fixes: no**, each result stays beside its original; History shows one batch |
| **OD-B3** | Seed for batch clips | **A new seed per picture**; a typed seed applies to all |
| **OD-B4** | Tweak prompt operations | **Add, Remove (whole terms), Replace (one pair), Add to negative.** No whole-prompt replacement for a batch |
| **OD-B5** | Is step-through in scope now | **Not now.** Build it after PB-1 to PB-3 have been used |
| **OD-B6** | What Undo means for a queued batch | **No Undo after Queue.** Cancel before it; **Cancel waiting jobs** (PB-5) after; finished results are reviewed |
| **OD-B7** | Per-picture motion suggestion for batch clips | **Not now:** preset or typed words, with each picture's own prompt. Later: an AI pass with a preview per picture |
| **OD-B8** | The LTX-2.5 tick for N pictures | **One tick for the batch**, the count beside the sentence, recorded on each job |
| **OD-B9** | Priority of a large fix batch | **Keep `HIGH`**, as today, and say how many jobs it passes |
| **OD-B10** | Tweak prompt's default mode | **Each picture's best:** new picture with the same seed, else rework |
| **OD-B11** | One atomic request for batch clips, per-item requests for fixes | **Yes:** clips share one descriptor; fixes keep their own revisions |

## 11. Authorization and stop conditions

This document authorizes no implementation. Each package needs the owner's answers that touch it. A package stops and
asks if it finds that sharing a Review batch id changes History's batch triage or retry beyond grouping, or that a
batch compile cannot keep the single-item job identical.
