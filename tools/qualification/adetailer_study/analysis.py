"""What the answers and the stage records say: which arms to run next, and the counts report (design sections 2, 5, 8).

Counts only. No score is invented from the two answers, nothing is written outside the study folder, and no preset is
made: the "acceptable" marks apply the design's fractions to fewer sources than a preset needs.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from statistics import median
from typing import Any

from tools.qualification.adetailer_study import sittings
from tools.qualification.adetailer_study.jobs import Arm
from tools.qualification.adetailer_study.study import (
    DETERMINISM_ARMS,
    PER_SEVERITY,
    SECOND_SEED_OFFSET,
    SEED_CHECK_DENOISE,
    SEED_CHECK_SOURCES,
    SEVERITIES,
    STAGE_A_DENOISE,
    STAGE_A_STEPS,
    STAGE_B_STEPS,
    Study,
    read_json,
    sha256_text,
)

GOOD, TOO_WEAK, DESTRUCTIVE, UNCLEAR = "good", "too_weak", "destructive", "changed_not_fixed"
BUCKETS = (GOOD, TOO_WEAK, DESTRUCTIVE, UNCLEAR)
NO_MASK, MASK_DIFFERS = "no_mask", "mask_differs"


def verdict(fixed: str, same: str) -> str:
    """Design section 2. A picture that changed slightly without being fixed is none of the three: counted apart."""

    if fixed == "worse" or same == "no":
        return DESTRUCTIVE
    if fixed == "fixed":
        return GOOD
    return TOO_WEAK if same == "yes" else UNCLEAR


# -- what ran -------------------------------------------------------------------------------------------------------


def results(study: Study, phase: str) -> list[dict[str, Any]]:
    path = study.root / "runs" / phase / "results.json"
    return list(read_json(path)["jobs"]) if path.is_file() else []


def fix_results(study: Study) -> list[dict[str, Any]]:
    return results(study, "a") + results(study, "b")


def excluded_sources(jobs: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Sources with no detection, or whose arms did not get identical masks (design 5.1)."""

    masks: dict[str, set[Any]] = {}
    for job in jobs:
        if job["status"] == "completed" and job.get("mask") is not None:
            masks.setdefault(job["source_id"], set()).add(
                (job["mask"]["count"], str(job["mask"]["signature"]))
            )
    found = {}
    for source_id, seen in masks.items():
        if any(count == 0 for count, _signature in seen):
            found[source_id] = NO_MASK
        elif len(seen) > 1:
            found[source_id] = MASK_DIFFERS
    return found


def seed_check_pairs(study: Study) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """``(first seed, second seed)`` jobs of the sources the seed check compares.

    Whether a face is detected is only known once Stage A has run, so every Stage A source gets a second-seed arm.
    The check uses the first four, in the order the arms were planned, that count (a detected face, identical masks)
    and made a picture with both seeds.
    """

    jobs = results(study, "a")
    dropped = excluded_sources(jobs)
    first = {
        (j["source_id"], j["denoise"]): j
        for j in jobs
        if j["role"] == "grid" and j.get("pixel_sha256")
    }
    pairs = [
        (first[j["source_id"], j["denoise"]], j)
        for j in jobs
        if j["role"] == "seed2"
        and j.get("pixel_sha256")
        and j["source_id"] not in dropped
        and (j["source_id"], j["denoise"]) in first
    ]
    return pairs[:SEED_CHECK_SOURCES]


def _spare_jobs(study: Study) -> set[str]:
    """Second-seed arms the check does not use: never shown and not counted."""

    used = {second["job_id"] for _first, second in seed_check_pairs(study)}
    return {j["job_id"] for j in results(study, "a") if j["role"] == "seed2"} - used


def outputs_to_judge(study: Study, phase: str) -> list[dict[str, Any]]:
    """The fixed pictures of one phase that a verdict sitting should show: no determinism repeat, no spare."""

    dropped = excluded_sources(fix_results(study))
    spare = _spare_jobs(study)
    return [
        {"source_id": job["source_id"], "pixel_sha256": job["pixel_sha256"], "path": job["path"]}
        for job in results(study, phase)
        if job["status"] == "completed"
        and job.get("pixel_sha256")
        and job["role"] != "repeat"
        and job["job_id"] not in spare
        and job["source_id"] not in dropped
    ]


def classifications(study: Study) -> tuple[dict[str, dict[str, str]], list[str]]:
    rows, waiting = sittings.answers(study, sittings.CLASSIFY)
    return {key["source_id"]: values for key, values in rows}, waiting


def verdicts(study: Study) -> dict[tuple[str, str], str]:
    rows, _waiting = sittings.answers(study, sittings.VERDICT)
    return {
        (key["source_id"], key["pixel_sha256"]): verdict(values["fixed"], values["same"])
        for key, values in rows
    }


# -- what runs next -------------------------------------------------------------------------------------------------


def stage_a_sources(study: Study) -> dict[str, list[dict[str, Any]]]:
    """Up to six sources per face severity: the owner's first, then generated ones, in a fixed shuffled order."""

    answered, waiting = classifications(study)
    if waiting or not answered:
        raise ValueError(
            f"classification is not finished; waiting for {waiting or 'sittings to be registered'}"
        )
    sources = sorted(
        study.sources, key=lambda s: (s["origin"] != "owner", sha256_text(s["source_id"]))
    )
    return {
        severity: [s for s in sources if answered.get(s["source_id"], {}).get("face") == severity][
            :PER_SEVERITY
        ]
        for severity in SEVERITIES
    }


def stage_a_arms(chosen: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[Arm]:
    """The denoise grid, a second-seed arm per source (see ``seed_check_pairs``) and the two repeated arms."""

    ordered = [source for severity in SEVERITIES for source in chosen[severity]]
    arms = [
        Arm(source["source_id"], "a", denoise, STAGE_A_STEPS, source["seed"])
        for source in ordered
        for denoise in STAGE_A_DENOISE
    ]
    # Half minor, half major where both exist.
    mixed = [s for pair in zip(*(chosen[x] for x in SEVERITIES), strict=False) for s in pair]
    mixed += [s for s in ordered if s not in mixed]
    arms += [
        Arm(
            s["source_id"],
            "a",
            SEED_CHECK_DENOISE,
            STAGE_A_STEPS,
            s["seed"] + SECOND_SEED_OFFSET,
            "seed2",
        )
        for s in mixed
    ]
    arms += [
        Arm(s["source_id"], "a", denoise, STAGE_A_STEPS, s["seed"], "repeat")
        for s, denoise in zip(mixed, DETERMINISM_ARMS, strict=False)
    ]
    return arms


def _plan_sources(study: Study) -> dict[str, str]:
    """``{source_id: severity}`` as Stage A ran it."""

    path = study.root / "runs" / "a" / "plan.json"
    return dict(read_json(path)["severity"]) if path.is_file() else {}


def _empty() -> dict[str, int]:
    return {**dict.fromkeys(("n", *BUCKETS), 0), "unrated": 0}


def _cell(
    jobs: Sequence[Mapping[str, Any]], judged: Mapping[tuple[str, str], str]
) -> dict[str, int]:
    counts = _empty()
    for job in jobs:
        found = judged.get((job["source_id"], job.get("pixel_sha256") or ""))
        if found is None:
            counts["unrated"] += 1
        else:
            counts["n"] += 1
            counts[found] += 1
    return counts


def _grid(study: Study) -> list[dict[str, Any]]:
    """First-seed grid jobs that count: completed, a real output, and a source with identical masks."""

    jobs = fix_results(study)
    dropped = excluded_sources(jobs)
    return [
        job
        for job in jobs
        if job["role"] == "grid"
        and job["status"] == "completed"
        and job.get("pixel_sha256")
        and job["source_id"] not in dropped
    ]


def acceptable(counts: Mapping[str, int]) -> bool:
    """At most 1 in 8 destructive and at least 5 in 8 good."""

    n = counts["n"]
    return n > 0 and counts[DESTRUCTIVE] * 8 <= n and counts[GOOD] * 8 >= 5 * n


def best_denoise(cells: Mapping[float, Mapping[str, int]]) -> tuple[float | None, bool]:
    """``(denoise, acceptable)``: the weakest acceptable one within a picture of the best; else the most good
    pictures (then fewest destructive, then weakest); ``None`` when nothing was ever good."""

    passing = {d: c for d, c in cells.items() if acceptable(c)}
    if passing:
        top = max(c[GOOD] for c in passing.values())
        return min(d for d, c in passing.items() if c[GOOD] >= top - 1), True
    useful = [d for d, c in cells.items() if c[GOOD]]
    if not useful:
        return None, False
    return min(useful, key=lambda d: (-cells[d][GOOD], cells[d][DESTRUCTIVE], d)), False


def stage_a_cells(study: Study) -> dict[str, dict[float, dict[str, int]]]:
    severity_of, judged, grid = _plan_sources(study), verdicts(study), _grid(study)
    return {
        severity: {
            denoise: _cell(
                [
                    job
                    for job in grid
                    if job["stage"] == "a"
                    and job["denoise"] == denoise
                    and severity_of.get(job["source_id"]) == severity
                ],
                judged,
            )
            for denoise in STAGE_A_DENOISE
        }
        for severity in SEVERITIES
    }


def stage_b_arms(study: Study) -> list[Arm]:
    """Other step counts at each severity's best denoise, for the sources that count."""

    _rows, waiting = sittings.answers(study, sittings.VERDICT, "a")
    if waiting or not sittings.keys(study, sittings.VERDICT, "a"):
        raise ValueError(
            f"Stage A is not judged; waiting for {waiting or 'sittings to be registered'}"
        )
    severity_of, dropped = _plan_sources(study), excluded_sources(results(study, "a"))
    seeds = {s["source_id"]: s["seed"] for s in study.sources}
    arms = []
    for severity, cells in stage_a_cells(study).items():
        denoise, _ok = best_denoise(cells)
        if denoise is None:
            continue
        arms += [
            Arm(source_id, "b", denoise, steps, seeds[source_id])
            for source_id, found in severity_of.items()
            if found == severity and source_id not in dropped
            for steps in STAGE_B_STEPS
        ]
    return arms


# -- report ---------------------------------------------------------------------------------------------------------


def seed_verdict(check: Mapping[str, int]) -> bool | str:
    """ "Verdicts survive a second seed in at least 3 of 4": fewer than four comparisons is not a no-go unless two
    verdicts have already changed."""

    if check["changed"] > 1:
        return False
    if check["compared"] < SEED_CHECK_SOURCES:
        return f"not measured: {check['compared']} of {SEED_CHECK_SOURCES} compared"
    return True


def _by_group(
    jobs: Sequence[Mapping[str, Any]],
    judged: Mapping[tuple[str, str], str],
    groups: Mapping[str, str],
) -> dict[str, dict[str, int]]:
    names = sorted({groups[job["source_id"]] for job in jobs if job["source_id"] in groups})
    return {
        name: _cell([job for job in jobs if groups.get(job["source_id"]) == name], judged)
        for name in names
    }


def build_report(study: Study) -> dict[str, Any]:
    """Every count the pilot's go or no-go needs. Aggregates only: no prompt, path or source id."""

    answered, classify_waiting = classifications(study)
    judged = verdicts(study)
    severity_of = _plan_sources(study)
    origin = {s["source_id"]: s["origin"] for s in study.sources}
    jobs = fix_results(study)
    dropped = excluded_sources(jobs)
    grid = _grid(study)
    cells = stage_a_cells(study)

    stage_a = []
    for severity in SEVERITIES:
        for denoise in STAGE_A_DENOISE:
            chosen = [
                j
                for j in grid
                if j["stage"] == "a"
                and j["denoise"] == denoise
                and severity_of.get(j["source_id"]) == severity
            ]
            stage_a.append(
                {
                    "severity": severity,
                    "denoise": denoise,
                    "steps": STAGE_A_STEPS,
                    **cells[severity][denoise],
                    "acceptable_fractions": acceptable(cells[severity][denoise]),
                    "by_origin": _by_group(chosen, judged, origin),
                }
            )

    stage_b = []
    for severity in SEVERITIES:
        denoise, _ok = best_denoise(cells[severity])
        ran = {
            j["source_id"]
            for j in grid
            if j["stage"] == "b" and severity_of.get(j["source_id"]) == severity
        }
        if not ran:
            continue
        for steps in sorted({STAGE_A_STEPS, *STAGE_B_STEPS}):
            chosen = [
                j
                for j in grid
                if j["source_id"] in ran and j["denoise"] == denoise and j["steps"] == steps
            ]
            stage_b.append(
                {
                    "severity": severity,
                    "denoise": denoise,
                    "steps": steps,
                    **_cell(chosen, judged),
                    "by_origin": _by_group(chosen, judged, origin),
                }
            )

    # Small against large faces, only when each half has enough sources to report.
    sizes = {j["source_id"]: j["mask"]["fraction"] for j in grid if j["stage"] == "a"}
    mask_size: list[dict[str, Any]] = []
    if sizes:
        middle = median(sizes.values())
        halves = {s: "small" if size < middle else "large" for s, size in sizes.items()}
        if (
            min(Counter(halves.values()).get(name, 0) for name in ("small", "large"))
            >= PER_SEVERITY
        ):
            for denoise in STAGE_A_DENOISE:
                chosen = [j for j in grid if j["stage"] == "a" and j["denoise"] == denoise]
                mask_size.append({"denoise": denoise, **_by_group(chosen, judged, halves)})

    seed_check = {"compared": 0, "changed": 0, "same_pixels": 0}
    for reference, job in seed_check_pairs(study):
        seed_check["same_pixels"] += job["pixel_sha256"] == reference["pixel_sha256"]
        pair = [judged.get((job["source_id"], j["pixel_sha256"])) for j in (job, reference)]
        if None not in pair:
            seed_check["compared"] += 1
            seed_check["changed"] += pair[0] != pair[1]

    first = {
        (j["source_id"], j["denoise"]): j
        for j in grid
        if j["stage"] == "a" and j["steps"] == STAGE_A_STEPS
    }
    determinism = {"compared": 0, "identical": 0}
    for job in results(study, "a"):
        reference = first.get((job["source_id"], job["denoise"]))
        if job["role"] != "repeat" or reference is None or not job.get("pixel_sha256"):
            continue
        determinism["compared"] += 1
        determinism["identical"] += job["pixel_sha256"] == reference["pixel_sha256"]

    spare = _spare_jobs(study)
    real = [
        j
        for j in jobs
        if j["role"] != "repeat"
        and j["job_id"] not in spare
        and j.get("pixel_sha256")
        and j["source_id"] not in dropped
    ]
    timing = {}
    for phase in ("base-1", "base-2", "a", "b"):
        path = study.root / "runs" / phase / "results.json"
        if not path.is_file():
            continue
        document = read_json(path)
        seconds = [j["wall_seconds"] for j in document["jobs"] if j.get("wall_seconds") is not None]
        timing[phase] = {
            "jobs": len(document["jobs"]),
            "median_seconds": round(median(seconds), 1) if seconds else None,
            "total_seconds": round(sum(seconds), 1),
            "peaks": document.get("peaks"),
        }

    totals = {name: sum(row[name] for row in stage_a) for name in BUCKETS}
    return {
        "sources": dict(Counter(origin.values())),
        "classification": {
            "waiting_sittings": classify_waiting,
            **{
                field: dict(
                    Counter(
                        f"{origin.get(s)}:{v[field]}" for s, v in answered.items() if field in v
                    )
                )
                for field in ("face", "hands", "problem")
            },
        },
        "stage_a_sources": dict(Counter(severity_of.values())),
        "stage_a": stage_a,
        "stage_b": stage_b,
        "mask_size": mask_size,
        "excluded": {
            "no_mask_sources": sum(reason == NO_MASK for reason in dropped.values()),
            "mask_differs_sources": sum(reason == MASK_DIFFERS for reason in dropped.values()),
            "failed_jobs": sum(j["status"] != "completed" for j in jobs),
            "unchanged_passes": sum(
                j["status"] == "completed" and not j.get("pixel_sha256") for j in jobs
            ),
        },
        "merged_identical": len(real) - len({(j["source_id"], j["pixel_sha256"]) for j in real}),
        "seed_check": seed_check,
        "determinism": determinism,
        "go_no_go": {
            "grid_shows_too_weak_and_destructive": totals[TOO_WEAK] > 0 and totals[DESTRUCTIVE] > 0,
            "a_strength_is_acceptable_for_minor": any(
                acceptable(c) for c in cells["minor"].values()
            ),
            "verdicts_survive_second_seed": seed_verdict(seed_check),
            "sittings_tolerable": "owner's answer",
        },
        "timing": timing,
    }


def report_text(report: Mapping[str, Any]) -> str:
    """The report as short Markdown tables."""

    def table(rows: Sequence[Mapping[str, Any]], lead: Sequence[str]) -> list[str]:
        columns = [*lead, "n", *BUCKETS, "unrated"]
        lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
        lines += ["| " + " | ".join(str(row[c]) for c in columns) + " |" for row in rows]
        return lines

    lines = [
        "# ADS-1 pilot counts",
        "",
        "Small samples: counts, not a preset.",
        "",
        "## Stage A",
        "",
    ]
    lines += table(report["stage_a"], ("severity", "denoise"))
    if report["stage_b"]:
        lines += ["", "## Stage B", ""]
        lines += table(report["stage_b"], ("severity", "denoise", "steps"))
    for title in (
        "sources",
        "classification",
        "stage_a_sources",
        "excluded",
        "merged_identical",
        "seed_check",
        "determinism",
        "go_no_go",
        "mask_size",
        "timing",
    ):
        lines += ["", f"## {title.replace('_', ' ')}", "", f"`{report[title]}`"]
    return "\n".join(lines) + "\n"
