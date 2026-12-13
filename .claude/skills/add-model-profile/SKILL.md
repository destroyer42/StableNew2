---
name: add-model-profile
description: Add an exact image model profile or a new version of one (new envelope, LoRA slot, mode or family) in StableNew.
---
Follow `AGENTS.md`.

## When to use

A new exact profile for a model family, or a changed envelope for one that has a
profile. An ordinary checkpoint of an already supported family needs neither
(end of IMAGE_PIPELINE section 12).

## Open, in order

1. New envelope: `docs/Subsystems/Image/MODEL_PROFILES.md` section 15.
2. New family or profile: `docs/Subsystems/Image/IMAGE_PIPELINE.md` section 12,
   then the last paragraph of MODEL_PROFILES section 15.
3. MODEL_PROFILES section 13 (tests and fakes).
4. A worked example. Run `git show --stat <sha>`, then open only the files that
   teach the pattern:
   - `ad33b127` (Z9): a version bump. `forge_zimage_profile.py`,
     `model_policy.py`, `limit_records.json`,
     `docs/work_packages/Z9_bf16_lora_slot.md`.
   - `d73d7ad8` (PR-IMG-FLUX-130): a new family. `forge_flux1_profile.py`,
     `exact_model_profile.py`, `model_policy.py`.

## Steps

- [ ] Decide version or new profile. A published version is never edited.
- [ ] Add the version and register it; check which version fresh work freezes.
- [ ] Find every reader of each changed field (validation, policy, finalize,
      provenance, backend checks) and teach it.
- [ ] Walk the file list of the checklist you opened; note each entry that does
      not apply and why.
- [ ] Set `qualification_status` to what has really been run, and check the
      policy text that reads it.
- [ ] Limit records in `src/image_backends/limit_records.json` (section 15).
- [ ] Docs: the subsystem section, `docs/CODE_MAP.md` by its generator
      (`python tools/generate_code_map.py`), and STATUS only for supported capabilities.
- [ ] GPU qualification: a harness or numbered steps for the owner.

## Tests

- The MODEL_PROFILES section 13 rows for the areas you touched.
- Old-version tests pass unchanged; add a version-pair test.
- `tests/tools/test_limit_records_lim_proc.py`.
- Then `python tools/ci/run_pr_gate.py`.

## Usual mistakes

- Matching a status or name exactly where a new value extends it (Z9 had to
  change an equality check to a prefix check).
- Updating the profile but not the tests that pin the latest version number in
  other packages' harnesses and plans.
- Copying bounds by hand instead of deriving them from the version that owns
  them with `replace(...)`.
- A wire-format hook that is not a no-op for other models.
- Loading a real model or starting Forge or ComfyUI in a test.
