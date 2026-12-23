# Model tests on hard cases

A test of identity, face or motion that runs only on easy cases cannot show a gain. These must take their start pictures
from the hard-case set: `WAN-LORA-HARD-CASES`, `CHAR-VIEWS-RETEST`, `FACEPASS-HARD-CASES`, and any later test that would
close or adopt something for identity, face or motion. A test that leaves a case out says which and why.

The set is private and outside the repository (pictures and `manifest.json`). `tools/qualification/hard_case_set.py`
loads and checks it: `check FOLDER` verifies every file's SHA-256, `sitting FOLDER` writes the To Rate folder in which the
owner picks start pictures (it registers nothing) and `picks FOLDER` records the answers. A test reads
`load_hard_case_set(FOLDER).picked(case_id)`, which refuses a case that is not picked yet. Cases: `from-behind`,
`profile-turn`, `face-hidden`, `small-face`, `leave-and-return`, `two-people`, `long-clip` (161 frames) and
`deleted-face-eye`. Only generated, non-explicit pictures go in; no picture, private path or prompt goes into Git.

Before closing a test, apply [the closing rule](EXPERIMENT_CLOSE_RULE.md).
