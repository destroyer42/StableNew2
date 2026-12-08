# LEARN-PAIR: learning which clip recipe the owner prefers for which picture (design)

Status: open

Status: **approved by the owner 2026-12-05** (OD-P1 to OD-P12, each recommendation as written; the owner also said
"Learning redesign OD-3 can be ignored"). Stage 1 is merged 2026-12-05: P1a (#709), P1c (#714) and P1b (#717), see "Result (2026-12-05)" at the end (the backfill was applied on the live records: 3068 link rows). P1a is `src/learning/clip_pairs.py`, `framing_rules.py`,
`clip_pair_sources.py`, `clip_pair_summary.py`, `tools/learn_pair_report.py`; P1c is the Clip pairs pane and digest findings (LEARNING section 3.28); every Stage 2 and Stage 3 package is not built, and
each still needs its own start. Stage 2 waits on the owner's decision on P1a's measured report (OD-P5). Nothing
here authorizes a GPU run.
Written by Claude Code on 2026-12-05 from the repository at `origin/main` `b2b8db28`. Nothing was run against the
app, the job database, ComfyUI or the GPU; the code and documents named below were read, and the one data figure used
(section 8) is quoted from LEARN-LOOP section 2.1, not re-read. One model wrote it; section 10 is self-critique, not an
independent review.

## 0. Summary

**The owner's request (2026-12-05, verbatim):** "Is there a way to match the original txt2img prompt for an image to the
motion prompt/recipe that was used to make a movie clip to start teaching/learning my preference, so in the future I could
automate making movie clips based off the image composition and prompt itself? That way I could do batch txt2img and
movie clips in one step." The owner approved a design document first.

**Answer: yes, in three stages, each useful on its own and each stoppable.**

- **Most of the parts exist.** A clip job's frozen NJR already holds the motion words, the motion preset, the engine and
  workflow version, the helper LoRAs, the length and (when a recipe was applied) the recipe id. The owner's verdicts
  already exist as Keep/Delete, the CR-2 clip ratings and the CR-3 Best of group. A picture already carries its job id in
  its own metadata and its job's NJR holds the txt2img prompt, model and size. What is missing is the **join**:
  a clip job records its source picture's path and, only for batch jobs and hand-offs with lineage, its hash; it does
  not record the picture's job or prompt (section 2.2).
- **Stage 1, Pairing record (data only).** One pure reader joins clip, picture and verdict into a *pair*; a report
  shows how many join and why the rest do not (before anything else is built); a completion hook and a backfill record
  the one link that decays (the picture's identity) as a small `clip_pair_link` row; a Learning pane shows what
  was kept for which kind of picture, under CR-5's rules ("not enough yet" below 20, "rated while seeing the model",
  never mixed with blind results). Three PRs.
- **Stage 2, Suggest a recipe for a new picture.** A deterministic, rule-based matcher (closed framing vocabulary, then
  prompt-word overlap) proposes a recipe from the owner's kept pairs, with the reason and the support count, shown
  beside today's Motion ideas on the desktop and in the Make clips sheet on the phone. Suggestions only; the owner
  accepts; nothing changes a default. Optionally seeds the AI "Motion ideas" with kept examples. Three PRs and one optional.
- **Stage 3, Pictures and clips in one step.** The queue cannot hold a clip job that depends on a picture that does not
  exist yet (no waiting state; the builder needs the picture file and its hash; the NJR is immutable). The recommendation
  is **clips are compiled and queued when the pictures exist**: when the batch finishes, or when the owner keeps a
  picture. The plan travels inside the picture jobs' NJR, so there is no new queue, store or lifecycle. Three PRs.
- **Safety.** Privacy by construction: no prompt text is copied into any new record; text stays in the NJR and the
  picture and is read on demand. Suggestions are labelled, never trained on their own output, and the first slice
  needs measured data volume before Stage 2 starts.

| Stage | Package | What the owner gets | Needs | Estimate (product + tests, lines) |
|---|---|---|---|---|
| 1 | **P1a** Pair reader and report | `python -m tools.learn_pair_report`: how many clips join to a picture and prompt, and why not. Writes nothing | none | 550 + 450 |
| 1 | **P1b** Link row, forward provenance, backfill | Every finished clip records its picture's identity; older ones are linked once | P1a | 400 + 350 |
| 1 | **P1c** Learning view | What You Keep gets a **Clip pairs** pane; the digest lists the findings | P1a (P1b for full coverage) | 450 + 350 |
| 2 | **P2a** Matcher | Pure, deterministic proposal with reason and support | P1a, and the data gate (OD-P5) | 500 + 450 |
| 2 | **P2b** Desktop suggestion | **Use my usual** beside Motion ideas; provenance `pair_suggestion` | P2a | 450 + 350 |
| 2 | **P2c** Phone suggestion | Per-picture proposals in the Make clips sheet; reopens OD-B7 in its data-driven form | P2a, PB-2 | 500 + 400 |
| 2 | **P2d** (optional) Seed Motion ideas | The AI sees up to 3 kept examples | P2a | 250 + 200 |
| 3 | **P3a** Per-picture overlay in the batch service | One clip batch whose pictures take different motion words | none (helps PB-2 too) | 400 + 350 |
| 3 | **P3b** Pictures then clips, desktop | "Then make clips: every picture" with a preview and a plan inside the jobs | P3a | 650 + 500 |
| 3 | **P3c** Kept trigger and phone | "Only pictures I keep"; phone pack-run sheet and Do menu | P3b, P2c | 600 + 450 |

Owner decisions are in section 11 (OD-P1 to OD-P12). The first stop is after P1a: its report measures the real join
rate and the real number of kept pairs, and the owner decides whether Stage 2 is worth starting (OD-P5).

## 1. The request, and what "learn my preference" can honestly mean

The owner makes a picture (txt2img), chooses to animate some, picks motion words or a preset, an engine and a length,
then keeps, deletes or rates the clip. Each of those choices is a **pair**: *this kind of picture* -> *this recipe* ->
*this verdict*. With enough pairs, the app can say "for pictures like this, you usually keep this recipe" and later queue
that recipe without being asked.

What this is not: a controlled experiment. The owner picks which pictures to animate and sees the model while rating
(CLIP-REVIEW section 7). The evidence is observational, like What You Keep (LEARNING section 3.20). It can say what the
owner **chose and kept**; it cannot say why, or what would have worked better. That sets the rules for every stage:
counts with their limitation text, suggestions only, and the owner's confirmation before anything is queued.

## 2. What exists today (checked in code at `b2b8db28`)

### 2.1 Parts that are in place

| Capability | Where (file: symbol) | Limit that matters here |
|---|---|---|
| A clip's recipe frozen in its NJR: `extra_metadata.video_workflow` holds `workflow_id`, `workflow_version`, `backend_id`, `helper_loras`, `frame_count`, `fps`, `approximate_seconds`, `motion_intent`, `recipe`, `source_preparation`, `source_identity`, `batch` | `src/video/video_workflow_njr_builder.py` `VideoWorkflowNjrBuilder.build_job` | `motion_intent` exists only on jobs made after V1; `recipe` only when a recipe filled the form |
| Motion words and preset record: `{intent, preset {id, version, modified}, motion_phrase, basis, duration}` | `src/video/motion_intent.py` `normalize_motion_intent_record` | Provenance only: admission and replay never read it |
| Recipe record `{id, revision, edited keys}` | `src/video/clip_recipe_apply.py` `normalize_recipe_record`, `RECIPE_FIELD` | The recipe's **values** are not frozen; deleting a library recipe removes every revision (`src/generation_profiles/video_recipes.py`). The NJR's own effective values are the record |
| Clip verdicts: Keep/Delete with reasons; the job of a clip by run manifest or recorded output; one-time backfill of `review_job_link` rows | `src/learning/decision_rates.py` `read_current_decisions`, `decision_reasons`; `src/review/clip_job.py` `clip_source_job`, `plan_job_links`; `src/video/storyboard_import.py` `resolve_published_clip` | A clip decision names its job only when the repository or manifest proves it (DATA-HOLES) |
| CR-2 ratings (Motion, Action, Prompt, Same person; unset is never good), CR-3 `group`, `best`, `group_size`; one row per `(job_id, artifact_sha256)`, latest revision | `src/review/clip_review.py` `read_clip_reviews`, `SavedClipRating`, `CATEGORY_VALUES` | Rated while seeing the model (`blind: false`) |
| CR-5 rules: `MIN_RATED = 20`, `MIN_GROUPS = 8`, `NOT_ENOUGH`, `LIMITATION`, latest revision counted once, seed-only groups left out, categories never combined | `src/learning/clip_review_tallies.py` | Per engine and workflow only; knows nothing of pictures |
| Digest findings of class `video`, each with a limitation line | `src/learning/learning_digest.py` `_clip_findings`, `_clip_review_findings` | Findings only: nothing proposes (OD-C5) |
| Kept-clip motion phrases ranked "worked in k of n"; clip -> job -> NJR -> phrase; verdict = Keep, or 4-5 rating; shared by phone and desktop | `src/video/motion_prompt_ideas.py` `ClipVerdict`, `phrase_of_snapshot`, `rank`, `MotionPromptSource` | Ranks phrases **globally**; never looks at the picture |
| AI "Motion ideas": 1 to 3 phrases for one reduced picture | `src/ai_assist/contracts.py` `SuggestionKind.MOTION_IDEAS`, `PICTURE_KINDS`; `src/ai_assist/framing.py`; `src/video/motion_prompt_ideas.py` `ideas_request` | One picture at a time; no kept examples in the request |
| A picture's own recipe from its metadata (prompt, negative, model, stage, generation config); its job id | `src/pipeline/reprocess_config.py` `extract_reprocess_baseline`; `src/pipeline/output_naming.py` `recorded_naming`; `src/utils/image_metadata.py` `ImageMetadataContractV26.KEY_JOB_ID` | An embedded payload can be omitted when large (`KEY_PAYLOAD_OMITTED`); then the job id and `history_ref` remain |
| A picture job's prompt, model and size in its NJR: `txt2img_prompt_info.final_prompt`, `final_negative_prompt`; `width`, `height`; LoRAs, sampler, steps, CFG, PromptPack row | `src/pipeline/njr_core_v26.py` `StagePromptInfo`, `NormalizedJobRecord.width/height`; `src/learning/decision_rates.py` `job_facts` | `job_facts` deliberately keeps **no prompt text** |
| Walking back from a clip or rework to the job that had the pack and prompt, at most 4 hops | `src/review/output_info.py` `OutputDescriber._lineage_pack`, `MAX_HOPS` | Read-only description, not a reusable join |
| Subject count from prompt text; a closed framing vocabulary (`full_body`, `upper_body`, `partial`, `unknown`) and viewpoint | `src/prompting/prompt_intent_analyzer.py` `classify_subject_count`; `src/video/motion_alignment_compatibility.py` `SubjectObservations` | Framing there is **operator-reported**; nothing reads it from a prompt or a picture |
| The multi-picture clip batch (1 to 25 desktop; 50 phone) with one descriptor `stablenew.batch.v1`, assess -> preview -> admit once | `src/video/video_workflow_batch.py` `VideoWorkflowBatchService`; PHONE-BATCH PB-2 (`clip_batch`) | One workflow and **one set of settings** for all pictures |
| A finished-job hook at composition, with a backfill for jobs it missed | `src/controller/job_service.py` `register_completion_handler`; `src/review/rework_results.py` `attach_rework_recorder`, `record_missing_rework_results` | The pattern for Stage 1 and Stage 3 |
| A batch is a logical grouping read from the NJR's frozen metadata, not a stored entity | `src/queue/batch_membership.py` | Nothing in the queue knows about a plan |
| Content visibility (SFW mode redacts prompt-bearing text and withholds thumbnails) | `src/controller/content_visibility_resolver.py` (`REDACTED_TEXT`); LEARNING section 3.14, Prompt x Model Matrix (SFW mode withholds thumbnails and prompt text) | Desktop only; the phone page is the owner's own view |

### 2.2 The join: what a clip job knows about its picture

The question was whether a clip job's provenance already reaches the picture's own txt2img prompt, or only its path.
**Only its path, in the common case.**

| What a clip job records about its source picture | Where | When it is there |
|---|---|---|
| The original picture's path and the prepared copy's path | `config.video_workflow.source_preparation.original_source_path`, `workload.input_image_paths[0]` | Always (the prepared copy carries no StableNew record, which is why `original_source` in `output_naming.py` reads the original) |
| The original's SHA-256, the prepared SHA-256 and, when a hand-off supplied it, `source_job_id` and `source_artifact_id` | `extra_metadata.video_workflow.source_identity` (builder: `if batch is not None or any(trusted_lineage.values())`) | Multi-picture batches and Make Video hand-offs from History/Review (`video_actions.py` passes `{"source_job_id": job_id}`; the phone passes `{"source_artifact_id": "sha256:..."}` only). **Not** for a single clip made from a hand-picked file |
| The original's SHA-256 | `config.video_workflow.reference_identity` | Only exact-motion workflows (`requires_exact_motion`) |
| The picture's prompt, model, size | nowhere | Never copied. The clip's own `video_workflow.prompt` is the clip prompt (the picture's prompt only when the owner left Prompt empty or kept the filled-in one) |
| The picture's **txt2img** job | nowhere | `source_job_id` names the job that wrote the file the owner picked. For a picture that went through ADetailer or upscale that is the **re-work job**, not the txt2img job, so the walk back to the prompt-bearing job is needed (the `_lineage_pack` hops) |

What does join, with I/O: the picture file at that path, **if it is still there and unchanged**, carries `stablenew:job_id`
and (usually) its payload; the job id leads to the picture job's NJR in the repository (`JobRepository.read_snapshots_for_jobs`,
read-only, as `decision_rates` does). Files move: Discard archives into `output/_archive`, a Keep may be copied elsewhere.
So the join works today by reading files and degrades as they move. That is why Stage 1 first **measures** (P1a) and then
**records the link while it is provable** (P1b).

Four facts that shape the design:

1. **The recipe side is rich; the picture side is thin.** Everything the owner chooses for a clip is in the NJR. Nothing
   about the picture is, except a path.
2. **Learning never keeps prompt text.** Decision rows carry digest, job id, model, sampler, steps and CFG; `job_facts`
   says "no prompt text is kept". Prompts live in NJR snapshots and picture metadata only. Stage 1 keeps that property.
3. **There is no per-picture recipe suggestion today.** The phone's batch Make clips applies one set of settings to all
   pictures and each picture's own prompt; per-picture AI suggestion was deferred (PHONE-BATCH OD-B7, accepted 2026-12-01).
   `MotionPromptSource` ranks kept phrases globally.
4. **A clip is made from one picture, but a picture may have several clips.** Variant groups (CR-3) are exactly the
   owner choosing between recipes on one picture. They are the strongest evidence the data holds, and a count of
   clips would let one favourite picture dominate; the unit of support must be the picture.

## 3. Stage 1: the pairing record (data only)

### 3.1 What a pair is

One pair per **clip** (a clip job's output file, keyed `(job_id, artifact_sha256)` as CR-2 does), joined to its source
picture. A clip that cannot be joined is still counted, as unjoined, with the reason.

| Field | Read from | Status today |
|---|---|---|
| **Picture** | | |
| Picture bytes (SHA-256) | `source_identity.original_sha256` / `reference_identity.original_sha256`, else the hash of the file at `original_source_path` *now* | Partly (section 2.2) |
| Picture's own job and its txt2img ancestor | embedded `stablenew:job_id` (`recorded_naming`), else `source_identity.source_job_id`; then `source.parent_job_id` or the input picture's embedded id, at most 4 hops, until a job with `txt2img_prompt_info` | Derivable; not recorded |
| Positive and negative prompt (read on demand, never copied) | the ancestor NJR's `txt2img_prompt_info.final_prompt`, `final_negative_prompt`; else `extract_reprocess_baseline` from the picture | Present; read at match time only |
| Model; sampler, steps, CFG; LoRAs and embeddings; PromptPack row | `decision_rates.job_facts` | Present |
| Size and aspect | ancestor NJR `width`, `height`; else the file's pixel size. Aspect is bucketed (portrait, square, landscape) | Present |
| Framing and subject count | derived from the prompt (section 3.4) | New |
| The picture's own verdict (kept, deleted, undecided) | `review_disposition` row for the picture bytes (`read_current_decisions`) | Present |
| **Recipe** | | |
| Engine, workflow id, workflow version, backend | `video_workflow.workflow_id/workflow_version/backend_id`; `decision_rates._video_engine` | Present |
| Motion preset (id, version, modified) and motion words | `video_workflow.motion_intent` | Present for jobs after V1; older jobs have none (the pair says so) |
| Clip prompt, negative | `config.video_workflow.prompt`, `negative_prompt` | Present; read on demand |
| RECIPES-3 recipe id, revision, edited keys | `video_workflow.recipe` | Present when a recipe was applied; values not frozen |
| Length (frames, fps, seconds) | `video_workflow.frame_count`, `fps`, `approximate_seconds` | Present |
| Helper LoRAs (ids, per-half strengths) | `video_workflow.helper_loras` (`HELPER_LORAS_KEY`) | Present when used |
| Smoothing, finishing (trim, loop, upscale) | `video_workflow` finishing record; smoothing warning | Present; recorded, not suggested in v1 |
| How the clip was made (single, batch member, variant of a group, re-run, continuation, sequence, storyboard, driving video) | `provenance.metadata.batch`, `parent_job_id`, `source.kind`, `pose_video`, `sequence`, `continuity_link` | Present; decides whether a pair teaches (section 3.3) |
| **Verdict** | | |
| Keep or Delete, favourite, reasons | `read_current_decisions`, `decision_reasons` (clip's `source_job_id` per DATA-HOLES; `review_job_link`) | Present |
| CR-2 categories, `group`, `best`, `group_size` | `read_clip_reviews` | Present |
| Overall 1-5 rating (older desktop and experiment ratings) | `review_tab_feedback.user_rating_raw`; `video_workflow_quality_rating` (as `motion_prompt_ideas.clip_verdicts`) | Present, few |
| Blind sitting outcomes touching the same clips | `blind_sitting_outcome` rows (`src/learning/sitting_outcomes.py`) | Present; **listed apart, never merged** (CLIP-REVIEW 7.6) |

### 3.2 The join, in order of trust

For a clip job `C`:

1. **Picture identity.** In this order: (a) `source_identity.original_sha256`; (b) `reference_identity.original_sha256`;
   (c) the SHA-256 of the file at `original_source_path` now, accepted only when the file still has a StableNew record
   whose job id is consistent with step 2; (d) none: `unjoined: picture_identity`. A path-only join says so on the pair
   (`identity: "by path, unverified"`), the way `clip_job.py` refuses to guess a clip's job.
2. **Picture job.** Embedded `stablenew:job_id` of that file; else `source_identity.source_job_id`.
3. **Ancestor with a prompt.** The job's NJR; if it has no `txt2img_prompt_info`, follow `source.parent_job_id` or
   the input picture's embedded job id, at most 4 hops (extracted from `OutputDescriber._lineage_pack` into a shared
   helper rather than copied). None found: `unjoined: no_txt2img_prompt`. A picture made by a non-txt2img first stage
   (img2img from an import) keeps its **img2img** prompt info and is marked `origin: img2img` (v1 counts it, labelled).
4. **Evidence of agreement.** If the file's pixels hash to `source_identity.original_sha256` the pair is `verified`;
   otherwise `by_path`. Verified pairs only teach Stage 2 (OD-P2).

Reasons a clip stays unjoined are a closed list shown in the report: `picture_identity`, `picture_missing`,
`picture_unrecorded` (no StableNew metadata), `job_not_found`, `no_txt2img_prompt`, `snapshot_unreadable`, `not_a_still_source`
(driving-video, storyboard, continuation or sequence clips whose source is not one picture).

**Forward fix (P1b).** Every new single-clip job records `source_identity` (hash, prepared hash, and the picture's embedded
job id when readable), not only batch and hand-off jobs. It is additive provenance in the existing record, like
`recipe` and `motion_intent`: admission and replay never read it, and a stored job replays unchanged. P1b first checks
that the new key does not change any NJR identity hash that replay compares (stop condition, section 13).

**Link row (P1b).** When a clip job finishes, a completion handler (the `attach_rework_recorder` pattern) appends one
`clip_pair_link` row: clip job id, clip bytes digest, picture bytes digest, picture job id, ancestor job id, `verified`
flag, origin. No prompt text, no framing (framing is re-derived on read so a better lexicon is never stale). The row
lives under `metadata.clip_pair`, uses none of the image rating keys and is ignored by `RecommendationEngine`, like
the `video_clip_review` rows (invariant 8a). It exists because the one thing that decays is the proof of which picture
a clip came from; everything else is already durable. A job missed (app closing) is picked up by the backfill.

**Backfill ("from existing History").** `python -m tools.backfill_clip_pair_links` (report first, `--apply` to append; the
`tools/backfill_review_video_jobs.py` precedent: appends rows, rewrites nothing, skips a file whose bytes changed, a
second run adds nothing, run with the app closed because the evidence file lock is per process). It walks completed
`video_workflow` jobs in the repository read-only, resolves each as above, and appends links only where step 1 to 3 hold.
P1a's report is the same walk without `--apply`.

### 3.3 Which pairs teach

A pair is **evidence** when it is `verified` and its clip is a single clip from one still picture (a batch member, a
variant, a re-run). It is **context only** (shown, never taught from) when it is a continuation, a sequence, a
storyboard take, a driving-video clip or an SVD clip: their recipe is not "motion words for a picture"
(OD-P11). Within evidence, three tiers of verdict, never combined into one score (CR-5's rule):

| Tier | Signal | Meaning |
|---|---|---|
| A | Best of group (CR-3) in a group of at least two recipes on **one** picture | The owner chose between recipes for this picture. Strongest |
| B | CR-2 Motion `good` (with or without Keep), or a 4-5 overall rating | The motion itself was rated well |
| C | Plain Keep, no category | Weakest: the owner may have kept the picture, not the motion |
| Negative | Delete, with a reason in the closed set (`bad_motion`, `prompt`, `identity_drift`) or CR-2 `bad` | What did not work, with why |

A Keep with a `bad` Motion rating is not a positive. Seed-only groups (same engine and workflow) are not tallied, as in
CR-5. Each clip counts once, by its latest CR-2 revision. A clip made by an accepted suggestion is labelled
(`suggested`, section 4.6) and a plain Keep of it does not raise its own recipe's support.

### 3.4 Framing and composition

**Prompt text first (v1).** A versioned, deterministic lexicon (`framing_rules` v1, in the Learning package, pure, no
model) reads the **positive** prompt in memory and yields closed values:

| Feature | Values | Source |
|---|---|---|
| `subject_count` | `single`, `multiple`, `unknown` | `classify_subject_count` as is |
| `framing` | `full_body`, `upper_body`, `close_up`, `partial`, `no_subject`, `unknown` | lexicon: shot-type words and body-region words; the first four reuse `SubjectObservations.framing`, `close_up` and `no_subject` are added because a clip's motion differs for them |
| `viewpoint` | `front`, `three_quarter`, `side`, `back`, `top_down`, `low_angle`, `unknown` | lexicon (optional in v1; same set as `SubjectObservations.viewpoint`) |
| `orientation` | `portrait`, `square`, `landscape` | measured from width and height |
| `scene` | `indoor`, `outdoor`, `unknown` | lexicon (optional) |

Conflicting cues give `unknown`, never a guess (the rule `classify_subject_count` already follows). Negative-prompt text is
never used for framing. LoRA tags, embedding names and weights are stripped first. The lexicon is derived on read
and carries a version; a Learning pane shows the version, and a new version re-derives everything.

**Picture-based detection (later, not v1).** Three options, none required:
(a) the pinned OpenPose preprocessor (`onnxruntime`, CPU) for body keypoints -> `full_body` / `upper_body` / `close_up`;
(b) the AI Assist vision worker (the one `MOTION_IDEAS` already uses) asked for the same closed values, judged by a
validator, as an explicit advisory step; (c) the operator-entered bounds the Align Motion dialog already takes.
(a) is deterministic and local; (b) is the only one that reads composition the prompt did not say. Each result would be
a stored, versioned, closed-value record (never pixels, invariant 10). Choosing one is OD-P4 follow-on after the
data shows whether prompt-only framing is good enough.

### 3.5 Storage and privacy

- **Derived, not stored** (LEARN-LOOP section 4): the pair table is rebuilt from NJR snapshots, decision rows and CR-2
  rows. The only new write is the `clip_pair_link` row (section 3.2).
- **No prompt text in any new row, report or finding.** The report names closed values and counts. The Learning pane
  shows "close-up, one person, portrait" and recipe labels (preset name, engine, length), never a prompt. Motion words
  are shown only where the owner's own list already shows them (`MotionPromptSource`, the phone's `motion_prompts`
  section).
- Prompts can be adult. On the desktop, every pane that shows a thumbnail, a prompt-bearing label or a motion phrase
  goes through `content_visibility_resolver` (SFW mode: `REDACTED_TEXT` and no thumbnails), the rule the Comparison Grid
  already follows; the closed-value labels are safe in both modes. The matched-word "why" of section 4.1 shows closed
  tags, not raw words.
- The report tool reads with `mode=ro`, writes nothing and prints no prompt.

### 3.6 The Learning view (CR-5 rules)

A **Clip pairs** pane in the What You Keep window (LEARNING section 3.20) and digest findings of class `video`, with one
limitation line: "chosen by you while seeing the model, for different pictures; not a controlled comparison". It reuses
`clip_review_tallies` constants and wording (`MIN_RATED`, `MIN_GROUPS`, `NOT_ENOUGH`, `LIMITATION`).

- **Rows:** picture kind (`framing` x `subject_count` x `orientation`) against one recipe element at a time (motion
  preset, engine and workflow, length band, helper set). Each cell: "kept k of n **pictures**", with Keep and CR-2
  Motion good-out-of-rated shown separately. Any cell with fewer than 20 rated reads "not enough yet (n rated)"
  (`MIN_RATED`); a kept share is shown only with counts and no significance claim (clips have none, as in
  LEARN-JOIN's Clips view).
- **Best of group** tallied only inside a group, between recipes that differed, shown from 8 groups
  (`MIN_GROUPS`), seed-only groups left out, a group with no or an ambiguous Best left out.
- **Never mixed:** a blind sitting on the same clips is a separate finding (`sitting:`), listed beside, overwriting
  nothing. Pairs and categories are never averaged into one score.
- **Honest holes shown:** "N of M clips could not be joined to their picture" with the closed reasons; "N clips have no
  motion words recorded (older jobs)"; "N pairs are by path, not verified".
- It proposes nothing and adds no `user_rating`. Reading writes nothing.

### 3.7 Packages and acceptance (Stage 1)

| Package | Scope | Acceptance |
|---|---|---|
| **P1a** | `src/learning/clip_pairs.py` (pure join over snapshots and rows; the shared ancestor-walk helper extracted from `output_info.py` with its tests unchanged); `src/learning/framing_rules.py` (v1); `tools/learn_pair_report.py` | Table-driven: every closed unjoined reason; a re-worked picture reaches its txt2img ancestor within 4 hops and not beyond; a picture archived after the clip is `picture_missing`, not guessed; two clips of one picture are two pairs, one picture; framing conflicts give `unknown`; the lexicon never reads the negative prompt; the report prints no prompt (a test greps its output for the fixture's prompt words); the tool opens the repository `mode=ro` and the records file read-only (byte-equal before and after); no Tk import; runs on the empty and on a damaged snapshot |
| **P1b** | forward `source_identity` on every single clip job (builder, additive); `clip_pair_link` writer and the completion handler at composition; `tools/backfill_clip_pair_links.py` | A new single clip carries the identity; stored jobs replay unchanged and their NJR hashes are equal (golden test); the link row has no prompt text and none of the image rating keys; `RecommendationEngine` output is unchanged with the rows present; a second run of the handler or the backfill adds nothing; a job finishing as the app closes is caught by the backfill; `--apply` refuses a changed file |
| **P1c** | the **Clip pairs** pane and digest findings; documentation (`LEARNING.md` section 3.27) | The CR-5 rules by table: floors (20, 8), latest revision once, seed-only left out, categories apart, blind apart, unjoined counts shown, nothing proposed, SFW mode hides thumbnails and prompt-bearing labels, reading writes nothing; the pane opens with no records and with 10,000 pairs without blocking Tk (worker thread) |

Order: P1a, then P1b and P1c (either order; P1c is more useful after P1b). Model recommendation: P1a Sonnet 5.5 High;
P1b Opus 5.5 High (it touches the compiler's provenance and a persistence kind); P1c Sonnet 5.5 Medium.

## 4. Stage 2: suggest a recipe for a new picture

### 4.1 What a suggestion is

For a new picture, the matcher returns **at most one proposal and two alternatives**, each a recipe-shaped set of values
(`workflow_id`, `preset` or `motion`, `duration_seconds`, helper ids) from the keys RECIPES-3 already defines, plus:

- **the reason**: "Pictures like this (close-up, one person, portrait): you kept *Gentle motion* in 9 of 12";
- **the support**: distinct pictures kept with this recipe, distinct pictures tried, the tier of verdict (section 3.3),
  and the newest date, as `MotionIdea.detail` already does for kept phrases;
- **the neighbourhood** it came from, named by the closed features, with a "Show the pictures" link that opens
  thumbnails in the Review viewer (hidden in SFW mode), never a prompt.

A proposal is **applied through `clip_recipe_apply.plan()`**, the RECIPES-3 rule: set what the recipe holds and the form can use,
leave the rest, name what was not applied. An engine this PC no longer offers (HunyuanVideo 1.5 is retired) or an
experimental one is named and skipped, never silently dropped (`picker_tier`). Applying never queues and never records
consent.

### 4.2 Matching: rules first, deterministic

No learned model or embedding in v1 (OD-P4). The matcher is a pure function of the corpus and the new picture's features
(section 3.4); the same inputs give the same proposal (AGENTS section 4), and a test runs it twice.

1. **Corpus:** evidence pairs only (section 3.3), one vote per picture per recipe (a picture with a Best of group votes
   for the winner; its other clips are not positives).
2. **Tiers, narrowest first.** The first tier whose neighbourhood reaches the support rule (section 4.3) answers:
   - **T0** same PromptPack row (`pack_row`) and model family: the owner's own template, the strongest match;
   - **T1** same `subject_count` + `framing` + `orientation`;
   - **T2** same `framing` + `orientation`;
   - **T3** `orientation` only: never answers; it says "not enough yet" and falls back to today's Saved and kept lists.
3. **Within a tier, candidates** are recipes grouped by (workflow id, preset id or normalized motion phrase, length band,
   helper set). Rank by pictures kept, then by `(kept + 1) / (tried + 2)` (the existing ranking rule in
   `motion_prompt_ideas.rank`, so one keep in one try does not beat three in four), then newest verdict. Prompt-word overlap
   (Jaccard over closed-stop-listed content words, computed in memory from the NJR text) only **orders pictures within the
   neighbourhood** for the "Show the pictures" list and breaks ties; it never forms a neighbourhood alone.
4. **Only what can run now:** candidates are limited to workflows the picker offers this session; the suggestion's engine
   is the owner's current preference only when the corpus supports it (OD-P11).
5. **Negative evidence** (a `bad_motion` Delete) lowers a candidate's rank and is shown ("deleted 2"); it never
   removes a recipe silently.

### 4.3 Data volume before a suggestion is shown

The rule is a count of pictures, not a rate claim, with the thresholds borrowed from CR-5 (proposed, OD-P5):

- a neighbourhood needs **at least 8 distinct pictures with a kept clip** (`MIN_GROUPS`'s number: eight independent
  decisions) and the proposed recipe kept on **at least 3** of them; otherwise "not enough yet (n pictures)";
- any shown **rate** inside the Learning pane keeps CR-5's 20 rated per category.

What that needs in the owner's data (section 8): roughly the number of kept clips that join cleanly times how
concentrated they are on one engine. P1a measures it; Stage 2 starts only when the measured corpus clears the gate
(OD-P5). Below it, the suggestion UI simply is not shown; nothing fails.

### 4.4 Seeding the AI Motion ideas (optional, P2d)

`SuggestionKind.MOTION_IDEAS` carries the video prompt and one reduced picture and nothing else. P2d adds a
code-made, closed block of up to **3 kept examples** (the closed-value neighbourhood label and the kept motion phrase,
no picture prompt) as typed data, the way `REWORK_ADVICE` already carries `setting_lines`: a new `AssistRequest` member, validator and
`framing.py` text that says the lines are data, not instructions. The request preview shows "uses 3 of your kept
examples" and the examples; it is off by default and does not run when SFW mode is on and any example would be
redacted. The answer is still 1 to 3 phrases the owner picks from; nothing applies one. The remote worker is the one
the request already reaches (loopback SSH forward to the owner's own GPU host, AI_ASSIST section 14); the examples add
the owner's own earlier motion phrases to that request, which is a new disclosure to the same worker and is why the
default is off (OD-P6).

### 4.5 Surfaces

**Desktop** (P2b). In the Video Workflow tab beside **Motion ideas** (`src/gui/views/video_workflow_motion_ai_host.py`, the
shared `MotionPromptSource`), a **Use my usual** row appears when a source picture is loaded and the matcher answers: the
proposal, its reason and support, two alternatives, **Apply** (through `plan()`), and the neighbourhood link. Below the
threshold the row reads "not enough yet (n pictures like this)" and Motion ideas works as today. Make Video from Review,
History or the Pipeline preview loads the picture; the matcher runs on a worker, never on Tk. Provenance only:
`video_workflow.pair_suggestion` = `{schema, rules_version, tier, pictures_kept, pictures_tried, source: "as_is" | "edited",
edited_keys}`, normalized like `recipe_record` (malformed is dropped, never a refusal; admission and replay never read it).

**Phone** (P2c). The Make a clip sheet and the PB-2 **Make N clips** sheet get a **Recipe: Same for all | My usual**
choice. "My usual" asks the PC (the existing `prepare` step) and the summary shows the proposals grouped, with counts and
the reason line, "See which ▸" listing the pictures per recipe; "Same for all" is today's behavior. This is
OD-B7's deferred idea in the form the owner can accept now: **no AI call per picture**, a data suggestion per picture with a preview.
OD-B7's AI pass stays later. The phone receives labels (preset names, engine, seconds, counts), not prompt text. A PC
without the matcher publishes no `pair` member and an older phone never asks (the wire rule every PB package follows).
`features/clips/sheets.js` is near its 400-line cap, so the new code goes in a new file in the same feature folder.

### 4.6 Learning's rule, and the feedback loop

- **Suggestions only.** A suggestion fills one job's form; the owner presses Apply and then Queue. Nothing here edits a
  profile, a pack, a default or a stored recipe. This extends OD-L1 (observational evidence may feed proposals only as
  `test_this` or `prompt_note`) and OD-C5 (non-blind clip evidence produces no proposals at first) by one step: a
  **per-job pre-fill** that is not a Learning proposal and sets no default. That extension is the owner's to grant
  (OD-P3). LEARNING invariant 15 (only a confirmed act changes a recipe, and only from controlled evidence) is untouched
  because no recipe changes.
- **Label what the app suggested.** A clip made from an applied suggestion carries `pair_suggestion` (above). In the
  corpus such a clip is shown separately ("accepted suggestions") and a **plain Keep of it does not raise its own recipe's
  support**: only a CR-2 rating, a Best of group or an owner edit counts. Otherwise the suggestion would teach itself
  (OD-P10).
- **Show alternatives**, so the owner can leave the favourite and still produce evidence for another recipe.
- **A blind check.** The suggestion's worth is best measured blind, as CLIP-REVIEW section 7 says ("the blind result is
  what counts"): the existing video rating-sitting machinery (RG-170, `video_eval_rating_task`; outcomes recorded by
  `record-outcome`) can pair "my usual" against the owner's old default on the same pictures. This is a follow-on
  experiment the owner may ask for after P2b; no package is planned for it.

### 4.7 Packages and acceptance (Stage 2)

| Package | Scope | Acceptance |
|---|---|---|
| **P2a** | `src/learning/clip_pair_matcher.py`, pure | Deterministic (same inputs twice, shuffled corpus order, same output); T0 beats T1 beats T2 only when each meets the rule; below 8 pictures or 3 kept it answers "not enough yet" and names the count; one picture with several clips is one vote; a Best of group votes for the winner only; negative evidence lowers rank and is reported; an engine the picker no longer offers is skipped with a named reason; the output carries no prompt text; table of 30 or more hand-made corpora |
| **P2b** | desktop **Use my usual**; `pair_suggestion` provenance | Apply goes through `plan()` and reports what was not applied; Queue, not Apply, is the only act that queues; provenance is dropped when malformed and never read by admission (test in `JobService.submit_njrs` and replay); SFW mode hides thumbnails and labels; the matcher runs off the Tk thread; a stored job without the key loads and replays unchanged |
| **P2c** | the PC's `pair` member of the clip `prepare` and the phone choice; REVIEW_GATEWAY section | An older PC or gateway shows no choice; "Same for all" is byte-identical to PB-2's job; the summary lists proposals grouped, each with its reason and count; `summary_changed` when the proposals differ at confirm; at most 50 pictures; the phone receives no prompt text (schema test); headless-browser test at 375x812 and 412x915; offline (RG-160) queues the same plan |
| **P2d** | the typed example block; AI Assist doc | The request's preview shows the examples; off by default; refused or absent when SFW would redact one; the validator treats the lines as data; replay of stored `motion_ideas` requests unchanged; `tools/ai_assist_replay.py` rates unchanged |

Order: P2a, then P2b, then P2c (P2c shares gateway files with every phone package and runs alone), P2d last and only if
the owner wants it. Model recommendation: P2a Opus 5.5 High (the rule is the design); P2b Sonnet 5.5 High; P2c Sonnet
5.5 High; P2d Sonnet 5.5 Medium.

## 5. Stage 3: pictures and clips in one step

### 5.1 Can the queue hold a clip job that depends on a picture that does not exist yet?

**No, and adding that is an architectural change this design recommends against.** Evidence:

1. **The compiler needs the picture.** `VideoWorkflowNjrBuilder.validate_source_image` refuses a path that does not exist;
   `freeze_inputs` hashes the source and prepares a resized copy (`FrozenVideoInputs.source_sha256`,
   `prepared_source_sha256`); aligned-motion binding and exact-motion workflows verify the hash again at build. The NJR
   is immutable and holds those hashes. A clip NJR for a picture that has not been made cannot be built.
2. **The queue has no waiting state.** `JobStatus` is `QUEUED, RUNNING, COMPLETED, FAILED, CANCELLED`
   (`src/queue/job_model.py`); `Job` has a priority and no dependency field; `src/queue/backend_dependency.py` is about
   which backend a job needs, not about other jobs. A "not before job X" state would be a **second lifecycle concept**
   in the repository that AGENTS.md section 2 says owns lifecycle, and a placeholder NJR would have to be rewritten
   (breaking immutability) or the runner would have to resolve the source at run time (a second way into
   `PipelineRunner.run_njr`). That is an Architectural-class change with its own owner approval, for a gain the
   alternative gives anyway.
3. **The app already does "compile when it can be known".** RG-160 (phone requests while the PC is away) saves the
   *request* and the PC compiles and admits it when it reconnects, and the one tap is the opt-in with the warnings the
   compile finds listed on the receipt (AGENTS.md section 2, owner decision 2026-11-27). Learning experiments reconcile admitted jobs
   after restart without resubmitting (STATUS, Learning). `attach_rework_recorder` reacts to finished jobs and a backfill
   covers the ones it missed.

**Recommendation (OD-P7): queue the clips when the pictures exist**, in one of two triggers the owner chooses per plan:

| Trigger | When the clips are compiled and admitted | Fits |
|---|---|---|
| **Batch finished** | when every picture job of the plan is terminal | "Every picture", walk-away runs; consecutive clips of one engine run back to back, so the A14B warm hold applies (PHONE-BATCH 4.2) |
| **Picture kept** | when the owner keeps a picture of the plan (desktop Keep or a phone decision applied on the PC) | The owner's workflow: queue packs x models, walk away, triage on the phone, keepers to Immich. Only wanted pictures cost GPU time |

Everything that is queued is compiled by the existing builder (`VideoWorkflowBatchService` or the phone's clip compile)
and crosses `JobService.submit_njrs` once per chunk. No second queue, runner, history or lifecycle.

### 5.2 The plan travels inside the picture jobs

At admission the picture jobs get one additive provenance key, `clip_followup`:
`{schema, plan_id, trigger: "finished" | "kept", recipe: "same" (a recipe) | "usual", cap, expires_at}`.
It is frozen in each picture job's NJR like `batch`, so:

- **no new store**: "which pictures belong to the plan" is read from the repository by `plan_id` (as `batch_membership`
  reads a batch), and "which already have a clip" is read from the clip jobs' own provenance (`clip_followup.plan_id` and the
  picture's hash). Exactly-once admission follows from that, with no mutable state outside the repository;
- **it survives a restart**: a reconcile pass at start (the Learning experiments' pattern) finishes any plan whose
  pictures finished while the app was closed;
- **it expires**: a plan older than `expires_at` (OD-P9: 3 days) is listed as "expired, no clips queued" and does nothing,
  so GPU time is never spent on a long-forgotten tick.

A `ClipFollowupService`, attached at the composition root through `register_completion_handler` beside
`attach_rework_recorder`, reacts to finished jobs that carry the key. Compiling hashes files and prepares sources, so it
runs on a worker thread (`get_thread_registry().spawn`), never inside the runner callback.

### 5.3 Desktop flow (P3b, P3c)

1. In the Pipeline tab (and the packs x models batch window), a **Then make clips** section, off by default:
   *For:* every picture | pictures I keep. *Recipe:* My usual (per picture, section 4) | the same for all (a recipe or the
   current Video Workflow settings). *Engine and length* from the current Video Workflow form or the recipe.
2. Preview's summary adds: "Clips will be made after the pictures: 25 at most, A14B full picture, about 5 s each; time
   estimate: none yet. Recipes are chosen when the pictures exist and listed on the receipt." Queue confirms the pictures
   and the plan. The accepted warnings rule is RG-160's: the Queue tap is the opt-in for the warnings the later compile
   finds (crop, size not yet run), listed on the receipt and in each clip's provenance.
3. When the trigger fires, the service builds the clip batch (chunks of at most 25, the desktop batch cap), gives each
   picture its own proposal (P3a), and admits. The Queue tab shows the clips as an ordinary `stablenew.batch.v1` batch
   ("Clips: N pictures"); History shows one batch. A **Stop this plan** button prevents further admissions (cancelling
   a queued clip uses the existing per-job cancel; PB-5's batch cancel is not built).
4. **Not in v1:** engines that need a per-job licence confirmation (LTX-2.5; the tick cannot be given for pictures that do
   not exist) and experimental workflows (each needs its own recorded opt-in). The picker says why.

P3a is the foundation both stages need: `VideoWorkflowBatchService` takes **one workflow and one set of settings** today,
so it gains a per-source overlay of exactly the keys a recipe can differ in (motion words, preset, length band within the
engine's policy, helper set), with the descriptor, warnings folding and all-or-none admission unchanged. PB-2's phone
batch uses the same overlay for "My usual".

### 5.4 Phone flow (P3c)

- **From selected pictures** (already built, PB-2): **Do > Make clips** with **Recipe: My usual** (section 4.5).
- **From a pack run** (PHONE-CONTROL P3, REVIEW_GATEWAY section 21): the Create > Prompt packs run sheet gets **Then make
  clips: none | pictures I keep | every picture**, shown only when the PC offers it. The PC's summary states the plan as on the
  desktop; the request carries the plan, so with the PC away (RG-160) "Queue when the PC is back" saves it whole and
  the receipt lists the warnings. The phone's Keep is what fires the "kept" trigger (PC-side reconciler, below).
- The gateway never reaches the queue (RG-100 invariant 6): the **kept** trigger lives on the PC, in a reconciler that
  runs after the PC applies a decision batch (the sync cycle's end) and at start, never inside `review_gateway_apply`.
  It debounces (about 60 s) so a triage session's keeps become one chunk and clips of one engine run back to back.
- PHONE-BATCH's **Do slot** (`select.actions`) and OD-B7: unchanged contract; P2c's choice and P3c's pack-run switch are
  new contributions. OD-B7's per-picture **AI** suggestion remains deferred.

### 5.5 All, or only kept, and the cost

The PB-2 summary mock-up assumes about 7 minutes of GPU per A14B clip (illustrative; PHONE-BATCH section 1 fact 3 says no
usable estimate exists). At that rate **every picture** of a 100-picture run is about 12 hours of video work behind the
pictures, and 25 is about 3 hours. So:

- recommended default is **pictures I keep** (OD-P8); **every picture** is allowed with the cap and the "no estimate
  yet" line shown, and is refused above the cap with the count (the owner can raise it per plan up to the surface's cap);
- the PB-2 time warning (median of recent jobs of the same workflow and frame count, "No time estimate yet" with fewer
  than 3 samples) is reused as it is.

### 5.6 Failure, restart and duplicates

| Case | Behavior |
|---|---|
| A picture job fails or is cancelled | no clip for it; the plan finishes when the rest are terminal; the receipt counts it |
| A picture is kept, then Undo'd or deleted before the debounce ends | no clip; after the clip is queued the owner cancels it from the Queue tab (no auto-cancel) |
| A kept picture was re-worked (ADetailer, face fix) and the result kept | v1: only the picture of a plan's own job counts; a Re-work result does not inherit the plan; listed as a limit |
| Compile fails for one picture (file moved, size not accepted) | that picture is skipped with a named reason on the receipt; the others queue (all-or-none applies within a chunk, as PB-2's skipped list) |
| The app closes mid-plan | the reconcile pass at start finishes what the repository shows is missing, within `expires_at` |
| The same picture twice (re-run of the same job) | one clip per `(plan_id, picture hash)` |
| The backend is down | clips are admitted and held like any other job (outage containment); nothing is special |

### 5.7 Packages and acceptance (Stage 3)

| Package | Scope | Acceptance |
|---|---|---|
| **P3a** | per-source overlay in `VideoWorkflowBatchService` (and the phone's `clip_batch` compile) | An overlay-free batch is byte-identical to today's; overlay keys are the closed set; a source that cannot take its overlay is skipped with a reason, the rest queue; the digest of the plan includes the overlay; the descriptor name never contains prompt words; at most 25 (desktop) |
| **P3b** | `clip_followup` provenance; `ClipFollowupService`; **Then make clips** (every picture), desktop; reconcile at start; **Stop this plan**; documentation | Pictures are admitted exactly as without the plan (golden NJR equality except the one key); clips are admitted only after every picture job is terminal; exactly-once after a simulated restart and after a second handler call; an expired plan does nothing; failed pictures are counted; warnings found at compile time are on the receipt and in the clips' provenance; LTX-2.5 and experimental workflows are refused at Preview with the reason; the compile runs off the runner thread; no queue, runner or lifecycle code added (architecture ratchets unchanged) |
| **P3c** | the **kept** trigger (PC reconciler); phone pack-run switch; REVIEW_GATEWAY section | A phone Keep of a plan's picture queues one clip after the debounce; Undo within it queues none; the gateway apply module imports no queue (existing test); an older PC or gateway shows no switch; the offline request saves the plan and queues on reconnect with the receipt; headless-browser tests at the two phone sizes |

Order: P3a, P3b, then P3c (alone on the gateway files). Model recommendation: P3a Sonnet 5.5 High; P3b Opus 5.5 High
(it adds a provenance key to the jobs the whole app admits and a finished-job reaction); P3c Sonnet 5.5 High.

## 6. Privacy and visibility

- **No prompt text in any new durable record.** The `clip_pair_link` row holds ids and digests; the report and the
  Learning pane hold closed values and counts; `clip_followup` and `pair_suggestion` hold ids, counts and closed values.
- **Text stays where it is** (NJR snapshots, picture metadata) and is read in memory, read-only, to compute features or
  neighbours, as `decision_rates` already reads snapshots.
- **SFW mode** (`content_visibility_resolver`): thumbnails withheld, prompt-bearing labels and kept motion phrases
  replaced by `REDACTED_TEXT`, "Show the pictures" disabled. The closed-value labels (framing, orientation, engine,
  length) carry no content. The desktop Learning pane and Use my usual follow the Comparison Grid's handling.
- **The phone** sees the labels and counts it already sees, plus preset names and engine names; no new prompt text
  crosses to the gateway (a schema test per phone package). The gateway still has no `src/` import.
- **The AI worker** (P2d only) receives up to 3 of the owner's earlier motion phrases, shown in the request preview,
  off by default, never when SFW mode would redact one.
- **Pairs about adult material** are handled like any other: nothing is classified as adult by the new code, and no new
  surface exports pairs. A backfill report goes to the terminal only.

## 7. How this relates to LEARN-LOOP, CR-5 and the Learning redesign

- **LEARN-LOOP** (closing the loop) built the digest, accept/undo journal and sitting outcomes. Stage 1's findings are
  more digest findings of class `video`; they propose nothing. Stage 2 is **not** a digest proposal: it is a per-job
  pre-fill on the owner's own form. The one rule it needs relaxed is OD-C5/OD-L1 by one step (OD-P3).
- **CR-5** supplies the thresholds, labels and the never-mix rules; Stage 1 reuses its constants rather than restating them.
- **MOTION-PROMPTS / `MotionPromptSource`** is the global version of Stage 2. The pair matcher is the per-picture version
  of the same idea and reuses its ranking rule and its clip -> job -> NJR path; P2b/P2c place **Use my usual** beside it
  and do not replace it.
- **PHONE-BATCH**: P3a's overlay and P2c's "My usual" extend PB-2 without changing its contract for "Same for all";
  OD-B7 is reopened only in its data-driven form.
- **The Learning redesign and its OD-3.** STATUS.md names "then the Learning redesign" in the backlog and lists
  "Learning redesign OD-3" among the pending decisions (item 12). **I found no Learning redesign document on `main`**: the
  only things called OD-3 in the repository are LEARN-LOOP's OD-3 ("why did rating stop"), which the owner answered
  "B + D + A" on 2026-11-30 and which LOOP-5a/5b implemented (LEARNING sections 3.25 and 3.26), and RG-145's OD-3 (the
  network under the SSH forward). The redesign's direction (Option B, keep the engines, add a catalog and outcome layer,
  accepted 2026-11-15) is LEARNING section 3.17, and its assessment text is not in the repository (LEARN-LOOP fact F2).
  So this design **does not pre-empt OD-3**: it adds its pane and findings through the two existing seams (the What You
  Keep window and `learning_digest` findings) and keeps its logic in new pure modules (`clip_pairs.py`,
  `clip_pair_matcher.py`) that a redesigned Learning can call from wherever it moves them. If the redesign changes where
  Learning views live, P1c is the only package that moves; P1a, P1b and Stage 2 and 3 do not depend on it.
  Section 12 proposes a one-line STATUS.md clarification so the pending item names its document.
  **Resolved 2026-12-05:** the owner said "Learning redesign OD-3 can be ignored"; it is removed from STATUS.md's pending
  decisions and LEARN-PAIR takes its place in Next.

## 8. Data volume needed before suggestions are trustworthy

Figures from LEARN-LOOP section 2.1 (read-only, 2026-11-30; not re-read for this document): **1,672 `video_workflow` jobs**
in the repository and **178 decisions on videos** among 1,776 review decisions. The CR-2 ratings were built after that
read, so their count is unknown here. Those 178 decisions are spread over engines, presets and picture kinds.

Arithmetic, not measurement: if the joined kept clips spread over, say, three engines, eight presets and a dozen
picture kinds, the average cell is under one picture, so only coarse tiers (T2, and T1 for the owner's most common
kinds) can ever reach 8 pictures. A rule that will be trusted for fine matching (T0, same pack row) needs on the order of
**a few hundred decided clips that join cleanly, concentrated on one or two engines** and a similar order of kept pairs
per common picture kind. The honest sequence is therefore:

1. **P1a measures** the real join rate (how many of the 1,672 clips reach a picture and a prompt) and the number of
   verified kept pictures per closed picture kind.
2. **The owner decides** (OD-P5) whether the corpus clears the gate or whether to wait, perhaps after making clips
   from the phone with CR-2 ratings on for a few weeks.
3. Stage 2 shows a suggestion only for neighbourhoods that clear the rule (8 pictures, 3 kept with the proposal).
   Everything else says "not enough yet" and falls back to Saved and kept lists.

## 9. Explicitly out of scope

- Any change of a default, a profile, a stored recipe or a PromptPack by Learning. The owner accepts every suggestion.
- A second queue, runner, status, lifecycle, history or compiler; clip jobs that wait inside the queue for a picture.
- A trained model, embedding, or any non-deterministic matching in v1.
- Per-picture **AI** suggestion in a batch (OD-B7's later pass), and anything that calls the AI worker during a plan.
- Picture-based framing detection in v1 (section 3.4 lists the options).
- Suggestions for SVD parameters, driving-video (follow a movement), Continue, sequences, storyboards, finishing
  (trim, loop, upscale) and engines needing a per-job licence tick or an experimental opt-in (recorded in pairs; not suggested).
- Controlled comparison or causal claims; any mixing with blind sittings.
- Copying prompt text into Learning records, the gateway or any report.
- Cloud processing, sharing of pairs, or export of the corpus.
- GPU runs (none is authorized by this document).

## 10. Risks and weak points (self-critique)

| Risk | Mitigation |
|---|---|
| The join may be thin: most single clips have path-only identity and pictures move | P1a measures first; P1b records identity from now on and backfills where files still exist; unjoined reasons are shown; Stage 2 waits for the measured corpus |
| Selection bias: the owner animates the pictures he expects to work | Stated in the limitation line; suggestions describe what was chosen and kept for pictures like this one, not what would work |
| A Keep is about the picture, not the motion | Verdict tiers; CR-2 Motion and Best of group outrank a plain Keep; a plain Keep of an accepted suggestion does not raise its recipe |
| The suggestion teaches itself | `pair_suggestion` labels; no self-support from plain Keeps; alternatives shown (OD-P10) |
| Prompt-lexicon framing is crude (a prompt that says close-up can give a wide picture) | Conflicts and absences give `unknown`; framing is derived on read, so a better lexicon or a picture-based detector replaces it without migration; the pane shows the share of `unknown` |
| Taste and engines change | Support is per workflow id; a retired or experimental engine is skipped with a reason; the pane shows the newest verdict date and a window filter (last 90 days) |
| An unattended plan spends hours of GPU time | Default is "pictures I keep"; cap, "no estimate yet" line, expiry (3 days), **Stop this plan**; PB-5 (batch cancel) is not built, so P3b ships its own plan stop |
| Per-picture warnings are accepted unseen | The RG-160 rule (Queue is the opt-in; receipt lists what the compile found); LTX-2.5 and experimental workflows excluded in v1 |
| Forward `source_identity` changes an identity hash that replay compares | P1b has a golden test and a stop condition; fallback is to record the identity in the `clip_pair_link` row only |
| Ten PRs is a lot for an uncertain payoff | Stage gates: stop after P1a if the corpus is thin; Stage 3 can ship with a fixed recipe ("the same for all") before Stage 2 is trusted |
| The kept trigger needs a PC-side reaction to phone decisions that nothing has today | It is a reconciler beside the sync cycle, not in `review_gateway_apply`; P3c's first task is to confirm the hook point and stop if it needs the gateway to reach the queue |
| One model wrote this | Section 12 and the owner decisions are the review points; the thresholds in OD-P5 are proposals, not measured values |

## 11. Owner decisions

| ID | Question | Recommendation (all approved by the owner 2026-12-05, as written) |
|---|---|---|
| **OD-P1** | Does the pairing record store prompt text? | **No.** One small `clip_pair_link` row of ids and digests; the pair table is derived on read from NJR snapshots and picture metadata; reports and panes show closed values and counts only Approved by the owner 2026-12-05 (recommendation as written). |
| **OD-P2** | Which pairs teach Stage 2? | **Verified single clips from one still picture**, in tiers: Best of group, then CR-2 Motion good or a 4-5 rating, then a plain Keep; a Delete with a reason is negative evidence. Path-only joins, continuations, sequences, storyboards, driving-video and SVD clips are shown but do not teach Approved by the owner 2026-12-05 (recommendation as written). |
| **OD-P3** | May observational pair evidence **pre-fill one clip form** with a suggested recipe (the owner presses Apply and Queue)? This extends OD-L1 and OD-C5 one step; nothing becomes a default | **Yes**, per job only, labelled, with the reason and support count; never a default, a profile or a stored recipe Approved by the owner 2026-12-05 (recommendation as written). |
| **OD-P4** | How are pictures matched? | **Rule-based tiers on closed features** (same pack row, then subject count + framing + orientation, then framing + orientation), prompt-word overlap only to order and tie-break; no learned model or embedding in v1. Picture-based framing detection is decided after the data shows whether prompt-only framing is enough Approved by the owner 2026-12-05 (recommendation as written). |
| **OD-P5** | When is a suggestion trustworthy enough to show, and when does Stage 2 start? | Show only when the neighbourhood has **at least 8 distinct pictures with a kept clip and 3 for the proposed recipe**; Learning-pane rates keep CR-5's 20 rated. **Start Stage 2 only after P1a's measured corpus clears this for the owner's common picture kinds**; the owner decides on seeing the report Approved by the owner 2026-12-05 (recommendation as written). |
| **OD-P6** | May the AI Motion ideas request carry up to 3 kept examples (P2d)? | **Optional and off by default**, examples shown in the request preview, never when SFW mode would redact one. Build only if the owner asks after P2b Approved by the owner 2026-12-05 (recommendation as written). |
| **OD-P7** | How do pictures and clips happen in one step? | **Queue the clips when the pictures exist** (batch finished, or picture kept), compiled by the existing builders and admitted through `JobService.submit_njrs`. **Do not** add a waiting-on-parent status or placeholder NJRs Approved by the owner 2026-12-05 (recommendation as written). |
| **OD-P8** | Clips for every picture, or only kept ones? | **Pictures I keep** is the default; **every picture** is allowed under a cap (25 desktop, 50 phone) with the "no time estimate yet" line Approved by the owner 2026-12-05 (recommendation as written). |
| **OD-P9** | Is "make clips for this batch" a per-batch plan or a standing setting? | **Per batch only**, decided when the pictures are queued (a plan inside the picture jobs), expiring after **3 days**, with **Stop this plan**; never a global "always". The Queue tap is the opt-in for warnings found later (RG-160's rule); LTX-2.5 and experimental workflows are not part of v1 plans Approved by the owner 2026-12-05 (recommendation as written). |
| **OD-P10** | Do clips made from accepted suggestions teach the next suggestion? | **Only when the owner rates them, picks one Best of a group, or edits the suggestion.** A plain Keep of an accepted suggestion is counted apart and does not raise that recipe's support Approved by the owner 2026-12-05 (recommendation as written). |
| **OD-P11** | Which clips get suggestions? | **Single Comfy-workflow clips from one picture** that the picker offers now (motion preset or words, length, helpers, engine). SVD, driving-video, Continue, sequences, storyboards and finishing are recorded and not suggested Approved by the owner 2026-12-05 (recommendation as written). |
| **OD-P12** | Where does the Learning view live, given the pending redesign? | **What You Keep (a Clip pairs pane) plus digest findings of class `video`**, with the logic in new pure modules. Proceed without waiting for the redesign; if it moves Learning's views, only P1c moves. Please also confirm which document "Learning redesign OD-3" in STATUS.md item 12 refers to (section 7) Approved by the owner 2026-12-05 (recommendation as written). |

## 12. Proposed edits to other documents (not made here)

Per the exclusions, these are proposals for the packages or the orchestrator to apply:

- `STATUS.md`: after P1a merges, one line under Learning ("clip pairs: what the owner kept for which kind of picture, observational, `docs/work_packages/LEARN-PAIR_picture_to_clip_preference_design.md`"); and edit item 12 so "Learning redesign OD-3" names its document (none found on `main`) or is removed if it meant LEARN-LOOP's answered OD-3. The 150-line cap holds if the line replaces an existing one.
- `docs/Subsystems/Learning/LEARNING.md`: a new section 3.27 (Clip pairs, P1c) with the CR-5 rules restated by reference; one sentence in section 3.20's clip paragraph pointing to it; a note under invariant 15 that a per-job pre-fill is not a recipe change (only if OD-P3 is granted).
- `docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md`: the next free section numbers at the time (49 and later) for P2c and P3c; section 42 says the per-picture AI Suggested list is not offered in Make clips; add "data suggestion: section N".
- `docs/work_packages/PHONE-BATCH_batch_clips_and_fixes_design.md`: OD-B7 gets a pointer: "data-driven form reopened by LEARN-PAIR OD-P3".
- `docs/work_packages/CLIP-REVIEW_design.md` and OD-C5: a pointer that OD-P3 extends it by one step.
- `docs/Subsystems/AiAssist/AI_ASSIST.md`: P2d only, the example block.
- `docs/CODEX_MAP.md`: one row ("Clip pairs and recipe suggestions": `src/learning/clip_pairs.py`, `framing_rules.py`, `clip_pair_matcher.py`, `tools/learn_pair_report.py`) when P1a lands; `docs/CODE_MAP.md` is regenerated by each package that adds a module.

## 13. Execution class, models, validation and authorization

- **Execution class:** Stage 1 Standard (P1b touches provenance: treat as Standard with a stop condition below); Stage 2 Standard;
  Stage 3 Architectural-adjacent: P3b adds a provenance key to every plan's picture jobs and a finished-job reaction, so it is
  **Standard with an owner decision (OD-P7) recorded first**. If P3b discovers it needs a queue or lifecycle change, it
  stops and recommends escalation.
- **Controller Surface Assessment:** P2b, P3b and P3c may touch controller or coordinator code (Video Workflow controller,
  `AppController` composition). Each new service is attached at the composition root and lives in its own module; no
  ratchet ceiling in `tools/ci/controller_surface_baseline.json` may rise.
- **Model recommendation (per package):** in the tables above. This document itself: Sonnet 5.5 High (design, existing
  architecture).
- **Token-efficient validation plan:** each package runs its focused tests, then `python tools/ci/run_pr_gate.py`; hosted CI
  is the full gate. Hermetic only: temp repository and records, a fake gateway, headless browser for the phone page; no
  GPU, WebUI, model, network or display. P1a's report is run by the owner against the live checkout, read-only.
- **Shared lines** (assigned by the orchestrator before parallel starts): `STATUS.md` line, LEARNING 3.27, REVIEW_GATEWAY
  sections. P2c, P3c and any other phone package edit the same gateway page files and run one at a time.
- **Stop conditions:** a package stops and asks if (a) forward `source_identity` changes an NJR identity hash that replay
  compares; (b) the kept trigger needs `review_gateway_apply` to reach the queue; (c) the batch overlay cannot keep the
  no-overlay job byte-identical; (d) a plan needs a queue status, a placeholder NJR or a second runner entry; (e) the
  P1a report shows too few joined kept pairs for the owner's decision; (f) any new record would carry prompt text.
- **Authorization:** this document authorizes no implementation. Each package needs the owner's answers that touch it
  (OD-P1 to OD-P12) and, for any GPU run, the owner's explicit go-ahead naming the plan.


## Result (2026-12-05)

Stage 1 is merged to `origin/main` the same day:

| Package | PR | Delivered |
|---|---|---|
| P1a | #709 | the read-only join (`src/learning/clip_pairs.py`, `framing_rules.py`, `clip_pair_sources.py`, `clip_pair_summary.py`) and `tools/learn_pair_report.py` |
| P1c | #714 | the Clip pairs pane and digest findings |
| P1b | #717 | forward `source_identity`, the `clip_pair_link` records and `tools/backfill_clip_pair_links.py` |

The backfill was **applied on the live records: 3068 `clip_pair_link` rows.** Stage 1 is complete.

**Stage 2 waits on the owner's decision under OD-P5**, taken on seeing P1a's measured report; nothing in Stage 2 or Stage 3 is built and no GPU run is authorized by this document.
