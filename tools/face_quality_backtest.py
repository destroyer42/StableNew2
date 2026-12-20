"""Read-only backtest of ``src.review.face_quality`` against the owner's Keep / Delete decisions (FACE-QUALITY-CHECK).

Positives: pictures whose current decision is a Delete naming ``eyes`` or ``face``. Negatives: pictures whose current
decision is a Keep. The current decision of a picture is the last disposition row for its SHA-256. Pictures are only read;
nothing is written except the markdown table. No picture is described in the output, only counted.

    python tools/face_quality_backtest.py --records <learning_records.jsonl> --out <backtest.md>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.review import face_quality as fq  # noqa: E402
from src.review.archive import mirror_target  # noqa: E402

POSITIVE_REASONS = frozenset({"eyes", "face"})
THRESHOLDS = (0.15, 0.25, 0.35, 0.50, 0.65)


def load_decisions(records: Path) -> dict[str, tuple[str, tuple[str, ...], str]]:
    """Latest disposition per picture digest: ``digest -> (disposition, reasons, image_path)``."""
    found: dict[str, tuple[str, tuple[str, ...], str]] = {}
    with records.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if '"review_tab_disposition"' not in line:
                continue
            try:
                meta = json.loads(line).get("metadata", {})
            except ValueError:
                continue
            if meta.get("source") != "review_tab_disposition":
                continue
            digest = str(meta.get("artifact_sha256") or "").lower()
            disposition = meta.get("review_disposition")
            reasons = meta.get("review_reasons")
            if not digest:
                continue
            if disposition in ("retain", "discard", "rework"):
                found[digest] = (
                    disposition,
                    tuple(str(r) for r in reasons) if isinstance(reasons, list) else (),
                    str(meta.get("image_path") or ""),
                )
            else:
                found.pop(digest, None)  # cleared / hold: no standing decision
    return found


def _locate(path: str, output_root: Path | None) -> str:
    """The picture where it is: its recorded place, else its mirror in the central discard archive."""
    if not path:
        return ""
    if Path(path).is_file():
        return path
    if output_root is not None:
        mirrored = mirror_target(path, output_root)
        if mirrored.is_file():
            return str(mirrored)
    return ""


def pick_sample(
    decisions: dict[str, tuple[str, tuple[str, ...], str]],
    max_pictures: int,
    output_root: Path | None = None,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Positives (all that exist, up to half the budget) and negatives (a fixed pseudo-random draw by digest)."""
    pos, neg = [], []
    for digest, (disposition, reasons, recorded) in sorted(decisions.items()):
        path = _locate(recorded, output_root)
        if not path or Path(path).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            continue
        if disposition == "discard" and POSITIVE_REASONS & set(reasons):
            pos.append((digest, path))
        elif disposition == "retain":
            neg.append((digest, path))
    neg.sort(key=lambda item: hashlib.sha256(b"face-quality:" + item[0].encode()).hexdigest())
    pos = pos[: max_pictures // 2]
    return pos, neg[: max_pictures - len(pos)]


def score_pictures(
    items: list[tuple[str, str]], deadline: float, pause: float
) -> tuple[list[float], int, int]:
    """Max per-face sclera score per picture (``-1`` for no assessable face). Returns scores, unreadable, unfinished."""
    scores: list[float] = []
    unreadable = 0
    for index, (_, path) in enumerate(items):
        if time.monotonic() > deadline:
            return scores, unreadable, len(items) - index
        try:
            faces = [f for f in fq.assess_path(path) if f.assessable]
        except (ValueError, OSError):
            unreadable += 1
            scores.append(-2.0)
            continue
        scores.append(max((f.scores["sclera_colour"] for f in faces), default=-1.0))
        time.sleep(pause)
    return scores, unreadable, 0


def render(
    pos: list[float], neg: list[float], unreadable: int, unfinished: int, source: str
) -> str:
    pos_ok = [s for s in pos if s >= 0]
    neg_ok = [s for s in neg if s >= 0]
    lines = [
        "# Face-quality backtest (sclera_colour)",
        "",
        f"Source: {source}. Positives = current decision is a Delete naming eyes or face; negatives = current decision is a Keep.",
        f"Pictures: {len(pos)} positive, {len(neg)} negative; with an assessable face: {len(pos_ok)} / {len(neg_ok)}; "
        f"unreadable: {unreadable}; not reached before the time limit: {unfinished}.",
        "",
        "A Delete for eyes or face is a broader defect than coloured eye whites, so recall here is not a measure of "
        "the sclera test alone. Flag rate on Keeps is the number to watch.",
        "",
        "| threshold | flagged positives (TP) | missed positives (FN) | flagged keeps (FP) | clean keeps (TN) | recall | flag rate on keeps |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in THRESHOLDS:
        tp = sum(s >= t for s in pos_ok)
        fp = sum(s >= t for s in neg_ok)
        recall = f"{tp / len(pos_ok):.0%}" if pos_ok else "n/a"
        rate = f"{fp / len(neg_ok):.1%}" if neg_ok else "n/a"
        lines.append(
            f"| {t:.2f} | {tp} | {len(pos_ok) - tp} | {fp} | {len(neg_ok) - fp} | {recall} | {rate} |"
        )
    lines += ["", f"Shipped threshold: {fq.SCLERA_FLAG_FRACTION:.2f}.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--records", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument(
        "--output-root", type=Path, default=None, help="where Discard archives pictures (_archive/)"
    )
    ap.add_argument("--max-pictures", type=int, default=300)
    ap.add_argument("--max-seconds", type=float, default=600.0)
    ap.add_argument("--pause", type=float, default=0.05)
    args = ap.parse_args(argv)
    decisions = load_decisions(args.records)
    pos_items, neg_items = pick_sample(decisions, min(args.max_pictures, 300), args.output_root)
    deadline = time.monotonic() + args.max_seconds
    pos, bad_p, left_p = score_pictures(pos_items, deadline, args.pause)
    neg, bad_n, left_n = score_pictures(neg_items, deadline, args.pause)
    text = render(pos, neg, bad_p + bad_n, left_p + left_n, f"{len(decisions)} standing decisions")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
