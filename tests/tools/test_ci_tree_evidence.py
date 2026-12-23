"""AUDIT-04: a push to main reuses pull request evidence only for the identical tree, and every doubt runs the census.

The fixture holds GitHub's own records of a real pull request run (see its ``_recorded`` note).
"""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import tree_evidence as te  # noqa: E402
import validation_plan as vp  # noqa: E402

pytestmark = pytest.mark.tool_nightly

FIXTURE = json.loads(
    (ROOT / "tests" / "fixtures" / "ci_tree_evidence.json").read_text(encoding="utf-8")
)
TREE = FIXTURE["tree"]
REPO_ID = FIXTURE["repository_id"]
RUN_ID = FIXTURE["run"]["id"]
NOW = datetime.fromisoformat(FIXTURE["artifact"]["created_at"]) + timedelta(hours=1)
WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def record(**changes) -> te.Record:
    """The recorded run, with ``artifact``/``run`` keys or one job's fields overridden."""

    artifact, run, jobs = (copy.deepcopy(FIXTURE[key]) for key in ("artifact", "run", "jobs"))
    artifact["workflow_run"].update(changes.pop("source", {}))
    artifact.update(changes.pop("artifact", {}))
    run.update(changes.pop("run", {}))
    for name, fields in changes.pop("jobs", {}).items():
        next(job for job in jobs if job["name"] == name).update(fields)
    assert not changes
    return te.Record(artifact, run, tuple(jobs))


def judge(*records: te.Record, tree: str = TREE, now: datetime = NOW) -> te.Decision:
    return te.evaluate(records, tree=tree, repo_id=REPO_ID, now=now)


def test_the_identical_tree_with_all_checks_green_is_reused() -> None:
    decision = judge(record())
    assert decision.reuse and str(RUN_ID) in decision.reason


def test_a_different_tree_runs_fully() -> None:
    assert not judge(record(), tree="0" * 40).reuse
    assert not judge(record(), tree="").reuse
    assert not judge().reuse  # no record at all


@pytest.mark.parametrize("name", ["required", "full-suite", "windows"])
@pytest.mark.parametrize(
    "conclusion", ["failure", "cancelled", "timed_out", "skipped", "neutral", None]
)
def test_a_check_that_did_not_pass_runs_fully(name: str, conclusion: str | None) -> None:
    decision = judge(record(jobs={name: {"conclusion": conclusion}}))
    assert not decision.reuse and name in decision.reason


@pytest.mark.parametrize("name", ["required", "full-suite", "windows"])
def test_a_missing_doubled_or_unfinished_check_runs_fully(name: str) -> None:
    whole = record()
    missing = te.Record(
        whole.artifact, whole.run, tuple(j for j in whole.jobs if j["name"] != name)
    )
    doubled = te.Record(
        whole.artifact, whole.run, (*whole.jobs, next(j for j in whole.jobs if j["name"] == name))
    )
    for evidence in (missing, doubled, record(jobs={name: {"status": "in_progress"}})):
        assert not judge(evidence).reuse


@pytest.mark.parametrize(
    "changes",
    [
        {"source": {"head_repository_id": 1}},
        {"source": {"repository_id": 1}},
        {"source": {"head_repository_id": None}},
        {"run": {"head_repository": {"id": 1}}},
        {"run": {"head_repository": None}},
        {"run": {"repository": {"id": 1}}},
    ],
)
def test_a_fork_or_unknown_origin_run_runs_fully(changes: dict) -> None:
    decision = judge(record(**changes))
    assert not decision.reuse and "fork" in decision.reason


@pytest.mark.parametrize(
    "changes",
    [
        {"artifact": {"expired": True}},
        {"artifact": {"expired": None}},
        {"artifact": {"created_at": None}},
        {"artifact": {"name": "validation-plan"}},
        {"source": {"id": None}},
        {"run": {"id": 1}},
        {"run": {"event": "push"}},
        {"run": {"event": "workflow_dispatch"}},
        {"run": {"path": ".github/workflows/other.yml"}},
        {"run": {"status": "in_progress", "conclusion": None}},
        {"run": {"conclusion": "cancelled"}},
    ],
)
def test_an_unusable_record_runs_fully(changes: dict) -> None:
    assert not judge(record(**changes)).reuse


def test_a_stale_record_runs_fully() -> None:
    created = datetime.fromisoformat(FIXTURE["artifact"]["created_at"])
    assert judge(record(), now=created + te.MAX_AGE).reuse
    decision = judge(record(), now=created + te.MAX_AGE + timedelta(seconds=1))
    assert not decision.reuse and "older" in decision.reason


def test_a_failed_run_of_the_same_tree_makes_the_evidence_ambiguous() -> None:
    failed = record(run={"id": 2, "conclusion": "failure"}, source={"id": 2})
    for records in ((record(), failed), (failed, record())):
        decision = judge(*records)
        assert not decision.reuse and "conflicting" in decision.reason


def test_a_superseded_or_fork_record_does_not_hide_a_green_one() -> None:
    cancelled = record(run={"id": 2, "conclusion": "cancelled"}, source={"id": 2})
    fork_failure = record(
        run={"id": 3, "conclusion": "failure", "head_repository": {"id": 1}},
        source={"id": 3, "head_repository_id": 1},
    )
    assert judge(cancelled, fork_failure, record()).reuse
    assert not judge(cancelled, fork_failure).reuse


def _decide(**overrides) -> te.Decision:
    sources = {
        "artifacts": lambda _repo, name: [FIXTURE["artifact"]]
        if name == te.ARTIFACT_PREFIX + TREE
        else [],
        "run": lambda *_: FIXTURE["run"],
        "jobs": lambda *_: FIXTURE["jobs"],
    }
    return te.decide("o/r", str(REPO_ID), TREE, now=NOW, **{**sources, **overrides})


def test_decide_reads_the_record_by_tree_name_and_fails_closed() -> None:
    assert _decide().reuse

    def boom(*_args):
        raise subprocess.CalledProcessError(1, "gh")

    def slow(*_args):
        raise subprocess.TimeoutExpired("gh", 60)

    for source in ("artifacts", "run", "jobs"):
        for failure in (boom, slow):
            decision = _decide(**{source: failure})
            assert not decision.reuse and "could not read" in decision.reason
    assert not _decide(run=lambda *_: None).reuse  # a malformed answer
    assert not _decide(artifacts=lambda *_: []).reuse
    for repo, repo_id, tree in (
        ("", "1", TREE),
        ("o/r", "", TREE),
        ("o/r", "x", TREE),
        ("o/r", "1", "HEAD"),
    ):
        assert not te.decide(repo, repo_id, tree, artifacts=boom).reuse


def test_a_refused_artifact_costs_no_further_api_call() -> None:
    def never(*_args):
        raise AssertionError("fetched")

    old = {**FIXTURE["artifact"], "expired": True}
    decision = _decide(artifacts=lambda *_: [old], run=never, jobs=never)
    assert not decision.reuse and "expired" in decision.reason


# --- the plan and the workflow ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "flag", "cheap"),
    [
        ("push", True, True),
        ("push", False, False),
        ("schedule", True, False),
        ("workflow_dispatch", True, False),
        ("pull_request", True, False),
    ],
)
def test_only_a_push_may_skip_the_census_for_a_tested_tree(
    event: str, flag: bool, cheap: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--event", event, "--files", "src/app/x.py", *(["--tree-green"] if flag else [])]
    assert vp.main(argv) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["reuse_tested_tree"] is cheap and plan["cheap_path"] is cheap
    assert (
        plan["full_census"] is True
    )  # the classification is unchanged; only what this run executes differs


def test_the_workflow_records_the_tree_on_pull_requests_and_compares_it_on_pushes() -> None:
    assert f"name: {te.ARTIFACT_PREFIX}${{{{ steps.record.outputs.tree }}}}" in WORKFLOW
    for marker, event in (("id: record", "pull_request"), ("id: tree", "push")):
        step = WORKFLOW[WORKFLOW.index(marker) :][:200]
        assert f"github.event_name == '{event}'" in step, marker
    assert WORKFLOW.count("git rev-parse 'HEAD^{tree}'") == 2
    assert (
        'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"' in WORKFLOW
    )  # the tree the other jobs check out
    assert "tools/ci/tree_evidence.py" in WORKFLOW and "--tree-green" in WORKFLOW
    for name in te.REQUIRED_JOBS:
        assert f"\n  {name}:\n" in WORKFLOW


def test_the_only_added_token_permission_is_read_only_actions() -> None:
    assert "permissions:\n  contents: read\n  checks: read\n\n" in WORKFLOW
    assert (
        "    permissions:\n      contents: read\n      checks: read\n      actions: read\n"
        in WORKFLOW
    )
    assert WORKFLOW.count("permissions:") == 2 and ": write" not in WORKFLOW


def test_every_job_that_installs_packages_caches_them_by_its_requirements_files() -> None:
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        jobs = path.read_text(encoding="utf-8").split("\njobs:", 1)[1]
        for job in re.split(r"\n(?=  [\w-]+:\n)", jobs):
            installed = re.findall(r"-r (\S+\.txt)", "".join(re.findall(r"pip install[^\n]*", job)))
            if not installed:
                continue
            assert "cache: pip" in job, f"{path.name}: {job[:40]!r}"
            keyed = job[job.index("cache-dependency-path:") :][:120]
            for requirements in installed:
                assert requirements in keyed, f"{path.name}: {requirements}"
