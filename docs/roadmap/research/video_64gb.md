# StableNew video upgrades for the 64 GB desktop (12 Dec 2026)

Plan of 12 December 2026, with the re-baseline results of 13 December at the end; some passages are shortened. A dated record: [ROADMAP.md](../ROADMAP.md) has the current state.

**Correction:** CONT-4 was rejected and CONT-6 ran 57 jobs with no method passing ([section 10](../../work_packages/CONT-4_continue_returns_to_original_picture.md)), so the "check passed" remark below is wrong.

Research and planning only. Nothing was built, run or downloaded. Based on StableNew2 `main` at e16baa5 (12 Dec 2026) and web sources read on 12 Dec 2026, listed at the end.

## Where things stand

- **Hardware in the repo:** RTX 4070 Ti, 12,282 MiB of VRAM. `config/declared_host.json` still says 47.8 GiB of host RAM (class `ram_48gb`). DIAG-GPU-160 closed the device-loss crash on 22 Nov by forcing PCIe Gen4. Nothing in the repo mentions the Hyte riser.
- **Default engine:** Wan2.2 I2V-A14B with the lightx2v 4-step LoRA (`_1022`), full picture, Comfy Kitchen (CK) attention.
  - Speed: about 85 to 104 s for a warm 81-frame 480p clip, and 126 to 183 s cold.
  - CK attention gave about 27% over standard attention. The 120 s keep-warm cut failures from 17 of 40 jobs to 0 of 94.
- **RAM is the limit the repo names most** (roadmap decision D5: "the binding constraint for every 14B-class model on this card").
  - The two A14B experts load about 36 GB of weights.
  - At 121 frames, free host RAM fell to 3.8 GiB.
  - Animate-2 at 121 frames left 4.9 GB free.
  - `--disable-pinned-memory` is mandatory. With pinning on, the 32 GB host reached 98% commit and lost the GPU (PR-VID-184R).
- **Built but never run:** the speed arms (VID-A14B-SPEED-374: merged experts, text encoder on the GPU) and the LIMITS item-5 RAM re-baseline harness.
- **Designed and waiting on you:**
  - CONT-4 ("Finish on the original picture").
  - The character-training pilot. Your 11 Dec decision is to run it only if CONT-4 scores under 6 of 8.
- **Market check:**
  - Wan 2.6, 2.7, 3.0 and HappyWan are API-only.
  - MiniMax H3's licence excludes the US.
  - LTX-2.5's licence limits content, which StableNew already warns about.
  - So Wan 2.2 (Apache 2.0) stays the general engine.

## Ranked plan

Ordered by gain for effort on this PC. Gain and effort are my estimates unless a measurement is cited.

### 1. Re-baseline at 64 GB (do this first)
- **Gain:** It lets every later item rest on measured numbers instead of the 32/48 GB advisories. It may also bring back pinned memory, which speeds weight transfers when the model spills out of VRAM.
- **Effort:** Small. The harness exists (`python -m tools.qualification.limits_item5`). About one GPU session.
- **Fit:** No product code. Edit `config/declared_host.json` to `ram_64gb` in the same PR and re-confirm the host-dependent limit records (LIMITS-AUDIT §7).
- **First step:**
  1. After the riser swap, check the card is still at PCIe Gen4 x16.
  2. Run one A14B canary clip.
  3. Run the item-5 dry run, then the full run with pinned memory both off and on.

### 2. Keep the A14B weights loaded across workflows, and longer keep-warm
- **Gain:** It removes the 45 to 90 s cold reload when switching between the default, start-and-end (FLF) and SVI. These use the same two A14B expert files, but the warm hold is keyed on workflow id and version. This matters most for CONT-4 and Storyboards, which alternate engines ("costs a reload each way", CONT-4 §1). TI2V-5B has no keep-warm at all (LIMITS V35).
- **Effort:** Medium. Change the runtime policy to key on the weight set. Then measure RAM with two graphs warm.
- **Fit:** It stays inside `runtime_warm_hold.py` and the spec `runtime_policy`. Graphs are unchanged, but new spec versions are needed because digests are pinned.
- **First step:** Add a "switch FLF↔default" pair to the item-5 run and record the reload time and RAM low.

### 3. Run the CONT-4 check (identity across a movie)
- **Gain:** It is the highest-value identity fix for multi-clip movies. Today, a Continue lost the person in 8 of 8 (CONT-3).
- **Effort:** Small check (about 1.5 h of GPU time and 80 phone answers), then a medium build.
- **Fit:** Already designed against the sequence plan and the Storyboard take.
- **First step:** Your go on CONT-4's section 7 check.

### 4. Character LoRA pilot (musubi-tuner, A14B low-noise expert)
- **Gain:** It makes one character hold across every clip, prompt and scene, not just the first frame. The 64 GB upgrade now meets the trainer's published RAM guidance (TRAIN-0 noted "64 GB RAM (this PC: 48)"). Block swap pushes the weights into system RAM, which is where the extra 16 GB pays off.
- **Effort:** Medium. About 50 GB of downloads and 5 to 8 h of GPU time for the pilot (TRAIN-0 estimate). The trainer contract is specified but not built.
- **Risk already noted:** In one report, the 4-step speed LoRA hid the trained face until it was removed.
- **Fit:** The output pins beside `WAN_HELPER_LORAS` as an operator-local pin.
- **First step:** Follows item 3 under your gate. If you'd rather not wait, only you can change the gate.

### 5. Open the helper slots to your own LoRAs (better LoRA support)
- **Gain:** Large for variety. Today only three pinned helpers are accepted. Any other LoRA needs a code change to the pin list.
- **What I propose:** An operator-local LoRA library. Import a `.safetensors`, and StableNew records its size and SHA-256, checks for `dora_scale`, and tags it high, low or both experts. It then appears in the two slots. That is the same pin rule, done at import instead of in code. Item 4's trained LoRA would land here too.
- **Effort:** Medium. The `wan_helper_lora_pins.py` table becomes a data file plus an import screen.
- **Content rule to keep:** Adult content only. No LoRA trained on a real person's likeness unless that person consented. Nothing involving minors.
- **First step:** Rate HELPER-SCREEN sittings b and c (already built) so the slot defaults rest on your ratings.

### 6. Animate-2 pose cache on by default
- **Gain:** 17% faster driven clips with identical output: 462 s against 559 s warm (ANIM-LONG §8). It needs about 18 to 19 GB more RAM (38.7 to 41.2 GB used), which 64 GB covers.
- **Effort:** Small. Change the default and run one check at 121 frames.
- **First step:** Include one cached 121-frame Animate-2 job in the item-1 run.

### 7. Sharper 720p with lightx2v's new 720p 4-step experts
- **Gain:** Detail and texture. lightx2v released `..._lightx2v_4step_720p_260412` on 12 Apr 2026. These are high- and low-noise experts trained on a 720p set. StableNew still uses the older `_1022` LoRA and the 480p-era merged files. A 720x1280 A14B clip already finished in 398 s (GPU-BATCH-1208), and the extra RAM makes 720p safe.
- **Effort:** Small to medium. A new catalog version, about 30 GB of downloads, and a blind eval against the default.
- **Fit:** The same stock nodes. It is the SPEED-374 merged-experts arm with newer files.
- **First step:** Run the never-run SPEED-374 suite with a fourth arm for the 720p experts.

### 8. Longer single clips and better motion
- **Longer clips:** A14B already accepts up to 241 frames, with a warning above 121. 64 GB makes 161 to 201 frames safe to try. The repo's own warning still applies: past about 81 frames, motion drifts or loops back, which is a model limit. For movies, sequences plus CONT-4 remain the better route.
- **Motion:** The 4-step distill tends toward slow, small motion. LIMITS V14 (5 to 6 steps) and V15 (a non-distilled A14B) are pending GPU tests. They cost about 1.5 to 5 times the time but are the cleanest motion test.
- **Effort:** Small (runs and new versions).
- **First step:** Add V14 at 6 steps and one 161-frame A14B clip to a single eval sitting.

### 9. Speed tweaks beyond CK attention (low priority)
- **SageAttention 2.2:** Possibly a few percent to about 20% over CK. Not measured on this card. On Windows with Ada (RTX 40) cards it needs triton-windows and a fork whose source build skipped the sm89 kernel as of April 2026. It is also a runtime-constraints change.
- **MagCache, EasyCache, TeaCache:** Little gain at 4 steps, and they risk temporal instability.
- **torch.compile:** Unproven here.
- **Verdict:** Only worth an A/B against CK after items 1 to 7.

### 10. New engines and custom nodes: watch, don't adopt yet
- **SkyReels-V3 R2V (14B, 720p, 5 s):** Takes 1 to 4 reference pictures, so it targets identity directly. The V2V model extends a clip by 5 to 30 s. Open weights under a Skywork licence. Not in ComfyUI, so it would need its own runner, as SVD has.
- **Other open-weight models:** Wan-Dancer-14B (Apache 2.0, Jul 2026) for dance motion. Kandinsky 5.0 (MIT).
- **Phantom, MAGREF, Lynx, Stand-In:** These need Kijai's WanVideoWrapper custom node. Your `custom_nodes: none` policy blocks it. In one report (issue #1017), WanVideoWrapper used over 100 GB of RAM on a 64 GB machine.
- **What would change my view:** If CONT-4 and the LoRA pilot both fail, a narrow identity screen of Lynx or Stand-In is the case for admitting one pinned node pack. A StableNew-owned custom node is possible under the same pinning rules, but nothing needs one today.

## Sources

- https://insiderllm.com/guides/local-ai-video-generation/ (9 Dec 2026)
- https://fuser.studio/articles/best-open-source-video-models (23 Oct 2026)
- https://loomance.app/blog/animate-image-locally-wan-2-2-12gb-gpu (Dec 2026)
- https://docs.comfy.org/changelog.md (to v0.48.2, 10 Dec 2026)
- https://huggingface.co/lightx2v/Wan2.2-Distill-Models
- https://huggingface.co/Wan-AI/Wan2.2-I2V-A14B
- https://huggingface.co/Skywork/SkyReels-V3-V2V-14B
- https://github.com/kohya-ss/musubi-tuner/discussions/455
- https://wan27.org/blog/wan-2-2-lora-training-guide
- https://wanx-troopers.github.io/versions.html
- https://aiidelist.com/blog/how-to-make-wan-2-2-video-generation-faster
- Repo: `docs/Subsystems/Video/VIDEO_PIPELINE.md`, `docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md`, `docs/work_packages/CONT-4_continue_returns_to_original_picture.md`, `docs/Subsystems/Training/Character_Embedding_Workflow_v2.6.md`, `docs/work_packages/ANIM-LONG_follow_whole_driver.md`, `docs/work_packages/LIM-VIDEO_gpu_plan.md`, `docs/work_packages/WAN-LORA_helper_slots.md`

## StableNew: 64 GB re-baseline results and next steps (13 Dec 2026)

From the "StableNew 64 GB re-baseline" session on Desktop-Rob (12 Dec 7 PM to 13 Dec 5:58 AM ET), read on 13 Dec. Pull request 847 holds the host record and these figures; it was not in `main` when checked at 6:35 AM ET.

### What the run showed

The PC is healthy: Gen 4 x16 under load, 63.8 GiB RAM, no driver errors since the 12 Dec restart, and 125 overnight clips all finished.

| Run | 48 GB (11 Dec) | 64 GB (13 Dec) |
|---|---|---|
| A14B cold, 81 frames | 133 s | 129 s |
| A14B warm (hand-timed, new seed) | 85 to 104 s before | **77 s** |
| TI2V-5B cold | 124 s | 94 s |
| TI2V-5B second run | 101 s | 90 s |

- Peak RAM in use was about 36 to 37 GB, so about 27 GB stays free even at the peak.
- The batch's own A14B warm run (8.9 s) is a cached result, not a real time. The 77 s figure is the real one.
- Idle baseline used for the report: 576 MiB VRAM, 20,149 MiB RAM.

### Limit changes

| Limit | Report verdict | Suggestion |
|---|---|---|
| V34 free-RAM warning for A14B (16 GiB) | holds; proposes 19 GiB | **Raise to 20 GiB.** The warm clip needed about 16.5 GiB, which is already over 16. It only warns, it never blocks a job. |
| V34 LTX (24 GiB) | no data | Keep until the LTX trial runs. |
| V35 keep-warm, V35 pinned memory | no data | Keep. Both need the direct runner. |
| I8 / Q8 image limits | no data | Keep. They need Custom image recipes bound. |

Nothing else should change on these figures alone.

### Next steps, in order

1. **Merge pull request 847.** The re-baseline session is waiting for any message from you to check GitHub and merge. After the merge, the uncommitted RAM edit in the live StableNew-main folder has to be dropped before that folder updates.
2. **Decide the warning level** (16 or 20 GiB). This is a one-line change in a later pull request.
3. **Turn on the Animate-2 pose cache.** It needs about 18 to 19 GB more RAM, and the batch left about 29 GB free at its lowest. That is a 17% speed-up with identical output.
4. **Wire the direct runner, and give the A14B warm run its own seed.** This is code work for a coding session. It unlocks the three trials most likely to gain from 64 GB: pinned memory, TI2V keep-warm and LTX.
5. **Bind Custom image recipes** so the I8 and Q8 image limits get figures in the next batch.
6. **Then the rest of the plan:** keep A14B warm across Make Video, start-and-end and SVI; the 720p lightx2v experts; longer clips; and the character LoRA pilot. The CONT-6 session reports that the CONT-4 check passed on 57 jobs; I haven't checked that. If it holds, it changes whether the LoRA pilot runs, since you said to run it only if CONT-4 scored under 6 of 8.

Full plan: `video_64gb_plan.md` in the same folder.
