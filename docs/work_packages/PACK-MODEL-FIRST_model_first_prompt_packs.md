# PACK-MODEL-FIRST: pick the model first, then see only what applies to it

Status: open

Design, accepted by the owner on 2026-12-20. No code yet. Line numbers are from `main` at `6aa70cd1d` (2026-12-20).

## 1. Summary

- **Problem.** A prompt pack is written once, in SDXL style. For another model StableNew converts it when the job is
  made: it takes out weights, negative prompt, embeddings and LoRAs the model cannot use. That is safe, but the screens
  do not show it well, and there is nowhere to write better words for that model.
- **Proposal.** Keep one pack per idea. Let a pack hold an optional **section per model family** with that model's own
  words, negative prompt, LoRAs and settings. What has no section works as it does today.
- **Screens.** The model is the first choice on the PC and the phone. Packs, stages, LoRAs and settings then show only
  what applies. Hidden values stay saved.
- **Existing packs** are not changed and give the same SDXL jobs. Queued jobs and replays never change.
- **Build.** Six packages. The first changes no pack file: it shows, on both phone and PC, what applies to the chosen
  model and what each pack would lose.
- **Owner decisions:** all four recommended answers accepted on 2026-12-20, section 10.

## 2. What each model allows today

Marks: **[S]** StableNew's choice, so we could change it. **[M]** the model's own nature or its maker's advice.
Sources are under the tables. LoRA counts are `main` today; the parallel package IMG-LORA-FAMILIES is raising them.

| | SDXL | FLUX.1 (dev, schnell) | FLUX.2 Klein 4B |
|---|---|---|---|
| Prompt style | Weighted tags [M] | Plain sentences [M] | Plain sentences [M] |
| Negative prompt | Yes | No [S, follows from CFG 1] | No [S, follows from CFG 1] |
| Weights `(word:1.2)` | Yes | Taken out, word kept | Taken out, word kept |
| Embeddings | Yes | No [S] | No [S] |
| LoRAs | No fixed limit | 0 [S] | 1, only if the file names Klein 4B [S] |
| Sizes | Free | Multiples of 16, 256 to 2048 a side [S] | 768x1024, 1024x1024 [S] |
| Sampler / scheduler | Free | Euler / Simple [S] | Euler / Beta [S] |
| Steps | Free | dev 1-150, default 20 [S]; schnell 4 [M] | 4 [M] |
| CFG | Free | 1; dev also has guidance 0-30, default 3.5 | 1 |
| Stages | Text to image, image to image, ADetailer, upscale | Text to image [S] | Text to image; edit of one picture [S] |

| | Z-Image-Turbo | Qwen-Image | Ideogram 4 |
|---|---|---|---|
| Prompt style | Plain sentences [M] | Plain sentences [M] | JSON caption is best; plain text is wrapped [M] |
| Negative prompt | No [M] | 20B: yes. 2.1 and 2.1 Turbo: no [M] | No [S] |
| Weights `(word:1.2)` | Taken out; refused if typed by hand [S] | Taken out, word kept | Taken out, word kept |
| Embeddings | No [S] | No [S] | No [S] |
| LoRAs | 2 pinned files, 0.4-1.0 each, 1.4 together [S] | 0 [S] | 0 [S] |
| Sizes | Multiples of 16, 512x512 to 2048x2048 in area [M, see note] | Multiples of 16, 256 to 2752 a side [S] | Multiples of 16, 256 to 2048 a side, at most 6:1 [S] |
| Sampler / scheduler | Euler / Beta [S] | Fixed per version [S] | Its own [M] |
| Steps | 9 [M] | 20B 10-50, default 20 [S]; 2.1 25; Turbo 8 | 12, 20 or 48 [M] |
| CFG | 1 [M] | 20B 4 [M]; others 1 | Fixed presets [M] |
| Stages | Text to image, ADetailer, upscale by upscaler model [S] | Text to image [S] | Text to image [S] |

**Read from code** (`src/image_backends/`):

- Prompt style, features and stages per model: `model_policy.py:730-741` (SDXL), `:597-621` (FLUX.1), `:490-519`
  (Klein), `:398-439` (Z-Image), `:682-694` (Qwen), `:537-563` (Ideogram).
- Values: `forge_flux1_profile.py:74,175-191,205-211`; `forge_klein_profile.py:139-152`;
  `forge_zimage_profile.py:51,99-105,150,349-357`; `comfy_qwen_image_profile.py:93-109,160-214,240-278`;
  `diffusers_ideogram4_profile.py:120-136,171-198`.
- Taking out weights: `src/prompting/prompt_adaptation.py:250`. The negative prompt and embeddings go when the policy
  says unsupported (`:58-60`).

**From the makers**, as already cited in `docs/Subsystems/Image/MODEL_PROFILES.md` sections 2.2a to 2.2f: the Z-Image
card (steps, CFG, no negative), the Qwen-Image card (CFG 4 with a negative prompt) and Ideogram's caption rules and
presets. Their pages were not read again for this design. Z-Image's size range comes from the base model's card, so for
Turbo it is an inference. "Plain sentences" is the style recorded in our policy table; PMF-4 must check each maker's own
prompt guide before it writes any help text.

**Two lessons.**

1. Many limits are ours and will move. Screens must read the policy table, never a copied list.
2. Some rules differ inside a family (Qwen 20B takes a negative prompt, 2.1 does not). So a section belongs to a
   *family*, and the exact *checkpoint* still decides which parts of it are used.

## 3. What is shared and what belongs to one model

| Shared by all models | Belongs to one model |
|---|---|
| Pack name, folder, output names | The wording of a row |
| Rows, their order, their meaning | Negative prompt |
| The basic wording (the idea and subject) | LoRAs and strengths, embeddings |
| Matrix slots and their values | Size, steps, CFG, sampler, VAE |
| Number of runs, seed choice | Stages: ADetailer, upscale, image to image |
| | Pose and identity units (SDXL today) |

Matrix slots stay shared on purpose. `[[hair]]` means the same in every section, so one change of values reaches every
model. A slot whose value itself holds weights is converted, as today.

## 4. Three ways to store it

| | (a) One pack, section per model | (b) One pack per model, linked | (c) Today's pack, better screens |
|---|---|---|---|
| Own words per model | Yes | Yes | No |
| One idea stays one thing in the list | Yes | No, up to six entries | Yes |
| Change a row or slot once | Yes | No, the copies drift apart | Yes |
| Existing packs | Unchanged | Unchanged, then multiplied | Unchanged |
| Same pack over several models | Simple | Must follow links | Simple |
| Work | Medium | Medium, plus keeping links right | Small |
| Main risk | A section is forgotten after a row changes | Copies differ unnoticed | Other models stay second best |

**Recommended: (a), reached through (c).** The better screens come first and help at once. Sections come after, and only
where the owner wants them. (b) is rejected because every row fix would have to be made several times.

## 5. The pack file

Today's fields keep their place and meaning. Two optional parts are added; the version number stays 1, as the pack guide
asks for optional additions (`PROMPTPACKS_AND_PROMPTING.md` section 14).

```text
pack_data.slots[n]
    text, negative, loras, embeddings ...   as today: the basic wording
    model_sections                          new, optional
        z_image:  { text, loras }
        flux1:    { text }
model_settings                              new, optional, beside preset_data
    z_image: { size, stages ... }           only values that differ from the model's recommended ones
preset_data                                 as today: the settings of the basic version
pack_data.written_for                       new, optional; missing means SDXL style
```

Rules:

1. **A part that is there is used as typed.** It is checked, but not converted.
2. **A part that is missing falls back** to the basic wording, converted as today.
3. An **empty LoRA list** in a section means "no LoRAs". A missing list means "the pack's LoRAs that fit".
4. A section may not name a checkpoint of another family. A row with only a section for another family is still a row.
5. Family names are the ones the policy table uses. An unknown name is kept in the file and ignored, with a note.

Order of settings, weakest first: program defaults, the pack's `preset_data`, the pack's `model_settings` for the
chosen family, then what the owner set for this run. **When the pack has no settings for the chosen family**, and that
family is not the one the pack was written for, the model's recommended settings replace the pack's sampling, size and
stages (question 4). Otherwise SDXL's steps or size would leak into another model wherever that model lets them vary.

A Packs x Models batch follows the same order: the pack's settings for a model's family go over its basic ones and
over that model's recipe, and under the Pipeline settings when the override box is ticked (PMF-BATCH-SETTINGS). A phone
pack run filters LoRAs and embeddings with the batch's own rule and says what it left out (PHONE-PACK-EXTRAS-FIT).

Compiling stays in one place. `PromptPackNormalizedJobBuilder` already picks the row in `_selected_pack_row`
(`src/pipeline/prompt_pack_job_builder.py:764`) and merges settings in `_prepare_entry` (`:385`). The section is chosen
there, before conversion. There is no second compiler, and words the owner types for one run still win over the section.
The job records which section was used, without any prompt text. A pack without sections records nothing new, so its
jobs stay identical.

## 6. Model first

**Choosing.** Pick the family, then the checkpoint if there is more than one. The last choice is remembered. A checkpoint
StableNew cannot identify is listed under "Not identified", shows every setting, and converts nothing, as today.

**What each pack says for the chosen model:**

| Mark | Meaning | Can run |
|---|---|---|
| Written for it | Has a section for this family, or was written for it | Yes |
| Converted | Works; says what is left out, for example "negative prompt, 2 LoRAs" | Yes |
| Not checked | A LoRA in it is not identified yet | Yes, if the LoRA rule allows it |
| Cannot run | Something it needs is impossible here, for example a pose unit | No, with the reason |

Packs are sorted in that order, and "Cannot run" is folded away with its count. A pack with nothing for the model is
therefore not hidden: it shows as "Converted", with a button "Write words for this model".

**LoRAs** come from the one shared rule IMG-LORA-FAMILIES is building. This design only asks it "does this file fit this
model" and shows the answer and reason. It adds no second rule.

**Hidden values are kept.** Switching from SDXL to Z-Image hides the negative prompt and CFG. Switching back shows them
again exactly as they were. Nothing hidden is saved over, cleared or sent. One line says how many saved values are not
used, and tapping it lists them.

**Several models in one go** (Packs x Models on the PC):

- Each pack and model pair uses its own section and settings. Pairs without a section are converted.
- The summary lists each pair with its mark from the table above, before anything is queued.
- Settings shared by all chosen models are shown once; the others are shown per model, folded.

**The comparison matrix** (Prompt x Model, Learning) keeps sending the *same basic words* to every model. That is what
makes it a fair test. A later option may compare "each model at its best" with its own sections, but its results must be
labelled differently and never mixed with the fair test.

## 7. Help with each model's way of writing

| What | How | Who decides |
|---|---|---|
| Weights, `BREAK`, unsupported negative, embeddings, LoRAs that do not fit | Rule, at queue time, as today | Nobody; the screen shows it |
| Start a section from the basic wording, already converted | Rule, on a button | Owner edits or keeps it |
| Tags into sentences | AI helper writes a draft | Owner says yes per row |
| Negative words into positive ones ("no blur" to "sharp") | AI helper writes a draft | Owner says yes per row |
| Ideogram JSON caption | Plain text is wrapped by rule today; the helper may draft a full one | Owner says yes; the official check must pass |
| LoRA trigger words, names of characters, exact look | Must be typed | Owner |

- The helper never runs at queue time and never saves by itself. A draft shows old and new side by side.
- `[[slots]]` and trigger words must come through unchanged; a draft that lost one is refused by rule.
- Each family gets one short line of writing help above the box, for example "Write sentences. No weights, no negative."

## 8. Existing packs, backup and the way back

- **Nothing is migrated.** A pack changes only when the owner saves a section for it.
- **SDXL proof.** A test compiles a set of sample packs before and after and compares prompts, settings and stages. Any
  difference fails the build. The same test runs with an unused section added: SDXL jobs must still be the same.
- **Backup.** Before the first section is saved, the file is copied to a backup folder beside the packs folder, not
  inside it, so it never shows up as a pack. "Restore the version from before sections" brings it back.
- **Small way back.** "Remove this model's section" returns that model to conversion. The basic wording is untouched.
- **Queued and finished jobs** hold their final words and settings already. They never open the pack again.
- **Older StableNew.** It can read such a pack and ignores sections. But it keeps unknown row fields by row number
  (`prompt_pack_model.py:342-351`), so moving rows there could attach a section to the wrong row. After going back to an
  older version, restore the backup before editing that pack.
- **Text export** (TXT, TSV) has no place for sections. It warns, as it does for pose settings.

## 9. The screens

PC and phone show the same choices, words and order. Both read one summary the PC makes, so they cannot disagree.

**Phone** (Create, Prompt packs). Today the list shows only names and row counts, and the checkpoint is one field among
the run settings (`packs.js:46`, `src/app/phone_control/run_pack.py:176`).

```text
 Prompt packs                          Beach portraits
 Model  [ Z-Image-Turbo      v ]       Model  Z-Image-Turbo      (change)
 Find a pack [_____________]           Converted. Left out: negative, 2 LoRAs
                                       [ Write words for this model ]
 WRITTEN FOR IT
  City at night        12 rows         [x] 1. A woman on a beach at ...   Edit
 CONVERTED                             [x] 2. Own words for Z-Image       Edit
  Beach portraits       8 rows
   leaves out negative, 2 LoRAs        Settings
 CANNOT RUN (2)               >         Size   [ 1024 x 1024 v ]
                                        ADetailer [off]   Upscale [off]
                                        Fixed: 9 steps, CFG 1, Euler / Beta
                                        3 saved values not used here      >
                                       2 rows x 1 run = 2 jobs  [ Check ]
```

Editing a row offers **Use for this run** (as today) and **Save for Z-Image**. The second changes the pack file on the
PC. It needs a new, checked request, the pack's fingerprint (refused if the pack changed meanwhile) and the usual
confirmation. With the PC away the edit can be used for a queued run, but a save waits until the PC is back.

**PC.**

| Place | Today | New |
|---|---|---|
| Pipeline tab, top | Checkpoint inside Base Generation | Model family and checkpoint first, above packs and stages |
| Pack list | Names | Names in the groups of section 6, with what is left out |
| Stage cards | All shown, unsupported ones disabled | Only the model's stages; "2 stages not used by this model" opens the rest |
| Base Generation | Fixed values shown disabled | Fixed values in one line; editable ones as fields |
| Prompt tab | One editor, "Adapt for Target..." preview | Tabs "Basic wording", then one per section, and "+ Add model" |
| LoRA and Embeddings pages | Always there | Only LoRAs that fit; Embeddings page only if the model takes them |
| Validate | Structure and readiness | The same, for the chosen model and for every section |

The PC screens already get the rules through `src/gui_v2/model_policy_projection.py` and
`src/gui/model_policy_panel_projection.py`. The new screens extend those; they hold no rules of their own.

## 10. Owner decisions

Decided 20 Dec 2026: the owner answered yes to all four questions, as recommended.

1. **One pack with a section per model.** Decided: **yes**. A separate pack per model is not built, because it would
   have to be kept in step by hand.
2. **Packs not written for the chosen model stay visible, marked "Converted", and still run.** Decided: **yes**.
   Otherwise almost every pack would vanish when a model other than SDXL is picked.
3. **The AI helper may draft words for a model; each row is saved only after a yes.** Decided: **yes**. Never
   automatically, never at queue time.
4. **When a pack has no settings for the chosen model, the model's recommended settings are used instead of the pack's
   SDXL ones.** Decided: **yes**, for jobs made on the new screens. Other routes stay as they are.

## 11. Build packages

Each is at most about 800 production lines, useful alone and covered by the normal pull request gate. Names of new files
are proposals.

| # | Package | What the owner gets | Needs | Model / effort |
|---|---|---|---|---|
| PMF-1 | See what applies | Model first on phone and PC pack list; marks; what is left out | Open phone PRs 1047, 1048 merged | Opus 5.5 High |
| PMF-2 | Settings that fit | Only the model's settings and stages; hidden ones kept and counted | PMF-1, question 4 | Opus 5.5 High |
| PMF-3 | Sections in the pack | File format, compiling, backup; a simple PC editor for one section | IMG-LORA-FAMILIES merged, question 1 | Opus 5.5 High |
| PMF-4 | Full editing on PC | Section tabs, "start from basic wording", writing help | PMF-3 | Sonnet 5.5 High |
| PMF-5 | Sections on the phone | Read, use and save a section from the phone | PMF-3 | Opus 5.5 High |
| PMF-6 | Helper drafts | Tags to sentences, side by side, yes per row | PMF-4, PMF-5, question 3 | Opus 5.5 High |

**PMF-1.** New `src/prompting/pack_model_fit.py`: one pure function, pack rows plus `ModelPolicy` in, mark and left-out
list out. It reuses `pack_target_readiness.py` and `prompt_adaptation.py` and adds no rule. Shown by
`site_pack_catalog.py`, the phone's pack list section, `packs.js` and the PC pack list. Tests: every family against a pack
with weights, negative, embeddings, LoRA and pose unit; phone and PC give the same marks; no pack file is written. If it
passes 800 lines, the phone half goes first.

**PMF-2.** `run_pack.py` publishes settings per family, from the policy table; older phone pages keep the old list. PC
stage cards and Base Generation follow. Tests: switching model and back keeps every value; a hidden value is never sent;
each family shows only its own settings; the recommended settings of question 4.

**PMF-3.** `prompt_pack_model.py`, `promptpacks/storage.py`, `prompt_pack_job_builder.py`, `prompt_pack_parser.py`. The row's section
must be set or removed explicitly on save, as pose settings are (`prompt_pack_model.py:370-380`), so that moving or
cloning a row never mixes sections. Tests: the SDXL proof of section 8; fallback per part; Matrix slots in a section;
reorder, clone and save; backup and restore; replay after the pack changed. Packs x Models uses sections from here on.

**PMF-4.** `prompt_tab_frame_v2.py` is already 2,620 lines, so the section editor is a new view file. Tests: unsaved edits
are guarded per section; hidden-content mode hides section words too.

**PMF-5.** A new checked gateway request for saving a section, its page code in the Create feature, and the PC handler.
Because the phone gains a write to pack files, it needs a security review. Tests: stale fingerprint refused, size limits,
PC away, the same result as a PC save.

**PMF-6.** First check which AI helper route fits image prompts; none was confirmed for this design. Tests: lost slot or
trigger word is refused; nothing saved without a yes.

**At the same time:** PMF-4 and PMF-5 touch different files and can run in parallel once PMF-3 is merged. PMF-2 and PMF-3
can run in parallel if PMF-2 leaves `prompt_pack_job_builder.py` to PMF-3 and hands over its settings as run settings.
All others go one after another.

**Good stopping points:** after PMF-2 (clear screens, no format change) and after PMF-5 (the full wish without AI drafts).

## 12. Risks

| Risk | What limits it |
|---|---|
| SDXL jobs change by accident | The proof test of section 8 is required in PMF-2 and PMF-3 |
| A section goes stale when the basic wording changes | Store a fingerprint of the basic wording; show "basic wording changed since" |
| A phone save overwrites a PC edit | Fingerprint check; the save is refused and says why |
| Two LoRA rules appear | PMF-3 waits for IMG-LORA-FAMILIES; no LoRA rule in this work |
| Screens and rules drift apart | Screens read the policy table; a test fails if a family lacks a projection |
| A model without testing looks approved | Marks say "fits the rules", not "gives good pictures"; untested warnings stay |
| More choices make the phone slower to use | Last model remembered; settings folded; one extra tap at most |
| Work stops halfway | Every package is useful alone; no pack is migrated |

**Not in this design:** video models, training, new LoRA rules, changes to saved packs, and merging the older named
presets. Settings per single checkpoint, rather than per family, can be added later if sections prove too coarse.
