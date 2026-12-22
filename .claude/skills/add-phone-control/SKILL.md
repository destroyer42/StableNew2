---
name: add-phone-control
description: Add or move a control on StableNew's phone page, from the declared contract through gateway, PC handler, screen, labels and tests.
---
Follow `AGENTS.md`.

## When to use

A new or moved button, field, picker, request or catalog section on the phone.
A wording change needs only the labels file of its area.

## Open, in order

In the paths below `GW` is `services/review_gateway/review_gateway`.

1. The docstring of `tools/phone_contract.py`. The contract's one source is
   `docs/schemas/phone_contract/` (`base.json`, `features/*.json`;
   `pose_set.json` is a small example).
2. `GW/static/features/<name>/feature.js` of the nearest feature.
3. A worked example: `git show --stat 0779b3cb4` (a picker on the video form),
   then open only the files that teach the pattern:
   `features/clips.json`, `GW/static/features/clips/ltx_lora.js`, `form.js`,
   `sheets.js`, `src/app/phone_control/clips.py`, `sections_engines.py`,
   `tests/app/test_phone_ltx_lora.py`.

## Layers

Walk each one and note the ones that do not apply.
- [ ] Contract: declare it in the source, run `python tools/phone_contract.py`,
      commit the source with the generated files. Never edit a generated file
      (`OUTPUTS` in the tool), and never add to `base.json`'s `order`.
- [ ] PC handler: `src/app/phone_control/`; a new control or extended action is
      named in `registry.py`. Catalog values come from `sections*.py`.
- [ ] Gateway and sync: only where the data travels a new way (`GW/sync_app.py`,
      `GW/store.py`, `src/app/review_gateway_sync.py`). The gateway never
      imports `src/`.
- [ ] Phone screen: `GW/static/features/<name>/`; shared parts in `static/core/`.
- [ ] Labels: `GW/static/core/labels/<area>.js`, read with `t()` from
      `core/labels.js`. Edit only your area's file and keep it strict JSON.
- [ ] Test hooks: give each element a `"data-hook": "feature.thing"` (or `hook`
      in `core/dom.js`).
- [ ] The PC side, when the same control exists in the desktop app.

## Loading on demand (`core/loader.js`)

A feature's code is imported on the first use of a route or slot it names, read
from its own files by `describe_features` in `GW/static_files.py`. So:
- [ ] `feature.js` has `id` equal to its folder, a unique `order`, and its
      `routes` and slot contributions written there.
- [ ] A feature that must hear something before its screen is opened listens to
      one of `EAGER_TOPICS`; an action it must be woken by is in `WAKING`.
- [ ] Do not add another dynamic `import()`.

## Page build rules (`tests/review_gateway_service/test_static_rules.py`)

- No markup sinks or `eval`; no inline handler or style in HTML.
- Static `import` lines only, to page modules and names they export; no
  `export let` or `export var`.
- Core imports no feature; a feature imports only itself and core.
- Bus topics are listed in `core/bus.js`, slot names in `core/slots.js`.
- Line caps: see `CAPS` (core 300, features 400).

## Tests

- `tests/review_gateway_service/test_phone_contract_source.py`: generated files
  current, a handler per control, only declared actions offered.
- `tests/review_gateway_service/test_static_rules.py`
- `tests/review_gateway_service/test_sync_api.py` (pins the gateway flags)
- A new `tests/app/test_phone_<name>.py` for the PC handler.
- A page test in `tests/phone_e2e/`: find elements with `hook()` (`harness.py`)
  and wording with `label()` (`tests/review_gateway_service/labels_file.py`).
  Skipped unless `STABLENEW_PHONE_E2E=1`; a skip is not a pass.

Then `python tools/ci/run_pr_gate.py`.

## Usual mistakes

- Writing a name or schema into a generated file or a second list.
- Wording or a CSS-class lookup in a test instead of `label()` and `hook()`.
- A listener that is lost because its feature was not loaded yet.
- A change an old phone or PC cannot read without a new `schema_version`.
