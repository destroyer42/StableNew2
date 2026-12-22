"""The image lookups application startup installs must not reach the next test in the same process."""

from __future__ import annotations

from pathlib import Path

import pytest

import src.main as main_module
from src.image_backends import comfy_qwen_image_profile, forge_flux1_profile, forge_model_files
from src.image_backends.forge_flux1_profile import FLUX1_DEV_PROFILE_V3


@pytest.mark.parametrize("run", ["first", "second"])
def test_startup_lookups_end_with_the_test_that_installed_them(
    run: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each run installs them and cleans nothing up, so whichever runs second fails if they leak."""

    assert forge_model_files.install_forge_model_files(None) is None
    assert forge_flux1_profile.install_variant_lookup(None) is None
    assert comfy_qwen_image_profile.install_qwen_structure_lookup(None) is None
    forge_model_files.require_forge_model_files("flux1-dev.gguf", FLUX1_DEV_PROFILE_V3)

    monkeypatch.setenv("STABLENEW_WEBUI_ROOT", str(tmp_path))
    main_module._install_image_family_lookups()

    with pytest.raises(forge_model_files.ForgeModelFileError, match="clip_l.safetensors"):
        forge_model_files.require_forge_model_files("flux1-dev.gguf", FLUX1_DEV_PROFILE_V3)
