# Documentation budget

Live documents are condensed, not only appended to. `tools/ci/doc_budget.py` enforces this in the required CI job and the
local PR gate. There is no skip flag or label. The numbers live in `docs/doc_budget.json`.

## Limits

| File | Cap (bytes, LF endings) |
| --- | --- |
| `STATUS.md` | 20 KB; each line 400 bytes |
| each `docs/status/` area file | 8 KB and 40 lines; each line 400 bytes (`tools/ci/ci_truth.py`) |
| `docs/CODEX_MAP.md` | 8 KB; each line 400 bytes |
| each subsystem document | 40 KB |
| each open work package | 30 KB |
| each closed, parked or retired work package | 4 KB |
| each runbook | 15 KB |
| all live documentation together | `total_budget` (docs except `docs/archive/`, plus `AGENTS.md` and `STATUS.md`) |

## When it fails

- **Trigger:** a file grew more than 25% (or 8 KB) past its record, or reached its cap. Condense it to at most 70% of the
  cap, then run `python tools/ci/doc_budget.py --record <path>`.
- **Records:** a record is only ever written as the file's real size. It may rise only after the file got at least 10%
  smaller and is within 70% of its cap. Editing the number instead of the file fails.
- **Frozen files** were over their cap when the budget started. They may shrink, never grow. One leaves the frozen list at
  70% of its cap. Condense them in their own packages.
- **New documents** need a record (`--record`) and a link from the task map or a subsystem document.
- **Work packages** carry exactly one line `Status: open`, `closed`, `parked` or `retired`.
- **No dumping:** moving text to another live document does not lower the total. `docs/archive/` takes only unchanged moves.
- **Caps only go down.** A higher cap or total, or a newly frozen file, needs the owner: add to `owner_approved`
  `{"item": "caps.runbook", "value": 20000, "pr": "#999", "words": "<the owner's words>"}`
  (items: `caps.<kind>`, `line_bytes`, `total_budget`, `frozen:<path>`).

## How to condense

Read the whole file first, then rewrite it. Do not trim the newest paragraph until the number passes.

Keep, in this order:

1. current state and invariants;
2. open decisions and next steps;
3. decisions still in force, one line each with the pull request;
4. gotchas that still reproduce.

Drop:

- narration of work shipped more than 14 days ago (newer work gets one line);
- superseded designs;
- evidence detail (keep one pointer to the report, ledger or pull request);
- duplicates, including anything another document already owns (link it);
- resolved items.

Dropped text stays in git history; name the commit (`git show <sha>:<path>`) when a reader may want it.

## Edit hook

`python tools/ci/doc_budget.py --hook` reads a Claude Code `PreToolUse` Edit or Write payload and exits 2 when the result
would cross a limit. Shrinking edits always pass.
