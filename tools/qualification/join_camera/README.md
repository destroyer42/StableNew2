# JOIN-CAM: the camera at a join into a motion-driven clip

Six existing joins (parents and clips of `cont5_identity`, `cont6_three_in_a_row`), CPU only. Code:
`src/video/join_camera.py`, not imported by anything yet. Nothing here is qualified; the owner has not watched it.

## Method

Corners in the two side strips (middle 60% of the width excluded, for the person) are tracked forwards and back, and a
shift, zoom and roll is fitted with outliers voted out; the run's value is the median per second. On synthetic
movement with a moving person patch it was within 0.3 px/s, 0.06 %/s zoom and 0.04 deg/s roll.

## Measured (1 s each side; px/s, px/s, %/s, deg/s of picture content)

| Join | Before: pan, tilt, zoom, roll | After | Outcome (decided on 0.5 s each side) |
|---|---|---|---|
| kaladin | 11, 7, 1.4, 0.0 | 3, -4, -0.8, -0.3 (wobbles) | cannot tell |
| jasnah portrait | 6, 2, -0.3, 0.2 | -2, 0, 0.4, 0.0 | jump 11; carrying gains under 8 |
| adolin half | 3, 4, 1.4, 0.4 | 5, -12, 1.2, -0.2 (bobs) | cannot tell |
| staff bearer | 3, -6, 2.9, 0.8 (weak) | 5, -10, -0.4, -0.1 (bobs) | cannot tell |
| adolin b1 | 151, -7, 14.5, 3.8 (3D scene) | 0, 0, 0, 0 | carry |
| jasnah b2 | 39, 2, 11.1, 0.1 | 0, 0, -0.1, 0.0 | carry |

So only b1 and b2 stop dead. The other motion clips' backgrounds move by themselves or had little to lose. Jump is the
RMS speed difference of picture points; 8 px/s is the chosen floor.

## Recommendation: carry the movement on

The new clip is moved and enlarged so the parent's movement continues and slows to a stop. The first frame is
unchanged; enlargement is capped at 1.10, so fast movement is carried only partly.

| Join | Carried, over | Jump: today, then treated (first 0.25 s / 0.5 s) | Area kept | Sharpness kept |
|---|---|---|---|---|
| b1 | 52%, 0.65 s | 113, then 65 / 71 | 83% | 70% (Laplacian) |
| b2 | 100%, 1.0 s | 45, then 6 / 12 | 88% | 87% |

In stills both look natural; b1 crops raised hands a little more. Videos: `C:\Users\rob\qual\join_camera\`.

Dropped:

- **Start from an earlier, slower parent frame** (within the hand-off's last 8, so little action is lost): b1's current
  frame is already the slowest; b2 gains 8 px/s at best. It would also need a newly generated clip.
- **Slow the parent's end** (not rendered): retiming halts the person too, moving the stop earlier; steadying the camera
  instead means enlarging an already approved take.

## Wiring in (not done)

`VideoSequenceExecutor._run_all` (`src/pipeline/video_sequence_executor.py`), after `collect_segment_artifacts` and
before `_record`, for a driven segment following another: `measure_join(previous cut frames, their fps,
frames[overlap:], segment fps)`, `plan_treatment`, `apply_treatment`. The treated PNGs must become the segment's frames
**and** its final frame: the cut manifest is built from them, so treating only in `_assemble_movie` would miss the tab's
viewer and child takes. Freeze an on/off switch in the segment plan and record the returned plan in the segment's
`processing["camera_join"]`. The segment's own MP4 stays untreated.

Cost per 120-frame clip at 480x832, 4 threads: about 1 s to plan, 2 s to apply, 3 s to read and write PNGs.

## Not shown

Playback judgement by a person; other sizes or landscape; a parent raised 16 to 24 fps by RIFE or nearest frames;
quality after several takes continue from treated (softer) frames; a camera that pulls back (refused: the first frame
would have to be enlarged); whether prompting the driven clip could move its camera. Trust limits and the floor are
chosen from these six joins, not validated on others.
