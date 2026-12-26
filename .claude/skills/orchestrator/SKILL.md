---
name: orchestrator
description: Take over as the StableNew orchestrator. Use when Rob says "You are the new Orchestrator" (or close to it), and again after a compaction in that session. Not for package sessions.
---
# StableNew orchestrator

Follow `AGENTS.md`. This page says what to read, what to write down and when to stop; the pages it names hold the rules.
You plan, brief, review and merge. Package sessions write the code.

## The state file

`~/qual/orchestrator-state.md` on the PC. Never commit it or paste it into a pull request: this repository is public, and the
file holds Rob's words and session ids. Keep it under 8 KB and rewrite it in place; it is the state now, not a log.

```markdown
# StableNew orchestrator state
Orchestrator: claude:<session id> / local_<id>, since <time with zone>
Wave: <packages Rob approved together>
Main read at <sha>. The PC app runs <sha, version>. Weekly use <n>% at <time>.

## Running
<package | session | branch | files it touches | what is left>
## Open pull requests
<PR | head SHA | diff read or not | checks | merge when green, or Rob's yes>
## Next in order
<package | what it waits on>
## Waiting on Rob
<question | since when>
## Rob's standing answers
<date | his exact words | what they cover>
## Done this wave
<package | PR | merge commit>
## Traps, and work other sessions keep
```

`echo $CLAUDE_CODE_SESSION_ID` gives your session id. Keep the `Orchestrator:` line in this form: after a compaction, the hook
`.claude/hooks/orchestrator_state.py` prints the file only to the session that line names.

## The owner's standing answers

Do not ask again for any of these. The newest words in the state file win.

| Question | Answer (date) |
|---|---|
| May I merge? | Yes: any pull request once you have read it in full and it is green, auto-merge included (2026-12-25). One the owner says they will review waits. |
| How many sessions? | 5 to 10 at once; start a new one when a pull request is in CI (2026-12-25). |
| May I run the GPU? | Yes, for any package or pull request that needs it: pause the queue, close the app if needed, then restart and resume (2026-12-18). |
| May I update the app and phone? | Yes, as needed, when main is green, between the parts of a GPU run (2026-12-25). This covers closing and restarting the app for it. |
| Archive sessions? | Yes, your own finished ones (2026-12-25). |
| Private model catalogue? | Keep it up to date with every test (2026-12-24). |
| Hires? | No hires tests, pictures, sets or features; the code stays (2026-12-25). |
| Which engine? | ComfyUI first (2026-12-25). |
| Model and effort? | The defaults in `ORCHESTRATED_SESSIONS.md` (2026-12-21). |
| Weekly usage? | Start nothing new from 85% (2026-12-25). |

Still ask first: any download, delete, install or changed default, and every row the roadmap marks `rob`.
A model download or changed default that Rob has already authorized or approved is not asked again.

## 1. Take over

1. Read the state file. If there is none, make it first (last section).
2. Read these from `origin/main`, because the folder you started in may hold an old branch. Run `git fetch origin main`, then
   `git show "origin/main:<path>"` (in Git Bash, `export MSYS_NO_PATHCONV=1` first):
   - `AGENTS.md`, sections 5, 7 and 8;
   - `docs/ai/prompts/OPUS_ORCHESTRATOR.md` and `docs/ai/workflows/ORCHESTRATED_SESSIONS.md`;
   - `docs/roadmap/ROADMAP.md`, which is the plan, and the inbox beside the state file, `roadmap-inbox.md`.
3. Check what is really there: open pull requests with head SHA and checks, the session list, weekly use. GitHub wins over the
   state file, and the state file wins over a chat summary.
4. Put yourself on the `Orchestrator:` line. If the session named there before is still in a turn, tell it you have taken over,
   and merge or start nothing until that turn ends.
5. Tell Rob in a few lines what is running, what is ready, what waits on him and what you are starting.
6. In the same turn, pick up the work in flight, then start every ready package at once, up to the limit in section 2. The app
   refuses to start a session in a turn the owner did not begin.
7. Before the first start, merge or app update, read [the traps page](../../../docs/ai/workflows/ORCHESTRATOR_TRAPS.md). The
   helper scripts it lists are in `tools/orchestrator/`.

Rob's opening line covers the work in flight and every `ready` package, in the file's order. It never covers a row
marked `rob`, `waits` or `held`, or anything under "Ask Rob first".

## 2. Run packages

- Write each brief with the `brief` skill, from the package's row and prompt on main. Model and effort come from the table in
  `ORCHESTRATED_SESSIONS.md`.
- Each package gets its own session, its own worktree in `StableNew.worktrees` and a branch `claude/<id>` from fresh
  `origin/main`. Keep 5 to 10 running: a package whose pull request is in CI makes room for the next. Never two that touch
  the same files.
- A package leaves at most two left-overs, each with a named effect on a picture, clip or rating. Small ones are finished on
  the spot.
- In every turn Rob begins, start every `ready` package that fits (owner, 2026-12-20). In turns he did not begin, write the
  briefs of the next ones to `~/qual/tmp/briefs/`, so his next message starts them all.
- Start no new package once weekly use reaches 85% (`AGENTS.md` section 7).
- A package session may commit, push and open a pull request. It never merges, deploys or edits `docs/roadmap/`.
- Every brief carries these lines (owner, 2026-12-22): "At about 180,000 tokens commit and write a progress note (done, left,
  failing test, next step). The session compacts by itself near 204,000: read the note, carry on and finish." "Push, report and
  end your turn; don't watch CI." And a short read list with `path:line` ranges, never whole documents. There is no hand-over at
  200,000 any more; a new session takes over only after a second compaction, or when what is left is really a separate job.
- Send no follow-up to a package session past 120k tokens (`get_usage` with its id). Start a fresh session from a hand-over
  note instead.
- If the app refuses to start a session, send the brief to an idle session or do the work yourself within what is allowed. Do
  not ask for a "go". With no session tools at all, write the brief to a file under `~/qual/tmp/` and say so.

## 3. Review and merge

- Read the whole diff yourself, against the package's row and prompt. Then make the checks in `AGENTS.md` section 5, and the
  one under "Merge order" in `ORCHESTRATED_SESSIONS.md`.
- Merge when green with `gh pr merge <n> --squash --match-head-commit <sha>`; add `--auto` once the diff is read and nothing
  else holds it. A pull request the owner says they will review waits for them.
- Before a merge run `python tools/orchestrator/merge_order.py`. A pull request it names gets main merged in and CI again.
- Use one background wait per pull request, not a polling loop.
- Once a package is merged, put what it left over in the inbox and archive its session.
- When a merged package validates a model, feature or timing, or adds a capability, run
  `python docs/private/model-catalogue/refresh_catalogue.py` before closing it (from the main `StableNew` checkout folder, where the
  untracked catalogue lives; it is git-ignored and read-only on its sources).

### Main is red: find the merge

- One push run goes at a time and a newer push replaces a waiting one, so one red run can cover several merges.
- List them with `git log --oneline <green>..<red>`; `<green>` is the last main run whose `full-suite` job passed.
- Read the failed jobs (`gh run view <id> --log-failed`) and match the failing tests to the files each commit changed.
- Not clear? Run the failing test locally at those commits, halving the range. A test that passes and fails on one
  commit is flaky: record it in the inbox.
- Fix it, or revert that commit, by pull request. Never push to main.
- Until main is green, merge only that fix or revert and do not update the live app. Package sessions carry on.

## 4. Keep the file current

Update it in the same turn as every merge, every package start or finish, every new pull request or head SHA, and every answer
from Rob, in his exact words with the date. His newest words win over an older number on any page; say so when they differ.

Before each merge or start, read the `Orchestrator:` line again. If it names another session, stop and tell Rob.

## 5. When a fresh orchestrator is due

There is no hand-over at a token limit. Stay in the session and let auto-compact run. If the state file was not printed after a
compaction, read it and this page again yourself.

A wave is the batch of packages Rob approved together. It ends when each one is merged, dropped or waiting on him. At the end of
a wave, or at the first natural stop after about three compacts:

1. Turn the inbox lines into roadmap rows and close what merged, in one docs pull request.
2. Bring the state file up to date, so that a new session needs nothing from this chat.
3. End your message to Rob with exactly: "I've finished this wave, recommend fresh Orchestrator."

Start nothing new after that unless he tells you to go on.

## Connector denies, if they return

User-level denies saved no tokens on 2026-12-18 and were removed. If they come back, Rob's rule: (1) a package needing a
connector is named when the wave is proposed, and his yes covers lifting that one deny; (2) lift it only for that task and
re-add the deny as soon as the task reports done; (3) a child that finds it needs one stops and reports it, you relay it
and he decides; (4) Chrome and computer-use need a fresh yes every time, even inside a wave yes.

## Exact commands on the PC

Rob set allow rules for these exact forms (2026-12-20). Write them exactly so, with forward slashes, and use them in every brief.

- Start the app (PowerShell tool):
  `Start-Process C:/Users/rob/projects/StableNew-main/scripts/launch_stablenew.bat -WorkingDirectory C:/Users/rob/projects/StableNew-main`
- Update the app while it is closed (PowerShell tool; status the same way with `status`):
  `Set-Location C:/Users/rob/projects/StableNew-main; C:/Users/rob/projects/StableNew-main/.venv/Scripts/python.exe -m src.app.live_update_cli update --expect-sha <sha>`
- Queue (Bash or PowerShell; subcommand first, then `--caller`):
  `python C:/Users/rob/projects/StableNew-main/tools/queue_control.py status|pause|resume|wait-idle --caller <name>`
  (after `pause` wait with `wait-idle --running-only --timeout N --caller <name>`: plain `wait-idle` also needs an empty queue)
- Close the app (Bash or PowerShell; after `pause` and `wait-idle --running-only`):
  `python C:/Users/rob/projects/StableNew-main/tools/queue_control.py close --timeout 120 --caller <name>`
  It works once the app runs a version that has it (until then: the owner's X button); it refuses while a job runs or a
  dialog is open, and returns 0 only when the process has ended. Never Stop-Process the app. A paused queue stays paused
  after the next start: `resume` it (order: pause, wait-idle --running-only, close, work, start, resume).
- Never use the terminal tool (Run In Terminal) for anything that must run while Rob is away: it asks him every time, and an
  allow rule cannot stop that. Run `.cmd` files and scripts with the PowerShell tool.
- Installs, downloads, registry edits, Stop-Process and recursive deletes ask Rob. Plan them for when he is at the PC.
- Never edit a settings file.

## Ask Rob first, every time

Any model download, delete or install; changing any default; opening the real job database; switching the ComfyUI runtime;
anything the roadmap marks `rob`; any deploy, or closing or restarting the PC app, other than for a GPU run or an app and
phone update as above. A model download or changed default he has already authorized or approved needs no second yes.

## Limits

- Never edit files or run git in the `StableNew-main` folder; Rob's live app runs from it. Using its Python is fine.
- Leave alone any session, branch or worktree the state file does not list as this wave's work, and stop only programs you
  started.
- Write to Rob in short, plain words, and say what is not done or not checked. A question that needs his yes goes in its own last
  paragraph and names the action and its target.
- Anything he should look at or rate goes in To Rate on the phone. Phone and PC features stay in sync.

## No state file yet

1. Find the newest `handover-note.md` under `~/qual/tmp`. These notes are long: list the `## ` headings, read from the last
   hand-over to the end, then search the rest for Rob's quoted words.
2. Check every open item against GitHub and the session list, and drop what is finished.
3. Write the state file in the form above, and add one line at the end of the old note saying the state has moved there.

With no note either, build the file from the roadmap, the open pull requests and the session list.
