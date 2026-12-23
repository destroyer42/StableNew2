# StableNew Claude instructions

`AGENTS.md` is the repository operating authority. Follow it.

For each bounded task, use current repository evidence rather than old chat
history. Read by section, never whole (AGENTS.md is ~4.3k tokens, STATUS.md ~2.3k): `grep -n "^## "` the headings, then
read a line range. Usually AGENTS.md sections 5, 7 and 8, the STATUS.md sections the brief names and the area file for your work
(`docs/status/`), the relevant row in
`docs/CODEX_MAP.md`, and only the architecture/testing/subsystem sections the task needs. A package
session saves its progress at about 180,000 tokens, compacts by itself and finishes; then push, report and end your turn, and
don't watch CI.

Preserve the canonical execution path:

`Intent -> Compiler -> NJR -> JobService -> Queue/Repository -> PipelineRunner.run_njr -> Handler -> Artifacts/History`

Do not create a second queue, runner, history authority, compiler authority, or
direct GUI-to-backend execution path.

Prefer action over a long advisory response when the user clearly asks for a
change. Use subagents when work is independently researchable, benefits from
isolated context, or can run in parallel. Do not spawn subagents for trivial
searches, single-file edits, or tightly sequential work.

Use the repository skills when their narrow workflow matches the task. Reuse
already-green exact-SHA evidence while relevant source is unchanged.
"You are the new Orchestrator" means: use `.claude/skills/orchestrator/SKILL.md`.

Merge, push, GPU runs and protected actions: `AGENTS.md` section 5 is the one current rule (owner's standing merge
authority 2026-12-05 and 2026-12-18, standing GPU authority 2026-12-07 and 2026-12-18). Permissions in local settings are
capability only. Never force-push, push to `main`, or use `--admin` or `[skip ci]`; auto-merge only as that section says.

Completion reports follow `AGENTS.md` section 8.
