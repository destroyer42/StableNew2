# HELPER-SCREEN: blind comparison of the three Wan2.2 A14B helper LoRAs

Status: open

Status: **run 2026-12-05 (48 of 48 jobs completed); sitting a rated (inconclusive between helpers, every helper beat base); sittings b and c built and not yet rated; sitting d not built** (section "Result (2026-12-05)" at the end). The suite, sources and phone-sitting builder exist outside the repo. Nothing here changes the helper rules, pins or strength limits
(`docs/work_packages/WAN-LORA_helper_slots.md`).

This is a **screen, not a qualification**. One seed per source shows what each helper does on that seed; it cannot say
how often. A result that matters to a default needs more seeds and sources.

## 1. Question and design

Which helper (`general-nsfw-v008a`, `dr34ml4y-i2v-v2`, `k3nk-4llinone-v1`) helps on recent clips, at what strength, and
does a pair beat the best single helper? Three source combos (picture and prompt) times **16 arms** = **48 clips**,
81 frames, each at its own picture's size. Every arm of a combo uses the same seed (paired comparison). Every arm sets
the same strength on both halves (high and low noise).

| Arms | Count | Strengths |
|---|---|---|
| `base`: no helper | 1 | none |
| each helper alone | 9 | 0.4, 0.65, 0.9 (the 0.65 row is the "same strength" comparison) |
| each pair, both orders | 6 | X 0.9 + Y 0.6, and swapped X 0.6 + Y 0.9, for gen+dr, gen+k3nk, dr+k3nk |

**Cap note.** The owner suggested 0.9 with 0.6 or 0.65. Per half the two slots may add to at most 1.5
(`HELPER_COMBINED_MAX`), and 0.9 + 0.65 = 1.55 is refused (tested), so the pairs use **0.9 + 0.6 = 1.5**, the limit
itself. The limit was not touched.

**Seed.** The suite format has one seed per suite, so all three combos use seed `20261205`; each combo's 16 arms share
it, which is what the pairing needs. Seeds differ between combos only if the format gains a per-case seed, which this
screen does not need. All arms run one workflow, `wan22_i2v_a14b_4step_full_picture_v1` 1.1.0 (CK attention, approved,
helper-eligible, the workflow of the owner's recent phone clips), so no arm needs an experimental opt-in. Smoothing
(RIFE) is off in every arm, unlike the sources' original jobs; it is the same for all arms.

## 2. Sources

Chosen from the live job database (opened read-only) as recent completed clips on a helper-eligible workflow, with the
source picture still on disk and the prompt recorded, subjects clearly adult, and no helper used by the original job.
Three that differ in framing, subject and motion:

| Combo | Original job id | Original workflow | Size | Original helpers |
|---|---|---|---|---|
| `combo-a` | `b2ea3489c3bbe0bb6a64fb08f46aa42e` | full picture 1.1.0 | 512x768 | none |
| `combo-b` | `643a7a6374a68d6f020f2286427dd64c` | full picture 1.1.0 | 544x720 | none |
| `combo-c` | `89fda5e8b5c5a3afcc7f402e57295704` | full picture 1.1.0 | 544x720 | none |

The pictures are copies under `C:\Users\rob\qual\helperscreen\sources\` and the job ids, seeds and prompts are in
`sources.json` beside them. Neither pictures nor prompts are in the repo. A picture that is not one of the seven
`WAN_A14B_ASPECT_TARGETS` sizes the physical runs covered gives the N1 `video_size_not_run` warning and still runs;
512x768 and 544x720 are sizes the owner's phone clips already used.

## 3. What the harness already did, and what changed

An eval arm's `form` is merged over the Video Workflow form and goes through the same
`VideoWorkflowNjrBuilder` as a GUI job, so `form.helper_loras` already crosses the same admission and freeze
(`resolve_helper_loras`, the frozen files with size and SHA-256, the per-half strengths). No second runner. A test
(`tests/video/test_helper_screen_eval_arms.py`) proves it end to end: an arm's slots are frozen into the NJR (paired
seed per case), a pair over the cap is refused naming the 1.5 limit, and `PipelineRunner.run_njr` sends a payload
with both helper loaders per half at the arm's strengths (and the unchanged graph for the baseline arm).

The one code change is in the headless runner `tools/acceptance/eval_suite_acceptance.py`: its dry-run plan and
`evidence["plan"]` rows now also record each job's frozen picture size and helper slots (for example
`helpers general-nsfw-v008a 0.6/0.6 + k3nk-4llinone-v1 0.9/0.9`), so the dry run shows the arms did what the suite says.

## 4. GPU plan (not run)

- Suite: `C:\Users\rob\qual\helperscreen\helper_screen.suite.json` (regenerate with `gen_suite.py` beside it).
- Dry run (no GPU): `python -m tools.acceptance.eval_suite_acceptance --suite <suite> --dry-run --reports-dir <dir>`
  validated **48 jobs** with the arms above.
- Estimate: A14B 81 frames at about 480x832 measured **102 to 225 s per job** on this host
  (`docs/work_packages/LIM-VIDEO_gpu_plan.md`), the sizes here have the same pixel count, so **about 82 to 180 minutes**
  (midpoint near 2.2 hours) plus one cold start. All jobs share one workflow, so the runtime stays warm. Cap the run:
  `--max-minutes 240`.
- Run: close the StableNew app and anything serving ComfyUI or Forge (preflight refuses otherwise), then
  `python -m tools.acceptance.eval_suite_acceptance --suite <suite> --reports-dir <dir> --max-minutes 240`. The headless
  runner stops on device loss, two failed jobs in a row or the limits, and builds the report (`metrics.json`) the sitting
  builder reads.
- Before it: the six pinned helper files must be in the ComfyUI `loras` folder (dispatch verifies size and SHA-256 and
  refuses a mismatch; `k3nk-4llinone-v1` had no job in the history this plan looked at, so check its two files first).

## 5. Rating plan: blind phone sittings

`C:\Users\rob\qual\helperscreen\build_sittings.py` (outside the repo) reads the finished run and builds the sittings for
`tools/review_gateway_rating.py`. Clips are copied byte for byte to neutral names with a recorded shuffle of clip
letters and item order. Arm ids live only in each sitting's key file on this PC; the registered rating sets hold clip
files `clips/a01_A.mp4`, a source picture and criteria, never an arm id (checked on a synthetic run). The ranking
sittings are registered **without** a result key, so the phone shows no reveal afterwards (the same 0.65 clips are in
sittings a and b); `unblind` prints results from the answers on the PC.

| Sitting | Kind | Items | What is ranked or compared |
|---|---|---|---|
| a. same strength | `ranking` | 3 (one per combo, 4 clips) | `base` and the three helpers at 0.65 |
| b. strength | `ranking` | 9 (per helper per combo, 3 clips) | 0.4, 0.65 and 0.9 of one helper |
| c. order | `pairs` | 9 (per pair per combo) | X 0.9 + Y 0.6 against X 0.6 + Y 0.9 |
| d. pair vs single | `pairs` | 3 (one per combo, built afterwards) | the best pair against the best single helper |

Ranking asks: best overall (required), best on the requested action, closest to the picture. Pairs ask: better overall
and better motion (A, B or tie). `python build_sittings.py build --run-dir <run>` writes a, b and c and prints the
register commands (`register` for a and b, `pairs` for c). Rating a before b is not required.

**d, from the owner's answers, no new clips.** `python build_sittings.py final --run-dir <run>` picks per combo: the
best single is the helper whose 0.65 clip placed best in a, at the strength that placed best in b; the best pair is the
two helpers that placed best in a, in the order that won "overall" in c. A tie stops it and names the override
(`--single combo-a=dr-90`, `--pair combo-a=gen90-dr60`); it never guesses. It writes the A/B sitting and the choices
to `d_selection.json` outside the blind folder. `python build_sittings.py unblind` prints every table.

## 6. Reading the result

With three combos and one seed, a helper that places first on all three in a and b is a signal; a split is
inconclusive. The outcome is a recommendation for the owner's helper defaults or a reason to run more seeds, never a
qualification and never a change to the pins or limits.

## Result (2026-12-05)

**Run:** 48 of 48 jobs completed, 84.0 minutes of job time, 100.4 to 128.8 s per job, peak VRAM 11,258 MiB, lowest free RAM 12.9 GB, peak temperature 86.4 C, PCIe x16 throughout. Evidence: `C:\Users\rob\qual\helperscreen\run` (eval folder `workspace\output\video_eval\20261205_154009_helper-screen_f8f31806`).

**Sittings built:** `helperscreen-a-same-strength` (ranking, 3 items), `helperscreen-b-strength` (ranking, 9), `helperscreen-c-order` (pairs, 9). Sitting d is not built: `build_sittings.py final` needs b and c rated first, and it stops on ties.

**Sitting a, rated** (overall only, the action question was left blank, identity answered once as all tie on combo-a). Place on "overall", 1 is best:

| Combo | 1st | 2nd | 3rd | 4th |
|---|---|---|---|---|
| combo-a | k3nk-65 | dr-65 | gen-65 | base |
| combo-b | dr-65 | gen-65 | k3nk-65 | base |
| combo-c | k3nk-65 | dr-65 | gen-65 | base |

Mean place: k3nk 1.67, dr 1.67, gen 2.67, base 4.00. **Reading against section 6: inconclusive between helpers.** k3nk is first on two combos and third on one, dr is first on one and second on two, gen is never first. The one consistent result is that every helper beat base on every combo (9 of 9). One seed and three combos, so this is a screen only.

**Still open:** rate sittings b (strength) and c (order), then build and rate d. Tooling note: `build_sittings.py unblind` crashes with `KeyError: 'TIE'` on the identity criterion because of the all-tie answer (`ranking_places` upper-cases the order before `_places` checks for "tie"); the tables above were computed separately and the overall table matches the tool's printout before it crashed. No helper default, pin or limit changes.
