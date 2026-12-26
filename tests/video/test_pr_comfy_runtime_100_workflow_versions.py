"""PR-COMFY-RUNTIME-100: workflow 1.2.0 is the 1.1.0 graph requalified on the managed runtime.

Deterministic, GPU-free. Historical versions must stay byte-identical (jobs replay against the exact
pinned graph), and 1.2.0 may differ from 1.1.0 only in version identity and qualification
provenance: same graph, model hashes, controls, frame policy, launch requirement and readiness
floors. The physical runs are the runtime evidence; these tests pin what must not move.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.video.comfy_workflow_backend import _actual_runtime_identity
from src.video.workflow_catalog import WAN22_RUNTIME_PROVENANCE, WAN22_RUNTIME_VERSION
from src.video.workflow_catalog_animate2_frames import FRAMES_VARIANTS
from src.video.workflow_catalog_comfy_048 import COMFY_048_OWNER_APPROVED, COMFY_048_VERSIONS
from src.video.workflow_catalog_wan_a14b import WAN_A14B_ID as A14B_ID
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_DRIVE_ID,
    WAN_ANIMATE2_PROMPT_ID,
    WAN_ANIMATE2_RUNTIME_PROVENANCE,
    WAN_ANIMATE2_RUNTIME_VERSION,
)
from src.video.workflow_registry import build_default_workflow_registry
from tests.video.test_wan22_experimental_workflow import (
    WAN_ID,
    _backend,
    _FakeComfy,
    _request,
    _stats,
)

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = json.loads((ROOT / "config" / "managed_comfy_runtime.json").read_text(encoding="utf-8"))
WORKFLOW_IDS = (WAN_ID, WAN_ANIMATE2_PROMPT_ID, WAN_ANIMATE2_DRIVE_ID)
# Governance per published version. PR-VID-GOV-316 (owner decision D1) promoted only TI2V-5B 1.2.0:
# a published version's spec, governance included, is pinned by the digests below, so 1.0.0 and
# 1.1.0 stay experimental. Wan-Animate-2 is not promoted.
EXPECTED_GOVERNANCE = {
    (WAN_ID, "1.0.0"): "experimental",
    (WAN_ID, "1.1.0"): "experimental",
    (WAN_ID, "1.2.0"): "approved",
    (WAN_ID, "1.3.0"): "approved",  # frames out (PR-VID-WAN-324), approved by the owner 2026-10-21
    (WAN_ID, "1.4.0"): "experimental",  # 704x1280 eval candidate (VID-CLIP-370)
    (WAN_ID, "1.5.0"): "experimental",  # LIM-LONG: 121-frame clips
    (WAN_ID, "1.6.0"): "approved",  # LIMITS-VIDEO: the longer-length revision of 1.3.0
    (WAN_ID, "1.8.0"): "experimental",  # VIDEO-LIMITS-WARN
    (WAN_ID, "1.9.0"): "experimental",  # VIDEO-ADAPT-130: direct-video graph experiment
    (WAN_ANIMATE2_PROMPT_ID, "1.3.0"): "experimental",  # LIMITS-VIDEO: the longer-length revision
    (WAN_ANIMATE2_PROMPT_ID, "1.5.0"): "experimental",  # VIDEO-LIMITS-WARN
    (A14B_ID, "1.0.0"): "approved",  # lightx2v 4-step, owner GO 2026-11-18 (VID-CLIP-372)
    # VID-A14B-SPEED-374 speed arms: CK attention, merged lightx2v experts, GPU text encoder.
    (A14B_ID, "1.1.0"): "experimental",
    (A14B_ID, "1.2.0"): "experimental",
    (A14B_ID, "1.3.0"): "experimental",
    # VIDEO-03A motion versions (1.5.0 is reserved for VIDEO-01 part B).
    (A14B_ID, "1.6.0"): "experimental",
    (A14B_ID, "1.7.0"): "experimental",
    (A14B_ID, "1.8.0"): "experimental",
    (A14B_ID, "1.9.0"): "experimental",  # VIDEO-LIMITS-WARN
    (A14B_ID, "1.10.0"): "experimental",  # VIDEO-06A
    (A14B_ID, "1.11.0"): "experimental",  # VIDEO-06A
    (A14B_ID, "1.12.0"): "experimental",  # VIDEO-10A
    (A14B_ID, "1.13.0"): "experimental",  # VIDEO-LIMITS-A14B-OLD
    (A14B_ID, "1.14.0"): "experimental",  # VIDEO-LIMITS-A14B-OLD
    (A14B_ID, "1.15.0"): "experimental",  # VIDEO-05A
    (A14B_ID, "1.16.0"): "experimental",  # WAN-THREE-PASS-CLEAN
    **{
        (workflow_id, version): "experimental"
        for workflow_id in (WAN_ANIMATE2_PROMPT_ID, WAN_ANIMATE2_DRIVE_ID)
        for version in ("1.0.0", "1.1.0", "1.2.0")
    },
    (WAN_ANIMATE2_DRIVE_ID, "1.3.0"): "experimental",  # PR-VID-ANIMATE-CK-WARM
    (WAN_ANIMATE2_DRIVE_ID, "1.4.0"): "experimental",  # LIM-LONG: 121-frame clips
    (WAN_ANIMATE2_DRIVE_ID, "1.5.0"): "experimental",  # ANIM-LONG: the pose cache
}
# What the 1.2.0 requalification may change beyond version identity and provenance.
GOVERNANCE_FIELDS = {"governance_state", "governance_notes", "display_name", "description"}

# sha256 of json.dumps(spec.to_dict(), sort_keys=True, ensure_ascii=False, default=str) and of the
# prompt template alone, captured from the registry before PR-COMFY-RUNTIME-100 touched it.
HISTORICAL_SPEC_SHA256 = {
    (WAN_ID, "1.0.0"): "2dd94ae24001fe7d71d83f871b9a50059518255ddfb82cd40b4294cea6dfc70b",
    (WAN_ID, "1.1.0"): "ac57e2952d9a97a99e2f8d195fe0c41d96ddc0164d6c68b0344d74255af287f4",
    (
        WAN_ANIMATE2_DRIVE_ID,
        "1.0.0",
    ): "e92757007f29bff27bd0c84c829c68fb8f934b11e6181b705b75d1f03cdf3510",
    (
        WAN_ANIMATE2_DRIVE_ID,
        "1.1.0",
    ): "c5a8ab613ea8e130f27250596be0aac17cb8d96399386ef36456b6fb37608fa0",
    (
        WAN_ANIMATE2_PROMPT_ID,
        "1.0.0",
    ): "fa3eed00ba5ce134f2f7fab4ce9c94abbc60f7de05efecb6bd3fc8b1206fceac",
    (
        WAN_ANIMATE2_PROMPT_ID,
        "1.1.0",
    ): "75d1778e665015f4da4507d34ea165b3d9881eef3fcdab197d12f7c6bc12ed1c",
    (WAN_ID, "1.3.0"): "02eff4ac288f41b0630e7fbccc2c10b7ec7f4d2460cbf345ccda9a4f23f4d7be",
    # VID-CLIP-370: the two eval candidates were pinned from their first registration.  VID-CLIP-372 re-pinned
    # both deliberately, graph untouched (the template digests below did not move): A14B 1.0.0 became
    # approved (governance text, make_video_default, provenance wording) and 1.4.0 gained its own 1200 s
    # history timeout (it stays experimental).
    (WAN_ID, "1.4.0"): "2bbeb38b27c878afabf34afd993668aed3f0db864cf8588e5d35281fb685a59e",
    # VID-WARM-373 re-pinned A14B 1.0.0 deliberately (owner request 2026-11-21): its runtime policy gained
    # keep_warm_between_jobs_seconds; the graph is untouched (the template digest below did not move).
    # VID-A14B-SPEED-374 re-pinned it deliberately again (owner request 2026-11-21): its frame_count_policy maximum
    # rose from 81 to 121 and gained advisory_above 81 (default stays 81); the template digest did not move.
    # 2026-12-13: all four A14B entries re-pinned deliberately (owner request): the free-RAM warning rose from 16 to
    # 20 GB (min_available_ram_gb); the template digests did not move.
    (A14B_ID, "1.0.0"): "501829831568914fc6b7481e8c5c76d36b009a53052f637cb1bab04fae2d67ca",
    # VID-A14B-SPEED-374: the three experimental speed arms, pinned from their first registration.
    (A14B_ID, "1.1.0"): "525b85ec4f90cf468a86e1d647e0a8fa2bf9acda05423662049c8c303e76f18d",
    (A14B_ID, "1.2.0"): "2fc52d38eccda059fed8cc5257b4bf64e849ba2840202ce04ca8e00e62ea4b88",
    (A14B_ID, "1.3.0"): "213278139b5ef66ba60e9b69abb724c951a385536f98fa74635cac89d988d4ec",
}
HISTORICAL_TEMPLATE_SHA256 = {
    (WAN_ID, "1.0.0"): "116e980387bc763c5a598641b81ead80201a2615ad19cdc625b4eb4da1484154",
    (WAN_ID, "1.1.0"): "9d7cd16b2101435ac51c26c5cf1395951ed2e95776217cfa699ebf54c0836eba",
    (
        WAN_ANIMATE2_DRIVE_ID,
        "1.0.0",
    ): "d6bfd4e1d7298f4fb7b520ddc0148b5191d2ee79d1d9e86ed310083a6d2541d1",
    (
        WAN_ANIMATE2_DRIVE_ID,
        "1.1.0",
    ): "a371227170de97e5a83c154822735a937a3e7ec271bd02ed627c797c442f3065",
    (
        WAN_ANIMATE2_PROMPT_ID,
        "1.0.0",
    ): "12d0d1777aeaaf5d7e5867de9f82bb2a5b7b171f3a6d1fd6c0f97a152ba9ff87",
    (
        WAN_ANIMATE2_PROMPT_ID,
        "1.1.0",
    ): "9706fcb823a29ba5e0b0d40c48a3fdc3bde46a1f26b3b5a79ca1abbc6def87f1",
    (WAN_ID, "1.3.0"): "5a62e121bde438e3e0613aec45473dffbf58105300ef82210ac0a5e5b8d9e352",
    (WAN_ID, "1.4.0"): "5a62e121bde438e3e0613aec45473dffbf58105300ef82210ac0a5e5b8d9e352",
    (A14B_ID, "1.0.0"): "704aee0ac7ea178307b577b8eb40c1d12e33aa65cb64c6a8a789ff9e8830c51a",
    (A14B_ID, "1.1.0"): "ee1aec8cda0a1ef797fdffa17d35685162895aa4f7566a521bf2c219570f72c3",
    (A14B_ID, "1.2.0"): "6b362d7c1d644ad17b116ec08d93317dd3bd12a98c661d58f93f5dd53c21acc9",
    (A14B_ID, "1.3.0"): "d91c2b2acef9fdbd14c7884a0d593ea2aa1c466e873f644a7c4ec5bab8de815b",
}


def _spec(workflow_id: str, version: str):
    return build_default_workflow_registry().get(workflow_id, version, allow_experimental=True)


def _digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _differences(left: Any, right: Any, path: str = "") -> set[str]:
    if isinstance(left, dict) and isinstance(right, dict):
        found: set[str] = set()
        for key in set(left) | set(right):
            found |= _differences(left.get(key), right.get(key), f"{path}.{key}" if path else key)
        return found
    return set() if left == right else {path}


# --- Historical versions never move -----------------------------------------------------------


@pytest.mark.parametrize(("workflow_id", "version"), sorted(HISTORICAL_SPEC_SHA256))
def test_historical_versions_stay_byte_identical(workflow_id: str, version: str) -> None:
    spec = _spec(workflow_id, version)

    assert _digest(spec.to_dict()) == HISTORICAL_SPEC_SHA256[(workflow_id, version)]
    assert (
        _digest(spec.backend_defaults["prompt_template"])
        == HISTORICAL_TEMPLATE_SHA256[(workflow_id, version)]
    )


def test_historical_provenance_is_not_rewritten_to_the_new_runtime() -> None:
    assert _spec(WAN_ID, "1.0.0").backend_defaults["provenance"]["comfyui_version"] == "0.3.65"
    assert _spec(WAN_ID, "1.1.0").backend_defaults["provenance"]["comfyui_version"] == "0.3.65"
    for workflow_id in (WAN_ANIMATE2_PROMPT_ID, WAN_ANIMATE2_DRIVE_ID):
        for version in ("1.0.0", "1.1.0"):
            provenance = _spec(workflow_id, version).backend_defaults["provenance"]
            assert provenance["comfyui_version"] == "0.37.0"
            assert provenance["comfyui_revision"] == "73c9bad4d21e7addbe1d13bc92eee0f1431b017d"


# --- 1.2.0 is the 1.1.0 graph, requalified ----------------------------------------------------


@pytest.mark.parametrize("workflow_id", WORKFLOW_IDS)
def test_new_versions_are_registered_beside_the_old_ones(workflow_id: str) -> None:
    registry = build_default_workflow_registry()

    expected_versions = ["1.0.0", "1.1.0", "1.2.0"] + {
        # 1.5.0: LIM-LONG, 1.6.0: LIMITS-VIDEO, 1.7.0: VIDEO-01
        WAN_ID: ["1.3.0", "1.4.0", "1.5.0", "1.6.0", "1.7.0", "1.8.0", "1.9.0"],
        WAN_ANIMATE2_PROMPT_ID: [
            "1.3.0",
            "1.4.0",
            "1.5.0",
        ],  # LIMITS-VIDEO, VIDEO-01, VIDEO-LIMITS-WARN
        # PR-VID-ANIMATE-CK-WARM, LIM-LONG, ANIM-LONG, VIDEO-01
        # 1.8.0 and 1.9.0: ANIMATE2-FRAMES-OUT
        WAN_ANIMATE2_DRIVE_ID: ["1.3.0", "1.4.0", "1.5.0", "1.6.0", "1.7.0", "1.8.0", "1.9.0"],
    }.get(workflow_id, [])
    assert registry.list_versions(workflow_id) == expected_versions
    assert WAN22_RUNTIME_VERSION == WAN_ANIMATE2_RUNTIME_VERSION == "1.2.0"
    newest = _spec(workflow_id, "1.2.0")
    assert newest.pinned_revision == f"catalog:{workflow_id}@1.2.0"
    # COMFY-0482-PICKER: a VIDEO-01 copy has the governance of the version it copies (approved copies of approved ones).
    video_01 = {(w, v): b for w, b, v in COMFY_048_VERSIONS}
    for version in registry.list_versions(workflow_id):
        if (workflow_id, version) in FRAMES_VARIANTS.values():  # ANIMATE2-FRAMES-OUT
            assert _spec(workflow_id, version).governance_state == "experimental"
            continue
        expected = EXPECTED_GOVERNANCE[(workflow_id, video_01.get((workflow_id, version), version))]
        if (workflow_id, version) in COMFY_048_OWNER_APPROVED:
            expected = "approved"  # COMFY-0482-APPROVE
        assert _spec(workflow_id, version).governance_state == expected


@pytest.mark.parametrize("workflow_id", WORKFLOW_IDS)
def test_only_version_identity_and_qualification_provenance_differ_from_1_1_0(
    workflow_id: str,
) -> None:
    older = _spec(workflow_id, "1.1.0").to_dict()
    newest = _spec(workflow_id, "1.2.0").to_dict()

    expected = {
        "workflow_version",
        "pinned_revision",
        "backend_defaults.provenance.qualification",
        "backend_defaults.provenance.comfyui_version",
        "backend_defaults.provenance.comfyui_revision",
    }
    if workflow_id == WAN_ID:
        expected |= (
            GOVERNANCE_FIELDS  # the promoted version also drops "Experimental" from its text
        )
    assert _differences(older, newest) == expected


@pytest.mark.parametrize("workflow_id", WORKFLOW_IDS)
def test_graph_model_hashes_controls_and_readiness_floors_are_unchanged(workflow_id: str) -> None:
    older = _spec(workflow_id, "1.1.0")
    newest = _spec(workflow_id, "1.2.0")

    assert _digest(newest.backend_defaults["prompt_template"]) == _digest(
        older.backend_defaults["prompt_template"]
    )
    assert (
        _digest(newest.backend_defaults["prompt_template"])
        == HISTORICAL_TEMPLATE_SHA256[(workflow_id, "1.1.0")]
    )
    assert (
        newest.backend_defaults["provenance"]["files"]
        == older.backend_defaults["provenance"]["files"]
    )
    assert newest.dependency_specs == older.dependency_specs
    assert newest.input_bindings == older.input_bindings
    # Readiness floors are not lowered, and the launch requirement stays.
    assert (
        newest.backend_defaults["resource_readiness"]
        == older.backend_defaults["resource_readiness"]
    )
    assert newest.backend_defaults["resource_readiness"]["min_available_to_comfy_vram_mib"] == 10000
    assert newest.backend_defaults["resource_readiness"]["min_available_ram_gb"] == 16.0
    assert newest.backend_defaults["runtime_policy"] == older.backend_defaults["runtime_policy"]
    assert (
        newest.backend_defaults["frame_count_policy"]
        == older.backend_defaults["frame_count_policy"]
    )
    assert newest.backend_defaults.get("history_timeout_seconds") == older.backend_defaults.get(
        "history_timeout_seconds"
    )
    if workflow_id != WAN_ID:
        assert (
            newest.backend_defaults["operator_controls"]
            == older.backend_defaults["operator_controls"]
        )
        assert (
            newest.backend_defaults["provenance"]["qualified_graph_sha256"]
            == (older.backend_defaults["provenance"]["qualified_graph_sha256"])
        )


def test_new_provenance_records_the_runtime_it_was_qualified_on() -> None:
    # COMFY-0482-HOME: the contract moved to 0.48.2; these 1.2.0 records stay the 0.38.0 runtime they were qualified on.
    upstream = {"version": "0.38.0", "revision": "6b747c0428c343e1417219641db93a4fb7cb69ae"}

    for provenance in (WAN22_RUNTIME_PROVENANCE, WAN_ANIMATE2_RUNTIME_PROVENANCE):
        assert provenance["comfyui_version"] == upstream["version"]
        assert provenance["comfyui_revision"] == upstream["revision"]
        assert "PR-COMFY-RUNTIME-100" in provenance["qualification"]
    for workflow_id in WORKFLOW_IDS:
        newest = _spec(workflow_id, "1.2.0")
        required = set(newest.backend_defaults["runtime_policy"].get("required_launch_flags") or [])
        assert required <= set(
            MANIFEST["launch_policy"]["required_flags"]
        )  # the runtime launches with them


@pytest.mark.parametrize("workflow_id", [WAN_ANIMATE2_PROMPT_ID, WAN_ANIMATE2_DRIVE_ID])
def test_animate2_new_versions_keep_the_pinned_files_and_the_qualified_graph_hash(
    workflow_id: str,
) -> None:
    provenance = _spec(workflow_id, "1.2.0").backend_defaults["provenance"]

    assert provenance["qualified_graph_sha256"] == (
        "9ef8dae44d330e5af05c70fccd02d86d0855b4fb983d1913f8f7f8a012c3928c"
    )
    assert provenance["files"]["wan_animate_2_distill_int8_convrot.safetensors"].startswith(
        "d2e566ecac3f164c"
    )


# --- Actual-runtime identity (observed, recorded in metadata only) -----------------------------


def test_actual_runtime_identity_reads_the_servers_own_report_and_omits_what_it_lacks() -> None:
    stats = {
        "system": {
            "comfyui_version": "0.38.0",
            "python_version": "3.13.16 (tags/v3.13.16:cbc944f, Sep 30 2026) [MSC v.1944 64 bit (AMD64)]",
            "pytorch_version": "2.14.0+cu130",
            "required_frontend_version": "1.53.6",
            "argv": ["--do-not-record"],
        }
    }

    assert _actual_runtime_identity(stats) == {
        "comfyui_version": "0.38.0",
        "python_version": "3.13.16",
        "pytorch_version": "2.14.0+cu130",
        "required_frontend_version": "1.53.6",
    }
    assert _actual_runtime_identity({"system": {"comfyui_version": "0.38.0"}}) == {
        "comfyui_version": "0.38.0"
    }
    for unusable in ({}, {"system": None}, {"system": "x"}, None, "stats", []):
        assert _actual_runtime_identity(unusable) == {}


def test_the_frontend_is_recorded_only_as_the_requirement_the_server_reported() -> None:
    reported = {"system": {"required_frontend_version": "1.53.6"}}

    identity = _actual_runtime_identity(reported)

    # The source field is a compatibility requirement, not the frontend actually serving the request:
    # it keeps its own name, and nothing named or implying an installed/served frontend is invented.
    assert identity == {"required_frontend_version": "1.53.6"}
    assert "frontend_version" not in identity
    # Absent stays absent: no requirement reported, no frontend key at all.
    assert _actual_runtime_identity(
        {"system": {"comfyui_version": "0.38.0", "required_frontend_version": ""}}
    ) == {"comfyui_version": "0.38.0"}


def test_a_job_records_the_reported_frontend_requirement_under_its_truthful_key(tmp_path) -> None:
    stats = _stats(free_mib=11000)
    stats["system"] = {"comfyui_version": "0.38.0", "required_frontend_version": "1.53.6"}
    client = _FakeComfy(tmp_path, stats=stats)

    result = _backend(client).execute(SimpleNamespace(), _request(tmp_path, opt_in=True))

    assert result.backend_metadata["actual_runtime"] == {
        "comfyui_version": "0.38.0",
        "required_frontend_version": "1.53.6",
    }
    [manifest_file] = list((tmp_path / "run").glob("manifests/*.json"))
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert manifest["actual_runtime"]["required_frontend_version"] == "1.53.6"
    assert "frontend_version" not in manifest["actual_runtime"]


def test_a_job_records_the_runtime_that_actually_served_it(tmp_path) -> None:
    stats = _stats(free_mib=11000)
    stats["system"] = {"comfyui_version": "0.38.0", "pytorch_version": "2.14.0+cu130"}
    client = _FakeComfy(tmp_path, stats=stats)

    result = _backend(client).execute(SimpleNamespace(), _request(tmp_path, opt_in=True))

    assert result.backend_metadata["actual_runtime"] == {
        "comfyui_version": "0.38.0",
        "pytorch_version": "2.14.0+cu130",
    }
    [manifest_file] = list((tmp_path / "run").glob("manifests/*.json"))
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert manifest["actual_runtime"]["comfyui_version"] == "0.38.0"  # recorded for any version run


def test_a_server_that_reports_nothing_adds_no_runtime_record(tmp_path) -> None:
    client = _FakeComfy(tmp_path)  # stats carry devices only

    result = _backend(client).execute(SimpleNamespace(), _request(tmp_path, opt_in=True))

    assert "actual_runtime" not in result.backend_metadata
