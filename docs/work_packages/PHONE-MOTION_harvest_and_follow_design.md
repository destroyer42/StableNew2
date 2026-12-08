# PHONE-MOTION: harvest a movement and follow it from the phone (design)

Status: open

Status: design accepted by the owner 2026-11-30 (section 9: OD-M1 to OD-M10 as recommended, OD-M11 No). PM-1 and PM-2 are built (not
deployed); PM-3 is not. Slice status: PM-1 built, see `REVIEW_GATEWAY.md` section 36; PM-2 built 2026-12-04, see section 39
(the preview is served at `/motion-media/{sha256}`, not `/phone/api/motion/...`: a video element cannot send the `/api/`
header); PM-3 built 2026-12-04, see section 40 (not deployed; no GPU job has run).
Written by Claude Code, Sonnet 5.5, from the repository on 2026-11-30 (branch base `de1a2afc`). Nothing was run
against the app, ComfyUI or the GPU. One model wrote it; section 8 is self-critique, not an independent review.

## 0. Summary

Owner request (2026-11-30): a clip sent to **Harvest motion** from the phone "just sits in the lane"; there is no way
to process it, and then no way to make a picture or clip perform a harvested movement.

- **Most of the parts exist on the PC.** Harvest is a Tk-free CPU service with exact frame arithmetic; driver
  preparation, Align Motion and its automatic fit are Tk-free; the phone queues clips through the canonical path.
- **Three packages.** **PM-1** harvests from the phone's Harvest lane. **PM-2** shows harvested movements on the phone
  with small looping previews. **PM-3** adds **Follow a movement** to Make a clip.
- **No new queue, runner, store or compiler.** Harvest is an offline asset operation (no NJR, no GPU). Follow builds
  the job the desktop builds and admits it through `admit_phone_records`.
- **The phone never prepares media.** It sends choices; the PC maps them to frames and files.

## 1. What exists today

| Capability | Where |
|---|---|
| Lane `harvest` (clips), action `desk` | `src/review/review_lists.py`; lane state is a projection of disposition rows (`review_lanes.py`) |
| Phone Lanes view shows "on the desk" for it; no button | `services/review_gateway/.../static/features/lanes/lanes.js`, `model.js` |
| Desktop **Harvest Motion…** opens the harvest window; a save writes lane `done` | `src/gui/views/review_lanes_v2.py` `harvest_motion`; `review_desk_lanes.py` `save_lane_move` |
| Harvest engine: frames or seconds, `floor(t*rate+1/2)`, reuse of identical cuts, typed refusals | `src/video/motion_library/harvest.py`, `harvest_window.py`, `harvest_service.py`; `MOTION_LIBRARY.md` 7 |
| Controller seam | `open_harvest_source`, `harvest_motion_window` (`video_motion_library_controller.py`) |
| Library catalog, PNG thumbnail per asset (no moving preview) | `motion_library/store.py`, `importer.py`; manifest has only an in-process lock |
| Phone controls that queue nothing (`CompiledAction.apply`, idempotent by receipt) | `src/app/phone_control/plan.py`, `lane_ops.py` |
| Phone catalog sections (≤60 KiB each) and rating media in its own gateway store | `phone_control/sections.py`; `review_gateway/rating_store.py`, `src/app/review_gateway_ratings.py` |
| Follow a driving video: engine table, length plan, preparation | `src/video/make_modes.py`, `driver_intent.py`, `motion_source_preparation.py` |
| Align Motion and "Fit to my subject" (DWPose or faces, CPU, never mirrors) | `motion_alignment_preparation.py`, `auto_fit_detection.py`; `docs/runbooks/motion_alignment.md` |
| Phone clips: Make video, Again with changes, variants; driving engines excluded | `phone_control/clips.py`, `sections_engines.py`, `site_phone_video.py` `phone_specs` |
| Re-run of a driven clip from the phone: only when the prepared driver can be reused | `motion_rerun.py` `driver_rerun_plan`; `clips.py` `_rerun_clip` |

Two facts found while reading the code:

- **Align accepts Animate-2 1.3.0.** `alignment_support` has no version gate: it checks the graph shape and a verified
  runtime revision, and 1.3.0 (the picker default) passes. `motion_alignment.md` and `STATUS.md` still say "1.2.0
  only". No aligned 1.3.0 job is known to have run.
- **Two stores would lose updates.** `MotionLibraryStore` writes the whole manifest from memory. The phone path must use
  the app's one `VideoWorkflowController`, never its own store.

## 2. Goals and non-goals

**Goals.** Cut a movement from a clip on the phone; see the movements that exist; make a picture, or a frame of a clip,
perform one, with automatic line-up or none.

**Non-goals.** No manual alignment (drag, points, mirror, crop), no Fit preview picture, no editing or removing library
assets, no import or Blender conversion from the phone, no Fun Control on the phone, no change to which workflows are
approved, no automatic harvest or job, no new default or recommendation.

## 3. PM-1: Harvest from the phone

### 3.1 Flow

Entry: a **Harvest ▸** button on a Harvest-lane item in the Lanes view, and as that lane's tools button under the
picture (LANE-FREE: the lane acts on the item on screen). An item not published to the phone stays desk only.

```
┌──────────────────────────────────┐  header
│ ‹  Harvest · clip 2/3            │
├──────────────────────────────────┤
│                                  │
│      clip; loops the chosen      │  at least 75% of the height
│      part once both ends are     │  under the header
│      set; tap = play/pause       │
│                                  │
├──────────────────────────────────┤
│ ▏───[█████████]──────▕  1.2–3.1 s│  row 1: scrub bar with the chosen part
│ [‹ frame][Start][End][frame ›]   │  row 2
├──────────────────────────────────┤
│            [ Harvest… ]          │
└──────────────────────────────────┘
 Harvest… opens a sheet in place:
   Name  [ wave              ]
   Movement  [wave][turn][dance][walk][other…]      (optional)
   "Frames 29–74: 46 frames, 1.9 s at 24 fps."      (the PC's summary)
                                 [ Save movement ]
```

- **Marks are the frames seen.** **Start** and **End** take the presentation time of the frame on screen
  (`requestVideoFrameCallback` `mediaTime`; `currentTime` where it is missing). **Both marked frames are included.**
- **Frame step** seeks one frame at the rate the PC reported.
- **Hint** when the chosen part is longer than the follow engine's longest clip (3.4 s today): "Follow a movement uses
  the first 3.4 s."
- After a save: "Saved as *wave*" with **Cut another** and **Done**. The lane item is marked done at the first save.
- The phone offers no cadence choice: the cut keeps the source frame rate (the harvest default). Following resamples to
  the engine's rate itself.

### 3.2 Contract

A new **control** `motion_harvest`, target `item` (so the PC re-hashes the file before anything), handled like
`lane_ops`: `CompiledAction` with `records=()` and `apply`. It needs the phone's queueing grant, as other controls do.

| Member | Meaning |
|---|---|
| `step` | `prepare`, `confirm`, `queue` (PC away: the gateway still plays the clip) |
| `first_s`, `last_s` | seconds of the first and last frame **included**; both absent on a facts-only `prepare` |
| `name` | optional, ≤120 characters |
| `label` | optional motion label, ≤40 characters |

PC mapping, with `harvest_window`'s existing exact rational arithmetic:
`start = floor(first_s*rate+1/2)`, `end = floor(last_s*rate+1/2) + 1`, passed as `unit="frames"`. The phone never
needs the rate to be right: the PC owns it.

- **Facts prepare** (no marks), sent when the screen opens: opens the source and returns `{fps, rate, frame_count,
  seconds, follow_max_s, existing}`, or the refusal. A block is then shown before any marking.
- **Prepare with marks** adds `{start, end, frames, seconds, reuse}` and the summary ("nothing is queued; the original
  is not changed").
- **Confirm / queue** runs `harvest_motion_window` and answers `receipt.result.motion_harvest = {status, asset_id,
  name, frames, seconds, start, end, not_applied}`.
- **Lineage.** The PC passes the clip's job id as a *claim* to `open_harvest_source` with the item's file, so History
  can verify it (`verified`, `recorded` or `path_only`). The desktop lane claims none; nothing is strengthened.
- **Long work.** The encode runs on a one-slot background worker from the thread registry, keyed by receipt id; the
  record answers `in_progress` until it ends (`StillWorking`, as `assist`). `GatewayActions._admit_compiled` must
  re-raise `StillWorking` instead of turning it into `compile_failed`. PM-3 reuses the worker.
- **Idempotency.** A small per-receipt result file answers `done_before`; a restart mid-encode simply harvests again,
  and the engine's reuse rule prevents a second asset. App close cancels FFmpeg and publishes nothing.
- **Lane write.** On `harvested`, `reused` or `duplicate`, if the item is in lane `harvest`, the PC writes the same row
  the desktop does (`save_lane_move` to `done`; a held item stays held). Already done: nothing is written. A refusal or
  failure leaves the lane alone.
- **One controller.** The runtime stack resolves `app.get_video_workflow_controller()` once, at construction on the main
  thread, and hands it to the handler (its lazy creation is not thread-safe).

### 3.3 Refusals

Refusals use the existing code `choice_unavailable` (or `source_changed`) with
`result.motion_harvest = {code}`. **The phone words each code itself;** harvest messages contain PC paths and are never
sent.

| Case | Code | Phone says | When |
|---|---|---|---|
| No library folder chosen | `library_unavailable` | Choose a Motion Library folder on the PC first. Your marks are kept. | facts prepare |
| Variable frame rate | `variable_frame_rate` | This clip's frame rate varies. Re-encode it at a constant rate on the PC. | facts prepare |
| No frame rate | `frame_rate_unknown` | The frame rate is unknown. Harvest it on the PC by frame numbers. | facts prepare |
| End not after start, outside the clip | `window_*` | Set End after Start. | prepare |
| Over 2,400 output or 20,000 source frames (`MOTION_LIBRARY.md` 7.8) | `window_too_long` | Too long. Choose a shorter part. | prepare |
| Lossless file over 256 MiB | the engine's cap | Too large at this size. Choose a shorter part. | confirm (known only after encoding) |
| Item changed or gone | `source_changed` | The clip changed on the PC. | any |
| FFmpeg missing or probe failed | `probe_failed` | The PC could not read this clip. | any |

- **Content filter: not applied (OD-M11 No).** The phone shows these clips in Review and lanes without the PC's
  content filter, so phone harvest does not apply it either. A phone-wide safe mode would be its own package.
- **Identical cut** is success, not a refusal: "Already harvested as *wave*; nothing was re-encoded." A name or label
  that was not applied to the existing asset is said (`not_applied`).

### 3.4 Files, tests, size

| Side | Files |
|---|---|
| PC | new `src/app/phone_control/motion_harvest.py`, `prep_worker.py`; `registry.py`, `review_gateway_protocol.py`, `review_gateway_actions.py`, `runtime_stack.py`, `review_gateway_lanes.py` (flag) |
| Gateway | `docs/schemas/stablenew.review-gateway-sync.v1.json`, `store.py`, `sync_app.py`; new `static/features/harvest/` (screen, scrub, css); `features/lanes/`, `features/triage/` |
| Docs | one `REVIEW_GATEWAY.md` section; `motion_harvesting.md` phone paragraph |

Tests (hermetic; CPU FFmpeg clips of a few KB, fake gateway, headless Chromium):

- mark-to-frame mapping at 16, 24, 30 and 30000/1001 fps, both marks included, one-frame cut;
- every refusal row above, with **no path in any receipt**;
- a hidden clip is not opened; reuse and duplicate report correctly and still mark done;
- done is written once (replay, restart, held item) and never on a failure; no NJR, queue or runner is touched;
- the phone and desktop share one store: a concurrent annotate and harvest keep both changes;
- `in_progress` then answered; a queued request made while the PC was away;
- phone e2e: the picture is ≥75% at 375×812 and 412×915 with at most two rows; the sheet opens in place; an older
  gateway or PC shows "on the desk" as today.

Estimate: about **800 source + 600 test lines (~1,400)**.

## 4. PM-2: Harvested movements on the phone

### 4.1 Flow

**Create > Movements**: a two-column grid of looping previews (only visible tiles play, at most four), newest first,
with the name and length. Tapping one opens it full screen: the preview ≥75%, one row (name · length · rate ·
harvested), one row (**Follow this ▸**, from PM-3). A movement appears here soon after PM-1 saves it. With the PC away
the list and the previews already on the gateway still show.

### 4.2 Catalog section

New section `motions` (`motion_prompts` is a different thing, prompt words). Published only to a gateway that lists the
feature `motion_media`; replaced whole; rebuilt after a harvest and when the library revision changes.

```json
{"motions": [{"id": "<asset_id>", "sha256": "<asset digest>", "name": "wave", "label": "wave",
              "seconds": 1.9, "fps": 24, "frames": 46, "w": 480, "h": 832, "harvested": true,
              "preview": "<sha256 of the preview>", "poster": "<sha256>"}],
 "total": 57, "truncated": false}
```

No path, no original file name, no notes. An asset that is missing or changed on disk is left out; the PC's content
filter is not applied (OD-M11 No). About 350 bytes an entry, so 100 entries fit the 60 KiB limit.

### 4.3 Preview media

- Made on the PC with a bounded FFmpeg child (`run_bounded_process`), one at a time, only when the sync worker is idle,
  as rating copies are: H.264 `yuv420p`, long side 360 px, 12 fps, the **first 8 s**, no audio, `+faststart`; poster
  JPEG at 240 px.
- Cached beside the sync ledger by `(asset sha256, recipe version)`; a failed preview is skipped with a log line and
  retried after a restart, and the entry shows its poster or a placeholder.
- Uploaded and stored **apart from item media**, following the rating-media precedent: gateway table `motion_media`
  with its own folder, `PUT /sync/v1/motion/{sha256}` and `GET /phone/api/motion/{sha256}` (range requests, same
  authentication as other media). Review retention and purge never touch it.

| Cap (OD-M4) | Value |
|---|---|
| Movements listed | 100, newest first |
| One preview | 1 MiB (re-encoded once at a higher CRF, else no preview) |
| One poster | 64 KiB |
| Gateway total | 128 MiB, enforced by the gateway on upload |

**Eviction.** The latest `motions` section is the authority: the gateway deletes media it does not name once it is 24 h
old. A movement that drops past the cap loses its preview there; nothing on the PC changes.

**Which assets** (OD-M6): harvested assets and any asset marked **Good for motion driving**. Batch-converted mocap
(possibly thousands) is not listed unless marked.

### 4.4 Files, tests, size

| Side | Files |
|---|---|
| PC | new `src/video/motion_library/phone_preview.py`, `src/app/phone_control/sections_motions.py`, `src/app/review_gateway_motions.py`; `review_gateway_sync.py`, `review_gateway_client.py`, protocol |
| Gateway | new `motion_store.py`, `motion_routes.py`; `catalog_sections.py`, `sync_app.py`, `phone_app.py`, schema; new `static/features/movements/` |

Tests: the section never exceeds 60 KiB (long names, over-cap, `truncated`); selection rules;
preview is made once per asset and recipe, is within caps and plays (CPU FFmpeg); upload refuses an unnamed or oversize
digest; eviction keeps named media and removes the rest after 24 h; review purge leaves it; no path in any payload;
older gateway gets nothing; e2e grid and full-screen height. Estimate: **1,050 source + 650 test lines (~1,700)**.

## 5. PM-3: Follow a movement

### 5.1 Flow

**Make a clip** gets two chips at the top: **From words** (today) and **Follow a movement**. Entry from a picture, from
a clip, or from **Follow this ▸** in Movements.

```
┌──────────────────────────────────┐
│ ‹  Follow a movement             │
├──────────────────────────────────┤
│   start picture   (movement,     │  at least 75%; the movement
│                    looping inset)│  preview is a corner inset
├──────────────────────────────────┤
│ [wave ●][turn][dance][walk] →    │  row 1: movements (moving posters)
│ [Line up: fit ▾][3.4 s ▾][Words][Seed ▾][Variants]   row 2
├──────────────────────────────────┤
│          [ Check and queue ]     │  → the PC's summary sheet, then Queue
└──────────────────────────────────┘
 For a clip, the start picture has [Last frame][This frame]  (OD-M2).
```

The summary says: engine and version, the movement, "Uses the first 3.4 s of 5.0 s", how it was lined up ("fitted:
size 118%, moved 6% right"; "from faces, less exact"), the appearance words sent, the warnings (experimental
Wan-Animate-2, VRAM and any other), and "about 7 minutes a clip".

### 5.2 Contract

A new item action `follow_motion` for image **and** clip items. Its settings:

| Key | Values | Default |
|---|---|---|
| `motion_asset`, `motion_sha256` | from the `motions` section | required |
| `align` | `fit`, `none` | `fit` (OD-M3) |
| `frame`, `frame_s` | `last`, or `at` with the seen time (clip items only) | `last` |
| `duration_seconds` | clamped to the engine and the movement | whole movement, up to 3.4 s |
| `prompt` | appearance words | the desktop's `DEFAULT_DRIVER_PROMPT`, shown |
| `preset`, `seed`, `smooth` | as Make video | desktop's |

The engine is **not** a setting in this package: it is the Follow a driving video picker default,
`wan_animate2_drive_i2v_v1` 1.3.0. Driving engines stay out of the `engines` section (an older page would treat one as
prompt-only). A new section `follow_engine` carries `{id, version, label, warnings, length, align_supported}`.

### 5.3 What the PC does

One new Tk-free composer, `src/video/follow_clip.py`, assembles the form the desktop tab would submit, from the same
pure functions the tab's driver host uses:

1. Resolve the engine and check its `alignment_support`.
2. Verify the movement with `plan_driving_handoff` (re-hash; changed or missing refuses) and build
   `motion_library_asset` with `binding_for_submission`.
3. Start picture. An image item: the re-hashed file. A clip item: the last frame (`clip_last_frame`) or the frame at
   `frame_s`, written as a new content-addressed PNG in `continue_frames/` (already never published as an item). The
   recorded frame PNG is used while it exists; otherwise, and for a smoothed, trimmed or looped clip, the published
   video is decoded and the summary says so. This shares `src/review/clip_frames.py` with CLIP-REVIEW CR-4; whichever
   package comes first writes it.
4. Length: `plan_driver_clip` and `working_cover`. Only the first part of a longer movement is used.
5. **Prepare Motion Source** (`prepare_for_form`, `workflow_rate`).
6. `align=fit`: `AutoFitDetector.fit` as `detect_alignment_fit` does, then `prepare_aligned_for_form`. It never
   mirrors; if mirrored would be closer the summary says to do that on the PC.
7. Build with `build_phone_clip` and `VideoWorkflowNjrBuilder`, which re-verifies the prepared or aligned record and the
   library hash. `phone_specs` is not widened; the follow path passes its one spec.

Then the existing path: `Intent -> Compiler -> NJR -> JobService -> Queue -> PipelineRunner.run_njr`, admitted by
`admit_phone_records`. The apply module holds no queue or runner. The job records `phone_control` provenance including,
for a clip, `source_clip {job_id, sha256, frame}`.

- **Consent.** The existing experimental opt-in, unchanged: the form carries `experimental_opt_in` and the phone
  warning surface, Queue on the summary showing the warning is the job's consent, and the accepted warnings are frozen
  in the NJR. No extra tick and no global switch. (The licence tick is LTX-only.) A request made with the PC away uses
  the one tap as that opt-in (`AGENTS.md` section 2).
- **Fit that cannot be done** (no person found, outside the supported size or shift) **refuses with the reason**; it
  never runs unaligned unasked. The phone offers **Queue without lining up**, which prepares again with `align=none`
  (OD-M7). Missing DWPose falls back to faces with a warning, as on the desktop.
- **Time.** Preparation and fit are CPU FFmpeg and DWPose, durations unmeasured. They run on PM-1's worker, answer
  `in_progress`, and the result is cached by its inputs so Confirm does not prepare twice.
- **Real blocks** stay refusals: missing runtime or models, no `--disable-pinned-memory` launch, changed files, over the
  upload or preparation limits.

### 5.4 Re-run, variants, other engines

- **Variants:** one of `motion_asset`, `align`, `preset` or `seed`, 2 to 4 values, one batch, one admission, shown in
  the existing compare view. Different movements or line-ups each get their own prepared clip.
- **Again with changes** keeps today's rule (`DRIVER_REUSE` only): seed and words work; the sheet disables **Length**
  for a driven clip, because an aligned clip cannot be re-prepared by a re-run.
- **Follow again** on a followed clip reopens this sheet prefilled (publisher adds `info.follow {asset_id, align,
  frame, job}`), to change the movement, line-up or length. It queues a new job that records the earlier clip's job in
  its provenance.
- **Continue clip** on a followed clip is unchanged: driving engines cannot be continued. **Make Video** from its last
  frame still works.
- **Fun Control Canny** is not offered. Align is refused for it (it turns frames into edges, so a border added by
  alignment would become an edge), it requires exact preparation, takes at most 49 frames, and is a VRAM-limited trial.
  If it is offered later (OD-M8), `align` must be forced to `none` with that reason.

### 5.5 Files, tests, size

| Side | Files |
|---|---|
| PC | new `src/video/follow_clip.py`, `src/review/clip_frames.py` (if CR-4 has not), `src/app/phone_control/follow.py`, `sections_follow.py`; `registry.py`, protocol, `review_gateway_publish.py` |
| Gateway | schema, action list and feature `follow_motion`; new `static/features/follow/`; `features/clips/sheets.js` |
| Docs | a `REVIEW_GATEWAY.md` section; correct "1.2.0 only" in `motion_alignment.md` and PR-VID-MOTION-420 |

Tests (fake detector, CPU FFmpeg, no runtime):

- **parity:** equal choices give the desktop tab's NJR (driver, prepared or aligned record, library binding, seed,
  length), for `fit` and `none`, as `test_phone_clip_parity.py` does;
- the warning is on the summary and frozen in the NJR; `JobService` refuses without the opt-in;
- a changed movement or picture between Prepare and Confirm refuses; fit failure refuses and queues nothing;
- clip start frame: last, at a time, PNG present or decoded, source bytes unchanged, not published as an item;
- one preparation across Prepare and Confirm; variants admitted once; offline queue; replayed receipts add no job;
- re-run: seed and words reuse the aligned clip; length is refused; older gateway or PC shows no new chip;
- e2e: picture ≥75% and two rows.

Estimate: **1,200 source + 900 test lines (~2,100)**.

## 6. Rules that apply to all three

- **Warn, don't block.** Experimental, VRAM and less-exact-fit are warnings. Only the refusals named above block. No
  soft resource stop is added.
- **Deploy order.** Gateway first. Each feature is named by the gateway (`motion_harvest`, `motion_media`,
  `follow_motion`) and the PC sends nothing new otherwise; an older phone page keeps working.
- **Phone layout.** Picture or clip ≥75% under the header, at most two thin chip or scrub rows, sheets open in place,
  checked by e2e at both sizes. New static files stay under the 400-line cap.
- **Staging first.** Each package changes what the owner sees, so it goes to staging with seeded fixtures and the owner
  looks before production. No real media or explicit material in fixtures.
- **Privacy.** No PC path, file system name or LAN address in any payload or doc.

## 7. Packages

Order **PM-1, PM-2, PM-3**, one at a time: they share the schema, protocol and gateway page files with each other and
with CLIP-REVIEW CR-2 to CR-4. PM-1 is useful alone; PM-3 needs PM-2's list. The orchestrator assigns
`REVIEW_GATEWAY.md` section numbers.

| Package | Class | Model / effort (Claude · Codex) | Size |
|---|---|---|---|
| PM-1 Harvest from the phone | Standard | Sonnet 5.5 High · GPT-6.1 Sol High | ~1,400 |
| PM-2 Movements and previews | Standard | Sonnet 5.5 High · GPT-6.1 Sol High | ~1,700 |
| PM-3 Follow a movement | Standard | Sonnet 5.5 XHigh · GPT-6.1 Sol XHigh (job compile and consent) | ~2,100 |

- **Controller Surface Assessment:** no `AppController` or ratcheted controller change is planned; existing controller
  methods are called. If one must grow, stop and report.
- **Validation:** focused tests per package, then `python tools/ci/run_pr_gate.py --parity`; hosted CI is the full
  suite. No GPU or ComfyUI run inside any package. One owner-authorized aligned 1.3.0 phone job after PM-3 is the first
  physical evidence; until then it is unproven.

## 8. Risks and weak points

| Risk | Mitigation |
|---|---|
| The browser's frame time does not match the PC's frame by one | Marks use the shown frame's media time; the summary states frame numbers; checked on the real phone on staging. Containers with a non-zero start time are untested |
| The phone may be showing a transcode, not the original | The transcode keeps the frame rate; the PC cuts the original. Unverified for an odd-rate import |
| A harvest cannot be undone: library assets cannot be removed | Prepare and Confirm with a summary; removal is a separate library package |
| No picture of the line-up before queuing, so a bad fit costs about 7 minutes of GPU | The summary states the numbers and warnings; the aligned first frame as a preview is the likely follow-up |
| Whether aligned input improves motion is **unverified**, yet `fit` is the default (OD-M3) | `none` is one tap and a variant; the summary does not claim improvement |
| Auto-fit refuses common cases (subject far off centre) | The reason plus **Queue without lining up** |
| Movements longer than 3.4 s are cut to their start | Said on the harvest screen and in the summary |
| Preparation on the sync path could stall phone sync | One background worker and `in_progress`; times unmeasured |
| The composer drifts from the desktop tab | NJR parity test is acceptance; the desktop host is not rewired in PM-3 |
| A phone harvest does not refresh an open desktop Motion Library tab | It appears at the tab's next refresh; noted, not changed |

## 9. Owner decisions (answered 2026-11-30)

OD-M1 to OD-M10 were accepted as recommended. OD-M11 was answered **No**: the phone does not apply the PC's content filter anywhere, so refusing a clip the phone already shows would block without protecting anything.

| ID | Question | Decision |
|---|---|---|
| **OD-M1** | Phone scrub control and frame accuracy | A scrub bar showing the chosen part, **‹ frame / frame ›** steps and **Start** / **End** on the frame seen, both included; the PC rounds to the nearest frame and states the numbers |
| **OD-M2** | Which frame of a source clip starts the new one | **Last frame** by default (same as Continue); **This frame** is one tap |
| **OD-M3** | Line up automatically, or not by default | **Fit by default**, `none` one tap, never mirrored. Its benefit is unproven |
| **OD-M4** | Preview caps on the gateway | 100 movements, 360 px, 12 fps, first 8 s, 1 MiB each, 128 MiB total; unlisted media removed after 24 h |
| **OD-M5** | Are harvest names required | **No.** Pre-fill the movement label, else "Movement, date and time"; editable. No refusal for a blank name |
| **OD-M6** | Which library assets the phone lists | Harvested, and marked Good for motion driving |
| **OD-M7** | When Fit cannot be done | **Refuse with the reason** and offer Queue without lining up; never run unaligned unasked |
| **OD-M8** | Fun Control Canny on the phone | **Not now.** Animate-2 only |
| **OD-M9** | Does one cut mark the lane item done | **Yes** (desktop parity); more cuts from Cut another or the Finished list |
| **OD-M10** | May Harvest and Follow wait for an away PC | **Yes** (RG-160); refusals show on the receipt |
| **OD-M11** | Does the PC's content filter apply to phone harvest and the movement list | **No** (owner, 2026-11-30): the phone applies it nowhere today; a phone-wide safe mode would be a separate package |

## 10. Authorization and stop conditions

This document authorizes no implementation. Each package needs the owner's answers that touch it. A package stops and
reports if: the desktop form cannot be reproduced without moving GUI behaviour (PM-3); a second library store or a
manifest format change would be needed; or aligned 1.3.0 preparation fails its verification (then PM-3 offers `none`
only, and says why). No `STATUS.md` edit until a package closes.
