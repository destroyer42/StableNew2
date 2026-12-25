# Camera control on Wan 2.2 (VIDEO-11 with CAMERA-WORDS-A14B)

A pilot harness, not product work: it changes no default and adds no camera button. It extends the frozen plan
`docs/work_packages/CAM-343_camera_control_evaluation.md`.

## Arms

| Arm | What it is | Clips |
|---|---|---|
| `fun` | Fun-Camera A14B fp8, lightx2v v1 pair, core `WanCameraEmbedding` / `WanCameraImageToVideo` | 4 moves x 2 pictures, plus speed 0.5 and 2.0 |
| `uni3c` | The app's plain A14B graph plus the core `ModelPatchLoader` / `WanUni3CControlnetApply` on the high-noise model | 4 moves x 2 pictures, plus orbit and low angle on picture one |
| `words` | The app's plain A14B graph, the camera written in the prompt | 4 moves x 2 pictures, plus three wordings each of low angle, orbit and a new place on picture one |

37 clips of 81 frames at 16 fps, after one discarded warm-up. Arms take turns; one picture and move share a seed.

## Choices beyond the frozen plan

- Uni3C needs a guide video. `guide.py` makes it from the installed Depth Anything V2 small model (CPU) and a point
  render of the start picture under the asked camera move; unseen areas are black.
- Uni3C is applied to the high-noise expert only, where the layout is decided (`plan["uni3c"]["experts"]`).
- Its file is read from `model_patches` through a section appended to the harness's private copy of the model path
  config; the live config is not changed.
- A new place can only be asked for in words.

## Use

See the module docstring of `__main__.py`. Pause and close the app before `run`; run `--canary` first and read the
estimate. `score` reads each wording of a move on its own under `wordings`; scoring an earlier sitting again adds it.
The pass rule in `score` is CAM-343's: a move passes when right on both pictures, at least as right as words,
and at most 0.5 below words overall; a tool passes when two of the four moves do.
