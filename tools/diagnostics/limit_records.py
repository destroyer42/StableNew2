"""LIM-PROC: read, check and summarise the limit records (metadata only, never an admission input).

A limit record says why one limit exists and when to look at it again (``docs/assessments/2026-11-30_LIMITS-AUDIT_self_
imposed_limits.md`` section 7). The records live as JSON beside the profiles and the video catalog:

* ``src/image_backends/limit_records.json`` (image profiles, one record per limit of the newest published versions),
* ``src/video/limit_records.json`` (catalog workflows and the cross-cutting video surfaces),
* ``config/declared_host.json`` (the declared GPU and RAM class the pin test compares against).

This module is the only reader. Nothing under ``src/`` imports or opens the JSON: a record is never a second admission
authority, and a test fails if an application module starts reading it. The read-only summary is

    python -m tools.diagnostics.limit_records [--root DIR] [--list-refusals]

It reads files, starts nothing and writes nothing.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

IMAGE_RECORDS = "src/image_backends/limit_records.json"
VIDEO_RECORDS = "src/video/limit_records.json"
DECLARED_HOST = "config/declared_host.json"
FORGE_RUNTIME = "config/managed_forge_runtime.json"
COMFY_RUNTIME = "config/managed_comfy_runtime.json"

#: Why a limit exists. ``unknown`` is the audit's "?" (no origin recorded); it is never a way out of the refusal check.
ORIGINS = frozenset(
    {"model", "backend", "qualification", "licence", "resource", "safety", "unknown"}
)
#: What the limit does today. ``refusal`` blocks the job; ``warning`` (N1) and ``swap`` (notice) do not; ``not_offered``
#: means no control exists, so nothing is refused; ``none`` is a fact that blocks nothing.
BEHAVIOURS = frozenset({"refusal", "warning", "swap", "not_offered", "none"})
EVIDENCE_KINDS = frozenset(
    {"physical_run", "offline_only", "vendor_card", "owner_decision", "code_reading", "unknown"}
)
RUNTIMES = frozenset({"forge", "comfyui", "diffusers", "native", "none"})
SUBJECT_KINDS = frozenset({"image_profile", "video_workflow", "surface"})
#: A refusal with one of these origins needs a ``refusal_reason`` or a place on the allow-list of "to be converted".
POLICY_ORIGINS = frozenset({"qualification", "resource", "unknown"})

#: The pins and host classes a record can depend on, and where the current value comes from.
PIN_KEYS = (
    "forge_revision",
    "forge_torch",
    "comfyui_version",
    "comfy_torch",
    "gpu",
    "ram",
)
UNKNOWN = "unknown"
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_RUNTIME_PINS = {
    "forge": ("forge_revision", "forge_torch"),
    "comfyui": ("comfyui_version", "comfy_torch"),
}
_HOST_PINS = ("gpu", "ram")


@dataclass(frozen=True, slots=True)
class LimitRecord:
    """One limit with every default merged in (the JSON stays short; this is the complete view)."""

    domain: str
    subject_kind: str
    subject_id: str
    subject_version: Any
    subject_source: str | None
    runtime: str
    limit_id: str
    limit: str
    origin: str
    behaviour: str
    evidence: Mapping[str, Any]
    measured_on: Mapping[str, str]
    confirmed_on: Mapping[str, str]
    review_trigger: str
    depends_on: tuple[str, ...]
    requalify: str | None
    refusal_reason: Mapping[str, str] | None
    log_match: Mapping[str, str] | None
    raw: Mapping[str, Any] = field(repr=False, default_factory=dict)

    @property
    def key(self) -> tuple[str, str, str]:
        """The record's address: subject kind and id, version, then the limit id."""

        version = "-" if self.subject_version is None else str(self.subject_version)
        return (f"{self.subject_kind}:{self.subject_id}", version, self.limit_id)

    @property
    def label(self) -> str:
        subject, version, limit_id = self.key
        return f"{subject}@{version}/{limit_id}"

    @property
    def unknown_evidence(self) -> bool:
        return self.evidence.get("kind") == "unknown"

    def effective_pin(self, key: str) -> str:
        """What the record is confirmed for: a re-confirmation wins over the value measured."""

        if key in self.confirmed_on:
            return str(self.confirmed_on[key])
        return str(self.measured_on.get(key, UNKNOWN))


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def default_depends_on(origin: str, runtime: str) -> tuple[str, ...]:
    """The pins a limit of this origin is judged against. Model, licence and safety facts depend on no pin."""

    if origin in {"model", "licence", "safety"}:
        return ()
    pins: list[str] = list(_RUNTIME_PINS.get(runtime, ()))
    if origin in {"qualification", "resource", "unknown"}:
        pins.extend(_HOST_PINS)
    return tuple(pins)


def load_records(path: Path) -> tuple[list[LimitRecord], dict[str, Any]]:
    """Load one domain file into merged records and return them with the file's own header."""

    data = _read_json(path)
    defaults = data.get("review_trigger_defaults") or {}
    records: list[LimitRecord] = []
    for subject in data.get("subjects", ()):
        for limit in subject.get("limits", ()):
            records.append(_merge(data, defaults, subject, limit))
    return records, data


def _merge(
    data: Mapping[str, Any],
    defaults: Mapping[str, str],
    subject: Mapping[str, Any],
    limit: Mapping[str, Any],
) -> LimitRecord:
    evidence = dict(limit.get("evidence") or subject.get("evidence") or {})
    measured: dict[str, str] = {}
    if evidence.get("kind") != "unknown":
        measured.update(subject.get("measured_on") or {})
        measured.update(limit.get("measured_on") or {})
    origin = str(limit.get("origin", ""))
    runtime = str(subject.get("runtime", "none"))
    depends = limit.get("depends_on")
    requalify = limit["requalify"] if "requalify" in limit else subject.get("requalify")
    return LimitRecord(
        domain=str(data.get("domain", "")),
        subject_kind=str(subject.get("kind", "")),
        subject_id=str(subject.get("id", "")),
        subject_version=subject.get("version"),
        subject_source=subject.get("source"),
        runtime=runtime,
        limit_id=str(limit.get("id", "")),
        limit=str(limit.get("limit", "")),
        origin=origin,
        behaviour=str(limit.get("behaviour", "")),
        evidence=evidence,
        measured_on=measured,
        confirmed_on=dict(limit.get("confirmed_on") or {}),
        review_trigger=str(limit.get("review_trigger") or defaults.get(origin, "")),
        depends_on=tuple(depends) if depends is not None else default_depends_on(origin, runtime),
        requalify=requalify,
        refusal_reason=limit.get("refusal_reason"),
        log_match=limit.get("log_match"),
        raw=limit,
    )


def load_all(root: Path = ROOT) -> tuple[list[LimitRecord], dict[str, dict[str, Any]]]:
    """Every record of both domains, and each domain's header (``requalification_lists`` live there)."""

    records: list[LimitRecord] = []
    headers: dict[str, dict[str, Any]] = {}
    for relative in (IMAGE_RECORDS, VIDEO_RECORDS):
        domain_records, header = load_records(root / relative)
        records.extend(domain_records)
        headers[str(header.get("domain", relative))] = header
    return records, headers


def current_pins(root: Path = ROOT) -> dict[str, str]:
    """The pins and host classes the repository declares today (``config/*_runtime.json``, ``declared_host.json``)."""

    forge = _read_json(root / FORGE_RUNTIME)
    comfy = _read_json(root / COMFY_RUNTIME)
    host = _read_json(root / DECLARED_HOST)
    return {
        "forge_revision": str(forge["upstream"]["revision"]),
        "forge_torch": str(forge["torch"]["torch"]),
        "comfyui_version": str(comfy["upstream"]["version"]),
        "comfy_torch": str(comfy["torch"]["torch"]),
        "gpu": str(host["gpu"]["host_class"]),
        "ram": str(host["ram"]["host_class"]),
    }


def pin_problems(
    records: Iterable[LimitRecord],
    headers: Mapping[str, Mapping[str, Any]],
    current: Mapping[str, str],
) -> list[str]:
    """Records whose recorded pins or host class differ from today's and that are not listed for re-qualification.

    A record passes a pin when it was measured or re-confirmed on today's value, or when the list it names
    (``requalification_lists`` in its domain file) was made against today's value. A pin change therefore fails every
    affected record until each is re-confirmed (``confirmed_on``) or put on a list made against the new value.
    """

    problems: list[str] = []
    for record in records:
        lists = (headers.get(record.domain) or {}).get("requalification_lists") or {}
        listed = lists.get(record.requalify) if record.requalify else None
        for key in record.depends_on:
            if record.effective_pin(key) == current[key]:
                continue
            if listed is not None and (listed.get("against") or {}).get(key) == current[key]:
                continue
            problems.append(
                f"{record.label} depends on {key}: recorded {record.effective_pin(key)!r}, now {current[key]!r}; "
                "re-confirm it (confirmed_on) or list it for re-qualification against the new value"
            )
    return problems


def refusal_candidates(records: Iterable[LimitRecord]) -> list[LimitRecord]:
    """Limits that refuse although their origin is qualification, resource or unknown, with no stated reason."""

    return [
        record
        for record in records
        if record.behaviour == "refusal"
        and record.origin in POLICY_ORIGINS
        and not record.refusal_reason
    ]


def structure_problems(
    records: Iterable[LimitRecord], headers: Mapping[str, Mapping[str, Any]], root: Path = ROOT
) -> list[str]:
    """Shape and honesty checks that do not depend on the code registries."""

    problems: list[str] = []
    seen: set[tuple[str, str, str]] = set()
    for record in records:
        where = record.label
        if record.key in seen:
            problems.append(f"{where}: duplicate record")
        seen.add(record.key)
        if record.subject_kind not in SUBJECT_KINDS:
            problems.append(f"{where}: unknown subject kind {record.subject_kind!r}")
        if record.runtime not in RUNTIMES:
            problems.append(f"{where}: unknown runtime {record.runtime!r}")
        if not record.limit_id or not record.limit.strip():
            problems.append(f"{where}: needs an id and a description")
        if record.origin not in ORIGINS:
            problems.append(f"{where}: origin {record.origin!r} is not one of {sorted(ORIGINS)}")
        if record.behaviour not in BEHAVIOURS:
            problems.append(
                f"{where}: behaviour {record.behaviour!r} is not one of {sorted(BEHAVIOURS)}"
            )
        if not record.review_trigger.strip():
            problems.append(f"{where}: needs a review_trigger")
        unknown_keys = [
            key
            for key in (*record.depends_on, *record.measured_on, *record.confirmed_on)
            if key not in PIN_KEYS
        ]
        if unknown_keys:
            problems.append(f"{where}: unknown pin keys {unknown_keys}")
        problems.extend(_evidence_problems(record, root))
        if record.subject_kind == "image_profile" and type(record.subject_version) is not int:
            problems.append(f"{where}: an image profile record needs an integer version")
        if record.subject_kind == "video_workflow" and not isinstance(record.subject_version, str):
            problems.append(f"{where}: a workflow record needs a version string")
        if record.subject_kind == "surface":
            if not record.subject_source or not (root / record.subject_source).exists():
                problems.append(f"{where}: a surface record needs an existing source path")
        if record.refusal_reason is not None:
            reason = record.refusal_reason
            if (
                not str(reason.get("reason", "")).strip()
                or not (root / str(reason.get("ref", "no-such-path"))).exists()
            ):
                problems.append(f"{where}: refusal_reason needs a reason and a ref that exists")
            if record.behaviour != "refusal":
                problems.append(f"{where}: refusal_reason on a limit that does not refuse")
        if record.requalify is not None:
            lists = (headers.get(record.domain) or {}).get("requalification_lists") or {}
            if record.requalify not in lists:
                problems.append(
                    f"{where}: requalify names a list that does not exist: {record.requalify!r}"
                )
        if record.log_match is not None:
            try:
                re.compile(str(record.log_match.get("reason", "")))
            except re.error as error:
                problems.append(f"{where}: log_match reason is not a regex: {error}")
    for domain, header in headers.items():
        for list_id, entry in (header.get("requalification_lists") or {}).items():
            if not (root / str(entry.get("ref", "no-such-path"))).exists():
                problems.append(f"{domain} list {list_id}: ref does not exist")
            if set(entry.get("against") or {}) - set(PIN_KEYS):
                problems.append(f"{domain} list {list_id}: unknown pin keys in against")
    return problems


def _evidence_problems(record: LimitRecord, root: Path) -> list[str]:
    where = record.label
    evidence = record.evidence
    kind = evidence.get("kind")
    ref = str(evidence.get("ref", ""))
    date = str(evidence.get("date", ""))
    if kind not in EVIDENCE_KINDS:
        return [f"{where}: evidence kind {kind!r} is not one of {sorted(EVIDENCE_KINDS)}"]
    if kind == "unknown":
        if ref != UNKNOWN or date != UNKNOWN:
            return [f"{where}: unknown evidence must say ref and date are unknown, not invent them"]
        return []
    problems: list[str] = []
    if ref == UNKNOWN or not (root / ref).exists():
        problems.append(f"{where}: evidence ref {ref!r} is not a path in this repository")
    if not _ISO_DATE.match(date):
        problems.append(f"{where}: evidence date {date!r} is not an ISO date")
    return problems


def summary(
    records: list[LimitRecord], headers: Mapping[str, Mapping[str, Any]], current: Mapping[str, str]
) -> dict[str, Any]:
    """Counts for a report: records, unknown evidence, how many are current or only listed, the refusal list."""

    status = Counter()
    for record in records:
        lists = (headers.get(record.domain) or {}).get("requalification_lists") or {}
        listed = lists.get(record.requalify) if record.requalify else None
        state = "current"
        for key in record.depends_on:
            if record.effective_pin(key) == current[key]:
                continue
            state = (
                "listed"
                if listed is not None and (listed.get("against") or {}).get(key) == current[key]
                else "stale"
            )
            if state == "stale":
                break
        status[state] += 1
    return {
        "records": len(records),
        "unknown_evidence": sum(1 for record in records if record.unknown_evidence),
        "by_origin": dict(Counter(record.origin for record in records)),
        "by_behaviour": dict(Counter(record.behaviour for record in records)),
        "pin_status": dict(status),
        "refusals_to_convert": len(refusal_candidates(records)),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="repository root (default: this checkout)"
    )
    parser.add_argument(
        "--list-refusals", action="store_true", help="print the refusal-policy list"
    )
    args = parser.parse_args(argv)
    records, headers = load_all(args.root)
    current = current_pins(args.root)
    print(json.dumps(summary(records, headers, current), indent=2, sort_keys=True))
    if args.list_refusals:
        for record in refusal_candidates(records):
            print(f"{record.label}\t{record.origin}\t{record.limit}")
    problems = structure_problems(records, headers, args.root) + pin_problems(
        records, headers, current
    )
    for problem in problems:
        print(f"PROBLEM: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
