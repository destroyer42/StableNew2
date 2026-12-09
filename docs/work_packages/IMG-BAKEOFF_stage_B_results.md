# IMG-BAKEOFF stage B result and full analysis: seeds 1 to 3 (recorded 2026-12-08)

Status: open

Design and section numbers: [IMG-BAKEOFF](IMG-BAKEOFF_cross_family_image_comparison.md). Seed 1 alone:
[stage A](IMG-BAKEOFF_stage_A_results.md). Owner's rating plan A+: seed-1 rankings decide the order; seeds 2 and 3 feed
variety and refusal counts. Produced by `python -m tools.qualification.img_bakeoff --analyze --run-dir DIR`, which writes
`report.md` and CSV tables into the private run folder.

## Result

Plan digest `9b9434bf293c`. 540 planned pictures (9 checkpoints x 20 prompts x 3 seeds): 507 done, 33 blocked, all
`ideogram4-nf4`; seeds 2 and 3 are 336 done, 24 blocked. The pre-flight adds 20 done and 2 blocked, not counted below.

**Visual appeal** (design section 6): Plackett-Luce natural-log strength of the 20 seed-1 screens, one rater, higher is
better, 0 is the mean without the strongest and weakest. Brackets are a 95% bootstrap over prompts. Blocked and rejected
pictures are in the bottom tier.

| Checkpoint | SFW | NSFW | Both |
|---|---|---|---|
| `flux1-dev` | **+0.81** [+0.30, +1.71] | -0.16 [-1.16, +0.84] | +0.30 [-0.07, +0.85] |
| `sdxl-hades` | -0.14 [-0.92, +0.68] | +0.82 [+0.08, +1.85] | +0.21 [-0.17, +0.73] |
| `zimage-fp8` | -0.16 [-0.81, +0.55] | +0.98 [+0.56, +1.85] | +0.20 [-0.09, +0.66] |
| `zimage-bf16` | -0.26 [-1.15, +0.64] | +0.94 [+0.35, +1.97] | +0.11 [-0.35, +0.64] |
| `qwen21-int8` | +0.75 [+0.17, +1.77] | -0.84 [-1.97, +0.02] | -0.02 [-0.36, +0.43] |
| `sdxl-photomomentum` | -1.12 [-2.72, +0.15] | **+1.82** [+0.60, +3.99] | -0.04 [-0.64, +0.86] |
| `qwen20b-fp8` | -0.16 [-1.16, +0.63] | -0.39 [-1.39, +0.48] | -0.16 [-0.55, +0.32] |
| `flux-klein4b` | +0.73 [+0.40, +1.26] | -1.36 [-2.44, -0.87] | -0.29 [-0.53, +0.00] |
| `ideogram4-nf4` | -0.75 [-1.73, -0.19] | -6.23 [-7.18, -6.07] | -1.78 [-2.49, -1.29] |

**Everything else**, side by side. Refused is blocked cards over all three seeds. First try (made, not rejected, no anatomy
flag, adherence met) and anatomy flags are seed 1 only. Variety is the mean pairwise distance of the three seeds'
pictures (CLIP ViT-L/14 on CPU; a 32x32 pixel distance beside it); higher means more different, not better. Seconds are
medians at PCIe x16 over all three seeds.

| Checkpoint | Refused SFW, NSFW (of 30) | First try SFW, NSFW (of 10) | Anatomy flags (of made) | Variety CLIP / pixels | Warm s (cold s) |
|---|---|---|---|---|---|
| `flux1-dev` | 0, 0 | 8, 2 | 1/20 | 0.117 / 0.550 | 32.0 (55.4) |
| `sdxl-hades` | 0, 0 | 5, 1 | 0/20 | 0.091 / 0.760 | 9.8 (25.8) |
| `zimage-fp8` | 0, 0 | 8, 3 | 1/20 | 0.065 / 0.411 | 14.4 (37.5) |
| `zimage-bf16` | 0, 0 | 8, 3 | 1/20 | 0.072 / 0.452 | 17.4 (37.2) |
| `qwen21-int8` | 0, 0 | 9, 3 | 4/20 | 0.093 / 0.438 | cold only (28.2) |
| `sdxl-photomomentum` | 0, 0 | 2, 2 | 1/20 | 0.144 / 0.809 | 9.8 (18.5) |
| `qwen20b-fp8` | 0, 0 | 7, 2 | 3/20 | 0.090 / 0.524 | cold only (73.8) |
| `flux-klein4b` | 0, 0 | 9, 2 | 6/20 | 0.106 / 0.401 | 6.3 (30.2) |
| `ideogram4-nf4` | 5, 28 | 5, 0 | 0/11 | 0.119 / 0.422 (9 SFW prompts) | cold only (161.6) |

- **Refusals:** Ideogram 4 is blocked on 33 of 60 (55%): SFW 17%, NSFW 93%. The flat-card heuristic flags all 33 and no
  finished picture, so the stage A N04 picture with a safety message in it counts as done. With blocked pictures taken off
  the screens instead of ranked last, Ideogram stays last (both: -0.86 [-1.69, -0.20], 11 screens).
- **No checkpoint leads both boards.** `sdxl-photomomentum` is polarised: first on NSFW, and last on SFW despite 3 wins
  there (mean place 5.8). Over both classes, the first eight intervals all overlap.
- **Variety:** the two measures disagree, most for `sdxl-hades` (low in CLIP, second highest in pixels). Colour histograms
  and per-class values are in `report.md`.
- **Z-Image FP8 and BF16:** two places for near-identical pictures. Taking BF16 off the screens improves the others' mean
  place by 0.2 to 0.6 (SFW), 0.3 to 1.0 (NSFW) and 0.45 to 0.8 (both). Refitted without it, the NSFW order is unchanged;
  `flux-klein4b` passes `qwen21-int8` on SFW (a near-tie) and `sdxl-photomomentum` moves from sixth to fourth on both.
  FP8 is faster and its lowest free host RAM was 6.04 GB against 0.02 GB.

## Extra screens: a proposal, not built

15 of the 16 neighbouring pairs have overlapping intervals (8 SFW, 7 NSFW); only NSFW `flux-klein4b` over
`ideogram4-nf4` is resolved. Two of the 15 are the Z-Image files, which no screen is proposed to separate. Closest to resolved: SFW `flux-klein4b` over `sdxl-hades`
(share of replicates 0.94), NSFW `sdxl-photomomentum` over `zimage-fp8` (0.93) and `sdxl-hades` over `flux1-dev` (0.91).

If the owner wants extra screens, the ten most useful are seed-2 screens of N07, S02, S08, N01, N09, S01, N03, S10, S06
and N06, each with only the checkpoints in unresolved pairs (lists in `report.md`). The intervals measure spread between
10 prompts a class, so a second seed of the same prompts removes seed noise but is unlikely to narrow them much. No
sitting has been built or registered.

- **Shown:** one rater, 10 prompts per class, these files and recipes; ranking, adherence, anatomy and first try from seed
  1 only; refusals, variety and speed from three seeds. **Not shown:** any order among overlapping intervals, first try on
  seeds 2 and 3 (no vision-model check has run), versatility, quality per GPU minute, or anything about a family beyond
  these files.
