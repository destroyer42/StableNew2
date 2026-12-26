Character_Embedding_Workflow_v2.6.md

Status: Active subsystem reference; StableNew cannot train yet
Updated: 2026-12-22

## 0. Status

Asked "Lift the Character Training hold and start the TRAIN-0 assessment?", the owner answered "Yes." (2026-12-11). The
hold is lifted **for assessment only**; TRAIN-0 (this document) is the current step. **StableNew still cannot train
anything.** No trainer, pilot or download is approved and nothing here was measured.
Proposed feature (2026-12-20, not built): [CHAR-TRAIN](../../work_packages/CHAR-TRAIN_character_training_in_the_app.md); its walkthrough and coaching: [CHAR-TRAIN-WALKTHROUGH](../../work_packages/CHAR-TRAIN-WALKTHROUGH_design.md); stills by edit first: [CHAR-STILLS-EDIT-FIRST](../../work_packages/CHAR-STILLS-EDIT-FIRST_design.md).

**The Character Training tab** (since PR 1058) lists the characters, with New character, Edit, Archive, Restore and Show
archived, and shows the open character's six steps: Set up, Reference sheet, Training stills, Training clips, Training,
Test and use. It starts no jobs. Set up is done once the record is complete; each other step with no run says "not
available yet" and why (Training: "it waits for a trainer that has passed a test"). The tab title carries no HOLD label,
and the old trainer form is gone; the queue path in section 1 has no control on this tab.

**LoRA consumption stays supported** and does not depend on training: `LoRAManager`, its manifest and `StyleLoRAManager`.
Historical training records must stay readable.

## 1. What ships today

`TrainingIntent -> compile_training_intent -> training NJR -> JobService -> Queue -> PipelineRunner.run_njr ->
CharacterEmbedder -> LoRAManager manifest`. `train_lora` must be the only enabled stage; `validate_train_lora_execution_config` checks the
payload. `LoRAManager` records weight path, trigger phrase and LoRA name for PromptPack actors. Why it cannot train:

- It passes StableNew-only flags to `trainer_command` or `STABLENEW_TRAIN_LORA_COMMAND`; no known trainer accepts them.
- Cancel reaches only the immediate process, and no progress is parsed.
- `_resolve_weight_path` trusts an unchecked path hint and can fall back to an older weight file.
- The runner does not free ComfyUI's or Forge's VRAM first.
- A weight in `data/embeddings` is not in Forge's LoRA folder, so the `<lora:...>` that actor resolution writes may not load.
- Tests are mock-level.

## 2. Recommendation

1. **Re-anchoring (CONT-4) first; the owner rejected it, see CONT-5.** Today's Continue kept the person in 0 of 8 (CONT-3). Stills identity is mostly met
   untrained (CL-S1 Yes: InstantID 10 of 12, Klein 8). Re-anchoring suits any picture; a LoRA serves one character.
2. **If re-anchoring scores under 6 of 8 "Yes", fund one pilot: Wan2.2 A14B, low-noise expert only.** It acts inside a
   Continue. A stills LoRA only improves the starting picture; SDXL with `sd-scripts` is the second choice.
3. **Trainer: `kohya-ss/musubi-tuner`**: Apache-2.0, native Windows, CLI plus TOML; also does Klein 4B and Z-Image.
4. **Write no contract code unless the pilot passes.**

Fit on 12 GB (user report, RTX 4070, not ours): low-noise I2V, fp8_scaled, swap 35, rank 20, 40 stills, 960 steps: 9-10 GB,
1 h 28 min; resolution not given. Published guidance is 12 GB for images, 24 GB for video, 64 GB RAM (this PC: 48).

Main risks: in that report the 4-step speed LoRA hid the face until removed, and our workflow always uses it. In I2V
training a still is also its own conditioning image, so the LoRA may learn little (inference from the trainer's source).

## 3. Trainer contract (not built)

| Part | Contract |
|---|---|
| Inputs | Character, trigger, dataset folder and hash, family and expert, base file SHA-256, pinned trainer commit, preset, seed |
| Dataset | One folder: pictures plus same-name `.txt` captions; frozen manifest of SHA-256s; refuse missing, empty or changed |
| Config | Adapter writes dataset TOML and arguments to the job folder; runs cache latents, cache text, train; no free command |
| Runtime | Own venv. Through the queue, alone on the GPU; stop managed ComfyUI/Forge first; refuse if an external one is up |
| Progress | Parse `steps: n/total` and `avr_loss`; an unparsed line is only logged; a stall warns, never kills |
| Output | Exactly `<job>/<output_name>.safetensors`: new, readable header, SHA-256. Never "newest file" |
| Cancel | `ManagedProcess` job object ends the whole tree; partial checkpoints are kept but never registered |
| Failures | Preflight refused, cache failed, out of memory, trainer exit, cancelled, output missing or invalid, admission failed |
| Provenance | All inputs, config text, versions, steps, final loss, times, output SHA-256, on the job and in the manifest |
| Use | Wan: operator-local pin (one half, size, SHA-256) beside `WAN_HELPER_LORAS`. Stills: copy to Forge's folder, then manifest |

**Keep** the compiler, NJR kind, queue path, manifest and consumption. **Replace** `CharacterEmbedder`'s `Popen`, flag
builder and `_resolve_weight_path`. **Remove** `trainer_command`, `trainer_args`, the environment variable and path hints
from new jobs; old records stay readable.

## 4. One-character pilot (not approved)

- **Dataset:** 40 owner-approved stills of `dalinar` (generated; best CL-S1 scores), made with Klein 4B from the reference:
  varied angle, distance, light, clothes. Caption the trigger and what varies, not the face. Hold out 10 start pictures.
- **Settings:** the reported ones above; 512 px, batch 1, timesteps 0-900, LR 1e-4. Out of memory: swap 39, then stop.
- **Download:** 40 GB (low-noise I2V fp16 28.6, T5 11.4) plus about 10 GB of trainer packages (estimate).
- **GPU time, app closed (estimates):** dataset 1 h, training 1.5-3 h, clips 2.5-3.5 h: about 5-8 h.
- **Gate:** two held-out pictures, real 4-step workflow, strengths 0.6/0.8/1.0. No likeness: retrain once on the T2V
  low-noise expert (+28.6 GB, +2-4 h). Still none: fail. Otherwise freeze file and strength.
- **Blind test:** the other 8 pictures, two Continues each from the same hand-off frame, same seeds. R = re-anchoring on the
  original picture, L = LoRA. CONT-3 section 5 questions: A / B / Same pairs, then single clips Yes / Partly / No.

**Pass, fixed now; `w` = pairs won. All must hold:** same person `w(L) >= 5` and `w(L) - w(R) >= 4`; `w(R) - w(L)` at most 1
on artifacts and 2 each on anatomy and motion; keep `w(L) >= w(R)`; L has at least 6 of 8 "Yes" and no more "No" than R.
Anything else, or fewer than 7 complete pairs, is **not a pass**: training stops and re-anchoring stays. No reruns.

## 5. Owner decisions

1. Order: re-anchoring first, pilot only if it scores under 6 of 8? **Yes.**
2. Family: Wan low-noise, SDXL stills or both? **Wan low-noise only.**
3. Trainer: **musubi-tuner**, at a pinned commit in its own folder.
4. Character: **generated `dalinar`**; no real person's photos.
5. Downloads: **about 50 GB, up to 79 GB with the retrain**; approve only when the pilot starts.
6. GPU time: **5-8 h with the app closed, at most 12 h with the retrain.**
7. A pilot-only pin so the 4-step workflow accepts the test LoRA (small code change)? **Yes, with the pilot.**
8. Contract code: **only after a pass.**

Trainer comparison, VRAM table and sources: the TRAIN-0 pull request.
