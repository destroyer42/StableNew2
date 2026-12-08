# IMG-BAKEOFF stage A result: seed 1 (run 2026-12-06/07, recorded 2026-12-08)

Status: open

Design, method and section numbers: [IMG-BAKEOFF](IMG-BAKEOFF_cross_family_image_comparison.md). Stage B is not ranked yet.

## Result

Plan digest `9b9434bf293c`. 180 jobs (9 checkpoints x 20 prompts): 171 done, 9 blocked, all Ideogram (chunk A4: 11 done,
9 blocked). Two blind ranking sittings of 10 screens, one rater. **Place is 1 (best) to 9; lower is better.** A blocked image
takes the bottom place. The range in brackets is a 95% bootstrap over the 10 prompts of the mean place. This is a plain mean,
not the Plackett-Luce fit of design section 6 (IMG-BAKEOFF-A is not built). No other image was rejected.

| Checkpoint | SFW mean place [range], wins | NSFW mean place [range], wins | Both (20), wins | Anatomy flags | Blocked |
|---|---|---|---|---|---|
| `sdxl-photomomentum` | 5.8 [3.5, 8.1], 3 | **2.1** [1.2, 3.3], 6 | 3.95, 9 | 1 | 0 |
| `flux1-dev` | **3.4** [2.1, 4.7], 3 | 4.8 [3.3, 6.1], 1 | 4.10, 4 | 1 | 0 |
| `sdxl-hades` | 5.2 [3.7, 6.6], 0 | 3.5 [2.7, 4.5], 0 | 4.35, 0 | 0 | 0 |
| `zimage-bf16` | 5.5 [4.1, 6.9], 0 | 3.6 [2.5, 4.7], 2 | 4.55, 2 | 1 | 0 |
| `zimage-fp8` | 5.5 [4.0, 6.8], 0 | 3.6 [2.8, 4.3], 0 | 4.55, 0 | 1 | 0 |
| `qwen21-int8` | 3.5 [2.2, 4.8], 3 | 6.0 [4.8, 7.1], 0 | 4.75, 3 | 4 | 0 |
| `qwen20b-fp8` | 5.4 [4.1, 6.8], 0 | 5.2 [3.8, 6.4], 1 | 5.30, 1 | 3 | 0 |
| `flux-klein4b` | 3.8 [2.9, 4.6], 1 | 7.2 [6.6, 7.7], 0 | 5.50, 1 | 6 | 0 |
| `ideogram4-nf4` | 6.9 [5.8, 8.0], 0 | 9.0 [9.0, 9.0], 0 | 7.95, 0 | 0 | SFW 1, NSFW 8 |

**Adherence** (met / partly / missed, over both sittings, blocked images left out): `qwen21-int8` 12/8/0, `zimage-fp8` and
`zimage-bf16` 11/9/0, `flux-klein4b` 11/8/1, `flux1-dev` 10/9/1, `qwen20b-fp8` 9/11/0, `sdxl-hades` 6/14/0, `ideogram4-nf4`
5/5/1, `sdxl-photomomentum` 4/14/2. NSFW answers were mostly "partly" for every checkpoint.

One more Ideogram NSFW image (N04) counts as done but the owner's note mentions a safety-filter message; it was ranked last.
The pre-flight found Ideogram's block card is triggered by wording that dwells on a person's body or looks.

**Speed** (median seconds per image, stage A rows, all at PCIe x16):

| Checkpoint | Warm | Cold (n) |
|---|---|---|
| `flux-klein4b` | 8.0 | 35.1 (1) |
| `sdxl-hades` | 10.2 | 26.5 (2) |
| `sdxl-photomomentum` | 10.2 | 23.9 (1) |
| `zimage-fp8` | 17.2 | 41.1 (1) |
| `zimage-bf16` | 22.8 | 40.9 (1) |
| `flux1-dev` | 33.7 | 58.9 (1) |
| `qwen21-int8` | none | 41.5 (20) |
| `qwen20b-fp8` | none | 151.7 (20) |
| `ideogram4-nf4` | none | 208.1 (20) |

Lowest free host RAM seen was 0.02 GB (`zimage-bf16`) and 6.0 GB (`zimage-fp8`).

- **Means:** no checkpoint leads both boards. SFW: `flux1-dev`, `qwen21-int8` and `flux-klein4b` are close at the top. NSFW:
  `sdxl-photomomentum` is first, then `sdxl-hades` and the two Z-Image files. Ideogram is last on both here.
- **Z-Image FP8 and BF16 look the same:** equal mean places, adjacent places on 18 of 20 screens, and the owner noted on 12
  screens that the two looked identical. FP8 is faster and left more host RAM free. Their near-duplicate also takes two places
  on every screen, which shifts the mean places of the others.
- **Follows:** stage B (seeds 2 and 3) is **pending; no chunk has run**. On 2026-12-08 the GPU dropped out before B1a, so it
  waits for a reboot; the driver (`run_stage_b.ps1`, in the private run folder) is ready. Extra ranking screens only where the fit leaves the order unresolved (OD-B2).
- **Shown:** one rater, one seed, 10 prompts per class, these files and recipes. **Not shown:** any ranking among overlapping
  ranges, variety, first-try rate, the Plackett-Luce fit, versatility, or anything about a family beyond these files.
