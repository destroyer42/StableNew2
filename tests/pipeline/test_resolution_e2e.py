"""Tests ensuring the resolution helpers produce consistent data for previews."""

from src.pipeline.job_models_v2 import PipelineConfigSnapshot
from src.pipeline.resolution_layer import UnifiedConfigResolver


def test_config_resolver_honors_stage_flags_and_seed() -> None:
    config = PipelineConfigSnapshot.default()
    resolver = UnifiedConfigResolver()
    resolved = resolver.resolve(
        config_snapshot=config,
        stage_flags={"img2img": True, "adetailer": True},
        batch_count=3,
        seed_value=123,
    )

    enabled = resolved.enabled_stage_names()
    assert "img2img" in enabled
    assert "adetailer" in enabled
    assert resolved.batch_count == 3
    assert resolved.seed == 123
    assert resolved.final_size == (resolved.width, resolved.height)
