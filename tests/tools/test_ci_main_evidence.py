"""CI-MAIN-GAP: a push to main is classified against the last main commit that was really tested, never just the previous one.

The fixture holds GitHub's own records of real pushes to main (see its ``_recorded`` note). The reuse marker step is added here
where a case needs it, because it did not exist when the records were taken.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import main_evidence as me  # noqa: E402
import validation_plan as vp  # noqa: E402

pytestmark = pytest.mark.tool_nightly

FIXTURE = json.loads(
    (ROOT / "tests" / "fixtures" / "ci_main_evidence.json").read_text(encoding="utf-8")
)
REPO_ID = FIXTURE["repository_id"]
WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def case(name: str) -> tuple[dict, list[dict]]:
    recorded = copy.deepcopy(FIXTURE["cases"][name])
    return recorded["run"], recorded["jobs"]


def marked(jobs: list[dict], conclusion: str = "success") -> list[dict]:
    required = next(job for job in jobs if job["name"] == "required")
    required["steps"].append({"name": me.REUSE_STEP, "conclusion": conclusion})
    return jobs


def history(*entries: tuple[str, str | None]) -> tuple[list[str], list[dict], dict[int, list]]:
    """Commits newest first, each with the recorded case of its run (None: no run), under made-up hashes and run ids."""

    commits, runs, jobs = [], [], {}
    for number, (sha, name) in enumerate(entries, start=1):
        commits.append(sha)
        if name is None:
            continue
        run, found = case("reused_before_the_marker" if name == "reused" else name)
        run.update(id=number, head_sha=sha)
        runs.append(run)
        jobs[number] = marked(found) if name == "reused" else found
    return commits, runs, jobs


def judge(*entries: tuple[str, str | None]) -> me.Decision:
    commits, runs, jobs = history(*entries)
    return me.evaluate(commits, runs, jobs.__getitem__, repo_id=REPO_ID)


def test_the_recorded_job_records_are_read_as_what_happened() -> None:
    assert me.job_evidence(case("suites_ran")[1]) == "its suites ran and passed"
    for name in ("docs_only", "reused_before_the_marker", "cancelled", "failed"):
        assert me.job_evidence(case(name)[1]) is None, name
    assert case("cancelled")[1] == []  # a run cancelled while pending never gets a job


def test_only_the_marker_step_tells_a_reused_tree_from_a_docs_only_run() -> None:
    assert me.job_evidence(marked(case("reused_before_the_marker")[1])) is not None
    assert me.job_evidence(marked(case("docs_only")[1], "skipped")) is None
    assert me.job_evidence(marked(case("failed")[1])) is None  # required did not pass


def test_a_skipped_or_missing_or_doubled_suite_job_is_no_evidence() -> None:
    for name in ("full-suite", "windows"):
        jobs = case("suites_ran")[1]
        job = next(job for job in jobs if job["name"] == name)
        job["conclusion"] = "skipped"
        assert me.job_evidence(marked(jobs)) is None, name  # one skipped, one passed
        assert me.job_evidence([j for j in jobs if j["name"] != name]) is None
        assert me.job_evidence([*case("suites_ran")[1], copy.deepcopy(job)]) is None


@pytest.mark.parametrize("name", ["suites_ran", "reused"])
def test_the_previous_tested_commit_is_used(name: str) -> None:
    decision = judge(("a1", name), ("b2", "suites_ran"))
    assert decision.sha == "a1" and "a1" in decision.reason and "run 1" in decision.reason


@pytest.mark.parametrize("name", ["cancelled", "failed", "docs_only", "reused_before_the_marker"])
def test_an_untested_commit_is_passed_over(name: str) -> None:
    decision = judge(("a1", name), ("b2", "suites_ran"))
    assert decision.sha == "b2" and "a1" in decision.reason


def test_several_cancelled_in_a_row_and_a_commit_without_a_run_are_passed_over() -> None:
    decision = judge(
        ("a1", "cancelled"),
        ("b2", "cancelled"),
        ("c3", None),
        ("d4", "docs_only"),
        ("e5", "reused"),
        ("f6", "suites_ran"),
    )
    assert decision.sha == "e5"


def test_reused_markers_without_a_real_full_run_in_the_search_window_are_not_evidence() -> None:
    decision = judge(("a1", "reused"), ("b2", "docs_only"))
    assert not decision.sha and not decision.reuse_allowed


def test_no_evidence_or_evidence_beyond_the_search_limit_names_no_commit() -> None:
    assert not judge().sha
    assert not judge(("a1", "docs_only"), ("b2", "cancelled")).sha
    old = [(f"c{n}", "docs_only") for n in range(me.SEARCH_LIMIT)]
    assert judge(*old[:-1], ("z9", "suites_ran")).sha == "z9"
    assert not judge(*old, ("z9", "suites_ran")).sha


@pytest.mark.parametrize(
    "change",
    [
        {"event": "pull_request"},
        {"head_branch": "claude/other"},
        {"path": ".github/workflows/other.yml"},
        {"conclusion": "cancelled"},
        {"status": "in_progress", "conclusion": None},
        {"repository": {"id": 1}},
        {"head_repository": {"id": 1}},
        {"id": None},
    ],
)
def test_a_run_that_is_not_a_successful_main_run_of_this_repository_does_not_count(
    change: dict,
) -> None:
    run = case("suites_ran")[0]
    assert me.run_counts(run, repo_id=REPO_ID)
    run.update(change)
    assert not me.run_counts(run, repo_id=REPO_ID)


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_a_scheduled_or_manual_census_of_main_counts(event: str) -> None:
    run = case("suites_ran")[0]
    run["event"] = event
    assert me.run_counts(run, repo_id=REPO_ID)


def decide(commits: list[str], runs: list[dict], jobs: dict[int, list]) -> me.Decision:
    return me.decide(
        "owner/repo",
        str(REPO_ID),
        "h" * 40,
        commits=lambda head: commits,
        runs=lambda repo: runs,
        jobs=lambda repo, run_id: jobs[run_id],
    )


@pytest.mark.parametrize(
    "error",
    [OSError("no gh"), subprocess.CalledProcessError(1, "gh"), ValueError("not JSON")],
)
@pytest.mark.parametrize("broken", ["commits", "runs", "jobs"])
def test_any_lookup_error_runs_the_full_tests(broken: str, error: Exception) -> None:
    commits, runs, jobs = history(("a1", "suites_ran"))

    def fail(*_args: object) -> list:
        raise error

    lookups = {"commits": lambda head: commits, "runs": lambda repo: runs}
    lookups["jobs"] = lambda repo, run_id: jobs[run_id]
    lookups[broken] = fail
    decision = me.decide("owner/repo", str(REPO_ID), "h" * 40, **lookups)
    assert not decision.sha and type(error).__name__ in decision.reason


def test_a_missing_input_runs_the_full_tests() -> None:
    assert not me.decide("", "1", "h").sha
    assert not me.decide("o/r", "", "h").sha
    assert not me.decide("o/r", "1", "").sha
    assert decide(*history(("a1", "suites_ran"))).sha == "a1"


@pytest.mark.parametrize("same_commit", [False, True])
@pytest.mark.parametrize("event", ["push", "schedule", "workflow_dispatch"])
def test_reuse_cannot_mask_a_red_full_run_even_on_an_earlier_ancestor(
    same_commit: bool, event: str
) -> None:
    commits, runs, jobs = history(("new", "reused"), ("old", "suites_ran"))
    # Chronology is explicit: a failed full run, then a later green reuse run.
    failed = copy.deepcopy(runs[1])
    failed.update(
        id=10, event=event, head_sha="new" if same_commit else "old", conclusion="failure"
    )
    jobs[10] = copy.deepcopy(jobs[2])
    next(job for job in jobs[10] if job["name"] == "full-suite")["conclusion"] = "failure"
    reused = copy.deepcopy(runs[0])
    reused["id"] = 20
    jobs[20] = jobs[1]
    decision = me.evaluate(commits, [*runs, failed, reused], jobs.__getitem__, repo_id=REPO_ID)
    assert not decision.sha and not decision.reuse_allowed
    assert "10" in decision.reason and "cannot replace" in decision.reason

    # A real successful full rerun, rather than another reuse, clears the failure.
    passed = copy.deepcopy(failed)
    passed.update(id=30, conclusion="success")
    jobs[30] = copy.deepcopy(jobs[2])
    decision = me.evaluate(commits, [failed, reused, passed], jobs.__getitem__, repo_id=REPO_ID)
    assert decision.sha and decision.reuse_allowed


def test_a_failed_full_run_at_the_current_head_also_vetoes_tree_reuse() -> None:
    commits, runs, jobs = history(("head", "suites_ran"))
    runs[0]["conclusion"] = "failure"
    next(job for job in jobs[1] if job["name"] == "full-suite")["conclusion"] = "failure"
    decision = me.decide(
        "owner/repo",
        str(REPO_ID),
        "head",
        commits=lambda _: [],
        runs=lambda _: runs,
        jobs=lambda _, run_id: jobs[run_id],
    )
    assert not decision.sha and not decision.reuse_allowed


def test_a_green_full_rerun_of_old_code_does_not_clear_a_failure_on_newer_code() -> None:
    commits, runs, jobs = history(("new", "suites_ran"), ("old", "suites_ran"))
    runs[0]["conclusion"] = "failure"
    next(job for job in jobs[1] if job["name"] == "full-suite")["conclusion"] = "failure"
    decision = me.evaluate(commits, runs, jobs.__getitem__, repo_id=REPO_ID)
    assert not decision.sha and not decision.reuse_allowed
    assert "does not cover" in decision.reason

    # A passing descendant can clear its failed ancestor, with proven ancestry.
    runs[1]["head_sha"] = "descendant"
    decision = me.evaluate(
        ["descendant", *commits],
        runs,
        jobs.__getitem__,
        repo_id=REPO_ID,
        covers=lambda failed, passed: (failed, passed) == ("new", "descendant"),
    )
    assert decision.sha == "descendant" and decision.reuse_allowed


def test_main_run_lookup_includes_failures_and_api_errors_veto_tree_reuse(monkeypatch) -> None:
    paths = []
    monkeypatch.setattr(me, "_gh", lambda path, _: paths.append(path) or [])
    me.fetch_runs("owner/repo")
    assert "status=success" not in paths[0]
    decision = me.decide(
        "owner/repo",
        str(REPO_ID),
        "head",
        commits=lambda _: [],
        runs=lambda _: (_ for _ in ()).throw(OSError()),
    )
    assert not decision.sha and not decision.reuse_allowed


def git(root: Path, *args: str) -> str:
    command = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args]
    return subprocess.run(
        command, cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()


def commit(root: Path, path: str, when: str) -> str:
    (root / path).write_text(when, encoding="utf-8")
    git(root, "add", path)
    git(root, "commit", "-m", path, f"--date=2026-01-01T{when}")
    return git(root, "rev-parse", "HEAD")


def test_a_merge_whose_first_parent_is_not_the_previous_main_commit_is_searched_on_both_sides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 2026-12-13 shape: a local commit merged main in, so the previous main tip is the second parent."""

    def at(when: str) -> None:
        monkeypatch.setenv("GIT_COMMITTER_DATE", f"2026-01-01T{when}")

    git(tmp_path, "init", "-q", "-b", "main")
    at("10:00:00")
    base = commit(tmp_path, "base.py", "10:00:00")
    git(tmp_path, "checkout", "-q", "-b", "local")
    at("12:00:00")
    local = commit(tmp_path, "local.py", "12:00:00")
    git(tmp_path, "checkout", "-q", "main")
    at("11:00:00")
    tip = commit(tmp_path, "tip.py", "11:00:00")
    git(tmp_path, "checkout", "-q", "local")
    at("13:00:00")
    git(tmp_path, "merge", "-q", "--no-ff", "main", "-m", "merge")
    head = git(tmp_path, "rev-parse", "HEAD")

    assert git(tmp_path, "rev-parse", "HEAD^") == local  # the first parent was never main
    assert me.earlier_commits(head, tmp_path) == [local, tip, base]
    assert me.is_ancestor(tip, head, tmp_path) and me.is_ancestor(local, head, tmp_path)
    assert not me.is_ancestor(head, tip, tmp_path)


def test_a_docs_only_push_is_cheap_only_over_the_commit_the_lookup_names(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    deltas = {"tested": ["docs/a.md"], "older": ["docs/a.md", "src/a.py"]}
    monkeypatch.setattr(vp, "changed_files_direct", lambda before, head: deltas[before])
    for before, cheap in (("tested", True), ("older", False), ("", False)):
        assert vp.main(["--event", "push", "--before", before, "--head", "h"]) == 0
        assert json.loads(capsys.readouterr().out)["cheap_path"] is cheap, before


def test_the_workflow_classifies_a_push_against_the_lookup_and_records_reuse() -> None:
    lookup = WORKFLOW[WORKFLOW.index("id: main") :][:400]
    assert "github.event_name == 'push'" in lookup and "tools/ci/main_evidence.py" in lookup
    assert "TESTED_SHA: ${{ steps.main.outputs.tested }}" in WORKFLOW
    assert 'args+=(--before "$TESTED_SHA" --head "$PUSH_SHA")' in WORKFLOW
    assert "MAIN_REUSE_ALLOWED: ${{ steps.main.outputs.reuse_allowed }}" in WORKFLOW
    assert '[ "$TREE_GREEN" = "true" ] && [ "$MAIN_REUSE_ALLOWED" = "true" ]' in WORKFLOW
    marker = WORKFLOW[WORKFLOW.index(f"- name: {me.REUSE_STEP}\n") :][:200]
    assert "if: steps.plan.outputs.reuse_tested_tree == 'true'" in marker
