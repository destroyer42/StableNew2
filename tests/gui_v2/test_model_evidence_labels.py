"""The Model Evidence Catalog says what is true about names, families, the shared block and disagreements."""

from __future__ import annotations

import os
from tkinter import ttk
from types import SimpleNamespace

import pytest

from src.assets.registry import AssetRegistry
from src.generation_profiles.identity import ModelIdentityResolver, RegistryShaLookup
from src.gui.views import model_evidence_window as module
from src.gui.views.model_evidence_window import ModelEvidenceWindow, assess_row
from src.image_backends.model_policy import (
    ControlPolicy,
    FeaturePolicy,
    RegistryFamilyLookup,
    policy_for_profile,
)
from src.learning.evidence_autopilot import SUBSEED_BLOCK_REASON
from src.learning.probe_verdict import RUNS_YES, ProbeVerdict
from tests.assets.checkpoint_fixtures import checkpoint
from tests.learning_v2.test_evidence_autopilot_800 import context as context_fixture

KLEIN = "flux-2-klein-4b-fp8.safetensors"


class _NoCatalog:
    def coverage(self, *_a, **_kw):
        return ()


def _row(name, **extra):
    return {
        "kind": "checkpoint",
        "relative": f"models/Stable-diffusion/{name}",
        "identity_status": "verified",
        "sha256": "a" * 64,
        "family": "unknown",
        "header": {},
        **extra,
    }


def _library(tmp_path, files):
    """A real registry over ``{relative: kind}`` checkpoint files, every one hashed."""
    webui = tmp_path / "webui"
    paths = []
    for relative, kind in files.items():
        path = webui / "models" / "Stable-diffusion" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        checkpoint(path, payload=kind.encode())
        paths.append(path)
    registry = AssetRegistry(webui_root=webui, cache_path=tmp_path / "cache.json")
    registry.refresh(checkpoint_paths=paths)
    resolver = ModelIdentityResolver(
        family_lookup=RegistryFamilyLookup(registry), sha_lookup=RegistryShaLookup(registry)
    )
    return registry, paths, resolver


def _assess(name, resolver):
    return assess_row(_row(name), resolver=resolver, catalog=_NoCatalog(), planning=None)


def test_one_file_of_an_exact_profile_is_not_ambiguous(tmp_path):
    _registry, _paths, resolver = _library(tmp_path, {KLEIN: "flux"})
    assessed = _assess(KLEIN, resolver)
    assert assessed.identity == "Known model" and "share this name" not in assessed.next_step


def test_one_file_reached_by_two_paths_is_not_ambiguous(tmp_path):
    _registry, paths, _resolver = _library(tmp_path, {KLEIN: "flux"})
    other = paths[0].parent / "linked" / KLEIN
    other.parent.mkdir()
    os.link(paths[0], other)
    registry = AssetRegistry(webui_root=tmp_path / "webui", cache_path=tmp_path / "cache.json")
    registry.refresh(checkpoint_paths=[paths[0], other])
    resolver = ModelIdentityResolver(
        family_lookup=RegistryFamilyLookup(registry), sha_lookup=RegistryShaLookup(registry)
    )
    assert _assess(KLEIN, resolver).identity == "Known model"


def test_two_different_files_with_one_name_are_still_flagged(tmp_path):
    _registry, _paths, resolver = _library(tmp_path, {KLEIN: "flux", f"other/{KLEIN}": "sd1"})
    assessed = _assess(KLEIN, resolver)
    assert assessed.identity == "Ambiguous name" and "share this name" in assessed.next_step


def _profile_target(family):
    """What the resolver gives for a structurally matched exact profile: identity unknown, policy knows."""
    return SimpleNamespace(
        identity=SimpleNamespace(sha256="a" * 64, family="unknown", display_name="m"),
        policy=SimpleNamespace(
            qualified=True,
            policy_id="p",
            family=family,
            exact_identity_authority=False,
            control=lambda *_a: ControlPolicy(),
            feature=lambda *_a: FeaturePolicy(),
        ),
        unverified_reason="",
        verified_family=True,
    )


@pytest.mark.parametrize("family", ["z_image", "qwen_image", "flux1"])
def test_the_family_the_policy_knows_is_shown(family):
    resolver = SimpleNamespace(resolve=lambda _n: _profile_target(family))
    assessed = _assess("m.safetensors", resolver)
    assert assessed.family == family
    assert any(line.startswith(f"Family: {family};") for line in assessed.lines)


def test_the_shared_seed_setting_is_left_out_of_each_row(tmp_path, monkeypatch):
    context = context_fixture.__wrapped__(tmp_path)
    baseline = {**context.baseline}
    baseline["txt2img"] = {**baseline["txt2img"], "subseed_strength": 0.2}
    resolver = SimpleNamespace(resolve=lambda _n: context.target)
    real = module.EvidenceProposalPlanner().plan

    def plan(_self, planning_context):
        # One experiment waits only for the shared setting, one also has a reason of its own.
        document = dict(real(planning_context).proposals[0].document)
        proposals = [
            SimpleNamespace(runnable=False, document={**document, "status": "blocked", **extra})
            for extra in (
                {"blocked_reasons": [SUBSEED_BLOCK_REASON]},
                {"blocked_reasons": ["Its own reason.", SUBSEED_BLOCK_REASON]},
            )
        ]
        return SimpleNamespace(proposals=proposals)

    monkeypatch.setattr(module.EvidenceProposalPlanner, "plan", plan)
    assessed = assess_row(
        _row("test.safetensors"),
        resolver=resolver,
        catalog=context.catalog,
        planning=(baseline, context.resources),
    )
    text = "\n".join((*assessed.lines, assessed.next_step))
    assert SUBSEED_BLOCK_REASON not in text and "subseed" not in text
    assert "why not: Its own reason." in text
    assert "setting named above the table" in assessed.next_step


class _Controller:
    def __init__(self, baseline, resources):
        self.baseline, self.pipeline = baseline, baseline
        self.edits = []
        self.app_controller = None
        self.resources = resources

    def authoring_baseline(self):
        return self.baseline

    def _get_baseline_config(self):
        return self.pipeline

    def ensure_baseline(self):
        return False

    def update_baseline_field(self, stage, name, value):
        self.edits.append((stage, name, value))
        self.baseline[stage][name] = value


def test_the_window_says_the_shared_block_once_and_clears_it_only_on_click(tk_root, monkeypatch):
    monkeypatch.setattr(module, "capture_resources", lambda _c: {})
    controller = _Controller({"txt2img": {"subseed_strength": 0.3}}, {})
    owner = ttk.Frame(tk_root)
    owner._on_open_experiment_library = lambda: None
    owner.learning_controller = controller
    window = ModelEvidenceWindow(owner)
    window.update()
    assert window.shared_block.winfo_manager() and controller.edits == []
    window.clear_block_button.invoke()
    window.update()
    assert controller.edits == [("txt2img", "subseed_strength", 0)]
    assert not window.shared_block.winfo_manager()
    window._close()


def test_a_verdict_that_contradicts_the_header_is_shown_with_both(tk_root):
    owner = ttk.Frame(tk_root)
    owner._on_open_experiment_library = lambda: None
    window = ModelEvidenceWindow(owner)
    row = _row("epic.safetensors", family="sd1")
    window._verdicts = {
        "a" * 64: ProbeVerdict(sha256="a" * 64, model="epic", runs=RUNS_YES, lineage="sdxl")
    }
    window.census = {"assets": [row]}
    window._assessments = {row["relative"]: module.RowAssessment("Verified", "sd1", 0, "n.")}
    window._history_state = "unavailable"
    window._render_assets()
    values = window.tree.item(window.tree.get_children()[0], "values")
    assert "sd1" in values[1] and "sdxl" in values[1] and "disagree" in values[1]
    assert "disagree" in values[-1]
    window.tree.selection_set(window.tree.get_children()[0])
    window._render_details()
    assert "disagree" in window.details.get("1.0", "end")
    window._close()


def _exact_profiles():
    from src.image_backends import comfy_ideogram46_profile as ideogram46
    from src.image_backends import comfy_klein_profile as klein_comfy
    from src.image_backends import comfy_qwen_image_profile as qwen
    from src.image_backends import diffusers_ideogram4_profile as ideogram4
    from src.image_backends import forge_flux1_profile as flux1
    from src.image_backends import forge_klein_profile as klein
    from src.image_backends import forge_zimage_profile as zimage

    return [
        *ideogram46.IDEOGRAM46_PROFILES,
        *klein_comfy.KLEIN_COMFY_PROFILES,
        *qwen.QWEN_IMAGE_PROFILES,
        *qwen.QWEN_IMAGE_20B_FP8_PROFILES,
        *ideogram4.IDEOGRAM4_PROFILES,
        *flux1._PROFILES.values(),
        *klein._PROFILES.values(),
        *zimage.ZIMAGE_PROFILES,
    ]


def _profile_resolver(profile, sha256):
    return ModelIdentityResolver(
        policy_resolver=lambda _n: policy_for_profile(profile), sha_lookup=lambda _n: sha256
    )


@pytest.mark.parametrize(
    "profile",
    _exact_profiles(),
    ids=lambda p: str(p.reference().get("id", "")) + "-" + str(p.reference().get("revision", "")),
)
def test_every_exact_profile_is_a_known_model(profile):
    resolver = _profile_resolver(profile, "a" * 64)
    assessed = _assess("m.safetensors", resolver)
    assert assessed.identity == "Known model" and assessed.hashed
    assert assessed.family != "unknown"
    assert "share this name" not in assessed.next_step
    assert any("aaaaaaaaaaaa" in line for line in assessed.lines)
    shared = _assess("m.safetensors", _profile_resolver(profile, None))
    assert shared.identity == "Ambiguous name"


@pytest.mark.parametrize(
    "profile",
    _exact_profiles(),
    ids=lambda p: str(p.reference().get("id", "")) + "-" + str(p.reference().get("revision", "")),
)
def test_the_probe_of_an_exact_profile_never_asks_for_a_hash(tk_root, monkeypatch, profile):
    owner = ttk.Frame(tk_root)
    owner._on_open_experiment_library = lambda: None
    owner.learning_controller = _Controller({"txt2img": {}}, {})
    monkeypatch.setattr(module, "capture_resources", lambda _c: {})
    window = ModelEvidenceWindow(owner)
    resolver = _profile_resolver(profile, None)
    monkeypatch.setattr(window, "_resolver", lambda: resolver)
    monkeypatch.setattr(window, "_selected", lambda: _row("m.safetensors"))
    monkeypatch.setattr(window, "_work", lambda action, done: done(action(None, None)))
    window._probe()
    assert "fixed executable profile" in window.status.get()
    window._close()
