"""Find the newest earlier main commit with real full-test evidence (CI-MAIN-GAP).

A push to main is classified against that commit, not against ``github.event.before``. GitHub cancels a main run that is still
pending when a newer push arrives, so ``before`` may never have been tested; a docs-only push on top of it would skip every
suite and go green.

A commit is evidence when a run of ``ci.yml`` for it on main (push, schedule or manual) completed with ``success`` and its job
records show one of:

* the suites ran and passed: ``required``, ``full-suite``, ``windows`` and the five full test jobs each once and ``success``;
* a push reused a tested tree (``tree_evidence``): ``required`` passed, ``full-suite`` and ``windows`` were ``skipped`` and the
  ``required`` step ``REUSE_STEP`` ran. The job conclusions alone look exactly like a docs-only run, so that step is the record.
  A reuse run from before the step existed is not recognised, and the search goes further back.

A docs-only run, a cancelled or failed run and a commit without a run are not evidence. The commits searched are HEAD's
ancestors, newest first, merged sides included (a hand-made merge can have the previous main tip as its second parent). Any of
them with evidence is safe to compare with: if only documentation differs, HEAD's code is the code that was tested. No evidence
within ``SEARCH_LIMIT`` commits, or any error, names no commit, and the full tests run.

CI-MAIN-PARITY: inspect HEAD too, and read failed runs as well as successes. The newest real full run on this history must
pass before either a reuse marker or tested-tree evidence can be used. A later green reuse cannot erase a red full run;
only a real full rerun can. ``reuse_allowed`` also vetoes ``--tree-green`` in the workflow. Lookup errors veto both paths.

Standard library only (it runs before any dependency is installed). The lookup needs a token with ``actions: read``.

    python tools/ci/main_evidence.py --repo OWNER/REPO --repo-id N --head <sha> [--github-output FILE]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from tree_evidence import REQUIRED_JOBS, WORKFLOW_PATH, _gh, fetch_jobs, jobs_problem

ROOT = Path(__file__).resolve().parents[2]
BRANCH = "main"
EVIDENCE_EVENTS = frozenset({"push", "schedule", "workflow_dispatch"})
#: The ``required`` job's step that runs only when a push reused a tested tree; ci.yml must name it exactly so.
REUSE_STEP = "Mark a reused tested tree"
SEARCH_LIMIT = 30


@dataclass(frozen=True)
class Decision:
    #: The commit to classify against; empty means there is none and the full tests run.
    sha: str
    reason: str
    reuse_allowed: bool = True


def main_run(run: dict, *, repo_id: int) -> bool:
    """A ``ci.yml`` run of this repository's main; conclusion is judged separately."""

    return (
        bool(run.get("id"))
        and run.get("event") in EVIDENCE_EVENTS
        and run.get("head_branch") == BRANCH
        and str(run.get("path") or "").split("@")[0] == WORKFLOW_PATH
        and all(
            (run.get(key) or {}).get("id") == repo_id for key in ("repository", "head_repository")
        )
    )


def run_counts(run: dict, *, repo_id: int) -> bool:
    return (
        main_run(run, repo_id=repo_id)
        and run.get("status") == "completed"
        and run.get("conclusion") == "success"
    )


def job_evidence(jobs: Iterable[dict]) -> str | None:
    """How these job records prove the run's commit was fully tested, or None."""

    jobs = tuple(jobs)
    if jobs_problem(jobs) is None:
        return "its suites ran and passed"
    named = [[job for job in jobs if job.get("name") == name] for name in REQUIRED_JOBS]
    if any(len(found) != 1 for found in named):
        return None
    results = [(found[0].get("status"), found[0].get("conclusion")) for found in named]
    skipped = ("completed", "skipped")
    if results != [("completed", "success"), skipped, skipped]:
        return None
    steps = named[0][0].get("steps") or []
    if any(s.get("name") == REUSE_STEP and s.get("conclusion") == "success" for s in steps):
        return "its run reused a tested tree"
    return None


def evaluate(
    commits: Iterable[str],
    runs: Iterable[dict],
    jobs_of: Callable[[int], list[dict]],
    *,
    repo_id: int,
    covers: Callable[[str, str], bool] = lambda failed, passed: failed == passed,
) -> Decision:
    """Pure policy: the first of ``commits`` (earlier main commits, newest first) with full-test evidence."""

    searched = list(commits)[:SEARCH_LIMIT]
    relevant = [
        run for run in runs if main_run(run, repo_id=repo_id) and run.get("head_sha") in searched
    ]
    jobs: dict[int, list[dict]] = {}
    # Look at real full runs before accepting any reuse marker. A green reuse on a later
    # descendant cannot erase a failed scheduled/push census, even on a different SHA.
    for run in sorted(relevant, key=lambda r: int(r["id"]), reverse=True):
        found = jobs_of(run["id"])
        jobs[run["id"]] = found
        full = [job for job in found if job.get("name") == "full-suite"]
        if not full or all(job.get("conclusion") == "skipped" for job in full):
            continue
        if not run_counts(run, repo_id=repo_id) or jobs_problem(found):
            return Decision(
                "",
                f"main full run {run['id']} has not passed; reused evidence cannot replace it",
                False,
            )
        break  # a successful real full rerun resolves earlier failures
    else:
        return Decision("", "no real full run in the searched history: the full tests run", False)
    passed_run = run
    # A green rerun of an older/different commit cannot clear a failed newer tree.
    for older in relevant:
        if int(older["id"]) >= int(passed_run["id"]) or run_counts(older, repo_id=repo_id):
            continue
        if covers(str(older["head_sha"]), str(passed_run["head_sha"])):
            continue
        found = jobs[older["id"]] if older["id"] in jobs else jobs_of(older["id"])
        jobs[older["id"]] = found
        if any(
            job.get("name") == "full-suite" and job.get("conclusion") != "skipped" for job in found
        ):
            return Decision(
                "", f"full run {passed_run['id']} does not cover failed run {older['id']}", False
            )
    successful: dict[str, list[int]] = {}
    for run in relevant:
        if run_counts(run, repo_id=repo_id):
            successful.setdefault(str(run.get("head_sha")), []).append(run["id"])
    passed_over: list[str] = []
    for sha in searched:
        for run_id in successful.get(sha, []):
            how = job_evidence(jobs[run_id] if run_id in jobs else jobs_of(run_id))
            if how:
                skipped = ", ".join(passed_over) or "none"
                return Decision(sha, f"{sha}: {how} (run {run_id}); newer, passed over: {skipped}")
        why = "suites skipped or not passed" if sha in successful else "no successful run"
        passed_over.append(f"{sha[:8]} ({why})")
    return Decision(
        "",
        f"no full-test evidence in the {len(searched)} newest earlier commits: the full tests run",
    )


def earlier_commits(head: str, root: Path = ROOT) -> list[str]:
    """HEAD's ancestors, newest first (needs the full history)."""

    out = subprocess.run(
        ["git", "rev-list", "--date-order", f"--max-count={SEARCH_LIMIT + 1}", head],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return out.split()[1:]  # the first one is HEAD itself


def fetch_runs(repo: str) -> list[dict]:
    """Main's recent runs, including failed full runs that successful reuse must not hide."""

    path = f"repos/{repo}/actions/workflows/ci.yml/runs?branch={BRANCH}&per_page=100"
    return _gh(path, ".workflow_runs[]")


def is_ancestor(before: str, after: str, root: Path = ROOT) -> bool:
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", before, after], cwd=root, capture_output=True
    )
    if result.returncode not in (0, 1):
        raise subprocess.CalledProcessError(result.returncode, result.args)
    return result.returncode == 0


def decide(
    repo: str,
    repo_id: str,
    head: str,
    *,
    commits: Callable[[str], list[str]] = earlier_commits,
    runs: Callable[[str], list[dict]] = fetch_runs,
    jobs: Callable[[str, int], list[dict]] = fetch_jobs,
    covers: Callable[[str, str], bool] = is_ancestor,
) -> Decision:
    """Fail closed: a missing input or any error obtaining the records names no commit."""

    if not (repo and repo_id.isdigit() and head):
        return Decision("", "missing repository, repository id or head: the full tests run", False)
    try:
        return evaluate(
            [head, *commits(head)],
            runs(repo),
            lambda run_id: jobs(repo, run_id),
            repo_id=int(repo_id),
            covers=covers,
        )
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        IndexError,
    ) as exc:
        return Decision(
            "", f"could not read main's evidence ({type(exc).__name__}): the full tests run", False
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--repo", default="")
    parser.add_argument("--repo-id", default="")
    parser.add_argument("--head", default="")
    parser.add_argument("--github-output", default="")
    args = parser.parse_args(argv)
    decision = decide(args.repo, args.repo_id, args.head)
    print(
        json.dumps(
            {
                "tested": decision.sha,
                "reason": decision.reason,
                "reuse_allowed": decision.reuse_allowed,
            }
        )
    )
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as handle:
            handle.write(f"tested={decision.sha}\n")
            handle.write(f"reuse_allowed={str(decision.reuse_allowed).lower()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
