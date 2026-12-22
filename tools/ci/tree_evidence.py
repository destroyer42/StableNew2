"""Decide whether a push to main may reuse a pull request's CI evidence because it is the identical tree (AUDIT-04).

Standard library only (it runs before any dependency is installed) and deliberately testable: the policy is a pure function over
GitHub artifact, workflow-run and job records, not jq inside workflow YAML.

The record. A pull request run that executes the census uploads an artifact named ``tested-tree-<tree hash>``: the tree of the
commit its jobs check out (the merge of the PR head into its base at that moment). A green check on a PR head does not say which
main it was merged with, so tree identity is compared, never inferred: the push run looks up the name made from its own tree.

Reuse needs one record for which ALL of the following hold, otherwise the census runs:

* the artifact has exactly that name, is not expired and is at most ``MAX_AGE`` old;
* GitHub says the run's code came from this repository (not a fork): on both the artifact and the run;
* the run is a ``pull_request`` run of ``ci.yml`` that completed with ``success``;
* its ``required``, ``full-suite``, ``windows`` and five ``full-suite-shard`` jobs (a run of selected tests has none) each appear exactly once and concluded ``success``. ``skipped`` is not a
  pass: nothing was tested.

A failed pull request run of the same tree makes the evidence ambiguous and refuses reuse. Any error reading the records refuses.

The lookup needs a token with ``actions: read``. Scheduled and manual runs never call this.

    python tools/ci/tree_evidence.py --repo OWNER/REPO --repo-id N --tree <tree hash> [--github-output FILE]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

ARTIFACT_PREFIX = "tested-tree-"
#: Older evidence may predate a change of runner image or of an unpinned dependency; the census runs again.
MAX_AGE = timedelta(days=7)
WORKFLOW_PATH = ".github/workflows/ci.yml"
REQUIRED_JOBS = ("required", "full-suite", "windows")
#: CI-PR-AFFECTED: ``full-suite`` is also green on a pull request that ran a selection (its jobs are ``pr-tests (N)``), so
#: evidence for a tree needs every job of a full run by name. Must match ``pr_selection.FULL_SHARDS`` (a test does).
FULL_SHARD_JOBS = tuple(f"full-suite-shard ({index})" for index in range(5))
FAILED_RUN = frozenset({"failure", "timed_out", "startup_failure"})
_TREE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


@dataclass(frozen=True)
class Decision:
    reuse: bool
    reason: str


@dataclass(frozen=True)
class Record:
    """One artifact with the run that uploaded it and that run's jobs, as GitHub returns them."""

    artifact: dict
    run: dict
    jobs: tuple[dict, ...] = ()


def artifact_problem(artifact: dict, *, tree: str, repo_id: int, now: datetime) -> str | None:
    """Why this artifact record cannot be evidence for ``tree``, or None."""

    if artifact.get("name") != ARTIFACT_PREFIX + tree:
        return "records another tree"
    if artifact.get("expired") is not False:
        return "expired"
    try:
        created = datetime.fromisoformat(str(artifact.get("created_at")))
        if now - created > MAX_AGE:
            return f"older than {MAX_AGE.days} days"
    except (ValueError, TypeError):
        return "has no readable creation time"
    source = artifact.get("workflow_run") or {}
    if not (source.get("repository_id") == repo_id == source.get("head_repository_id")):
        return "did not come from this repository (fork or unknown origin)"
    if not source.get("id"):
        return "names no workflow run"
    return None


def run_problem(run: dict, *, run_id: object, repo_id: int) -> str | None:
    """Why this run cannot be the source of evidence at all, or None. Its conclusion is judged separately."""

    if not run_id or run.get("id") != run_id:
        return "run record does not match"
    if run.get("event") != "pull_request":
        return f"run event is {run.get('event')}, not pull_request"
    if str(run.get("path") or "").split("@")[0] != WORKFLOW_PATH:
        return "run is of another workflow"
    for key in ("repository", "head_repository"):
        if (run.get(key) or {}).get("id") != repo_id:
            return "run did not come from this repository (fork or unknown origin)"
    if run.get("status") != "completed":
        return f"run is {run.get('status')}"
    return None


def jobs_problem(jobs: Iterable[dict]) -> str | None:
    jobs = tuple(jobs)
    for name in (*REQUIRED_JOBS, *FULL_SHARD_JOBS):
        named = [job for job in jobs if job.get("name") == name]
        if len(named) != 1:
            return f"{len(named)} {name} jobs, not one"
        status, conclusion = named[0].get("status"), named[0].get("conclusion")
        if status != "completed" or conclusion != "success":
            return f"{name} is {status}/{conclusion}, not success"
    return None


def evaluate(records: Iterable[Record], *, tree: str, repo_id: int, now: datetime) -> Decision:
    """Pure policy: do these records prove that ``tree`` passed on a pull request of this repository?"""

    if not _TREE.fullmatch(tree):
        return Decision(False, "no tree hash to compare")
    passed: list[str] = []
    refused: list[str] = []
    for record in records:
        run_id = (record.artifact.get("workflow_run") or {}).get("id")
        problem = artifact_problem(record.artifact, tree=tree, repo_id=repo_id, now=now)
        problem = problem or run_problem(record.run, run_id=run_id, repo_id=repo_id)
        if problem is None and record.run.get("conclusion") in FAILED_RUN:
            return Decision(False, f"conflicting evidence: run {run_id} of this tree failed")
        if problem is None and record.run.get("conclusion") != "success":
            problem = f"run concluded {record.run.get('conclusion')}, not success"
        problem = problem or jobs_problem(record.jobs)
        if problem is None:
            passed.append(str(run_id))
        else:
            refused.append(f"run {run_id}: {problem}")
    if passed:
        return Decision(
            True, f"tree {tree} passed required, full-suite and windows in run {passed[0]}"
        )
    return Decision(False, "; ".join(refused) or f"no record that tree {tree} was tested")


def _gh(path: str, jq: str, *, paginate: bool = False) -> list[dict]:
    command = ["gh", "api", *(["--paginate"] if paginate else []), path, "--jq", jq]
    out = subprocess.run(command, capture_output=True, text=True, check=True, timeout=60).stdout
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def fetch_artifacts(repo: str, name: str) -> list[dict]:
    return _gh(
        f"repos/{repo}/actions/artifacts?name={name}&per_page=100", ".artifacts[]", paginate=True
    )


def fetch_run(repo: str, run_id: int) -> dict:
    return _gh(f"repos/{repo}/actions/runs/{int(run_id)}", ".")[0]


def fetch_jobs(repo: str, run_id: int) -> list[dict]:
    path = f"repos/{repo}/actions/runs/{int(run_id)}/jobs?filter=latest&per_page=100"
    return _gh(path, ".jobs[]", paginate=True)


def decide(
    repo: str,
    repo_id: str,
    tree: str,
    *,
    artifacts: Callable[[str, str], list[dict]] = fetch_artifacts,
    run: Callable[[str, int], dict] = fetch_run,
    jobs: Callable[[str, int], list[dict]] = fetch_jobs,
    now: datetime | None = None,
) -> Decision:
    """Fail closed: a missing input or any error obtaining the records means no reuse."""

    if not (repo and repo_id.isdigit() and _TREE.fullmatch(tree)):
        return Decision(False, "missing repository, repository id or tree hash")
    now = now or datetime.now(UTC)
    try:
        records = []
        for artifact in artifacts(repo, ARTIFACT_PREFIX + tree):
            if artifact_problem(artifact, tree=tree, repo_id=int(repo_id), now=now):
                records.append(
                    Record(artifact, {})
                )  # refused on the artifact alone; spend no API call
                continue
            run_id = artifact["workflow_run"]["id"]
            found = run(repo, run_id)
            found_jobs = tuple(jobs(repo, run_id)) if found.get("conclusion") == "success" else ()
            records.append(Record(artifact, found, found_jobs))
        return evaluate(records, tree=tree, repo_id=int(repo_id), now=now)
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        IndexError,
    ) as exc:
        return Decision(False, f"could not read the tree's evidence ({type(exc).__name__})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--repo", default="")
    parser.add_argument("--repo-id", default="")
    parser.add_argument("--tree", default="")
    parser.add_argument("--github-output", default="")
    args = parser.parse_args(argv)
    decision = decide(args.repo, args.repo_id, args.tree)
    print(json.dumps({"reuse": decision.reuse, "reason": decision.reason}))
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as handle:
            handle.write(f"reuse={str(decision.reuse).lower()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
