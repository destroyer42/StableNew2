# CONT-5 run record

A screen, not product work. It asks: which of three ways to continue a CONT-3 parent clip keeps the person? Four cases
(`kaladin_full`, `jasnah_portrait`, `adolin_half`, `staff_bearer`) times three methods is 12 clips. Nothing becomes qualified from
it, and no method here brings a clip back to the original pose.

Owner approval (2026-12-12): our own custom node, in this test only; the 12 clips while the queue is empty or paused.

## The three methods

| Method | What runs | Clip | Dropped before rating |
| --- | --- | --- | --- |
| `bernini_hold` | Bernini-R, original as reference, our node holding the hand-off | 81 at 16 fps | first 5 |
| `motion` | `wan_animate2_drive_continue_i2v_v1@1.0.0`, original as reference, a driving clip | 121 at 24 fps | first 1 |
| `redraw` | Qwen edit of the hand-off's face, pasted back, then `wan22_i2v_a14b_4step_full_picture_v1@1.1.0` | 81 at 16 fps | first 1 |

`plan.json` holds the cases, prompts, seeds, settings, hashes, the per-case look at how far the hand-off face had already
drifted, the join rule and the pass marks. The plan digest covers it and the node file; `run` refuses any other digest.

Known limits of the methods: `motion` carries the original picture's own place in its reference, so the old place can persist.
`redraw` changes only an ellipse over the head; if the edit moved the head too far to line up, the frame is used unchanged and the
record says so.

## The node

`comfy_node/stablenew_hold_frames.py` patches a model so that after every prediction the held latent frames are the clean
hand-off latent. With flow sampling the held frames then follow `(1 - sigma) * clean + sigma * noise` through both halves with no
mask. `tests/tools/test_cont5_identity.py` shows this on CPU with ComfyUI 0.38.0's sampler maths. Holding a start frame is not
something Bernini-R was trained for.

It is loaded only by this harness's own ComfyUI, through a `custom_nodes` entry in a private copy of the model paths file. The
managed install and the live paths file are never written, so the owner's app never loads it.

## Running it

```
python -m tools.qualification.cont5_identity plan                  # plan, digest, graphs
python -m tools.qualification.cont5_identity check                 # inputs, models, driving clips, launch; no GPU
python -m tools.qualification.cont5_identity run --plan-digest D   # everything; resumable
python -m tools.qualification.cont5_identity join --keep --reason "..."   # or --drop
python -m tools.qualification.cont5_identity sitting --register    # blind phone sitting
python -m tools.qualification.cont5_identity read                  # the verdict, once every answer is in
```

The run folder is `~/qual/cont5`. ComfyUI is the harness's own, on port 8191. The queue is checked (read only) before every job;
with jobs waiting it stops its ComfyUI and waits. After the first two `bernini_hold` clips it measures the join and stops with
exit code 3 for a look at the stills, unless the measure already drops the method. Then run `join`, then `run` again.

## Pass marks, fixed beforehand

A method passes the screen with "95% or more" on at least 3 of its 4 clips, nothing under 85%, and join "Yes" on at least 3 of 4.
Four clips per method are a screen, not a qualification.
