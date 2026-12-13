---
name: condense-a-doc
description: Condense a StableNew live document that hit its byte budget, or take one off the frozen list, and record its real size.
---
Follow `AGENTS.md`.

## When to use

`python tools/ci/doc_budget.py` or the edit hook refuses a document for its size,
or a package is about condensing one. A small edit to a frozen file only has to
shrink it; that is not a condensation.

## Open, in order

1. `docs/DOC_BUDGET.md`: the limits, "When it fails" and "How to condense".
2. The file's entry in `docs/doc_budget.json` (record, frozen or not).
3. The whole file you are condensing.
4. Worked example: `adddd29a` (PR 763). Run `git show --stat adddd29a`, then
   compare one of its condensed files, for instance
   `git show adddd29a^:docs/CODEX_MAP.md` with the version at `adddd29a`.

## Steps

- [ ] Note the current bytes, the cap and the target (see "When it fails").
- [ ] Note the current commit, for a `git show <sha>:<path>` pointer.
- [ ] Before deleting a section, search for links and section numbers that point
      at it (code, tests, skills and other docs).
- [ ] Rewrite in the keep order of "How to condense"; drop what it says to drop.
- [ ] Keep the `Status:` line of a work package.
- [ ] Check claims you keep against the code; a condensed stale claim is worse.
- [ ] `python tools/ci/doc_budget.py --record <path>`.
- [ ] `python tools/ci/doc_budget.py`.
- [ ] Read the diff once for lost invariants, open decisions and gotchas.

## Tests

- `tests/system/test_ci_truth_sync_v2.py` and `tests/tools/test_doc_budget.py`.
- Then `python tools/ci/run_pr_gate.py`.

## Usual mistakes

- Trimming the newest paragraph until the number passes.
- Moving text to another live document: the total does not fall.
- Editing the number in `doc_budget.json` by hand.
- Renumbering headings that other files cite.
- Stopping under the cap but above the target, which keeps a frozen file frozen.
