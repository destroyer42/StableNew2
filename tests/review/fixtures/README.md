# AI-LOOK-SCORING fixture report

## Execution Profile + Model/Reasoning Recommendation

Standard, one Codex session; start 2026-12-17T20:46:49-05:00,
`codex:01a286d4-7a11-7723-bed6-c8fa7aae3626`, base `f8c9bb8aa`.
Model recommendation: Codex GPT-6.1 Sol medium; Claude Code Sonnet 5.5 medium.
The bounded join/report correction fits this tier without costly rediscovery or delegation;
expected order of magnitude: 1M cache-read tokens, 12k output tokens.
Actual model is reported from telemetry in the PR draft; the current session cannot switch models.

## Controller Surface Assessment

No controller/coordinator changes. The existing read-only Learning join and report own all changes.
No runtime, phone behavior, qualification, settings, or lifecycle authority changes.

## Token-Efficient Validation Plan

Extend `tests/review/test_ai_look_join_sr200.py`, run it with `test_ai_looks_sr200.py`,
reproduce the fixture report below, then run one local PR gate to a log and inspect its verdict.
Review the aggregate diff and `git diff --check`. Hosted CI belongs to the orchestrator.

## Reproduce

From the repository root with its Python 3.14 development environment:

```powershell
python tools/ai_look_report.py --records tests/review/fixtures/ai_look_scoring.jsonl --since 2026-12-17 --until 2026-12-17
python -m pytest tests/review/test_ai_look_join_sr200.py tests/review/test_ai_looks_sr200.py -q
```

The checked-in JSONL contains eight invented picture digests and decisions, no image bytes or live records.
All decisions are reasonless. Worker-default results (flagged / answered pictures with that disposition):

| Cohort | Kept | Deleted |
| --- | --- | --- |
| All | 1/3 (33%) | 2/5 (40%) |
| Held back | 1/2 (50%) | 1/3 (33%) |
| Shown | 0/1 (0%) | 1/2 (50%) |

The uncensored arm has no answers. Report percentages use Wilson intervals. These small invented numbers
verify denominators and rendering only; they do not reproduce or refresh the roadmap's live 33%/39% observation.

## Counting rules and evidence boundary

Accuracy still uses held-back suggestions only. A reasonless Keep and Delete both have unknown defect truth;
`other`, including a typed note, names no defect. A saved inspection still outranks a disposition. Existing
reasoned-Keep inference remains: other categories are treated as absent. Shown usefulness omits unknown owner
words rather than counting them as disagreements.

The flag-rate comparison is separate from defect accuracy and usefulness. Each digest contributes once per arm
(the existing latest-look reader), joined to its latest saved disposition. Reasons and decision/look time order
do not affect inclusion. Clear, Hold, Rework (including a Keep in the rework lane), and superseded stage versions
are excluded; missing decisions and non-answer outcomes are excluded. The look date filter applies only to looks;
owner rows are read whole. Inspection truth never replaces a Keep/Delete for this descriptive table.
A flag is the AI's `defective` verdict, not an inferred delete reason. The all/held-back/shown split exposes the
possibility that shown answers influenced decisions; even held-back current decisions can be revised later.

Implementation and deterministic demonstration only. No qualification claim, model-discrimination claim,
GPU/runtime/live-data demonstration, or phone-feature decision. Rob retains the decision on the three phone
features identified by AI-LOOK-SCORING; their behavior is unchanged by this package.
