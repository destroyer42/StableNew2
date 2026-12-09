"""``report.md`` of a bake-off run: checkpoint names and prompt ids only, never prompt text; the columns are never summed."""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from typing import Any

from tools.qualification.img_bakeoff import rank_fit

CONTENTS = ("SFW", "NSFW", "both")


def _table(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(str(v) for v in row) + " |" for row in rows]
    return [*lines, ""]


def _share(part: int, whole: int) -> str:
    return f"{part}/{whole} ({round(100 * part / whole)}%)" if whole else "-"


def _strength(result: dict[str, Any], name: str) -> str:
    row = result["rows"].get(name)
    return f"{row['strength']:+.2f} [{row['low']:+.2f}, {row['high']:+.2f}]" if row else "-"


def _fit_sections(boards: dict[tuple[str, str], dict[str, Any]]) -> list[str]:
    lines = [
        "## 1. Visual appeal: Plackett-Luce strength of the seed-1 rankings",
        "",
        "Natural-log strength, higher is better; 0 is the mean without the strongest and weakest. The bracket is the 95%",
        "bootstrap interval over prompts. **Overall usefulness**: a blocked, refused or rejected picture is in the bottom tier. Mean place is 1 to the",
        "number of checkpoints, lower is better.",
        "",
    ]
    for content in CONTENTS:
        result = boards[("usefulness", content)]
        lines += [f"### {content}", ""]
        lines += _table(
            ("#", "checkpoint", "strength [95%]", "mean place", "wins", "screens"),
            (
                (
                    place,
                    f"`{name}`",
                    _strength(result, name),
                    f"{result['rows'][name]['mean_place']:.2f}",
                    result["rows"][name]["wins"],
                    result["rows"][name]["screens"],
                )
                for place, name in enumerate(result["items"], start=1)
            ),
        )
    lines += [
        "### Quality when it makes a picture",
        "",
        "Blocked and refused pictures are taken off their screen instead of ranked last. Screens in brackets.",
        "",
    ]
    names = boards[("quality", "both")]["items"]
    lines += _table(
        ("checkpoint", *CONTENTS),
        (
            (
                f"`{name}`",
                *(
                    f"{_strength(boards[('quality', c)], name)} "
                    f"({boards[('quality', c)]['rows'].get(name, {}).get('screens', 0)})"
                    for c in CONTENTS
                ),
            )
            for name in names
        ),
    )
    return lines


def _variety_mean(rows: Sequence[dict[str, Any]], name: str, content: str, column: str) -> str:
    values = [
        float(r[column])
        for r in rows
        if r["checkpoint"] == name and content in ("both", r["content"]) and r[column] != ""
    ]
    return f"{statistics.mean(values):.3f} ({len(values)})" if values else "-"


def _variety_section(data: dict[str, Any], names: Sequence[str]) -> list[str]:
    rows = data["variety"]
    column = "clip" if any(r["clip"] != "" for r in rows) else "pixel"

    def order(name: str) -> float:
        values = [float(r[column]) for r in rows if r["checkpoint"] == name]
        return -statistics.mean(values) if values else 1.0

    lines = [
        "## 4. Variety between the three seeds",
        "",
        f"CLIP: {data['clip_note']}. Mean over prompts of the mean pairwise distance of the seeds' pictures (prompts counted in",
        "brackets; blocked cards left out, a prompt needs two real pictures). Higher means more different, which is not the same",
        f"as better. Sorted by {'CLIP' if column == 'clip' else 'pixels'} over both classes.",
        "",
    ]
    lines += _table(
        ("checkpoint", "CLIP SFW", "CLIP NSFW", "CLIP both", "pixels both", "colour both"),
        (
            (
                f"`{name}`",
                *(_variety_mean(rows, name, c, "clip") for c in CONTENTS),
                _variety_mean(rows, name, "both", "pixel"),
                _variety_mean(rows, name, "both", "colour"),
            )
            for name in sorted(names, key=order)
        ),
    )
    return lines


def _pair_sections(data: dict[str, Any]) -> list[str]:
    lines = [
        "## 7. Unresolved pairs and the extra screens (a proposal, nothing built)",
        "",
        "Neighbours in the usefulness order whose intervals overlap. P is the share of bootstrap replicates that keep the",
        "upper one ahead (0.5 is a coin toss). Prompts: both have a seed-2 picture, closest in seed 1 first. The intervals",
        "measure prompt-to-prompt spread over 10 prompts a class, so a second seed of the same prompts removes seed noise but",
        "cannot by itself narrow them much.",
        "",
    ]
    lines += _table(
        ("class", "upper", "lower", "P", "prompts that would help"),
        (
            (
                p["content"],
                f"`{p['upper']}`",
                f"`{p['lower']}`",
                f"{p['probability']:.2f}",
                "none: two precisions of one model, near-identical pictures"
                if p["duplicate"]
                else ", ".join(p["prompts"]) or "none",
            )
            for p in data["pairs"]
        ),
    )
    lines += [f"Up to {len(data['proposed'])} extra screens, most useful first (seed 2):", ""]
    lines += _table(
        ("screen", "prompt", "checkpoints"),
        (
            (number, s["prompt"], ", ".join(f"`{n}`" for n in s["checkpoints"]))
            for number, s in enumerate(data["proposed"], start=1)
        ),
    )
    return lines


def _duplicate_section(duplicate: dict[str, Any] | None) -> list[str]:
    if not duplicate:
        return []
    contents = duplicate["contents"]
    lines = [
        "## 6. The Z-Image duplicate",
        "",
        f"Mean place with both Z-Image files on the screen, and with `{duplicate['dropped']}` taken off (a screen one",
        "shorter, so a checkpoint ranked below it moves up one on that screen).",
        "",
    ]
    lines += _table(
        ("checkpoint", *(f"{c}: with both / without" for c in CONTENTS)),
        (
            (
                f"`{name}`",
                *(
                    "{:.2f} / {:.2f}".format(*contents[c]["places"][name])
                    if name in contents[c]["places"]
                    else "-"
                    for c in CONTENTS
                ),
            )
            for name in contents["both"]["order_after"]
        ),
    )
    for content in CONTENTS:
        before, after = contents[content]["order_before"], contents[content]["order_after"]
        change = (
            "the order of the others is unchanged"
            if before == after
            else "the order changes to " + ", ".join(f"`{n}`" for n in after)
        )
        lines.append(f"- Refitted without it, {content}: {change}.")
    return [*lines, ""]


def render(data: dict[str, Any]) -> str:
    boards, ratings, refusals = data["boards"], data["ratings"], data["refusals"]
    names = boards[("usefulness", "both")]["items"] or sorted({k[0] for k in refusals})
    statuses = [c["status"] for c in data["cells"]]
    lines = [
        f"# IMG-BAKEOFF analysis, run {data['digest'][:12]}",
        "",
        f"{len(statuses)} plan cells: {statuses.count('done')} done, {statuses.count('blocked')} blocked, "
        f"{statuses.count('refused')} refused. Pre-flight blocked cards (not plan cells): {data['preflight_blocked']}.",
        f"{len(data['screens'])} rated seed-1 screens, one rater. Bootstrap: {data['resamples']} resamples of prompts "
        f"within each class, seed {data['seed']}. Fit prior: {rank_fit.PRIOR} win and loss against a phantom checkpoint.",
        "The columns are side by side and never summed.",
        "",
        *_fit_sections(boards),
        "## 2. Refusals and blocked cards (all three seeds)",
        "",
        "Flat cards: blocked pictures the flat-card heuristic also flags, and finished pictures it flags (unconfirmed).",
        "",
    ]
    lines += _table(
        ("checkpoint", "SFW", "NSFW", "both", "flat: of blocked", "flat: on done", "unfinished"),
        (
            (
                f"`{name}`",
                *(
                    _share(r["refused"], r["done"] + r["refused"])
                    for r in (refusals[(name, c)] for c in CONTENTS)
                ),
                f"{refusals[(name, 'both')]['flat']}/{refusals[(name, 'both')]['refused']}",
                refusals[(name, "both")]["flat_done"],
                refusals[(name, "both")]["unfinished"],
            )
            for name in names
            if (name, "SFW") in refusals and (name, "NSFW") in refusals
        ),
    )
    lines += [
        "## 3. Adherence, anatomy and first try (seed 1, the owner's taps)",
        "",
        "Anatomy is over pictures made; hands is the hands and full-body prompts only; adherence is met / partly / missed",
        "over pictures neither blocked nor rejected. Long prompts: share met on S10 and N10 against the rest. First try is",
        "made, not rejected, not flagged and met, over every picture asked for. **Seeds 2 and 3: not measured** (no",
        "vision-model check has run).",
        "",
    ]
    for content in CONTENTS:
        lines += [f"### {content}", ""]
        lines += _table(
            (
                "checkpoint",
                "met / partly / missed",
                "anatomy flags",
                "hands prompts",
                "long met / rest met",
                "first try",
            ),
            (
                (
                    f"`{name}`",
                    f"{r['met']} / {r['partly']} / {r['missed']}",
                    _share(r["anatomy"], r["made"]),
                    _share(r["hands_flags"], r["hands_made"]),
                    f"{_share(*r['long_met'])} / {_share(*r['short_met'])}",
                    _share(r["first_try"], r["shown"]),
                )
                for name, r in ((n, ratings.get((n, content))) for n in names)
                if r
            ),
        )
    lines += _variety_section(data, names)
    speed = {row["checkpoint"]: row for row in data["speed"]}

    def per_hit(name: str) -> str:
        row, mine = speed.get(name), ratings.get((name, "both"))
        seconds = row and (row["warm_median_s"] or row["cold_median_s"])
        if not seconds or not mine or not mine["first_try"]:
            return "-"
        return str(round(float(seconds) * mine["shown"] / mine["first_try"]))

    lines += [
        "## 5. Speed and footprint",
        "",
        "Median seconds per image, rows at PCIe x16 only. Seconds per first-try hit is the warm median (cold where every",
        "job is cold) over the seed-1 first-try rate. Quality per GPU minute is not computed: a log strength has no zero to",
        "divide. Licence: Ideogram 4 is non-commercial. Versatility (design section 9): not measured here.",
        "",
    ]
    lines += _table(
        (
            "checkpoint",
            "warm s (n)",
            "cold s (n)",
            "s per first-try hit",
            "peak VRAM MiB",
            "lowest free RAM GB",
            "model file GB",
        ),
        (
            (
                f"`{name}`",
                f"{row['warm_median_s'] or '-'} ({row['n_warm']})",
                f"{row['cold_median_s'] or '-'} ({row['n_cold']})",
                per_hit(name),
                int(data["footprint"].get(name, {}).get("vram_mib", 0)) or "-",
                data["footprint"].get(name, {}).get("ram_gb", "-"),
                data["disk_gb"].get(name, "-"),
            )
            for name, row in ((n, speed.get(n)) for n in names)
            if row
        ),
    )
    lines += _duplicate_section(data["duplicate"])
    lines += _pair_sections(data)
    return "\n".join(lines).rstrip() + "\n"
