# UXM-10: recipe states, evidence levels, pin, lock and stamp

Status: open

Design only. It approves and starts nothing: UXM-11 to 16 are contracts here, and each needs its own go.
Code facts and line numbers are from main at `3fbb63450`.

**Decided:** the recipe leads, and its *state* is kept apart from its *evidence level* (D1).
**Open, for the owner:** D5, D6 and D10. Section 1 recommends an answer to each. A contract that depends on one carries
its mark, for example **[D10]**, and must not be built before that answer.

## In short

- A recipe revision has a **state** (what the owner decided) and a **level** (what the records show). Neither moves the
  other.
- "Published" is today's per-model favourite plus a revision number. An edit no longer changes later jobs by itself.
- When a revision is proposed or published, the app notes what it rests on (the **lock**) and later warns if that changed.
- Every new job carries one small **stamp**: which recipe revision, in what state, and what was changed.
- Nothing blocks a run. No new store, compiler, queue or job table.

## 1. The three open decisions

| | Recommended | If the answer is the other one |
|---|---|---|
| **D5** May the owner publish on personal judgment, before any proof? | **Yes.** It sets the state, records the basis "my judgment" and never raises the level. The program itself never publishes | Publishing needs level Accepted first. "Save and use from now on" (UXM-11) must then ask for an Accept too, and the favourites carried over could not be Published as they stand |
| **D6** How do today's favourites carry over? | **Published**, pinned at the revision each resolves to today, at the level the records support (for most: Untested). One act may accept the trusted ones, with the basis "carried over, my judgment" | *As Drafts:* those models fall back to other settings, so jobs change on day one. *All as Accepted:* the level claims something nobody checked. *Left unpinned:* an edit keeps changing later jobs |
| **D10** What is the bar for each level? | **Rendered:** one finished job. **Accepted:** one act by the owner. **Qualified on a worker:** Accepted, plus a clean proof batch there (20 pictures or 5 clips, no failure). A changed model, LoRA or workflow graph lowers it to "to re-check". An engine update only shows a note | *Engine update lowers it too:* each update asks for new proof batches, and the engine version of ordinary Forge pictures must be recorded first. *No batch:* "Production" means no more than "accepted". *Bigger batch:* more GPU time per recipe |

The batch size is a judgment, not a measurement. It catches a broken setup, not a rare fault: a method that fails one
time in ten still passes 20 jobs about 12% of the time, and 5 jobs about 59% of the time.

## 2. Words (UXM-22 applies this table)

The same words on PC and phone. The phone keeps its own rules: picture, clip, "the PC".

| Group | Word on screen | Meaning |
|---|---|---|
| State | **Draft** | Saved, no promise. Every save makes one |
| | **Candidate** | Proposed. Its lock is recorded and checks can run |
| | **Published** | The revision new work uses. One per model for pictures, one per recipe for clips |
| | **Retired** | No longer offered. Old jobs still replay |
| Level | **Untested** | No finished job is recorded for this revision |
| | **Rendered** | At least one job with it finished |
| | **Accepted** | The owner looked at results and accepted it; the basis is shown |
| | **Qualified on** *worker* | Accepted, and a clean proof batch ran there |
| Beside a level | **to re-check** | Something the recipe rests on has changed since |
| Run | **Trial** | No recipe, or an unpublished one, or something outside its allowed changes was altered |
| | **Recipe run** | A published recipe with only allowed changes. Its level is shown beside it |
| | **Production** | A recipe run whose recipe is Qualified on the worker that runs the job |
| No stamp | **not recorded** | An older job. Never guessed |

"Favorite recipe", "default recipe", "in use" and "Recommended" as a state all become **Published**. "Favourite" stays
only for a picture or clip the owner likes. The word has both meanings today: the roadmap row FAVOURITES-FALL is about
liked *results*, not recipes, so UXM-11 does not need to wait for it.

## 3. What exists on main

| Mechanism | Fact |
|---|---|
| Recipe revisions | Immutable files. A reference is `{kind, profile_id, revision}`; `revision: null` means newest valid (`src/generation_profiles/contract.py:460-482`). The store already honours a set revision |
| `favorites.json` | One reference per model (`store.py:544-579`). The service removes the revision of Custom and Learning recipes on purpose: "follows the latest" (`service.py:524-534`) |
| Acts that publish today without saying so | PC favourite button (`src/controller/generation_profile_controller.py:319`); PC save of words and LoRAs (`:386`); phone toggle (`src/app/phone_control/recipe_extras.py:250`); accepting a Learning proposal (`src/learning/proposal_decisions.py:481`); **any** edit of a recipe that is already the favourite |
| Clip recipes | Immutable revisions too (`src/generation_profiles/video_recipes.py:241-279`). No favourite; the form offers the newest |
| Decision rows | `learning_proposal_decision` in the append-only Learning record log (`src/learning/learning_record.py:75`, `:322`): written through to disk; the change is put back if the row cannot be written |
| Freeze | `JobService.submit_njrs` (`src/controller/job_service.py:460`) passes records on unaltered; `_prepare_submission` (`src/queue/job_repository.py:616-629`) serialises and hashes; then the insert (`:659`). The hash covers the whole record, metadata and job id included |
| Record shape | Top-level keys are closed; `provenance.metadata` takes any key (`src/pipeline/njr_core_v26.py`). No `method` key exists today |

**#1418** added the Pictures and Clips tabs on the PC Recipes page; every write there names the revision it was shown
(`expected_revision`), which publishing needs too. **#1424** made the phone's recipe screen offer every fitting LoRA and
changed no contract. **#1410** made clip recipes keep one LoRA's file digest and say when that file is gone or changed:
the lock in small.

## 4. Contracts

### 4.1 Decision rows
Rows live in the **existing Learning record log**. No new `record_kind`: an older app has a closed list of kinds to skip
(`src/learning/learning_analytics.py:244-257`) and would count an unknown one as a result.

- `record_kind: learning_proposal_decision`, inner `kind: recipe_state`, and new decision words: `recipe_proposed`,
  `recipe_withdrawn`, `recipe_published`, `recipe_retired`, `recipe_accepted`, `recipe_carried_over`, `recipe_found`,
  `recipe_undone`. An older app drops a row whose word it does not know (`proposal_decisions.py:171`), so the existing
  words `accepted` and `undone` must not be reused.
- Fields: scope (the model's identity key, or the clip recipe id), the recipe reference with revision, the previous
  reference, the basis (`my_judgment`, `observed_ratings`, `controlled_evidence`), the lock (4.3), the check results at
  that moment, channel, receipt, `undoes`.
- **One act, one row.** Publishing r5 over r4 is one row; that r4 is now Retired is worked out from it.
- They are not evidence: `src/learning/evidence_revision.py` must skip them, as it does `ai_look` rows, or each act makes
  Learning recompute.
- State is worked out from rows and pointer. Neither means Draft. Built-in research profiles show "built in".

### 4.2 The pin
- **Pictures:** `favorites.json` keeps its exact shape; only `revision` gets a number. **Add no other key:** an older app
  rebuilds the file from the three known fields and drops the rest.
- **Clips:** a separate `published_clips.json` in the recipe folder (recipe id to revision). A clip entry must never go
  into `favorites.json`: an older app refuses the unknown kind and then ignores the **whole** file, so every model
  would lose its favourite.
- Every read-change-write of either file holds the store's lock. `set_favorite` does not today, so PC and phone can
  overwrite each other.
- A pinned revision that is missing or unreadable is **named** on screen. The fallback to the built-in profile may stay,
  but never silently.
- Pointer first, then row; the pointer is put back if the row fails, as Learning's accept does today. At start the app
  compares both. If they differ (a crash, or an older app wrote), the pointer wins, because jobs used it, and a
  `recipe_found` row says so.

**An older app** reads a pin correctly and un-pins only the model whose favourite is changed in it. It ignores
`published_clips.json` and offers the newest clip recipe, as today. It reads a job with a `method` block and ignores the
block. Back on the new app, an un-pinned entry is pinned at what it resolves to, with a `recipe_found` row.

### 4.3 The lock
Written into the Candidate and the Publish row:

```
lock:
  schema: 1
  content:    sha256 of the recipe's values, words and LoRAs   (not its name or notes)
  runs:       picture: model profile id + version
              clip:    workflow id + version, graph sha256, dependency list sha256
                       (spec sha256 also noted, never compared)
  files:      [role, name, sha256 or null, size, modified]     model, each LoRA, VAE when the recipe names one
  from:       job id | script | typed by hand | designed test
  may_change: [field names]                                    section 5.2
```

- **Cheap identity.** Use the digest the asset registry or the LoRA library already holds
  (`src/generation_profiles/identity.py:220`, `src/assets/lora_library.py:365`); otherwise name, size and date, marked
  "not verified". Never hash a model file while the owner waits; a background job may fill digests in later.
- **Comparison.** Both digests known: compare only those, so a new date on the same bytes is no change. Otherwise a
  different size or date reads "may have changed".
- **Compare the graph, not the whole workflow spec.** Published specs were re-pinned for governance text, a memory
  warning or a raised frame limit while the graph stayed the same
  (`tests/video/test_pr_comfy_runtime_100_workflow_versions.py:103-117`), so comparing the spec raises false warnings.
  `src/` has no digest function for either; UXM-11 adds one and that test should use it.
- Engine, engine version and worker are recorded on jobs, not locked.

### 4.4 The stamp
One block, `provenance.metadata["method"]`:

```
method:
  schema:       1
  kind:         picture | clip | sequence | edit
  origin:       new | replay | variation | experiment
  recipe:       {kind, id, revision, digest}      digest = the lock's "content"
  no_recipe:    none | mixed | unknown            only when recipe is absent
  state:        draft | candidate | published | retired | built_in
  level:        untested | rendered | accepted    left out when not worked out yet
  qualified_on: [worker labels]
  runs:         {profile or workflow id, version, graph digest for clips}
  lock:         same | not_compared | [names of what differs]
  changed:      [field names]
  outside:      [field names]
```

- **Names, not values:** the values are in the record, and the recipe revision is immutable. Lists hold at most 24 names,
  then a count. The block stays under 1 KB of JSON. One existing test caps a whole record at 60,000 characters
  (`tests/pipeline/test_outpaint_frozen_310.py:131`).
- **`changed`** compares the job's frozen values with what the recipe alone gives *after the model's rules*; a value a
  rule always replaces is no change by the owner. `outside` is `changed` minus the allowed list.
- **`qualified_on` is a list** because the worker is only certain when a job is claimed (`jobs.worker_id`).
- **State and level are those at the moment the job was built.** For a previewed job that is the Preview.
- **No search at queue time.** The builder reads a small table in memory, refreshed in the background. If it is not
  ready, `level` is left out.
- **The summary's source list does not go into the record.** UXM-05's design keeps it for the preview only. The stamp
  needs one thing from it while the job is built: the names of the fields that differ from the recipe. So UXM-12 follows
  UXM-05's PC part.

**Who writes it.** One helper builds the block, and each builder puts it into the metadata of the draft it hands to
`compile_njr`. It is **not** added in `compile_njr` or `derive_njr`, which cannot know the recipe, nor in record loading or
admission, which would change stored records or make the queued job differ from the preview.

**Proof that it is there before the freeze.** Records are immutable, `submit_njrs` alters nothing, and the hash is taken
after it. `tests/golden/test_njr_admission_baselines.py` already shows for 11 routes that the queued record equals the
built one. UXM-12 adds a test per row below, a ratchet that every module calling `compile_njr` uses the helper or is
listed with a reason, and a log line (never a refusal) in `submit_njrs` for a new job without a block.

| Path | Built in | Recipe known there today? |
|---|---|---|
| PC Pipeline | `prompt_pack_job_builder.py:870` | Only if it adds words or LoRAs. The Profile strip knows it and must hand it to the pack draft |
| Packs × models | `pack_model_batch_service.py:530-567` | Yes, `batch.cell.recipe` |
| PC clip | `video_workflow_njr_builder.py:1180-1184` | Yes: id, revision, edited; no kind |
| Phone: pack, clip, edit, "more like this" | `run_pack.py`, `site_phone_video.py`, `use_picture.py` and others | Yes, `phone_control.recipe` (`review_gateway_actions.py:262-300`); an untouched action names none |
| Batch file | `src/app/batch_inbox/planning.py:531-602` | The planner loads the exact revision but records no reference |
| Storyboard, continue | `storyboard_submission_service.py:427` | Yes, as provenance only |
| Sequences | `sequence_job_build.py:93`, `two_shot_clip.py:208`, `whole_driver_clip.py:381` | Not checked; UXM-12 checks first |
| Learning | `ordinary_njr.py:107-119`, `learning_njr.py:60`, `fix_strength.py:736` | No; `origin: experiment` |
| Replay, variation | `replay_njr_compiler.py:131-172`, `history_variation_compiler.py:378-399` | From the parent; see below |
| Upscale, face pass, mask edit | `reprocess_builder.py:210` | No; `no_recipe: none` |
| SVD, movie, character training, command line, photo optimise, evaluation, Mac pictures | one builder each | No; `no_recipe: none` |

**Traps UXM-12 must handle**
1. *Clip experiments* refuse arms that differ outside the tested setting
   (`src/video/video_workflow_experiment.py:189-221`). `changed` would differ per arm, so that comparison must leave
   `method` out, as it does `learning_context`.
2. *Learning on existing pictures* replaces the metadata (`src/learning/ordinary_njr.py:117`): write the block after it.
3. *Upscale and face pass* store extra metadata twice (`src/pipeline/reprocess_builder.py:328-344`): write the block at
   the end with `with_provenance_metadata` (`src/pipeline/policy_warnings.py:180`), before the record is shown or queued.
4. The block must not depend on phone or PC, one job or a batch of one, or an id or time made while building.

**Replay.** A replay runs the parent's frozen values, so it copies the parent's block **as it was then** and sets
`origin: replay`. A replay of a job without a block gets none and reads "not recorded". A replay is never Production and
never raises a level. A *variation* works out `changed` and `outside` again.

## 5. Rules

### 5.1 Levels **[D10]**

| Level | Reached by | What counts |
|---|---|---|
| Rendered | One finished job | A stamped job of this revision with `outside` empty, not a replay. An older clip job counts if it names this revision and was not edited. Older picture jobs do not count |
| Accepted | One act with a basis | Belongs to the revision; a new revision starts again |
| Qualified on *worker* | Accepted + clean proof batch + lock unchanged | 20 picture jobs or 5 clip jobs queued as one batch; all finish on that worker; none failed, was retried or cancelled |

- **Lowered to "to re-check"** by a changed model, LoRA, VAE, graph or workflow dependency. The old level stays readable.
  It clears when the file is back, or by a new Accept (for Accepted) or a new proof batch (for Qualified).
- **Not lowered by** an engine update, a new date on the same bytes, a workflow text change, a renamed recipe, or low
  ratings. Low ratings are shown, not judged.
- **Engine update:** a note "qualified on an earlier engine version" where versions are known. Clips record the ComfyUI
  version. Ordinary Forge pictures record neither engine version nor model digest, so they can show no note yet.
- **Publishing never changes a level, and a level never publishes.**
- **Designed test (UXM-18).** Saving the winner makes a Candidate, with the test as its origin. The Accept dialog then
  offers the basis "controlled evidence" and links the result; the owner still presses it. The winning arm's jobs count
  as Rendered only if the content digest of what they ran equals the new revision's.

### 5.2 Starting list of allowed changes

| Kind | May change |
|---|---|
| Picture, edit | prompt, negative prompt, seed, size, source, mask, edit blocks (outpaint, ControlNet): the list batch files use (`ImageRecipeIntent`, `src/app/batch_inbox/schema.py:210`) |
| Clip | source, prompt, seed, length within the workflow's limits |
| Sequence | as clip, plus the number of segments (new here) |

Everything else a recipe sets is fixed: model, LoRAs and strengths, sampler, scheduler, steps, CFG, the recipe's own
words, passes, workflow. The owner may shorten or extend the list per recipe; it is part of the lock. No number ranges to
begin with.

### 5.3 Recipe against a pack's saved settings
Today a pack's own settings for the model family beat the recipe; otherwise the recipe beats the pack's general settings
(`pack_run_settings.py:75`, `:174`; `pack_model_batch_settings.py:118-160`). The rule:

1. **The owner chose the recipe for this run** (opened it, "Use these settings", a batch file that names it): the
   recipe's fixed values win, and the summary names each pack value set aside. Choosing the pack's value instead makes
   the run a Trial that names the field.
2. **The recipe only came along as the model's published one:** today's order stays, so no result changes. If a pack value
   beats a fixed recipe value, the run is a Trial and the summary names the field.

Neither case is silent, and UXM-12 changes nothing that runs. For packs, case 1 is new behaviour. It arrives only with
the form that lets the owner choose a recipe for a pack run (UXM-14).

### 5.4 A phone request that waits for the PC
It uses **the revision named when it was sent**, even if another was published since.
- Already true for a clip or edit whose recipe was applied on the phone: the *values* travel with the request.
- Not true for a pack run: the recipe is looked up when the request arrives (`src/controller/recipe_extras_service.py:164`;
  `RG-160_offline_phone_queue.md`, "Settings at run time"). The request must carry the published reference (UXM-11). An
  old page sends none and gets today's behaviour.
- If that revision is gone, the request is refused with the reason; the newest never takes its place. If it is only
  Retired, it runs, and the stamp says so.

### 5.5 Carrying over today's favourites **[D6]**
1. Copy `favorites.json` beside itself before the first change.
2. Pin each entry without a revision at the one it resolves to now, so the next job is the same as before.
3. Write one `recipe_carried_over` row per entry, as one batch. Its id is derived from model, recipe and revision, so a
   second run adds nothing.
4. An entry whose recipe is missing is left alone and named.
5. The level comes from the records. Pictures have no stamps before UXM-12, so almost all start Untested.
6. All other recipes are Drafts. A clip recipe with no published revision still offers its newest.

## 6. Acceptance contracts

Common to all: PC and phone in one package or a named pair of pull requests; help text for each new control; warn, never
block; no stored job is rewritten. Suggested order: UXM-05 (PC part), 11, 12, 13, 15, 14, 16.

### UXM-11 Pin and lock **[D5: second button]** **[D6: the move]**
**Gives:** an edit never changes later jobs until the owner publishes it.
1. A recipe is published at r1 and edited to r2: the next job uses r1, on the PC, in a batch and from the phone.
2. "Save" makes a Draft and moves nothing. "Save and use from now on" publishes after one line naming the revision it
   replaces. Nothing is ticked beforehand. Every act listed in section 3 follows this.
3. Publishing names the revision shown and is refused if the recipe changed meanwhile.
4. Publish, retire and undo each write one row. Undo restores the previous reference **with its revision** and is refused
   if the pointer has moved since. Today it compares kind and id only (`proposal_decisions.py:562-566`).
5. If the row cannot be written, the pointer is back where it was.
6. Two writers at once lose no entry.
7. The move is safe to run twice; an interrupted move finishes at the next start.
8. A fixture `favorites.json` with pins is read by today's code: same recipes, no entry lost.
9. A Candidate or Publish row holds a full lock; no file is hashed on the way.
10. "r5 is newer than the published r4" is shown on both surfaces.
11. A phone pack request carries the reference, and a gone revision is refused by name.
12. Accepting a Learning proposal still publishes, now pinned at the exact revision. UXM-13 changes that step.

**Not:** comparing the lock when queueing. **Say in the help:** "Save" alone no longer takes effect at once.

### UXM-12 One stamp on every new job
**Gives:** every new job says which recipe revision it used, or that it used none.
1. One test per row of the table in 4.4: the right block is there, and the queued record equals the built one.
2. **Identity test:** stored old records load, hash to their stored identity and gain no block, and a follow-up from an
   old picture still verifies (`src/app/site_phone_followup.py:134-171`).
3. **Execution test:** a fixed set of requests gives the same values before and after, leaving out ids, times, drawn
   seeds and the new block. The baseline comes from main before the change. The set is that of UXM-05's first guard
   (plain SDXL, override on, family settings, recipe, Klein, Turbo, Z-Image, matrix, phone values, batch) plus a clip, a
   sequence and an edit. `run_pack._fingerprint` is the model but skips prompt text, so go wider.
4. Each of the four traps has a test.
5. Readers take the old partial stamps and the new block; a missing one reads "not recorded".
6. The block is under 1 KB for the largest fixture.
7. A count query shows every new job stamped, except replays of jobs that had no stamp.

**Until UXM-15** `lock` is `not_compared` and `level` is left out. The card asks for the level at once, but it can only be
worked out after UXM-13 and 15, and a guess would be frozen for good.

### UXM-13 States and levels on both surfaces **[D5]** **[D10: Accept]**
1. Each arrow (propose, withdraw, publish, retire, accept) writes one row and can be undone.
2. PC and phone show the same state and level for the same revision; the phone contract test passes, and an older page
   gets no field it cannot read.
3. Every result card has one "Use these settings" action. It makes a Draft from the job's frozen values.
4. Accept asks for the basis and shows the results it rests on. One act can accept several carried-over recipes **[D6]**.
5. Publishing an Untested recipe works and says "Untested" in words **[D5]**.
6. Accepting a Learning proposal makes a Candidate and offers "use from now on" as a second, separate step.
7. "Production" appears nowhere on a recipe that is not Qualified.

### UXM-14 Trial, recipe run or Production **[D10]**
1. One function works the label out from the stamp, for summary, queue, history and phone. It is stored nowhere.
2. Published with `outside` empty: recipe run, with the level. One field outside: Trial, and the field is named.
3. Production also needs a clean lock and Qualified on the worker that ran the job. Before a worker is known it shows
   only if every worker that may take the job is qualified.
4. A form opened on a published recipe shows the allowed changes, with "Change more settings…" for the rest. No control
   disappears for good.
5. Rule 5.3 case 1 holds, and the summary names what was set aside.
6. A job without a block shows no label. The filter has "not recorded".

### UXM-15 Levels and checks **[D10]**
1. Each level and each check has a passing and a failing fixture.
2. Four checks without the GPU: the same request twice gives the same values; both ends of the allowed changes compile;
   files are present; the lock matches.
3. Swapping the model or a LoRA under a published recipe gives a warning that names it, sets "to re-check" and is written
   in the job's `lock`. The job still runs.
4. **No false warning** for a new file date with a known, equal digest; a re-pinned spec with the same graph; a renamed
   recipe; an engine update. Shown warnings are counted, so false ones can be seen.
5. The proof batch is an ordinary batch the owner starts; one failure means no Qualified.
6. Publishing with a failed check records the warning and proceeds **[D5]**.
7. The rating set for a Candidate appears in the phone's To Rate.
8. Queueing a job searches no history.

### UXM-16 Results per recipe revision
1. Per revision: jobs, failures, keep rate, median time, on PC and phone, from fixtures.
2. Jobs without a stamp are one line, "not recorded"; stamped jobs without a recipe are another, "no recipe".
3. Trials of a recipe are counted apart from its recipe runs. Replays count as jobs, not in the keep rate.
4. Takes over ANALYTICS-3 and CATALOGUE-VIDEO-RATINGS.

## 7. Tests that pin a job record

From a survey of `tests/`, `tools/`, `docs/schemas/` and `scripts/`; no test was run. The survey found no literal hash
of a *newly built* record: every literal record hash belongs to a stored old one.

**Change on purpose** (regenerate and read the diff: only `method` may differ)
- `tests/golden/njr/*.json`, except `refusals_*.json` (no records) and `replay_single_clip_pre_p1b.json` (below).
  Regenerate with `STABLENEW_UPDATE_GOLDEN=1` on `tests/golden` only. Owners: `test_njr_golden_p4_2.py`,
  `_generation.py`, `_learning.py`, `_derivation.py`, `_reprocess_video.py`.
- `tests/golden/story_mix_1_prompt_takes.json`, owned by `tests/controller/test_story_mix_1_prompt_golden.py`. The switch
  does not reach it; run that module as a script.

**Must not change: the guards for old records**
- `tests/queue/test_worker_choice.py:36-58`: three stored jobs with literal hashes. The strongest one.
- `tests/golden/test_njr_golden_reprocess_video.py:218-252`: a stored clip with a literal hash, and its replay. If this
  golden moves, the replay rule of 4.4 is broken.
- `tests/regression/test_snapshot_regression_v2.py`; in `tests/pipeline`: `test_njr_core_v26.py:191`,
  `test_zimage_img2img_rework.py:432`, `test_njr_continuity_story_plan_roundtrip.py:45`;
  `tests/video/test_video_admission_contract.py:316`; `tests/migrations/test_sqlite_job_importer_running.py:133`.

**Fail if the block is written in the wrong place**
- In `compile_njr`: `tests/pipeline/test_njr_compiler.py:132`. In `derive_njr`: the same file `:384` and `:400`, and
  `tests/pipeline/test_replay_run_plan_v2.py:155`, `:167`.
- At admission: `tests/golden/test_njr_admission_baselines.py:30`,
  `tests/learning_v2/test_njr_preview_run_equality_p42d.py:120`, and the preview-equals-stored tests in
  `tests/controller`, `gui_v2`, `pipeline`, `integration` and `queue`.

**Fail if the value depends on something it must not**
- Phone or PC: `tests/gui_v2/test_phone_clip_parity.py:133-248`; in `tests/app`:
  `test_review_gateway_rework_settings.py:247-265`, `test_phone_control_packs.py:210-235`, `test_phone_paint_part.py:114`.
- Batch or single: `tests/app/test_phone_control_clip_batch.py:152`.
- Whether a default was stated: `tests/controller/test_pack_run_settings.py:179`;
  `tests/video/test_vux6_driver_length_modes.py:629`.
- Other equal compiles: in `tests/app`: `test_pack_model_settings.py:120`, `test_phone_control_pack_variations.py:84`,
  `test_phone_picture_loras.py:190`; in `tests/controller`: `test_pack_model_batch_pack_settings.py:76`,
  `test_model_recipe_extras.py:203`, `test_pack_model_batch_n5.py:207`;
  `tests/pipeline/test_prompt_pack_adaptation_140.py:189`; in `tests/tools`:
  `test_acceptance_intent_digest_145.py:47`, `test_img_forge_100_acceptance_driver.py:257`.

**Not tests, but affected:** approvals of a compiled plan hash whole records and go stale once UXM-12 lands. Finish or
renew them: `tools/acceptance/img_forge_100_acceptance.py:205`; in `tools/qualification`: `adetailer_study/jobs.py:265`,
`klein_comfy/study.py:191`, `zimage_img2img/plan.py:253`.

The list may miss a few parity tests, so UXM-12's hosted run covers all of `tests/`.

## 8. Not settled here

- A batch-file recipe job takes the recipe's settings but not its own words and LoRAs (`planning.py:531-602`, read, not
  run). That is a gap to close apart from the stamp; until then such a job names them in `outside`.
- Recording a Forge version and a model digest on ordinary pictures: needed only if D10 lets an engine update lower a level.
- How long the background digest of a large model file takes: not measured.
