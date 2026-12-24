---
name: completion-report
description: Write the closing report for a finished StableNew work package - the AGENTS.md section 8 completion report, and for a PR the template's evidence boundary and Model / usage sections - with measured token usage.
---
Follow `AGENTS.md` section 8 (what the report holds and the four evidence
categories), `docs/AI_MODEL_SELECTION.md` (the measurement window, repair
passes and the usage line) and `.github/pull_request_template.md`. This skill
only assembles the report; those files own the rules.

1. Identity: branch, exact HEAD SHA, base ref and SHA, PR link if any.
2. Evidence: list each source with the SHA or other identity it ran on and its
   known limits, sorted into AGENTS.md section 8's four categories. Keep the
   categories apart; write N/A, NOT RUN, NOT TESTED or HOLD where that is the
   truth.
3. Usage: for an open pull request, run `python tools/usage_report.py --pr <number>`; it fills the figures itself.
   Otherwise take the task-start timestamp and session ids recorded before
   discovery. Your own Claude Code id is the name of the `.jsonl` this session
   writes under `~/.claude/projects/<project>/`. Run, with one `--session` per
   participating session (`claude:<id>` or `codex:<id>`):

   `python tools/usage_report.py --since <task-start> --until <closeout-end> --session <host:id> --line`

   If the start time or an id was not recorded, write UNAVAILABLE and why.
   A Narrow package reports model and effort. Its measurement window and measured tokens are optional.
   Report tokens only.
4. Repair passes: count them as `docs/AI_MODEL_SELECTION.md` defines them.
5. Write the report:

   ```text
   Outcome: <one sentence>; <PASS | FAIL | BLOCKED>
   Branch / SHA: <branch> @ <sha> (base <ref> @ <sha>); PR: <link or none>
   Implementation: <code or docs delivered>
   Demonstration: <named tests, gate runs or observed behaviour> @ <sha>; limits: <...>
   Qualification: <QUALIFIED + accepted verdict reference | N/A | NOT TESTED | HOLD>
   Unverified or held: <missing evidence, environment limits, negative results, pending authorization>
   Architecture effect: <none, or the boundary touched and how the canonical path is preserved>
   Unresolved risk: <...>
   Next decision: <the owner decision still open, or none>
   Model / usage: <host>, <actual model>, <effort>, <n> repair passes, <result>, <usage_report --line output>
   ```

6. For a PR, fill the template's **Acceptance and evidence boundary** and
   **Model / usage** sections from the same facts; don't restate them in
   prose elsewhere in the body.
