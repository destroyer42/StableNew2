"""The re-baseline report: peaks and times per run, a verdict per limit record, and the value each would be proposed at.

Two kinds of limit. A **floors** limit (V34, I8, Q8) records how much *free* VRAM or RAM a job wants. A run's need is its peak
(whole-machine used memory) minus the idle reading the operator gives (``Host.baseline_*``); without that reading the report
says ``needs_baseline`` and still prints the free-memory lows. The floor ``holds`` when the need is within it, is ``loose`` when
it is under ``loose_fraction`` of it (a lower figure is proposed) and ``fails`` when the need is above it. The proposed value is
the need plus the plan's margin, rounded up to the plan's step. A **setting** limit (V35) compares a trial arm with its
baseline arm by the total wall time of the pair: a gain of at least ``gain_min_fraction`` with no device event (``nvlddmkm``)
and a safe free-RAM low is a ``gain``; anything else leaves the setting alone. Nothing here edits a limit record, a catalog
version or a setting: the proposals are text for the owner.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.qualification.limits_item5.results import Observation

NO_DATA = "no_data"
NEEDS_BASELINE = "needs_baseline"
UNCONFIRMED = "unconfirmed"
HOLDS, LOOSE, FAILS = "holds", "loose", "fails"
GAIN, LEAVE_ALONE = "gain", "leave_alone"
PASSING = frozenset({HOLDS, LOOSE, GAIN, LEAVE_ALONE})
#: Worst first: a limit takes the worst verdict of its figures.
SEVERITY = (FAILS, NEEDS_BASELINE, NO_DATA, UNCONFIRMED, LOOSE, HOLDS, GAIN, LEAVE_ALONE)
#: A trial run that leaves the host with less free RAM than this is not a safe setting, whatever the gain.
SAFE_FREE_RAM_MIB = 2048.0
MIB_PER_GIB = 1024.0


@dataclass(frozen=True)
class Host:
    """The card and RAM the figures are read against (``config/declared_host.json``) and the operator's idle readings."""

    total_vram_mib: float
    total_ram_mib: float
    baseline_vram_mib: float | None = None
    baseline_ram_mib: float | None = None
    #: ``nvlddmkm`` events seen during the run; ``None`` when nobody looked.
    device_events: int | None = None


def host_from_declared(path: Path, **readings: Any) -> Host:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Host(
        total_vram_mib=float(data["gpu"]["vram_mib"]),
        total_ram_mib=round(float(data["ram"]["installed_gib"]) * MIB_PER_GIB),
        **readings,
    )


def _round_up(value: float, step: float) -> float:
    return math.ceil(round(value / step, 6)) * step


def free_lows(obs: Observation, host: Host) -> tuple[float | None, float | None]:
    """``(lowest free VRAM, lowest free RAM)`` in MiB: the host total minus the run's peak."""

    vram = None if obs.peak_vram_mib is None else host.total_vram_mib - obs.peak_vram_mib
    ram = None if obs.peak_ram_mib is None else host.total_ram_mib - obs.peak_ram_mib
    return vram, ram


def _worst(verdicts: Sequence[str]) -> str:
    return min(verdicts, key=SEVERITY.index)


def _figure(
    name: str,
    floor_mib: float,
    peaks: Sequence[float],
    baseline: float | None,
    rules: Mapping[str, Any],
    step_mib: float,
) -> dict[str, Any]:
    """One floor (``name`` ends in ``_mib`` figures here; the RAM floor is converted by the caller)."""

    row: dict[str, Any] = {
        "figure": name,
        "recorded_mib": floor_mib,
        "need_mib": None,
        "proposed_mib": None,
    }
    if not peaks:
        return {**row, "verdict": NO_DATA}
    if baseline is None:
        return {**row, "verdict": NEEDS_BASELINE}
    need = max(0.0, max(peaks) - baseline)
    row["need_mib"] = round(need)
    row["proposed_mib"] = _round_up(need * (1 + float(rules["margin"])), step_mib)
    if need > floor_mib:
        row["verdict"] = FAILS
    elif need < float(rules["loose_fraction"]) * floor_mib:
        row["verdict"] = LOOSE
    else:
        row["verdict"] = HOLDS
    return row


def _floors(
    limit: Mapping[str, Any], obs: Sequence[Observation], host: Host, rules: Mapping[str, Any]
) -> dict[str, Any]:
    done = [o for o in obs if o.ok and o.arm in limit["arms"]]
    recorded = limit["recorded"]
    figures: list[dict[str, Any]] = []
    if "free_ram_gib" in recorded:
        figures.append(
            _figure(
                "free_ram",
                float(recorded["free_ram_gib"]) * MIB_PER_GIB,
                [o.peak_ram_mib for o in done if o.peak_ram_mib is not None],
                host.baseline_ram_mib,
                rules,
                float(rules["ram_step_gib"]) * MIB_PER_GIB,
            )
        )
    if "free_vram_mib" in recorded:
        figures.append(
            _figure(
                "free_vram",
                float(recorded["free_vram_mib"]),
                [o.peak_vram_mib for o in done if o.peak_vram_mib is not None],
                host.baseline_vram_mib,
                rules,
                float(rules["vram_step_mib"]),
            )
        )
    verdict = _worst([f["verdict"] for f in figures])
    return {"verdict": verdict, "figures": figures, "runs": len(done)}


def _pair_seconds(obs: Sequence[Observation], arm: str) -> tuple[float | None, float | None]:
    """``(total wall seconds, lowest free RAM)`` of an arm whose runs all completed, else ``(None, None)``."""

    runs = [o for o in obs if o.arm == arm]
    if not runs or any(not o.ok or o.wall_seconds is None for o in runs):
        return None, None
    return sum(o.wall_seconds or 0.0 for o in runs), None


def _setting(
    limit: Mapping[str, Any], obs: Sequence[Observation], host: Host, rules: Mapping[str, Any]
) -> dict[str, Any]:
    base, _ = _pair_seconds(obs, limit["baseline_arm"])
    trial, _ = _pair_seconds(obs, limit["trial_arm"])
    out: dict[str, Any] = {
        "baseline_seconds": base,
        "trial_seconds": trial,
        "gain_fraction": None,
        "proposed": "keep the recorded value",
    }
    if base is None or trial is None or base <= 0:
        return {**out, "verdict": NO_DATA}
    gain = (base - trial) / base
    out["gain_fraction"] = round(gain, 3)
    lows = [
        free_lows(o, host)[1]
        for o in obs
        if o.arm == limit["trial_arm"] and free_lows(o, host)[1] is not None
    ]
    out["trial_lowest_free_ram_mib"] = round(min(lows)) if lows else None
    if gain < float(rules["gain_min_fraction"]):
        return {**out, "verdict": LEAVE_ALONE, "why": "no gain of the required size"}
    if host.device_events:
        return {**out, "verdict": LEAVE_ALONE, "why": f"{host.device_events} nvlddmkm event(s)"}
    if lows and min(lows) < SAFE_FREE_RAM_MIB:
        return {**out, "verdict": LEAVE_ALONE, "why": "free RAM fell below the safe low"}
    if host.device_events is None:
        return {**out, "verdict": UNCONFIRMED, "why": "nobody has checked for nvlddmkm events"}
    return {**out, "verdict": GAIN, "proposed": str(limit["proposal"])}


def evaluate(
    plan: Mapping[str, Any], observations: Sequence[Observation], host: Host
) -> list[dict[str, Any]]:
    """One result per limit entry of the plan, in plan order."""

    results = []
    for limit in plan["limits"]:
        body = (
            _floors(limit, observations, host, plan["rules"])
            if limit["kind"] == "floors"
            else _setting(limit, observations, host, plan["rules"])
        )
        results.append(
            {
                "id": limit["id"],
                "record": limit["record"],
                "kind": limit["kind"],
                "recorded": limit["recorded"],
                "pass": body["verdict"] in PASSING,
                **body,
            }
        )
    return results


def run_rows(observations: Sequence[Observation], host: Host) -> list[dict[str, Any]]:
    rows = []
    for obs in observations:
        vram, ram = free_lows(obs, host)
        rows.append(
            {
                **obs.as_dict(),
                "lowest_free_vram_mib": None if vram is None else round(vram),
                "lowest_free_ram_mib": None if ram is None else round(ram),
            }
        )
    return rows


def build_report(
    plan: Mapping[str, Any],
    digest: str,
    observations: Sequence[Observation],
    host: Host,
) -> dict[str, Any]:
    return {
        "plan_digest": digest,
        "host": {
            "total_vram_mib": host.total_vram_mib,
            "total_ram_mib": host.total_ram_mib,
            "baseline_vram_mib": host.baseline_vram_mib,
            "baseline_ram_mib": host.baseline_ram_mib,
            "device_events": host.device_events,
        },
        "runs": run_rows(observations, host),
        "limits": evaluate(plan, observations, host),
        "changes_made": "none: the proposals are text for the owner; no limit, catalog version or setting is edited",
    }


def _cell(value: Any, unit: str = "") -> str:
    return "-" if value is None else f"{value}{unit}"


def render_markdown(report: Mapping[str, Any]) -> str:
    ram_gib = round(report["host"]["total_ram_mib"] / MIB_PER_GIB)
    lines = [
        f"# LIMITS-AUDIT item 5: {ram_gib} GB host re-baseline",
        "",
        f"Plan digest `{report['plan_digest']}`. {report['changes_made']}.",
        "",
        "## Runs",
        "",
        "| Arm / run | Route | Status | Wall s | Peak VRAM MiB | Peak RAM MiB | Lowest free VRAM MiB | Lowest free RAM MiB |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in report["runs"]:
        lines.append(
            f"| {row['run']} | {row['route']} | {row['status']} | {_cell(row['wall_seconds'])} | "
            f"{_cell(row['peak_vram_mib'])} | {_cell(row['peak_ram_mib'])} | "
            f"{_cell(row['lowest_free_vram_mib'])} | {_cell(row['lowest_free_ram_mib'])} |"
        )
    lines += [
        "",
        "## Limits",
        "",
        "| Limit | Record | Verdict | Pass | Recorded | Measured and proposed |",
        "|---|---|---|---|---|---|",
    ]
    for item in report["limits"]:
        lines.append(
            f"| {item['id']} | `{item['record']}` | {item['verdict']} | {'yes' if item['pass'] else 'no'} | "
            f"{json.dumps(item['recorded'])} | {_detail(item)} |"
        )
    return "\n".join(lines) + "\n"


def _detail(item: Mapping[str, Any]) -> str:
    if item["kind"] == "floors":
        return "; ".join(
            f"{f['figure']}: need {_cell(f['need_mib'], ' MiB')}, propose {_cell(f['proposed_mib'], ' MiB')}"
            for f in item["figures"]
        )
    gain = item["gain_fraction"]
    text = f"baseline {_cell(item['baseline_seconds'], ' s')}, trial {_cell(item['trial_seconds'], ' s')}"
    if gain is not None:
        text += f", gain {gain:.1%}"
    return f"{text}; {item['proposed']}" + (f" ({item['why']})" if item.get("why") else "")
