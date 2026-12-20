"""Helper utilities for global prompt merging."""

from __future__ import annotations


def _key(term: str) -> str:
    return " ".join(term.lower().split())


def new_global_terms(global_terms: str | None, existing: str | None) -> str:
    """The global terms not already in ``existing`` (case-insensitive, each once); ``existing`` itself is never touched."""
    present = {_key(term) for term in (existing or "").split(",")}
    return dedupe_prompt_terms(
        ", ".join(t for t in (global_terms or "").split(",") if _key(t) not in present)
    )


def dedupe_prompt_terms(text: str | None) -> str:
    """Drop repeated comma terms (case-insensitive), keeping the first of each and the order."""
    seen: set[str] = set()
    kept: list[str] = []
    for term in (text or "").split(","):
        term = term.strip()
        key = " ".join(term.lower().split())
        if not term or key in seen:
            continue
        seen.add(key)
        kept.append(term)
    return ", ".join(kept)


def merge_global_negative(
    base_negative: str | None,
    global_terms: str | None,
) -> tuple[str, str, bool, str]:
    """Return (original, final, applied, global_terms) for negatives."""
    base = (base_negative or "").strip()
    global_clean = (global_terms or "").strip()
    if not global_clean:
        return base, base, False, ""
    if base == global_clean or base.endswith(f", {global_clean}"):
        return base, base, False, ""
    added = new_global_terms(global_clean, base)
    if not added:
        return base, base, False, ""
    final = f"{base}, {added}" if base else added
    return base, final, True, global_clean


def merge_global_positive(
    base_positive: str | None,
    global_terms: str | None,
) -> tuple[str, str, bool, str]:
    """Return (original, final, applied, global_terms) for positives."""
    base = (base_positive or "").strip()
    global_clean = (global_terms or "").strip()
    if not global_clean:
        return base, base, False, ""
    # Prepend global positive to the beginning (quality/style terms first)
    final = f"{global_clean}, {base}" if base else global_clean
    return base, final, True, global_clean
