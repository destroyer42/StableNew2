"""The pack runs' LoRA and embedding filter for the PC's "Add to Job" (PHONE-SINGLE-LORA-FILTER).

A pack run filters for its one model. A job draft may hold several, so each model gets its own filter, and every job
of a model that left something out carries the line Preview shows.
"""

from __future__ import annotations

from typing import Any

from src.controller.app_controller_services.pack_run_settings import (
    RunContext,
    run_extras_fit,
    same_model,
)
from src.controller.app_controller_services.switched_model_extras import left_out_notice
from src.pipeline.batch_extras_fit import LEFT_OUT_NOTICE_KEY, ExtrasFit
from src.pipeline.policy_warnings import with_provenance_metadata


class ExtrasFitByModel:
    """What ``build_jobs`` takes as ``extras_fit`` when the models differ from entry to entry."""

    def __init__(self) -> None:
        self._fits: dict[str, ExtrasFit | None] = {}

    def for_model(self, model: str | None) -> ExtrasFit | None:
        name = str(model or "")
        if name not in self._fits:
            self._fits[name] = run_extras_fit(RunContext(), name)
        return self._fits[name]

    def noted(self, records: list[Any]) -> list[Any]:
        """``records`` with what was left out of their model's prompts; never silent about a filter that acted."""

        left = {name: fit.left_out for name, fit in self._fits.items() if fit and fit.left_out}
        if not left:
            return records
        everything = {key: reason for found in left.values() for key, reason in found.items()}
        matched = {
            name for name in left if any(same_model(name, str(r.base_model)) for r in records)
        }
        result = []
        for record in records:
            model = str(record.base_model)
            own = {
                k: v for n, found in left.items() if same_model(n, model) for k, v in found.items()
            }
            if not own and len(matched) < len(left):  # a job renamed for its engine: say it all
                own = everything
            if own:
                metadata = {
                    **(record.extra_metadata or {}),
                    LEFT_OUT_NOTICE_KEY: left_out_notice(own),
                }
                record = with_provenance_metadata(record, metadata)
            result.append(record)
        return result
