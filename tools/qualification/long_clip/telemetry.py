"""VIDEO-06B's package-specific 90% guard (ROADMAP VIDEO-06B), not product policy.

Uses native Windows commit, not physical RAM as a commit proxy. A latched stop
or missing telemetry ends the sitting; it cannot recover or retry automatically.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Any

from tools.qualification.bernini_trial.run import RunStopped, vram_used_mib
from tools.qualification.ident_screen.run import Sampler


def host_memory():
    from tools.qualification.vid160c.win_memory import read_system_commit

    return read_system_commit()


class LongClipSampler(Sampler):
    def __init__(self, pid=lambda: None, *, memory: Callable = host_memory, **kwargs) -> None:
        self.memory = memory
        self.host_samples: list[dict[str, Any]] = []
        self.stop_reason = ""
        # The shared GPU probe reads 0 on this driver (seven-field query); ask for memory.used alone.
        kwargs.setdefault("vram", vram_used_mib)
        super().__init__(pid, **kwargs)

    def sample(self) -> None:
        try:
            memory = self.memory()
            total, limit, free = (
                float(memory.commit_total_gb),
                float(memory.commit_limit_gb),
                float(memory.physical_available_gb),
            )
            if not all(math.isfinite(v) for v in (total, limit, free)) or not (
                0 <= total <= limit and limit > 0 and free > 0
            ):
                raise ValueError("invalid native host memory sample")
            percent = 100 * total / limit
            self.host_samples.append(
                {
                    "monotonic_seconds": time.monotonic(),
                    "commit_percent": percent,
                    "commit_total_gib": total,
                    "commit_limit_gib": limit,
                    "available_ram_gib": free,
                }
            )
            if percent >= 90:
                self.stop_reason = (
                    self.stop_reason or f"host commit at {percent:.2f}% (stop at 90%)"
                )
            super().sample()
        except Exception as exc:  # noqa: BLE001 - latch, never swallow a safety observation failure
            self.stop_reason = self.stop_reason or f"resource telemetry unavailable: {exc}"

    def check(self) -> None:
        if self.stop_reason:
            raise RunStopped(self.stop_reason)

    def as_dict(self) -> dict[str, Any]:
        samples = list(self.host_samples)
        return {
            **super().as_dict(),
            "host_commit_peak_percent": max((s["commit_percent"] for s in samples), default=None),
            "host_ram_available_min_gib": min(
                (s["available_ram_gib"] for s in samples), default=None
            ),
            "seconds_commit_at_least_85": sum(
                b["monotonic_seconds"] - a["monotonic_seconds"]
                for a, b in zip(samples, samples[1:], strict=False)
                if a["commit_percent"] >= 85
            ),
            "host_samples": samples,
            "stop_reason": self.stop_reason,
        }
