"""CI-MAIN-COALESCE: which runs of ``ci.yml`` wait for, replace or cancel each other."""

from __future__ import annotations

import pytest
from pathlib import Path
from types import SimpleNamespace

import yaml

pytestmark = pytest.mark.tool_nightly

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
MAIN = "refs/heads/main"


def _evaluate(text: str, github: SimpleNamespace) -> str:
    """Expand ``${{ }}`` for the few operators the block uses; ``||`` and ``==`` mean what Python's do."""

    head, *parts = str(text).split("${{")
    for part in parts:
        expression, tail = part.split("}}")
        python = expression.strip().replace("||", " or ")
        names = {"github": github, "format": lambda form, *args: form.format(*args)}
        head += str(eval(python, {"__builtins__": {}}, names)) + tail
    return head


def _run(event: str, ref: str = MAIN, pr: int | None = None) -> tuple[str, bool]:
    """(concurrency group, whether this run cancels a running one in its group)."""

    github = SimpleNamespace(
        workflow=WORKFLOW["name"],
        event_name=event,
        ref=ref,
        event=SimpleNamespace(pull_request=SimpleNamespace(number=pr)),
    )
    block = WORKFLOW["concurrency"]
    cancels = _evaluate(block["cancel-in-progress"], github)
    return _evaluate(block["group"], github), cancels == "True"


def test_pushes_to_main_share_one_group_and_never_cancel_a_running_run() -> None:
    group, cancels = _run("push")
    assert _run("push") == (group, cancels)
    assert cancels is False
    # GitHub's default keeps one waiting run per group, the newest. ``queue`` would keep them all.
    assert set(WORKFLOW["concurrency"]) == {"group", "cancel-in-progress"}


def test_scheduled_and_manual_runs_neither_replace_a_push_nor_are_replaced_by_one() -> None:
    groups = [_run(event)[0] for event in ("push", "schedule", "workflow_dispatch")]
    assert len(set(groups)) == 3
    assert not any(_run(event)[1] for event in ("schedule", "workflow_dispatch"))


def test_a_newer_head_of_a_pull_request_still_cancels_the_older_run() -> None:
    first = _run("pull_request", "refs/pull/7/merge", pr=7)
    assert first == (f"ci-{WORKFLOW['name']}-7", True)
    assert _run("pull_request", "refs/pull/8/merge", pr=8)[0] != first[0]


def test_no_job_has_its_own_concurrency_and_the_check_names_stay() -> None:
    jobs = WORKFLOW["jobs"]
    assert not [name for name, job in jobs.items() if "concurrency" in job]
    # A job with no ``name`` reports under its key.
    assert all("name" not in jobs[key] for key in ("required", "full-suite", "windows"))
