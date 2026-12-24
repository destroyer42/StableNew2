"""What was measured for the FLUX.2 Klein base 9B files, by exact SHA-256 (KLEIN9B-STALE-WARNING, 2026-12-24).

Words only: a known file loses the "not qualified" warning and gets a plain sentence instead. Nothing here chooses a
backend, a setting or a module, so a job is built and dispatched the same way with or without a match. The digests are
the ones ``src/generation_profiles/evidence_baseline.py`` holds; a file name or a tensor layout never matches.
"""

from __future__ import annotations

_FP8_NOTE = (
    "Tested here on 2026-12-22: it runs on Forge in about 60 to 80 seconds per 1024x1024 picture at 28 to 30 steps. "
    "It comes close to the limit of a 12 GB card."
)
_GGUF_NOTE = (
    "Tested here on 2026-12-22: it finished 9 normal jobs on Forge, about 80 seconds each at 30 steps, but its settings "
    "were not compared. The 9B model comes close to the limit of a 12 GB card."
)


def klein9b_tested_note(sha256: str | None) -> str:
    """What is known about the file with this verified digest; ``""`` for any other file or an unknown digest."""

    if not sha256:
        return ""
    # Lazy: the generation_profiles package imports the image backends.
    from src.generation_profiles.evidence_baseline import (
        KLEIN_BASE_9B_FP8_SHA256,
        KLEIN_BASE_9B_Q6_K_GGUF_SHA256,
        KLEIN_BASE_9B_Q8_0_GGUF_SHA256,
    )

    return {
        KLEIN_BASE_9B_FP8_SHA256: _FP8_NOTE,
        KLEIN_BASE_9B_Q6_K_GGUF_SHA256: _GGUF_NOTE,
        KLEIN_BASE_9B_Q8_0_GGUF_SHA256: _GGUF_NOTE,
    }.get(sha256.lower(), "")


__all__ = ["klein9b_tested_note"]
