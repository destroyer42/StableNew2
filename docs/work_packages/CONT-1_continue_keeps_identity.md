# CONT-1: Continue clip keeps identity, anatomy and motion

Status: closed

Status: merged as PR #649 (`43345748`, 2026-12-02; owner approved the start). Standard class. **Checked on a GPU and
rated: no difference shown on identity, anatomy, motion or keep** (see *Check*).

## Symptom

The owner continued favourited clips with good motion, identity and anatomy from the phone. In the continuations the
identity and anatomy changed and the motion was less believable.

## Evidence

The 12 `continue_clip` jobs in the live job history since 2026-11-28, read only, each compared with its source clip.
Workflow, size, steps and frame size matched. All originals were prompt-only A14B or TI2V clips.

| Finding | What the code did |
|---|---|
| In 5 of 12 the continuation prompt shared almost nothing with the original (one went from 915 to 62 characters). | The phone used the typed words as the **whole** prompt (`site_phone_continue.py`), dropping subject, body, clothing and scene. |
| Continuations ran 81 frames where sources ran 49 or 121. | Ten of the 12 requests carried `duration_seconds` 5.0, which the PC honours; why the phone sent it was not established. In the PC, a take also took the **Storyboard's first clip's** length instead of its own, and the Make Video fallback took the engine's default. |
| Helper LoRAs were never carried (none of the 12 sources had one). | Nothing on the Continue path read them, and the builder refused helpers on any sequence. |
| Negatives matched in these jobs. | A blank negative inherited the Storyboard's, which differs from the clip's own after a take with its own negative. |
| No continuation recorded its motion phrase. | So a later continuation could not tell the scene from the motion words. |

The prompt replacement was taken to be the likely main cause of the identity drift; the *Check* below did not show
that. A continuation also starts from one decoded frame and has no other reference to the original picture (CONT-2,
CONT-3).

## Rule now

`src/controller/continue_clip.py` (desktop and phone):

- **Prompt:** the clip's scene prompt, with the new words **replacing only its motion phrase**
  (`compose_prompt` / `split_composed_prompt`). No words: the clip's prompt. A clip with no recorded motion phrase keeps
  its whole prompt and gets the words after it. The phrase is recorded (`motion_intent`, intent `continue_clip`), so a
  continuation of a continuation replaces it again.
- **Negative prompt:** the continued clip's own.
- **Length:** the continued clip's own (a take's last segment), moved to the engine's nearest legal count. A length the
  phone asks for, or the desktop's Length choice, wins.
- **Helper LoRAs:** the continued clip's pins and strengths, where the continuing workflow takes helpers; otherwise they
  are left out and the reason is shown. A Storyboard take may now carry helpers (`check_sequence_helpers`); other
  sequences are still refused. The storyboard file is unchanged: each Continue says its own helpers.
- **Make Video fallback** (engines that cannot make takes, phone): the same prompt rule, negative, length and, where its
  engine takes them, helpers.
- **Summary:** the composed prompt (a long one is shortened in the scene part), `Carried from this clip: …` and
  `Not carried: …`.
- **Desktop form:** Continue fills the negative prompt and helper rows from the clip; what happens next goes in
  **Motion words**. Editing the Prompt box still changes the scene: that is the operator's visible choice.
- Unchanged: a new seed each time, the last-frame hand-off, the Storyboard tab's own Continue.
- **Smoothing (CONT-SMOOTH, owner 2026-12-05):** a Continue smooths only the frames it made. The earlier part reuses
  the parent take's already-smoothed frames (same multiplier and rate, file present, recorded hash); otherwise the whole
  cut is smoothed. `assembly.smoothing_scope.path` says which. See `docs/Subsystems/Video/VIDEO_PIPELINE.md` (Continue
  smooths only what it made). Smoothing is still on by default.

## Limits

- Continuations already made with the typed words as their whole prompt have lost their scene. Continue from the
  original clip to get it back.
- A scene prompt composed with a motion phrase that was never recorded cannot be split; new words are added after it.
- Takes with helper LoRAs have run only against a fake ComfyUI.

## Check (CONT-CHECK, run 2026-12-02, owner rating unblinded 2026-12-03)

The owner approved a blind check ("Yes, run the blind check."). Five of the phone continuations whose typed words had
become the whole prompt were re-made under the new rule on `43345748`, from the same source clip with the same words,
seed and length (81 frames). The compile was the phone's (`compile_continuation`) on a private queue, storyboard copies
and output. Against each old record only the prompt and the take and sequence ids differed: same hand-off frame
(SHA-256), seed, workflow (`wan22_i2v_a14b_4step_full_picture_v1@1.1.0`), size, frame rate, negative and smoothing. The
run predates CONT-EDIT's hand-off choice, so both arms start from the last frame. All five jobs completed.

| Pair | Old job | Source clip | CONT-1 job | Scene prompt, characters (source → new) | Wall s | Whole-GPU VRAM peak MiB (of 12,282; 1,161 before) | Lowest free RAM GB |
|---|---|---|---|---|---|---|---|
| p01 | `b9e9bf28` | `5513b05f` | `e67c0bdb` | 1007 → 1061 | 147 | 11,032 | 12.1 |
| p02 | `3c40f08b` | `d9a0a23c` | `cb77d059` | 67 → 195 | 177 | 10,712 | 12.0 |
| p03 | `1bbae16b` | `038d16e8` | `048c5c51` | 171 → 255 | 147 | 10,872 | 12.0 |
| p04 | `f315d009` | `833614f7` | `deab8712` | 127 → 301 | 200 | 11,064 | 11.6 |
| p05 | `55ad161a` | `f0d9e633` | `f7338f27` | 915 → 979 | 174 | 9,656 | 11.9 |

**Sitting** `cont1-blind-pairs` (RG-170, kind pairs, rated on the phone): each clip is the last second of the source's
cut followed by the continuation (6 s at 32 fps), with the source clip's input picture as reference; sides randomised
per pair. Blinding is partial: the owner had seen the old clips before.

| Pair | Keeps the person's identity better | Better anatomy | More believable motion | The one to keep |
|---|---|---|---|---|
| p01 | Same | Same | Same | Same |
| p02 | Same | **Old** | **CONT-1** | Same |
| p03 | Same | Same | Same | Same |
| p04 | Same | Same | Same | Same |
| p05 | Same | Same | Same | Same |
| **Old / CONT-1 / Same** | 0 / 0 / 5 | 1 / 0 / 4 | 0 / 1 / 4 | 0 / 0 / 5 |

The sheet holds no notes. "Old" is the continuation whose prompt was only the typed words.

**Reading.** No pass rule was written before the sitting, so this is a description made after unblinding, not a
pre-registered verdict: **no difference shown.** 18 of the 20 answers are "Same", the other two fall in one pair and
point opposite ways, and neither arm was ever preferred to keep. That includes both pairs whose source had a long scene
prompt (p01, p05), where the two prompts differ most.

**Limits of the reading.** Five pairs, one seed each, one rater. Three sources had short scene prompts; for `833614f7`
the Storyboard's first clip had 1,061 characters and the source take 127, so that scene was apparently lost before it.
The answers are relative: "Same" does not say whether either clip keeps the person. The carried negative, length and
helpers were not tested (both arms had the same negative and length, and no helpers). Not a qualification.

**What it changes.** CONT-1's rule stays; its behaviour rests on the tests below. It is no longer presented as a fix
for the identity, anatomy or motion complaint.

Evidence off the repository: `%USERPROFILE%\qual\cont1-check\` (harness, `run\evidence.json`, and `sitting\` with the
filled `pairwise.csv`, `pairwise_key.json` and `pair_jobs.json`).

## Tests

`tests/controller/test_cont_1_continue_keeps_identity.py`, `tests/gui_v2/test_v1_6_continue_panel.py`,
`tests/video/test_v1_6_warm_continuation.py` (the helper loaders in the dispatched graph).

## Follow-ups

- **CONT-2: a better hand-off frame.** Built by [CONT-EDIT](CONT-EDIT_continue_sheet_design.md) (sharpest of the last
  frames, or a chosen one); not compared on a GPU.
- **CONT-3: continue through SVI (not built).** After LIMITS-AUDIT item 1 opens its sizes. The experimental workflow
  `wan22_i2v_a14b_svi` pads with segment 0's prepared source, and a Continue take's segment 0 is the hand-off frame
  itself, so as the code stands it would **not** pad with the original picture (read from the code, not run): CONT-3
  needs the original picture frozen as a separate reference input. The owner's blind ranking of SVI on three-segment
  clips put it last overall in all three, with ghosting, although first on "same person" in two
  ([SVI-TEST](SVI-TEST_long_clip_head_to_head.md) section 7). Any SVI run needs its own approval.
