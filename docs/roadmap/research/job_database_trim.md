# AUDIT-21B: trimming and compacting the job database (AUDIT-21C's approved design)

Nothing is built, and I did not open your database. Code read at main `6daf9e61`.

**Recommendation:** store the repeated records in old jobs once (B), then compact. Delete no jobs for now (A), and leave old Learning jobs alone (C). C: has 816 GB free, so waiting is also fine; the gain is a smaller file to check and back up each day.

## 1. What could go

- **A. Delete whole old jobs:** finished, failed or cancelled, older than N days, whose pictures and clips are *all* gone. Jobs with retries, or named in the Learning files, are already skipped.
- **B. Store repeats once in old results:** new jobs already do this for `prompt_optimizer_v3` (since 28 November) and for `replay_descriptor` and `prompt_optimizer_analysis` (since 13 December). Older jobs still hold full copies. Nothing is lost, and the app reads both forms.
- **C. Store old Learning plans once:** about 10 old experiments repeat their plan in every job. Rewriting changes each job's fingerprint, which is also inside its pictures, so phone follow-ups on them would be refused (`site_phone_followup.py:165,229`).

**What deleting a job (A) does.** B changes none of these.

| Reader | Effect | Where |
|---|---|---|
| Replay, lineage | Cannot be replayed or compared | `history_handoff_service.py:64`, `history_compare_service.py:126` |
| Observed execution | Fewer recorded runs per model | `observed_execution.py:224`, `model_run_history.py:227` |
| Learning | "Job is missing"; rejected results vanish, so AI suggestions look better than they were | `experiment_reconciliation.py:44`, `keep_rates_loader.py:80` |
| Phone | Old requests show "unconfirmed"; batch pages lose the job | `site_phone_queue.py:121`, `batch_inbox/service.py:260` |
| History | The row is gone | `history_query.py:104` |
| Reliability report | Past weeks change | `reliability_report.py:77` |
| Capability ledger | Two rows cite a job id, and nothing would notice it had gone | `ledger.v1.json:749,1861` |

**A trap in today's delete list:** if D: or the output link is missing, every picture looks deleted and those jobs are listed (confirmed on a made-up database). The list also ignores the ledger, phone records, batches, eval plans and curation groups. A needs those checks first.

## 2. The offline tool (AUDIT-21C)

It builds a new file and swaps it in at the end; the live file's jobs are never edited in place.

1. **Dry run by default.** It writes the job list, the space freed and the list's code (SHA-256). `--apply` needs that list and code, so it acts only on what you approved.
2. **Refuse while StableNew runs.** It then holds the app's one-copy lock so the app cannot start midway. It also stops if the file is in use, D: is missing, or free space is under four times the database size.
3. **Back up** with the existing copy-and-check code (`job_database_backup.py`), always fresh. It is kept outside the normal backup folder, because the app keeps only its two newest there.
4. **Change a second copy.** Every job is checked again, and one mismatch stops the run. For B, each result must read back exactly equal. Waiting or running jobs and stored Learning plans are never touched.
5. **Compact** into a new file.
6. **Check it:** full integrity check, job count, and every untouched job identical.
7. **Swap** in one step, only if the live file has not changed since step 3. A failure before this leaves your jobs as they were.
8. **Print** sizes before and after, and the restore commands.

Build rules for 21C: a new module and tool, nothing read at import, no growth of `job_repository.py` (1,817 lines), no raised limit, no new broad `except`.

**To restore:** close StableNew, set the live file aside and copy the backup over it; the tool prints the commands.

## 3. What cannot be undone

- **Deleted jobs** exist only in that backup. Delete it and they are gone for good.
- **Restoring goes back in time:** jobs run after the trim are not in the restored database.
- **The backup covers** jobs, results, queue order and stored plans. **It does not cover** pictures, clips, Learning files, phone records, PromptPacks or settings.
- **After B**, a StableNew version from before 13 December shows a reference in place of some records.

## 4. Space freed

The 5.04 GB and 58,192 jobs were recorded on **28 November**, so today's file is probably about 6 GB.

| Choice | Formula, from your report | Recorded or guessed |
|---|---|---|
| A | the `=> candidates` line | unknown |
| B | add the "biggest keys" lines ending in `prompt_optimizer_v3`, x 0.75 (about four copies each) x 1.2 (the other two records) | about 1 GB, a guess |
| C | "estimated saving" | about 750 MB, once |
| Compact alone | "free inside it" | near 0 |

The dry run gives B's exact figure. A and B overlap, so do not add them in full. **Weeks gained = MB freed / 440**, my estimate of weekly growth now (it was 596 MB). So 1 GB buys a little over two weeks: a one-time gain, not a cure.

## 6. Questions only you can answer

1. **Store repeats once in old jobs (B)?** Recommend **yes** if your number is 500 MB or more; below that it is not worth building.
2. **Delete old jobs (A)?** Recommend **no for now**: the jobs it removes are mostly rejected work, and Learning needs those to stay honest. If yes, 90 days or older, after the missing checks are added. Few jobs may be that old yet; the report's "by month" line shows.
3. **Rewrite old Learning jobs (C)?** Recommend **no**: the saving is fixed, and it breaks the match with their pictures.
4. **Where does the "before" copy go?** Recommend `D:\StableNew-Backups`, a different drive (162 GB free).
5. **How long is it kept?** Recommend **30 days**. You delete it; the tool never does.
6. **Who runs the tool?** Recommend **you**, dry run first. No session runs it on your real database.

Reply with an answer to each number. AUDIT-21C builds only what you say yes to.

## 7. Rob's answers (13 December 2026)

1. **B, store repeats once: yes**, if the report on Rob's PC shows 500 MB or more to save. Below that, do not build it.
2. **A, delete old jobs: no for now.**
3. **C, rewrite old Learning jobs: no.**
4. **Backup location:** `D:\StableNew-Backups`.
5. **Kept for** 30 days; Rob deletes it himself.
6. **Rob runs the tool**, dry run first. No session runs it on the real database.

So AUDIT-21C covers B plus compacting only, and waits for Rob's report number. Building the tool is approved on that condition; running it stays with Rob.

## 8. The numbers from Rob's PC (13 December 2026, report run with Rob's approval)

These replace the guesses in section 4.

- **Today:** 5,543 MB, 62,000 jobs, 8.2 KB free inside it. (Section 4 guessed about 6 GB.)
- **B: about 1,170 MB by the formula** (356.4 + 3 x 314.9 = 1,301.1 MB, x 0.9). A cautious count from the same report, leaving out `prompt_optimizer_analysis`, gives about 1,040 MB. **The 500 MB condition is met.**
- **A (not approved):** 17,994 jobs, 1,273 MB. None is 90 days old; the oldest job is from 29 September.
- **C (not approved):** 847 MB.
- **Growth is slower than section 4 assumed:** 5.04 GB to 5.54 GB since 28 November, roughly 235 MB a week. B therefore buys about 4 to 5 weeks, not a little over two.
