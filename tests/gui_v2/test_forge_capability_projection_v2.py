"""PR-IMG-FORGE-120: the UI never advertises what the configured runtime cannot do (Forge by default, A1111 rollback).

Real Tk: the ADetailer stage card's detector choices.
"""

from __future__ import annotations

import pytest

from src.gui.stage_cards_v2.adetailer_stage_card_v2 import ADetailerStageCardV2

ACCEPTED_FACE = ["face_yolov8n.pt"]
ACCEPTED_HAND = ["hand_yolov8n.pt"]
GENERIC = {"face_yolov8s.pt", "mediapipe_face_full", "hand_yolov8s.pt", "person_yolov8n-seg.pt"}


def _identity(monkeypatch, identity: str | None) -> None:
    import src.utils.config as config_module

    class _Settings:
        def load_settings(self):
            return {"webui_runtime_identity": identity} if identity else {}

    monkeypatch.setattr(config_module, "ConfigManager", lambda *a, **k: _Settings())
    monkeypatch.delenv("STABLENEW_WEBUI_RUNTIME_IDENTITY", raising=False)


def _values(combo) -> list[str]:
    return list(combo.cget("values"))


@pytest.mark.parametrize("identity", [None, "forge_webui"], ids=["default", "explicit-forge"])
def test_adetailer_card_offers_only_the_accepted_detectors_under_forge_even_when_refresh_is_unavailable(
    tk_root, monkeypatch, identity
) -> None:
    _identity(monkeypatch, identity)
    card = ADetailerStageCardV2(tk_root)
    try:
        assert _values(card._face_model_combo) == ACCEPTED_FACE
        assert _values(card._hands_model_combo) == ACCEPTED_HAND
        for unavailable in (None, {}, {"adetailer_models": []}):
            card.apply_webui_resources(unavailable)  # the refresh failed or returned nothing
            assert _values(card._face_model_combo) == ACCEPTED_FACE
            assert _values(card._hands_model_combo) == ACCEPTED_HAND
        card.apply_webui_resources({"adetailer_models": ["face_yolov8n.pt", "hand_yolov8n.pt"]})  # a real list is shown
        # PR-REFINE-160: each selector lists only its own kind of detector
        assert _values(card._face_model_combo) == ["face_yolov8n.pt"]
        assert _values(card._hands_model_combo) == ["hand_yolov8n.pt"]
        shown = set(_values(card._face_model_combo)) | set(_values(card._hands_model_combo))
        assert not shown & GENERIC
    finally:
        card.destroy()


def test_adetailer_card_keeps_the_generic_choices_for_the_explicit_a1111_rollback(tk_root, monkeypatch) -> None:
    _identity(monkeypatch, "a1111_webui")
    card = ADetailerStageCardV2(tk_root)
    try:
        assert "mediapipe_face_full" in _values(card._face_model_combo)
        card.apply_webui_resources({})
        assert "face_yolov8s.pt" in _values(card._face_model_combo)
        assert "hand_yolov8s.pt" in _values(card._hands_model_combo)
    finally:
        card.destroy()
