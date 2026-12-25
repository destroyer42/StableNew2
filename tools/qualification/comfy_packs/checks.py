"""The machine checks of each pair, in plain words. A pair with a problem is not shown to anybody."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from PIL import Image

from tools.qualification.comfy_packs import plan as plan_mod
from tools.qualification.comfy_packs.plan import COMFY, ENGINES, FORGE, KLEIN, lora_tags

NAMES = {FORGE: "Forge", COMFY: "ComfyUI"}
_LORA_HASHES = re.compile(r'Lora hashes: "([^"]*)"', re.IGNORECASE)
_EMBEDDING = re.compile(r"<\s*embedding\s*:\s*([^>:]+)[^>]*>|embedding:", re.IGNORECASE)
_LORA = re.compile(r"<lora:[^>]*>", re.IGNORECASE)

Problems = list[tuple[str, str]]


def _stem(name: Any) -> str:
    """A LoRA or embedding name as both engines spell it: no folder, no file ending, no ``:`` or ``,``."""

    text = str(name or "").replace("\\", "/").rsplit("/", 1)[-1].strip().casefold()
    text = re.sub(r"\.(safetensors|pt|ckpt|bin)$", "", text)
    return text.replace(":", "").replace(",", "")


def forge_loras(infotexts: list[str]) -> set[str] | None:
    """The LoRAs Forge says it loaded; ``None`` when it returned no text at all."""

    if not infotexts:
        return None
    return {
        _stem(item.rsplit(":", 1)[0])
        for text in infotexts
        for match in _LORA_HASHES.findall(text)
        for item in match.split(",")
        if ":" in item
    }


def plain_words(text: Any) -> list[str]:
    """The words of a prompt without what the engines write differently (LoRA tags, the embedding prefix)."""

    cleaned = _EMBEDDING.sub(lambda m: f" {m.group(1) or ''} ", _LORA.sub(" ", str(text or "")))
    return re.findall(r"[\w.]+", cleaned.casefold())


def _picture_size(row: Mapping[str, Any]) -> list[int] | None:
    try:
        with Image.open(Path(row["output"])) as image:
            return list(image.size)
    except OSError:
        return None


def _same_settings(pair: Mapping[str, Any], rows: Mapping[str, Any]) -> Problems:
    found: Problems = []
    wanted = pair["settings"]
    size = [wanted["width"], wanted["height"]]
    for engine in ENGINES:
        facts, name = rows[engine]["facts"], NAMES[engine]
        for key, value, words in (
            ("seed", wanted["seed"], "seed"),
            ("steps", wanted["steps"], "number of steps"),
        ):
            if facts[key] != value:
                found.append((engine, f"{name} used {words} {facts[key]}, not {value}"))
        actual = _picture_size(rows[engine])
        if actual != size:
            found.append((engine, f"{name}'s picture is {actual}, not {size}"))
        if ["txt2img", "seed_variation"] in pair["features"]:
            got = [facts["variation_seed"], facts["variation_strength"]]
            if got != [wanted["subseed"], wanted["subseed_strength"]]:
                found.append(
                    (engine, f"{name} did not use the variation seed and strength ({got})")
                )
    return found


def _loras(pair: Mapping[str, Any], rows: Mapping[str, Any]) -> Problems:
    wanted = {_stem(name): float(weight) for name, weight in pair["loras"] if weight}
    if not wanted:
        return []
    found: Problems = []
    loaded = forge_loras(rows[FORGE]["infotexts"])
    if loaded is None:
        found.append((FORGE, "Forge did not say which LoRAs it loaded"))
    elif missing := sorted(set(wanted) - loaded):
        found.append((FORGE, f"Forge did not load the LoRA {', '.join(missing)}"))
    sent = {_stem(n): w for n, w in lora_tags(rows[FORGE]["facts"]["prompt"] or "") if w}
    if sent != wanted:
        found.append((FORGE, "Forge was sent other LoRAs or strengths than the plan has"))
    used = {_stem(n): float(w) for n, w in rows[COMFY]["facts"]["comfy_loras"] if w}
    if missing := sorted(set(wanted) - set(used)):
        found.append((COMFY, f"ComfyUI did not load the LoRA {', '.join(missing)}"))
    elif used != wanted:
        found.append((COMFY, "ComfyUI used other LoRAs or strengths than the plan has"))
    return found


_PREFIXED = re.compile(r"(?<!\w)<?embedding:\s*([^\s,()<>:]+)", re.IGNORECASE)


def _missing(rows: Mapping[str, Any]) -> set[str]:
    """The job's embeddings that are not installed: ComfyUI leaves them out, Forge reads ordinary words."""

    return {_stem(n) for row in rows.values() for n in row["facts"].get("missing_embeddings") or []}


def _without(text: Any, names: set[str]) -> str:
    """``text`` without these embeddings, in whichever way it writes them."""

    found = str(text or "")
    for name in names:
        word = rf"(?:<\s*)?(?:embedding:\s*)?{re.escape(name)}(?:\.(?:pt|safetensors))?(?:\s*>)?"
        pattern = rf"\(\s*{word}\s*:\s*[\d.]+\s*\)|(?<!\w){word}(?!\w)"
        found = re.sub(pattern, " ", found, flags=re.IGNORECASE)
    return found


def _named(rows: Mapping[str, Any], field: str) -> set[str]:
    """The installed embeddings written with the prefix in one kind of words, on either engine."""

    texts = [row["facts"][field] or "" for row in rows.values()]
    return {_stem(name) for text in texts for name in _PREFIXED.findall(text)} - _missing(rows)


def _negative_only(rows: Mapping[str, Any]) -> set[str]:
    """Forge's picture information lists the positive words' embeddings only."""

    return _named(rows, "negative") - _named(rows, "prompt")


def no_embedding(pair: Mapping[str, Any], rows: Mapping[str, Any]) -> bool:
    """Whether every embedding of the job is not installed, so the pair compares no embedding and unlike words."""

    if ["txt2img", "embedding"] not in pair["features"] or not _missing(rows):
        return False
    missing = _missing(rows)
    named = _named(rows, "prompt") | _named(rows, "negative")
    used = {_stem(n) for e in ENGINES for n in rows[e]["facts"]["embeddings"] or []}
    return not (named or used - missing)


def _embeddings(pair: Mapping[str, Any], rows: Mapping[str, Any]) -> Problems:
    if ["txt2img", "embedding"] not in pair["features"]:
        return []
    missing = _missing(rows)
    names = {e: {_stem(n) for n in rows[e]["facts"]["embeddings"] or []} - missing for e in ENGINES}
    positive, negative = _named(rows, "prompt"), _named(rows, "negative")
    if no_embedding(pair, rows):
        return []
    unreadable = _negative_only(rows)
    found: Problems = [
        (engine, f"{NAMES[engine]} reports no embedding, and the job has one")
        for engine in ENGINES
        if not names[engine] and not (engine == FORGE and negative and not positive)
    ]
    if not found:
        for engine, other in ((FORGE, COMFY), (COMFY, FORGE)):
            absent = names[other] - names[engine] - (unreadable if engine == FORGE else set())
            if absent:
                text = f"{NAMES[engine]} did not use the embedding {', '.join(sorted(absent))}"
                found.append((engine, f"{text}, and {NAMES[other]} did"))
    return found


def notes(rows: Mapping[str, Any]) -> list[str]:
    """What is worth saying about a pair and is no fault of an engine."""

    return [
        f"embedding {name}: not installed, left out by ComfyUI, plain words on Forge"
        for name in sorted(_missing(rows))
    ] + [
        f"the negative embedding {name} cannot be read from Forge's picture"
        for name in sorted(_negative_only(rows))
    ]


def _words(pair: Mapping[str, Any], rows: Mapping[str, Any]) -> Problems:
    found: Problems = []
    missing = _missing(rows)
    facts = {engine: rows[engine]["facts"] for engine in ENGINES}

    def words(text: Any) -> list[str]:
        return plain_words(_without(text, missing))

    if words(facts[FORGE]["prompt"]) != words(facts[COMFY]["prompt"]):
        found.append(("both", "the two engines were sent different prompt words"))
    if pair["family"] == KLEIN:
        # Forge's Klein takes no negative words, in the app too; only ComfyUI's side can be checked.
        wanted = words(pair["negative"][COMFY])
        if wanted and not words(facts[COMFY]["negative"]):
            found.append((COMFY, "the negative words did not reach ComfyUI"))
        return found
    planned = any(words(pair["negative"][engine]) for engine in ENGINES)
    sent = {engine: words(facts[engine]["negative"]) for engine in ENGINES}
    empty = [engine for engine in ENGINES if planned and not sent[engine]]
    for engine in empty:
        found.append((engine, f"the negative words did not reach {NAMES[engine]}"))
    if not empty and sent[FORGE] != sent[COMFY]:
        found.append(("both", "the two engines were sent different negative words"))
    return found


def uses_face_pass(pair: Mapping[str, Any]) -> bool:
    return ["adetailer", "base"] in pair["features"]


def _face_pass(pair: Mapping[str, Any], rows: Mapping[str, Any]) -> Problems:
    if not uses_face_pass(pair):
        return []
    return [
        (engine, f"the face pass did not run on {NAMES[engine]}")
        for engine in ENGINES
        if not rows[engine]["facts"]["face_pass"]["ran"]
    ]


CHECKS = (
    ("same size, seed and steps", _same_settings),
    ("LoRAs applied", _loras),
    ("embeddings applied", _embeddings),
    ("words arrived", _words),
    ("face pass ran", _face_pass),
)


def redrawn(pair: Mapping[str, Any], rows: Mapping[str, Any]) -> dict[str, bool]:
    """For ``face`` and ``hands``: whether both engines found and redrew at least one."""

    counts = [rows[engine]["facts"]["face_pass"]["masks"] for engine in ENGINES]
    return {label: all(count.get(label) for count in counts) for label in ("face", "hands")}


def rows_by_pair(results: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for row in results["rows"]:
        found.setdefault(row["pair"], {})[row["engine"]] = row
    return found


def check_pair(
    pair: Mapping[str, Any], rows: Mapping[str, Any], results: Mapping[str, Any]
) -> dict[str, Any]:
    entry: dict[str, Any] = {"pair": pair["id"], "pack": pair["pack"], "family": pair["family"]}
    problems: list[dict[str, str]] = []
    for engine in ENGINES:
        if engine in rows:
            continue
        errors = [
            r["error"] or r["status"]
            for r in results["failures"]
            if r["pair"] == pair["id"] and r["engine"] == engine
        ]
        text = f"{NAMES[engine]} failed: {errors[-1]}" if errors else f"{NAMES[engine]} has not run"
        problems.append({"check": "both finished", "engine": engine, "problem": text})
        entry["waiting"] = entry.get("waiting", False) or not errors
    if not problems:
        for name, check in CHECKS:
            problems.extend(
                {"check": name, "engine": engine, "problem": text}
                for engine, text in check(pair, rows)
            )
        entry["redrawn"] = redrawn(pair, rows) if uses_face_pass(pair) else {}
        entry["approximations"] = rows[COMFY]["facts"]["approximations"]
        entry["notes"] = notes(rows)
        if no_embedding(pair, rows):
            entry["no_embedding"] = True
            entry["notes"].append("no embedding is installed: left out of the sets and the verdict")
    for engine, row in rows.items():
        entry[engine] = {
            "seconds": row["seconds"],
            "loads_model": row["loads_model"],
            "vram_peak_mib": row["peaks"].get("vram_peak_mib"),
            "ram_available_min_gb": row["peaks"].get("ram_available_min_gb"),
        }
    return {
        **entry,
        "waiting": entry.get("waiting", False),
        "ok": not problems,
        "problems": problems,
    }


def _middle(values: list[float]) -> float | None:
    ordered = sorted(values)
    half = len(ordered) // 2
    if not ordered:
        return None
    return ordered[half] if len(ordered) % 2 else round((ordered[half - 1] + ordered[half]) / 2, 1)


def _times(pairs: list[dict[str, Any]]) -> dict[str, Any]:
    """Reported only. Jobs that also loaded a model are kept apart."""

    found: dict[str, Any] = {}
    for family in dict.fromkeys(pair["family"] for pair in pairs):
        for engine in ENGINES:
            rows = [p[engine] for p in pairs if p["family"] == family and engine in p]
            peaks = [row["vram_peak_mib"] for row in rows if row["vram_peak_mib"]]
            found[f"{family} {NAMES[engine]}"] = {
                "jobs": len(rows),
                "middle_seconds": _middle([r["seconds"] for r in rows if not r["loads_model"]]),
                "middle_seconds_with_model_load": _middle(
                    [r["seconds"] for r in rows if r["loads_model"]]
                ),
                "vram_peak_mib": max(peaks, default=None),
            }
    return found


def collect(plan: Mapping[str, Any], results: Mapping[str, Any]) -> dict[str, Any]:
    rows = rows_by_pair(results)
    pairs = [check_pair(pair, rows.get(pair["id"], {}), results) for pair in plan["pairs"]]
    parts = {
        str(part["part"]): not any(p["waiting"] for p in pairs if p["pair"] in part["pairs"])
        for part in plan["parts"]
    }
    return {
        "plan_digest": plan_mod.plan_digest(plan),
        "ok": sum(pair["ok"] for pair in pairs),
        "with_problems": sum(not pair["ok"] and not pair["waiting"] for pair in pairs),
        "waiting": sum(pair["waiting"] for pair in pairs),
        "parts_finished": parts,
        "times": _times(pairs),
        "pairs": pairs,
    }


def in_words(found: Mapping[str, Any]) -> list[str]:
    lines = [
        f"{found['ok']} pairs are good, {found['with_problems']} have a problem, "
        f"{found['waiting']} still have to run."
    ]
    for pair in found["pairs"]:
        if not pair["waiting"]:
            said = [p["problem"] for p in pair["problems"]]
            said += [f"note: {note}" for note in pair.get("notes", [])]
            lines.extend(f"{pair['pair']} {pair['pack']}: {text}" for text in said)
    for name, times in found["times"].items():
        lines.append(
            f"{name}: {times['jobs']} jobs, middle {times['middle_seconds']} s "
            f"({times['middle_seconds_with_model_load']} s when a model was loaded), "
            f"memory peak {times['vram_peak_mib']} MiB"
        )
    return lines


__all__ = [
    "CHECKS",
    "NAMES",
    "check_pair",
    "collect",
    "forge_loras",
    "in_words",
    "notes",
    "plain_words",
    "redrawn",
    "rows_by_pair",
    "uses_face_pass",
]
