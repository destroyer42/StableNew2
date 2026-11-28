# REVIEW-LANES: Keep/Delete triage with reason chips and work lanes

Status: **design, 2026-11-28. Nothing built.** This is a design addendum (COA 2, "chips + lanes") under
`docs/ai/workflows/DESIGN_REVIEW.md`. One model wrote it (Claude Code Opus 5.5), with a labelled self-critique in
section 11. It is not an independent review. Section 9 lists the packages for the orchestrator to fan out. Section 10
holds five owner decisions, each with a recommendation; until they are answered, the recommended option is the default.

It extends [PHONE-FAST](PHONE-FAST_phone_review_speed.md) (continuous triage, Undo, "Keep the rest", "Delete this
run", sent for rework, then compare), [PHONE-CONTROL](PHONE-CONTROL_phone_control_layer.md) (catalog sections,
`control_request`, descriptors, tabs and slots), [RG-140](RG-140_phone_actions.md) (prepare, confirm and the revision),
[RG-160](RG-160_offline_phone_queue.md) (offline queue), [RG-170](RG-170_phone_rating_tab.md) (To rate),
[LEARN-JOIN](LEARN-JOIN_decision_rates.md), [V1](V1_motion_controls.md) (Continue, Storyboard) and
[VIDEO-UX](VIDEO-UX_video_workflow_redesign.md) (VUX-4, the Motion Library tab). The gateway contract is
[`REVIEW_GATEWAY.md`](../Subsystems/ReviewGateway/REVIEW_GATEWAY.md). Payloads stay in
[`stablenew.review-gateway-sync.v1`](../schemas/stablenew.review-gateway-sync.v1.json).

## 0. Repository identity and evidence

- Repository `destroyer42/StableNew2`. Branch `claude/review-lanes-design` from `origin/main` `ca869aa8`. Docs only.
- I read the code read-only:
  - PC: `src/app/review_gateway_{apply,protocol,store}.py` and `src/review/review_evidence.py`;
  - `src/review/findings.py`, `src/controller/storyboard_submission_service.py`;
  - gateway: `services/review_gateway/review_gateway/store.py` (`decide`) and `immich.py`;
  - phone: `static/core/outbox.js` and `static/features/triage/triage.js`.
- I also read the P0a and P0b notes in the orchestrator's shared notes folder: the wire contract, the sections and the
  P0b plan.
- **Not verified:** any running code, the phone, the gateways or the P0a and P0b branches (PRs #541 and #542, in CI
  while I wrote this). The line numbers below come from `ca869aa8`.

Facts from the code that shape the design:

| # | Fact | Where |
|---|---|---|
| E1 | A phone decision is a `decision` outbox record: `{verdict, favorite, tags}`. `tags` is a **closed enum of six** (`face`, `hands`, `anatomy`, `artifact`, `prompt_miss`, `needs_fix`) in the schema, the PC's `TAGS` and the phone's `TAGS`. The PC parser refuses unknown keys. | schema `$defs.decision`; `review_gateway_protocol.py:40`, `:391`; `triage.js:14` |
| E2 | A decision the PC applies appends **one Learning evidence disposition row** (`retain` or `discard`) with additive metadata `review_favorite`, `review_tags`, `review_batch` and `review_gateway_receipt`. The **latest row for the bytes is the current decision**; LEARN-JOIN reads it. | `review_gateway_apply.py:_write`; `review_evidence.py:46`–`:63` |
| E3 | The gateway keeps one `latest_record_id` per item. A newer decision **supersedes** an older one the PC has not fetched yet, so only the last choice is delivered. | `store.py:decide` |
| E4 | The phone holds the last decision for 8 s (`held_until`) so it can be undone. The next decision, leaving the page or the timer sends it. `addTags` already **re-sends a Keep** when tags change after the decision. | `outbox.js:97`; `triage.js:addTags` |
| E5 | A repeated **Delete** of bytes already in the archive returns `applied` **without writing evidence**. Reasons added after the PC applied a Delete would therefore be lost today. | `review_gateway_apply.py:_discard` |
| E6 | **Every Keep is uploaded to Immich** by the gateway, into an album named after its `run_id`. A kept item's media is purged 14 days after Immich has it. | `REVIEW_GATEWAY.md` sections 4 and 5 |
| E7 | Desktop Review writes dispositions `retain`, `discard` and `rework` through `save_disposition` (one writer). Discard moves the file to one central `_archive/`. LEARN-JOIN does not count `rework`. No image file is rewritten (owner decisions 2026-11-15/16). | `review_evidence.py:49`, `:475`; `review_tab_frame_v2.py` |
| E8 | The PC ledger already records rework lineage (`rework_result`: result → original), action outcomes per item and Immich receipts with their album. | `review_gateway_store.py:243`, `:270` |
| E9 | Phone rework actions are ADetailer passes (`fix_face`, `fix_hands`, `fix_both`) and img2img (`another_model`, `aspect_ratio`), now with KNOBS settings. **There is no inpainting action**: inpainting needs a mask and lives on the desktop only. | RG-140; PHONE-REWORK-KNOBS |
| E10 | Continue is `continue_clip` (V1-6), which is not available offline. A Storyboard root is created by the Tk-free `StoryboardSubmissionService`. Harvest cuts a frame window into the Motion Library from a desktop window. | V1 section 5.5; `storyboard_submission_service.py` |
| E11 | P0a reserves the section names `settings`, `engines`, `packs`, `pack/…`, `recipes`, `learning` and `queue`, and the closed `control` enum. P0b adds the tab bar Review · Create · Queue · Rate · More and the slots `nav.tabs`, `form.tools`, `item.result`, `queue.rows`, `create.cards` and `more.rows`. | P0a and P0b notes |

## 1. The decision, invariants and success

**Owner outcome.** Triage stays one swipe per picture or clip. After the swipe, a row of chips lets the owner say
*why* (after Delete) or *where it goes next* (after Keep). Tapping a chip is optional. Kept work collects in lanes
(Rework, Clip, Rate, Gallery, and Continue, Storyboard and Harvest for clips), where the owner works through it later and
can change their mind. Learning reads the reasons.

**The design question.** How do reasons and lanes attach to the decisions the PC already records, without:

- a second queue, store or review authority (a lane is not a queue);
- slowing the swipe (decisions went from about 1% to 25% when triage got fast);
- breaking older phones, older PCs or the hardened item-bound decision path;
- rewriting files or moving Discard away from the one central archive?

**Invariants (binding on every package).**

1. A lane is **metadata on the current decision**: the latest disposition row for the bytes (E2). Moving an item to
   another lane is a new decision for the same bytes. No lane table is an authority. The PC's lane index (4.4) is a
   projection that can be rebuilt from the evidence, and the evidence wins.
2. A lane never queues anything. Actions from a lane go through today's paths: `action_request` prepare and confirm
   (RG-140, KNOBS), `control_request` (P0a), and `admit_phone_records` → `JobService.submit_njrs`.
3. The PC owns the lists of reasons, lanes and albums. It publishes them; the phone renders them and the PC checks every
   id again on arrival. Ids are opaque and stable. Labels can change; ids never do.
4. Warn, don't block. An unknown or retired reason id never refuses a decision: it is dropped and the drop is recorded.
   Only the existing certain failures refuse (digest mismatch, favourite with delete, and so on).
5. Discard stays one move into the central archive. No image or clip file is rewritten. Reasons and lanes live only in
   evidence rows, ledger rows and gateway records.
6. Additive schema only: `schema_version` stays `stablenew.review-gateway-sync.v1`, and new fields sit behind a gateway
   health feature and a PC-published section.

**Success looks like:** the owner swipes left on a picture with bad hands, taps **Hands**, then taps **Fix hands
instead?**. The picture is kept in the Rework lane with Fix hands preselected and nothing is queued. Later, the Lanes
view shows `Rework 12`; **Fix all 12** gives one summary and one Queue ✓. The results come back to compare as today.
In Learning, "Hands" shows up as the top delete reason for that model's LoRA at 0.9.

## 2. Approaches considered

| Approach | Trade-off | Verdict |
|---|---|---|
| A. Widen the closed `tags` enum | Smallest change. Every new reason is then a schema, PC and phone release, so the owner cannot edit the lists, and lanes have nowhere to live. | Rejected |
| **B. Reasons and a lane on the decision record; lists published by the PC** (chosen) | The decision gains optional `reasons`, `note` and `lane`. The PC publishes the lists as a catalog section (P0a). Moving an item is a re-decision, which uses the hardened item path, works offline and gets Undo for free. The PC derives lane state (waiting, started, done) from ledgers it already keeps. | Chosen |
| C. A separate `lane_move` record kind and a lane store on the PC | Explicit, but it creates a second record of "what happened to this image" beside the disposition. It drifts from Learning and duplicates the idempotency and supersede logic. | Rejected |
| D. Lanes as RG-160 waiting requests (each lane a deferred action) | Reuses the queue view, but a lane item is not a request: it must not run by itself, must not expire, and must survive "change my mind". | Rejected |

## 3. The interaction

### 3.1 Swipe and chips (images)

- **The decision is the swipe.** Swipe right or tap **Keep**: kept. Swipe left or tap **Delete**: deleted. Favourite (★)
  stays its own button (a Keep with `favorite`). The stream advances at once, exactly as today.
- **Then the chip row slides up** at the bottom, over the next item, for the item just decided. A small thumbnail of the
  decided item and its verdict sit on the left so it is clear which item the chips are for. The row **stays until the next
  decision** (swipe, tap or batch), or until the owner taps **×**. It never blocks the next swipe.
- **After Delete:** reason chips, multi-select. Choosing **Other…** opens one text line (up to 200 characters, optional)
  with Done.
- **After Keep:** lane chips, single choice. With no chip tapped, the item goes to the **default lane** (decision D1).
  A **Why? +** chip opens the optional Keep reasons (great face, composition, style match …), multi-select, as Learning
  positives (decision D4).
- **Rescue:** when a Delete reason has a rescue mapping (3.4), a highlighted chip **Fix hands instead?** appears at the
  front of the row.
- **Chips edit the held decision.** While the 8 s Undo hold runs (E4), a chip tap changes the held record in place (same
  idempotency key, nothing extra sent) and restarts the hold, up to 30 s in total. After the record is sent, a chip tap
  sends a new decision for the same item. The gateway supersedes the old record if the PC has not fetched it (E3);
  otherwise the PC applies it as a re-decision (4.3).
- **Undo** (below the action row, as now) withdraws the held decision together with its chips. After the hold, Undo is
  not offered (as today). The owner changes their mind from the Lanes view or the run grid instead.

Wireframe, triage right after a Delete (390 px wide):

```
┌──────────────────────────────────┐
│ ‹ Today · 14 left        PC ● 3s │
│ ┌──────────────────────────────┐ │
│ │                              │ │
│ │    (next picture, full)      │ │
│ │                              │ │
│ └──────────────────────────────┘ │
│  [Delete]     [★]     [Keep]     │
│           [Undo]                 │
├──────────────────────────────────┤ ← chip row, slides up
│ ▫ Deleted · why?             [×] │   (▫ = thumb of the item just decided)
│ [✚ Fix hands instead?]           │   rescue, shown after "Hands"
│ [Face][Hands✓][Eyes][Anatomy]    │
│ [Objects][Background][Artifacts] │
│ [Prompt][Just ugly][Other…]      │
└──────────────────────────────────┘
```

After a Keep:

```
├──────────────────────────────────┤
│ ▫ Kept → Gallery (default)   [×] │
│ [Rework][Make clip][Rate]        │
│ [Gallery ▾][Later]     [Why? +]  │
└──────────────────────────────────┘
  Gallery ▾ opens the album picker (3.6). "Later" = the Inbox lane.
```

### 3.2 Clips

The same swipe and the same row, with the clip lists (section 5):

```
├──────────────────────────────────┤
│ ▫ Clip deleted · why?        [×] │
│ [Bad motion][Prompt][Anatomy]    │
│ [Artifacts][Jitter][Flicker]     │
│ [Identity drift][Camera drift]   │
│ [Seam at join][Wrong length]     │
│ [Frozen][Other…]                 │
└──────────────────────────────────┘
├──────────────────────────────────┤
│ ▫ Clip kept → Gallery        [×] │
│ [Continue][Storyboard][Harvest]  │
│ [Rate][Gallery ▾][Later] [Why? +]│
└──────────────────────────────────┘
```

**Wrong length** offers **Continue instead?** (the clip is kept into the Continue lane). The clip lists have no other
rescue: a smoothing pass or "again with changes" is an action, not a lane, and comes from the clip view (P4).

### 3.3 Batch select

- In a run grid, or in a lane's list, a **long press** starts select mode. Tap to add items. **Select all** and **Select
  undecided** sit in the header.
- The bottom bar shows **Delete ▾** and **Keep ▾**. Each opens the same chip sheet (reasons, or lane and album) and then
  **Apply to N**. Apply makes N ordinary decisions in **one** `decideUndoably` call, so one Undo takes back all N (E4).
- "Keep the rest" and "Delete this run" (PHONE-FAST e) stay, as shortcuts of select-undecided + Keep, and select-all +
  Delete. A Delete warning slot (`delete.warn`) still asks first where it does today.
- Bound: 500 items per apply, which is an input bound, not a quota. The outbox already handles bursts of that size from
  "Keep the rest".

```
┌──────────────────────────────────┐
│ ‹ Forest walk   7 selected   [✕] │
│ [Select all] [Select undecided]  │
│ ┌──┐┌──┐┌──┐┌──┐                 │
│ │✓ ││✓ ││  ││✓ │                 │
│ └──┘└──┘└──┘└──┘                 │
│ ┌──┐┌──┐┌──┐┌──┐                 │
│ │✓ ││K ││✓ ││✓ │   K = kept      │
│ └──┘└──┘└──┘└──┘                 │
├──────────────────────────────────┤
│ [Delete ▾]            [Keep ▾]   │
└──────────────────────────────────┘
 Keep ▾ → [Rework][Make clip][Rate][Gallery ▾][Later] → [Apply to 7]
```

### 3.4 Rescue instead of delete

- A reason can name a **rescue lane** and a **suggested action** (section 5): Hands → Fix hands, Face → Fix face,
  Eyes → Fix face, Face and Hands together → Fix both. For clips, Wrong length → Continue.
- Tapping the rescue chip **turns the held Delete into a Keep** in the Rework lane, with `lane.action = fix_hands`. The
  Delete reasons stay on the record as the reasons it needed rescuing. Nothing is queued (decision D3). The toast reads
  "Kept for Fix hands". Undo returns it to undecided.
- If the hold has already been sent, the rescue sends a Keep that replaces the Delete. The PC restores the file from the
  archive, exactly as a phone Keep after Delete does today (`restore_file`).
- Anatomy, objects and background have no phone action. Objects and background would need inpainting (E9), so their
  rescue is **Rework (on the desk)**: the item is kept in Rework with `lane.action = desk`, and the desktop's Rework lane
  lists it (6.2).

### 3.5 The Lanes view

The Review tab's home gains a **Lanes** row of chips with counts, beside the folder sections (PHONE-FAST g). It opens
`#/lanes`. There is no sixth tab: P0b's bar is full and lanes belong to review.

```
┌──────────────────────────────────┐
│ Review                    PC ● 3s│
│ To review  Pipeline 42 · Clips 6 │
│ Lanes                            │
│ [Rework 12][Make clip 4][Rate 9] │
│ [Gallery 0][Later 31]            │
│ [Continue 2][Storyboard 1]       │
│ [Harvest 3]                      │
├──────┬──────┬──────┬──────┬──────┤
│Review│Create│Queue │ Rate │ More │
└──────┴──────┴──────┴──────┴──────┘

┌──────────────────────────────────┐
│ ‹ Rework (12)        [Select]    │
│ Waiting                          │
│ ▫ hands · Fix hands      [Fix ▸] │
│ ▫ face  · Fix face       [Fix ▸] │
│ ▫ objects · on the desk          │
│ Started                          │
│ ▫ Fix hands · running 0:41       │
│ ▸ Finished this week (18)        │
│ [Fix all 9 ▸]                    │
└──────────────────────────────────┘
```

- **Waiting** items have not been acted on. **Started** items have an admitted job from this lane (from the PC ledger).
  **Finished** items are collapsed and kept for 7 days (section 4.5).
- Tapping an item opens the item view (the existing route). Its action row highlights the lane's suggested action.
- **Fix ▸** opens the existing action sheet with KNOBS **Adjust** (RG-140 prepare → summary → confirm). **Fix all N**
  prepares N item requests with the same settings and shows **one** combined summary ("9 jobs · Fix hands · runs after
  queued work"), then confirms all N. Each record is still item-bound with its own revision. If any summary changed, the
  combined screen says which ones and confirms the rest.
- **Move to…** (on an item, or for a selection) shows the lane chips. A move is a Keep with the new lane (4.3), with the
  usual Undo hold. **Delete** from a lane is an ordinary Delete with reasons.
- Each lane's action:

| Lane | Applies to | From the phone | What "done" means (decision D5) |
|---|---|---|---|
| `inbox` "Later" | images, clips | Move it | Never done; it is a parking place |
| `rework` | images | Fix face, hands or both, Another model, Aspect ratio: the existing sheet with Adjust; Edit prompt once P2 lands | A rework result for it has been decided (Keep original or Keep rework, PHONE-FAST d), or Mark done |
| `clip` "Make clip" | images | Make Video, with P4's clip sheet once it lands | Its clip has been decided, or Mark done |
| `rate` | images, clips | **Rate these N**: one To rate sitting (3.7) | Its sitting was submitted |
| `gallery` | images, clips | Pick or change the album | Immich reports the album upload (`uploaded` or `duplicate`) |
| `continue` | clips | Continue: the V1-6 sheet (text), then P4's options (length, engine) | The continuation's take has been decided, or Mark done |
| `storyboard` | clips | Nothing; it is listed on the desktop (6.2) | The desktop opened it in Storyboard, or Mark done |
| `harvest` | clips | Nothing; it is listed on the desktop (6.2) | The desktop harvested from it, or Mark done |
| `done` (system) | both | Mark done | — |

### 3.6 Gallery and albums

- **Gallery ▾** opens a picker: up to 5 albums this phone used recently, then the PC's album list (section 5), then
  **New album…** (a name of 1 to 80 characters).
- The kept item still goes into its run album as today (E6). The Gallery album is **in addition**. The gateway (the only
  Immich caller, RG-100 invariant 5) adds the asset to that album after the upload, finding or creating the album by
  name as it already does for run albums.
- A move out of Gallery does not remove anything from Immich (the gateway's key cannot remove, E6). The lane changes; the
  Immich album keeps the asset. The phone says so once.

### 3.7 Rate lane

**Rate these N** (at most 50) sends `control_request` `lane_op` with `op: rate_sitting`. The PC registers an RG-170
`scores` sitting over those items, with the PC's criteria list (overall, face, hands, composition, prompt match; 1 to
5). The sitting then appears in the Rate tab. A new RG-170 result adapter `review_scores` writes each score through the
existing review rating record (`build_review_rating_record`), so ratings stay in one authority. The item leaves the lane
when the sitting is submitted.

### 3.8 Offline

- Chips render from the cached `review_lists` section. Before the PC has ever published it, the phone shows today's six
  tags and no lanes, so a new phone works with an old PC.
- Decisions with reasons and lanes are ordinary outbox records (L1 on the phone, L2 on the gateway). They work with the
  PC away and with no gateway reachable (PHONE-CORE outbox).
- The Lanes view shows the last cached `lanes` section with the phone's own unsent moves laid over it ("3 moves not yet
  sent").
- Gallery uploads need only the gateway and Immich, not the PC, as today.
- Fix, Make clip and Continue from a lane follow RG-160: `queue` step offline for the rework and Make Video actions;
  Continue is online only (V1-6 C7). Rate these N needs the PC (a sitting is registered on the PC), so it is a `queue`
  step that waits.

## 4. The data model

### 4.1 The decision record (sync schema, additive)

`$defs.decision` gains four optional properties. `tags` stays for older phones.

```json
{"verdict": "delete", "favorite": false,
 "reasons": ["hands", "other"], "note": "extra finger on the left hand",
 "lists_revision": "<sha256 of the review_lists body the phone rendered>"}
{"verdict": "keep", "favorite": false, "reasons": ["great_face"],
 "lane": {"id": "gallery", "album": {"name": "Portraits 2026"}},
 "lists_revision": "…"}
{"verdict": "keep", "favorite": false, "reasons": ["hands"],
 "lane": {"id": "rework", "action": "fix_hands"}, "lists_revision": "…"}
```

| Field | Shape | Bound |
|---|---|---|
| `reasons` | array of ids, pattern `^[a-z][a-z0-9_]{1,31}$`, unique | 8 |
| `note` | plain text: control characters stripped, whitespace collapsed | 200 chars |
| `lane` | `{id, action?, album?}`. `id` uses the reason id pattern. `action` is an `action_name` or `desk`. `album` is `{id}` (from the PC list) or `{name}` (new, 1 to 80 chars, no `/`, `\` or control characters) | — |
| `lists_revision` | 64 hex | — |

- The gateway validates **shape only** (patterns and bounds), since the lists change without a schema release. Its
  existing rules stay: no favourite with delete; `lane` only with keep (422 `invalid_record` otherwise).
- The PC parser (`review_gateway_protocol._decision`) accepts the new optional keys and still refuses any other unknown
  key.
- **Sent only when the phone holds a `review_lists` section.** Only a PC with this change publishes that section, and the
  gateway only accepts it when it lists the health feature `review_lanes`. So an older PC never receives a field its
  strict parser would refuse (E1).

### 4.2 On the PC: validation and the evidence row

`src/review/review_lists.py` (pure) holds the lists, and `review_gateway_apply` validates a decision with it:

| Input | Outcome |
|---|---|
| A reason id not in the current lists, or retired | Dropped, recorded in `review_reasons_dropped`; the decision applies |
| A reason that does not fit the verdict or media (a Keep reason on a Delete, a clip reason on an image) | Dropped the same way |
| A lane id that is unknown, retired or wrong for the media | Uses the default lane, and records `review_lane_dropped` |
| A `lane.action` not offered for that lane | Dropped |
| `lane.album.id` not in the list | Treated as no album (run album only); recorded |
| Old `tags` only (older phone) | Mapped: `face`→`face`, `hands`→`hands`, `anatomy`→`anatomy`, `artifact`→`artifacts`, `prompt_miss`→`prompt`; `needs_fix` on a Keep → lane `rework` |

The disposition row (E2) gains additive metadata keys beside `review_tags` (which stays, written as today for old
records and old phones):

```json
"review_reasons": ["hands"], "review_reason_note": "extra finger …",
"review_lane": {"id": "rework", "action": "fix_hands", "album": null},
"review_lists_revision": "…", "review_reasons_dropped": []
```

The note is scrubbed again on the PC (`review_gateway_scrub`) and is never used as a prompt or a path.

**E5 fix.** A repeated Delete of bytes already in the archive still moves nothing, but when its reasons or note differ
from the current row, the PC now appends a disposition row carrying them. Reasons added after the PC applied a Delete
are then kept.

### 4.3 Moving between lanes, and changing your mind

- A move is a Keep decision for the same bytes with the new `lane` (a new idempotency key). On the PC it is a normal
  Keep: one new `retain` row, which becomes current. LEARN-JOIN already counts only the current row per image, so a move
  never counts twice.
- Keep → Delete and Delete → Keep work as today (archive and restore).
- The desktop moves the same way: a `retain` row with `review_lane`, through `save_disposition`.
- Mark done is a Keep into the system lane `done`. Moving an item back out of `done` is allowed.

### 4.4 The PC lane index (a projection)

To publish counts every few seconds without reading the whole evidence file, the PC keeps a small table in the sync
ledger SQLite it already owns (`review_gateway_store`):

`review_lane(digest PRIMARY KEY, library_id, media, lane, action, album, since, evidence_id, source)`

- It is written in the same step that appends a disposition row: phone apply and desktop `save_disposition` both call one
  function, `review_lanes.note_decision`.
- It holds the **current** lane only. A Delete removes the row.
- It is rebuildable: `review_lanes.rebuild(records_path)` replays the evidence file. It runs on first start and when the
  table's recorded evidence offset does not match. If the table and the evidence disagree, the evidence wins.
- Lane **state** is derived when the section is built, never stored:
  - **started**: the ledger has an admitted action for the item after `since`;
  - **done (rework, clip, continue)**: a `rework_result` (E8), or a clip result, whose current decision is later than
    `since`;
  - **done (gallery)**: an Immich receipt for the decision record names the album;
  - **done (rate)**: the RG-170 task listing the item is `done`.

### 4.5 The `lanes` catalog section (PC → gateway → phone)

A P0a catalog section. The body:

```json
{"lanes": [{"id": "rework", "count": 12, "waiting": 9, "started": 3, "done_7d": 18,
            "items": [{"library_id": "…", "sha256": "…", "media": "image", "state": "waiting",
                       "action": "fix_hands", "reasons": ["hands"], "since": "…"}]}],
 "not_on_phone": {"rework": 2}}
```

- Only items the gateway has published can be listed by `library_id`. Desktop-only items are counted in `not_on_phone`.
- Up to 200 items per lane on the first page, then `lanes/{id}/{page}` (the `pack/{id}/{page}` pattern), keeping each
  section under 60 KiB. Finished items are listed for 7 days.
- Published when its revision changes (debounced to 5 s), after a reconnect, and every 10 minutes (the P0a rule).

### 4.6 Gateway changes

- **Retention pin.** An item that the current `lanes` section lists in a lane that is not done is not purged (an
  addition to `REVIEW_GATEWAY.md` section 4, like the existing "an unanswered action request keeps the item's media").
  When it leaves the lane, the normal clock starts again.
- **Upload hold (decision D2).** A lane can say `upload: "on_leave"`; Rework does by default. Then the gateway defers
  the Immich upload of that Keep until a later decision moves the item to a lane with `upload: "now"`, or to `done`.
  The gateway reads the flag from the `review_lists` section it stores. This is PC-published policy, so the gateway
  still decides nothing of its own.
- **Gallery album.** After a successful or duplicate upload, the uploader adds the asset to `lane.album` (by id resolved
  through the stored list, or by the new name), using `find_album`, `create_album` and `add_to_album`, which already
  exist. A failure is reported as the existing `immich_album_refused` on the receipt, which gains an optional `album`
  field. The run album is unaffected.

### 4.7 Compatibility

| Peers | Behaviour |
|---|---|
| New phone, old PC | No `review_lists` section, so the phone shows today's six tags and no lanes, and sends `tags` only |
| New phone and PC, old gateway | No `review_lanes` health feature, so the PC publishes neither section and the phone behaves as above |
| Old phone, new PC | `tags` are mapped (4.2); untagged keeps go to the default lane |
| Desktop only | Lanes work on the desktop without a gateway (section 6) |

Rollout order stays: gateway, then PC, then phone (the phone ships with the gateway).

## 5. The PC-published lists (`review_lists` section)

### 5.1 Shape and storage

- The defaults ship in code (`src/review/review_lists.py`). The owner's edits live in
  `%LOCALAPPDATA%\StableNew\Settings\review_lists.json` (SETTINGS-OUT location), as an **overlay**:
  - relabel, reorder, hide or retire a built-in entry;
  - add a custom entry. Its id is `c_<slug>`, generated once and never reused.
- The section body:

```json
{"version": 1,
 "reasons": [{"id": "hands", "label": "Hands", "verdict": "delete", "media": ["image"],
              "rescue": {"lane": "rework", "action": "fix_hands"}, "order": 20}],
 "lanes": [{"id": "rework", "label": "Rework", "media": ["image"], "actions": ["fix_face", "fix_hands",
            "fix_both", "another_model", "aspect_ratio", "desk"], "upload": "on_leave", "order": 10}],
 "default_lane": {"image": "gallery", "clip": "gallery"},
 "albums": [{"id": "a1b2c3d4e5f60718", "label": "Portraits"}],
 "rate_criteria": [{"id": "overall", "label": "Overall"}]}
```

- Bounds: 64 reasons, 16 lanes, 50 albums, 8 criteria; labels of 1 to 40 characters (albums 80), with no `/`, `\` or
  control characters. An album id is the first 16 hex of the SHA-256 of its name (the RG-140 model id rule).
- A retired id stays in the PC's list with `retired: true`. Old rows keep meaning, LEARN-JOIN can still label them, and
  the phone hides it.

### 5.2 The default lists

Image Delete reasons. **Bold** ones carry a rescue:

| id | Label | Rescue |
|---|---|---|
| `face` | Face | **rework → fix_face** |
| `eyes` | Eyes | **rework → fix_face** |
| `hands` | Hands | **rework → fix_hands** |
| `anatomy` | Anatomy | rework → desk |
| `objects` | Objects | rework → desk |
| `background` | Background | rework → desk |
| `artifacts` | Artifacts | — |
| `prompt` | Prompt miss | — |
| `composition` | Composition | — |
| `ugly` | Just ugly | — |
| `duplicate` | Too similar | — |
| `other` | Other… (note) | — |

Face and Hands together give **fix_both**.

Clip Delete reasons:

| id | Label | id | Label |
|---|---|---|---|
| `bad_motion` | Bad motion | `identity_drift` | Identity drift |
| `prompt` | Prompt miss | `camera_drift` | Camera drift |
| `anatomy` | Anatomy | `join_seam` | Seam or jump at a join |
| `artifacts` | Artifacts | `flicker` | Flicker |
| `jitter` | Jitter | `wrong_length` | Wrong length (**rescue → continue**) |
| `frozen` | Frozen / no motion | `morphing` | Morphing |
| `ugly` | Just ugly | `other` | Other… (note) |

Ids shared by images and clips (`prompt`, `anatomy`, `artifacts`, `ugly`, `other`) are one entry with
`media: ["image", "clip"]`.

Keep reasons (positives, optional):

- images: `great_face` Great face, `good_hands` Good hands, `composition_good` Composition, `style_match` Style match,
  `lighting` Lighting, `pose` Pose;
- clips: `smooth_motion` Smooth motion, `identity_kept` Stays the same person, `good_camera` Good camera.

Lanes, with the action the lane offers:

| id | Label | Media | Actions | Upload |
|---|---|---|---|---|
| `gallery` | Gallery | both | album | now |
| `inbox` | Later | both | — | now |
| `rework` | Rework | image | fix_face, fix_hands, fix_both, another_model, aspect_ratio, desk (plus prompt_edit once P2 lands) | on_leave |
| `clip` | Make clip | image | make_video | now |
| `rate` | Rate | both | rate_sitting | now |
| `continue` | Continue | clip | continue_clip | now |
| `storyboard` | Storyboard | clip | desk | now |
| `harvest` | Harvest motion | clip | desk | now |
| `done` | Finished (system, not editable) | both | — | now |

### 5.3 Editing on the desktop

A **Review reasons and lanes…** window, opened from Settings and from the Review tab's lane filter. It has three lists
(Delete reasons, Keep reasons, Lanes), each with Image and Clip columns, Add, Rename, Hide, Move up and Move down. It
also has the default lane per media, the album list, and rescue mappings for custom reasons (choose a lane and an
action). Saving writes the overlay file atomically, and the next publish carries the new revision. Built-in ids cannot
be deleted, only hidden or retired. The window shows "used by N decisions" from the lane index and the evidence so the
owner can see what a rename affects.

## 6. The desktop

### 6.1 Review tab

- **Lane filter**: a combobox above the grid: All, Undecided, then each lane, Deleted (archived) and Finished. Its counts
  come from the same `review_lanes` projection.
- **Retain** = Keep. It goes to the default lane, unless a lane is chosen from the **Lane ▾** split button beside it
  (the same list as the phone).
- **Discard** = Delete. An optional reason row appears after Discard (the same chips, multi-select, plus Other with a
  note), and it can be dismissed. Discard still moves the file to the one central archive. The reasons go on the
  disposition row.
- **Rework** (the existing disposition) is shown in the Rework lane with `action: desk`. Its evidence row stays
  `rework`, so history is not rewritten and LEARN-JOIN's rule of not counting it holds. A later lane move writes a
  `retain` row.
- No file rewrite anywhere; the reason chips and lane change only append rows (owner decisions 2026-11-15/16).

```
┌ Review ─────────────────────────────────────────────────────────┐
│ Lane [Rework (12) ▾]  Media [Images ▾]   Reasons… Lists…        │
│ ┌────┐┌────┐┌────┐┌────┐                                        │
│ │hand││face││desk││    │   selected: hands · Fix hands (phone)  │
│ └────┘└────┘└────┘└────┘   [Fix hands…] [Open in Reprocess]     │
│                            [Inpaint…]   [Move to ▾] [Mark done] │
│ [Retain][Lane ▾]  [Discard]  [Rework]                           │
│  after Discard: Why? [Face][Hands][Eyes][Anatomy][Other…] [×]   │
└─────────────────────────────────────────────────────────────────┘
```

### 6.2 Desk-only lanes

- **Rework items with `action: desk`** offer **Open in Reprocess** (the existing Review → Reprocess path with
  inpainting). The item counts as started once a job from it is admitted (the existing lineage).
- **Storyboard** lists clips with **Open in Storyboard**, which calls the existing
  `StoryboardSubmissionService.create_from_clip` on the desktop and then writes `done`.
- **Harvest** lists clips with **Harvest Motion…**, which opens the existing harvest window (and the VUX-4 tab once it
  lands). A successful harvest writes `done`.

These are buttons in the Review tab's lane view, so no other tab has to change before VUX-4.

## 7. Learning (LEARN-JOIN, read-only)

LEARN-JOIN already joins each image's current decision to its NJR and counts reason tags (E2). The addition reads only
existing rows:

- **Delete reason shares** per option: of the deletes with reasons for model M and LoRA L at 0.9, the share that named
  Hands. Each reason is compared with the rest of the group, with the same Newcombe and Bonferroni rule and the same
  30-image floor. Below that, the view says "not enough yet".
- **Keep reason shares**: the same for the positives.
- **Lane shares** per option: the share of keeps that went to Rework ("needed fixing"). This is shown next to the keep
  rate. A Keep into Rework **counts as a keep** in the keep rate; the separate "needed fixing" rate tells them apart.
- **Clips**: a count table of clip reasons by engine and workflow (from the clip's NJR). It has no significance rule in
  the first slice, because clips are few.
- Reasons read from `review_reasons`, with a fallback to `review_tags` through the 4.2 mapping. Dropped and retired ids
  are shown under their last label.
- The exclusions are unchanged: nothing writes, and no recommendation, score or proposal reads this. TASTE-SORT may read
  the same projection later; that is its own design.

## 8. The fit with PHONE-CONTROL

| PHONE-CONTROL piece | What REVIEW-LANES uses or adds | Overlap rule |
|---|---|---|
| P0a catalog sections | Two new names, `review_lists` and `lanes` (with `lanes/{id}/{page}`), added to the gateway's closed name list | LANES-A adds them; no P2–P8 package touches them |
| P0a `control_request` | One new control, `lane_op`, with ops `rate_sitting` and `fix_all_summary`. The second is reserved for the combined summary in case per-item prepares prove too slow; see the 11 self-critique. Target `{lane, items: [{library_id, sha256}] ≤ 50}` | LANES-A adds it to the enum, the target union and the registry (`control_unavailable` until LANES-F) |
| P0a descriptors | The Rework lane's **Fix ▸** and **Fix all** reuse the KNOBS sets as they are | none |
| P0b slots | The Lanes row on Review home is a new slot `review.home`. A `lanes` feature registers `#/lanes` and `#/lanes/:id` with `tab: "review"`. The lane action highlight is a bus topic `item:suggest {item, action}` that `features/actions` listens to | `review.home` and `item:suggest` are the one core change, made in LANES-C's small core PR |
| P0b `core/outbox.js` | `amendHeld(key, change)` (chips edit the held record), and an extended `hold` (restarts up to 30 s) | LANES-C; P0b must be merged first |
| P2 CTL-PROMPT | Adds `prompt_edit` to the Rework lane's actions when it lands (a list edit on the PC, no phone change) | P2 owns the action; LANES owns the list |
| P4 CTL-CLIPS | The Clip lane's **Make clip** and the Continue lane's options open P4's clip sheet. Until P4 lands they open today's Make Video and V1-6 Continue | P4 owns the sheet; LANES only links to it |
| P6 CTL-LEARN | Both add RG-170 result adapters (`learning_rating`, `review_scores`) | Separate adapter modules; the registration file format is unchanged |
| P5, P7, P8 | none | — |
| PHONE-FAST d, e | Rework results join compare as today. "Keep the rest" and "Delete this run" become batch shortcuts | LANES-C owns `features/triage` and `features/inbox` edits |

## 9. Packages

Each package is one session and one PR. "Visible" means the owner sees it on the phone or desktop and checks it on
staging (PS-1) before production.

| # | Package | Scope | Files (write scope) | Depends | Test gate | Visible |
|---|---|---|---|---|---|---|
| **LANES-A** | **Contract and PC authority** | Schema `$defs` (decision fields, two section bodies, `lane_op`, receipt `album`); gateway accepts the decision fields, section names and `lane_op` (shape only) and the health feature `review_lanes`; `src/review/review_lists.py` (defaults, overlay, validation, tag mapping); PC parser and apply (4.2, the E5 fix); `src/review/review_lanes.py` (index, rebuild, derived state); publishing both sections | Schema; gateway `{contract,store,sync_app,phone_app}.py` (validation only); PC `review_gateway_{protocol,apply,store,sync}.py`, new `src/review/review_{lists,lanes}.py`; `src/app/phone_control/registry.py` (reserve `lane_op`) | P0a merged | PC: list overlay round trip, retired and unknown ids dropped, tag mapping, re-delete appends reasons, a move counts once, rebuild equals the live index; gateway ASGI: shape refusals, `lane` on a delete refused; `tests/system`, `tests/tools`, PR gate | no |
| **LANES-B** | **Gateway: albums, upload hold, retention pin** | 4.6: add to a Gallery album after upload; defer the upload for `on_leave` lanes; keep lane items' media | gateway `uploader.py`, `immich.py` (no new call), `upload_queue.py`, `store.py` (retention) | LANES-A | `fake_immich`: album found, created and refused; never uploaded twice; hold, then a move uploads; a pinned item is not purged and its clock restarts after leaving | no (shows in Immich, checked in LANES-G) |
| **LANES-C** | **Phone triage: chips, rescue, batch** | Chip row (3.1, 3.2), rescue (3.4), batch select (3.3), album picker (3.6), Keep reasons; core `amendHeld` and hold restart, slot `review.home`, bus `item:suggest` (one small core PR first) | `static/core/{outbox,slots,catalog}.js` (core PR), `static/features/{triage,inbox,compare}/` | LANES-A, P0b merged | e2e: swipe then chip edits the held record (one record sent); chip after the hold sends a superseding record; Undo drops the chips; rescue gives a Keep in Rework; batch 7 with one Undo; old PC (no section) shows the six tags; PHONE-TIMING numbers no worse | **yes** |
| **LANES-D** | **Phone Lanes view** | `#/lanes`, `#/lanes/:id`, counts on Review home, Waiting, Started and Finished, Move to…, Mark done, **Fix ▸** via `item:suggest`, **Fix all N** (N prepares, one combined summary, N confirms), offline overlay of unsent moves | new `static/features/lanes/`, a ≤ 10-line listener in `static/features/actions/` | LANES-C | e2e from fixture sections: counts, move with Undo, Fix all shows one summary and sends N confirms, a changed summary is named, offline moves shown as unsent | **yes** |
| **LANES-E** | **Desktop: lists editor, lane filter, desk lanes** | 5.3 window; Review lane filter, Lane ▾, reasons after Discard; desk-only lane buttons (6.2); `save_disposition` calls `note_decision` | new `src/gui/views/review_lists_window_v2.py`, `review_tab_frame_v2.py` (filter, chips, buttons), `src/review/review_evidence.py` (one call) | LANES-A | Tk tests: the overlay saves atomically and built-ins cannot be deleted; Discard with reasons writes one row and moves to the archive; Retain + lane writes `review_lane`; Open in Storyboard calls the service and writes `done`; the GUI port guards | **yes** |
| **LANES-F** | **Rate lane and Learning** | `lane_op rate_sitting` handler, which registers a `scores` sitting; RG-170 adapter `review_scores` → `build_review_rating_record`; LEARN-JOIN reason, keep-reason and lane shares plus the clip count table | `src/app/phone_control/lane_ops.py`, `src/video/video_eval_rating_task.py` (adapter), `src/learning/decision_rates.py`, `src/gui/views/keep_rates_window.py` | LANES-A | A sitting is registered with the items and criteria; scores land as review ratings; LEARN-JOIN fixtures give reason shares with "not enough yet"; building writes nothing (`mode=ro`) | **yes** (Learning view; Rate tab) |
| LANES-G | **Staging check** (owner, short) | 13 checks below, on PS-1 | none | B–F | owner on staging | — |

**Parallel lanes.**

```
P0a ─▶ LANES-A ─▶ { LANES-B ∥ LANES-C ∥ LANES-E ∥ LANES-F } ;  LANES-C ─▶ LANES-D ;  B–F ─▶ LANES-G
(P0b must be merged before LANES-C)
```

- B (gateway Python), C (phone core and triage), E (desktop Tk) and F (PC phone_control, Learning) touch disjoint files.
  Their shared file is the schema, and LANES-A writes all the `$defs` up front, so none of them edits it.
- D waits for C's core PR (`amendHeld`, `review.home`, `item:suggest`).
- If capacity is short, the value order is C, then A's PC side alone (reasons into Learning), then D, F, E and B.

**Execution class and model.** Standard-high for LANES-A (contract, apply path, persistence projection) and LANES-B
(Immich side effects, retention). Standard for C to F. Claude Code Opus 5.5 High for A and B, Sonnet 5.5 High for C to F;
Codex GPT-6 Astra High and GPT-6.1 Sol High respectively.

**Stop conditions (each package).** Stop if:

- a lane would need its own queue, runner or admission path;
- a decision would need to rewrite a file or archive somewhere other than the central archive;
- the lane index would have to be the authority (it cannot be rebuilt from evidence);
- the gateway would need an Immich call beyond the five permitted;
- a feature would need to edit another feature's directory beyond the stated listener;
- an unknown reason id would have to refuse a decision.

**LANES-G staging checks (PS-1).**

1. Swipe left, tap Hands: one record arrives on the PC, with `review_reasons: ["hands"]`.
2. Swipe right, no chip: the item is in the default lane and in Immich's run album.
3. Keep → Gallery → New album "Test": the asset is in both albums.
4. Keep → Rework: no Immich upload; a move to Gallery uploads.
5. Rescue (Hands → Fix hands instead?): the item is in Rework with Fix hands; nothing queued.
6. Batch 7 → Keep → Rate, then one Undo takes back all 7.
7. Lanes view counts match the desktop filter.
8. Fix all 3 in Rework: one summary, 3 jobs; the results come back to compare; the items move to Finished after
   deciding.
9. Rate these 5: a sitting appears in Rate; submitting empties the lane.
10. Desktop Discard with Face: the file is in the archive and the row has the reason.
11. Rename a reason on the desktop: the phone shows the new label within a minute; old rows keep the id.
12. PC sync stopped: chips and moves still work, and apply once the PC is back.
13. Swipe speed: PHONE-TIMING decision intervals are no worse than before LANES-C.

## 10. Owner decisions (at most five)

| # | Decision | Options | Recommendation |
|---|---|---|---|
| D1 | **Default lane for a Keep with no chip** | (a) **Gallery**: as today, uploaded to the run album and nothing more to do; (b) **Inbox ("Later")**: every untagged keep waits for a destination | **(a) Gallery.** With decisions at 25%, (b) turns every keep into a backlog. "Later" stays one tap away. |
| D2 | **Immich upload for keeps in Rework** | (a) **Hold until it leaves Rework** (or is marked done); (b) upload at once, as every Keep does today | **(a).** A picture kept only to fix its hands should not land in the gallery first. Other lanes upload at once. The flag is per lane and editable on the desktop. |
| D3 | **What the rescue chip does** | (a) **Park it**: keep it in Rework with the fix preselected, nothing queued; **Fix all** later; (b) open the Fix sheet at once (prepare → confirm) | **(a).** One tap and the stream keeps moving, which is what made triage fast. (b) is one tap away in the lane. |
| D4 | **Keep reasons (positives)** | (a) **Behind a "Why? +" chip** on the Keep row; (b) always shown beside the lanes; (c) none | **(a).** The Keep row stays short; Learning gets positives when the owner wants to give them. |
| D5 | **When a lane item counts as done** | (a) **Automatically**, when its result is decided, the album upload is confirmed or the sitting is submitted, plus **Mark done**; (b) only by Mark done | **(a).** Lanes empty themselves as work finishes, and Finished keeps a 7-day trail. |

## 11. Self-critique (one model; not an independent review)

- **Weakest assumption: lanes as re-decisions are cheap enough.** Each move appends a `retain` row with a soft score.
  If any reader counted every row, moves would inflate keeps. Checked at `ca869aa8`:
  - the recommendation engine keeps only the latest disposition per digest (`recommendation_engine._current_dispositions`);
  - `learning_analytics` skips disposition rows;
  - LEARN-JOIN (`decision_rates`) uses the current row;
  - `site_native_review` shows the one row its evidence lookup returns.

  LANES-A re-runs this check and adds a test that ten moves leave every reader's counts unchanged. The evidence file still grows by one row per move, which
  is small next to one row per decision.
- **The lane index is a second table.** I keep it because reading the evidence JSONL every few seconds would not scale.
  It is rebuildable, and the evidence wins. The risk is drift when a writer forgets `note_decision`; the rebuild-equals-live
  test and one writer function (`save_disposition` plus phone apply) limit it.
- **The gateway reads a PC section to decide uploads (D2).** This makes the gateway apply PC policy, the same way it
  already serves the choice catalog. If the owner prefers the gateway to stay policy-free, the alternative is a
  `defer_upload` flag the phone sets from the section, but then a stale phone could upload a Rework keep.
- **Fix all is N prepares.** 50 prepares each compile on the PC. If that is slow, `lane_op fix_all_summary` (reserved)
  can compute one combined summary on the PC, still admitting N item-bound jobs. Measure it first.
- **No inpainting on the phone.** The owner named inpainting as a rework workflow. It needs a mask, so it stays on the
  desk (`action: desk`). A phone mask tool is a separate design.
- **The chip row covers the next item's lower edge.** It sits over the bottom 30% while visible. If the owner finds
  that it hides hands at the bottom of portrait images, the row can be made more compact (one line, scrolling) in
  LANES-C without a contract change.

## 12. Documentation impact (per package, when it lands)

- `REVIEW_GATEWAY.md`: the decision fields and both sections (A), albums, upload hold and retention (B), and the phone
  triage and lanes (C, D);
- the sync schema (A);
- `LEARNING.md` and LEARN-JOIN (F);
- the Review tab documentation and `STATUS.md`'s review line (E);
- `CODE_MAP.md` for each new module.

## 13. Completion report

This design: in the PR body, per `AGENTS.md` section 8. Each package: in its own PR body.
