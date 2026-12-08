# PHONE-CONTROL: the phone app's control layer

Status: open

Status: **design, 2026-11-28. Nothing built.** It is a design assessment under `docs/ai/workflows/DESIGN_REVIEW.md`,
by one model (Claude Code Opus 5.5) with a labelled self-critique (section 12). It is not an independent review. The
package list in section 10 is what the orchestrator fans out. The owner answered every question in section 11 on
2026-11-28, each with the recommended option.

Builds on [PHONE-CORE](PHONE-CORE_installable_offline_phone_app.md) (modules, slots, bus, routes, outbox),
[RG-140](RG-140_phone_actions.md) (prepare, confirm and the revision fingerprint), [RG-160](RG-160_offline_phone_queue.md)
(the choice catalog, the `queue` step and PC-away), [RG-170](RG-170_phone_rating_tab.md) (To rate),
[V1](V1_motion_controls.md) (motion intents, presets, the tweak vocabulary and `continue_clip`),
[LEARN-JOIN](LEARN-JOIN_decision_rates.md), [`LEARNING.md`](../Subsystems/Learning/LEARNING.md) and
[`REVIEW_GATEWAY.md`](../Subsystems/ReviewGateway/REVIEW_GATEWAY.md). Payloads stay in
[`stablenew.review-gateway-sync.v1`](../schemas/stablenew.review-gateway-sync.v1.json).

It **adopts** the PHONE-REWORK-KNOBS contract (orchestrator, 2026-11-28; that slice is being built now on
`claude/phone-rework-knobs-4959e5`) as its first instance. Section 4.9 lists the three additive changes this design
makes to it. Nothing in that contract is reversed.

## 0. Repository identity and evidence

- Repository `destroyer42/StableNew2`. Branch `claude/phone-control-design` from `origin/main` `d787162e`. Docs only.
- Read for this design: the documents above. In the code (read-only): `src/app/review_gateway_{actions,protocol,catalog,sync}.py`,
  `src/app/site_phone_{admission,queue,preview_host}.py`, `src/app/site_pack_catalog.py`,
  `src/pipeline/site_create_settings.py`, `src/generation_profiles/{contract,service,store}.py`,
  `src/controller/app_controller_services/pack_model_batch_recipes.py`, `src/video/motion_presets.py`,
  `src/learning/execution_controller.py`, `src/ai_assist/{service,contracts}.py`, and the gateway's
  `services/review_gateway/review_gateway/{phone_app,store,contract,static_files}.py`, `static/core/*` and
  `static/features/*/feature.js`.
- **Not verified:** any running code, the live phone, the deployed gateway or staging. The line numbers quoted come from
  that one reading on `d787162e`.

Facts from the code that shape the design:

| # | Fact | Where |
|---|---|---|
| F1 | Every phone action is an `action_request` outbox record bound to **one library item** (`library_id`, `sha256`). The gateway requires exactly `_ACTION_FIELDS`. | `phone_app.py:69`, `:264`; `store.request_action` `:785` |
| F2 | The action list is repeated in four places: PC `review_gateway_protocol.py` (`ACTIONS` and the slice sets, `:40`–`:145`), gateway `store.py:49` `PHONE_ACTIONS`, the schema `$defs.action_name`, and the phone `core/catalog.js:7`. | |
| F3 | The RG-160 choice catalog holds `models`, `warnings`, `ratios`, `video` and readiness only: **no samplers and no numeric bounds**. It is limited to 60 KiB and rebuilt every 15 s. | `review_gateway_catalog.py:35`–`:146`, `review_gateway_sync.py:86` |
| F4 | A settings description and validator **already exist** for the Operator Site's PromptPack Create: `describe_settings` and `validate_settings` over model, VAE, sampler, scheduler, steps, CFG, width, height, seed, sub-seed, strength and loop count. They refuse out-of-range values; they do not clamp. | `src/pipeline/site_create_settings.py` |
| F5 | The Operator Site already compiles a PromptPack with typed overrides through the native Add to Job and Preview path (`PhonePreviewHost.compile_pack`, `SitePackCatalog`). | `site_phone_preview_host.py:76`, `site_pack_catalog.py` |
| F6 | **"Recipe" already means a generation profile**: the model picker's favourite or first Research profile (`GenerationProfileService.plan_for_model`). Operator-owned **Custom** profiles are versioned, immutable per revision, bound to one model, and stored under `profiles/custom/<id>/r0001.json`. | `generation_profiles/contract.py:10`, `service.py:396`, `pack_model_batch_recipes.py:1` |
| F7 | Motion presets are built-in, versioned data (`MotionPreset`: subtle, gesture, walk, dance). There are no user presets. | `src/video/motion_presets.py:54`–`:67` |
| F8 | Learning submits through `submit_experiment_jobs` from a frozen experiment snapshot; the proposals' **Queue Selected** lives in a Tk window. There is no Tk-free facade a phone path could call yet. | `learning/execution_controller.py:376`, `gui/views/model_evidence_window.py:1523` |
| F9 | The AI worker's typed suggestion kinds already include `prompt_rewrite`, `target_fit_advice`, `slot_proposal` and `motion_phrase`. Every result goes through `checked_suggestion`. | `ai_assist/contracts.py:92`, `gui_v2/ai_suggestion_view.py:65` |
| F10 | The phone has no tab bar and no settings-form renderer. A feature may import only from its own directory and `core/`. Adding a slot is a core change. Caps: core files 300 lines, features 400, hard 500. | PHONE-CORE 2.2, `core/slots.js` |
| F11 | RG-170 kept rating submissions out of the decision outbox on purpose, because the outbox parser is the hardened item-bound path. | RG-170 "Where the design differs" |

## 1. The decision, invariants and success

**Owner outcome.** From the phone, the owner can see what a picture or clip was made with, change the settings that
matter, run it again, and understand what to change next. They can edit prompts, run a pack with changed settings,
try clip variants, save a settings bundle under a name and use it again, start a Learning test and rate it, ask the AI
for help, and see and steer the queue. It should all feel like one app built around the review he already does on the
phone.

**The design decision.** How to grow the phone from a fixed set of one-tap actions into a control surface without:

- a second compiler, queue, admission path, settings authority or recipe store;
- hard-coding a form per action in the phone, so every new setting is a phone release;
- breaking the hardened item-bound outbox path or the RG-140 and RG-160 guarantees.

**Invariants (binding on every package).**

1. Canonical path: `Intent → Compiler → NJR → JobService → Queue/Repository → PipelineRunner.run_njr`. The phone sends
   intents. The PC validates, compiles with **existing** compilers and admits only through `admit_phone_records` into
   `JobService.submit_njrs` (or `submit_reprocess_njrs`). The phone never builds an NJR.
2. The gateway is store and forward: it validates shapes and scopes, holds records and serves catalogs, and decides
   nothing.
3. The PC is the only authority on values: bounds, defaults, model and engine lists, recipes. The phone renders what the
   PC publishes and the PC checks it again on arrival.
4. No paths and no free-form identifiers cross. Items go by library id plus SHA-256; everything else by an opaque
   catalog id the PC resolves against its own current lists.
5. One outbox model (PHONE-CORE 3.5): phone L1, gateway L2, PC ledger L3, one idempotency key per tap.
6. Warn, don't block. Out-of-range numbers are clamped and shown; only certain failures refuse.
7. No quotas (RG-140 Q3); only technical bounds.

**Success looks like:** the owner's example works end to end: Rework → open **Adjust** → raise Denoise → the summary
reads `Denoise 0.35 → 0.55` → Queue → the result lands beside the original in compare, with the changed settings under
it, and a "not what you wanted?" line offers a next step.

## 2. Approaches considered

| Approach | Trade-off | Verdict |
|---|---|---|
| **A. Hand-built phone forms per action** | Fast for the first one. Every new setting is a phone, PC and schema change, and four action lists (F2) drift further. | Rejected: fails the expansion goal. |
| **B. Descriptor-driven controls on the existing action protocol** (chosen) | The PC publishes versioned settings descriptors; the phone renders one generic form; every request carries `settings`; the PC validates, clamps and compiles through existing compilers; the prepare and confirm summary shows the changes. Item-less work (packs, recipes, Learning, queue, AI) gets one new record kind with the same prepare, confirm and queue steps. | Chosen. It generalizes PHONE-REWORK-KNOBS without changing it, reuses F4, F5, F6 and F9, and keeps the hardened item path untouched. |
| **C. Embed the Operator Site's Create in the phone** | Reuses a full UI. It is a different trust model (hosted relay, eight-hour lease, PC browser tab), it cannot work while the PC is away, and it duplicates the phone's review flow. | Rejected. Its **compile** path (F5) and settings module (F4) are reused; its UI is not. |
| **D. Send NJR fragments from the phone** | Most flexible. It breaks invariant 1 and makes the phone a compiler. | Rejected. |

## 3. The workflows, mapped to screens

Each row is one owner workflow. "Kind" is the request the phone sends (section 5). "Offline" says whether it works with
the PC away through RG-160's `queue` step ("one tap, warnings after").

| # | Workflow | Where it starts | Screen | Kind | Offline |
|---|---|---|---|---|---|
| W1 | **Rework with settings**: denoise, CFG, steps, sampler, seed keep or new, words to add; see what the original used and what will change | Item view, action row | Rework sheet with **Adjust** (S2) | `action_request` (`fix_*`, `another_model`, `aspect_ratio`, then `prompt_tweak`, `more_like_this`) + `settings` | yes |
| W2 | **Edit the prompt of one item** and regenerate | Item view, **Prompt** | Prompt editor (S3) | `action_request` `prompt_edit` | yes |
| W3 | **Edit prompts in a pack** and run it with changed settings | Create tab → pack | Pack screen, row editor (S5) | `control_request` `run_pack` | yes |
| W4 | **Pipeline and generation settings** for a run: model, sampler, scheduler, steps, CFG, size, seed, batch runs, stages on or off | Pack screen, any rework sheet | The same generic form (S2) | the request's `settings` | yes |
| W5 | **Clip experiments**: engine, length, prompt and motion, preset, seed; 2 to 4 variants side by side; Continue | Item view (image) **Video**; clip view **Continue**, **Again with changes** | Clip sheet (S6), variants compare | `action_request` `make_video`, `rerun_clip`, `continue_clip` + `settings`, `variants` | yes, except `continue_clip` (V1-6 C7) |
| W6 | **Recipes**: save the current settings under a name, reuse them on images and clips | Any settings form: **Recipes** | Recipe chip row, save sheet, More → Recipes (S7) | `control_request` `recipe_save`, `recipe_delete` | save yes |
| W7 | **A Learning test from the phone**: pick a variable and values, queue it, rate it in To rate | Item view **Test a setting**; Create → **Suggested tests** | Test builder (S8) | `control_request` `learning_experiment`, `learning_proposal` | yes |
| W8 | **AI help**: prompt suggestions; "why didn't this work, what next" on a rework | Prompt editor **Suggest**; compare view **What next?** | Suggestion sheet (S9) | `control_request` `assist` | no (needs the answer) |
| W9 | **Status and queue control**: what runs, what waits, pause, resume, cancel, run next, retry | Queue tab | Queue screen (S4) | `control_request` `queue_op` | no (state would be stale) |

### 3.1 W1 in detail: the owner's example

1. The owner opens a picture and taps **Rework** (or Fix face, Another model, Aspect ratio).
2. The sheet shows the action's basic settings, collapsed under **Adjust** (as in the knobs contract). Each field shows
   **this picture's value** (what the original used), the value the PC will use, and a one-line help. Example for
   img2img: Denoise, CFG, Steps, Sampler, Seed (Keep or New), Add to prompt. **More** opens the advanced ones (scheduler,
   ADetailer confidence and so on).
3. The hint line under the fields comes from the descriptor (`hint`): "Not enough change? Raise Denoise. Lost the face?
   Lower Denoise or raise Steps." With the AI worker available, **What next?** (W8) is shown beside it.
4. **Queue** prepares. The summary lists every changed value as `original → new`, any clamped value as
   `Steps 120 → 80 (highest allowed)`, the job count, the queue position and the N1 warnings. Confirm queues it.
5. The result arrives in compare (PHONE-FAST) with the changed values under it, read from the result's provenance.
   **Again with changes** reopens the sheet with those values filled in, so the owner can walk a setting up or down.

Where "the original used" comes from: online, from the prepare answer (`settings_resolved`, 4.9); offline, from the
item's own **More info** lines where known, otherwise "not known offline".

### 3.2 The rest, briefly

- **W2 Prompt.** The editor shows the positive and negative prompt the picture recorded, editable in full. Two modes,
  owner decision Q1: **Regenerate** (from the recipe with the same seed, through `HistoryVariationDraft.with_edits` and
  `compile_history_variation`, single-stage txt2img) or **Rework this picture** (img2img with the prompt replaced,
  `prompt_mode="replace"`). The settings form (W4) sits under it.
- **W3 Pack.** The PC publishes the visible packs and their rows (prompt text, bounded). The owner picks rows, edits a
  row's prompt for this run, sets the run's settings and recipe, and sees "N jobs" before queueing. The pack file is not
  changed (owner decision Q2). Compile is the Operator Site's path (F5): `PhonePreviewHost.compile_pack` with typed
  overrides, then the normal Preview, then admission.
- **W4 Settings.** Not a screen of its own: every settings form is the same renderer over a descriptor set. "Change
  pipeline settings" means the settings of what is queued; the desktop's saved defaults stay on the desktop (Q3).
- **W5 Clip lab.** Engine (approved first; experimental behind **Show experimental** with its warning, and LTX-2.5's
  attestation tick, Q6), length in seconds (resolved by V1 `frames_for_duration`), motion preset, motion words, prompt,
  seed. **Try variants**: pick one setting to vary and 2 to 4 values; the PC queues one clip per value at once, and they
  arrive as one group with the varied value on each tile. **Compare** shows two side by side or flips through them;
  Keep and Delete as usual. **Rate blind** instead registers a To rate pairs or ranking sitting (Q5). **Again with
  changes** uses V1's tweak vocabulary (5.9) through `rerun_clip`. **Continue** is V1-6's action, now with a length.
  The mode names, the engines each mode allows, `engines[].supports` and the setting keys come from
  `src/video/make_modes.py` (VIDEO-UX VUX-1), the table the desktop shares.
- **W6 Recipes.** See section 6.
- **W7 Learning.** See section 7.
- **W8 AI.** See section 8.
- **W9 Queue.** The PC publishes a small queue snapshot (running job with stage and elapsed time from PHONE-TIMING,
  then up to 50 queued, then the last 20 finished or failed). Row actions: **Run next** (raise to HIGH, the RG-140
  priority; never preempts), **Cancel**, **Retry** for a failed job (a Replay), and **Pause** or **Resume** the queue.
  Cancelling the running job asks first and uses the existing cancel (A1111 interrupt, which AGENTS section 5 allows).
  Scope is Q8.

## 4. Information architecture

### 4.1 Tabs and routes

A bottom tab bar, owned by the core and filled through a new slot `nav.tabs`, so a feature adds a tab without a core
edit. Four tabs plus **More**, because a 6.6-inch screen fits five targets of 64 px:

| Tab | Route | Feature | Holds |
|---|---|---|---|
| **Review** | `#/` and today's inbox, triage and item routes | inbox, triage, compare, actions (existing) | Today's home and review flow. The item's action row gains **Prompt**, **Video**, **Test a setting**; sheets gain **Adjust**. |
| **Lanes** | `#/lanes`, `#/lanes/:id`, `#/lanes/:id/:item` | lanes (REVIEW-LANES) | PHONE-NAV, 2026-11-29: the lanes, with their total on the tab. |
| **Create** | `#/create`, `#/create/packs`, `#/create/pack/:id`, `#/create/clip`, `#/create/tests` | `create` (new), `clips` (new), `learn` (new) | Cards: Clip lab, Learning tests, Prompt packs (PHONE-NAV: one card that opens the list of packs). |
| **Queue** | `#/queue`, `#/requests` | `queue` (new), queued (existing) | PC queue snapshot and controls, then the RG-160 waiting list as today. |
| **More** | `#/more`, `#/rate/...`, `#/recipes`, `#/recipes/:id`, `#/settings`, `#/update` | rating (existing), `recipes` (new), core about, status | To rate (PHONE-NAV moved it here from its own tab; Learning and clip sittings appear there), Recipes, phone settings, About, Update the PC. |

The header pill (PHONE-CORE 3.6) stays; since PHONE-NAV the PC's state ("PC last seen … · Queue: …") is one small
line under the title inside it, not a line in the body. The tab bar hides inside full-screen triage and the viewer, as the header
does today.

### 4.2 How it fits PHONE-CORE

- **Core additions, once, in package P0b:** `core/controls.js` (the generic settings form renderer and value reader,
  below 300 lines), `core/nav.js` (the tab bar), and new slots: `nav.tabs`, `form.tools` (contributors add buttons under
  any settings form: recipes adds **Recipes** and **Save as recipe**; assist adds **Suggest** and **What next?**),
  `item.result` (compare: lines under a result, such as the changed settings), `queue.rows` and `create.cards`.
  Bus topics: `catalog:changed`, `form:apply` (fill a form from a recipe or an AI suggestion), `queue:changed`.
- **The renderer is core, not a feature,** because the rule "a feature imports only from itself and `core/`" (F10)
  means every feature that shows settings needs it. If PHONE-REWORK-KNOBS lands its renderer inside
  `features/actions/`, P0b moves it to `core/controls.js` unchanged (a move, no behaviour change) and `actions` imports
  it from there.
- **Catalog access:** `core/catalog.js` today holds action wording; P0b adds `catalog.section(name)` reading the
  sections of 5.1 from IndexedDB `meta` (PO-1) or `localStorage` before PO-1, emitting `catalog:changed`.
- **New features own one directory each:** `create`, `clips`, `recipes`, `learn`, `assist`, `queue`. None imports
  another; they meet through slots and the bus, exactly as PC-1b set out.

### 4.3 Wireframes (phone width)

S2, rework sheet with Adjust (W1, W4):

```
┌──────────────────────────────────┐
│ Rework · img2img                 │
│ Same model · 1 job · runs last   │
│ ▾ Adjust                         │
│ Denoise    [ 0.55 ]  this: 0.35  │
│   How much the picture may change│
│ CFG        [ 7.0  ]  this: 7.0   │
│ Steps      [ 30   ]  this: 28    │
│ Sampler    [DPM++ 2M ▾]          │
│ Seed       (•) Keep  ( ) New     │
│ Add words  [ sharper eyes      ] │
│ ▸ More (scheduler, size …)       │
│ Not enough change? Raise Denoise.│
│ [Recipes ▾] [Save as recipe]     │ ← form.tools: recipes
│ [What next? ✦]                   │ ← form.tools: assist
│ Reset to defaults                │
│ [Cancel]              [Queue  ▸] │
└──────────────────────────────────┘
```

Summary (RG-140 prepare answer, extended by 4.9):

```
┌──────────────────────────────────┐
│ Rework this picture              │
│ Denoise 0.35 → 0.55              │
│ Steps 28 → 30                    │
│ Seed kept (123456789)            │
│ Recipe: Soft skin v2             │
│ 1 job · runs after queued work   │
│ ⚠ SDXL target: not classified    │
│   why … fix …                    │
│ [Back]                [Queue ✓]  │
└──────────────────────────────────┘
```

S4, Queue tab (W9):

```
┌──────────────────────────────────┐
│ Queue            PC seen 5 s ago │
│ ▶ Running  Pack "Forest" 3/40    │
│   txt2img · 0:41 · [Cancel]      │
│ [Pause queue]                    │
│ Waiting (37)                     │
│  Fix face · thumb   [Run next][×]│
│  Pack "Forest" 4/40          [×] │
│  …                               │
│ Finished                         │
│  ✓ Rework · 2 min ago            │
│  ! Clip · failed  [Retry]        │
│ Waiting for the PC (2) ›         │ ← today's #/requests
├──────┬──────┬──────┬──────┬──────┤
│Review│Create│Queue │ Rate │ More │
└──────┴──────┴──────┴──────┴──────┘
```

S5, pack run (W3, W4):

```
┌──────────────────────────────────┐
│ ‹ Forest walk (12 rows)          │
│ ☑ 1 misty path, golden light  ✎  │
│ ☑ 2 old oak, low sun          ✎  │
│ ☐ 3 …                            │
│ Recipe [ Pipeline settings ▾ ]   │
│ ▾ Settings                       │
│ Model   [ juggernautXL ▾ ] ⚠     │
│ Steps [30] CFG [6.5] Size[832x1216]│
│ Batch runs [2]  Seed (•)New ( )Fix│
│ Stages  ☑ ADetailer ☐ Upscale    │
│ 2 rows × 2 runs = 4 jobs         │
│ [Queue ▸]                        │
└──────────────────────────────────┘
```

S6, clip sheet with variants (W5):

```
┌──────────────────────────────────┐
│ Make a clip                      │
│ Engine [A14B CK 4-step ▾]        │
│   ☐ Show experimental            │
│ Length  (2s) (•3s) (5s) (max)    │
│   3.1 s · 49 frames at 16 fps    │
│ Motion  [Gesture ▾]              │
│ Words   [ waves at the camera  ] │
│ Seed    (•) New ( ) Keep         │
│ ▾ Try variants                   │
│   Vary [Engine ▾]                │
│   ☑ A14B CK  ☑ LTX-2.5 ⚠ ☐ …     │
│   ☑ I confirm the content is     │
│     not explicit (LTX)           │
│ 2 clips · runs after queued work │
│ [Queue ▸]                        │
└──────────────────────────────────┘
```

S7 recipes, S8 test builder and S9 suggestions are in sections 6 to 8.

## 5. Contracts

### 5.1 Catalog additions (PC to gateway to phone)

The RG-160 `choice_catalog` stays as it is (60 KiB, F3). New content goes into **catalog sections**, each its own
document, so no single payload outgrows the bound and each section refreshes on its own:

`PUT /sync/v1/catalog-sections/{name}`, gateway health feature `catalog_sections`; phone `GET /api/catalog/{name}`
(`queue` scope). Each section is `{schema_version, type: "catalog_section", name, revision, published_at, truncated,
body}` with `revision` the SHA-256 of the canonical body. Each is at most 60 KiB, with closed `$defs` per section.

| Section | Body | Bounds | Package |
|---|---|---|---|
| `settings` | Descriptor sets, one per target (5.2) | 40 sets, 40 descriptors per set, 200 choices per descriptor | P0a (rework sets from KNOBS) |
| `engines` | Video engines: `{id, label, approved, experimental, attest: {text} \| null, warnings, length: {min_s, max_s, presets_s, fps}, supports: [prompt, end_image, driver, continue, variants], motion_presets: [{id, version, label}]}` | 16 engines | P4 |
| `packs` | Visible packs `{id, label, digest, rows: [{index, label, positive (≤ 1,000 chars, cut and marked), has_negative}]}`; full row text is fetched per pack | 100 packs, 200 rows per pack | P3 |
| `pack/{id}` | One pack's rows in full (`positive`, `negative`, each ≤ 4,000 chars) | 60 KiB; larger packs are paged `pack/{id}/{page}` | P3 |
| `recipes` | `{id, revision, name, target, model_label?, values, settings_version, updated_at, source: phone\|desktop}` | 200 recipes | P5 |
| `learning` | Variables a phone test may vary, per stage, with value descriptors; up to 20 proposed next tests from `EvidenceProposalPlanner` (`{id, title, why, job_count}`) | 20 proposals | P6 |
| `queue` | The queue snapshot of W9, `{running, queued[≤50], finished[≤20], paused}` with opaque job ids, labels, stage, times | 60 KiB | P8 |

- Ids are opaque: pack id = first 16 hex of SHA-256 of its visible name (as RG-140 model ids); recipe ids are the
  generation profile ids (6); job ids are the queue's.
- Paths never appear. Labels are last path components and go through the existing summary scrub; the schemas refuse
  `\` and `/` in labels.
- Publishing: when a section's revision changes, after a reconnect, and every 10 minutes (RG-160's rule). The PC keeps
  the last non-empty version of sections that depend on Forge's lists, as RG-160 does for models.
- The queue section is published every 5 s while it changes and the gateway has seen a phone within 10 minutes;
  otherwise every 60 s.

### 5.2 Settings descriptors (generalizing KNOBS section 1)

A descriptor set is exactly the KNOBS shape, `{action, settings: [...]}`, plus these optional fields:

```json
{"target": "another_model", "action": "another_model", "settings_version": 3, "settings": [
  {"key": "denoise", "label": "Denoise", "kind": "number", "min": 0.05, "max": 1.0, "step": 0.05,
   "default": 0.35, "help": "How much the picture may change. Higher = more change.",
   "group": "basic", "unit": null},
  {"key": "sampler", "label": "Sampler", "kind": "choice",
   "choices": [{"id": "dpmpp_2m", "label": "DPM++ 2M", "warnings": []}], "default": "dpmpp_2m", "group": "basic"},
  {"key": "seed", "label": "Seed", "kind": "seed", "default": "keep"},
  {"key": "prompt_extra", "label": "Add to prompt", "kind": "text", "max_length": 400, "default": ""},
  {"key": "upscale", "label": "Upscale", "kind": "toggle", "default": false, "group": "advanced"}
 ], "hint": "Not enough change? Raise Denoise. Lost the face? Lower Denoise or raise Steps."}
```

- `target` names what the set is for: an item action (`another_model`, `make_video`, …) or an item-less control
  (`run_pack`, `learning_experiment`). `action` stays for KNOBS compatibility and equals `target` for item actions.
- Kinds: `number`, `integer`, `choice`, `seed`, `text` (from KNOBS) plus `toggle` (boolean) and `attest` (a tick that
  must be on to queue, with PC text; used for LTX-2.5). **The phone skips a kind it does not know**, and the PC then
  uses the default for that key, so a new kind never breaks an older phone.
- `group`: `basic` (shown under Adjust) or `advanced` (under More). Absent means `basic`.
- `choices` for choice kinds are `{id, label, warnings}` objects (the RG-160 model shape) so samplers, schedulers,
  models, motion presets and engines all render alike. KNOBS sends plain sampler strings; the phone accepts both, and
  P0a moves the PC to objects.
- `settings_version`: an integer per set, raised **only** when a key is removed or its meaning changes. Adding a key or
  changing a default, bound or choice list does not raise it (those change the section `revision`). The phone sends
  the version it rendered.
- Sources of truth on the PC: the bounds and choice lists come from the code each compiler already validates against
  (F4's `NUMBERS` and `option_names` for txt2img and pack runs; the Review img2img and ADetailer config bounds for
  reworks; V1 `frames_for_duration` limits and the workflow catalog for clips). P0a puts the descriptor builders in one
  module so no bound is written twice.

### 5.3 The requests

**Item-bound: `action_request`, unchanged in shape.** New fields in `params`, all optional:

| Param | Meaning | Bound |
|---|---|---|
| `settings` | `{key: value}` from the action's descriptor set (KNOBS 2) | 40 keys; strings ≤ 400 chars (prompt fields ≤ 4,000) |
| `settings_version` | The set's version the phone rendered | integer |
| `recipe` | `{id, revision}` applied to fill the form, for provenance | opaque |
| `variants` | `{key, values: [...]}`, one key from the set, 2 to 4 values (W5) | 4 |
| `assist` | `{suggestion_id}` when the values came from an AI suggestion | opaque |

New action names: `prompt_edit` (W2), `rerun_clip` (reserved since RG-140, now live), and settings on `make_video`,
`continue_clip`, `prompt_tweak` and `more_like_this`.

**Item-less: one new record kind, `control_request`** (F11 is why it is not a widened `action_request`). Same outbox
table (the `kind` column RG-140 added), same idempotency rules, same 1,000-unanswered bound, same steps
`prepare | confirm | queue`, same receipts and the same `GET /api/actions/{record_id}` read-back.

```json
{"control": "run_pack", "target": {"pack": "<id>", "digest": "<sha256>"},
 "params": {"step": "prepare", "rows": [1, 2], "row_edits": {"1": {"positive": "…"}},
            "settings": {"steps": 30}, "settings_version": 2, "recipe": {"id": "custom-…", "revision": 3}}}
{"control": "recipe_save", "target": {"recipe": null},
 "params": {"step": "queue", "name": "Soft skin", "for": "another_model", "values": {"denoise": 0.45}, "settings_version": 3}}
{"control": "learning_experiment", "target": {"item": {"library_id": "…", "sha256": "…"}},
 "params": {"step": "prepare", "variable": "cfg_scale", "values": [5, 6.5, 8], "images_per_value": 2}}
{"control": "assist", "target": {"item": {"library_id": "…", "sha256": "…"}},
 "params": {"step": "prepare", "ask": "rework_advice", "text": "wanted more contrast"}}
{"control": "queue_op", "target": {"job": "<job id>"}, "params": {"step": "confirm", "op": "cancel", "...": "…"}}
```

- `control` is a closed enum: `run_pack`, `recipe_save`, `recipe_delete`, `learning_experiment`, `learning_proposal`,
  `assist`, `queue_op`. P0a reserves **all** of them in the schema, the gateway list and the PC registry, answered
  `control_unavailable` until their package lands, so the later packages never edit the enums (no merge conflicts).
- `target` is a closed union: `{pack, digest}`, `{recipe}`, `{item: {library_id, sha256}}`, `{job}`, `{proposal}` or
  `{}` (queue-wide ops). An `item` target is re-resolved and re-hashed through the publish ledger exactly like an
  `action_request`.
- Per control: `queue_op` and `assist` have no `queue` step (the gateway refuses it). `queue_op` ops are a closed list:
  `cancel`, `run_next`, `retry`, `pause`, `resume`.

### 5.4 Validation on the PC (KNOBS section 3, generalized)

One function, `validate_settings(descriptor_set, values, rendered_version) -> SettingsOutcome`, used by every handler:

| Input | Outcome |
|---|---|
| Unknown key | refuse `setting_unknown` (KNOBS) |
| Number out of bounds | clamp, mark `clamped`, shown in the summary (KNOBS; warn, don't block) |
| Not a number, a choice not in the **live** list, a malformed seed | refuse `setting_invalid` |
| Text | control characters stripped, whitespace collapsed, length enforced, used only as prompt text |
| `attest` not ticked | refuse `attest_required` |
| `rendered_version` older than the set's | apply the keys whose meaning did not change, list the dropped ones in the summary as "not applied: …" (warn). Only a value that could mean something different refuses (`settings_stale`, with the new set in the receipt). |
| A key the compile policy owns for that model (the `policy_blocks` rule of F6) | not applied, shown "set by this model" |

Then the handler applies the values **through the existing compiler's own inputs** (Review img2img and ADetailer
builders, `HistoryVariationDraft.with_edits`, `compile_pack` overrides via `apply_site_settings`, V1's tweak vocabulary
and `VideoWorkflowNjrBuilder`, Learning's experiment snapshot), never by editing an NJR after compiling. F4's strict
`validate_settings` keeps refusing for the Operator Site; the phone layer clamps first and passes only in-range values to it.

### 5.5 Summary, confirm and fingerprint

RG-140's `action_summary` is reused for both record kinds. Additions (additive, closed):

- `changes`: up to 24 `{key, label, from, to, note}` with `note` one of `clamped`, `policy_owned`, `not_applied`,
  `from_recipe`, `from_ai`; rendered as `Denoise 0.35 → 0.55`. Long values (prompts) show a short diff line
  (`+ sharper eyes`, `− blurry`).
- `settings_resolved`: `{key: {value, source}}` with `source` `recorded | desktop | default`, so the sheet can show
  "this picture's value" (4.9).
- `job_count` may exceed 64 for pack runs and Learning: the summary carries the count; `job_ids` in the receipt are
  capped at 64 with `job_ids_truncated: true` (the queue section lists them anyway). Above 200 jobs the summary adds a
  plain warning line ("This queues 640 jobs"); nothing refuses (no quotas).
- The revision covers the changes, the resolved values, the recipe reference and the variants, so any changed setting
  gives a new revision and a stale confirm is `summary_changed` with the new summary (RG-140 A1).

### 5.6 Provenance

Under the NJR's `extra_metadata["phone_control"]` (frozen at compile, read by History, Learning and Replay):

```json
{"surface": "phone", "kind": "action_request|control_request", "name": "another_model",
 "settings": {"denoise": 0.55}, "settings_version": 3, "clamped": ["steps"],
 "recipe": {"id": "custom-…", "revision": 3}, "assist": {"suggestion_id": "…"},
 "variants": {"key": "engine", "index": 1, "of": 2}, "deferred": false}
```

KNOBS section 5 names this `phone_settings`; P0a keeps `phone_settings` as written by KNOBS and adds the
`phone_control` block beside it (4.9). Replay keeps both. The accepted N1 warnings stay where RG-140 puts them
(`accepted_warnings`, `surface: phone`).

### 5.7 Offline (RG-160)

- Every kind marked "yes" in section 3 accepts `step: "queue"` and follows RG-160 exactly: one tap, warnings after,
  never expires, cancel by hand, compiled on arrival against what is true then. The phone builds the form from the
  cached catalog sections; their `received_at` is shown ("settings as of 06:10").
- On arrival, a value the PC can no longer honour behaves as on a live request: a gone choice is `setting_invalid`
  (a certain failure, refused with the reason; RG-160 `choice_unavailable` precedent), a changed bound is clamped.
- Not offline: `continue_clip` (V1-6 C7), `assist` (an answer is the point), `queue_op` (the state it acts on would be
  stale).
- `recipe_save` while away is a deferred request too; the recipe appears in the catalog once the PC has stored it.

### 5.8 Schema version policy

- `schema_version` stays `stablenew.review-gateway-sync.v1`. Every change in this design is additive `$defs`, behind
  gateway health features (`catalog_sections`, `control_requests`) and the catalog's presence, as RG-160 and RG-170 did.
- A breaking change is never made in place: a changed meaning gets a **new key or kind name**, and a descriptor's
  `settings_version` covers meaning changes inside a set.
- Rollout order stays: gateway first, then PC, then phone (the phone ships with the gateway). Older peers: an older
  gateway lacks the health feature, so the PC sends nothing new; an older PC publishes no sections, so the phone shows
  today's actions; an older phone ignores unknown sections, kinds and keys.

### 5.9 Changes to the PHONE-REWORK-KNOBS contract (additive only)

1. **`settings_resolved` in the prepare answer** (5.5), so the sheet shows the picture's own value next to the default
   when online. KNOBS's defaults stay the "untouched form gives today's NJR" baseline.
2. **Choice entries become `{id, label, warnings}` objects** (5.2). The phone accepts plain strings as well, so
   nothing breaks whichever lands first.
3. **The renderer and validator move to shared homes** (`core/controls.js`, and one PC settings module) in P0a and P0b,
   if KNOBS put them inside `features/actions/` or `review_gateway_actions.py`. A move, no behaviour change. The
   descriptor sets may stay in the choice catalog until P0a's `settings` section exists; the phone reads `settings`
   from whichever it has, and the section wins.

## 6. Recipes (roadmap Phase 5)

**Decision: a phone recipe is a generation profile; no new store.** The repository already has a versioned,
operator-owned, immutable-per-revision recipe store: Custom generation profiles (F6). The Pipeline tab's model picker
and the N5 batch already apply them. A second "phone recipe" store would be a second authority.

- **Image recipes** (txt2img, rework, pack runs): `recipe_save` calls `GenerationProfileService.save_custom(name,
  model_name, values)` for the values that are profile `SETTING_KEYS`. A recipe is bound to one model, as profiles are.
  Values a profile does not hold (denoise, ADetailer pass settings, which stages are on) go in a small additive
  `phone_values` extension of the same profile revision (P5 checks this is additive to the profile schema; if it is
  not, P5 stops and asks: see the stop conditions).
- **Clip recipes**: profiles are image-only. P5 adds one more kind next to them, not a parallel store: a
  `video_recipe` record in the same `profiles/custom/` layout and the same immutable-revision rule, holding engine id,
  length in seconds, motion preset `{id, version}`, motion words, seed policy and engine settings. Built-in motion
  presets (F7) stay built-in; a clip recipe can name one.
- **On the phone**: the `form.tools` slot shows **Recipes ▾** (the recipes for this target and, for images, this model)
  and **Save as recipe**. Applying one fills the form (`form:apply`), marks the changed fields "from recipe", and
  sends `recipe {id, revision}` for provenance. The PC resolves the recipe again on arrival; if its revision changed it
  uses the revision the phone applied, if still present, and says so. **More → Recipes** lists, renames and deletes
  (`recipe_delete` removes the operator's own recipe only; Research and Learning profiles are read-only).
- **On the desktop**: images get them for free (the model picker shows Custom profiles). Clip recipes appear on the
  desktop in a later slice (a Video Workflow recipe picker), named in P5's documentation impact, not built in P5.

S7:

```
┌──────────────────────────────────┐
│ Save as recipe                   │
│ Name [ Soft skin             ]   │
│ For  Rework · juggernautXL       │
│ Saves: Denoise 0.45, CFG 5.5,    │
│        Steps 30, Sampler DPM++   │
│ [Cancel]              [Save]     │
└──────────────────────────────────┘
```

## 7. Learning experiments from the phone

- **Phone test from an item (W7).** **Test a setting** on a picture: choose one variable from the `learning` section
  (CFG, steps, sampler, scheduler, denoise for reworks, LoRA strength, a prompt slot value), 2 to 8 values, 1 to 4
  pictures per value. The baseline is the picture's own recorded recipe.
- **Proposed tests.** Create → **Suggested tests** lists up to 20 proposals from `EvidenceProposalPlanner` (the sole
  source of executable candidates, AI-LEARN-830), with their "why". Queue is `learning_proposal`.
- **On the PC.** P6 adds a Tk-free facade, `src/learning/phone_experiment.py`, that does what Build Preview and Run do
  (F8): freeze the baseline and seed policy, validate against `ModelPolicy`, store the `LearningExperiment` snapshot,
  then submit through `submit_experiment_jobs`. The phone's prepare runs the preview half and answers the summary; the
  confirm runs the submit half. The desktop Learning tab shows the experiment like any other. No second experiment
  store, runner or rating authority.
- **Rating.** When the arms finish, the PC registers an RG-170 rating task (`scores` 1 to 5, arm labels hidden until
  submit) with a new result adapter `learning_rating` that writes each score through Learning's `record_rating`, so
  the Learning tab, recommendations and LEARN-JOIN see it. The reveal shows each value's mean. Not offline-rated beyond
  what RG-170 already allows.
- **Bounds.** 8 values × 4 pictures = 32 jobs per test (an input bound like RG-140's 1 to 8 seeds, not a quota).

S8:

```
┌──────────────────────────────────┐
│ Test a setting on this picture   │
│ Vary  [ CFG ▾ ]                  │
│ Values [5] [6.5] [8] [+]         │
│ Pictures per value [2]           │
│ Same seeds across values ☑       │
│ 6 jobs · rate them in Rate       │
│ [Queue ▸]                        │
└──────────────────────────────────┘
```

## 8. AI help on the phone

- **Prompt suggestions (W8).** In the prompt editor and pack row editor, **Suggest** sends `assist` with `ask:
  prompt_rewrite` (or `slot_proposal` for a pack slot). The PC runs the existing `AiAssistService` kind and returns up
  to 3 suggestions, each checked by the existing `checked_suggestion` and then by the phone layer's own validation.
- **What next? (W8, the owner's question).** On a rework result in compare, or on the rework sheet: `ask:
  rework_advice` with the original's recorded settings, the rework's settings, and the owner's optional words ("wanted
  more contrast", ≤ 300 characters). The answer is 1 to 3 **setting changes expressed as descriptor key and value**
  plus one plain "why" line each. The phone shows them as chips; tapping **Apply** fills the form (`form:apply`) and
  marks the fields "from AI". **The AI never queues anything**; the owner still sees the summary and confirms.
- **On the PC.** A new typed kind `rework_advice` in `src/ai_assist/contracts.py` beside `target_fit_advice`, with
  the descriptor set in the prompt as the allowed vocabulary. Its output is treated as untrusted input: unknown keys
  dropped, values clamped, text scrubbed and bounded (300 characters a line), exactly like a phone request.
- **Timing.** An assist record is answered asynchronously: the PC leaves it `IN_PROGRESS` (RG-160's not-ready outcome)
  while the worker runs, then acknowledges. The phone shows "Asking the AI on the PC…" and polls the read-back.
  With the worker unavailable it answers `refused` `assist_unavailable`, and the sheet keeps the static `hint`.
- **Not in the first slice:** sending the two pictures to a vision model (Q7).

S9:

```
┌──────────────────────────────────┐
│ What next?                       │
│ You said: wanted more contrast   │
│ ✦ CFG 7 → 9                      │
│   Higher CFG follows the prompt  │
│   more strongly.       [Apply]   │
│ ✦ Add "high contrast, deep       │
│   shadows"             [Apply]   │
│ Suggestions from the PC's AI.    │
│ Nothing is queued until you do.  │
└──────────────────────────────────┘
```

### 8.1 Addendum (2026-11-29): motion prompts to pick from (MOTION-PROMPTS)

The owner asked for motion prompt options to pick from, either AI-suggested or saved by them, on the phone's clip
sheets (Make a clip, Again with changes, Continue) and beside the desktop Video Workflow tab's Motion field, from one
shared list. Picking an option only fills the field; nothing is queued.

- **One list, three sources.** `src/video/motion_prompt_ideas.py` (Tk-free) builds it; `src/app/motion_prompts.py`
  keeps one `MotionPromptSource` per running app, so both surfaces read the same list and cache.
  - **Saved.** No new store. A saved motion prompt is a P5 clip recipe (`profiles/video/<id>/rNNNN.json`) for
    `make_video` holding only `values: {motion}`, with `provenance.made_as: motion_prompt`. Every clip recipe that
    has motion words is listed too, newest first, one per phrase (spacing and case ignored), at most 50. A star saves
    the current words; words already saved are not saved again. On the phone the star is P5's `recipe_save`
    (`for: make_video`, `values: {motion}`); on the desktop it is the same shelf's `save`. Before P5 is on `main`,
    `can_save` is false and the star says why.
  - **From kept clips.** Read-only: the Learning evidence file (`review_disposition`, `review_tab_feedback` scores
    and `video_workflow_quality_rating` clip reviews), latest per clip by its bytes. A clip **worked** when rated 4
    or 5, or kept and not rated; it **missed** when rated 1 or 2, or deleted and not rated; a 3 is tried only. The
    clip's job is its recorded `source_job_id`, the clip review's `job_id`, or `resolve_published_clip` (by the
    file, however old the job). Its phrase is the frozen NJR's `video_workflow.motion_intent.motion_phrase`, so
    clips from before motion intent was recorded, and moved clips, have none. **Ranking rule:** a phrase is listed
    once at least one clip with it worked; order by clips that worked, then by `(worked + 1) / (tried + 2)`, then by
    the newest verdict; at most 30. Rebuilt only when the evidence file changes; each clip is resolved once per run.
  - **Suggested.** A new AI Assist kind `motion_ideas` beside `motion_phrase`: the same inputs (the prompt and one
    reduced JPEG) and the same remote vision-model need; the answer is `phrases`, 1 to 3 different single-line
    phrases of at most 160 characters, no brackets, checked again by the PC. The picture is the source picture, or
    for a clip its last recorded frame (else decoded into a temporary folder that is removed). The AI never sees
    anything else and its answer is never applied by itself.
- **Phone wire.** One new catalog section, `motion_prompts`: `{can_save, saved: [{text, name, id, revision}] ≤ 50,
  kept: [{text, kept, tried, rating?}] ≤ 30}`, 60 KiB, built every 60 s, published by the `assist` handler. The AI
  ask is P7's `assist` control with `ask: motion_ideas` and `for` one of the three clip forms, answered
  asynchronously like `rework_advice`, in P7's suggestion shape (`{values: {motion}, label, why}`, at most 3). No new
  control and no new store. Motion words are owner prompt text on the same private gateway (the 9 precedent for pack
  rows and recipe values); tests use neutral sample words only.
- **Phone screens.** A **Motion ideas ▸** row under the motion field in each clip sheet opens the list in the sheet
  (Saved / Suggested / From kept clips); picking fills the field and marks it. A ☆ beside it saves the current words.
  The review picture is not touched (sheets may use the full screen).
- **Desktop.** A **Motion ideas ▾** button and a ☆ beside the Motion field of the Video Workflow tab
  (`video_workflow_motion_ideas_v2.py`): a small window with the three tabs; Use fills the field (it counts as the
  operator's edit). Reading the lists and asking the AI run on `ThreadRegistry` workers; results come back through
  the Tk dispatcher.

## 9. Security (security-review threat notes)

| Threat | Control |
|---|---|
| A new kind becomes an unreviewed queueing route | Closed `control` enum and `target` union on the gateway (schema plus list) and the PC; same device session, `queue` scope, idempotency, one admission per prepare; admission only through `admit_phone_records` into `JobService.submit_njrs`; a test per kind asserts that route. |
| Path or file injection through ids, labels, recipe names, prompts | Opaque ids re-resolved on the PC against current lists; labels refuse `/` and `\`; recipe names 1 to 60 characters of plain text; prompt text is prompt text only. Prompt syntax that names a file on the PC (`<lora:…>`, `<embedding:…>`, `__wildcard__`) resolves only by name inside the PC's own lists and directories; a name containing `/`, `\`, `..` or a drive letter is refused `setting_invalid`. |
| Unbounded numbers or text | Every number has PC bounds and is clamped; strings have lengths (400 general, 4,000 positive prompt, 2,000 negative, 300 AI ask); control characters stripped; 64 KiB body; at most 40 keys. |
| Huge fan-out | No quota (owner decision), but input bounds: variants 4, Learning 32 jobs per test, pack runs bounded by the pack's own rows × batch runs (16, F4), and a plain warning above 200 jobs. |
| AI output steering a job | The AI fills a form; the owner confirms the summary. Its output is validated as untrusted phone input. |
| Queue ops abused | `queue` scope; ops closed; cancel of the running job asks on the phone first; cancel uses the existing cancellation only (AGENTS section 5); no reorder other than the existing HIGH priority. |
| Catalog leaks | Closed section schemas, last path component only, scrubbed text, bounds; pack row text is private prompt text on the same private gateway that already holds prompt excerpts (RG-170 Q1 precedent). Tests assert no path-like string crosses. |
| Stale or tampered cached catalog on the phone | The PC never trusts it: every value is re-validated on arrival. |
| Rendering | `textContent` only; CSP unchanged; `test_static_rules.py` still bans markup sinks. |
| Persistence writes from the phone | Only `recipe_save` and `recipe_delete` write, and only through `GenerationProfileService` (custom kind). No pack file, desktop setting or config is written from the phone (Q2, Q3). |

## 10. Packages

Each is one session and one or two PRs. "Visible" means the owner sees a change on the phone and checks it on staging
(PS-1) before production. Every package follows the ownership convention of PHONE-CORE section 7: one feature directory
or the core lane, plus its PC module and tests.

| # | Package | Scope | Files (write scope) | Depends | Test gate | Visible |
|---|---|---|---|---|---|---|
| **P0a** | **CTL-CONTRACT**: sections, descriptors, `control_request`, validation | Catalog sections route and store; `control_request` record kind with **every** control reserved; descriptor `$defs` (5.2); `validate_settings` (5.4); summary `changes` and `settings_resolved` (5.5); `phone_control` provenance (5.6); a PC handler registry with one module per control; KNOBS descriptors moved into the shared builder. | Schema; gateway `{store,sync_app,phone_app,contract}.py`; PC `src/app/phone_control/{__init__,registry,descriptors,validate,sections}.py`, `review_gateway_{protocol,sync,client}.py` | KNOBS merged | Gateway ASGI tests; PC protocol, sync and validation tests with a recording `JobService`; `tests/system`, `tests/tools`, PR gate | no |
| **P0b** | **CTL-SHELL**: tab bar, form renderer, slots | `core/nav.js`, `core/controls.js` (moved from KNOBS if needed), slots `nav.tabs`, `form.tools`, `item.result`, `queue.rows`, `create.cards`, bus topics, `catalog.section()`; Review and Rate tabs registered by their existing features; More with Settings and Update. | `static/core/*`, the one-line `nav.tabs` contributions in existing features | KNOBS merged; parallel with P0a (works from fixture sections) | `test_static_rules.py`; e2e: tabs, renderer for every kind, unknown kind skipped | **yes** |
| P1 | **KNOBS** (in flight) | As its contract. | its own | none | its own | yes |
| **P2** | **CTL-PROMPT**: prompt editing for an item | `prompt_edit` action (Regenerate or Rework, Q1), editor screen, settings form under it. | `features/actions/` (or new `features/prompt/`), PC `src/app/phone_control/prompt_edit.py` | P0a, P0b | PC compile tests (same seed regenerate, replace prompt), e2e edit → summary diff → queue | yes |
| **P3** | **CTL-PACKS**: run a pack from the Create tab | `packs` and `pack/{id}` sections; `run_pack` (rows, row edits, settings, recipe) through `PhonePreviewHost.compile_pack`; Create tab and pack screen. | `features/create/`, PC `phone_control/run_pack.py`, `sections_packs.py` | P0a, P0b | Compile parity: a phone run and a Site run of the same selection give the same NJRs; row edit never writes the pack file; e2e; offline queue | yes |
| **P4** | **CTL-CLIPS**: clip lab | `engines` section; settings on `make_video`, `continue_clip` (length), `rerun_clip` via V1 tweak vocabulary; `variants` (2 to 4, one admission, one group); attestation for LTX-2.5 (Q6); compare labels. | `features/clips/`, PC `phone_control/clips.py`, `sections_engines.py` | P0a, P0b | NJR parity with the desktop Video Workflow for the same values; variants admitted once; attest refusal; e2e; no GPU | yes |
| **P5** | **CTL-RECIPES**: save, name, reuse | `recipe_save`, `recipe_delete`, `recipes` section; image recipes as Custom profiles; `video_recipe` beside them; `form.tools` contribution; More → Recipes. | `features/recipes/`, PC `phone_control/recipes.py`, `src/generation_profiles/` (additive) | P0a, P0b | Profile revision immutability; apply fills and provenance records; delete refuses Research and Learning; e2e | yes |
| **P6** | **CTL-LEARN**: Learning tests from the phone | `learning` section; `learning_experiment` and `learning_proposal`; Tk-free `src/learning/phone_experiment.py`; RG-170 adapter `learning_rating`. | `features/learn/`, PC `phone_control/learning.py`, `src/learning/phone_experiment.py`, `src/video/video_eval_rating_task.py` (adapter) | P0a, P0b | Facade gives the same snapshot as the desktop Build Preview; submit through `submit_experiment_jobs`; scores land through `record_rating`; e2e queue → To rate → submit | yes |
| **P7** | **CTL-ASSIST**: AI help | `assist` with `prompt_rewrite`, `slot_proposal` and new `rework_advice`; async answer; chips and Apply through `form:apply`. | `features/assist/`, PC `phone_control/assist.py`, `src/ai_assist/contracts.py` (one kind) | P0a, P0b | Fake worker: suggestions validated and clamped, unknown keys dropped, never queues; worker down → `assist_unavailable`; e2e | yes |
| **P8** | **CTL-QUEUE**: status and queue control | `queue` section; `queue_op` (cancel, run next, retry, pause, resume) through existing JobService and queue operations; Queue tab with `#/requests` folded in. | `features/queue/`, PC `phone_control/queue_ops.py`, `sections_queue.py` | P0a, P0b | Each op through the existing controller call; cancel running uses existing cancel; no reorder beyond HIGH; e2e | yes |
| P9 | **CTL-STAGING-CHECK** (owner, short) | One staging sitting over P0b–P8 as they land: the checks in 13.2. | none | each visible package | owner on staging | — |

**Parallelism.**

```
KNOBS (in flight) ─▶ P0a ∥ P0b ─▶ { P2 ∥ P3 ∥ P4 ∥ P5 ∥ P6 ∥ P7 ∥ P8 }
```

- P0a and P0b touch disjoint files (PC plus gateway Python versus `static/core/`) and can run together; P0b works from
  fixture sections in the e2e harness.
- P2 to P8 each own one feature directory and one PC module. Because P0a reserves every enum, the registry entry and the
  section names, they do not edit the same lines. Shared files they may each touch: the schema (each adds its own
  `$defs` keys) and `REVIEW_GATEWAY.md` (each adds its own subsection). Merge conflicts there are textual and small;
  the orchestrator merges them one at a time.
- If capacity is short, the value order is P2 and P4 (the owner's prompt and clip asks), then P8, P3, P5, P7, P6.

## 11. Owner decisions (decided 2026-11-28)

All eight were answered by the owner in chat on 2026-11-28, each with the recommended option, and relayed by the
orchestrator (`local_ecb8e9b1-c2ce-4303-95cf-308e8cc92d9e`). The owner's words:

| # | Decision | Owner's answer | What it means for the packages |
|---|---|---|---|
| Q1 | Editing one picture's prompt | "Both, regenerate first (Recommended)" | P2 offers Regenerate and Rework; Regenerate is the default when the recipe allows it. |
| Q2 | Editing prompts in a pack | "This run only, for now (Recommended)" | P3 never writes the pack file; "Save as a copy" is a later slice. |
| Q3 | "Change pipeline settings" | "No; per-job settings plus recipes (Recommended)" | No phone path writes the desktop's saved defaults. |
| Q4 | Where recipes live | "Shared (Recommended)" | P5 stores them on the PC (image recipes as Custom profiles), shared with the desktop. |
| Q5 | Comparing clip variants | "See which is which, blind optional (Recommended)" | P4 opens compare by default, with **Rate blind** as an option. |
| Q6 | Experimental engines on the phone | "Yes (Recommended)" | P4 offers them behind **Show experimental**, with the warning and LTX-2.5's attestation tick. |
| Q7 | AI "What next?" looks at the pictures | "Not at first (Recommended)" | P7 sends the settings and the owner's words only. |
| Q8 | Queue control from the phone | "Any job; ask before cancelling the running one (Recommended)" | P8 acts on any job; cancelling the running job asks first. |

The questions as they were put to the owner:

1. **Editing one picture's prompt.** (a) **Regenerate**: the same recipe and seed with the new prompt, a fresh picture;
   (b) **Rework this picture**: img2img with the new prompt, keeps the composition. *Recommended:* offer both, with
   Regenerate the default when the picture's recipe allows it, otherwise Rework.
2. **Editing prompts in a pack.** (a) Edits apply to this run only and the pack file stays as it is; (b) also **Save as a
   copy** (a new pack file, never overwriting); (c) save back into the pack. *Recommended:* (a) now, (b) as a later
   slice; never (c) from the phone.
3. **"Change pipeline settings".** (a) Settings for what you queue from the phone, plus recipes; (b) also change the
   desktop's own saved defaults from the phone. *Recommended:* (a). The desktop stays the one place its defaults
   change, so the PC never surprises you.
4. **Where recipes live.** (a) One store on the PC, shared with the desktop (image recipes are the model picker's Custom
   profiles); (b) phone-only. *Recommended:* (a).
5. **Comparing clip variants.** (a) Open compare: you see which is which, keep and delete as usual; (b) a blind To rate
   sitting. *Recommended:* (a) by default, with **Rate blind** as an option on the variants group.
6. **Experimental engines on the phone (LTX-2.5).** (a) Offer them behind **Show experimental**, with the warning and
   the "not explicit" tick; (b) desktop only. *Recommended:* (a).
7. **AI "What next?"** (a) It reads the settings and your words only; (b) it also looks at both pictures with the vision
   model. *Recommended:* (a) first, (b) later once the vision worker is reliable. In both, the AI only fills the form;
   you still confirm.
8. **Queue control from the phone.** (a) Any job: cancel, run next, retry, pause; (b) only jobs the phone queued.
   *Recommended:* (a); cancelling the running job asks first.

## 12. Self-critique (one model; not an independent review)

- **Weakest assumption: generation profiles can carry phone recipes.** Profiles hold Base Generation `SETTING_KEYS`
  and are bound to one model. Rework values (denoise, ADetailer) and clip settings are not in them. The design adds a
  `phone_values` extension and a `video_recipe` record beside them. If the profile schema cannot take an additive
  extension without a version change, P5 must stop and ask rather than fork a store (stop condition). Counter-check:
  `SCHEMA_VERSION = 1` and the store writes one immutable file per revision, so an additive key is plausible; not
  verified.
- **Catalog sections are a second publishing route.** They could have been one larger catalog. Splitting keeps every
  payload under the existing 60 KiB bound and lets the queue section refresh fast without resending models. The cost
  is one new sync route and one gateway table; accepted.
- **`control_request` widens the gateway's surface.** The alternative (item-less `action_request`) touches the
  hardened path RG-170 chose to avoid. A separate kind with closed targets keeps the item path unchanged.
- **The pack row section carries prompt text to the gateway.** The gateway already holds prompt excerpts and RG-170
  sends prompts; the owner accepted that (RG-170 Q1). Full row text only goes per pack on request.
- **Learning facade risk.** Build Preview and Run live behind a Tk window today (F8). If freezing the snapshot needs
  Tk-thread state, P6 grows; the stop condition sends that back.
- **The tab bar changes the look of the whole app.** It is the one change every later screen needs. P0b is a visible
  package for that reason and is checked on staging first.

## 13. Testing

### 13.1 Per-workflow e2e journeys (`tests/phone_e2e/`, Playwright, the PC-0 harness)

| Journey | Asserts |
|---|---|
| J1 Rework knobs | Adjust open, change Denoise, summary shows `0.35 → 0.55`, confirm, receipt; out-of-range clamp line; offline queue then sent once |
| J2 Prompt edit | edit positive, summary diff line, Regenerate and Rework modes, PC refusal for a non-variable recipe |
| J3 Pack run | pick rows, edit a row, settings, job count, queue; the pack file's digest unchanged after |
| J4 Clip lab | engine, length shows frames, variants 2, attest refusal then tick, one receipt with two jobs |
| J5 Recipes | save from a form, appears in catalog, apply fills and marks, delete |
| J6 Learning | test a setting, summary count, queue, To rate task appears (fixture), submit, reveal |
| J7 Assist | Suggest returns chips (fake), Apply fills, nothing queued until confirm; worker down shows the hint |
| J8 Queue | snapshot renders, run next, cancel asks then sends, pause and resume |
| J9 Shell | tabs, back, unknown descriptor kind skipped, older catalog (no sections) shows today's actions |

PC side: hermetic tests per handler with the real compilers where cheap and a recording `JobService`; NJR parity tests
(phone versus desktop for the same values) for P2, P3, P4 and P6; the no-path test over every section and summary.

### 13.2 Staging checks (PS-1, owner, phone)

1. The tab bar and the four tabs feel right; the item view still reviews as fast as before (PHONE-TIMING numbers no worse).
2. Rework → Adjust → one changed value → summary → queue; the result shows the changed value in compare.
3. Make a clip with two variants; both arrive as one group; compare works.
4. Save a recipe on one picture and apply it on another.
5. Queue tab shows the running job within 10 s of it starting; Run next moves a job.
6. With the PC off (staging PC sync stopped), a rework with settings queues and runs when it is back.

**PHONE-NAV staging checks (owner, 2026-11-29 request).**

7. The tab bar reads Review · Lanes · Create · Queue · More; Lanes shows the lanes' total and opens the Lanes screen;
   a lane chip on Review home still opens that lane.
8. More has **To rate** (with its count) above Settings; it opens the list, Back returns to More, and a Rate link from
   a Learning test or a lane still opens its set.
9. Create shows short cards only: Clip lab, Learning tests and **Prompt packs**; Prompt packs opens the full list,
   and a pack opens its rows; Back goes pack → packs → Create.
10. "PC last seen … · Queue: …" is a small line under the title in the header on every screen, and nowhere in the
    body; on the review screen the picture still takes at least three quarters of the screen under the header.

## 14. Execution class, model and stop conditions

- **Class:** Standard-high for P0a, P3, P6 and P8 (security boundary, persistence, Learning authority, queue
  operations); Standard for P0b, P2, P4, P5 and P7. No queue-concurrency, runner or compiler-envelope change.
- **Model recommendation:** Claude Code Opus 5.5 High for P0a, P6 and P8; Sonnet 5.5 High for the rest; Codex GPT-6
  Astra High or GPT-6.1 Sol High respectively.
- **Stop conditions (each package):** any admission outside `admit_phone_records` and `JobService.submit_njrs`; a
  compiler would need a changed refusal envelope; a value would have to be applied by editing a compiled NJR; a second
  recipe, experiment, rating or settings store would be needed (P5: the profile schema refuses an additive extension;
  P6: the Learning snapshot needs Tk state); a feature would need to edit `core/` or another feature's directory (ask
  for a small core PR); any write to a pack file or a desktop setting from the phone.

## 15. Documentation impact (per package, when it lands)

`REVIEW_GATEWAY.md` (one subsection per package), the sync schema, `STATUS.md` (the Operator Site line), `CODE_MAP.md`
for new modules, `LEARNING.md` (P6), `VIDEO_PIPELINE.md` or V1 (P4), the generation profiles documentation (P5), and
the roadmap's Phase 5 line (P5).

## 16. Completion report

This design: filled in the PR body per `AGENTS.md` section 8. Each package: its own PR body.
