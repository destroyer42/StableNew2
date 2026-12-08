# CONT-EDIT: the Continue sheet edits all the prompts and picks the hand-off frame

Status: open

Status: design written 2026-12-02; built on `claude/cont-edit-844e03` with the recommended defaults. Not run on a GPU,
not deployed, not tried on a phone. Builds on [CONT-1](CONT-1_continue_keeps_identity.md) and folds in its follow-up
CONT-2.

Execution class: Standard. Model recommendation: Claude Code Sonnet 5.5 High; Codex GPT-6.1 Sol High.

## 1. The owner's request (2026-12-02)

> In the current "continue" workflow, the whole positive and negative prompt aren't exposed for editing, only the motion
> portion of the prompt. They need to be presented and editable as continuation options, in addition to the motion
> prompt (motion prompt screen space and lines need to be increased so it's all visible, because scrolling helps see
> anything that might get driven lower on the screen).

and: "see if we can get the Cont-2 folded into the Continue one".

## 2. What exists

| Part | Today |
|---|---|
| Phone sheet (`static/features/clips/sheets.js` `continueSheet`) | One 200-character line "what happens next" and Length chips. |
| PC compile (`src/app/site_phone_continue.py`) | CONT-1: scene prompt kept, typed words replace the motion phrase; the clip's negative, length and helpers. |
| Facade (`src/controller/continue_clip.py`) | `continue_clip(..., frame_index=None)`; `None` is the last frame. A take's cut is the parent's frames up to the hand-off, so the tail is already dropped when an earlier frame is chosen. |
| Desktop form (`video_workflow_continue_v2.py`) | Fills Prompt (scene), Motion words and Avoid (under the collapsed Advanced fold) and a frame slider that starts on the last frame. |
| Prompt pre-fill on the wire | `prompt_edit` already sends a descriptor set in `receipt.settings` with `value` and `cut` members (no schema change). |

## 3. Behaviour

### 3.1 The phone sheet

From top to bottom, in the sheet that already opens in place (it scrolls):

1. **Motion** (what happens next): a multi-line box that grows with its text, at most 1,000 characters, with a counter.
2. **Scene prompt**: multi-line, grows, at most 4,000.
3. **Negative prompt**: multi-line, grows, at most 4,000.
4. **Start from**: chips **Sharpest near end** (default) · **Last frame** · **This frame (3.2 s)**, and a small picture of
   "this frame".
5. Length chips, then the form tools (Recipes, Save as recipe, Motion ideas) and **Ask the PC**.

On opening, the phone sends an ordinary untouched `prepare`. The PC's answer carries the clip's scene, negative and
motion, which fill the boxes; a box the owner already typed in is never overwritten. Until the answer arrives the motion
box works alone. A box left as it was filled sends nothing, so the clip's own full text is kept byte for byte.

- **Empty scene or negative:** the clip's own. **Emptied motion** (it was filled, now blank): no motion words.
- A prompt longer than the phone may send is shown cut and read-only, with the reason; leaving it keeps all of it.

### 3.2 "This frame"

The phone pauses the clip when Continue clip is tapped and remembers the presentation time of the frame on screen
(`requestVideoFrameCallback` `mediaTime` where the browser gave one, else `currentTime`). The chip is offered when that
time is known and greater than 0. The PC maps it to a native frame: `floor(t * fps + 0.01)`, clamped to the cut. A
smoothed clip's in-between maps to the generated frame before it. A trimmed clip adds its trim start. A **looped** clip
cannot be placed: "this frame" is refused with that reason (the other two still work).

### 3.3 Sharpest of the last N

`N = 8` (`HANDOFF_WINDOW`). Sharpness is the variance of the 4-neighbour Laplacian of the 8-bit luminance
(Pillow and numpy; no new dependency). The highest wins; a tie goes to the later frame. Deterministic for fixed files.
The chosen frame is the lead-in's last frame, so the frames after it are not in the joined video.

If the frames cannot be read at prepare time (no FFmpeg, a missing file), sharpest and last fall back to the last frame
without a number and the summary says so; "this frame" refuses.

Preparing still writes and queues nothing: a clip not yet in a Storyboard is read into a temporary folder that is
removed. A clip with no recorded frames is decoded for that, once at prepare and once at confirm.

### 3.4 The summary and provenance

- First line: `Continues from frame 79 of 81 (sharpest of the last 8; 2 later frames left out), in its Storyboard.`
  The fallback (engines without takes) says `Makes a new clip from frame 79 of 81 …`.
- Changed prompts and the frame choice are listed as `changes`.
- Provenance: the take's `handoff_index` (as before) and a new NJR metadata record
  `continue_handoff {schema: stablenew.continue_handoff.v1, pick: sharpest|last|at, index (0-based), frame_count,
  window}` on Storyboard takes. `phone_control` records the changed settings as for any action. Replay keeps both.
- The frame and its hash are part of the summary identity: a different pick at confirm is `summary_changed`.

### 3.5 Desktop

The V1-6 form shows the same three fields: Continue opens the Advanced fold, so **Prompt** (scene), **Motion words**
and **Avoid** are all visible. The frame slider starts on the sharpest of the last 8, labelled so; moving it chooses
any frame, as before. The Storyboard tab's own Continue is unchanged.

## 4. Wire contract

No schema change and no new gateway feature: every member already exists.

**Settings of `continue_clip`** (set version stays 1: keys are only added, none removed or changed in meaning):

| Key | Kind | Meaning |
|---|---|---|
| `prompt` | text, ≤ 4,000 | Scene prompt. Absent or empty: the clip's own. |
| `negative` | text, ≤ 4,000 | Negative prompt. Absent or empty: the clip's own. |
| `motion` | text, ≤ 1,000 | Motion words. Absent: `params.text` if given, else the clip's own. Empty: none. |
| `frame` | choice `sharpest` / `last` / `at` | Hand-off. Absent: `sharpest`. |
| `frame_s` | number, 0 to 3,600 s | With `frame: at`: the presentation time seen. |
| `duration_seconds` | number | As before. |

**Pre-fill.** A `continue_clip` prepare's `receipt.settings` is that set, with `value` on `prompt`, `negative` and
`motion`, `cut: true` where only the start fits, and drive or share paths reduced to their last part. Words equal to
what was sent as `value` count as unchanged. A `prompt_required` refusal carries the set too.

**Text stays one line:** the PC joins lines with spaces, as for every phone prompt; the boxes only wrap.

**Compatibility.** The page shows the new fields only when the PC's answer carries `prompt`. With an older PC the sheet
is the old one (motion sent as `params.text`, ≤ 200). An older page against a new PC sends what it always did and gets
the new default hand-off. `params.text` stays accepted.

**Motion record.** `motion_intent.motion_phrase` is now bounded at 1,000 (`MOTION_RECORD_MAX`) so a long continuation
phrase can still be split off next time. Other motion-word inputs keep their 300.

## 5. Files

| Area | Change |
|---|---|
| `src/video/handoff_frame.py` (new) | Sharpness, time to frame, the choice and its record. CLIP-REVIEW CR-4 and PHONE-MOTION may reuse it. |
| `src/video/storyboard_root.py` | Read a clip's frames into a given folder without publishing a root. |
| `src/controller/continue_clip.py` | `choose_handoff`; clip fps and trim/loop facts. |
| `src/controller/storyboard_submission_service.py` | `ContinueRequest.handoff` stamped on the built NJR. |
| `src/app/site_phone_continue.py`, `phone_control/continue_sets.py` (new), `clips.py` | Settings, pre-fill, summary. |
| `src/gui/views/video_workflow_continue_v2.py` | Default frame, label, Advanced open. |
| `static/features/clips/continue.js` (new), `sheets.js` | The sheet. |

Controller Surface Assessment: `storyboard_submission_service.py` is near the 600-line new-controller limit; it gains
only the field and one call. The rules live in `src/video/` and `continue_clip.py`. No new controller, no Tk there.

## 6. Tests and validation plan

Unit: sharpness choice, tie, window shorter than 8, time mapping (16, 24, smoothed 32), loop refusal, trim offset.
Contract: prefill values, unchanged sends nothing, edited scene/negative/motion reach the take, emptied motion, `at`,
provenance record, summary identity, fallback engine, params.text compatibility. GUI: slider default and Advanced open.
Phone e2e: pre-fill, growth, chips, the request shape, older PC. Late gate: `run_pr_gate.py --parity` and
`generate_code_map.py --check`.

## 7. Open owner decisions (built with the recommendation)

| OD | Question | Recommendation (built) |
|---|---|---|
| OD-E1 | Default hand-off | **Sharpest of the last 8**, phone and desktop. Change: `DEFAULT_PICK`. |
| OD-E2 | Window size | **8 frames** (0.5 s at 16 fps). Change: `HANDOFF_WINDOW`. |
| OD-E3 | Can the phone ask for no negative prompt at all? | **No:** an empty box keeps the clip's own, as on the desktop. |
| OD-E4 | Motion box cap | **1,000 characters.** Change: `CONTINUE_MOTION_MAX` (≤ `MOTION_RECORD_MAX`). |
| OD-E5 | Open the read on sheet open (one extra PC request) or behind a button | **On open.** |
| OD-E6 | A multi-line Motion words box on the desktop | **Not now:** the field is shared by every task; separate change if wanted. |

## 8. Not covered

- Whether a sharper hand-off improves identity or motion: needs a GPU comparison and the owner's rating.
- Frame accuracy of "this frame" on the real phone.
- Helper choice on the Continue sheet: [RECIPES-2](RECIPES-2_phone_recipe_editor_design.md) adds it.
- CONT-3 (continue through SVI) is unchanged.
