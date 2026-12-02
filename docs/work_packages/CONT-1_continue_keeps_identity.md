# CONT-1: Continue clip keeps identity, anatomy and motion

Status: built on `claude/cont-1-6baded` (2026-12-02, owner approved the start). Standard class. Not run on a GPU.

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

The prompt replacement is the likely main cause of the identity drift; no GPU comparison has confirmed it. A
continuation also starts from one decoded last frame and has no other reference to the original picture (CONT-2, CONT-3).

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
- Unchanged: a new seed each time, the last-frame hand-off, smoothing, the Storyboard tab's own Continue.

## Limits

- Continuations already made with the typed words as their whole prompt have lost their scene. Continue from the
  original clip to get it back.
- A scene prompt composed with a motion phrase that was never recorded cannot be split; new words are added after it.
- Takes with helper LoRAs have run only against a fake ComfyUI.

## Tests

`tests/controller/test_cont_1_continue_keeps_identity.py`, `tests/gui_v2/test_v1_6_continue_panel.py`,
`tests/video/test_v1_6_warm_continuation.py` (the helper loaders in the dispatched graph).

## Follow-ups (not built)

- **CONT-2: a better hand-off frame.** Pick a sharp frame near the end instead of always the last one, and offer
  **Continue from this frame** (the phone has no frame picker).
- **CONT-3: continue through SVI.** The experimental workflow `wan22_i2v_a14b_svi` pads with the original picture as an
  identity reference. After LIMITS-AUDIT item 1 opens its sizes.
