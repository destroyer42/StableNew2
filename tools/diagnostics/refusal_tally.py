"""LIM-PROC: tally why jobs were refused, from the application's own structured logs (read-only).

``docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md`` section 7 asks for a small command that counts
refusal reasons and puts a limit refused three or more times on the next planning list. This is that command.

Where the refusals are (audit section 3): ``logs/stablenew.log.jsonl`` and its rotated segments, one JSON object per line.

* ``Preview build timing`` (logger ``...pipeline_controller``, level WARNING) with an ``error`` field: a refused Preview
  build. Each press of Preview on a refused draft counts again. The same refusal is also logged as
  ``Failed to build preview jobs`` with a traceback; that line is not counted a second time.
* ``[batch] ... did not compile: <reason>``: a batch arm the model profile refused.
* ``Runtime admission refused before <stage>: <word>``: a runtime hold (for example a device-loss quarantine). It is
  listed, but it is a safety hold, never a planning candidate.
* ``Review gateway answered a phone <kind> (<step>, refused)``: a phone request or record the PC refused, counted apart,
  by the closed reason code the line now carries (``reason=<code>, detail=<code>``; PHONE-REFUSAL-REASON). Lines
  written before that carry none and are counted as ``not_logged``.

A profile refusal reads ``<profile name> cannot run this work: reason; reason``. Each reason becomes a reason code
(``size_conflicts_with_fixed``, ``adetailer_unsupported``, ...) by the patterns in ``REASON_PATTERNS``. The report holds
reason codes, profile display names and counts only: no prompt text, no file path, no job id. A reason that matches no
pattern is counted as ``unclassified`` and its text is dropped.

    python -m tools.diagnostics.refusal_tally [--logs-dir DIR] [--out FILE] [--threshold 3]

It opens the log files for reading, starts nothing and contacts no backend. ``--out`` writes the report to a file.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LOGS = ROOT / "logs"
LOG_GLOB = "stablenew.log.jsonl*"
DEFAULT_THRESHOLD = 3
UNLABELLED = "unlabelled"
UNCLASSIFIED = "unclassified"
#: A phone refusal line written before it named its reason.
NOT_LOGGED = "not_logged"
#: What the PC wrote: the kind of record, its step and the closed codes. Anything else is not counted by name.
_PHONE_LINE = re.compile(
    r"answered a phone (?P<what>action request|control request|admin request|decision|record) "
    r"\((?P<step>prepare|confirm|queue|other|record), refused\)"
)
_PHONE_CODES = re.compile(
    r"\breason=(?P<reason>[a-z][a-z_]{0,39}), detail=(?P<detail>[a-z][a-z_]{0,39})"
)
#: Reason-code prefixes of holds that protect the machine; counted, never offered as a limit to reopen.
HOLD_PREFIXES = ("runtime_admission_refused",)
_SEPARATOR = " cannot run this work: "
_LABEL_OK = re.compile(r"^[A-Za-z0-9 .()+/_-]{1,70}$")
_KEY = r"[a-z][a-z_]{0,39}"

#: Ordered ``(pattern, code template)``; the template may use the pattern's named group ``key``. Matched against the
#: reason with digits replaced by ``N``, case-insensitively. Add a pattern here when a new refusal shows up as
#: ``unclassified``.
REASON_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), code)
    for pattern, code in (
        (r"^(width|height) N conflicts with fixed N", "size_conflicts_with_fixed"),
        (r"^size NxN is not one of the supported sizes", "size_not_in_supported_sizes"),
        (rf"^(?P<key>{_KEY}) N(\.N)? conflicts with fixed", "{key}_conflicts_with_fixed"),
        (
            r"^(?:a )?negative prompt is (?:not supported|unsupported)",
            "negative_prompt_unsupported",
        ),
        (r"^use a natural-language positive prompt", "prompt_syntax_unsupported"),
        (rf"^(?P<key>{_KEY}) is (?:not supported|unsupported)", "{key}_unsupported"),
        (r"^variation seeds are unsupported", "variation_seeds_unsupported"),
        (
            rf"^(?P<key>{_KEY}(?: {_KEY}){{0,2}}) (?:are|is) (?:not supported|unsupported)",
            "{key}_unsupported",
        ),
        (r"preflight cancelled, expired or source changed", "preflight_expired"),
        (r"^conflicting checkpoint", "conflicting_checkpoint"),
        (r"^conflicting (?:vae|additional modules)", "conflicting_module"),
        (r"^seed must be an integer", "seed_out_of_range"),
        (
            r"^runtime admission refused before [a-z0-9_]+: (?P<key>[a-z_]{1,30})\b",
            "runtime_admission_refused_{key}",
        ),
    )
)


def normalize(text: str) -> str:
    """Digits become ``N`` and runs of space collapse: what a reason looks like without its numbers."""

    return re.sub(r"\s+", " ", re.sub(r"\d+", "N", text)).strip()


def reason_code(reason: str) -> str:
    """The reason code of one refusal reason, or ``unclassified`` (the text is then dropped)."""

    flat = normalize(reason)
    for pattern, template in REASON_PATTERNS:
        match = pattern.search(flat)
        if match:
            key = (match.groupdict().get("key") or "").lower().replace(" ", "_")
            return template.format(key=key)
    return UNCLASSIFIED


def split_refusal(text: str) -> tuple[str, list[str]]:
    """Profile display name and the reasons of one refusal text (the name is ``unlabelled`` when it is not a name)."""

    if _SEPARATOR in text:
        label, rest = text.split(_SEPARATOR, 1)
        label = label.strip()
        reasons = [part.strip() for part in rest.split(";") if part.strip()]
        return (label if _LABEL_OK.match(label) else UNLABELLED), reasons
    return UNLABELLED, [text.strip()]


@dataclass(slots=True)
class Tally:
    """Counts of refusals by source and by (profile, reason code)."""

    events: Counter[str] = field(default_factory=Counter)
    reasons: Counter[tuple[str, str, str]] = field(
        default_factory=Counter
    )  # (source, profile, code)
    normalized: dict[tuple[str, str], set[str]] = field(
        default_factory=dict
    )  # (profile, code) -> shapes seen
    phone_refusals: int = 0
    phone_reasons: Counter[tuple[str, str, str, str]] = field(
        default_factory=Counter
    )  # (record kind, step, reason code, detail code)
    unclassified_events: int = 0
    first_day: str = ""
    last_day: str = ""
    files: list[tuple[str, int]] = field(default_factory=list)

    def add(self, source: str, text: str, day: str) -> None:
        label, reasons = split_refusal(text)
        self.events[source] += 1
        self._see(day)
        seen: set[str] = set()
        for reason in reasons:
            code = reason_code(reason)
            if code in seen:
                continue
            seen.add(code)
            self.reasons[(source, label, code)] += 1
            self.normalized.setdefault((label, code), set()).add(
                normalize(reason)[:160] if code != UNCLASSIFIED else ""
            )
        if UNCLASSIFIED in seen:
            self.unclassified_events += 1

    def add_phone(self, message: str, day: str) -> None:
        """One refused phone answer: the closed codes it names, or ``not_logged`` (an older line)."""

        line = _PHONE_LINE.search(message)
        if line is None:
            return
        self.phone_refusals += 1
        self._see(day)
        codes = _PHONE_CODES.search(message)
        reason, detail = (codes[1], codes[2]) if codes else (NOT_LOGGED, "none")
        self.phone_reasons[(line["what"], line["step"], reason, detail)] += 1

    def _see(self, day: str) -> None:
        if day:
            self.first_day = min(self.first_day or day, day)
            self.last_day = max(self.last_day, day)


def _events(lines: Iterable[str]) -> Iterator[tuple[str, str, str]]:
    """``(source, refusal text, day)`` for every refusal line; the other lines are skipped before they are parsed."""

    for line in lines:
        if not (
            "Preview build timing" in line
            or "did not compile:" in line
            or "Runtime admission refused" in line
            or ", refused)" in line
        ):
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        message = str(record.get("message") or "")
        day = str(record.get("ts") or "")[:10]
        logger = str(record.get("logger") or "")
        if (
            message == "Preview build timing"
            and logger.endswith("pipeline_controller")
            and record.get("error")
        ):
            yield "preview", str(record["error"]), day
        elif "did not compile:" in message:
            yield "batch", message.split("did not compile:", 1)[1].strip(), day
        elif "Runtime admission refused before" in message:
            tail = message[message.index("Runtime admission refused before") :]
            yield "runtime", tail, day
        elif ", refused)" in message and logger.endswith("review_gateway_sync"):
            yield "phone", message, day


def read_logs(logs_dir: Path) -> Tally:
    """Tally every refusal in the segments of ``logs_dir`` (read-only)."""

    tally = Tally()
    for path in sorted(logs_dir.glob(LOG_GLOB)):
        count = 0
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for source, text, day in _events(handle):
                count += 1
                if source == "phone":
                    tally.add_phone(text, day)
                else:
                    tally.add(source, text, day)
        tally.files.append((path.name, count))
    return tally


def candidates(tally: Tally, threshold: int = DEFAULT_THRESHOLD) -> list[tuple[str, str, int]]:
    """``(profile, reason code, count)`` for each limit refused at least ``threshold`` times, most refused first.

    Holds that protect the machine are left out, and so is ``unclassified`` (there is no limit to name yet).
    """

    totals: Counter[tuple[str, str]] = Counter()
    for (_, label, code), count in tally.reasons.items():
        if code == UNCLASSIFIED or code.startswith(HOLD_PREFIXES):
            continue
        totals[(label, code)] += count
    rows = [(label, code, count) for (label, code), count in totals.items() if count >= threshold]
    return sorted(rows, key=lambda row: (-row[2], row[0], row[1]))


def linked_limits(
    label: str, code: str, shapes: Iterable[str], records: Iterable[object]
) -> list[str]:
    """Labels of the limit records whose ``log_match`` names this profile and one of these reason shapes."""

    found: list[str] = []
    for record in records:
        match = getattr(record, "log_match", None)
        if not match or str(match.get("profile_label", "")) not in label:
            continue
        pattern = re.compile(str(match.get("reason", "")))
        if any(pattern.search(shape) for shape in shapes):
            found.append(getattr(record, "label", "?"))
    return found


def render(tally: Tally, logs_dir: Path, threshold: int, records: Iterable[object] = ()) -> str:
    """The report: reason codes, profile names and counts only."""

    records = list(records)
    lines = [
        "Refusal tally (read-only; reason codes and counts only, no prompt text)",
        f"Logs: {logs_dir.name}/ ({len(tally.files)} segment(s))",
    ]
    lines += [f"  {name}: {count} refusal line(s)" for name, count in tally.files]
    window = f"{tally.first_day} to {tally.last_day}" if tally.first_day else "none"
    lines += [
        f"Days with a counted refusal: {window}",
        "Refusal events: "
        + ", ".join(
            f"{source} {tally.events[source]}" for source in ("preview", "batch", "runtime")
        )
        + f"; phone requests refused {tally.phone_refusals}",
        "Each press of Preview on a refused draft counts again; a refusal with several reasons counts once per reason.",
        "A log line names the profile, not its version: a limit opened since may still appear, with the record that now covers it.",
        "",
        "Reasons (count, source, profile, reason code):",
    ]
    rows = sorted(tally.reasons.items(), key=lambda item: (-item[1], item[0]))
    if not rows:
        lines.append("  none")
    for (source, label, code), count in rows:
        linked = linked_limits(label, code, tally.normalized.get((label, code), ()), records)
        suffix = f"  [records: {', '.join(linked)}]" if linked else ""
        lines.append(f"  {count:>5}  {source:<8} {label}  {code}{suffix}")
    lines += [
        "",
        "Phone requests refused (count, record, step, reason code, detail code; not_logged: an older log line):",
    ]
    phone = sorted(tally.phone_reasons.items(), key=lambda item: (-item[1], item[0]))
    for (what, step, reason, detail), count in phone:
        lines.append(f"  {count:>5}  {what:<15} {step:<8} {reason}  {detail}")
    if not phone:
        lines.append("  none")
    lines += ["", f"Planning candidates (a limit refused {threshold} or more times):"]
    picked = candidates(tally, threshold)
    if not picked:
        lines.append("  none")
    for label, code, count in picked:
        shapes = tally.normalized.get((label, code), ())
        linked = linked_limits(label, code, shapes, records)
        suffix = (
            f"  [records: {', '.join(linked)}]" if linked else "  [no current limit record matches]"
        )
        lines.append(f"  {count:>5}  {label}  {code}{suffix}")
    holds = sorted(
        (
            (count, label, code)
            for (_, label, code), count in tally.reasons.items()
            if code.startswith(HOLD_PREFIXES)
        ),
        reverse=True,
    )
    lines += ["", "Holds that protect the machine (counted, not planning candidates):"]
    lines += [f"  {count:>5}  {code}" for count, _, code in holds] or ["  none"]
    lines += [
        "",
        f"Unclassified refusals (text dropped; add a pattern to REASON_PATTERNS): {tally.unclassified_events}",
    ]
    return "\n".join(lines) + "\n"


def load_records_for_links() -> list[object]:
    """The limit records (for the ``[records: ...]`` hints), or none when they cannot be read."""

    try:
        from tools.diagnostics import limit_records

        return list(limit_records.load_all(ROOT)[0])
    except Exception:  # noqa: BLE001 - the hints are optional; the tally never depends on them
        return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--logs-dir", type=Path, default=DEFAULT_LOGS, help="folder with stablenew.log.jsonl*"
    )
    parser.add_argument("--out", type=Path, default=None, help="also write the report to this file")
    parser.add_argument(
        "--threshold", type=int, default=DEFAULT_THRESHOLD, help="planning-candidate count"
    )
    args = parser.parse_args(argv)
    if not args.logs_dir.is_dir():
        print(f"no such logs folder: {args.logs_dir}", file=sys.stderr)
        return 2
    tally = read_logs(args.logs_dir)
    report = render(tally, args.logs_dir, args.threshold, load_records_for_links())
    sys.stdout.write(report)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
