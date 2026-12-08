# VIDEO-UX: a simpler Video Workflow tab and a Motion Library tab

Status: open

Status: **design only** (2026-11-28). No source, schema or test changes. The owner decided D1-D8 on 2026-11-28
(section 8). Packages are in section 7, including the VUX-9 two-shot plan (7.1) and VUX-10 auto-fit (7.2).

Owner request (2026-11-28), in the owner's own words:

> The Video Workflow workspace and layout also need more of a re-design, it's too jumbled, nested, and confusing.
> There are too many places you can have a source image (or multiple images) and it isn't clear what's actually being
> selected to be run. Aligning the motion is very difficult (so many options or controls can be entered, but no
> explanation of what to put into each of the fields) ( but mirroring is very useful, I was able to figure that out),
> it needs to have easier controls (like manually crop, move/center, resize, etc.) so that you can quickly and easily
> apply the controls and know what is happening. I think the very top of the workflow needs to have the options (so
> "Make" with the option buttons), and dependent on what is selected, anything that doesn't apply to that section gets
> hidden or tucked away. The whole motion library, and the ability to create needs to be in its own workflow tab
> probably, and a coherent sense and design for how that works, and then for a video workflow that you can have a
> driving video, you can select from the library. So it would make sense to me, that if it's only prompt driven, all
> the other non-prompt centered options disappear. If it is prompt plus motion source, then those are what is visible.
> If a motion source video is shorter than the requested length, the user should have options for how to handle that
> (loop the driving motion source, have the prompt handle it before or after, set a specific time for the driving
> video to kick in, etc.).

## 0. Repository identity and evidence

- Repository: `destroyer42/StableNew2` (public). Branch `claude/video-ux-redesign` from `origin/main` `1cfa7dab`.
- Read-only reading of the code named below. The app was not started, and nothing ran on the GPU or in a browser.
  Control counts are approximate, from reading the widget code (every button, entry, combobox, check, radio, slider,
  editable text, tree and disclosure toggle counts as one control).
- Main files: `src/gui/views/video_workflow_tab_frame_v2.py` (3,169 lines; `TF` below), `video_workflow_sections_v2.py`,
  `video_workflow_layout_v2.py`, `video_workflow_task_panel_v2.py`, `video_workflow_motion_intent_v2.py`,
  `video_workflow_driver_host_v2.py`, `video_workflow_alignment_host.py`, `motion_alignment_dialog.py`,
  `video_workflow_motion_library_panel_v2.py`, `video_workflow_batch_panel_v2.py`, `video_workflow_continue_v2.py`,
  `video_workflow_sequence_panel_v2.py`, `video_workflow_media_pane_v2.py`, `video_workflow_recent_outputs_panel_v2.py`;
  `src/video/{workflow_tasks,motion_intent,driver_intent,motion_presets,motion_source_plan,motion_alignment,
  driving_frame_consumption,sequence_admission,loop_export,clip_finishing}.py`; the catalogs
  `src/video/workflow_catalog{,_wan_a14b,_wan_animate2,_ltx25,_fun_control}.py`;
  `src/gui/controllers/video_workspace_handoff.py`; `src/video/video_workflow_njr_builder.py`.
- Docs: `docs/Subsystems/Video/VIDEO_PIPELINE.md` §4–5, `MOTION_LIBRARY.md`, `docs/work_packages/V1_motion_controls.md`
  (§5 and the §14 re-scope), `docs/work_packages/PHONE-CONTROL_phone_control_layer.md` (§3.2 W5, §5.1 `engines`, P4).
- The brief mentioned "about 107 controls" from the 2026-10-22 GUI audit. That audit has no control count; its Video
  Workflow row is qualitative (`docs/audits/2026-10-22_gui_ux_audit_and_tranche.md:50`). The counts below are new.
- This is a one-model assessment with a labelled self-critique (section 10). It is not an independent review.

## 1. The decision and what success looks like

**Decision.** How to restructure the Video Workflow tab so that the operator picks what to make first, sees only what
that choice needs, can always see which picture will run, can line up a driving video by dragging it, and can choose
what happens when a driver is shorter than the clip. The Motion Library also needs a home of its own.

**Success, in the owner's terms.**

1. The top of the tab is **Make** with option buttons. Choosing one hides everything that does not apply.
2. There is **one place** that shows the source picture (or a clearly labelled set of pictures), with "This image will
   run" on it. Every other way in (Review, History, Pipeline, a re-run) fills that one place.
3. Lining up a driver is **drag to move, drag a corner to resize, Centre, Mirror, Crop**, on a live overlay. The
   numbers underneath are in plain words, for anyone who wants them.
4. A driver shorter than the clip offers **named choices** with a timeline that shows what will happen.
5. The **Motion Library is its own tab** for importing, cutting, tagging and checking clips. **Use in Video** sends a
   clip to the Video tab's Motion card.
6. One **Queue** button, with a one-line summary above it of exactly what will run.

**Invariants (unchanged by every package).** The GUI builds intents only:
`Intent -> Compiler -> NJR -> JobService -> Queue/Repository -> PipelineRunner.run_njr`. There is no new queue,
runner, compiler or history store. Admission, replay and the NJR schema stay as they are, except where a package
states an additive change: VUX-6 (the preparation record), VUX-9b/9c (sequence segments and admission) and VUX-10
(alignment provenance). The task ids `animate`, `follow_clip`, `between_images`,
`continue_clip`, `sequence` and `batch` stay, so saved form state, handoffs, re-runs and tests keep working. Persisted
tab ids are not renumbered or deleted (audit rule, `2026-10-22_gui_ux_audit_and_tranche.md:20`). A new tab may be added.

## 2. The current state, from the code

### 2.1 Where a source picture can be set, and which one Queue uses

Seventeen places set a picture today. Thirteen of them are on the Create form or feed it.

| # | Where (file:line) | What the operator sees | Writes | Role |
|---|---|---|---|---|
| 1 | TF:559-567, 3014 | "Source Image" entry + "Browse..." | `source_image_var` (Browse also leaves batch mode and switches Many images or Continue to Prompt-only) | start image |
| 2 | TF:568, 3077 | "Use Latest Output" | `source_image_var`; clears `_source_bundle` | start image |
| 3 | TF:1158 | "Make Video" in Review, Pipeline preview, Job History | `source_image_var` + lineage; clears the batch; applies Make Video defaults | handoff, one image |
| 4 | TF:1178 | Job History "Make Video" on a video job | `source_image_var` = thumbnail, else source path, else first frame; sets `_source_bundle` | handoff from a clip |
| 5 | TF:2950; handoff.py:66 | Review "Make Video" with several images | batch sources; `source_image_var` left as it was | handoff, batch |
| 6 | batch_panel:94-109 | "Select Images...", "Select Folder...", "Include subfolders", "Clear Sources" | batch sources | batch |
| 7 | TF:606, 2914 | "Preview Frozen Plan" | turns the single image into a one-item batch | hidden batch |
| 8 | sections:273-279 | "End image" + "Browse..." (Start and end image) | `end_anchor_var` | end image |
| 9 | sections:290-300 | "End Anchor" + "Browse..." (Keyframes and conditioning) | the same `end_anchor_var` | end image |
| 10 | sections:302-314 | "Mid Anchors" ("Optional, separated by ';'") | `mid_anchors_var` | anchors (no production engine uses them) |
| 11 | sections:348-364 | "Depth Map" + "Browse..." | `depth_path_var` | reference still (no production engine uses it) |
| 12 | continue_v2:65-85, TF:2296 | "Continue this clip"; "Continue from" slider; "Continue as prompt-only motion"; "End on a picture..." | `source_image_var` = chosen frame | continue frame |
| 13 | TF:2343 | "Re-run with tweaks..." (Recent outputs, Job History) | `source_image_var` = the job's source; anchors | re-run |
| 14 | storyboard_panel_actions:162-174 | Storyboard "Open", "Import JSON", "New Storyboard" | `source_image_var` | sequence restore |
| 15 | sequence_panel:58-68 | per shot "Keyframe (optional)" + "Browse..." | the shot's keyframe | per-shot image |
| 16 | main_window_v2:2017; TF:319 | none (restore at start) | `source_image_var`, anchors | saved state |
| 17 | video_eval_editor_dialog:251 | eval plan "Browse…" | the plan's own sources | Evaluate only |

**What Queue uses.** There are four Queue buttons: "Queue Video Workflow", "Queue Batch" / "Queue N Videos",
"Queue Sequence" and "Queue Experiment". The header "Queue Video Workflow" (`_on_submit`, TF:3125) does this:

1. In **Continue a clip** it sends the clip and the chosen frame to the Continue facade and **never reads**
   `source_image_var` (TF:3127-3133).
2. While a batch is active the button is **disabled** (`_queue_blocked_by_batch`, TF:2925); the batch's own button
   queues the batch list.
3. Otherwise it sends `source_image_var` (TF:3139). If the engine declares a source preparation, **a cover-cropped copy
   is what actually runs** (`video_workflow_njr_builder.py:565-582, 1049`). The end image is prepared the same way.

So: **continue frame > batch list > `source_image_var`, set by whichever action ran last.** The form shows the picture
in three places (the header entry, the summary line "Source: <name> | …" and the right pane's preview). None of them
says "this is what will run", and none shows the cropped copy, which appears only in the readiness panel. There is no
end-image preview.

**Where the source goes wrong today** (each verified in code). The owner said "Yes, fix now" for the first, second
and sixth items; the orchestrator is fixing them in a separate bug-fix PR (section 7):

- **Multi-shot sequence:** the header Queue (styled primary) has no sequence branch. It queues **one clip from the start
  image** and ignores the shots. The real "Queue Sequence" button is styled secondary.
- **Continue a clip:** typing a path into "Source Image" changes the preview and summary, but Queue still continues
  from the clip frame. Browse instead silently leaves Continue for Prompt-only motion.
- **After a clip handoff:** Browse and the continue frame never clear `_source_bundle`, so the summary keeps the
  bundle's thumbnail and "Handoff: …" while Queue sends the browsed file.
- **"Preview Frozen Plan"** quietly enters batch mode. The header Queue is then disabled, and the batch button reads
  "Queue 1 Videos". `_single_frozen_plan` is never reset.
- **Batch mode:** the header entry and preview still show the old single picture. The line that would explain it,
  "Single image mode: the Source Image above is queued as one job.", is hidden whenever no batch is active.
- **A multi-image handoff drops the driving video:** `set_source_batch` keeps Follow a driving video, then
  `apply_make_video_defaults` switches to Prompt-only motion and clears the driver (TF:1116, 1786-1796).
- **The end image carries over** between tasks. "End image" and "End Anchor" share one variable, and the value is
  submitted if the next engine accepts an end anchor.

**Today versus proposed:**

| What | Places to set it today | Proposed |
|---|---|---|
| Start picture | 13 on or into the Create form (#1-7, 12-16) | **1** Source card; every way in fills it and it says "This image will run" |
| End picture | 2 fields on one variable ("End image", "End Anchor") | **1**, in the Source card, shown only in Start & end image |
| Several pictures | 3 (Review handoff, batch panel, Preview Frozen Plan) | **1**: the Source card's "Several images" switch |
| Driving video | 3 on Create (entry + Browse, Library "Use as Driving Video", re-run) | **1** Motion card: Library or a file |
| Length | 2 controls on one frame count ("Duration" in seconds, "Length" in frames) | **1**, in seconds |
| Movement choice | 2 ("Preset" and "Motion profile") | **1**: the Movement chips |
| Motion text | 3 ("Motion", Animate's "Motion Prompt", the shot's "Motion prompt (blank = form prompt)") | **1** "Motion words" field (shots keep their own words) |
| Queue buttons | 4 | **1** |
| Reset buttons | 2 ("Reset to suggested", "Reset to preset") | **1** |

### 2.2 Controls per section and nesting

About **235 controls** are built. About **40** are visible on a default Prompt-only motion screen with Advanced
closed, and about **55** with it open.

| Section (visual order) | Controls | Main labels |
|---|---|---|
| Fixed header | ~24 | source entry, Browse, Use Latest Output; "Make" + 6 radios; Create/Evaluate; Form/Media (narrow only); Queue Video Workflow, Preview Frozen Plan, readiness chip; notice; batch strip |
| Prompt + settings block | ~14 | Prompt, "Why these settings?", Driving video + Browse, Continue slider + 2 buttons, Motion + Suggest + Undo, Preset + Reset to preset, Duration, End image + Browse |
| Summary line | 2 | "Change" (opens Advanced), "Reset to suggested" |
| Advanced | 13, +5 for Animate-2 | Engine, Show experimental, Motion profile, Length, Seed, Smooth with RIFE, Negative, Loop, Trim from/to, Upscale 2x with SeedVR2, Use native SVD instead; Animate-2: Motion Prompt, Pose Strength, Pose Start %, Pose End %, Reference Image Strength |
| Follow-clip tools | ~10, + Motion Library ~62 | Prepare Motion Source (Start, End, Convert, Prepare, Cancel, Use original), Align Motion..., Discard alignment; library: 7 toolbar, 17 filters, 6 actions, 25 detail fields + Save |
| Batch details | 3 | tree, Exclude Selected, Exclude Blocked |
| Multi-shot sequence | ~37 (2 shots) | 12 storyboard controls; 10 per shot; Add shot, Clip name, Queue Sequence, Check progress |
| Runtime readiness | 2 | Refresh, Fix ComfyUI Setup |
| Keyframes and conditioning | 15 | End Anchor, Mid Anchors, Camera Preset/Strength, Depth Source/Map, ControlNet Model, Control Weight, Guidance Start/End |
| Details | ~5 | Effective settings, Output Route, 2 help toggles |
| Right pane | ~13 | Show media, readiness guidance, Recent outputs (9 buttons in one row + tree) |
| Evaluate view | ~29 | eval panel; "Compare one control"; Rate & review |

**Nesting.** The deepest control is a Motion Library filter: 14 widget levels in code, and about 5 levels for the
operator (Create > follow-clip tools > Show Motion Library > Filters > the box). Two disclosures sit inside other
disclosures: Keyframes > Advanced Conditioning, and Details > Effective settings.

### 2.3 What applies to which task and engine

The task row already exists ("Make" + six radios, `video_workflow_task_panel_v2.py:36-48`; tasks in
`src/video/workflow_tasks.py:39-70`). It shows or hides a few rows (`_adopt_task`, TF:1783-1831). Most sections stay
visible whatever the task: header, Prompt, "Why these settings?", the summary line, Advanced, Runtime readiness,
Details and the whole right pane.

| Engine (workflow id) | Tasks | Length | Takes |
|---|---|---|---|
| A14B CK full picture (`wan22_i2v_a14b_4step_full_picture_v1` 1.1.0), approved, the default | Prompt-only, Continue, Multi-shot, Many images | 17-121 frames at **16 fps** (≤ 7.6 s), default 81 (5.1 s) | start image |
| A14B start/end (`wan22_i2v_a14b_flf_v1`), experimental | Start and end image only | A14B 480x832 / 832x480 sizes | start + end image |
| Animate-2 driver (`wan_animate2_drive_i2v_v1` 1.3.0), experimental | Follow a driving video only | 17-81 frames at **24 fps** (≤ **3.4 s**), default 41 | start image + driver |
| LTX-2.5 (`ltx25_distilled_i2v_v1`), experimental, licence tick | Prompt-only (behind Show experimental) | 25-121 at 24 fps, step 8 | start image |
| TI2V-5B (480p 1.3.0, 720p 1.0.0), approved | Prompt-only, Continue, Multi-shot, Many images | 17-81 at 24 fps | start image |

**Controls that never apply in production**, though they are built and some are visible:

- "Motion profile", "Mid Anchors" and the whole "Advanced Conditioning" block (camera, depth, ControlNet). No production
  catalog spec binds them (only `tests/helpers/video_contract_registry.py` does). "Keyframes and conditioning" is
  therefore effectively never useful. Its End Anchor duplicates "End image", and the ControlNet fields are submitted
  without any gating (TF:1227-1232).
- "Negative" is always shown: `form_visibility.negative_prompt` is computed but never read. The help text says Animate-2
  ignores it (`stage_setting_help_v2.py:145`). A14B 4-step and LTX run at cfg 1, so a negative prompt probably has no
  effect there either; that is an inference, not something the code states.
- "Smooth with RIFE" and "Use native SVD instead" show for every engine.

### 2.4 Align Motion today, in plain words

It opens from "Align Motion..." inside the folded "Adjust window and alignment" section. It is offered only for
Animate-2 (`motion_alignment_support.py:82-148`). What it does (`src/video/motion_alignment.py`): first the driver is
"cover" placed, the same as the workflow's own resize (scaled until it just fills the frame, centred, overflow cut
off). Then it is optionally mirrored, scaled **about the frame's centre** (not about the person), and shifted. Areas the
driver no longer covers are filled flat grey. Values out of range are refused, not clamped.

| Label today | Default, range | What it actually does |
|---|---|---|
| "Scale (uniform)" | 1; 0.25-4.0 | Makes the whole driving video bigger or smaller, around the middle of the picture. |
| "Shift right (+) / left (-)" | 0; ± one frame width, in **pixels** | Moves the whole driving video sideways. |
| "Shift down (+) / up (-)" | 0; ± one frame height, in pixels | Moves it up or down. |
| ▲ ◀ ▶ ▼ | 10 px a click | Nudges the two shifts. |
| "Mirror left-to-right" | off | Flips the driver; the person now moves the other way. Never automatic. |
| "Reset to unaligned" | | Back to 1 / 0 / 0 / no mirror. |
| "Corresponding points (optional)": kind + "Mark pair", "Remove", "Clear", "Suggest alignment", "Accept", "Discard" | up to 12 pairs | Click a body point on your picture, then the same point on the driver; "Suggest" fits size and position from the pairs. |
| "Subject bounds (optional, entered by you)": three x0,y0,x1,y1 boxes + "Use bounds" | | Only checks whether the person stays inside the frame. Moves nothing. |
| "What you know about the subjects (reported, not verified)": Kind, Framing, Viewpoint, Camera movement (both), Root displacement, Start pose, Subjects | "unknown" | Only feeds the advisory "Compatibility" text. Changes nothing. |
| "Apply and prepare", "Prepare again", "Cancel", "Discard alignment", "Reload frames", "Close" | | Makes the aligned copy of the driver. |

There are **no tooltips** in the dialog. The preview is two 340x560 canvases of **still frames** (up to 9 sampled
frames, "Play" steps through them every 450 ms), with "Side by side" / "Overlay" and an "Overlay opacity" slider. The
pixels use the same `transform_frame` as the real clip, so the preview is truthful. That is a good base to build on.

The aligned clip enters the job as the prepared-motion record (`prepared_motion_source`), and the NJR records
`alignment{scale, translate_x, translate_y, mirror, …}` (`video_workflow_njr_builder.py:433-463, 941-958`).

### 2.5 A driver shorter than the clip, today

- **The engine** takes driver frame *i* for generated frame *i*, from the start, and **repeats the last driver frame**
  for the rest (`driving_frame_consumption.py:14-36`, verified on ComfyUI 0.37.0 and 0.38.0). It pins
  `video_frame_offset: 0`, and the consumption check refuses any other offset (`workflow_catalog_wan_animate2.py:249`).
- **Follow a driving video** fits the clip to the driver. It picks the largest legal length that fits ("Driver X s ·
  clip Y s (the driver ends there)", `driver_intent.py:129-149`; `motion_intent.py:151-186`). A driver under 17 frames
  keeps the 17-frame minimum and says "The driver is shorter than the engine's shortest length; its last frame is
  held."
- **Prepare Motion Source** holds the last frame and says so ("Held: the clip ends at source frame N…",
  `motion_source_plan.py:274-299`). "Convert to the workflow's frame rate" picks frames at real speed; off, a 30 fps
  driver plays at 0.8x.
- **Loop and ping-pong** exist only for finished clips (`loop_export.py`, `clip_finishing.py`), not for drivers.
- **Multi-shot sequences refuse driving videos** (`sequence_admission.py`: a driver is not among the supported inputs).

So today there is exactly one answer, "make the clip as long as the driver" (or hold the last pose under 17 frames),
and the operator is not asked.

**An important limit.** Animate-2 makes at most 81 frames at 24 fps, which is **3.4 s**. A driven clip longer than
3.4 s is not possible in one job on any engine here. "Loop the driver to fill 5 s" therefore means either a 3.4 s
clip, or a multi-segment driven job, which is new pipeline work (section 6).

### 2.6 The Motion Library today

It sits inline, inside the follow-clip tools, behind "Show Motion Library" (TF:840-861). A separate window was planned
in V1 and not built (`V1_motion_controls.md` §14).

- **Toolbar:** "Choose library folder...", "Import video...", "Import folder...", "Convert Motion...",
  "Batch Convert Motion...", "Refresh", "Copy into library", "Import as", "Tags".
- **Finding clips:** "Search", 10 filter boxes, 4 ranges and 3 checks.
- **Detail actions:** "Use as Driving Video", "Harvest Motion...", "Preview Conditioning...", "Relink file...", "Open",
  "Reveal"; "Edit details" with 25 fields.
- **Separate windows:** Harvest Motion (cut a frame window into a library clip), Convert Motion (FBX or BVH to video
  with Blender) and Batch Convert.

"Use as Driving Video" re-hashes the clip, checks the engine, fills only the driving-video field, switches to Follow a
driving video, and prepares automatically. The presets declare `library_tags`, but nothing uses them
(`motion_presets.py:61`), so choosing "Walk" does not filter the library. `MOTION_LIBRARY.md` §1.6 still tells the
operator to run Prepare Motion Source by hand, which V1-3 made automatic.

### 2.7 Confusing paths, in the tab's own words

- **Two length controls:** "Duration" (seconds) and "Length" ("N frames (~x s)") both write the frame count.
- **Two end-image fields:** "End image" and "End Anchor".
- **Two movement pickers:** "Preset" (Subtle, Gesture, Walk, Dance) and "Motion profile" (gentle, balanced, dynamic;
  never applied).
- **Three motion texts:** "Motion", Animate's "Motion Prompt", and the shot column "Motion prompt (blank = form
  prompt)", which is really the shot's prompt.
- **"Change"** on the summary line opens a section called "Advanced", beside "Reset to suggested". "Reset to preset" is
  another row away.
- **Jargon:** "Preview Frozen Plan", "Compare one control (baseline + up to 3 values, one admission)", "Smooth with
  RIFE", "SeedVR2", "Fix ComfyUI Setup", "Pose Start %" (it takes 0 to 1 and is a fraction of the sampling steps, not of
  the clip), "Fraction of the denoising schedule...", and the raw "Effective settings" line
  `workflow=<id> [default] | output=Reprocess [default] | anchor plan=source-only`.
- **Out-of-date help:** the Engine help still says "This is the main intent selector". The "Show experimental" tooltip
  omits LTX-2.5.
- **Duplicates:** "Harvest Motion..." in Recent outputs and in the library; "Open report" and "Review Motion…" twice
  in Evaluate; three continue actions ("Continue this clip", "Continue in Storyboard", "Continue as prompt-only
  motion").
- **Crowding:** Recent outputs packs 9 buttons into one row in a pane that can be 360 px wide. "Show experimental"
  and the engine detail label share one grid cell (sections:96, 122).

## 3. Approaches considered

| Approach | What it is | Verdict |
|---|---|---|
| **A. Tidy in place** | Keep today's layout; relabel, hide dead controls, add tooltips. | Fixes the jargon but not the owner's main complaints: four Queue buttons, a source in many places, alignment in a dialog, and the library inside the form. Its fixes are absorbed into B. |
| **B. Make bar + cards, on today's hosts** (chosen) | The existing task row becomes a segmented **Make** bar at the top. Under it sit a fixed set of **cards** (Source, Driving video, Line up, What happens, Length and size, Try variants), shown or hidden by a small Tk-free table per mode. There is one Queue and one Run summary. The library moves to its own tab. Each card wraps existing hosts (driver host, alignment host, continue host, sequence panel, batch session), so the submission paths are unchanged. | Chosen. It answers every point in the request. It reuses the code that works (task eligibility, pins and suggestions, the driver auto-prepare, the alignment transform and preview, the Continue facade). Each package can land and be tried alone. |
| **C. A step-by-step wizard** | Make → Source → Motion → Output → Review, one screen each. | Rejected. The owner queues packs and walks away (owner profile); a wizard slows repeat runs, and Re-run with tweaks needs everything on one screen. Steps are kept as **numbered cards** on one screen instead. |
| **D. Rebuild the tab in Qt** | `tests/system/test_qt_design_workspace.py` shows a Qt design workspace exists. | Out of scope. That would be a toolkit migration; this request is about layout and wording. Nothing here prevents it later. |

## 4. The redesign

### 4.1 Rules the design follows

1. **Pick first, then only what applies.** The Make bar is the first row. A card that does not apply to the mode is not
   built into view (`grid_remove`), not merely disabled. A control that is genuinely optional sits under one closed
   **Advanced** fold at the bottom of the card it belongs to. There are no folds inside folds.
2. **One owner per value.** Each value (source, end image, driver, length, movement, seed) has exactly one control. Every
   handoff writes that control.
3. **Say what will run.** The Source card badge, the driver timeline and the Run summary describe the job Queue will
   submit, using the same state the builder reads.
4. **Plain words, numbers second.** Labels are what the thing does ("Move right", "Size", "Follow strength"). Numbers
   are in percent of the picture, not pixels. Every field in an Advanced fold has a one-line hint under it.
5. **Never block silently** (warn-don't-block). A choice that cannot run says why and how to fix it.

### 4.2 Layout

```
┌─ Video ──────────────────────────────────────────────────────────────────────────────────────────────┐
│ Make  (•Prompt-only motion) ( Follow a driving video ) ( Start & end image ) ( Continue a clip )       │
│       ( Multi-shot )                                         Create | Evaluate                         │
│ One image, moved by the prompt and a movement preset.                                                  │
├──────────────────────────────────────────────┬───────────────────────────────────────────────────────┤
│ 1 Source card                                 │ What happens (prompt card)                             │
│ 2 Driving video   (driver mode only)          │ Length and size  (+ Finish fold, + Advanced fold)      │
│ 3 Line up the movement (driver mode only)     │ Try variants (optional)                                │
│   Shots (Multi-shot only)                     │ Recent outputs (collapsed strip; Play + More ▾)        │
├──────────────────────────────────────────────┴───────────────────────────────────────────────────────┤
│ A14B CK · 5 s · 3:4 · Gesture · new seed                     [Preview plan]  [ Queue ]                 │
│ Runs after the work already queued.                                                                    │
└────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

- **Make bar.** The existing `WorkflowTaskSelector` becomes a segmented row with its description under it. A mode no
  engine can serve is disabled with its reason as the tooltip (already built: `set_availability`).
- **Create | Evaluate** stays as the view switch at the right of the Make bar. Evaluate keeps the eval kit and Rate &
  review. Queue shows only in Create.
- **Two columns** above 1,100 px, as today (`TwoPaneLayout`). Below that, one column in card order; today's Form/Media
  switch goes away because the media preview now lives in the Source card.
- **The Run summary bar** sticks to the bottom of the tab and holds the only **Queue** and **Preview plan** buttons.
  Status and the "Queued … View in queue" notice show on its second line.
- **Runtime readiness** becomes a chip on the summary bar ("ComfyUI ready" / "ComfyUI not set up · Fix"), opening
  today's panel. It is no longer a section.
- **Removed from the form**: "Keyframes and conditioning" (no production engine uses it; code and specs are kept),
  "Motion profile", "Use native SVD instead" (SVD keeps its own tab), "Output Route" and the raw "Effective settings"
  (moved to **Preview plan**, which already shows the frozen settings). See decision D7.

### 4.3 What each Make option shows

`●` shown, `○` under that card's Advanced fold, `–` hidden. "Several images" is a switch on the Source card (D2), not
a mode.

| Card / control | Prompt-only motion | Follow a driving video | Start & end image | Continue a clip | Multi-shot |
|---|---|---|---|---|---|
| Source: one image + "This image will run" | ● | ● | – | – | ● (shot 1) |
| Source: "Several images" switch | ● | ● | – | – | – |
| Source: start → end pair | – | – | ● | – | – |
| Source: clip + "Continue from" frame | – | – | – | ● | – |
| Driving video card (library or file, length handling) | – | ● | – | – | – |
| Line up the movement card | – | ● | – | – | – |
| Shots card | – | – | – | – | ● |
| What happens: prompt | ● | ● (scene and look) | ● | ● (prefilled) | shared style words |
| What happens: Movement chips + Motion words + Suggest | ● | Movement chips only (they set the strengths) | – | ● | per shot |
| Length (seconds chips) | ● 2 / 3 / 5 / max 7.6 s | ● up to 3.4 s, or "as long as the driver" | ● | "Add" 2 s / same as the clip | per shot; total shown |
| Shape (aspect) + crop note | ● | ● | ● (both pictures) | inherited, read-only | ● |
| Smooth playback | ● | ● | ● | ● | ● (on the joined movie) |
| Finish fold: loop, trim, upscale | ○ | ○ | ○ | ○ | ○ |
| Advanced: engine, Show experimental, seed, Avoid (negative) | ○ | ○ (+ Follow strength, Likeness strength, Motion timing) | ○ | engine read-only; seed | ○ |
| Try variants | ● | ● | ● | – | – |
| Preview plan | ● | ● | ● | – | ● |

The negative prompt ("Avoid") shows only when the engine reads it (`form_visibility.negative_prompt`), which fixes the
always-visible case.

### 4.4 The Source card

```
┌ 1 Source image ──────────────────────────────────────────┐
│ ┌────────┐  ✔ This image will run                         │
│ │ thumb  │  portrait_017.png · 832×1216 · from Review     │
│ │        │  Runs as 624×832, no crop      [Show crop]      │
│ └────────┘  [Change…] [Latest output] [From History…]     │
│ ( One image | Several images )                            │
└──────────────────────────────────────────────────────────┘
```

- **One state, one view.** The card owns the source; the header entry, the summary line's "Source:" and the right
  pane's preview go away. Every way in writes the card: drag and drop, Change…, Latest output, Make Video from Review,
  History or Pipeline, Re-run with tweaks, a Storyboard open, and the saved state at start.
- **The badge says what Queue will send**, computed from the same precedence Queue uses: "This image will run", "These
  4 images will run, one clip each", "The last frame of this clip will run", "Start and end will run". **Show crop**
  shows the prepared (cover-cropped) copy the builder will freeze, the one today visible only in the readiness panel.
  A crop above 5% shows the existing warning in the card.
- **Several images** replaces the batch strip and the "Many images" mode. Its list shows thumbnails, a count and
  Add…/Folder…/Clear, plus the existing Exclude actions. It works with Prompt-only and Follow a driving video (the batch
  service already applies one driver to every image, `video_workflow_batch.py:682-693`). The single Queue queues the
  batch. The multi-image handoff keeps the mode and the driver.
- **Start & end image** shows both pictures with an arrow, **Swap**, and Change start… / Change end…; the end image has a
  preview at last.
- **Continue a clip** shows the clip's poster, its engine and length, the "Continue from" scrubber (default: the last
  frame), and the note "The result joins this clip's Storyboard". Choosing a new picture in this mode asks: "Start a
  prompt-only clip from this picture instead?" It no longer switches silently.
- **Preview plan** no longer enters batch mode; it previews the job Queue would submit, whatever the mode.
- Bugs fixed on the way: the stale clip-bundle summary, `_single_frozen_plan` never reset, and the end image carried
  across modes. The end image is cleared when leaving Start & end image, and restored if the operator comes back
  before queueing.

### 4.5 The Driving video card (Follow a driving video)

```
┌ 2 Driving video ─────────────────────────────────────────────────────────┐
│ ┌──────┐ walk_forward_02   [walk] [full body]                             │
│ │ ▶    │ From the Motion Library · 2.0 s · 30 fps · one person            │
│ └──────┘ [Pick from Library…] [Use a file…] [Open in Motion Library]      │
│                                                                           │
│ The clip is 3.4 s; the driver has 2.0 s of movement.                      │
│ When the driver runs out:                                                 │
│  (•) Make the clip as long as the driver (2.0 s)                          │
│  ( ) Hold the last pose                                                   │
│  ( ) Loop the driver                    ( ) Play it back and forth        │
│  ( ) Slow the driver to fit (about 59% speed)                             │
│  ( ) Hold still, then start the driver at [0.8] s                         │
│ [██ driver ██|██ again ██|█ again █]  0 s ─────────────────────── 3.4 s   │
│ ▸ Advanced: start the driver from [0.0] s of its own video; Motion timing │
└──────────────────────────────────────────────────────────────────────────┘
```

- **Pick from Library…** opens a compact picker over the library index: thumbnails, name, length, tags. It is
  pre-filtered by the Movement chip's `library_tags` (finally used) and has a search box. **Use a file…** browses.
  Both go through today's `Use as Driving Video` check (re-hash, engine check) and the automatic preparation.
- **Preview:** the driver plays in the card (`VideoPreviewWidget`, already used by Recent outputs).
- **Length handling.** The choices appear only when the driver is shorter than the requested length. The timeline
  under them draws exactly the frame plan the preparation will build. Its legend: driver, driver again, held pose,
  still.

| Choice (label) | What happens | Engines | State today | Work |
|---|---|---|---|---|
| **Make the clip as long as the driver** (default; D4) | The clip length is cut to the driver's length. | Animate-2 | **Exists** (Follow a driving video fits the length) | none |
| **Hold the last pose** | The person stays in the driver's final pose for the rest. | Animate-2 | **Exists** (engine and preparation both hold) | none; the option just stops the length fit |
| **Slow the driver to fit** | The driver is stretched over the clip (2 s into 3.4 s plays at 59% speed). | Animate-2 | **Partly**: frame-rate conversion exists (`motion_source_plan.py:35-37, 154-168`) | small: a speed factor in `_offsets`, a record field, a guard (no slower than 50%) |
| **Loop the driver** | Plays the movement again from its start. A walk or dance that repeats looks natural; anything else jumps at the join. | Animate-2 | **New** | medium: modulo offsets in the frame plan, and rendering through the per-frame PNG path that alignment already uses (FFmpeg `select` cannot replay a frame) |
| **Play it back and forth** | Forward, then reversed, so there is no jump. The direction of travel reverses. | Animate-2 | **New** | same as Loop (reflected offsets) |
| **Hold still, then start the driver at t** | The person holds the driver's first pose until *t*, then moves. | Animate-2 | **New** | same as Loop (leading repeated offsets) |
| **Prompt-only before or after** ("driver starts at t", the prompt moves the person outside the driver) | Two joined shots: a prompt-only shot and a driven shot. | TI2V-5B 480p or Animate-2 prompt mode (+ A14B with a frame-rate join) + an Animate-2 segment | **Not possible today**: the engine pins frame offset 0, has no per-frame driver mute, and sequences refuse drivers | **large**; planned as VUX-9a-f (section 7.1), decided D5 |

- **The 3.4 s limit is shown**, not hidden. In this mode the length chips stop at "max 3.4 s". Asking for longer shows:
  "A driven clip can be at most 3.4 s. For longer, use Continue a clip (prompt-only) after it, or Multi-shot." Once
  VUX-9 passes its GPU stage, longer driven clips become two or more driven shots (section 7.1).
- The Advanced fold keeps the start time within the driver's own video, today's Prepare Motion Source window (Start,
  End), and **Motion timing** ("Real speed (recommended)" / "Frame for frame"), today's "Convert to the workflow's frame
  rate".

**As built (VUX-7).** Where the card differs from the design above:

- **Use a file…** takes the path Browse always took (the driver is read, then prepared; admission hashes it). The
  re-hash and engine check of Use as Driving Video apply to **Pick from Library…**, which runs the library's own
  Use in Video. The path box stays under the buttons for a typed or pasted path.
- The picker's tag filter keeps a clip with **any** of the chip's `library_tags`, and can be unticked.
- The choices also stay visible while a mode other than the default is chosen (a lead-in applies even to a driver
  that covers the clip). Choosing a mode keeps the window set under Advanced. A new driver starts at the default,
  and the mode is not restored from the saved form at start (a re-run restores it).
- The Length list still ends in "3.4 s (longest)"; the card says the limit above the choices.
- The timeline names each block when it is wide enough, with the order in words under the bar.
- An engine that takes the driver exactly as prepared offers no choice and says so.
- An applied alignment prepares the chosen mode too (changing the mode makes it out of date until applied again).

### 4.6 Line up the movement (Follow a driving video)

```
┌ 3 Line up the movement ────────────────────────────────┐
│ Drag the yellow box to put the driver's person over     │
│ yours. Drag its corner to resize.                       │
│ ┌──────────────────────────┐                            │
│ │ your picture             │  ← the driver's first      │
│ │   ┌ ─ ─ ─ ┐  ┌───────┐   │    frame, see-through,     │
│ │   ┆ yours ┆  │driver │   │    yellow outline          │
│ │   ┆       ┆  │  → ↘  │   │                            │
│ │   └ ─ ─ ─ ┘  └───────◢   │    ◢ = resize handle       │
│ └──────────────────────────┘                            │
│ See-through [────●────]   ▶ Play the 9 check frames     │
│ [Centre] [Mirror] [Crop driver…] [Reset]                │
│ ⚠ The left hand leaves the picture at 1.2 s.            │
│ ▸ Exact numbers                                         │
│    Move right [ 0 ] % of the picture's width            │
│    Move down  [ 0 ] % of the picture's height           │
│    Size       [100] % of the driver's fitted size       │
│    ☐ Mirror (flip left to right; reverses the direction │
│      of travel)                                         │
│ ▸ More alignment tools… (today's window)                │
└────────────────────────────────────────────────────────┘
```

- **Same transform, new controls.** Every gesture maps onto the existing constant transform
  (`motion_alignment.py`: mirror, scale about the frame centre, shift), so preparation, the record and the NJR are
  unchanged:
  - **Drag** changes the shift.
  - **The corner handle** changes the scale. The pure mapping keeps the dragged corner's opposite corner fixed by
    adjusting the shift, so the box grows the way the hand expects, even though the engine scales about the centre.
  - **Centre** zeroes the shift.
  - **Mirror** flips.
  - **Crop driver…** draws a box on the driver's own frame, and it is fitted to cover the picture. A crop is a zoom
    (scale > 1) plus a shift, so it is the same transform. Only same-shape crops are offered, because the transform is
    uniform.
  - **Reset** returns to the cover placement.
- **Live overlay.** The canvas shows the source picture with the driver's first prepared frame blended on top, rendered
  by the same `transform_frame` the clip uses (the dialog's truthful preview, moved inline). **Play** steps through the
  same 9 check frames. While dragging, the overlay moves at once (a cheap affine preview of the cached frame); the
  exact render follows when the drag ends.
- **The person's outline.** The dashed outline of the person in your picture comes from the optional subject box. In the
  first version the operator draws it with one drag (today's "Subject bounds", as a gesture instead of numbers). An
  automatic outline and **Fit to my subject** come from DWPose keypoints in VUX-10 (section 7.2; decided D6, "Auto-fit
  too").
- **Warnings in plain words**, from the existing compatibility check: "The left hand leaves the picture at 1.2 s",
  "The driver's person is much smaller than yours". Advisory only.
- **Plain numbers** are percentages; the conversion to pixels happens in the pure mapping. The point pairs, the subject
  questionnaire and "Prepare again" stay in **More alignment tools…** (today's window). Nothing is removed for people
  who use it.
- Preparation runs automatically on a worker after the last change (debounced), with the existing Preparing / Ready /
  Out of date statuses. A failed or stale alignment still stops Queue with its reason, as today.

### 4.7 What happens (the prompt card)

- **Prompt** at the top; its title follows the mode: "What happens", "Scene and look" (driver), "What happens between
  the pictures" (start & end), "What happens next" (continue, prefilled from the clip).
- **Movement chips** (Subtle, Gesture, Walk, Dance) replace the Preset box and "Motion profile". Editing a value a chip
  set marks it "Gesture (changed)" with **Reset**. That is today's `PinTracker` behaviour, with one reset instead of two.
- **Motion words** (editable, with Suggest and Undo) is the one motion text. In Prompt-only and Continue it is added
  visibly to the prompt, as today (V1 D3). In driver mode it fills Animate's Motion Prompt (V1 §5.4 already specifies
  this), so "Motion Prompt" leaves Advanced.
- **Avoid** (the negative prompt) sits under Advanced and shows only when the engine reads it.

### 4.8 Length and size, Finish, Advanced

- **Length** is one row of chips in seconds, with the frame count in small text: "5.1 s · 81 frames at 16 fps". It
  reuses `frames_for_duration` (V1). "Length" in frames leaves the form.
- **Shape**: "Match my image (3:4)", Square, 2:3, 4:3, 3:2, with "624 × 832 · no crop" (VID-FRAME sizes). It shows only
  where the engine offers sizes.
- **Smooth playback** (was "Smooth with RIFE"), with the hint "doubles the frame rate". It is disabled with "Needs RIFE
  in tools/rife" when RIFE is missing.
- **Finish** fold: "Loop: Off / Back and forth / Crossfade", "Trim start / end (s)", "Upscale ×2 (experimental, about
  10 min more)". These are VID-FINISH's controls, renamed.
- **Advanced** fold: Engine (with "Show experimental", whose tooltip now lists LTX-2.5), Seed ("New each time" / "Keep
  391"), Avoid, and the engine's own controls in plain words with a hint each:
  - Animate-2 "Pose Strength" becomes **Follow strength**: "How closely the pose is copied."
  - "Reference Image Strength" becomes **Likeness strength**: "How closely the person stays like your picture."
  - "Pose Start %" / "Pose End %" become **When following starts / ends**, as 0-100% of the generation steps, with
    the hint "Not time in the clip".
- **The summary line's "Change" and "Why these settings?"** merge into one **Why?** link on the Run summary. It lists
  each automatic choice and its reason (today's suggestion reasons).

### 4.9 The Run summary and one Queue

One line built from the state the submission reads:

- Prompt-only: `A14B CK · 5 s · 3:4 · Gesture · new seed`
- Driver: `Animate-2 ⚠ · 3.4 s · 3:4 · driver 'walk_forward_02' looped ×2 · mirrored · seed 391`
- Start & end: `A14B start/end ⚠ · 3.4 s · start.png → end.png · new seed`
- Continue: `A14B CK · +5.1 s from frame 81 · joins Storyboard 'beach' · new seed`
- Multi-shot: `A14B CK · 3 shots · 10 s · smoothed · new seed`
- Several images: `A14B CK · 5 s · 4 clips · Gesture · new seed`

The second line is the queue position ("Runs after the work already queued"), an experimental warning ("Experimental
engine: Queue records your opt-in for this job"), or a block with its fix. The single **Queue** routes by mode to the
existing calls, and only those:

| Mode | Queue calls (unchanged) |
|---|---|
| Prompt-only, Driver, Start & end | `submit_video_workflow_job` (today's `_on_submit` body) |
| Several images | the batch session's submission (today's "Queue Batch") |
| Continue a clip | `continue_host.queue` → `continue_clip` facade |
| Multi-shot | the sequence panel's submission (today's "Queue Sequence") |
| Try variants on | the experiment submission (today's "Queue Experiment") |

This removes the Multi-shot trap where the primary button queued one clip.

### 4.10 Try variants (instead of "Compare one control")

The same feature as the phone's **Try variants** (PHONE-CONTROL W5, P4). "Vary: Nothing / Seed / Engine / Length /
Movement", then 2 to 4 values, queued together and opened side by side when done. It uses today's experiment
submission ("baseline + up to 3 values, one admission"), relabelled, and moves from Evaluate to Create (D1). The eval
kit (suites, reports, Review Motion) stays in Evaluate.

### 4.11 Recent outputs

This becomes a strip under the cards (or the right column's last card): thumbnails, with **Play** and a **More ▾**
menu (Open, Reveal, Continue this clip, Re-run with tweaks, Add to Motion Library, Send to Movie Clips, Rate). That
replaces nine buttons in one row. "Harvest Motion…" moves to the Motion Library tab ("Cut a clip from a video…"),
which can open a recent output.

### 4.12 The Motion Library tab

A new tab in the Motion group beside Video Workflow, SVD Img2Vid and Movie Clips. It is built from today's
`WorkflowMotionLibraryPanel`, harvest, conversion and batch dialogs. No new store or index.

```
┌─ Motion Library ─────────────────────────────────────────────────────────────────────────────┐
│ [Import video…] [Cut a clip from a video…] [Import a folder…] [From History…]  [Search……]     │
│ Filter: (All) (walk) (gesture) (dance) (full body) (one person)   ▸ More filters              │
├───────────────────────────────────────────────┬──────────────────────────────────────────────┤
│ ┌──────┐ ┌──────┐ ┌──────┐ ┌──────┐            │ walk_forward_02                              │
│ │▶2.0 s│ │▶4.1 s│ │▶6.0 s│ │▶1.8 s│            │ ┌──────────┐ 2.0 s · 30 fps · 1080×1920       │
│ │walk  │ │wave  │ │dance │ │head  │            │ │  ▶ plays │ one person, full body, faces right │
│ └──────┘ └──────┘ └──────┘ └──────┘            │ └──────────┘ Name [……] Tags [walk, full body]  │
│                                                │ ✔ Ready for Follow a driving video           │
│                                                │ [Use in Video] [Cut a shorter clip…]         │
│                                                │ [Make a copy for another engine…] [Remove]   │
│                                                │ ▸ Details and checks                          │
│                                                │ ▸ Create from an animation file (Blender)…   │
└───────────────────────────────────────────────┴──────────────────────────────────────────────┘
```

- **Get clips in:** "Import video…", "Import a folder…", "From History…" (a finished clip), "Cut a clip from a video…"
  (today's Harvest), and, under a fold, "Create from an animation file (Blender)…" (today's Convert and Batch Convert).
  "Copy into library", "Import as" and "Tags" move into the import dialog.
- **Find:** a thumbnail grid that plays on hover or click, a search box, one row of tag chips, and **More filters** for
  today's 17 filter controls.
- **Describe:** Name, Tags and Notes in the detail pane. The other 22 fields of "Edit details" go under **Details and
  checks**, together with readiness per engine, prepared copies, the fingerprint and "Preview Conditioning…"
  (experimental).
- **Use in Video** switches to the Video tab in Follow a driving video and fills the Driving video card. It goes
  through today's `Use as Driving Video` handoff (re-hash and engine check, then auto-prepare). The Video tab's **Pick
  from Library…** reads the same index, so both doors open the same clips.
- **Delete** ("Remove from library") removes the index entry only, as today. Originals are never touched.
- `MOTION_LIBRARY.md` §1.6 is corrected (preparation is automatic since V1-3).

### 4.13 Wireframes per Make option

**Prompt-only motion**

```
Make (•Prompt-only motion) ( Follow a driving video ) ( Start & end image ) ( Continue a clip ) ( Multi-shot )
One image, moved by the prompt and a movement preset.
┌ 1 Source image ─────────────────────┐ ┌ 2 What happens ─────────────────────────────────┐
│ [thumb] ✔ This image will run        │ │ [a woman in a red coat on a city street…      ]  │
│ portrait_017.png · runs 624×832      │ │ Movement (Subtle)(•Gesture)(Walk)(Dance)         │
│ [Change…][Latest output][History…]   │ │ Motion words [expressive hand gestures…][Suggest]│
│ (•One image)( Several images )       │ └──────────────────────────────────────────────────┘
└──────────────────────────────────────┘ ┌ 3 Length and size ──────────────────────────────┐
                                         │ Length (2 s)(3 s)(•5 s)(max 7.6 s) 5.1 s·81 f·16 fps│
                                         │ Shape [Match my image (3:4)] 624×832 · no crop    │
                                         │ ☑ Smooth playback   ▸ Finish   ▸ Advanced        │
                                         └──────────────────────────────────────────────────┘
                                         ┌ Try variants  Vary [Nothing ▾] ─────────────────┐
A14B CK · 5 s · 3:4 · Gesture · new seed                              [Preview plan] [Queue]
```

**Follow a driving video**

```
Make ( Prompt-only motion ) (•Follow a driving video ) ( Start & end image ) ( Continue a clip ) ( Multi-shot )
Copy the movement of a short video onto the person in your image.
┌ 1 Source image ─────────────────────┐ ┌ 4 Scene and look ───────────────────────────────┐
│ [thumb] ✔ This image will run        │ │ [a woman in a red coat on a city street…      ]  │
└──────────────────────────────────────┘ │ Movement (Subtle)(Gesture)(•Walk)(Dance)         │
┌ 2 Driving video ────────────────────┐ │   sets Follow and Likeness strength               │
│ [▶] walk_forward_02 · 2.0 s          │ └──────────────────────────────────────────────────┘
│ [Pick from Library…][Use a file…]    │ ┌ 5 Length and size ──────────────────────────────┐
│ When the driver runs out: (•) as long│ │ Length (2 s)(3 s)(•max 3.4 s)                     │
│ as the driver ( ) hold ( ) loop …    │ │ Shape · Smooth playback · ▸ Finish · ▸ Advanced  │
│ [driver|again|again] 0 ─────── 3.4 s │ └──────────────────────────────────────────────────┘
└──────────────────────────────────────┘
┌ 3 Line up the movement ─────────────┐
│ [canvas: your picture + driver box]  │
│ [Centre][Mirror][Crop driver…][Reset]│
│ ▸ Exact numbers ▸ More tools…        │
└──────────────────────────────────────┘
Animate-2 ⚠ · 3.4 s · 3:4 · driver 'walk_forward_02' looped ×2 · new seed      [Preview plan] [Queue]
Experimental engine: Queue records your opt-in for this job.
```

**Start & end image**

```
Make ( Prompt-only motion ) ( Follow a driving video ) (•Start & end image ) ( Continue a clip ) ( Multi-shot )
The clip that goes from one picture to another.
┌ 1 Start and end images ─────────────┐ ┌ 2 What happens between the pictures ─────────────┐
│ [start] ──→ [end]        [Swap]      │ │ [she turns from the window to face the camera ]   │
│ ✔ runs     ✔ runs                    │ └──────────────────────────────────────────────────┘
│ [Change start…] [Change end…]        │ ┌ 3 Length and size ──────────────────────────────┐
│ ⚠ The end picture is cropped 7%.     │ │ Length (2 s)(•3 s)(5 s) · Shape · ▸ Advanced     │
└──────────────────────────────────────┘ └──────────────────────────────────────────────────┘
A14B start/end ⚠ · 3 s · start.png → end.png · new seed                        [Preview plan] [Queue]
```

**Continue a clip**

```
Make ( Prompt-only motion ) ( Follow a driving video ) ( Start & end image ) (•Continue a clip ) ( Multi-shot )
Take a finished clip further from its last frame. It joins the clip's Storyboard.
┌ 1 Clip to continue ─────────────────┐ ┌ 2 What happens next ────────────────────────────┐
│ [poster] clip_0412 · A14B CK · 5.1 s │ │ [prefilled from the clip's prompt              ]  │
│ Continue from [──────────────●] 81   │ │ Movement (•Gesture) · Motion words [ … ]          │
│ ✔ The last frame of this clip runs   │ └──────────────────────────────────────────────────┘
│ [Pick another clip…] [End on a       │ ┌ 3 Length ───────────────────────────────────────┐
│  picture…]                           │ │ Add (2 s)(•same as the clip, 5.1 s) · ▸ Advanced  │
└──────────────────────────────────────┘ └──────────────────────────────────────────────────┘
A14B CK · +5.1 s from frame 81 · joins Storyboard 'beach' · new seed                          [Queue]
```

**Multi-shot**

```
Make ( Prompt-only motion ) ( Follow a driving video ) ( Start & end image ) ( Continue a clip ) (•Multi-shot )
Several shots chained into one longer clip, each with its own words and length.
┌ 1 First shot's image ───────────────┐ ┌ 3 Style ────────────────────────────────────────┐
│ [thumb] ✔ Shot 1 starts here         │ │ Shared words [cinematic, soft light           ]  │
└──────────────────────────────────────┘ └──────────────────────────────────────────────────┘
┌ 2 Shots ────────────────────────────┐ ┌ 4 Length and size ──────────────────────────────┐
│ 1 [017] she turns and smiles   3 s   │ │ Total 10 s · 3 shots · Shape · ☑ Smooth the movie │
│ 2 [ ↳ ] she waves, then laughs 3 s   │ │ ▸ Finish · ▸ Advanced                             │
│ 3 [ ↳ ] she walks out left     4 s   │ └──────────────────────────────────────────────────┘
│ [Add shot] [Open as Storyboard…]     │
└──────────────────────────────────────┘
A14B CK · 3 shots · 10 s · smoothed · new seed                                 [Preview plan] [Queue]
```

Each shot row keeps its own image ("↳" = the previous shot's last frame, or a picked keyframe), words, length and
seed. Move, duplicate and remove go into a row menu. The storyboard file controls (Open, Import JSON, New) go behind
**Open as Storyboard…**, which opens the Storyboard tab.

A clickable static mock-up of all five options and the Motion Library tab is in the owner notes folder
(`video-ux-mockup.html`; it is not committed).

### 4.14 Words: old → new

| Today | Proposed | Why |
|---|---|---|
| "Queue Video Workflow", "Queue Batch", "Queue N Videos", "Queue Sequence", "Queue Experiment" | **Queue** (the summary says what) | one button |
| "Preview Frozen Plan" | **Preview plan** | jargon |
| "Source Image" + "Browse..." | **Change…** in the Source card | one owner |
| "Use Latest Output" | **Latest output** | shorter |
| "Use as Driving Video" | **Use in Video** (Library tab), **Pick from Library…** (Video tab) | names the destination |
| "Duration" / "Length" | **Length** in seconds | one control |
| "Preset" / "Motion profile" | **Movement** chips | one control |
| "Motion" / "Motion Prompt" | **Motion words** | one text |
| "Reset to suggested" / "Reset to preset" | **Reset** | one reset |
| "Change" + "Why these settings?" | **Why?** on the summary | one place |
| "Smooth with RIFE" | **Smooth playback** | plain |
| "Upscale 2x with SeedVR2 (experimental, unrated)" | **Upscale ×2** (experimental, about 10 min more) | plain, honest cost |
| "Negative" | **Avoid** | plain |
| "Pose Strength" / "Reference Image Strength" | **Follow strength** / **Likeness strength** | says the effect |
| "Pose Start %" / "Pose End %" (0-1) | **When following starts / ends** (0-100% of the steps) | right unit, says it is not clip time |
| "Scale (uniform)", "Shift right (+) / left (-)" (px) | **Size** (%), **Move right** / **Move down** (% of the picture) | plain, unit-free |
| "Adjust window and alignment" | **Line up the movement** (card) and **Advanced** in the Driving video card | one job per card |
| "Compare one control (baseline + up to 3 values, one admission)" | **Try variants** | matches the phone |
| "Harvest Motion..." | **Cut a clip from a video…** | says what it does |
| "Convert Motion...", "Batch Convert Motion..." | **Create from an animation file (Blender)…** | says what it does |
| "Fix ComfyUI Setup" | **Fix** on the "ComfyUI not set up" chip | context gives the meaning |
| "Many images" (mode) | **Several images** (Source card switch) | it is about the source |
| "Multi-shot sequence" | **Multi-shot** | shorter; the description says the rest |

### 4.15 Sharing the task model with the phone (PHONE-CONTROL)

PHONE-CONTROL P4 (clip lab) publishes an `engines` catalog section with
`supports: [prompt, end_image, driver, continue, variants]` and descriptor sets for `make_video`, `continue_clip` and
`rerun_clip`. It is not built yet (`src/app/phone_control/` does not exist). To keep desktop and phone in step, one
Tk-free module describes the modes and both read it.

- **`src/video/make_modes.py`** (new, VUX-1): for each mode, `{task_id, label, description, phone_support_token,
  cards, descriptor_keys}`, plus `cards_for(task_id, record)` (which cards and controls show, from the engine's
  `form_visibility`) and `length_options(record)` (from `frames_for_duration`).
- **Mode to phone token:** `animate` → `prompt`, `follow_clip` → `driver`, `between_images` → `end_image`,
  `continue_clip` → `continue`, `sequence` → none on the phone yet, `batch` → none (the Source card switch), Try
  variants → `variants`.
- **Descriptor keys** (one vocabulary, already V1's tweak vocabulary): `prompt`, `motion` (Motion words), `preset`
  (Movement chip id + version), `duration_seconds`, `seed`, `workflow_id`, `aspect`, `smooth`, `finish.loop`,
  `finish.trim_start_s`, `finish.trim_end_s`, `finish.upscale`, and for driver mode `driver.asset_id`,
  `driver.length_mode` (`fit_driver`, `hold`, `loop`, `ping_pong`, `slow`, `lead_in`), `driver.start_s` (a position in
  the driver's own video), `driver.lead_in_s` (`lead_in`: the clip time the driver starts at),
  `align.move_x_pct`, `align.move_y_pct`, `align.size_pct`, `align.mirror`. Labels on the phone are the desktop labels
  above.
- The phone shows the same Make names in its clip sheet (S6). Alignment stays desktop-only (it needs a canvas), but a
  recipe that carries `align.*` values replays on either.
- PHONE-CONTROL P4's acceptance already requires "NJR parity with the desktop Video Workflow for the same values".
  Both sides building from `make_modes` makes that parity testable in one place.

## 5. What is kept as it is

- Task eligibility and engine choice (`workflow_tasks.choose_workflow`), suggestions and pins (`suggest_settings`,
  `reconcile`, `PinTracker`), the experimental opt-in on Queue, and the LTX-2.5 licence tick.
- The driver auto-preparation (V1-3), the alignment transform, record and preparation (MOTION-420), the Continue facade
  (V1-6), sequence and storyboard submission, batch submission, the experiment submission, VID-FINISH, and VID-FRAME
  sizes.
- The Evaluate view's eval kit and Rate & review. The Storyboard tab. The SVD tab.
- The alignment window, reachable as **More alignment tools…**.

## 6. Pipeline work for driver length (honest estimate)

All of this is Tk-free and CPU-only, in `src/video/motion_source_plan.py` and the preparation that renders it.
Admission already accepts any frame-index list of the right length (`motion_source_preparation.py:929-936`), and the
record grows by one optional field.

| Option | Change | Effort | GPU check |
|---|---|---|---|
| Fit to driver, hold last pose | none (exists) | — | — |
| Slow to fit | a `speed` factor in `MotionSourceSettings` / `_offsets` (the existing frame-rate formula with a factor), a `length_mode` field in the preparation record, a 50% floor with a warning, and the `frames_for_duration` window taking it into account | **small**: part of one session | one 2-clip spot check (half speed looks acceptable or not) |
| Loop, ping-pong, hold-still lead-in | new offset generators (modulo, reflected, leading repeats). The FFmpeg `select` chain stamps each unique frame once in increasing order, so it cannot replay a frame. These modes render through the per-frame PNG writer that the aligned path already uses (`motion_alignment_preparation.py`), then encode. Content-addressed output and verification as today. | **medium**: one session, about 1 PR | a 3-4 clip run (loop on a walk, ping-pong, lead-in) to see whether the join or the still start looks wrong |
| Prompt-only before or after | a **two-segment job** across engines: a prompt-only segment (A14B or TI2V-5B, 16 or 24 fps) and an Animate-2 driven segment (24 fps), joined with exact-frame carry. It needs: sequence admission accepting a driver on a segment; a frame-rate join between segment engines (RIFE or resample); the driven segment's source being the previous segment's last frame (or the reverse, with the driven segment first); continuity checks; resume rules. | **large**: 2-3 sessions and a GPU campaign. Identity drift at the join is the main risk. | yes: a small campaign before it is offered |
| Driven clips longer than 3.4 s | the same multi-segment machinery (driven segment, then driven segment) | **large** (shares the work above) | yes |

**Decided (D5, 2026-11-28): "Plan VUX-9 now too".** VUX-6 builds the first two rows ("Hold still, then start the driver
at t" is the cheap answer to "set a specific time for the driving video to kick in"). Prompt-only before or after, and
driven clips longer than 3.4 s, are planned now as VUX-9a-f (section 7.1). Their CPU parts can start at once. The
card's **Prompt-only before or after** stays disabled ("Coming later: needs two-shot driven clips") until the GPU
campaign (VUX-9e) passes.

## 7. Work packages

All are Standard class unless marked. Model for each: Claude Code Opus 5.5 High (VUX-2, VUX-5, VUX-9b, VUX-9d) or
Sonnet 5.5 High (the rest); Codex GPT-6.1 Sol High. Every GUI package follows the Tk test rules (no `askyesno` in
tests; idle settles per `tk-mapped-state` guidance), and none starts the app for its tests.

**The three traps are being fixed separately.** The owner said "Yes, fix now" (2026-11-28) for these three:

- Multi-shot's primary Queue queues one clip;
- Continue ignores a typed source;
- the multi-image hand-off drops the driver.

The orchestrator is fixing them in a separate small bug-fix PR, outside these packages. VUX-2 and VUX-3 keep that
PR's regression tests passing and do not re-fix them.

The common gate for every package:

- the focused tests named below
- `tests/gui_v2/test_video_workflow_tab_frame_v2.py`
- `tests/gui_v2/test_pr_vid_ux_313_make_video.py`
- `tests/gui_v2/test_video_workspace_handoff.py`
- `tests/system`, `tests/tools` (the code map and census)
- the PR gate in an isolated worktree
- `python tools/generate_code_map.py --check` when `src/` modules change
- for VUX-9 packages, also `tests/video` sequence tests (`-k sequence or storyboard`) and the controller sequence tests

| # | Package | Outcome | Files | Depends on | Package-specific tests | Parallel? |
|---|---|---|---|---|---|---|
| **VUX-1** | **Make modes contract** (Tk-free) | `src/video/make_modes.py`: modes, labels, phone tokens, `cards_for(task_id, record)`, `length_options(record)`, the descriptor key list. It reads `workflow_tasks` and `frames_for_duration`; no GUI change. | `src/video/make_modes.py`, `tests/video/test_make_modes.py` | — | the table in 4.3 as a test over the real catalog records; every catalog engine maps to a mode; phone tokens stable | **yes**: with VUX-6, VUX-9a, and PHONE-CONTROL P0a/P4 (P4 imports it) |
| **VUX-2** | **Make bar, cards and one Queue** (Opus) | The task row becomes the segmented Make bar (five options, D2). A card container shows or hides cards from `cards_for`. The 4 Queue buttons become one Queue on a sticky Run summary that routes by mode to today's calls (4.9). The unused controls are removed from the form (Keyframes and conditioning, Motion profile, Use native SVD instead, Output Route, raw Effective settings; D7). Negative is gated. One seconds Length. Runtime readiness becomes a chip. **It extracts the cards out of `video_workflow_tab_frame_v2.py`** into `video_workflow_cards_v2.py`, so later packages edit their own card modules. | `video_workflow_tab_frame_v2.py`, `video_workflow_sections_v2.py`, `video_workflow_task_panel_v2.py`, `video_workflow_layout_v2.py`, new `video_workflow_cards_v2.py`, `video_workflow_run_summary_v2.py` | VUX-1; the traps bug-fix PR merged first | per mode: the visible cards equal `cards_for`; one Queue calls the same handler as before for each mode (recording controller); the bug-fix PR's Multi-shot test still passes; saved state with each old task id (including `batch`) restores | no (owns the tab frame) |
| **VUX-3** | **Source card** | One Source card. Every way in writes it (#1-16 in 2.1). "This image will run" badge from the Queue precedence; Show crop; the **Several images** switch (D2; replaces Many images and the batch strip); start → end pair with Swap and an end preview; continue frame; Preview plan no longer enters batch mode. Fixes the stale bundle summary, the frozen-plan flag and the end image carried over between modes. The three traps are not re-fixed here. | `video_workflow_cards_v2.py` (Source card), `video_workflow_media_pane_v2.py` (removed or reduced), `video_workflow_batch_panel_v2.py`, `video_workflow_continue_v2.py`, `src/gui/controllers/video_workspace_handoff.py` | VUX-2 | each of the 16 entry points lands in the card and the badge matches what `_on_submit` / batch / continue would send; a regression test for each bug fixed here; the bug-fix PR's tests still pass; `test_video_workflow_batch_ui.py` | after VUX-2; **parallel with VUX-4 and VUX-5** (different modules) |
| **VUX-4** | **Motion Library tab** (D3) | A new Motion-group tab hosting the library panel, regrouped as in 4.12 (grid, chips, More filters, a slim detail pane, Use in Video). Harvest, Convert and Batch open from it. The inline library and its toggle leave the Video tab. "Use in Video" switches tabs and fills the Driving video field through today's handoff. `MOTION_LIBRARY.md` §1.6 corrected. | new `src/gui/views/motion_library_tab_v2.py`, `video_workflow_motion_library_panel_v2.py`, `main_window_v2.py` (tab registration), `video_workflow_tab_frame_v2.py` (delete the inline rows only), `video_workflow_harvest_host.py` | VUX-2 | `test_pr_vid_motion_lib_353_panel.py`, `test_pr_vid_motion_400_handoffs.py`, `test_pr_vid_motion_400_workspace.py`; a new tab test (Use in Video binds the asset; tab id persisted, no renumbering) | after VUX-2; parallel with VUX-3 and VUX-5 (it touches the tab frame only to delete lines; rebase on whichever lands first) |
| **VUX-5** | **Line up the movement** (Opus) | The inline alignment card (4.6). A canvas with the source and the driver's first frame; drag, corner resize, Centre, Mirror, Crop driver, Reset; see-through slider; Play the check frames; plain-percent numbers; debounced auto-prepare; warnings in words. The pure gesture mapping lives in `src/video/alignment_gestures.py` (box ↔ scale/shift, crop ↔ scale/shift, % ↔ px). The dialog stays as "More alignment tools…". It leaves a hook for VUX-10 (an outline source and a "Fit to my subject" slot). | new `src/video/alignment_gestures.py`, new `src/gui/views/video_workflow_align_card_v2.py`, `video_workflow_alignment_host.py`, `src/gui/views/motion_alignment_dialog.py` (opened from the card) | VUX-2 | gesture mapping: round-trips, bounds refused not clamped, a mirrored box, crop = scale+shift; the card writes the same alignment record the dialog would for the same transform (`test_pr_vid_motion_420_alignment.py`, `..._alignment_ui.py`) | after VUX-2; **parallel with VUX-3 and VUX-4** |
| **VUX-6** | **Driver length modes** (Tk-free pipeline) | `length_mode` in the driver plan and preparation: `fit_driver` (today, and the default, D4), `hold`, `slow` (≥ 50%), `loop`, `ping_pong`, `lead_in` (start at t). Non-monotonic modes render through the per-frame writer. One optional record field, additive. Admission unchanged. Then the D8 GPU spot check, when ready. | `src/video/motion_source_plan.py`, `src/video/motion_source_preparation.py`, `src/video/motion_alignment_preparation.py` (shared writer), `src/video/driver_intent.py`, `src/video/motion_intent.py`, tests | — | frame-index plans per mode (golden lists); a prepared clip's decoded frame hashes equal the plan; the old records verify unchanged; the aligned path combined with each mode; `test_v1_driver_intent.py`, `test_v1_motion_intent.py`, `test_video_workflow_motion_prep_ui.py` | **yes**: from the start (no GUI files; not the sequence files VUX-9b edits) |
| **VUX-7** | **Driving video card** | The card in 4.5: library picker over the index, pre-filtered by the Movement chip's `library_tags`; Use a file; an inline preview; "When the driver runs out" choices with the timeline drawn from the VUX-6 plan; the 3.4 s limit message; the Advanced window and Motion timing. The old Prepare Motion Source panel folds into it. **VUX-7 done:** `video_workflow_driver_card_v2.py`, `video_workflow_driver_library_picker_v2.py`, `video_driver_card_contract.py`; the two-shot option (VUX-9f) goes in `DriverCard.two_shot_slot`. Differences are listed under 4.5. Not yet seen in the running app. | new `src/gui/views/video_workflow_driver_card_v2.py`, `video_workflow_driver_host_v2.py`, `video_workflow_motion_prep_panel_v2.py` | VUX-2, VUX-4 (picker reads the same index), VUX-6 | each choice produces the VUX-6 plan the timeline shows; Pick from Library binds the asset exactly like Use in Video; tags filter | after VUX-4 and VUX-6 |
| **VUX-8** | **Words, summary and outputs** | The copy table in 4.14 across the tab; the Movement chips with one Reset; Motion words fills Animate's Motion Prompt; plain names and hints for the engine controls; **Why?**; the Finish fold; the **Try variants** card (D1; "Compare one control" leaves Evaluate's Create side, the eval kit stays); Recent outputs with Play + More ▾; the Show experimental tooltip fixed; the overlapping cell fixed. **Built** (2026-11-30), with these differences from sections 4: (1) **Try variants** varies only a control the engine declares (today's experiment submission, moved from Evaluate to Create); Seed, Engine, Length and Movement (4.10) need new submission work and are not offered, so engines without controls say there is nothing to vary. (2) Following a driver shows **Motion words** for an engine with a prompt control, beside the Movement chips (4.7, against the "chips only" cell in 4.3). (3) Recent outputs keeps its list and preview (no thumbnail strip), keeps Continue in Storyboard under More, and has no **Rate** entry; "Harvest Motion…" is gone from it. (4) Not done: Smooth playback is not disabled when RIFE is missing, and there are no Length chips or Shape control. The technical text of the motion guidance panel and the catalog's control labels are unchanged. | `video_workflow_motion_intent_v2.py`, `video_workflow_sections_v2.py` (what is left), `video_workflow_finish_panel_v2.py`, `video_workflow_experiment_panel_v2.py`, `video_workflow_recent_outputs_panel_v2.py`, `src/gui/help_text/stage_setting_help_v2.py`, `video_workflow_run_summary_v2.py` | VUX-2; best after VUX-3 | `test_v1_prompt_motion_panel.py`, `test_video_workflow_experiment_ui.py`; the summary string for each mode (4.9) as a test | after VUX-2; parallel with VUX-5, VUX-6, VUX-9a-d; not with VUX-3 (both touch the cards module) |
| **VUX-9a-f** | **Two-shot driven clips** (section 7.1) | Prompt-only before or after a driven shot, and driven clips longer than 3.4 s. One sequence job, joined with the existing exact-frame carry. | see 7.1 | see 7.1 | see 7.1 | 9a from now; see 7.3 |
| **VUX-10** | **Auto-fit: "Fit to my subject"** (section 7.2; D6) | Detects the person in your picture and in the driver's first used frame, fits size and position with the existing least-squares fit, draws your person's outline, and suggests (never applies) mirroring. **Built** (2026-11-29; as built and measured at the end of 7.2). | see 7.2 | VUX-5 | see 7.2 | after VUX-5; parallel with VUX-6, VUX-7, VUX-8, VUX-9 |

### 7.1 VUX-9: two-shot driven clips, the plan

**What the owner gets.** In Follow a driving video:

- **Prompt-only before or after the driver.** For example: "she stands at the window, then dances" (a prompt shot, then
  a driven shot), or "she dances, then turns and walks away" (a driven shot, then a prompt shot). It is one queued
  job and one clip.
- **Driven clips longer than 3.4 s.** The driver is split into windows of up to 81 frames, one driven shot per window,
  joined end to end.

**How two shots join (existing machinery).** A two-shot clip is a **multi-segment sequence**, one NJR and one runner
call (`freeze_sequence_plan` → `SequencePlan` in `stage_config["sequence_metadata"]` → `run_sequence_stage`). It is not
a Storyboard take: takes inherit their parent's engine, and driving-video clips are refused as takes ("{name} follows a
driving video, which a storyboard take cannot supply", `storyboard_root.py:327-328`).

- Segment *N* starts from segment *N-1*'s exact last frame (`_input_for`, `video_sequence_executor.py:445-489`).
  - A frames-out prompt engine (TI2V-5B 1.3.0, A14B) hands over a native PNG.
  - Animate-2 ends in `SaveVideo`, so its frame is the **decoded** basis. That is lossy, and it is refused unless the
    frame count matches (`sequence_frames.py:219-358`).
- The carried anchor's first generated frame is dropped (`overlap_frames` 1).
- Assembly:
  1. joins the segments with hard cuts at one fps and one size (`sequence_assembly.py`);
  2. applies optional colour matching;
  3. optionally runs RIFE over the whole cut.
- There is one warm-runtime release at the end. Segments hold the runtime without the warm-hold slot, so a segment
  whose launch the held ComfyUI cannot serve (another attention profile, such as CK Animate-2 1.3.0 next to TI2V-5B, or
  a missing required flag) releases it and relaunches with its own flags
  (`ComfyWorkflowVideoBackend._release_sequence_runtime_for_launch`, recorded as `runtime_profile_switch`). The
  2026-11-29 Stage A run failed at the second segment before this fix. Same-launch segments stay warm. Resume and the
  ledger work as today.

**The seam depends on the order.**

| Order | Second shot's start | Seam |
|---|---|---|
| **Driven, then prompt** | The prompt shot is image-to-video, so its first frame **is** the carried frame. | Pinned. Recommended first. |
| **Prompt, then driven** | Animate-2's only image input is `source_image`, fed to both `reference_image` and CLIP-vision (`workflow_catalog_wan_animate2.py:243-244, 278-282`). The carried frame sets the appearance, but nothing forces the first generated frame to match it. The overlap-1 assumption is unproven for Animate-2. | **Not pinned**: a visible jump is possible. The fixes are VUX-9d (`continue_motion`) and the optional seam blend (VUX-9c). |
| **Driven, then driven** (long clips) | Same as prompt-then-driven, and each segment's reference becomes the previous last frame, so identity can drift. | VUX-9d is the real fix. |

**Engines and why.** Sequences require one fps and one size today, and every segment must share segment 0's
`source_preparation` (`sequence_admission.py:172-180`).

| Prompt-shot engine | fps / size | Joins Animate-2 (24 fps, 480x832 / 832x480) | Cost |
|---|---|---|---|
| **TI2V-5B 480p 1.3.0** (approved, frames-out) | 24 fps; its `source_preparation` equals Animate-2's | **Directly**: same rate, same size | lowest; the v1 pairing |
| **Animate-2 prompt mode** (`wan_animate2_prompt_i2v_v1`, experimental, retired from the picker; "motion is subtle") | 24 fps, same size, **same runtime** (no relaunch) | Directly | lowest; a campaign arm |
| **A14B 4-step 1.0.0** (approved, 480x832 / 832x480) | **16 fps** | Needs the frame-rate join (VUX-9c) | medium |
| A14B CK full picture 1.1.0 (the default) | 16 fps, VID-FRAME sizes (`aspect_targets`) | Needs the join **and** a size match; Animate-2 has no full-picture sizes | not in v1 |

So two-shot clips run at 480x832 or 832x480 in v1, not at the full-picture sizes. The card says so.

**Pipeline changes, per package:**

| Package | What changes | Files | Depends on | Tests | Effort | Can start |
|---|---|---|---|---|---|---|
| **VUX-9a Two-shot planner** (Tk-free, CPU) | `src/video/two_shot_plan.py`, pure. It turns (driver frames after preparation at 24 fps, total seconds, order, "driver starts at", prompt engine) into segments: workflow id and version, legal frame count per engine (4n+1), each driven segment's driver window, overlap and total frames. A long driver is split into windows of ≤ 81 frames; with overlap 1, window *k* starts at driver frame 80·*k*, so the first kept frame of each segment is the next unused driver frame. It also gives the timeline text and the refusals (too long, mixed sizes, an engine that cannot pair). | new `src/video/two_shot_plan.py`, `tests/video/test_two_shot_plan.py` | — | golden plans: prompt-then-driven, driven-then-prompt, a 6.7 s driver split in two, a 10 s total, the start-at-t offset, refusals | small to medium; 1 session | **now** |
| **VUX-9b Driven segments in sequences** (Architectural, Opus; **changes sequence admission**, as stated here) | **Schema:** `SegmentSpec` / `SEGMENT_INTENT_KEYS` / `_validate_segment` gain an optional `driver` block `{pose_path, pose_sha256, window_start, window_end, prepared_motion_source, controls}`. It is omitted when absent, so existing plans and their digests are unchanged. **Admission:** `SUPPORTED_REQUIRED_INPUTS` accepts `pose_video` (and the Animate-2 required controls) for a segment that has a driver block; the `operator_controls` refusal is lifted for those segments; the `source_preparation` equality becomes "same target dimensions"; fps equality stays (9c relaxes it). `storyboard_readiness.unsupported_controls` stays for the Storyboard editor. **Execution:** `segment_overrides` carries `pose_video_path` / `_sha256`, `prepared_motion_source` and `operator_controls` per segment; the builder freezes one prepared driver per segment (`freeze_shared_inputs` per segment); `_begin` and `resume_problems` re-verify each segment's driver like `verify_provided_anchors`; a workflow switch releases and relaunches (exists; tested). **Build:** a Tk-free facade builds the two-shot NJR from a 9a plan through `build_sequence_njr`; the GUI and phone call it. | `src/video/sequence_plan.py`, `src/video/sequence_admission.py`, `src/video/sequence_job_build.py`, `src/pipeline/video_sequence_executor.py`, `src/video/sequence_resume.py`, `src/video/video_workflow_njr_builder.py`, new `src/controller/two_shot_clip.py` | 9a (plan shape) | admission accepts and refuses per segment; old plan digests unchanged; per-segment driver frozen and re-verified on resume; a fake-backend run of prompt→driven and driven→prompt with the decoded carry basis; release on workflow switch; `tests/system` census | large; 1-2 sessions | after 9a (or together, with 9a's dataclass agreed first) |
| **VUX-9c Frame-rate join and seam blend** (CPU) | **Per-segment fps** in the plan (the plan rate stays the output rate). Assembly converts a 16 fps segment to 24 fps: RIFE ×4 (64 fps; RIFE does only ×2 and ×4 today), then time-exact nearest-frame sampling to 24 fps. Since an A14B length is 4n+1, its last frame falls at 4n/16 s = 6n/24 s, exactly on the 24 fps grid, so the hand-off frame is kept exactly. Without RIFE it falls back to nearest-frame resampling, with a judder warning. Admission allows mixed fps only with this declared conversion. **Seam blend:** an optional crossfade of N frames (default 0, so hard cuts as today) for the prompt-then-driven seam. | `src/video/sequence_assembly.py`, `src/video/video_interpolation.py`, `src/video/sequence_plan.py` (fps field), `src/video/sequence_admission.py` | 9b | synthetic frame fixtures: 81 frames at 16 fps → 121 at 24 fps, last frame identical; frame totals re-checked; the blend leaves the frame count unchanged; refusals without a declared conversion | medium; 1 session | after 9b; parallel with 9d |
| **VUX-9d `continue_motion` for continuity** (spike, then a graph version) | **Spike (CPU, read-only):** read the pinned `WanAnimate2ToVideo` source in the managed ComfyUI 0.38.0. It should establish how `continue_motion` ("Previous motion sequence, for clip extension", last frame used; PR-VID-192) shifts driver consumption and the `TrimVideoLatent` trim. **If usable:** a new experimental version of `wan_animate2_drive_i2v_v1` (for example 1.4.0) with `reference_image` = **the original source** (an identity anchor for every segment) and `continue_motion` = the previous segment's tail frames, plus a new verified consumption rule in `driving_frame_consumption.py` and its overlap rule. Older versions are unchanged. | `src/video/workflow_catalog_wan_animate2.py`, `src/video/driving_frame_consumption.py`, the spike note in `docs/Subsystems/Video/` | 9b | catalog graph tests; consumption-rule tests on recorded vectors; the old versions verify unchanged | medium, with an unknown in the spike; 1 session | spike **now** (read-only); the version after 9b |
| **VUX-9e GPU campaign** (owner OK per stage) | See below. | evidence outside the repo | 9b (Stage A); 9c and 9d (Stage B) | — | owner time | after 9b |
| **VUX-9f The card option** (GUI) | Enables "Prompt-only before or after" and lengths over 3.4 s in the Driving video card: order, "driver starts at", the prompt shot's words and engine, and the timeline from 9a. The Run summary reads, for example, `TI2V-5B → Animate-2 ⚠ · 6.8 s · prompt 3.4 s then driver 'dance'`. Only the pairings and orders that passed Stage A are offered. **VUX-9f done (2026-11-29):** "driven, then prompt" only (Animate-2 1.3.0 then TI2V-5B 1.3.0); see the note under 7.1. | `video_workflow_driver_card_v2.py`, `video_workflow_run_summary_v2.py`, `src/video/make_modes.py` (descriptor keys `two_shot.order`, `two_shot.prompt_engine`, `two_shot.prompt`) | VUX-7, 9b, the Stage A verdict | card tests; the facade is called with the 9a plan | small; part of 1 session | last |

**VUX-9a built (2026-11-28): `src/video/two_shot_plan.py`**, pure and not wired. Where it settles or corrects the
plan above, for VUX-9b, 9c and 9f:

- **The seam is a property of the receiving engine, not only of the order.** Animate-2 prompt mode has the same graph
  inputs as the driven mode (no `start_image`), so *driven, then Animate-2 prompt* is **not pinned**, unlike
  *driven, then TI2V-5B* or A14B. The table above is right for the latter two only.
- **VUX-9b:** Animate-2 prompt mode 1.1.0 and 1.2.0 require the `reference_image_strength` operator control, so lifting the
  `operator_controls` refusal only for segments with a `driver` block would still refuse that Stage A arm.
- **Driver windows** index the *driven timeline* (the driver with its length mode applied to the whole driven part). For
  `fit_driver` that is the driver's own frames. For the other modes VUX-9b lays out that timeline first and then cuts
  it, rather than applying the mode to each segment.
- **A short tail:** when the last window would be under 17 frames, it borrows from the one before, so that window does
  not start at 80·*k*.
- **"Driver starts at"** is the clip time of a prompt-first join (prompt lengths come in steps, so the plan reports the
  time it gets). It is neither `driver.start_s` (a position inside the driver video) nor `driver_lead_in_s`
  (`driver.lead_in_s`, which holds the driver still). VUX-1 labels that last key "Start the driver at (s)", so 9f needs
  different words, and its own key, for the two-shot join.
- A driven part over 81 frames is split. It is refused only when the caller turns splitting off (for 9f, while *driven,
  then driven* has not passed Stage A).

**VUX-9b built (2026-11-28): driven segments in sequences**, CPU only (no GPU run). Where it settles the plan above, for
9c, 9e and 9f:

- The `driver` block is `SegmentDriver` in `src/video/sequence_plan.py`, as planned; absent, older plans and digests are
  byte-identical (a golden digest test pins this). The `operator_controls` refusal is lifted only for a segment with a driver
  block, so a prompt-only Animate-2 prompt-mode segment stays refused, and a plan with a driven segment also refuses any
  workflow the picker has retired.
- "Same target dimensions" means the later segment's workflow can make the plan's frozen size (its portrait, landscape and
  aspect targets), because only segment 0's source is prepared.
- The facade is `src/controller/two_shot_clip.py`. It prepares each driven window with `prepare_for_form`, one call per
  driven shot. A split driver is cut from the driver's own frames, so it needs `fit_driver`, no frame-rate conversion and a
  start given in frames; laying out the other length modes over a split timeline is left for later (a single driven shot
  takes any mode). Plans that need the frame-rate join are refused until 9c.
- **Stage A (9e) needs:** the GUI or a harness to call `prepare_driver_windows` and `build_two_shot_njr`, then submit the
  one NJR; the pairings are TI2V-5B 1.3.0 with Animate-2 1.3.0 at 480x832, both orders, `fit_driver`. The Animate-2
  prompt-mode arm of the outline cannot run (retired; admission refuses it). Each Animate-2 segment carries a decoded
  carry basis.

**VUX-9c built (2026-11-29): the frame-rate join and the seam blend**, CPU only (no RIFE or GPU run). Where it settles the plan
above, for 9e and 9f:

- A segment at another rate records its own `fps`; the plan declares `assembly.fps_conversion: "rife_x4_nearest"`, and the intent's
  `fps` is the clip's rate (the first workflow's when absent). Each key, and `seam_blend_frames`, is absent when unused, so older plans and
  digests are byte-identical. Storyboard takes and unassembled plans are never joined or blended.
- An output frame that falls on a native frame is a byte copy of it, not RIFE's output, so the hand-off frame is exact whatever RIFE
  returns at a zero timestep. The output frame nearest in time otherwise takes RIFE output `j` at `j / 64` s, which assumes RIFE's
  `-n` output `i` sits at source time `i / 4` (what `interpolate_cut_frames` already assumes). Stage B should check one seam by eye.
- RIFE missing or failing falls back to the nearest native frames with a judder warning in the ledger's assembly entry, so a finished job
  never fails at the join. The RIFE executable and models are the job's cut-smoothing ones, else the default search.
- The seam blend dissolves the receiving shot's first N kept frames from the hand-off frame (frame *i* is (i+1)/(N+1) of the new
  shot). The facade's `seam_blend_frames` applies it after every seam that is not pinned; the card (9f) chooses N.
- **Stage B (9e) needs** RIFE found on the PC (the join then records `method: rife_x4_nearest` and the model) and the owner's OK. The
  A14B 1.0.0 → Animate-2 arm builds through `build_two_shot_njr` like Stage A, with `seam_blend_frames` 0 and, say, 6 to compare.

**VUX-9f built (2026-11-29): the card option**, tested with a scripted preparation and a recording job service (not
seen in the running app; no GPU run). Where it differs from the row above:

- **Offered:** "driven, then prompt" only, Animate-2 Driving Video 1.3.0 then TI2V-5B 480p 1.3.0
  (`two_shot_plan.OFFERED_PAIRINGS`). The owner's Stage A rating kept both of those clips with no visible join; that
  is two clips, offered by the owner's decision (the 3-of-4 rule below assumed four per order).
  *Prompt, then driven* showed a slight join and a jump (Animate-2 takes the carried frame only as a reference), so it
  is not offered, not even disabled. A later package can add it with its own GPU check (`continue_motion`, VUX-9d, or
  the seam blend, VUX-9c); it then also needs "driver starts at". Driven-then-driven windows (a driver over 3.4 s)
  have not run, so the driven shot is never split; a longer clip comes from the prompt shot alone.
- **Card:** a tick box under "When the driver runs out", also shown when the driver covers the clip. It holds the
  prompt shot's words (empty: the clip's own), engine and length (default 2.0 s), with the 9a plan's timeline. It is
  hidden for other engines and for Several images. It is not saved with the form: leaving the task, a restore or a
  re-run turns it off.
- **Queue:** `submit_two_shot_job` (`video_sequence_controller.py`) hands the 9a plan to `build_two_shot_njr` and
  submits the one NJR. The driven shot uses the card's current preparation record (alignment included) rather than
  preparing again. Loop, trim and upscale stop Queue, as for any sequence.
- **Run summary:** `Animate-2 ⚠ → TI2V-5B · 6.7 s · driver 'dance' then prompt 3.4 s` (6.7 s: the prompt shot's first
  frame is the carried one and is dropped).
- **Descriptor keys:** `two_shot.order`, `two_shot.prompt_engine`, `two_shot.prompt`. The prompt shot's length has no
  shared key yet, and the phone does not offer the option.
- **Not carried into the two-shot job** (the VUX-9b facade and sequence build take neither): the Motion Library asset
  binding and the source's parent-job lineage.

**VUX-9f end to end on the GPU, 2026-11-30: 2 of 2 completed; not yet rated.** Code `5d039c7f`, StableNew closed. An
operator harness (not committed) drove the production Driving video card on a hidden window: the real driver
preparation, the two-shot tick box and the Queue button (`submit_two_shot_job`), one NJR per clip, then the SQLite
queue and `PipelineRunner.run_once`. It differed from the app in three ways: the card's background workers ran inline,
the runtime readiness check was off, and it used its own queue, output folder and settings copy. Animate-2 1.3.0 then
TI2V-5B 1.3.0 at 480x832, prompt shot at the card's default 2.0 s, Smooth playback on, stock subjects, two Pexels
drivers from the Motion Library (dance, seed 1131; wave window 1, seed 1132), clothed prompts.

| Clip | Driven + prompt frames | Driven segment | Prompt segment | Join and RIFE | Wall | Peak VRAM | Free RAM low |
|---|---|---|---|---|---|---|---|
| dance, `subject_a` | 81 + 49 | 376 s | 95 s | 36 s | 507 s | 11,803 MiB | 18.4 GiB |
| wave, `subject_b` | 77 + 49 | 321 s | 88 s | 34 s | 443 s | 11,707 MiB | 16.1 GiB |

- Segment times come from the segment clips' file times. The first includes the ComfyUI start, the second the relaunch
  without CK attention (recorded as `runtime_profile_switch`).
- The joined clips are 129 and 125 frames at 24 fps, and RIFE (`rife-v4.6`) made 258 and 250 frames at 48 fps.
- No error, retry, out-of-memory, device loss or `nvlddmkm` event.
- **Seam, measured:** the prompt shot's input is the carried PNG, and that PNG equals the driven clip's decoded last frame
  pixel for pixel. The prompt shot's own first frame is **not** identical to it: mean absolute difference 2.4 (dance) and
  2.2 (wave) of 255, with 2.3% and 1.0% of pixels differing by more than 16. That frame is dropped (overlap 1).
- In the joined 24 fps clip, the step from the last driven frame to the first kept prompt frame is 21.1 (dance) and 4.0
  (wave), against median steps of 13.5 / 24.8 and 2.2 / 10.2 on the driven / prompt side and a largest nearby step of
  30.6 and 15.1. The join is not an outlier. Whether it is visible is the owner's rating.
- The phone sitting `vux9f-two-shot-e2e` (2 clips, shuffled: no visible join, same person, natural motion, keep) is
  registered. It uses a custom spec through `register`, because the `scores` command has fixed Video Eval questions.
- Seen on the way, not fixed: for a managed library driver the Run summary names it by its file name, which is a hash.
- The card was driven on a hidden window, so it has still not been looked at in the running app.

Evidence: `C:\Users\rob\qual\overnight-20261129\runs\20261130T064638Z_l_vux9f_two_shot_e2e\` (`seam.json`).

**GPU campaign outline (VUX-9e; needs the owner's OK before each stage).**

- **Setup:** stock subjects (`subject_a` / `subject_b` or stock frames, not the output library), one walk driver and
  one gesture driver from the Motion Library. Everything runs at 480x832 on RTX 4070 Ti 12 GB, with the owned ComfyUI
  (`--disable-pinned-memory` for Animate-2).
- **Stop rules:** out-of-memory or another error, a crash or exit, any `nvlddmkm` event (device loss), or a job past
  its wall-clock timeout. Peak VRAM, the host-RAM low and the time spent near maximum are recorded, not stops
  (owner rule 2026-11-28, `docs/Subsystems/Testing/TESTING_AND_CI.md` section 11d).
- **Stage A, the seam (8 two-shot jobs):** order {driven → prompt, prompt → driven} × prompt engine {TI2V-5B 480p
  1.3.0, Animate-2 prompt mode} × 2 subjects, at 81 + 81 frames.
  - Time: about 7 min per Animate-2 segment, a few minutes per TI2V segment, plus about 60 s per engine relaunch. That
    is about 12-15 min a job, about 2 hours in all.
  - The owner rates on the phone: is there a jump at the join (none / slight / jump)? Is it the same person across the
    join? Is the motion natural? Keep?
- **Stage B, after 9c and 9d (6 jobs):**
  - A14B 1.0.0 (16 fps) → Animate-2 through the join (2 jobs);
  - a 6.7 s driven + driven clip, with and without `continue_motion` (4 jobs).
  - About 1.5 hours.
- **Decision rule:** an order and pairing is offered in the card when at least 3 of its 4 cases are rated "none" or
  "slight" at the join and "same person". Otherwise it stays "coming later", with the evidence recorded.

**VUX-9e Stage A, first attempt (2026-11-29, overnight): 0 of 4 completed; the engine switch inside the job fails.**
Owner authorization 2026-11-29 (about 00:35): "When the queue finishes, I authorize you to close StableNew and run all
the waiting tests, runs, and evals." An operator harness (not committed) called `plan_two_shot`,
`prepare_driver_windows` and `build_two_shot_njr`, then `JobService.submit_njrs` and `PipelineRunner.run_once`: one
sequence job each, code `3efd02c5`, with StableNew, Forge and the live ComfyUI closed. TI2V-5B 1.3.0 with Animate-2
Driving Video 1.3.0 at 480x832, `fit_driver`, the SFW Pexels wave clip (frames 0-81), `subject_a` and `subject_b`, both
orders. Record-only rules.

| Order | Subject | First segment | Second segment | Error |
|---|---|---|---|---|
| prompt then driven | a | TI2V-5B, 49 frames, completed (132 s) | Animate-2: refused at launch | `ComfyUI launch flags do not match attention profile 'ck'.` |
| prompt then driven | b | TI2V-5B, 49 frames, completed (117 s) | Animate-2: refused at launch | the same |
| driven then prompt | a | Animate-2, 81 frames, completed (382 s) | TI2V-5B: refused at launch | `Release the job-specific CK ComfyUI before running this workflow.` |
| driven then prompt | b | Animate-2, 81 frames, completed (401 s) | TI2V-5B: refused at launch | the same |

- **Cause (read from the code, not fixed):** a sequence holds the owned ComfyUI warm between segments. Animate-2 1.3.0
  runs with Comfy Kitchen (CK) attention and TI2V-5B without it. At the switch, the process manager finds the runtime
  launched with the other attention profile and refuses (`_check_a14b_running_args` in
  `src/video/comfy_process_manager.py`; `verify_a14b_launch_args` in `src/video/managed_comfy_runtime.py`) instead of
  releasing and relaunching. VUX-9b's fake-backend runner tests do not model attention profiles, so they passed. Every
  pairing of Animate-2 1.3.0 with a non-CK engine in one sequence fails this way until the switch relaunches.
- Peak VRAM 11,244-11,288 MiB, free RAM low 6.5-18.1 GiB (48 GB host). No out-of-memory error, device loss,
  `nvlddmkm` event or retry. No join exists to rate, so no sitting was registered.
- **Not tried:** a different arm (for example Animate-2 1.2.0, the no-CK baseline), because a failed job is never
  re-run with changed settings in the same run. Stage A needs a fix (relaunch on an attention-profile switch), then a
  re-run.

Evidence: `C:\Users\rob\qual\overnight-20261129\runs\20261129T101321Z_f_vux9e_stage_a\`.

**VUX-9e Stage A, re-run (2026-11-29, after the relaunch fix): 4 of 4 completed; not yet rated.** The owner approved the
re-run. Same operator harness (copied, not committed), same inputs, seeds (1129, 1130), prompts and both orders, through
the VUX-9b facade, `JobService.submit_njrs` and `PipelineRunner.run_once`; code `e6920524` (documentation-only above the
live app's `82ce43c9`), StableNew and Forge closed, own queue and output folder. Record-only rules.

| Order | Subject | Segment 1 | Segment 2 | Wall | Peak VRAM | Free RAM low | Result |
|---|---|---|---|---|---|---|---|
| prompt then driven | a | TI2V-5B, 86 s | Animate-2, 310 s | 401 s | 11,650 MiB | 21.3 GiB | pass |
| prompt then driven | b | TI2V-5B, 70 s | Animate-2, 312 s | 387 s | 11,848 MiB | 20.5 GiB | pass |
| driven then prompt | a | Animate-2, 327 s | TI2V-5B, 69 s | 400 s | 11,626 MiB | 17.6 GiB | pass |
| driven then prompt | b | Animate-2, 370 s | TI2V-5B, 82 s | 457 s | 11,751 MiB | 14.5 GiB | pass |

- Each job assembled one 480x832 clip of 129 frames (5.4 s) from an 81-frame and a 49-frame segment.
- **The relaunch works in both directions.** Every job recorded `runtime_profile_switch` with `released: true` (reason
  `launch_requirements_changed`; `to_profile: ck` for prompt then driven, `from_profile: ck` for driven then prompt). The
  harness read the owned ComfyUI's command line from the process table: `--use-ck-attention` was present only while the
  Animate-2 segment ran. The record is in the job's variant metadata for the second segment.
- No error, out-of-memory, device loss, `nvlddmkm` event or retry.
- **Join quality, rated 2026-11-29:** the order matters. Driven-then-prompt joins (t2, t3) had no visible join and
  were kept; prompt-then-driven joins had a slight join (t1, kept partly) and a jump (t4, not kept). Same person in
  all four. Four clips only, so a direction, not a rule.
- **Before the rating:** The phone sitting `stage-a-two-shot-join` (4 items, shuffled, no order or
  engine named; join none / slight / jump, same person, motion, keep) is registered. The decision rule below is not
  applied yet, and no order is offered in the card.
- Not run: the Animate-2 prompt-mode arm of the outline (retired; admission refuses it), so Stage A is 4 jobs, not 8.

Evidence: `C:\Users\rob\qual\overnight-20261129\runs\20261129T175752Z_f_vux9e_stage_a\`; clips are under its `output\`.

**Effort.** 9a is 1 session. 9b is 1-2 sessions. 9c is 1 session. 9d is 1 session, with an unknown in the spike. 9f
is part of a session. That makes about 4-5 sessions, plus about 3.5 hours of GPU over two stages and the owner's
ratings. Risks: Animate-2's opening seam (prompt then driven), identity drift over several driven segments,
and host RAM with two engines in one job.

### 7.2 VUX-10: auto-fit, "Fit to my subject" (D6)

**Outcome.**

- The Line up card gets **Fit to my subject**. One click sizes and places the driver's person over yours.
- The dashed outline of your person is drawn automatically (VUX-5's hand-drawn box stays as an override).
- When a mirrored fit is clearly closer, a hint appears: "Closer if mirrored (error 2% vs 7%) · Use mirrored". It
  never mirrors by itself, because mirroring reverses the direction of travel (V1 rule; MOTION-420 mirror note).

**Method, from tools already in the repository:**

1. **Keypoints API.** Add a function to `src/conditioning/reference_map` that returns the parsed `PosePerson` list from
   the existing contained DWPose worker, instead of only the rendered skeleton. The worker already returns keypoints
   (`pose.people_from_payload`); `PoseProvider.produce` renders them. It keeps the same staging, verification, timeout
   and cancellation.
2. **What it looks at.** Your source picture, and the driver's first **used** frame: after the window start and the
   VUX-6 length mode, so a lead-in fits the pose that actually starts. For the driver, take the median per joint over
   its first 3 used frames, to steady a noisy frame.
3. **The person.** Pick the most prominent person on each side (largest detection box × score). Several people on the
   driver give a warning.
4. **Anchors.** From COCO body keypoints with a score of at least 0.3 on both sides: head (centroid of nose, eyes and
   ears), shoulder centre, left and right shoulder, hip centre, feet (ankle midpoint), the same kinds as
   `ANCHOR_KINDS`. At least 2 shared anchors are needed; with 1, only the shift is fitted (the existing rule).
5. **The fit.** The existing `fit_anchors` (least squares, uniform scale + shift) and its disagreement and error
   warnings. A fit outside the transform's limits is refused with the reason, not clamped.
6. **The mirrored fit.** Fit again with the driver's keypoints mirrored (x → W − x, left and right swapped). If its
   error is clearly lower, show the hint above.
7. **Fallback.** If DWPose is not installed, use the bundled YuNet face detector
   (`src/refinement/detectors/opencv_face_detector.py`, `src/refinement/assets/face_detection_yunet_2026may.onnx`,
   229 KB, already in the repository). It fits size from the ratio of face heights and position from the face centres,
   labelled "Fitted from faces (less exact)". With no person or face found: "Couldn't find a person in the driver; drag
   the box instead."
8. **Provenance.** The alignment record's "how the numbers were chosen" gains `detected (DWPose v1)` or
   `detected (faces, YuNet)`, with the anchors used. This is an additive extension: today anchors are operator-reported
   by definition (`motion_alignment.py:175-179`; V1 §5.7). Old records verify unchanged. The transform, preparation and
   NJR are unchanged.
9. **Caching.** Keypoints are cached per (image or driver sha256, frame index, detector identity) under the library
   root, so a driver is analysed once (V1 §5.6). Detection runs on a worker and never blocks Tk.

**What it needs.**

- **DWPose ONNX files**, pinned by `config/curated_asset_catalog.json` (resource `dwpose-onnx`): `yolox_l.onnx`
  (person detector, 216.7 MB) and `dw-ll_ucoco_384.onnx` (whole-body pose, 134.4 MB), under
  `<WebUI root>/models/StableNewAux/dwpose-onnx/`.
  - StableNew never downloads models. If the files are not already installed (Debug Hub, Model Resources shows this;
    not checked here), the owner obtains and places them. That is the owner's OK.
- **Runtimes:** `onnxruntime` and `cv2` are installed in the main `.venv` (checked 2026-11-28).
- **No GPU.** DWPose runs on the CPU in the contained worker. Its time per image on this PC is unmeasured, which is
  why the results are cached.
- **No new model.** The faces fallback is already in the repository.

**Files.** `src/conditioning/reference_map/{providers,pose,worker}.py` (keypoints API), new `src/video/auto_fit.py` (pure:
person choice, anchors, fit and mirrored fit, faces fallback), `src/video/motion_alignment.py` (provenance kinds),
`src/gui/views/video_workflow_align_card_v2.py` (button, outline, hint), tests.

**Depends on.** VUX-5 (the card, the gesture mapping and its hook). It can run in parallel with VUX-6, VUX-7, VUX-8 and
VUX-9, because it edits different files (the align card is VUX-5's, which by then has landed).

**Test gate.**

- **Pure fits on synthetic keypoint fixtures:**
  - a known scale and shift is recovered within tolerance;
  - the mirrored case suggests mirroring;
  - a single anchor fits only the shift;
  - low-score joints are dropped and the coverage reported;
  - out-of-range fits are refused, not clamped;
  - several people give a warning.
- **The DWPose worker is stubbed in tests.** CI runs no ONNX model and has no model files.
- **The YuNet fallback** runs on a committed fixture image where `cv2` is available, and is skipped with a reason
  otherwise.
- **Provenance** round-trips, and old alignment records verify.
- **The card:** "Fit to my subject" writes the same record as the manual controls would for the same numbers.
  - Missing DWPose files give the faces fallback and the message, not an error.
  - Detection runs off the Tk thread.
- The common gate.
- **Optional physical check (CPU only):** on the owner's PC, with the files installed, fit `subject_a` / `subject_b`
  against two library drivers and look at the overlay.

**Follow-up it enables.** Start-pose matching (V1-4, V1 §5.6, deferred) uses the same keypoints API and could follow
as its own package.

**Effort.** 1 session.

**As built (2026-11-29).**

- `providers.detect_keypoints` runs one contained job over up to nine images, so your picture and the driver's three
  frames share one verification, staging and model load. Each person now carries the detector box.
- "First used frames" are the first three distinct source frames of the frame plan, so a lead-in is read from the
  pose that actually starts. Detection on your side runs on the prepared source picture, the frame the transform is in.
- The head anchor averages only the head joints both sides show. A point outside its frame is not used. Under a
  mirror, left and right are swapped before the fit.
- A mirrored (or, with Mirror on, unmirrored) fit is offered when its error is at most 60% of the other's and at least
  1% of the picture's diagonal lower. Both are advisory numbers in `src/video/auto_fit.py`.
- The faces fallback runs only when DWPose is not installed or cannot run. A timed-out, cancelled or failed DWPose
  run says so instead.
- The outline of your person is found when the card loads a picture. A hand edit during a fit cancels the fit.
- Keypoints are cached in `keypoints/` under the Motion Library folder; with no folder configured they are kept for
  the app run only. Face results are not cached (they take milliseconds).
- Provenance: intent origin `detected_dwpose_v1` or `detected_faces_yunet`, with the anchors and the detector.

**Measured (2026-11-29, this PC, CPU only, the real contained worker with the installed pinned files; stock frames
from the VID-420 bench, not the output library).**

| Job | Whole call | Of which the child | Peak resident | Peak committed |
|---|---|---|---|---|
| 1 image (1024 x 576) | 2.3 s | 1.7 s | 549 MiB | 1,307 MiB |
| 4 images (one 1024 x 576, three 2560 x 1440) | 3.5 s | 2.8 s | 628 MiB | 1,349 MiB |

Each further image adds about 0.4 s. The rest of the call is verification and staging (0.6-0.7 s). The files and the
verification cache were warm, so a first run after a restart will be slower (not measured). Committed memory is well
under the container's 6,144 MB limit.

Physical check: an armoured portrait was fitted against a studio portrait and a full-body gym frame, and the overlays
were looked at: head and shoulders land close together. On the two front-facing portraits the mirrored fit was offered
(error 1% against 3%), because the heads lean opposite ways. Not done: the `subject_a` / `subject_b` against library
drivers check, and anything in the live app.

### 7.3 Order and parallel lanes

**Order by value.**

1. The traps bug-fix PR (orchestrator, separate).
2. VUX-1.
3. VUX-2.
4. VUX-3, VUX-4 and VUX-5 in parallel.
5. VUX-7.
6. VUX-8.
7. VUX-10.
8. Owner try-out in the live app.

VUX-6, VUX-9a and the VUX-9d spike start at once, in parallel with all of the above. After them come VUX-9b, then
VUX-9c and VUX-9d (the graph version), then the Stage A campaign, then VUX-9f.

**Lanes that do not touch the same files:**

| Lane | Packages | Files it owns |
|---|---|---|
| A (tab) | VUX-1 → VUX-2 → VUX-3 → VUX-8 | `make_modes`, tab frame, cards, Source card, sections, finish, experiment, recent outputs, run summary |
| B (driver preparation) | VUX-6, from day one | `motion_source_plan`, `motion_source_preparation`, `motion_alignment_preparation`, `driver_intent`, `motion_intent` |
| C (sequences) | VUX-9a now → VUX-9b → VUX-9c | `two_shot_plan`, `sequence_*`, `video_sequence_executor`, the NJR builder's sequence part, `two_shot_clip` |
| D (Animate-2 graph) | VUX-9d spike now → the version after 9b | `workflow_catalog_wan_animate2`, `driving_frame_consumption` |
| E (library) | VUX-4 after VUX-2 | the library tab, library panel, main window |
| F (alignment) | VUX-5 after VUX-2 → VUX-10 | `alignment_gestures`, the align card, alignment host, `auto_fit`, `reference_map` |
| last | VUX-7 after VUX-4 and VUX-6; VUX-9f after VUX-7, VUX-9b and Stage A | driver card |

Shared-file cautions:

- VUX-9b and VUX-6 both read the driver preparation, but only VUX-6 edits it. VUX-9b calls it once per segment.
- VUX-9b edits the NJR builder's sequence part, and VUX-3 does not edit the builder.
- VUX-10 edits `motion_alignment.py` (provenance kinds only) after VUX-5 has landed.

**Effort.**

| Package | Effort |
|---|---|
| VUX-1 | small, part of one session |
| VUX-2 | one long session, 2 PRs: the card extraction first, then the Make bar and Queue |
| VUX-3, VUX-4, VUX-5, VUX-7, VUX-8, VUX-10 | one session each |
| VUX-6 | one session, plus the D8 spot check |
| VUX-9a-f | about 4-5 sessions, plus about 3.5 hours of GPU over two stages |

**About 13-14 sessions in all.**

**Owner acceptance** after VUX-8: the owner makes one clip of each mode from the live app (screen control is the
owner's default for evals) and says whether it is clear what will run. The live app runs from the `StableNew-main`
checkout, so this happens after merges.

## 8. Owner decisions (decided 2026-11-28)

All eight were answered by the owner on 2026-11-28 and relayed by the orchestrator
(`local_ecb8e9b1-c2ce-4303-95cf-308e8cc92d9e`). The owner's words:

| # | Decision | Owner's answer | What it means for the packages |
|---|---|---|---|
| D1 | Is "Experiment" a Make option? | "No; a "Try variants" card (Recommended)" | VUX-8 adds Try variants on Prompt-only, Driver and Start & end. The eval kit stays in Evaluate. |
| D2 | "Many images": a mode or a switch? | ""Several images" switch (Recommended)" | Five Make options. VUX-3 adds the Source card switch; the `batch` task id stays for saved state. |
| D3 | Where the Motion Library lives | "Own tab" (with D4: "Own tab; clip = driver length (Recommended)") | VUX-4 adds a Motion-group tab. |
| D4 | Default when the driver is shorter | "clip = driver length (Recommended)" | VUX-6 keeps `fit_driver` as the default; the other modes are one click away. |
| D5 | Prompt before or after the driver | "Plan VUX-9 now too" | VUX-9 is planned now (7.1). 9a and the 9d spike start at once, and the card option waits for Stage A. |
| D6 | Automatic "Fit to my subject" | "Auto-fit too" | VUX-10 (7.2) after VUX-5. DWPose files are placed by the owner if missing; faces fallback otherwise. |
| D7 | Unused controls | "Remove from the form (Recommended)" | VUX-2 removes them from the form; code, specs and tests stay. |
| D8 | GPU spot check for the driver modes | "Yes, when ready (Recommended)" | After VUX-6, a 3-4 clip run on Animate-2, rated on the phone, under the owner's OK at the time. Ran 2026-11-29 (6 clips, all completed; sitting `overnight-driver-modes`, rated 6 of 6 kept; `VUX-6_driver_length_modes.md` section 5). |

Also decided: "Yes, fix now" for the three traps (Multi-shot Queue, Continue's typed source, the multi-image hand-off
dropping the driver). They are fixed in a separate bug-fix PR (section 7).

The options as they were put to the owner:

1. **D1:** (a) a mode; (b) a Try variants card, like the phone. *Recommended:* (b).
2. **D2:** (a) keep a sixth Make option; (b) a Several images switch on the Source card. *Recommended:* (b).
3. **D3:** (a) a new tab in the Motion group; (b) a separate window. *Recommended:* (a).
4. **D4:** (a) make the clip as long as the driver; (b) loop; (c) hold the last pose. *Recommended:* (a).
5. **D5:** (a) build the two-segment pipeline now; (b) ship "hold still, then start at t" now and show prompt
   before/after as coming later. *Recommended:* (b). The owner chose to plan it now as well.
6. **D6:** (a) DWPose auto-fit now; (b) manual tools first, auto-fit later. *Recommended:* (b). The owner chose
   auto-fit too.
7. **D7:** (a) remove the unused controls from the form; (b) hide them under Advanced. *Recommended:* (a).
8. **D8:** (a) a 3-4 clip GPU check after VUX-6; (b) none. *Recommended:* (a).

## 9. Acceptance contract (for the set)

- Each Make option shows exactly the cards in 4.3, from one tested table (`make_modes.cards_for`).
- There is one Source card. Every entry point writes it, and its badge equals what Queue submits (tested per mode).
- There is one Queue. For each mode it calls the same submission as today. A Multi-shot Queue queues the sequence.
- Alignment gestures produce the same alignment record as the dialog for the same transform. The NJR is unchanged.
- The driver length modes are additive in the preparation record. Existing records verify. Admission is unchanged.
- Two-shot clips (VUX-9) are one sequence job. Existing sequence plans and their digests are unchanged. Each segment's
  driver is frozen and re-verified on resume. An order and pairing is offered only after it passes Stage A.
- Auto-fit (VUX-10) writes the same transform as the manual controls, with additive "detected" provenance. It never
  mirrors by itself and downloads nothing.
- The Motion Library tab's Use in Video binds the asset exactly like today's Use as Driving Video.
- The phone and the desktop read the same mode table and descriptor keys.
- **Exclusions:** no new engine, model or download (DWPose files are placed by the owner if missing); no change to
  the queue, runner, compiler, admission (except sequence admission in VUX-9b and 9c, as stated there) or replay; no Qt migration; no change to Evaluate's eval kit; no automatic mirroring; no change to
  the SVD or Storyboard tabs beyond the links named.

## 10. Self-critique (one model; not an independent review)

- **Weakest assumption: one table can drive visibility.** The tab's `_adopt_task` and `_apply_workflow_capabilities`
  interleave task and engine rules across about 500 lines, and some rows depend on state (a batch in progress, a
  workflow that declares Preview). If `cards_for` cannot express those rules, VUX-2 will need a second rule layer. To
  test this cheaply, VUX-1 writes `cards_for` against the real catalog and asserts it reproduces today's visibility for
  every (task, engine) pair, before the GUI changes.
- **Drag preview speed.** Tk canvas blending of a 624x832 frame on every motion event may stutter. The plan uses an
  affine preview of a cached, downscaled frame while dragging and the exact `transform_frame` render on release. If
  that is still slow, the fallback is moving only the outline box while dragging.
- **The scale-about-centre transform** makes "resize from a corner" a derived shift. The mapping is exact (a uniform
  scale plus a translation), but when the box is far off-centre, a large scale can push the shift past the ±1-frame
  limit. The mapping must refuse that with a reason, not clamp it.
- **Loop quality is unknown.** Looping a non-cyclic driver gives a visible jump. The engine may also treat a sudden
  pose change badly. D8's spot check exists for this.
- **Removing the media pane** loses the large source preview on wide screens. The Source card's thumbnail opens a large
  view on click; if the owner misses the big preview, the right column can host it in Prompt-only.
- **Phone parity** depends on PHONE-CONTROL P4 adopting `make_modes`. If P4 is built first, VUX-1 must adopt P4's
  names instead. The token map above already uses P4's `supports` tokens to avoid that conflict.
- **VUX-9's opening seam is the main unknown.** With prompt then driven, Animate-2 takes the carried frame only as a
  reference, so the first driven frame may jump. Driven-then-prompt is pinned by image-to-video, which is why Stage A
  tests both orders. `continue_motion` (9d) is the likely fix, but its effect on driver consumption is unread, hence the
  spike. If the spike shows it cannot be bound safely, prompt-then-driven may stay "coming later", with the seam blend
  as the only mitigation.
- **Two engines in one job** relaunch ComfyUI (about 60 s each) and hold both models' host RAM in turn. TI2V-5B and
  Animate-2 prompt mode were chosen to keep v1 at one size and one rate; full-picture sizes are out of v1.
- **Auto-fit depends on files that may not be installed.** If the DWPose files are absent and the owner does not place
  them, VUX-10 delivers only the faces fallback. That fits a close-up well and a full-body walk poorly (feet and hips
  are unseen).
- **Evidence limits:** control counts are read from code and are approximate. No usability test was run. The mock-up is
  static.

## 11. Execution class, model and stop conditions

- This assessment: Architectural (design only), Claude Code Opus 5.5 High; Codex equivalent GPT-6.1 Sol High.
- Stop a package and return to the owner if it would change admission, replay or the NJR schema beyond what it
  states: the additive preparation field (VUX-6), the optional segment `driver` block and per-segment fps (VUX-9b/9c),
  or the additive alignment provenance (VUX-10). Stop as well if it would add a second submission path or delete a
  persisted tab id.
- Stop VUX-9d after the spike if `continue_motion` cannot be bound with a verified consumption rule. Stop any GPU stage
  on a real failure (out-of-memory or another error, a crash, device loss, a timeout), never on a VRAM or RAM number, and
  never run one without the owner's OK at the time.
- Protected actions (push to `main`, merge, GPU runs) follow `AGENTS.md` section 5. This record takes none.

## 12. Documentation impact (when packages land)

- `docs/Subsystems/Video/VIDEO_PIPELINE.md` §4: the tab description (Make bar, cards, one Queue).
- `docs/Subsystems/Video/MOTION_LIBRARY.md`: the new tab and the §1.6 correction (VUX-4).
- `docs/runbooks/motion_alignment.md`: the inline card (VUX-5).
- `docs/work_packages/V1_motion_controls.md`: a pointer from §5.7 (inline alignment) to VUX-5, and from §5.10 to this
  record.
- `docs/work_packages/PHONE-CONTROL_phone_control_layer.md`: P4 reads `src/video/make_modes.py` (VUX-1).
- `docs/Subsystems/Video/VIDEO_PIPELINE.md` §7.1 and `STORYBOARDS.md`: driven segments in sequences (VUX-9b/9c), and
  the `continue_motion` spike note (VUX-9d).
- `STATUS.md`: one Video line when VUX-2 lands (the tab's shape changed), and one when two-shot clips are offered.

## 13. Completion report (this record)

- Outcome: design and package list only; no source, schema or test changes.
- Evidence: read-only code reading at `1cfa7dab`; nothing run against the app, the GPU or a browser. The follow-up
  (decisions recorded, VUX-9 plan, VUX-10) is also read-only. It used the sequence executor, admission, assembly and
  resume code, the reference-map providers, the curated asset catalog, and a check that `onnxruntime` and `cv2` import
  in the main `.venv`.
- Decided: D1-D8 (section 8, 2026-11-28). Open: whether the DWPose files are installed (VUX-10), and the owner's OK
  for each GPU stage.
- Protected actions: none taken.
