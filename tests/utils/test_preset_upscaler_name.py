"""No shipped preset names the retired upscaler ``4x-UltraSharpV2``, which the managed Forge does not install."""

from __future__ import annotations

from pathlib import Path

PRESETS = Path(__file__).resolve().parents[2] / "presets"
RETIRED_UPSCALER = "4x-UltraSharpV2"


def test_no_preset_names_the_retired_upscaler() -> None:
    offenders = [
        p.name
        for p in sorted(PRESETS.glob("*.json"))
        if RETIRED_UPSCALER in p.read_text(encoding="utf-8")
    ]
    assert offenders == [], offenders
