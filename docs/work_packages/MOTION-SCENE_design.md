# MOTION-SCENE: save a finished scene as a row of movements and run it with another picture

Status: open

Experimental; nothing here has run on the GPU as one workflow.

A **motion scene** is a row of clips made from words, each re-made by Wan-Animate-2 from the original picture with the
word-made clip as its driver. The row of movements is saved and later run from another picture as one job.
**MOTION-SCENE-1** is the core and the PC screen, **-2** the phone, **-3** a picture per part (angle pictures).

## The saved record

`<Motion Library root>/motion_scenes.json`, owned by `src/video/motion_library/scenes.py`. A scene has an id, a name, a
creation time and two or more ordered parts. A part records:

| Field | Meaning |
|---|---|
| `sha256` | the driver clip, by content; the Motion Library says where the file is |
| `start_frame`, `frames`, `fps` | the window, in the clip's own frames and rate |
| `words` | the motion words the part was made from |
| `join_blend_frames` | dissolve at the join before this part (0: a hard cut) |

It stores no face crop, no source picture and no path. The driver clips do show whoever they were made with. The store
follows the library's rules: absolute folder outside a repository, complete atomic writes, a corrupt or newer file
refused and left alone, records it cannot read kept and written back. Saving copies each driver the library does not
have yet into its managed folder, so clearing old output does not break a scene. A clip already in the library stays as
it is, linked or managed. The first file is never moved, changed or deleted.

## What is reused

| Need | Existing code |
|---|---|
| Chained word-made clips, one job | `StoryboardSubmissionService.submit`, mode `sequential` |
| The picture the person comes from | `storyboard_original.py` |
| Even split, windows, joins, seeds | `whole_driver_plan.py`, `whole_driver_clip.py` |
| Line-up with the new picture | `prepare_driver_windows_lined_up` (one fit, on the first part) |
| One frozen plan, one queue row, resume | `build_sequence_njr`, the sequence ledger |

New: `src/video/motion_scene_plan.py` (parts to segments) and `src/controller/motion_scene_service.py`, which the PC and
the phone call. `whole_driver_clip.py` gains an optional driver clip and words per segment; without them its jobs are
unchanged. Part 1 runs the drive workflow the picker offers; later parts run its continuation, which carries one frame
and re-reads the picture. A part longer than one engine clip is split.

**Limits are not raised.** One job runs at most 12 segments and 972 generated frames, so eight parts of 121 frames. A
longer scene is refused with the number of parts that fits.

**A picture per part** is in the plan now (default: the job's picture). The continuation reads the one picture frozen for
the job, so a different one is refused until MOTION-SCENE-3 gives the frozen plan a picture per segment.

## Two ways to make a scene

**(a) Movement first (built).** All word-made clips run as one chained job. When the row is right, one Animate-2 job
goes over all parts from the original picture. A rejected movement costs no Animate-2 time, but each word-made clip
starts from the last frame of the one before, so the face can drift while the movement is made.

**(b) Face after every clip (not built).** Each clip is re-made before the next words, so the next clip starts from a
clean face. Every try costs an Animate-2 run. By hand it is a words take, a motion-driven take that follows it from the
same hand-off frame, then a Continue. Two things are missing for one click:

- the driver does not exist when the job is admitted, and a frozen plan names every driver by its hash;
- a motion-driven take cannot be the first one after a still picture (`AFTER_A_STILL`).

Neither way has been measured against the other.

## Where it is on the PC

The **Storyboard** tab: it already has the picture, the chained words and the finished takes, so it needs one toolbar
button and two on the picked end of a finished row, all opening one window. The Motion Library tab would need all three added.
The window shows parts, seconds of film and expected time before Queue, and asks for the experimental consent per job.

## On the phone (MOTION-SCENE-2)

`src/app/phone_control/motion_scenes.py` calls the service: the control `motion_scene_save` (a clip's row), the picture
action `motion_scene` (one job, after the phone's consent box) and the section `motion_scenes`. Making a scene from words
and saving picked library clips stay on the PC.

## Open questions

- (a) or (b)? A short GPU test settles it: one picture, three lines of words, both ways, two seeds. That is 12 word-made
  clips and 12 Animate-2 parts, about 18 + 84 to 120 minutes. Compare the face in the last clip, the joins and the clips
  thrown away.
- Should the saved words be used as they are for another person? They are now, and they may describe the first one.
- A Storyboard that starts from a StableNew clip counts it as part one; an outside clip is refused.
- When a take continues from an earlier frame, a part ends up to three frames before the next begins (lengths are 4n+1).
