# STORY-MIX: a Storyboard take is prompt-driven or motion-driven

Status: open

Owner approval (2026-12-12): build the choice for each Storyboard clip ("Yes and yes."). **STORY-MIX-1** is the core, no
screens. **STORY-MIX-2** is the PC and phone controls. Evidence: CONT-5 and CONT-6 in
[CONT-4](CONT-4_continue_returns_to_original_picture.md), sections 8 and 10. Nothing is QUALIFIED.

| Kind | Engine | What it follows | Time |
|---|---|---|---|
| `prompt` (default) | the root's; `wan22_i2v_a14b_4step_full_picture_v1` 1.1.0 when the root followed a driving clip | the words | about 1.5 min |
| `motion` | `wan_animate2_drive_continue_i2v_v1` 1.0.0 | a driving clip, with the Storyboard's **original picture** as the reference | about 10 min |

Both start on the hand-off frame. Nothing ends on the original picture or pose: the owner rejected that.

## The record

`Take` gains one optional block, `motion`: `{"workflow_id", "workflow_version", "frame_count", "driver": {"path", "sha256",
"asset", "start", "end"}, "operator_controls"}`. `asset` is the Motion Library identity or null; `start` and `end` are the
window in seconds of that file. **The kind is the block:** a take with it is `motion`, without it `prompt`, so the two can
never disagree. A prompt take writes exactly the keys it writes today, so old files open and round-trip byte for byte.
Seed, opt-in and licence attestation stay where they are for every take: the take's seed intent and its job's NJR.

**An older app** refuses a Storyboard file that holds a motion take ("missing or unknown fields; file left untouched") and
does not change it. Other Storyboards, and the finished clips, keep working there. A queued motion job does not run there:
its plan has a key that build does not know. The release note must say so.

## The plan (one NJR, one queue row, no new builder)

- `ContinueRow.motion` (`MotionTake`, `src/video/storyboard_motion.py`) makes a row a motion take, in `parallel` and
  `sequential`, in any order. The service names the engine, length and driver of each segment; `build_sequence_njr` does
  the rest, as it already does for two-shot clips.
- **Position 0.** `continue_motion` may be fed only by an exact carried frame. A lead-in hand-off frame is one: the plan
  already requires segment 0's source to be that frame by path and SHA-256, and dispatch checks it against the verified cut
  manifest. The continuation workflow is admitted at position 0 only with a lead-in; a plain sequence, and a still-image
  root (which has no clip before it), are refused as before. A chain can still follow motion from its second shot.
- **Original picture.** A new optional plan record `identity`: `{"path", "sha256", "original_path", "original_sha256"}`,
  the original cut to the cut's size by the builder's own rule. Left out when no segment needs it, so older digests do not
  change. It is required whenever a Storyboard plan has a workflow that reads the picture, checked again when the job
  starts, and used by the backend for the upload, its hash check and the line-up check. The graph is unchanged.
- **Where the original comes from** (`src/video/storyboard_original.py`): an image root's picture; else the picture the root
  clip's job was made from. If that job is itself a Storyboard take, its plan's `identity`, else its own Storyboard's root,
  and so on back (at most 12 steps, never the same twice). A picture that is missing or has changed is replaced only by the
  job's own prepared copy of it, when that still matches its recorded hash, and the preview says so (also when no hash
  was recorded, so a change cannot be seen). Otherwise the take is
  refused. The hand-off frame never stands in for it.
- **Frame rate.** The cut keeps its root's rate. The frame-rate join already raises a slower shot; for a Storyboard take it
  may now also lower a faster one (24 to 16: frame k is native 1.5k, every second one exact, the others from RIFE x4). The
  first and last frames are always exact, so 121 frames at 24 fps become 81 at 16. The take's frames are converted as soon
  as they exist and the cut manifest lists the converted ones, so the next take can start from any of them.
- **Helper LoRAs** go to prompt shots only. Each motion shot is told explicitly that it has none.
- **Driving window.** It is cut with the existing driver preparation at the workflow's rate, when the take is queued, not
  in the preview. It is **not** lined up with the original picture. The tested clips (CONT-5, CONT-6) were not; a 121-frame
  window is over the line-up's limit of 96 pictures; and lining up would move the person back to the place they had in the
  original, which is what a scene that moves on must avoid.

## Defaults for a motion take (as tested)

121 frames at 24 fps, first frame dropped (it is the hand-off frame), `pose_strength` 1.0, pose start 0.0 and end 1.0,
`reference_image_strength` 1.0. Experimental: it needs the job's opt-in.

## Driven roots

A clip that followed a driving video can now be a root. Its cut keeps its own rate (24 fps). Its prompt takes run
`wan22_i2v_a14b_4step_full_picture_v1` 1.1.0, raised to that rate, and are offered at the lengths that fit. Its motion takes
need a driving clip named: the old one is not reused silently. On the PC and the phone, Continue on such a clip now makes
a take on that prompt engine, no longer a separate clip from its last frame.

## Replay, Again, branch

Replay repeats the frozen plan. The new sibling take copies the `motion` block. Again and branching pass the block on, so
the driving clip, window, controls, length and engine stay; a driving clip that changed or is gone is refused by name.

## STORY-MIX-2: the controls and refusals

Built on the PC (the Storyboard tab's Continue rows) and on the phone (Continue on one clip; several at once stays
prompt-driven).

| Control, per row | Field it sets |
|---|---|
| **Prompt-driven** (default) or **Motion-driven** | `ContinueRow.motion`: `None` or a `MotionTake` |
| Driving clip: Library… or File… | `driver_path`, `driver_sha256`, `asset` (library only) |
| Start (s) | `start` |
| Length | `frame_count`: `lengths_on_cut` only, default `default_length_on_cut` |
| Advanced: pose strength, pose start and end, picture strength | `operator_controls` |

The warning line follows `opt_in_needed` for the rows as they are. Preview shows `notes` and the total length. Tree,
Continue banner and replay notice name the clip. The tab saves no rows, so a new window starts prompt-driven. A motion row
with no clip is sent as motion-driven and refused.

| Refusal | Sentence |
|---|---|
| no driving clip | Shot N follows a driving clip, and none was chosen. |
| clip missing / changed | The driving clip is missing: *path* / The driving clip changed since it was chosen: *path* |
| clip too short | The driving clip gives N frames from *start* s; this length needs M. |
| imported MP4 root | This Storyboard started from an imported video, so there is no original picture for a motion-driven take to follow. |
| picture missing / changed | The original picture is missing or was changed: *path*. A motion-driven take needs it. |
| clip made from words only | The first clip of this Storyboard was not made from a picture, so a motion-driven take has nothing to keep the person by. |
| still-image root, first shot | A motion-driven take continues a clip, so it cannot be the first one after a still picture. |
| other picture sizes | A motion-driven take is made at 480x832 or 832x480, and this Storyboard is *W*x*H*. |
| length off the grid | N frames at 24 fps do not land on a 16 fps cut. The nearest lengths that do are A and B. |
| no opt-in | the existing experimental-engine sentence, naming the workflow |

**Phone.** Settings `kind`, `motion_asset`, `motion_sha256` (Motion Library only), `driver_start`, `driver_frames`; strength
controls stay at the tested defaults. The PC's refusals are reworded without paths; a gone or changed movement says to
choose it again. Helper LoRAs and an added length are not sent for a motion-driven take. Branch and Again keep the take's
`motion` block.

## GPU run and rating (2026-12-13)

Four clips made through the production Storyboard code in an isolated workspace with its own ComfyUI, by a script outside
the repository (`qual\mix_run\mix_run.py`); all four completed. The PC and phone controls were not used. Prompt takes ran
`wan22_i2v_a14b_4step_full_picture_v1` 1.1.0, motion takes `wan_animate2_drive_continue_i2v_v1`; the motion root of
clip 4 ran `wan_animate2_drive_i2v_v1` 1.5.0. Rating: sitting `mixed-clips-2026-12-13`, on the phone by the owner.

| clip | shots | camera carried on (JOIN-CAM-2) | run time s | same person | sharp | joins | movement | keep |
|---|---|---|---|---|---|---|---|---|
| m1 (`adolin`) | 3 prompt | no motion take | 432 | Yes | Yes | Partly | Yes | Yes |
| m2 (`adolin`) | prompt, motion, prompt | yes | 942 | Yes | Yes | Partly | Yes | Yes |
| m3 (`jasnah`) | prompt, then 3 motion | no: `cannot_tell` at all 3 joins | 2010 | Yes | Yes | Yes | Yes | Yes |
| m4 (`jasnah`) | motion root, then prompt | no motion take after the root | 305 root + 252 | Yes | Yes | Partly | Yes | Yes |

**Result: 4 of 4 kept; joins "partly" in 3 of 4.** The prompt-only clip m1 was also "partly", so these four do not show
that mixing kinds causes it (inference). m4 was rated on an unsmoothed movie: the run logged "RIFE interpolation failed:
unknown interpolation error" (`qual\mix_run\run-1320.log`). One seed per shot, two characters; nothing is QUALIFIED.

## Not shown

Tests use fake backends and a fake RIFE. The run above does not show: the same join with and without the camera carried
on (`tools/qualification/join_camera/README.md`); the PC and phone controls on the GPU; a smoothed movie for a motion
root followed by a prompt take.
