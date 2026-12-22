"""The one place M3 reads the product's result contract (an adapter, like ``product.py``)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def artifacts_of(result: Any) -> list[dict[str, str]]:
    """Every canonical artifact a persisted job result names, as plain path / type / stage."""

    from src.pipeline.result_contract_v26 import collect_canonical_artifacts

    return [
        {
            "path": str(a.get("primary_path") or ""),
            "type": str(a.get("artifact_type") or ""),
            "stage": str(a.get("stage") or ""),
        }
        for a in collect_canonical_artifacts(result if isinstance(result, Mapping) else {})
        if a.get("primary_path")
    ]
