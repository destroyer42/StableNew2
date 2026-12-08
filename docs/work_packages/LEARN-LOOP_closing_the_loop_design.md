# LEARN-LOOP: closing Learning's loop (design)

Status: open

Status: owner decisions answered 2026-11-30 (sections 8 and 9). LOOP-1 to LOOP-4, LOOP-5a and LOOP-5b implemented (LOOP-4: LEARNING.md section 3.25, `record-outcome`; not yet run on live sittings;
LOOP-5b: LEARNING.md section 3.26, LoRA Strength in the phone test picker, one-LoRA pictures only, not yet tried on a real
phone). LOOP-3 is not yet looked at on a real phone. LOOP-5a (LEARNING.md section 3.21): every finished
ordinary or controlled experiment registers one blind sitting of at most 16 pictures; the stale open ones are closed
with `python -m tools.learning_close_finished` (dry run by default, applied by plan id). The phone one-tap for the bulk
close is not built (it needs a gateway control and page change); pairwise sittings are not built.
The assessment below is the read-only one of 2026-11-30. Owner item 4 ("close or add to learning").
Base: `main` at `5d039c7f`, read in worktree `learn-loop-design-a119c4`. Workflow: `docs/ai/workflows/DESIGN_REVIEW.md`.
Assessor: Claude Code, Opus 5.5. One model did this assessment. Section 6 is self-critique, not an independent review.

## 0. Summary

- **Where the loop breaks.** The owner's phone decisions have no reader that can change a default. There are 1,733 of
  them from 2026-11-22 to 11-30. What You Keep already finds real differences in them, but by contract it feeds nothing.
  The only default authority is a model's recipe (its favourite generation profile), and no Learning output ever changes
  it.
- **The owner's evidence and Learning's knobs don't overlap.** In the owner's production, sampler, steps and CFG never vary
  within a model. LoRA, embedding, prompt slot, PromptPack and model do. Learning recommends sampler, steps, CFG and
  scheduler. Observational evidence therefore cannot pick recipe settings. It can pick **what to test** and flag
  prompt-side and model-side effects.
- **Recommended (Option B2).** Add one derived digest over the existing readers. It produces proposals: *test this*,
  *make this the model's recipe* and *prompt note*.
  - Accepting a proposal does two things. It records a decision row in the existing evidence file, and it changes the
    favourite through the existing profile service.
  - A derived "What changed" journal shows each change with its keep rate before and after.
  - The phone shows both. A test runs through the existing phone Learning test path (P6) and comes back as a blind
    sitting.
  - Nothing changes without one owner tap, and there is no new queue, runner, store or history authority.
- **Packages.** Five: LOOP-1 to LOOP-5 (section 7). LOOP-5 follows the answer to OD-3.
- **Owner decisions.** Four (section 8), all answered. OD-3 was answered B + D + A (section 9).

## 1. Decision and criteria

**Operator outcome.**
1. Evidence the owner already produces (phone Keep/Delete, Rework, blind sittings, experiments, Model Comparison)
   changes what the app recommends or uses by default.
2. The app shows that it changed and why.
3. The app proposes the next test.

**Decision.** Where proposals come from, what one tap may change, where that act is recorded, and how the owner sees
it. All of this has to fit the owner's workflow: queue packs × models, walk away, triage on the phone, keepers to
Immich, warn don't block.

**Criteria.**
1. It uses evidence the owner already gives, and adds no new desktop chore.
2. A change is visible, attributable and reversible.
3. Evidence classes stay separate: controlled, observational, blind sitting, envelope and video (LEARNING invariants 5,
   6, 6a-6d, 8a).
4. There is no second queue, runner, history, compiler or profile authority.
5. Each package is a bounded change that can be tested hermetically.

## 2. Verified repository facts

| # | Claim | Evidence |
|---|---|---|
| F1 | `LEARNING.md` is the living document | `docs/Subsystems/Learning/LEARNING.md`, header "living document, edit in place" |
| F2 | Option B was accepted on 2026-11-15: keep the engines, add a catalog and an outcome/closure layer | Owner memory `learning-redesign-direction`. The assessment text is not in the repo. Its result is LEARNING §3.17 |
| F3 | LEARN-OUTCOME-870 is merged | `5c7efc69`, merge `6a102fc1` (PR #324); `src/learning/study_catalog.py`, `experiment_outcome.py` |
| F4 | LEARN-NAV-871 is merged | `ebf45ee9`, merge `8c9f7962` (PR #328); it is an ancestor of `HEAD`. LEARNING §3.18; `study_eligibility.py` |
| F5 | LEARN-JOIN is implemented and its report is read-only by contract | `docs/work_packages/LEARN-JOIN_decision_rates.md` "Explicit exclusions: No recommendation, score, Apply, publication, proposal or settings change reads this report"; LEARNING §3.20 |
| F6 | Review decisions are observational: soft scores 4.0 / 2.0, one count per image, never controlled | LEARNING §3.6; `recommendation_engine.py:446`, `:528`; `learning_record.DISPOSITION_SOFT_SCORES` |
| F7 | The engine is queried only from the Learning tab, for the current experiment's prompt text or a staged-curation item | `learning_controller.py:2461` (`get_recommendations_for_current_prompt`), `:3493` (`preview_staged_curation_suggestions`); `RecommendationEngine(` is constructed only in `learning_controller.py` |
| F8 | Apply changes only the Pipeline draft, and only by hand | LEARNING §3.6 "Apply to Pipeline"; invariant 3 |
| F9 | The default authority is the model's recipe: its favourite profile, else its first Research profile | `GenerationProfileService.plan_for_model` (`src/generation_profiles/service.py:287`), used by the packs × models builder (`pack_model_batch_recipes.py:117`) and the model picker. Phone recipes are Custom profiles (`src/app/phone_control/recipes.py`) |
| F10 | Learning profile publication never selects, applies or favourites | LEARNING §3.10 "it does not select, apply or favorite the result"; `GenerationProfileStore.publish_learning_profile` (`store.py:279`) |
| F11 | The next test is per checkpoint, on the desktop, and built from catalog claims and the planner | LEARNING §3.16; `next_actions.py`; candidates come **only** from `EvidenceProposalPlanner` / `evidence_gaps` |
| F12 | A phone test exists, but only for CFG, Steps, Sampler and Scheduler on a picture's recipe | LEARNING §3.21; `src/learning/phone_experiment.py`; `src/app/phone_control/learning.py`; STATUS: "not deployed, not tried on a phone" |
| F13 | Rating sittings have six result adapters. Only `learning_rating` and `review_scores` write Learning records | `src/video/video_eval_rating_task.py:69-77` (`_ADAPTERS`) |
| F14 | Stage picks ("which version you kept") are observational and feed nothing | `src/learning/stage_picks.py` module docstring |
| F15 | Rework results are recorded (`review_rework_result`) and only counted | LEARNING §3.20 "Re-work results"; `src/review/rework_results.py` |
| F16 | Owner rules: rating must not rewrite files, there is one central discard archive, and dispositions feed Learning | Owner memory `review-rating-no-file-rewrite`; LEARNING §3.3 and §3.4 (`<output root>/_archive`) |

### 2.1 Live data (read-only, 2026-11-30)

Read from the app checkout's `data/learning/` and `state/jobs.sqlite3?mode=ro`, and from the gateway's
`rating_tasks/` folder. Nothing was written. The scripts are under `C:\Users\rob\qual\tmp\learn-loop\`.

| Source | Count |
|---|---|
| Evidence rows | 2,274 |
| `review_disposition` | 1,776. All are from 2026-11-18 or later, and 1,733 carry a gateway receipt (phone). 1,411 retain, 347 discard, 14 rework, 4 cleared; 319 favourites; 1,495 name a job |
| `review_tab_feedback` | 90 (desktop, 2026-11-15 to 11-22). None from a phone Rate sitting |
| `learning_experiment_rating` | **17, all on 2026-10-27**, across 4 experiments. None since |
| Experiment sessions | 66: 34 ordinary sweeps, 29 LoRA Composition, 3 Compatibility Probe. **0 closed, 0 phone tests**, 2 sessions holding unrated drafts |
| Learning jobs | 996 in total. The last was admitted on 2026-11-21. 503 were admitted on 2026-10-12 alone |
| Production jobs | 55,584 `prompt_pack`, 1,672 `video_workflow` |
| Phone rating sittings | 19 manifests, 2026-11-27 to 11-30. 20 `done` and 2 `withdrawn` in the state folder. Their adapters are `answer_file`, `pairwise_csv`, `ranking_csv` and `ratings_csv`. **None writes Learning evidence** |
| What You Keep, run read-only through `decision_rates.load_report` | 12 models. **3 differ at model level** (one is 34 points below the rest). Of 124 option rows with at least 30 images, **10 show a difference**, all on embedding, PromptPack or slot. 75 decisions unjoined, 178 on videos |
| Within-model variation (at least 2 options with 30 or more images each) | LoRA 7, Embedding 4, PromptPack 4, prompt slots 6. **Sampler, steps, CFG, scheduler: 0** |

## 3. The current loop, and where it breaks

```
OWNER PRODUCTION                       EVIDENCE (learning_records.jsonl)        CONSUMERS                         DEFAULTS
packs x models  ──JobService──► jobs ─► phone Review ─► review_disposition ─┬─► RecommendationEngine ──(B1)──► Learning tab only,
(55.6k jobs)    (canonical path)        (1,733 in 8d)   (+favourite,reasons,│   review_only tier, per prompt     manual Apply to
                                                         lane, job id)      │   text (learning_controller:2461)  Pipeline DRAFT
                                                                            ├─► decision_rates "What You Keep"
                                                                            │   finds 3 model + 10 option ─(B2)─► nothing (LEARN-JOIN
                                                                            │   differences today                  exclusion F5)
                                                                            ├─► stage_picks ─────────────(B2)──► nothing (F14)
                        Rework ─► review_rework_result (28) ────────────────┘   counted only (F15)
                                                                                                                 model RECIPE =
BLIND PHONE SITTINGS   tools.review_gateway_rating ─► answer_file / CSV ─(B3)─► unblinded by hand ─► work-package    favourite profile
(19 in 4 days)          (agent-built manifests)       outside Learning (F13)    doc ─► a PR changes a default      (F9)  ◄──(B4)── no
                                                                                (no record ties default→evidence)          Learning writer
DESIGNED EXPERIMENTS   Design ─► Preview ─► Run ─► JobService ─► rate on desktop ─► learning_experiment_rating (17,
(66 sessions)                                       (canonical)   (stopped 10-27)     all 10-27) ─► experiment_strong?
                                                                                      ─► publish Learning profile ─(B4)─► selector only,
                                                                                         (§3.10)                          never favourited (F10)
MODEL COMPARISON       envelope ratings ─► excluded from recommendations (invariant 6) ─► conclusion only
NEXT TEST              catalog claims + planner ─► "What Should I Test Next?" (desktop, per checkpoint) ─(B5)─► production
                                                                                       evidence never feeds it (F5, F11)
SHOW CHANGE            ─(B6)─► no surface anywhere says "this default changed because ..."
```

| Break | What happens | Code |
|---|---|---|
| B1 | Phone decisions reach the engine, but the engine answers only for the prompt text open in the Learning tab, which the owner does not open. Its tier is `review_only`, so it never qualifies for automation | `learning_controller.py:2461`, `:3493`; LEARNING §3.6 tier table |
| B2 | The strongest observational reader (keep, favourite and reason shares with intervals) has a no-consumer contract. Today it shows 13 real differences that nobody acts on | `decision_rates.py`; LEARN-JOIN exclusions; `stage_picks.py` |
| B3 | Blind sittings, the one rating habit the owner kept, write outside Learning. Their conclusions become defaults only through hand-written docs and PRs | `video_eval_rating_task.py:69-77`; `tools/review_gateway_rating.py` |
| B4 | Nothing Learning produces can become a model's recipe. Publication stops at the selector, and Apply stops at the Pipeline draft | `store.py:279`, `service.py:287`, LEARNING §3.10 |
| B5 | The next test comes from catalog gaps per checkpoint. It ignores what production evidence is unsure about. Phone tests cover only the four settings production never varies (F12, §2.1) | `next_actions.py`, `phone_experiment.py` |
| B6 | No journal of changes, and no before/after | (absent) |
| B7 | Open experiments accumulate: 66 open and 0 closed. The owner never sees closure | `experiment_outcome.py`; Library filter |

## 4. Invariants and ownership that stay

- **Canonical path.** Intent → Compiler → NJR → JobService → Queue/Repository → `PipelineRunner.run_njr` → Handler →
  Artifacts/History. A proposed test is an ordinary Learning experiment admitted by
  `QualificationBatchService.admit_entry` / `submit_experiment_jobs` (LEARNING §3.21). Nothing here calls a runner,
  backend or queue directly, and nothing adds a queue, runner, compiler, history or profile authority.
- **Evidence authority.** `learning_records.jsonl` through `LearningRecordWriter.append_record` stays append-only, and a
  failed append is shown (invariant 8). New rows are new record kinds that `RecommendationEngine` ignores (LEARNING §10,
  "unknown kinds must be ignored").
- **Default authority.** `GenerationProfileStore` / `GenerationProfileService` (immutable revisions, `set_favorite`). A
  change to a default is a profile-service act. It never edits a PromptPack (the owner's decision in phone P3, Q2), a
  prior job or the Pipeline's saved settings.
- **Evidence classes.** Observational rows never become controlled evidence and never reach `experiment_strong`
  (invariant 5). Model Comparison, Grid, LoRA Composition and Embedding stay experiment-local (6, 6a-6c). Video stays
  isolated (8a).
- **Derived, not stored.** As with the outcome rule (invariant 13), a digest or proposal is re-derived and never stored
  as a conclusion. Only the owner's act is recorded.
- **Review rules.** Rating never rewrites a file. Discard archives into the one `_archive`. Dispositions feed Learning.
- **Gateway boundary.** `review_gateway_apply` keeps no reference to the queue, runner or `JobService` (RG-100
  invariant 6). The phone queues only through the existing `GatewayActions` → `admit_phone_records` path.

## 5. Alternatives

| Option | What it is | For | Against |
|---|---|---|---|
| **A. Minimal: show What You Keep on the phone** | A read-only phone section that mirrors the report | Cheap, with no new semantics | It closes nothing (B4-B6 remain). The owner still has to read intervals and act by hand somewhere else |
| **B1. Feed keep rates into the engine with more weight** | Treat favourites as 5.0 and change thresholds | Reuses the engine | The engine is prompt-scoped and reachable only on the Learning tab (B1). Production doesn't vary its knobs (§2.1), so it would recommend nothing new. It also invites confounded "best value" claims |
| **B2. Digest, proposals and one-tap accept (recommended)** | A pure digest over the existing readers, plus three proposal kinds, an accept path through the profile service, a journal, phone cards and sitting outcomes | It closes B1-B7 with existing authorities, keeps the evidence classes, and fits the phone workflow | It needs one new contract exception (OD-L1). Observational proposals can be confounded, which the design mitigates (section 6) |
| **C. Automatic defaults** | Apply significant differences to recipes with no tap | Fully closed | Confounded by pack × model mix. It goes against invariant 5 and against the owner seeing why. "Warn, don't block" is about running jobs, not about silent changes |
| **D. A unified evidence engine** | Replace the engines with one model | Conceptually clean | The owner rejected this on 2026-11-15 (Option B). It has a large blast radius |

## 6. Recommended design (B2)

### 6.1 Learning Digest (derived, pure)

`src/learning/learning_digest.py`, with no Tk. It runs on a worker, writes nothing and is re-derived whenever it opens.
It composes the readers that exist today:

| Input | Reader |
|---|---|
| Keep, favourite and reason shares | `decision_rates.build_report` |
| Stage picks | `stage_picks` |
| Experiment outcomes | `experiment_outcome.derive_outcome` over `LearningExperimentStore` |
| Controlled findings | `ProfilePublicationService.evaluate` / `profile_publication.controlled_sample` |
| Next actions | `next_actions` (the AI-LEARN-830 set), per model in the report |
| Sitting outcomes | the LOOP-4 rows |

It emits **findings**. Each finding carries its class (`controlled`, `observational`, `blind_sitting`, `envelope`,
`video`), its source fingerprint and its limitation text. It also emits ranked **proposals**:

| Kind | When | Accept does |
|---|---|---|
| `test_this` | An observational difference or a model-level signal exists on a factor that has no controlled evidence. Or a model has no controlled recipe evidence and the owner keeps using it (the 3 models that differ) | Prepares a phone Learning test (P6 `prepare_picture_test` / `prepare_proposal_test`). Admission is still the owner's separate confirm. Today this is limited to the P6 variables for a card; LOOP-5b added LoRA strength to the phone test picker (LEARNING 3.26) but no card proposes it |
| `make_default` | A controlled finding is publishable or already published for a model (§3.10 rule unchanged), or an accepted blind-sitting outcome names a profile | Publishes the Learning profile if needed, then `set_favorite(identity, ref)` for that model. The previous favourite is kept in the decision row so that Undo restores it |
| `prompt_note` | An observational difference on an embedding, LoRA, slot or PromptPack (all 10 of today's differences) | Records "noted" only. It never edits a pack (Q2). Its "Test it" routes to the existing LoRA Composition or Embedding frame on the desktop |
| `finish_or_close` | Experiments are awaiting ratings, or were left open after their jobs ended | Opens Learning Review, or closes them as "insufficient evidence, closed by operator" (OD-1), each one confirmed |

**Confounding guard.** A `make_default` never comes from observational data alone. Observational data can only produce
`test_this` or `prompt_note`. Model-level rows are also reported **within matched packs × models batches**: the same
`review_batch` and the same pack row, with each model counted only where its rival also appears. This uses the N5 batch
identity that LEARN-JOIN already stamps. A model signal that disappears under matching is shown as "depends on what was
queued".

**Ranking.** The order is: finish generated work, then make a default from evidence that is already controlled, then
the cheapest test that would settle a difference in the most-used model, then notes. This matches the AI-LEARN-830
rule, which puts finishing unrated work before new generation. At most 3 cards show; the rest go behind "More".

### 6.2 Owner act and journal (the only new writes)

- **Decision row.** One new record kind, `learning_proposal_decision`, written through `LearningRecordWriter.append_record`.
  It holds:
  - `proposal_id` and `evidence_fingerprint`;
  - `kind`;
  - the decision: `accepted`, `not_now` or `never`;
  - the change, if any: the profile ref, the previous favourite ref, the model identity and the test experiment id;
  - the channel (phone or desktop) and the gateway receipt.

  The engine and analytics ignore it as an unknown kind. "Not now" hides the proposal until its fingerprint changes.
  "Never" hides it for that model and factor.
- **Default change.** The only writes are `GenerationProfileStore.publish_learning_profile` (when a profile is needed)
  and `set_favorite`. These are existing writers with their own locks and revision rules. Undo means
  `set_favorite(previous)` plus a decision row; no revision is deleted.
- **"What changed" journal.** It is derived from the decision rows and the profile revisions. Each entry is "On
  <date>, <model>'s recipe became <profile> because <finding, class, n>". It also shows the **keep rate since**: the
  decisions on that model's jobs before and after the change, by the LEARN-JOIN rule. It reads "not enough yet" until
  30 images exist on each side.
  - *Unknown to verify in LOOP-2:* does the NJR record which profile revision it applied? If it does, join on it.
    If not, join by model plus date plus equal recipe settings, and say so in the entry.
  - Blind-sitting entries (LOOP-4) appear in the same journal. Those defaults change by PR, and the journal records
    that link.
  - **Verified in LOOP-2.** Only a packs x models batch stores the applied profile revision in the NJR
    (`provenance.metadata.batch.cell.recipe`). Picking a model in the Pipeline tab, Add to Job and phone runs store no
    profile, so the journal joins on the recorded ref where there is one and otherwise on model, date and equal
    settings, and says how many of each.
  - A fourth decision value, `undone`, marks the Undo row.

### 6.3 Surfaces

- **Desktop.** The What You Keep window (`keep_rates_window.py`, Simple and Advanced) gains **Suggestions** and **What
  changed** panes over the digest. No tab is added, and `LearningController` gains nothing (LEARNING §9 debt). The
  loader sits beside `keep_rates_loader.py`.
- **Phone.** A "Learned" section lists the proposal cards and the last 5 journal entries, with Accept, Not now and
  Test it. It is built on the existing section and control pattern (`src/app/phone_control/sections*.py`, `plan.py`,
  `recipes.py` as the precedent for a profile write, and `learning.py` for the test).
  - The sync is the existing outbound PC → gateway sync. Accept arrives as a receipt-idempotent control.
  - Test it reuses P6 preparation, and admission stays the owner's separate confirm.
  - Following the image-first rule, the section is a list view of its own and never overlays pictures.
- **Results return as sittings.** P6 already registers a blind `learning_rating` sitting when a phone test's jobs end,
  and those scores are controlled `learning_experiment_rating` rows. When the rule is met, the digest turns the outcome
  into a `make_default` card.

  The full loop is: production evidence → `test_this` → phone test → blind sitting → controlled finding →
  `make_default` → journal → keep rate since.

### 6.4 Sitting outcomes (LOOP-4)

`python -m tools.review_gateway_rating record-outcome <task>` runs after unblinding. It reads the sitting's answers and
its key file, and appends one `blind_sitting_outcome` row:

- the task id, kind and item count;
- the arms (opaque labels mapped to job, profile or workflow refs);
- the per-arm result;
- an optional `supports` ref (the profile or workflow default it backs);
- for video, everything under its own key, as invariant 8a requires.

The row feeds no recommendation. It feeds only the digest's findings and the journal. The UNBLIND session's findings,
not waited on here, decide whether any existing adapter output needs a one-off import.

### 6.5 Self-critique (weakest assumptions)

1. **"Keep-rate differences are worth acting on."** The owner keeps about 80% of images, so keep is a coarse signal.
   Favourites (319) discriminate more. Bonferroni with a floor of 30 is conservative, and the LEARN-JOIN document puts
   telling 85% from 80% at about 900 images. Today's 13 differences may be partly pack-mix artefacts. *Mitigation:*
   observational data never makes a default, only a test or a note, and the matched-batch view is shown.
   *Invalidating evidence:* if most differences vanish under matching, LOOP-1 should keep only `test_this` and
   `finish_or_close`, and drop model signals.
2. **"The owner will do the tests."** P6 is not deployed or tried on a phone, and Learning ratings stopped (OD-3). If
   the owner ignores `test_this` cards, the controlled half never runs. *Mitigation:* the cards are cheap (one tap, a
   sitting of at most 16 pictures). OD-3 decides LOOP-5.
3. **"A recipe is the right default."** It is, for packs × models (F9) and the picker. Phone Run pack compiles from the
   desktop pack settings plus a named recipe (`run_pack.py` docstring). Whether a phone pack run uses the model's
   favourite without being told needs a check in LOOP-2. If it does not, the journal must say "desktop and batches
   only".
   **Checked in LOOP-2:** it does not. A phone pack run compiles from the Pipeline tab's working settings and never
   reads a favourite; the journal and the card say so.
4. **Contract change.** The LEARN-JOIN exclusion (F5) blocks this design, which is why OD-L1 exists. The
   recommendation engine's treatment is still unchanged.

## 7. Implementation packages

Each package gets a fresh session under `docs/CODEX_WORK_PACKAGE_TEMPLATE.md`. No package calls a GPU, WebUI or model,
and all tests are hermetic: temp records, a temp `JobRepository`, a fake gateway, injected confirmation. Usage figures
are expectations to check against the measured line (`docs/AI_MODEL_SELECTION.md`).

| Package | Scope | Files | Tests | Depends on | Claude Code / Codex | Expected usage |
|---|---|---|---|---|---|---|
| **LOOP-1 Digest and proposals** | Pure digest, the matched-batch view of models, the 4 proposal kinds and ranking, with no writes. Lifts the LEARN-JOIN "no proposal reads this" exclusion (OD-L1) | new `src/learning/learning_digest.py`; additive `decision_rates.matched_model_rows`; reads `stage_picks`, `experiment_outcome`, `profile_publication`, `next_actions`; LEARNING §3.20 / new §3.22; LEARN-JOIN document | new `tests/learning_v2/test_learning_digest_loop1.py`, table-driven: observational data gives only `test_this` / `prompt_note`; controlled evidence gives `make_default`; matching removes a pack-mix artefact; fingerprint stability; nothing written (`mode=ro`, temp dir unchanged); video and Model Comparison excluded | OD-L1 | Sonnet 5.5 High / GPT-6.1 Sol High | ~6M cache-read, ~70k output |
| **LOOP-2 Accept, Undo and journal (desktop)** | The `learning_proposal_decision` kind; accept through `publish_learning_profile` + `set_favorite`; Undo; the derived journal with keep rate since; Suggestions and What changed panes; checks the NJR profile ref (§6.2) and the phone recipe default (§6.5-3) | new `src/learning/proposal_decisions.py`, `src/learning/learning_journal.py`; `src/gui/controllers/keep_rates_loader.py` (or a sibling loader); `src/gui/views/keep_rates_window.py`; `src/generation_profiles/service.py` (read only unless a narrow `favorite_with_basis` helper is needed) | tests for: an append failure is shown and not reported as accepted; accept → favourite → `plan_for_model` uses it; Undo restores the previous favourite; a stale fingerprint is refused; the journal's before/after under the 30 floor; real-Tk panes with injected confirmation (a live messagebox hangs tests) | LOOP-1 | Opus 5.5 High, or Sonnet 5.5 XHigh (it writes to the default authority) / GPT-6.1 Sol XHigh | ~10M cache-read, ~110k output |
| **LOOP-3 Phone "Learned" section** | Cards and journal on the phone; Accept / Not now / Never controls, receipt-idempotent; Test it → P6 prepare, with admission as a separate confirm | `src/app/phone_control/sections*.py`, a new `learned.py` control, `plan.py` registry; gateway static UI; `REVIEW_GATEWAY.md` new section | headless-browser and hermetic tests as for P6/P7: replayed receipt is a no-op; a stale proposal is refused with why; the image-first height check holds; the gateway has no queue reference (RG-100 inv. 6). Staging gateway before production (owner-visible) | LOOP-1, LOOP-2 | Sonnet 5.5 High / GPT-6.1 Sol High | ~8M cache-read, ~90k output |
| **LOOP-4 Sitting outcomes** | The `record-outcome` command and the `blind_sitting_outcome` kind (video under its own key); the digest lists them; the journal links "default changed by PR <n>" | `tools/review_gateway_rating.py`, `src/video/video_eval_rating_task.py` (read answers and keys), `src/learning/learning_digest.py` (input); TESTING note | tests per adapter (`answer_file`, `pairwise_csv`, `ranking_csv`, `ratings_csv`); a missing or mismatched key is refused; idempotent per task; the engine ignores the kind; the video reader isolation test (`test_video_quality_review_211.py` pattern) | LOOP-1; informed by UNBLIND | Sonnet 5.5 Medium / GPT-6.1 Sol Medium | ~4M cache-read, ~40k output |
| **LOOP-5 Rating where the owner rates** (gated on OD-3) | 5a: every finished ordinary or controlled experiment (not only phone tests) registers one blind `learning_rating` sitting, and the 66 open experiments get a one-tap "close all finished as insufficient evidence". 5b: LoRA weight as a phone test variable (the most-varied production factor, §2.1) | `src/app/phone_control/learning.py`, `src/learning/phone_experiment.py`, `lora_variant.py`; LEARNING §3.21 | sitting registered once per experiment; a changed picture refuses; LoRA weight readback proves the executed prompt (invariant 7); bulk close writes only `closure` blocks | LOOP-3; OD-3 answer | Sonnet 5.5 High / GPT-6.1 Sol High | ~7M cache-read, ~80k output |

**Order (owner decisions of 2026-11-30).**

1. **LOOP-1**, then **LOOP-2**. The visible change comes first; LOOP-2's desktop panes stay minimal.
2. Then **LOOP-3** (phone).
3. Then **LOOP-5a**: small pairwise sittings of 16 pictures or fewer, and bulk-closing stale experiments.
4. **LOOP-4** may run in parallel after LOOP-1, since it touches different files. Both touch `learning_digest.py`,
   so LOOP-4 adds its input after LOOP-1 lands.
5. **LOOP-5b** (LoRA weight as a phone test variable) comes after 5a.

**Acceptance for the whole loop.** In hermetic tests, with no GPU:

1. A fixture of phone decisions that differs on CFG across matched batches yields `test_this`, never `make_default`.
2. The fake P6 sitting's controlled ratings then meet the rule and yield `make_default`.
3. Accepting makes `plan_for_model` return the new profile.
4. The journal shows the change, and "not enough yet" for the keep rate since.
5. Undo restores the previous favourite.
6. No row reaches `RecommendationEngine` as controlled evidence, and nothing calls `JobService` except the P6
   admission the owner confirmed.

**Exclusions.**
- No automatic default change.
- No PromptPack edits.
- No changes to the engine's tiers or thresholds.
- No video recommendations.
- No AI Assist call (AI-PLAN-430 stays gated).
- No backfill or rewrite of evidence.
- No STATUS.md edit outside each package's own closeout.

## 8. Owner decisions

| ID | Decision | Recommended | Blocks | Owner, 2026-11-30 |
|---|---|---|---|---|
| OD-L1 | May What You Keep feed **proposals** (never settings), which reverses the LEARN-JOIN exclusion? | Yes, but only as `test_this` / `prompt_note`; observational data never makes a default | LOOP-1 | **Yes**: phone decisions may feed proposals, only as `test_this` or `prompt_note`, never a default |
| OD-L2 | May one tap make a controlled Learning finding a model's recipe (its favourite), with Undo? This is the first time Learning would change a default | Yes, phone or desktop, recorded and reversible | LOOP-2, LOOP-3 | **Yes**: one tap may set the favourite, with Undo. Built in LOOP-2 |
| OD-L3 | Should blind-sitting outcomes be recorded in Learning as evidence, even though they feed no recommendation? | Yes | LOOP-4 | **Yes**: recorded as Learning evidence (LOOP-4) |
| OD-3 | Why did rating stop? (section 9) | The owner chooses | LOOP-5 | **B + D + A** (section 9) |

## 9. OD-3: why rating stopped (options for the owner)

Evidence common to all options:
- Desktop experiment ratings: 17 rows, all on 2026-10-27, none since.
- The owner still decides on the phone (1,733 decisions in 8 days) and finished about 20 blind phone sittings between
  2026-11-27 and 11-30.
- The owner's interview on 2026-11-25 said "Keep/Delete + Favorite, optional reason tags; no stars".

So rating did not stop. *Desktop star rating of Learning experiments* stopped.

| Option | What the evidence shows | What it implies for the design |
|---|---|---|
| **A. Rating moved to the phone** | Phone review began 2026-11-18 to 11-22, and blind sittings get done quickly. The desktop Rate step uses stars and subscores, which the owner said they don't want | LOOP-5a becomes core: every experiment comes back as a blind phone sitting, and desktop rating is secondary. Experiments are sized for a sitting (about 16 pictures or fewer, pairwise or score). Do LOOP-3 before LOOP-2's desktop panes |
| **B. Ratings never paid off** | 4 experiments rated, none Complete, 0 closed. Zero applied recommendations at audit time. Publication never favourites (F10), and no screen ever showed a change (B6) | Build the visible change first: LOOP-1, then LOOP-2. Ask for ratings only through a card that says what will change ("rate 12 pictures to settle CFG for model X") |
| **C. The experiments weren't the owner's questions** | 503 Learning jobs were admitted on 2026-10-12 alone, mostly catalog-proposal batches. The owner wants prompts, LoRA and embedding weights, and settings per model. Production never varies sampler, steps or CFG within a model, and these are the four variables the catalog and the phone test offer | `test_this` comes from production variation (LoRA, embedding, slot), and LOOP-5b (LoRA weight on the phone) moves ahead of LOOP-4. Demote catalog-gap proposals below production-driven ones in the LOOP-1 ranking |
| **D. Rating was too slow or looked broken** | 996 Learning jobs across about 59 experiments meant many pictures per experiment, each with stars and subscores. Until 2026-11-07 (`fix/learn-evidence-consistency`, PR #261), a refresh failure after a saved rating showed "Error saving rating" and stopped Save & Next (LEARNING §3.3) | Keep proposals to the 2 × 6 pilot size or smaller and use pairwise picks. Bulk-close stale experiments (LOOP-5a). No extra work on the desktop rating flow beyond what already landed |

A and C can both be true. If the owner picks both, the order is LOOP-1 → LOOP-3 → LOOP-5 (5b first) → LOOP-2 → LOOP-4.

**Owner answer, 2026-11-30: B + D + A.** In the owner's words: "It didn't ever result in any tangible benefit.
Seemed like the functionality was broken, so no ROI. It's easier to do ratings on the phone now."

C was not chosen. The resulting order is in section 7. What it asks of the digest (LOOP-1): a suggested test is at
most 16 pictures, and every card says what accepting would change.

## 10. Risks

| Risk | Mitigation |
|---|---|
| Confounded observational differences become false advice | They never make a default; the matched-batch view; limitation text on every card; "not enough yet" is shown honestly |
| A default change surprises the owner | Only one tap changes a default. The journal and Undo, plus the profile's immutable revisions, make it reversible |
| Phone cards crowd the image-first UI | A separate list section, at most 3 cards, with the e2e height check |
| P6 is untried on a real phone, so the test half could fail in practice | LOOP-3 goes through the staging gateway before production; the owner looks at the visible changes there |
| Evidence-file growth and lock contention from new kinds | One row per owner act. The same process lock is used. Readers already scan the whole file (LEARNING §4); acceptable at today's 2.3k rows |
| More code in `LearningController` (the god-controller debt) | None goes there; digest and journal live in `src/learning/`, loaders beside `keep_rates_loader.py` |
| A second history authority creeps in | The journal is derived; decision rows live in the one evidence file; profiles stay in their store |
| Public repo leaks owner data | Docs and tests use aggregates and fixtures only; no pack names, prompts or LAN details |

## 11. Stop conditions and authorization

- This document does not authorize implementation. Each package needs owner approval of OD-L1 to OD-L3 as they apply,
  and its own session.
- Push, PR and merge go through the orchestrator under `AGENTS.md` section 5. This branch is committed locally only.
- Any package that finds the NJR records no profile ref (§6.2), or that phone runs ignore favourites (§6.5-3), states
  the narrower claim in its journal text and does not widen scope to change the compiler.
