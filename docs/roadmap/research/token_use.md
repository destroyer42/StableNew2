# StableNew work packages: where the tokens went, and leaner settings for the packages still to run

Measured 13 December 2026. The limit is now 200,000 tokens for workers and orchestrators (owner, 13 December); the 120k and 130k figures below are history. A dated record: [ROADMAP.md](../ROADMAP.md) has the current state.

Written 13 December 2026, about 13:29 UTC. Read only: nothing in the repo or in any session was changed, and no session was messaged.
The existing hand-off files (audit-next/ and phone-redesign/) are untouched; the running sessions have those versions.

## What is measured and what is inferred

- **Measured:** every figure below comes from the sessions' own transcripts (read with list_events, responses deduplicated by
  request id) or from the sessions' own usage reports. Cache read, cache write and fresh input are exact. Output tokens are taken
  from the sessions' self-reports, because the transcript's output field holds only a partial streaming count.
- **Not readable from here:** the "Model / usage" lines in the PR bodies. GitHub's API is blocked for this session, and attaching the
  repository with credentials was refused. Commit messages on main carry no usage lines.
- **Inferred:** every saving in the proposal is an estimate from these figures, not a measurement. Each change says so.

## 1. The first 14 packages (first orchestrator's own table, whole runs, all Sonnet 5.5)

| Package | PR | Effort | Cache read | Output |
|---|---|---|---|---|
| 14 update | 838 | xhigh | 16.4M | 236k |
| 14 shutdown | 832 | xhigh | 14.5M | 177k |
| 8 leftover sweep | 827 | medium | 10.1M | 61k |
| 5 skip limit, FFmpeg lane | 833 | medium | 7.9M | 57k |
| 9 AI suggestion outcomes | 822 | medium | 6.2M | 45k |
| 2 database backup | 828 | high | 6.0M | 67k |
| 10 reliability report | 826 | medium | 5.7M | 31k |
| 1 job progress writes | 819 | high | 5.2M | 36k |
| 3 limits on code growth | 841 | high | 5.0M+ | 61k |
| 4 CI evidence reuse | 825 | high | 4.7M | 57k |
| 11 Learning cache | 821 | medium | 4.7M | 38k |
| 6 Claude Code setup | 818 | medium | 4.0M | 36k |
| 12 config tidy | 831 | low | 3.2M | 23k |
| 7 untrack packs | 824 | low | 1.5M | 10k |

All children together: 95M cache read, 935k output. The Opus 5.5 orchestrator: 26.0M by 21:40 on 12 Dec, about 31M by now.

## 2. What drove the heaviest ones

Cache reads are 97 to 98% of every session's input. A session's cost is close to **responses × context size**.

- **Every session starts at 71k to 73k of context** before it does anything (system prompt, tool schemas, skills, project files).
  This held in all 25 child sessions read, whatever the brief's length (4.7k to 11k characters).
- **Long sessions sit at 130k to 150k per response** and compact at about 185k. AUDIT-14's two halves compacted 4 times each,
  the shutdown half 4 times in 21 minutes, and then re-read the same files (job_repository.py 8 times).
- **Whole-file reads fill the context early.** 14 shutdown: 79 Reads and 61 Greps returned about 600k characters. 14 update: about
  100 shell calls, mostly cat or sed of whole files. AUDIT-05 read a 64k-character file whole in its first minute. Most sessions
  read AGENTS.md whole (17k characters).
- **Follow-up work sent into a full session is the most expensive part.** At 130k to 160k per response:
  - AUDIT-08 spent 55% (5.4M of 9.9M) on a CI-failure diagnosis the orchestrator drove in 5 messages.
  - PHONE-UX-22 spent 60% (12.4M of 20.5M) after three extra "bounded" pieces were added to it.
  - PHONE-UX-03 and PHONE-UX-28 spent 48% each after one mid-work message.
- **Background hand-backs wake a child for a second turn.** AUDIT-22B had no orchestrator message at all, yet spent 72% of its
  cache read after its first turn ended, woken by its own gate-runner's hand-backs. PHONE-UX-01, 02 and 05 show the same, 2.4M to 3.0M each.
- **Extra-high effort** produced about 1.7k output per response, against about 0.8k to 1.2k at medium and 1.3k to 1.6k at high.
- **Opus was not heavier per response.** PHONE-UX-28 ran Opus 5.5 high: 121k cache read and about 1.4k output per response,
  the same range as the Sonnet sessions. So the claim "none needed Opus" holds for the first 14, but it is no reason to move the
  Opus packages that remain to Sonnet on token grounds.

## 3. The orchestrators are about a third of all tokens

| Session | Model, effort | Responses | Cache read | Notice-started share | Polling share |
|---|---|---|---|---|---|
| Phone redesign (since 12 Dec 19:38) | Opus xhigh | 163 | 22.7M | 59% | 51 responses, 7.0M |
| Audit 15-26 (since 13 Dec 10:27) | Opus xhigh | 83 | 11.6M | 66% | 28 responses, 4.0M |
| Coordinator and merge manager (12:43 to 13:22) | Opus high | 62 | 8.6M | 55% | 24 responses, 3.2M |
| Audit 1-14 (whole run) | Opus xhigh | | about 31M | 61% since 02:40 | |

About 74M of orchestrator cache read against about 164M for all children measured. The orchestrators run Opus, so their share
of plan use is likely larger than a third (inferred).

- **Notice wake-ups:** 55 to 66% of each orchestrator's reads came from turns started by a child finishing a turn or by another
  session's message, not by Rob. In the phone orchestrator, 27 of 36 such turns needed only 1 or 2 responses, at about 300k each.
- **CI polling:** 27 to 39% of each orchestrator's reads went to gh pr view, gh pr checks, sleep and session-status calls.
- **The coordinator** used 8.6M in 40 minutes, and its messages cost the other orchestrators about 5.6M more.
- **Large single results:** list_sessions calls of 23k to 35k characters, AGENTS.md read whole, whole diffs of other PRs.

## 4. Which packages have not started (git at d9884256 and the sessions' own state, read between 13:21 and 13:28 UTC)

- **Audit 15 to 26 (23 not started):** 15A, 15B, 16A, 16B, 17, 18A, 18B, 19B, 19C, 20A, 20B, 20C, 21A, 21B, 21C, 22C, 23A, 23B,
  23C, 24A, 24B, 25, 26. 18A and 16A are next. Running: 22A. Done: 19A (#845), 22B (#846), 22E (#851), 22D (design only).
- **Phone redesign (26 not started):** 04, 05B, 06, 07, 08, 09A, 09B, 10, 11, 13, 14, 16, 17, 18, 19, 20, 21, 23, 24, 25, 26,
  29, 30, 31, 32, 33. Built so far: 01, 02, 03, 22, 28 merged; 05 open as #852.

## 5. Proposed changes

Each change names its evidence, the packages it applies to, and whether the saving is measured or inferred.

### A. How the sessions are run (largest savings)

1. **Send no follow-up into a child past about 120k of context.** A CI fix or review finding for such a child goes to a new
   Sonnet 5.5 medium session with a short brief: branch, PR, the failing test or the finding, and nothing else. It starts at 72k
   instead of 150k.
   - Evidence: follow-ups took 48 to 60% of AUDIT-08, PHONE-UX-03, 22 and 28 at 130k to 160k per response.
   - Applies to: all 49 packages not started.
   - Saving: inferred, roughly a third to half of follow-up cost. The repo's own rule (ORCHESTRATED_SESSIONS.md) sets 150k; the
     measured medians show most children are already past 120k when their first turn ends.
2. **Never add scope to a running child.** A "bounded extra piece" becomes its own package and session.
   - Evidence: PHONE-UX-22, 12.4M of 20.5M after three extra pieces.
   - Applies to: all phone packages, and 22C.
3. **Orchestrators wake only for a PR that is ready, a child that is blocked, or Rob.** No gh pr checks or sleep loops: one
   background CI watch per PR that reports once when the run ends, and interim child notices answered with no tool calls.
   - Evidence: 55 to 66% of orchestrator reads were notice-started, 27 to 39% polling; 27 of 36 phone notice turns did nothing
     but look.
   - Applies to: both running orchestrators and the coordinator, for everything still to run.
   - Saving: inferred, about 10M on the phone orchestrator alone at its current pace.
4. **Run the orchestrators at high effort, not extra high.** They coordinate and write no code.
   - Evidence: the three main orchestrators run Opus xhigh; xhigh children produced about 1.7k output per response against
     1.3k to 1.6k at high.
   - Applies to: the audit 15-26 and phone orchestrators. Changing a running session's effort is Rob's call.
5. **One orchestrator, not three plus a coordinator, once AUDIT-03 merges.** The first audit orchestrator has only #841 left.
   After it merges, archive it. Then either keep the coordinator and let it start packages, or drop the coordinator and let the
   two orchestrators talk only through PR state.
   - Evidence: four Opus sessions each re-read about 148k per response; the coordinator cost about 14M in its first 40 minutes,
     counting what it caused in the others.
   - Applies to: how the rest is run. This is a decision for Rob.
6. **Smaller fixed reads in orchestrators.** list_sessions with a small limit (each call returned 23k to 35k characters), no
   whole AGENTS.md re-reads, no whole diffs of other PRs (use git diff --stat and named hunks).
   - Evidence: the largest single tool results in all three orchestrators.

### B. What every child prompt says (add to the shared rules of both sets)

The paste-ready text is in section 6. It covers:

7. **Read AGENTS.md by section, not whole** (sections 5, 7 and 8 are the ones packages need), and never read a file over about
   400 lines whole: grep for the function, then read a line range. Read a file once; take notes in the reply instead of re-reading.
   - Evidence: AGENTS.md whole in most sessions; 79 Reads in 14 shutdown; one 64k-character read in AUDIT-05.
   - Applies to: all 49 packages. Saving: inferred; fewer compactions in the larger packages.
8. **Run the gate in the foreground** (wait for the gate-runner in the same turn) so a hand-back does not wake the session for a
   second full-context turn.
   - Evidence: 22B spent 72% after its first turn, from gate-runner hand-backs alone; PHONE-UX-01, 02, 05 the same, 2.4M to 3.0M each.
   - Applies to: all 49.
9. **Report once.** No interim messages to the orchestrator; one report when the PR is open or the session is blocked.
   - Evidence: each child turn-end is an orchestrator wake-up at about 150k (see 3).

### C. Model and effort

10. **Lower effort for text-only packages** from high to medium: AUDIT-18B, 19C and 24B (governance text), and design-only
    work such as 21B's first pass. Keep Opus where the hand-off names it for risk (15B, 21B, 21C, 22C; PHONE-UX-20, 23, 24, 29,
    32): the tokens do not argue against it.
    - Evidence: medium sessions ran 0.8k to 1.2k output per response against 1.3k to 1.6k at high; 22D ran a design at high.
    - Saving: inferred and small. Effort matters less than responses and context.
11. **No xhigh for any remaining package.** None of the 49 asks for it; the orchestrators should not raise a child to it either.
    - Evidence: AUDIT-14's two xhigh halves were the two heaviest packages, 14.5M and 16.4M.
12. **Split the large phone packages before they start** if their "Open first" list names more than about six files or two
    subsystems. Candidates: PHONE-UX-09A, 13, 14, 17, 18, 19 and 21. The check is cheap for the orchestrator.
    - Evidence: the three heaviest children (PHONE-UX-22, AUDIT-14 update, AUDIT-14 shutdown) each passed 100 responses.
    - Saving: inferred; it is a guess about which ones are big.

### D. Measurement

13. **Make the self-reported usage line cover the whole session.** AUDIT-19A, PHONE-UX-02 and 05 measured before they finished,
    so their lines are 30 to 40% below the transcript totals. The line belongs at closeout, as AI_MODEL_SELECTION.md already says.

## 6. Paste-ready addendum to the shared rules (for packages not yet started)

```
Token rules (added 13 Dec, for packages not yet started):
- Read AGENTS.md by section: grep its headings and read sections 5, 7 and 8 only. Do not read it whole.
- Never read a file over about 400 lines whole. Grep for the name you need, then read that line range. Read each file once.
- Run the gate-runner in the foreground and wait for its result in the same turn. Do not end your turn while it runs.
- Send no interim messages. Report once: when the PR is open, or when you are blocked.
- Do not accept new scope in this session. If asked for an extra piece, say it needs its own package.
- Record your usage line at closeout, after the PR is open, so it covers the whole session.
```

And for the orchestrators:

```
Orchestrator token rules (added 13 Dec):
- A child past about 120k of context gets no follow-up. Send its CI failure or review finding to a new Sonnet 5.5 medium session
  with a brief of branch, PR and the failing test or finding.
- Never add scope to a running child.
- Do not poll CI (no gh pr checks loops, no sleep). Set one background watch per PR that reports when the run ends. Answer an
  interim child notice without tool calls, in one line.
- Call list_sessions with limit 10 or less. Do not re-read AGENTS.md whole. Read other PRs' diffs by --stat and named hunks.
- Set every child's effort from the package; never raise a child to extra high.
```
