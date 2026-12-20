# Phone contract source

The one place where a phone feature is declared. `python tools/phone_contract.py` writes from it, and these are never
edited by hand:

- `docs/schemas/stablenew.review-gateway-sync.v1.json` (both ends check every payload against it)
- `src/app/review_gateway_contract.py` (the PC's lists)
- `services/review_gateway/review_gateway/phone_contract.py` (the gateway's lists; it never imports `src/`)
- `services/review_gateway/review_gateway/static/core/contract.js` (the page's lists)

`tests/review_gateway_service/test_phone_contract_source.py` fails when one of them is not current.

## A new feature

Add `features/<name>.json`, run the tool, commit both. `features/pose_set.json` is a small example. Members, all
optional but `about`:

| Member | What it says |
| --- | --- |
| `about` | One line: what the feature is |
| `gateway_features` | The flags `/sync/health` lists, so that a PC knows this gateway takes the feature |
| `actions` | Item actions: `media` (`image`, `video`, `either`) and `group`; `choice`, `text`, `always_shown`, `batch`, `result` where they apply |
| `controls` | Item-less requests: `target` (schema of what it is about); `media: video`, `confirm_params`, `pc_steps`, `result` where they apply |
| `sections` | Catalog sections: `at_start` when the app reads it on opening, `names` when it has pages |
| `definitions` | The schemas: `control_params_<control>`, `control_result_<control>`, `section_body_<section>` and any they use |

Members and steps of a control's params are read from its definition. What is left is code: the handler in
`src/app/phone_control/registry.py` (a test asks for one), the feature flag's use on the PC, and the page's own screen
and wording.

`base.json` holds the payloads all features share. Its `order` is the order the lists had before they had a source; new
names go last by themselves, so it is never added to. A change that breaks an old phone or PC still needs a new
`schema_version`.
