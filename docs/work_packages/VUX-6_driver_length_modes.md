# VUX-6: driver length modes (what a short driving video does)

Status: closed

Package VUX-6 of the VIDEO-UX redesign (`VIDEO-UX_video_workflow_redesign.md`, PR #537). CPU-side only; the GPU check in
section 4 ran on 2026-11-29 (section 5: all six clips completed; rated 6 of 6 kept). Standard, difficult bounded
cross-file change. Owner decisions it follows (2026-11-28):
D4 the default stays "clip as long as the driver"; D5 prompt-only shots before or after a driven shot are VUX-9; D8 a
short GPU check when ready.

## 1. The modes

| `driver_length_mode` | Operator words | Consumed frames when the driver runs out | Clip length chosen by `plan_driver_clip` |
|---|---|---|---|
| `fit_driver` (default) | Make the clip as long as the driver | unchanged from V1-3 | never past the driver |
| `hold` | Hold the last pose | the last frame repeats | the request, else the engine's longest |
| `loop` | Loop the driver | the movement again from its start | the request, else the longest |
| `ping_pong` | Play it back and forth | forward, then back; neither end is doubled | the request, else the longest |
| `slow` | Slow the driver to fit | the window stretched over the clip by repeating the nearest frame | the request, else the longest; at most twice the driver |
| `lead_in` | Hold still, then start the driver | the first frame until `driver_lead_in_s`, then the driver, then its last pose | the request, else driver plus lead-in |

- The "movement" is the driver at the timing the conversion setting gives it (a loop never changes speed).
- A driver that already covers the clip gives the default frames in every mode but `lead_in`.
- `slow` never plays below 50% speed. A clip that would need less plays at 50%, holds the last pose, and says so in a
  "Warning:" line.
- A lead-in under one frame, or at or after the end of the clip, is refused before anything is decoded.
- Animate-2 still makes at most 81 frames at 24 fps (about 3.4 s). Longer driven clips are VUX-9.

## 2. Where the mode lives

- **Intent:** form and preparation-request keys `driver_length_mode` and `driver_lead_in_s` (lead-in only);
  `plan_driver_clip(..., length_mode=, driver_lead_in_s=)`. The shared
  descriptor keys are `driver.length_mode` and `driver.lead_in_s`. `driver.start_s` is something else (the position
  inside the driver video, the preparation window's start).
- **Frame plan:** `MotionSourceSettings.length_mode` / `driver_lead_in_s` (`src/video/motion_source_plan.py`).
- **NJR and provenance:** the prepared record gains `settings.length_mode` (and `settings.driver_lead_in_s`), plus
  `plan.lead_in_frames`, `plan.movement_frames` or `plan.speed`. Nothing is added to a default record, so default jobs
  are as before. The record is frozen in the NJR, repeated in `extra_metadata` and copied into the run manifest.
- **Admission** (`verify_driver_length`): a mode without a prepared driver, a record made for another mode, an unknown
  mode, or a workflow that cannot run it is refused. A form that names no mode takes the record's.
- **Engines:** Wan-Animate-2 driving only. Fun Control Canny takes its control video exactly as prepared and refuses
  every mode but the default; workflows without a driving video refuse them too.
- **Replay and retry** run the frozen NJR and derived clip. **Re-run with tweaks** reuses or re-prepares with the same
  mode.

## 3. Choices made here that differ from, or add to, the design

- The design expected loop, ping-pong and lead-in to use Align Motion's per-frame PNG writer. They do not: lead-in and
  slow only repeat frames, so the existing FFmpeg chain handles them, and loop and ping-pong add `shuffleframes` to the
  same pass. The prepared file keeps the driver's own pixel format and stays lossless; the PNG route would have
  converted it to RGB. Every output frame is still verified against the planned source frame. Aligned preparations use
  their own writer, which already handles any order.
- Fixed in passing, because re-run could not keep a mode without it: re-run with tweaks of **any** prepared driving job
  took the prepared copy as the driver video, so Queue refused it ("prepared from a different driving video"). It now
  starts from the operator's original clip.
- No control on the tab (VUX-7). The prep panel only carries the mode a re-run restored, for that clip; "Use original
  video" or choosing a driver drops it.
- **Known gap for VUX-5 / VUX-7:** the Align Motion dialog sends no mode, so re-aligning a re-run of a looped job makes
  a default-mode aligned clip.

## 4. GPU check plan (D8): run 2026-11-29, results in section 5

The question tests cannot answer: do the loop join, the turn-around, the still start and the slowed motion look
acceptable on Animate-2?

**Setup.** `wan_animate2_drive_i2v_v1` 1.3.0 (experimental, per-job opt-in), managed ComfyUI v0.38.0 with
`--disable-pinned-memory`, 81 frames at 24 fps, 480x832, one seed for all four, GPU otherwise idle. No new model or
download.

**Sources (SFW only).** The source picture is `subject_a` / `subject_b` or a stock frame, never the output library.
Drivers are SFW stock clips or Motion Library clips the owner has labelled SFW. Open every source and driver before
queueing.

| Clip | Mode | Driver | What to look at |
|---|---|---|---|
| C1 | `loop` | a walk cycle of about 2.0 s | does the join jump (pose, feet, identity)? |
| C2 | `ping_pong` | a gesture of about 2.0 s (a wave or a turn of the head) | is the turn-around smooth, or does it read as rewinding? |
| C3 | `lead_in`, start 1.0 s | the C2 driver | is the person still for 1 s, and does movement start without a lurch? |
| C4 | `slow` | a 2.0 s clip (plays at about 59%) | is the slowed motion acceptable, or does the frame repetition stutter? |

**Before the GPU (CPU, minutes).** Prepare each driver with `prepare_for_form` (request keys `driver_length_mode`,
`driver_lead_in_s`, `fps_conversion: "workflow_rate"`, `cover: [480, 832]`), watch the four prepared MP4s, and read the
explanation lines. A prepared clip that looks wrong stops that case.

**Queueing.** The tab has no control for the mode until VUX-7. Either run after VUX-7 from the app (the owner default),
or ask for a small script that submits the four prepared records through the Video Workflow controller; VUX-6 ships
none.

**Cost (earlier measurements of the same graph, not predictions).** About 60 s cold plus about 370 s sampling per
81-frame clip; peak VRAM 11.6-11.9 GB. Four clips: about 30 minutes plus viewing. Each run needs the exact-plan
authorization (`docs/runbooks/qual_system_840.md` section 2).

**Stop rules.** Stop the campaign on any out-of-memory, any device-loss signal (quarantine applies), a failed or hung
job, or a driver or source that turns out not to be SFW. No automatic retry. Peak VRAM and the host-RAM low are
recorded, not stops (owner rule 2026-11-28, `docs/Subsystems/Testing/TESTING_AND_CI.md` section 11d).

**Pass and what follows.** Each clip completes and the owner rates it on the phone. A mode the owner rejects is not
offered by VUX-7 (or is offered with the observed weakness stated). Passing does not qualify or approve the workflow.

## 5. GPU spot check (2026-11-29, overnight): six clips completed, rated 6 of 6 kept

**Owner rating (phone sitting `overnight-driver-modes`, 2026-11-29):** fit-driver, hold, loop, ping-pong, slow and
lead-in were each rated yes for "the mode does what it says", same person and keep.

Owner authorization 2026-11-29 (about 00:35): "When the queue finishes, I authorize you to close StableNew and run all
the waiting tests, runs, and evals." Run after the live queue finished, with StableNew, Forge and the live ComfyUI
closed, by an operator harness (not committed) that calls the tab's own path: `prepare_motion_source` with
`driver_length_mode` (and `driver_lead_in_s`), then `submit_video_workflow_job`, JobService, the SQLite queue and
`PipelineRunner.run_once`. Code `3efd02c5`. `wan_animate2_drive_i2v_v1` 1.3.0 (CK attention, kept warm), source
`subject_a` 480x832, seed 1129. Drivers: SFW Pexels stock (the seated wave clip 6248328; the treadmill run 6455341 for
the loop), window 0-2.0 s, `fps_conversion: workflow_rate`, `cover: [480, 832]`. The length is what the tab picks
when no duration is typed (`plan_driver_clip`). Record-only rules (`docs/Subsystems/Testing/TESTING_AND_CI.md`
section 11d). The plan's four modes, plus `hold` and a `fit_driver` baseline.

| Mode | Driver | Frames (24 fps) | Prepared plan | Wall s | Peak VRAM MiB | Free RAM low GiB |
|---|---|---:|---|---:|---:|---:|
| `fit_driver` (baseline) | wave | 45 | as before | 192.2 (cold) | 11,341 | 25.2 |
| `hold` | wave | 81 | last pose repeats | 314.4 | 9,987 | 23.8 |
| `loop` | treadmill | 81 | movement 48 frames, repeated | 315.8 | 11,906 | 24.0 |
| `ping_pong` | wave | 81 | movement 48 frames, forward then back | 318.3 | 11,841 | 23.1 |
| `slow` | wave | 81 | speed 0.593 | 314.2 | 10,403 | 23.4 |
| `lead_in` 1.0 s | wave | 69 | 24 still frames, then the driver | 255.9 | 10,067 | 23.7 |

- 6 of 6 completed. No out-of-memory error, device loss, `nvlddmkm` event, retry or stop. Each job froze its mode in
  the prepared record (`settings.length_mode`) and each clip has the planned length.
- A frame strip (agent check, not a rating) shows the lead-in clip still for about one second before the wave, the
  loop repeating the run, and the slowed wave stretched over the clip. Whether the joins and the slowed motion look
  acceptable is the owner's call.
- **Rating:** sitting `overnight-driver-modes` (6 items: the prepared driver beside the result, a mode-specific line,
  same person, keep). Not blind, because each item asks about its own mode. **Not rated** when recorded.
- The free-RAM figures are on the host's new 48 GB of RAM.

Evidence: `C:\Users\rob\qual\overnight-20261129\runs\20261129T084425Z_b_vux6_modes\` (`evidence.json`, prepared
records, telemetry).
