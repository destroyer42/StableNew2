# CLIP-REVIEW: reviewing finished clips on the phone (design)

Status: closed

Status: design accepted; CR-1 and CR-2 built (REVIEW_GATEWAY section 46); CR-4 built (section 47); CR-3 built (section 48); CR-5 built (LEARNING section 3.22: digest findings and What You Keep Clips view).
Written by Claude Code, Sonnet 5.5, from the repository on 2026-11-30 (branch base `51624274`). Nothing was run
against the app, ComfyUI or the GPU. One model wrote it; section 10 is self-critique, not an independent review.

## 0. Summary

- **Most of the parts exist.** The phone already keeps and deletes clips, has clip reason chips, has the Continue,
  Storyboard, Harvest motion, Rate, Gallery and Later lanes, archives a Delete reversibly, queues Continue clip and
  Again with changes through the canonical path, and compares a variant batch. What is missing: **ratings by
  category**, **best of group**, **one clip screen** where rating and disposition happen together, a **Make again**
  lane and a **Use a frame** disposition.
- **One tap per category, no stars.** Four chips under the clip, each unset, good or bad (the action: yes, partly,
  no). All optional. A plain keep is still one swipe.
- **One record per clip.** The ratings travel inside the ordinary Keep or Delete decision, so there is no new outbox
  kind, queue or store. The PC appends a second, video-only Learning row for the ratings.
- **Not blind, so low weight.** Clip review is observational video evidence: shown as counts, never controlled, never
  a default.

## 1. What exists today

| Capability | Where |
|---|---|
| Keep, Favorite, Delete on a clip; 8 s Undo | `docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md` section 3 |
| Delete moves the file to `<output root>/_archive/`; Restore moves it back; nothing is erased | `src/review/archive.py`; `src/app/review_gateway_apply.py` `_discard`, `_keep` |
| Clip Delete reasons (bad motion, jitter, identity drift, frozen and more) and Keep reasons | `src/review/review_lists.py` |
| Lanes for clips: Continue, Storyboard, Harvest motion, Rate, Gallery, Later, Finished | `review_lists.py`; `docs/work_packages/REVIEW-LANES_triage_chips_and_lanes.md` section 3.5 |
| Make Video, Continue clip, Again with changes, 2 to 4 variants as one named batch | `src/app/phone_control/clips.py`, `clip_assembly.py`; REVIEW_GATEWAY section 18 |
| Variant compare, side by side or flip, Keep or Delete each | `services/review_gateway/.../static/features/clips/variants.js` |
| Every Keep uploads the original to Immich after 60 s | REVIEW_GATEWAY section 5 |
| Blind rating sittings (pairs, scores, ranking, choice) | RG-170; `src/video/video_eval_rating_task.py` |
| Desktop video quality rubric, for Video Workflow **experiments** only | `src/learning/video_quality_review.py` |
| Last frame of a clip job (recorded PNG, else decoded), Tk-free | `src/video/storyboard_root.py` `clip_last_frame`; used by the phone's Continue fallback |
| Clip keep counts by engine and workflow, no significance rule | `src/learning/decision_rates.py`; Learning digest class `video` |

## 2. Goals and non-goals

**Goals.** Judge a finished clip, or a group of variants, in a few taps on the phone; record why it is good or bad
by category; say what happens to it next; let that evidence be visible in Learning.

**Non-goals.** No automatic default, recommendation or deletion. No editing of a media file. No new queue, runner,
history or compiler. No blind mode (that is a rating sitting). No desktop rating screen. No AI judging.

## 3. Phone flow

### 3.1 Entry

- Review home gets one button, **Review clips (N)**: the undecided clips, newest group of activity first, variants
  together. It is the ordinary review stream filtered to videos, so there is no second inbox.
- A clip reached from the normal stream, a run grid or a lane opens the same clip screen (OD-C6). There is then one
  way to decide a clip.

### 3.2 One clip

```
┌──────────────────────────────────┐  header (3rem), PC line
│ ‹  Clips 3/17            ⋯ More  │
├──────────────────────────────────┤
│                                  │
│                                  │
│          clip, looping,          │  at least 75% of the height
│          muted, tap = pause      │  under the header
│                                  │
│                                  │
├──────────────────────────────────┤
│ [Motion ·][Action ·][Prompt ·][Same person ·]   row 1: ratings
│ [Continue][Again][Frame][Harvest][Later]  →     row 2: keep and then…
├──────────────────────────────────┤
│   [ Delete ]   [ ★ ]   [ Keep ]  │
└──────────────────────────────────┘
```

- **Row 1, ratings.** Tap a chip to cycle: unset `·`, good `✓`, bad `✗`. **Action** (did the asked-for action
  happen) cycles unset, yes, partly, no. Nothing is required and nothing is preselected.
  - **Same person** is shown only for a clip made from a source image. It reads "identity kept" against that image.
  - **More** shows the source image, the motion words and prompt (what **Action** and **Prompt** are judged against),
    and the settings.
- **Bottom row.** Swipe left or **Delete**; swipe right or **Keep** (lane Gallery, as today); **★** or swipe up for a
  favourite. These end the clip and move on.
- **Row 2, keep and then.** Each chip is a Keep into that lane and moves on:
  **Continue**, **Again**, **Frame**, **Harvest**, **Later**. Storyboard, Rate and album choice are under **⋯**.
- **Reasons are not asked twice.** On Delete, a `✗` already given becomes the matching reason (section 5.3). The
  existing reason row appears only after a Delete with no `✗`, in the same two-row band, and can be ignored.
- **Undo** is the existing 8 s strip. It takes back the decision and its ratings together.

Typical cost: one swipe for an obvious clip; two or three taps for a rated one.

### 3.3 A variant group

```
┌──────────────────────────────────┐
│ ‹  Group 1/4 · 3 variants  ⋯     │
├──────────────────────────────────┤
│                                  │
│    variant 2 (flip view), or     │  at least 75%
│    side by side, synced loop     │
│                                  │
├──────────────────────────────────┤
│ [Motion ✓][Action ·][Prompt ·][Same person ✗]   ratings of the shown variant
│ [1 ✓][2 ●][3]  Seed 41   [⇆][★ Best][Then ▾]    members, view, best
├──────────────────────────────────┤
│  [ Delete ]  [ Keep ]  [ Best, delete rest ]    │
└──────────────────────────────────┘
```

- One clip is "shown"; the chips and **Delete** / **Keep** act on it. Tap a number to show another; the videos stay
  at the same time position, so flipping compares the same moment.
- **⇆** switches between flip and side by side (two across, or stacked for landscape clips). In side by side a tap
  selects a clip.
- **★ Best** marks the shown clip as best of the group. It is a mark, not a decision, and at most one per group.
- **Best, delete rest** keeps the best and deletes the others with reason **Too similar** unless a `✗` says
  otherwise. It is off until a Best is marked, and one Undo takes back the whole group.
- **Then ▾** offers the row-2 dispositions for the shown clip.
- A group is finished when every member has a decision. Leaving it half-decided keeps it in the stream.

### 3.4 Offline

The screen uses the ordinary phone outbox, so Keep, Delete, ratings and lanes work with the PC away. Continue and
Again sheets keep their current offline rules (Continue clip is never left waiting; Again with changes uses the
RG-160 waiting sheet). Video is not saved on the phone, as today.

## 4. Variant groups

The PC forms the group; the phone never guesses from names or times.

1. **Explicit variants:** jobs sharing one `stablenew.batch.v1` `batch_id` that was queued as clip variants (phone
   P4 does this today).
2. **Re-run family** (OD-C3): a clip and its "Again with changes" / "Re-run with tweaks" children, joined by the
   recorded `parent_job_id`, all with the same source-image SHA-256 as frozen in each job's NJR (a re-run reuses the
   parent's source path without an expected digest, so the digests are compared, not assumed). Continuations are **not** variants: they are a
   different request.
3. Not a group: a desktop batch over several source images, a packs × models batch, or clips that only share a name.

The group is derived at publish time from job records looked up **by id** (never a newest-N scan) and sent as a
manifest member `clip_group: {group, order, of, varies}`, only to a gateway that lists `clip_groups`. `group` is an
opaque 16-hex digest; `varies` is the short label of what differs ("Seed 41"). The group holds at most 6; a larger
family is split by age. A late arrival joins its group; a member already decided stays decided and is shown greyed.
An item published without the member is its own single clip.

## 5. Data model

### 5.1 Identity

Every clip row is keyed by `(job_id, artifact_sha256)`, where the digest is the PC file's own bytes. The phone names
an item by `(library_id, public sha256)`; the PC already maps that back through its publish ledger. `job_id` comes
from the clip's run manifest. A clip that names no job is still reviewable; its row has an empty `job_id` and it can
be in no group. A re-run clip is a new job and new bytes, so it never inherits ratings.

### 5.2 Wire

The existing `decision` gains one optional member, sent only when the gateway lists `clip_ratings`:

```json
"clip_review": {"v": 1, "motion": "good", "action": "partly", "prompt": "bad", "identity": "good",
                "group": "0123456789abcdef", "best": true, "group_size": 3}
```

Unset categories are absent. The PC checks everything again and refuses a value outside the closed sets. A mark of
**Best** with no decision is held on the phone and sent with that clip's decision; the clip screen will not leave a
group with a Best that has no decision without asking (Keep it, or drop the mark).

### 5.3 PC evidence (the only authority)

`learning_records.jsonl`, written through `LearningRecordWriter`, append-only:

1. **The disposition,** unchanged: the existing `review_disposition` row with its reasons and lane.
2. **The ratings,** a new kind `video_clip_review`, only when `clip_review` carries something. Everything sits under
   `metadata.clip_review`, with none of the keys image readers use, following `video_quality_review.py`'s isolation
   rule: `job_id`, `artifact_sha256`, `engine`, `workflow_id`, `categories`, `group`, `group_size`, `best`,
   `blind: false`, `decision_record_id`, `revision`. The latest valid revision for a clip wins; older lines stay.

The **Action** values map onto the existing video vocabulary (`achieved`, `partially_achieved`, `not_achieved`).

Category to reason, applied only when the Delete has no reason of its own for it:

| Category marked bad | Delete reason added |
|---|---|
| Motion | `bad_motion` |
| Action = no | none (kept in the rating row only) |
| Prompt | `prompt` |
| Same person | `identity_drift` |

Lane state, group membership and the gateway's copy are projections and can be rebuilt. The gateway stores the
decision record as it does today and holds no rating history of its own.

## 6. Dispositions

| Disposition | What happens | Reversible, how long |
|---|---|---|
| **Delete** | Discard row, then one move into `<output root>/_archive/` (`archive.py`: digest-checked, never erased). Only the clip and its `.review.json` move; manifest and frames stay. Refused, with the reason, while a queued or running job uses the file | 8 s Undo before it is sent. After that, Keep from the phone restores it while the gateway still has the item (48 h after the applied discard); on the desktop, Restore works for as long as the owner keeps `_archive` |
| **Keep** (Gallery) / **★** | Retain row, lane `gallery`; Immich upload after 60 s | A later Delete archives the local file. A copy already in Immich stays there; remove it in Immich |
| **Continue** (extend) | Keep, lane `continue`; opens today's Continue clip sheet. Nothing is queued until the PC's summary is confirmed | The lane can be moved or marked done. A queued job is cancelled from the Queue tab; a finished clip is an ordinary clip |
| **Again** (make again with changes) | New lane `again`; opens today's Again with changes sheet (`rerun_clip`, with variants). The source clip is not touched. **Delete and make again** is offered after a Delete as the existing rescue pattern ("✚ Make again instead?"), which keeps the clip into this lane | As Continue. The lane holds the Immich upload until the item leaves it (OD-C4) |
| **Frame** (use a still as a source) | Keep, plus a sheet: **Last frame** or **This frame** (where the clip is paused). The PC writes a new PNG, with lineage to `(job_id, artifact_sha256, frame number)`, into a **new** output folder the publisher does not treat as working files (`continue_frames` is excluded today); it is published as an ordinary image, so Make Video and the rework actions apply to it | The new picture is an ordinary item: Delete archives it. The clip is untouched |
| **Harvest** (motion) | Keep, lane `harvest`; cut later on the desktop (Harvest Motion), as today | Move the lane; a cut library clip is removed in the Motion Library |
| **Storyboard** | Keep, lane `storyboard`; opened on the desktop, as today | Move the lane |
| **Later** | Keep, lane `inbox` | Move the lane |

Rules that hold for all of them:

- No media file is rewritten. The only moves are the archive move and its Restore.
- Every generation goes `Intent → Compiler → NJR → JobService → Queue → run_njr` through the existing phone action
  path (`admit_phone_records`). The review apply code keeps no queue or runner reference (RG-100 invariant 6).
- A disposition that cannot run says why and is **warned, not hidden**: for example a clip whose engine cannot be
  continued still records the lane.
- **Frame source.** Prefer the recorded frame PNG while it exists (the exact frame, lossless). The 7-day clean-up
  (`frame_retention.py`) keeps a clip's first and last frames but recycles the others, so a mid-clip frame may have to
  be decoded from the video; the sheet then says "decoded from the video". Reuse `clip_last_frame` and
  `decode_clip_to_frames`. Recorded frames are the generated ones: on a smoothed, trimmed or looped clip the paused
  time is not a recorded frame number, so **This frame** decodes the published video. Extraction is a bounded CPU child process
  on the sync worker, never during a running job, and is not a generation job.

"Done" for a lane follows REVIEW-LANES: `continue` and `again` are done when a result of the action has been decided,
or by Mark done; `harvest` and `storyboard` as today.

## 7. Relation to blind sittings, and weighting in Learning

| | Clip review (this) | Blind sitting (RG-170) |
|---|---|---|
| Sees engine and settings | Yes | No |
| Choice of clips | Whatever the owner queued | Built to compare arms |
| Answers | Optional, per clip | Required, then Submit and reveal |
| Evidence class | `video`, observational | `blind_sitting` (LEARN-LOOP LOOP-4) |
| May support a default | **Never** | Yes, through LOOP-4's journal link and a PR |

Weighting:

The clip's `review_disposition` row is written as today and read as today. The new rows follow these rules.

1. **Isolation.** `video_clip_review` is a kind `RecommendationEngine` ignores. It adds no `user_rating`. It never
   reaches `experiment_strong`, publication, `make_default` or `set_favorite`.
2. **No single score.** Categories are never averaged into one number or turned into stars.
3. **What the digest shows** (class `video`, with its limitation line "rated while seeing the model; not a controlled
   comparison"): per engine and workflow, keep share and, per category, good out of rated, with the counts. A category
   with fewer than 20 rated clips reads "not enough yet". Unset means not rated, never good.
4. **Best of group** is a paired preference and the strongest signal here. It is tallied only within a group, by what
   differed ("workflow A beat workflow B in 7 of 9 groups"), shown from 8 groups up. Seed-only groups are not
   tallied.
5. **At most it proposes a test** (OD-C5): a consistent gap may later produce a "rate these blind" card, which builds
   a sitting. The blind result is what counts.
6. A blind sitting that covers the same clips does not overwrite these rows; the two are listed separately.
7. A clip decided twice counts once, by its latest revision.

## 8. Reuse and new code

| Piece | Reused as is | New or changed |
|---|---|---|
| Decisions, Undo, outbox, receipts, offline | `core/outbox.js`, gateway store, `review_gateway_apply.py` | `decision.clip_review` in the schema; feature names `clip_ratings`, `clip_groups` |
| Archive and restore | `archive.py` | none |
| Reasons and lanes | `review_lists.py`, `review_lanes.py` | lane `again`; upload policy per OD-C4 |
| Continue, Again, variants | `phone_control/clips.py`, `clip_assembly.py`, `features/clips/sheets.js` | open them from the clip screen |
| Compare view | `features/clips/variants.js`, `features/compare/` | synced position, best mark, group from `clip_group` |
| Publishing | `review_gateway_publish.py` | derive `clip_group` |
| Evidence | `LearningRecordWriter` | `src/review/clip_review.py` (record, reader, category map) |
| Frame | `clip_last_frame`, `decode_clip_to_frames` | `src/review/clip_frames.py`, a `use_frame` request |
| Learning | `learning_digest.py` class `video`, `decision_rates` clip rows | category and best-of-group tallies |
| Phone screen | image-first layout and e2e height checks | `static/features/clipreview/` (under the 400-line file cap) |

`video_quality_review.py` (desktop experiment rubric) is left alone: it is keyed by experiment and scores 1 to 5.
Merging the two is not proposed.

## 9. Packages

All tests are hermetic (temp records and repository, fake gateway, headless Chromium for the page). No GPU, ComfyUI or
model. Each phone-visible package goes to the staging gateway first and the owner looks at it. Each is its own session.

| Package | Scope | Acceptance tests | Model / effort (Claude · Codex) |
|---|---|---|---|
| **CR-1 Evidence and wire** | Schema member and feature, PC validation, `video_clip_review` writer and reader, category-to-reason map | A decision with ratings writes one disposition and one rating row; replaying the record writes nothing; unknown values are refused; unset stays unset; an older gateway or PC gets and sends nothing new; `RecommendationEngine` output is unchanged with the new rows present; a re-decision appends a revision | Sonnet 5.5 High · GPT-6.1 Sol High |
| **CR-2 Clip screen** | One-clip view, Review clips entry, rating chips, Delete/★/Keep, existing lanes | At 375×812 and 412×915 the clip box is at least 75% of the height under the header and there are at most two chip rows; a plain keep is one gesture; Undo removes decision and ratings; offline decisions send once; Same person is absent without a source image; a refused decision is listed, not lost | Sonnet 5.5 High · GPT-6.1 Sol High |
| **CR-3 Variant groups** | `clip_group` derivation and publish, group view, Best, Best delete rest | Groups form from a P4 batch and (if OD-C3) a re-run family, not from a multi-source or packs batch or a continuation; lookup is by id with more jobs than any recent window; late and decided members; one Best per group; one Undo restores the whole group; height check | Sonnet 5.5 High · GPT-6.1 Sol High |
| **CR-4 Dispositions** | Lane `again`, upload policy, rescue, Continue and Again sheets from the screen, Frame | Continue and Again queue only through `admit_phone_records` after confirm, with the lineage today's actions record (a re-run's `parent_job_id`, a continuation's take); the apply module imports no queue; the held lane uploads nothing until left; Frame writes a new file with lineage, leaves the clip's bytes unchanged, uses the PNG when present and says "decoded" when not; the new picture passes the publisher's filter; replay makes one file; each lane's "done" rule | Sonnet 5.5 XHigh · GPT-6.1 Sol XHigh (file writes and upload policy) |
| **CR-5 Learning view** | Digest findings and What You Keep tallies | Table-driven: floors (20 rated, 8 groups), seed-only groups excluded, latest revision counted, nothing proposes `make_default`, nothing written by reading | Sonnet 5.5 Medium · GPT-6.1 Sol Medium |

Order: CR-1, CR-2, CR-4, CR-3, CR-5. CR-2 alone is already usable. CR-5 touches `learning_digest.py` and follows any
open LEARN-LOOP package that edits it. CR-2 to CR-4 share gateway page files and schema, so they run one at a time.
The orchestrator assigns the `REVIEW_GATEWAY.md` section number. Deploy the gateway before the PC.

## 10. Risks and weak points

| Risk | Mitigation |
|---|---|
| The ratings are skipped, like desktop stars were | All optional, one tap each, no Submit. The owner already uses chips. If after two weeks under a tenth of decided clips carry a rating, cut to Keep/Delete plus reasons |
| Non-blind ratings favour the engine the owner expects to be good | Section 7: never a default; only proposes a blind test |
| Ratings and reasons overlap and disagree | Reasons are derived from `✗` only when the owner gave none; the rating row keeps what was tapped |
| Two chip rows plus three buttons crowd a short phone | Height check in CR-2; row 2 moves into **Then ▾** if it fails |
| Playing 3 or 4 videos at once stutters | Flip is the default; side by side is opt-in; decided on the real phone on staging |
| **Verified: leaked, fixed in PR 683.** A Rate-these-N sitting with a clip reached `revise_image_rating` (`review_scores.py` `build_rating`) and wrote a `review_tab_feedback` row for the video bytes | PC now drops clips from a Rate-these-N sitting at compile (`lane_ops.py`; the summary says how many; `not_an_image` only when no picture remains) and refuses them in `build_rating`; image Learning ignores video-path rating rows. Phone page should stop offering Rate these N for clips (they are skipped); clip review does not use that path |
| An Again rescue turns a Delete into a Keep and uploads a bad clip | OD-C4 |
| Not verified: the real phone's video sync accuracy, and frame-accurate "this frame" in the browser | CR-4 sends the paused time; the PC rounds to a frame and shows the picture it took |

## 11. Open decisions

| ID | Question | Recommendation |
|---|---|---|
| **OD-C1** | Rating scale: good/bad chips (action yes/partly/no), or 1-5 per category? | **Chips.** One tap, matches the owner's "no stars"; 1-5 stays available in a blind sitting. **Accepted by the owner 2026-11-30, as recommended.** |
| **OD-C2** | Which categories? | **Motion, Action, Prompt, Same person**, plus Best and Keep. No more; anything else is a reason chip. **Accepted by the owner 2026-11-30, as recommended.** |
| **OD-C3** | Do "Again with changes" results join the original in one group? | **Yes**, same source image only; continuations never. **Accepted by the owner 2026-11-30, as recommended.** |
| **OD-C4** | Do clips sent to Again or Frame upload to Immich? | **Again: hold until it leaves the lane** (as Rework does). Frame, Harvest, Continue: upload as any Keep. **Accepted by the owner 2026-11-30, as recommended.** |
| **OD-C5** | May non-blind clip evidence produce proposals? | **Not at first.** Show counts only; later at most "rate these blind". **Accepted by the owner 2026-11-30, as recommended.** |
| **OD-C6** | Does every clip open the new screen, or only the Review clips stream? | **Every clip**, so there is one way to decide one. **Accepted by the owner 2026-11-30, as recommended.** |
| **OD-C7** | May "Best, delete rest" delete without a per-clip confirm? | **Yes**: it archives, shows one Undo, and the button names what it does. **Accepted by the owner 2026-11-30, as recommended.** |
| **OD-C8** | Which dispositions ship? | **Delete, Keep, ★, Continue, Again, Frame, Harvest, Storyboard, Later.** Not yet: smooth, loop or upscale a finished clip from the phone (a separate job type to design). **Accepted by the owner 2026-11-30, as recommended.** |
| **OD-C9** (accepted 2026-11-30) | A lane can be chosen for any item, decided or not, without a Keep/Delete/★ first; the lane action applies to the item on screen. Delivered by a separate package LANE-FREE, which changes REVIEW-LANES' 'a lane rides on a Keep' rule; delivered by LANE-FREE, [section 32](../Subsystems/ReviewGateway/REVIEW_GATEWAY.md#32-a-lane-without-a-decision-lane-free). | **Accepted by the owner 2026-11-30.** |

## 12. Authorization and stop conditions

This document authorizes no implementation. Each package needs the owner's answers that touch it. A package that finds
a clip's run manifest cannot name its job, or that re-run lineage does not record the source image identity, narrows
its claim (single clips only) and does not change the compiler. No `STATUS.md` edit until a package closes.
