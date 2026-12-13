# CONT-6: three Continues in a row, blind (a screen, not product work)

Plan and result: section 10 of
[CONT-4](../../../docs/work_packages/CONT-4_continue_returns_to_original_picture.md). The harness imports
[CONT-5's](../cont5_identity/README.md) graphs, redraw, runner, join and encode code; the frozen settings are `plan.json`.

## What runs

| Part | Clips | How |
|---|---|---|
| A: `today` | 4 chains of 3 hops | today's Continue from the hand-off frame |
| A: `redraw` | 4 chains of 3 hops | the hand-off face redrawn from the original picture, head pasted back, today's Continue |
| A: `bernini_hold` | 4 chains of 3 hops | Bernini-R setting B: original as reference, our node and source video hold the last 5 frames |
| B: motion | 2 clips | the Animate-2 continuation of a CONT-5 clip that ended in a new place, original as reference |

- The three methods of a picture share the three prompts and seeds. A hop continues its own method's previous hop, from
  the sharpest of its last 8 frames (the product's rule); each row records its parent's SHA-256, so a changed or missing
  parent stops the run or that chain, never starts from another clip.
- **Redraw** (fixed before the run): the head comes from a face detector (largest box, confidence 0.5 or more, grown 1.2)
  run on CPU. An edit that does not line up is retried once with a second seed, then the frame is used unchanged. The paste
  also searches scale and matches tone, which CONT-5's did not. It cannot change what the edit draws (beard, eyebrows).
- **Part B:** after the first motion clip the run stops. `look --stays` makes the second clip for the other picture;
  `look --returns` makes it for the same parent with the face-corrected hand-off frame as the reference.

## Commands

```powershell
python -m tools.qualification.cont6_three_in_a_row check
```

```powershell
python -m tools.qualification.cont6_three_in_a_row run --plan-digest <digest from `plan`>
```

Then `look --stays|--returns --reason "..."`, `run` again, `sitting --register`, and after rating `read`. `plan` lists the
jobs and prompts; `summary` shows what was made and corrected without judging it.

`run` uses its own ComfyUI on port 8191 with a private copy of the paths file, checks the app's queue before every job,
and can be started again after any stop. The run folder is `~/qual/cont6`; CONT-3's and CONT-5's folders are read only.

## Verdict (fixed before the run)

- **Passes:** "95% or more" on at least 3 of 4 clips, nothing under 85%, joins "Yes" on at least 3 of 4, movement "No" on
  none. **Better than today's:** higher on identity on at least 3 pictures and lower on none; a tie at the top is not better.
- A `redraw` clip counts only if the correction was used in at least 2 of its 3 hops.
- Part B is reported per clip. Nothing becomes QUALIFIED: four pictures, one seed each.

## Sittings

Two, because their third question differs: part A (4 items, one per picture, clips A to C) and part B. A rated clip is the
end of the parent (16 frames) and every hop up to where the next one starts, joined and encoded as CONT-5 did. Keys stay
in `keys_a` and `keys_b` until every answer is in.
