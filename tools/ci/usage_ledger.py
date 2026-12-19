"""Weekly token totals from the "Model / usage" section of merged pull requests (AUDIT-24A, recommendation 24).

Reads merged pull request bodies through the GitHub REST API (the usage line is not in squash commit messages), parses
the section with ``tools/ci/check_pr_evidence.py``'s own parser (one schema), and totals the tokens recorded there by
ISO week, model, effort and execution class. Pull requests whose measured tokens are UNAVAILABLE, missing or unreadable
are counted apart, never estimated; a Narrow one that left the optional tokens out is "not measured (Narrow)", also apart. Tokens only: no price is computed or accepted.

The numbers in a PR line are the rounded ones ``tools/usage_report.py --line`` prints (``12.3k``, ``4.5M``), so totals are
approximate to about 0.1 of the printed unit per figure.

Standard library only; read-only. The token comes from ``GITHUB_TOKEN`` and is never printed.

    python tools/ci/usage_ledger.py --repo destroyer42/StableNew2 --since 2026-12-01
    python tools/ci/usage_ledger.py --repo ... --since 2026-12-01 --json out.json --summary "$GITHUB_STEP_SUMMARY"
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_pr_evidence as cpe  # noqa: E402

API = "https://api.github.com"
MAX_PAGES = (
    50  # 5,000 pull requests; a window that needs more is reported as truncated, not silently cut
)
PER_PAGE = 100
TOKEN_KINDS = ("fresh input", "cache read", "cache write", "output")
STATUS_MEASURED = "measured"
STATUS_UNAVAILABLE = "UNAVAILABLE"
STATUS_NOT_MEASURED = (
    "not measured (Narrow)"  # a Narrow package that left the optional token field out
)
STATUS_MISSING = "no usage section"
STATUS_UNREADABLE = "unreadable"
_EFFORTS = ("xhigh", "max", "high", "medium", "low")
_EFFORT = re.compile(r"\b(" + "|".join(_EFFORTS) + r")\b", re.IGNORECASE)
_AMOUNT = re.compile(r"\b(fresh input|cache read|cache write|output)\s+(\d+(?:\.\d+)?)([kMB]?)\b")
_MULTIPLIER = {"": 1, "k": 1_000, "M": 1_000_000, "B": 1_000_000_000}


def parse_tokens(text: str) -> dict[str, int] | None:
    """Sum the four token kinds in a ``usage_report.py --line`` value across hosts/models. None if none are found."""

    totals = dict.fromkeys(TOKEN_KINDS, 0)
    found = False
    for kind, number, suffix in _AMOUNT.findall(text.replace("`", "")):
        totals[kind] += round(float(number) * _MULTIPLIER[suffix])
        found = True
    return totals if found else None


def parse_model_effort(value: str) -> tuple[str, str]:
    text = cpe._plain(value)
    effort = _EFFORT.search(text)
    if not effort:
        return (text or "unknown", "unknown")
    model = (text[: effort.start()] + text[effort.end() :]).strip(" ,;:-+/()")
    return (re.sub(r"\s+", " ", model) or "unknown", effort.group(1).lower())


def parse_class(sections: dict[str, list[str]]) -> str:
    text = "\n".join(sections.get("execution class", []))
    found = {m.lower() for m in cpe._CLASS.findall(text)}
    if (
        len(found) == 1
    ):  # the template's "Narrow / Standard / Architectural" placeholder names all three
        return found.pop()
    return "unknown"


def parse_pr(body: str) -> dict[str, Any]:
    """One PR body -> model, effort, class, status and (when measured) token counts."""

    sections, _ = cpe.split_sections(body or "")
    lines = sections.get(cpe.USAGE_SECTION.lower())
    cls = parse_class(sections)
    if lines is None:
        return {
            "status": STATUS_MISSING,
            "model": "unknown",
            "effort": "unknown",
            "class": cls,
            "tokens": None,
        }
    values, _ = cpe._fields(lines, tuple(label for label, _ in cpe.USAGE_FIELDS))
    model, effort = parse_model_effort(values.get("Model and effort", ""))
    raw = values.get("Measured tokens", "")
    if cpe._plain(raw).upper().startswith("UNAVAILABLE"):
        status, tokens = STATUS_UNAVAILABLE, None
    elif cls == "narrow" and (
        cpe._not_measured(raw or None)
        or cpe._is_placeholder(raw, dict(cpe.USAGE_FIELDS)["Measured tokens"])
    ):
        status, tokens = STATUS_NOT_MEASURED, None
    elif any(token in raw for token in cpe.PLACEHOLDER_TOKENS) or cpe._COST.search(raw):
        status, tokens = STATUS_UNREADABLE, None
    else:
        tokens = parse_tokens(raw)
        status = STATUS_MEASURED if tokens else STATUS_UNREADABLE
    return {"status": status, "model": model, "effort": effort, "class": cls, "tokens": tokens}


def iso_week(moment: dt.datetime) -> str:
    year, week, _ = moment.isocalendar()
    return f"{year}-W{week:02d}"


def _parse_time(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def fetch_pages(repo: str, token: str | None, page: int) -> list[dict[str, Any]]:
    url = f"{API}/repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page={PER_PAGE}&page={page}"
    request = urllib.request.Request(  # noqa: S310 - fixed https API host
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "stablenew-usage-ledger",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        payload = json.load(response)
    if not isinstance(payload, list):
        raise ValueError("unexpected GitHub response")
    return payload


def collect(
    since: dt.datetime,
    fetch: Callable[[int], list[dict[str, Any]]],
    until: dt.datetime | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Merged PRs with merged_at in [since, until). Returns (records, truncated).

    Closed PRs come newest-updated first; a merged PR is updated no earlier than its merge, so paging stops at the first
    PR last updated before ``since``.
    """

    records: list[dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        batch = fetch(page)
        if not batch:
            return records, False
        done = False
        for pr in batch:
            if _parse_time(pr["updated_at"]) < since:
                done = True
                continue
            merged = pr.get("merged_at")
            if not merged:
                continue
            merged_at = _parse_time(merged)
            if merged_at < since or (until is not None and merged_at >= until):
                continue
            record = parse_pr(pr.get("body") or "")
            record.update(number=pr["number"], week=iso_week(merged_at), merged_at=merged)
            records.append(record)
        if done or len(batch) < PER_PAGE:
            return records, False
    return records, True


def totals(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows: dict[tuple[str, str, str, str], dict[str, int]] = defaultdict(
        lambda: {"prs": 0, **dict.fromkeys(TOKEN_KINDS, 0)}
    )
    apart: dict[str, list[int]] = defaultdict(list)
    for record in sorted(records, key=lambda r: r["number"]):
        if record["status"] != STATUS_MEASURED:
            apart[record["status"]].append(record["number"])
            continue
        row = rows[(record["week"], record["model"], record["effort"], record["class"])]
        row["prs"] += 1
        for kind in TOKEN_KINDS:
            row[kind] += record["tokens"][kind]
    return {
        "rows": [
            {"week": w, "model": m, "effort": e, "class": c, **vals}
            for (w, m, e, c), vals in sorted(rows.items())
        ],
        "not_counted": dict(sorted(apart.items())),
    }


def render(result: dict[str, Any], *, truncated: bool = False) -> str:
    out = [
        "| week | model | effort | class | PRs | fresh input | cache read | cache write | output |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in result["rows"]:
        out.append(
            f"| {row['week']} | {row['model']} | {row['effort']} | {row['class']} | {row['prs']} | "
            + " | ".join(f"{row[k]:,}" for k in TOKEN_KINDS)
            + " |"
        )
    if not result["rows"]:
        out.append("| (no measured pull requests in the window) |  |  |  |  |  |  |  |  |")
    out.append("")
    for status, numbers in result["not_counted"].items():
        out.append(
            f"{status}, counted apart ({len(numbers)}): " + ", ".join(f"#{n}" for n in numbers)
        )
    out.append(
        "Tokens only, approximate (PR lines print rounded k/M/B figures); nothing estimated, no price computed."
    )
    if truncated:
        out.append(f"WARNING: stopped after {MAX_PAGES} pages; the window is incomplete.")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--since", required=True, help="ISO 8601 date or time (no zone = UTC)")
    parser.add_argument("--until", help="exclusive end, same format (default: now)")
    parser.add_argument("--json", dest="json_path", help="write the totals as JSON to this file")
    parser.add_argument("--summary", help="append the table to this file (the job summary)")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        print("error: --repo must be owner/name", file=sys.stderr)
        return 2

    def moment(text: str) -> dt.datetime:
        value = _parse_time(text)
        return value if value.tzinfo else value.replace(tzinfo=dt.UTC)

    try:
        since = moment(args.since)
        until = moment(args.until) if args.until else None
    except ValueError:
        print("error: --since/--until must be ISO 8601", file=sys.stderr)
        return 2
    token = os.environ.get("GITHUB_TOKEN") or None
    try:
        records, truncated = collect(since, lambda page: fetch_pages(args.repo, token, page), until)
    except (urllib.error.URLError, ValueError, OSError) as exc:
        print(f"error: could not read pull requests ({type(exc).__name__})", file=sys.stderr)
        return 2
    result = totals(records)
    result.update(since=since.isoformat(), pull_requests_seen=len(records), truncated=truncated)
    text = render(result, truncated=truncated)
    print(text)
    if args.json_path:
        Path(args.json_path).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as handle:
            handle.write("## Weekly usage totals\n\n" + text + "\n")
    return 1 if truncated else 0


if __name__ == "__main__":
    raise SystemExit(main())
