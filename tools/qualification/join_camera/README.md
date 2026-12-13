# JOIN-CAM: the camera at a join into a motion-driven clip

Six existing joins (parents and clips of `cont5_identity`, `cont6_three_in_a_row`), CPU only. Code:
`src/video/join_camera.py`. The owner watched b1 and b2 and prefers the treated side in both. Nothing is qualified.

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

## Wired in (JOIN-CAM-2)

`src/video/join_camera_step.py`, called by `VideoSequenceExecutor._run_all` before a segment is recorded and before any
frame-rate conversion. Only for a segment whose plan has `camera_join` (motion-driven Storyboard takes; older plans,
prompt takes, two-shot and whole-driver clips never do). The moved PNGs (`sequence/camera_join/seg_XX`) are the segment's
frames and final frame, so the cut, the movie and child takes show them; the segment's own MP4 stays untreated. The plan,
or `failed` with the reason, is in the ledger's `processing["camera_join"]`; a failure never fails the clip.

Cost: 5 to 5.5 s per 121 frames at 480x832. Sharpness (Laplacian) after one, two and three treated takes in a row, made-up
pictures: 72, 57, 47% at 48 px/s; 65, 46, 34% at 96 px/s.

## Not shown

Playback of a new clip with it on; real landscape or 16 to 24 fps joins (made-up pictures only); how three treated takes
look; a camera that pulls back (refused: it would enlarge the first frame); whether a prompt could move the driven
clip's camera. Trust limits and the floor are chosen from these six joins, not validated on others.
