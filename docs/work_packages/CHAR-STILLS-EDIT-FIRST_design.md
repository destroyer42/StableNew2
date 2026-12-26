# CHAR-STILLS-EDIT-FIRST: character stills come from the edit model first (design)

Status: open

Design of 2026-12-26, written from `origin/main` `d0b57de3a`. Design only: no code, no GPU run, no changed default.
It amends [CHAR-TRAIN-WALKTHROUGH](CHAR-TRAIN-WALKTHROUGH_design.md) steps 4, 5 and 8 and replaces nothing else there.

Labels: **measured** = rated or timed, source named; **read** = seen in the code at that commit; **guess** = not tested.

## 0. Summary

1. **Most of this row is already built.** The angle and training pictures are made only by edits today (read). No SDXL
   picture and no LoRA is involved.
2. **What is written down now:** training stills never come from SDXL. The three SDXL routes leave step 4's tool table.
3. **What is still wrong:** a picture's start picture is dealt out in turn, so a front view can start from a side view.
   The start should match the head angle (CSE-1).
4. **What is missing:** a second editor when one kind of picture keeps failing (CSE-2), and a way to use the character
   without training a LoRA at all (CSE-3, the owner's choice, section 6).
5. **The test after training gets the edit as its rival.** A LoRA that does not hold the person as well as an edit is
   kept, but the coach says to use the edit.

## 1. Evidence

| Finding | Label | Source and limit |
|---|---|---|
| Edited stills 12 of 12 "same person", SDXL LoRA arms 8 of 12 | Measured, 22 Dec | The roadmap row, from LORA-ID-10. The edit there was **Qwen**. The raw record is on the PC, not in this repository, and was not opened for this design. Not known here: whether 8 of 12 is one arm or several together, which cases, how many characters |
| Klein edit 24 of 24 "same person", Qwen edit 23 of 24; middle time 3.3 s and 11.0 s | Measured, 24 Dec | EDIT-TOOL-COMPARE (roadmap, closed row QWEN-EDIT-APP); planned on two characters. The answers by kind of change are not in the repository |
| Qwen edit 12 of 12, InstantID 12 of 12, Klein with a pose picture 10 of 12, Klein on Forge 9 of 12 | Measured, 11 Dec | [IDENT-SCREEN](IDENT-SCREEN_qwen_klein_identity_screen.md) section 9a. Three characters, one seed |
| Edits often miss a change of distance | Reported, no count here | The coach text and rating text (`coaching.py`, `training_pictures.py`) |
| The app's own angle set and first batch of 25 | **Not run** | Rows CTW-3-LIVE and CHAR-TRAIN-3B-LIVE |

**How strong is 12 against 8?** If those are two groups of 12 independent pictures, a gap this large would come up by chance
about 1 time in 20 in that direction (Fisher's exact test, one-sided 0.047, two-sided 0.093). That is a good lead, not
proof, and it judges the LoRA that was trained, not every LoRA. It is enough here because the edit route is also faster
to start (no training) and is already the built one.

**Which editor?** The row's 12 of 12 was Qwen, but Klein stays the default: the later direct comparison is level on "same
person", Klein takes about a third of the time, and it is the owner's decision 9 of 23 December. For 100 pictures that is
about 6 minutes against 18, worked out from the middle times, without loading.

## 2. What exists (read)

| Part | State |
|---|---|
| Step 3, angles | 14 Klein edits from the front reference. Qwen is offered only when **every** angle was rejected (`angle_rows.actions`) |
| Step 4, training pictures | Klein edits for every row (`TrainingPictures.make_plan`). A row stores its own `tool` and `picture_jobs.BUILDERS` has Qwen, but no screen offers it |
| Start picture of a row | `references[index % len(references)]` (`dataset/plan.py`; the top-up in `picture_set.py` does the same). It ignores the head angle asked for |
| Source of the starts | Approved angles when there are any, else the references, never both (`TrainingPictures._sources`). The angles are edits, so each training picture is then an edit of an edit |
| A picture of the character for use | No action on the Characters page. The owner can find a picture and use Edit prompt on it by hand |

## 3. The rule

1. **Every angle and training picture is an edit** of an approved picture of the character. Klein first, Qwen second.
2. **No SDXL picture enters the training set by itself.** Taken out of step 4: SDXL with a face reference, img2img at low
   denoise, and the face pass. The first lost to the editors as a route for reference packs (REFPACK-PILOT-3, 19 Dec). The other two
   redraw with an SDXL checkpoint: without the character's LoRA the face pass pulls the face to the checkpoint's own
   (`adetailer_character_lora.py`), and before training there is no LoRA. Low-denoise img2img is left out for the same
   reason; it was not tested here (guess).
3. **An edit starts from the nearest approved picture**, and from an original reference where one fits (section 4).
4. **The LoRA is the second route.** It is for what edits cannot do, and it has to show that (section 5).

A face too small in a body shot is answered by what is built: "face off" steers later body pictures to three-quarter length.

## 4. Steps 3 to 5: better edits

### CSE-1. Start from the picture that already looks that way

| Head angle asked for | Start picture, first that exists |
|---|---|
| Front | The reference pictures in turn, front picture first, at most 4 |
| Three-quarter, left or right | The approved three-quarter view of that side; the front picture |
| Side, left or right | The approved side view of that side; the three-quarter view of that side; the front picture |

- Front rows are 55% of a plan, so more than half of the set becomes a first edit, not an edit of an edit.
- "Slightly up" and "slightly down" stay approved views and still count for step 3, but no row starts from them.
- Never mirror a picture to get the other side: hair partings and marks change sides.
- The plan stores which angle each start is (`angle`, optional). The plan of a run that exists is not changed, and its top-ups
  keep today's order, because its starts have no angle. New plans only.
- Screens: the plan line says "Front pictures start from your reference pictures, the others from your approved angles."
- That this keeps the person better is a **guess** until trial T3. It costs no extra picture.

### CSE-2. The other editor, for one kind of picture

- Offered as a second button, never automatic. Klein's button stays first.
- **Training pictures:** when a framing (close-up, waist-up, body) has at least 6 answers from one editor and at most half
  were kept, "Make the missing ones" gets a twin: "Make the missing body pictures with Qwen edit (8), slower". It queues
  only that framing. Rows, batches of 25, rating and refusal of a stale button work as they do now.
- **Angles:** when an angle still has no approved picture after "Make 4 more", the same button is offered with the other
  editor. Today that needs every angle to fail.
- The set shows kept and rejected per editor, so the owner's own answers say which editor suits this character.
- A missing Qwen file is named before queueing, as the Qwen edit does already.
- 6 answers and one half are **guesses**. T0 may show that a kind of change always wants Qwen; then the button comes first there.

## 5. Step 8: the edit is the LoRA's rival

This goes into CHAR-TRAIN-7. It is not a package of its own.

1. The grid (4 checkpoints, 3 strengths, 4 prompts, one row without the LoRA) picks the best checkpoint and strength, as designed.
2. New: 6 new prompts, each made once with that LoRA and once as an edit by CSE-1's rule. Blind in To Rate: "Same person?"
   and "Did what was asked?" for each picture, then which one the owner would keep.
3. **The coach's line** (a warning only, nothing is blocked):

| Result | What the coach says |
|---|---|
| LoRA same person in at least 5 of 6, and at most one fewer than the edit | "This LoRA holds the person. Use it in packs." |
| Fewer | "An edit holds this person better. Use Make a picture, or improve the LoRA." and the fix table |
| Edit fails 2 or more prompts that the LoRA did right | "Use the LoRA for these", with the prompts named |

Six pairs is the standing size of a rating set. It can show a clear failure; it cannot prove that one route is better.

What a LoRA may still be better at: many different pictures from a pack, strong pose or camera changes, and other SDXL
styles. All three are guesses until this test runs.

## 6. The owner's choice: use the character without training

**CSE-3, "Make a picture".** A button on the character, on PC and phone, from the end of step 2:

- Choose distance, head angle, outfit, place and light (the plan's lists, or own words), 1 to 4 pictures, Klein or Qwen.
- Words and start picture come from the same code as the training pictures, so the edit is the tested kind.
- Each picture is an ordinary Review edit job through `JobService`. It lands in the normal library and is kept or deleted
  like any other. It is **not** a training picture and changes no step.
- The coach says after step 3: "You can already make pictures of this character. Train a LoRA when you want it in packs."
- Not in it: a setting picture, two people, clips (CLIP-QWEN-EDIT-ROUTE), or a LoRA.

| Option | Gain | Cost |
|---|---|---|
| **A. Button first, then the trainer (recommended)** | The better-rated route is usable at once; CHAR-TRAIN-6 follows | One M package before the trainer |
| B. Edits for training pictures only | Least work; CSE-1 and CSE-2 only | No use of a character until a LoRA is trained |
| C. Button, and park the trainer | Saves the two largest packages for now | No LoRA for packs; goes back on the plan of 23 December |

Answer: **open**. CSE-1, CSE-2 and section 5 are the same under all three.

## 7. Packages

Sizes as in the walkthrough: S under 300 lines with tests, M 300 to 800.

| Id | Outcome | Waits on | Size |
|---|---|---|---|
| CSE-1 | Start picture by head angle in new plans and their top-ups | - | S |
| CSE-2 | The other editor for one framing or one angle, both screens; counts per editor | CSE-1 (same files) | M |
| CSE-3 | "Make a picture" on both screens | Section 6; CSE-1 | M |
| in CHAR-TRAIN-7 | The edit as the LoRA's rival | CHAR-TRAIN-6 | part |

Architecture: unchanged. All jobs are Review edits on the one path. No new queue, runner, record kind or model file.

Tests, with a fake backend:

- CSE-1: each angle gets its start by the table, with all, some and no views; same spec and seed give the same plan; an old
  plan and its top-ups stay byte-equal.
- CSE-2: not offered at 5 answers or above half; queues only the framing named; a stale press queues nothing; both screens equal.
- CSE-3: refused before both confirmations; the job names the character; no step run changes.

## 8. What needs the PC

| # | Trial | Jobs | Decides |
|---|---|---|---|
| T0 | No GPU: read the LORA-ID-10 record and the EDIT-TOOL-COMPARE answers by kind of change | 0 | The open points of section 1; whether Qwen goes first for distance or side views |
| T1 | CTW-3-LIVE, an existing row | 14 | Whether Klein turns the head as asked |
| T2 | CHAR-TRAIN-3B-LIVE, an existing row | 25 | The keep rate for each framing |
| T3 | Start picture: 12 plan rows (4 front, 4 three-quarter, 4 side) over two characters, today's start against CSE-1's, same seed and words, blind | 24 Klein edits, about 80 s of edit time plus loading | CSE-1 |

**T3's rule, fixed before the run:** CSE-1 stays if it has at least as many "same person" and at least as many "head angle as
asked" as today's start, and is preferred in more pairs than it loses. If today's start scores 12 of 12 on both, the verdict
is "not shown": CSE-1 may stay, since it costs nothing, but no gain is claimed.

T0 comes first and is free. T1 before T3, because T3 needs approved angles. CSE-1 can be built before T3; it is small and
only new plans use it. No trial changes a default.

## 9. Not checked

- The PC records named in T0.
- Whether an edit of an edit really drifts. No test here compared the two.
- Whether a LoRA trained only on edited pictures copies the editor's look. Step 8's question "What is still wrong?" would show it.
