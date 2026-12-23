"""AUDIT-24A: weekly usage totals from merged pull request bodies; fixtures only, no network."""

from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import usage_ledger as ul  # noqa: E402

pytestmark = pytest.mark.tool_nightly

LINE = (
    "Claude sonnet-5-5: 42 responses, fresh input 1.2k, cache read 3.5M, cache write 100.0k, "
    "output 20.0k, reasoning 0 (in output) (tokens from host session logs; cost not reported)"
)


def body(tokens: str = LINE, model: str = "Sonnet 5.5 High", cls: str = "Standard") -> str:
    return (
        f"## Execution class\n\n{cls}\n\n## Model / usage\n\n- Sessions: claude:abcd1234\n- Model and effort: {model}\n"
        "- Repair passes and result: 0; PASS\n- Measurement window: 2026-12-18T08:00:00+00:00 to 2026-12-18T09:00:00+00:00\n"
        f"- Measured tokens: {tokens}\n"
    )


def pr(number: int, text: str, merged: str | None = "2026-12-16T10:00:00Z") -> dict:
    return {
        "number": number,
        "body": text,
        "merged_at": merged,
        "updated_at": merged or "2026-12-16T10:00:00Z",
    }


def test_a_measured_line_is_summed_across_kinds() -> None:
    rec = ul.parse_pr(body())
    assert rec["status"] == "measured"
    assert (rec["model"], rec["effort"], rec["class"]) == ("Sonnet 5.5", "high", "standard")
    assert rec["tokens"] == {
        "fresh input": 1200,
        "cache read": 3_500_000,
        "cache write": 100_000,
        "output": 20_000,
    }


def test_unavailable_missing_malformed_and_placeholder_are_counted_apart() -> None:
    assert ul.parse_pr(body("UNAVAILABLE: logs gone"))["status"] == "UNAVAILABLE"
    assert ul.parse_pr("## Summary\n\nno usage here")["status"] == "no usage section"
    assert ul.parse_pr(body("lots of tokens, trust me"))["status"] == "unreadable"
    assert (
        ul.parse_pr(body("<`python tools/usage_report.py --since <task-start> --line` output>"))[
            "status"
        ]
        == "unreadable"
    )
    assert (
        ul.parse_pr(body("fresh input 1k, cost $3"))["status"] == "unreadable"
    )  # a price is never accepted
    assert ul.parse_pr(None or "")["status"] == "no usage section"


def test_effort_and_class_fall_back_to_unknown() -> None:
    rec = ul.parse_pr(body(model="Opus", cls="Narrow / Standard / Architectural"))
    assert (rec["model"], rec["effort"], rec["class"]) == ("Opus", "unknown", "unknown")


def test_collect_filters_unmerged_old_and_pages_until_stale() -> None:
    since = dt.datetime(2026, 12, 14, tzinfo=dt.UTC)
    stale = {**pr(1, body(), "2026-12-01T00:00:00Z")}
    pages = {
        1: [
            pr(5, body()),
            pr(4, body(), None),
            pr(3, body(), "2026-12-10T00:00:00Z") | {"updated_at": "2026-12-16T00:00:00Z"},
        ],
        2: [stale],
        3: [pr(9, body())],  # never fetched
    }
    seen: list[int] = []

    def fetch(page: int) -> list[dict]:
        seen.append(page)
        return pages[page]

    records, truncated = ul.collect(since, fetch)
    assert [r["number"] for r in records] == [5]
    assert records[0]["week"] == "2026-W51" and not truncated
    assert seen == [1, 2] or seen == [1]  # stops at the first page that is not full


def test_totals_group_by_week_model_effort_class() -> None:
    since = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
    items = [
        pr(1, body()),
        pr(2, body()),
        pr(3, body(model="Opus 5.5 Medium", cls="Architectural")),
        pr(4, body("UNAVAILABLE: x")),
        pr(5, "x"),
    ]
    records, _ = ul.collect(since, lambda page: items if page == 1 else [])
    result = ul.totals(records)
    assert len(result["rows"]) == 2
    sonnet = next(r for r in result["rows"] if r["model"] == "Sonnet 5.5")
    assert sonnet["prs"] == 2 and sonnet["output"] == 40_000
    assert result["not_counted"] == {"UNAVAILABLE": [4], "no usage section": [5]}
    assert "$" not in ul.render(result)


def test_a_narrow_pr_without_tokens_is_not_measured_apart_from_unavailable() -> None:
    narrow = "\n".join(
        [
            "## Execution class",
            "",
            "Narrow",
            "",
            "## Model / usage",
            "",
            "- Sessions: claude:a",
            "- Model and effort: Sonnet 5.5 High",
        ]
    )
    assert ul.parse_pr(narrow)["status"] == "not measured (Narrow)"
    assert ul.parse_pr(body("N/A", cls="Narrow"))["status"] == "not measured (Narrow)"
    assert ul.parse_pr(body("N/A", cls="Standard"))["status"] == "unreadable"
    assert ul.parse_pr(body("UNAVAILABLE: x", cls="Narrow"))["status"] == "UNAVAILABLE"
    assert ul.parse_pr(body(cls="Narrow"))["status"] == "measured"
    records = [{**ul.parse_pr(narrow), "number": 7}]
    assert ul.totals(records)["not_counted"] == {"not measured (Narrow)": [7]}


def test_workflow_is_read_only_pinned_and_not_a_required_check() -> None:
    text = (ROOT / ".github/workflows/usage_ledger.yml").read_text(encoding="utf-8")
    assert "timeout-minutes:" in text and "schedule:" in text and "workflow_dispatch:" in text
    assert "contents: read" in text and "pull-requests: read" in text and ": write" not in text
    assert "persist-credentials: false" in text
    assert "pull_request" not in text.replace("pull-requests", "")
    for ref in re.findall(r"uses: (\S+)", text):
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", ref)
    assert "usage_ledger.yml" not in (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
