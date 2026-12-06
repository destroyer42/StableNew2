"""CN-UX: the catalog no longer claims the depth and DWPose preprocessing runtimes are missing (they are integrated)."""

from __future__ import annotations

import pytest

from src.assets.resource_catalog import load_catalog

RESOURCES = ("depth-anything-v2-small-hf", "dwpose-onnx")


@pytest.fixture(scope="module")
def catalog_resources():
    return {item.id: item for item in load_catalog().resources}


@pytest.mark.parametrize("resource_id", RESOURCES)
def test_the_stale_no_runtime_claim_is_gone(catalog_resources, resource_id: str) -> None:
    resource = catalog_resources[resource_id]
    text = " ".join(
        [resource.capability.basis, *(item.description for item in resource.external_prerequisites)]
    )

    assert "No preprocessing runtime" not in text and "No ONNX or preprocessing runtime" not in text
    assert "no_preprocessor_runtime" not in resource.capability.reason_codes
    assert "onnx_runtime_not_integrated" not in resource.capability.reason_codes
    assert not any(item.state == "not_integrated" for item in resource.external_prerequisites)
    assert "runtime is integrated" in resource.capability.basis


@pytest.mark.parametrize("resource_id", RESOURCES)
def test_the_entry_is_still_not_marked_ready_because_the_output_is_unqualified(
    catalog_resources, resource_id: str
) -> None:
    capability = catalog_resources[resource_id].capability

    assert capability.policy == "needs_integration"
    assert "inference_not_qualified" in capability.reason_codes
    assert "not qualified" in capability.basis
