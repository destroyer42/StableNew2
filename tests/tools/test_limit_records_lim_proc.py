"""LIM-PROC: the limit records, the refusal-policy check and the pin-change check (CPU only, no admission change).

The records (``src/image_backends/limit_records.json``, ``src/video/limit_records.json``) are metadata. These tests keep
them honest and make two process rules from ``docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md`` section 7
mechanical:

* a limit whose origin is qualification, resource or unknown but that refuses needs a stated ``refusal_reason``, or it is
  on ``KNOWN_REFUSALS_TO_CONVERT`` below. New ones fail; an entry that is converted or given a reason must be removed
  (so the list can only shrink);
* a change of the Forge, ComfyUI or torch pin or of the declared GPU or RAM class fails every record that
  depends on it until the record is re-confirmed (``confirmed_on``) or listed for re-qualification in the same pull
  request.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest

from tools.diagnostics import limit_records as lr

ROOT = Path(__file__).resolve().parents[2]

#: Today's refusals whose origin is qualification, resource or unknown and that carry no refusal_reason: "known, to be
#: converted" to a warning or a swap by later packages. It may only shrink (``test_the_known_refusal_list_only_shrinks``).
KNOWN_REFUSALS_TO_CONVERT: tuple[str, ...] = (
    "image_profile:flux1_dev_gguf@1/F1",
    "image_profile:flux1_dev_gguf@1/F2",
    "image_profile:flux1_dev_gguf@1/F4",
    "image_profile:flux1_schnell@1/F1",
    "image_profile:flux1_schnell@1/F4",
    "image_profile:flux2_klein_4b_fp8@2/K1",
    "image_profile:flux2_klein_4b_fp8@2/K3",
    "image_profile:flux2_klein_4b_fp8@2/K4",
    "image_profile:flux2_klein_4b_fp8@2/K5",
    "image_profile:flux2_klein_4b_fp8@2/K6",
    "image_profile:flux2_klein_4b_fp8@2/K7",
    "image_profile:ideogram4_nf4_diffusers@3/I1",
    "image_profile:ideogram4_nf4_diffusers@3/I3",
    "image_profile:ideogram4_nf4_diffusers@3/I4",
    "image_profile:ideogram4_nf4_diffusers@3/I5",
    "image_profile:qwen_image_20b_fp8@3/Q1",
    "image_profile:qwen_image_20b_fp8@3/Q4",
    "image_profile:qwen_image_20b_fp8@3/Q7",
    "image_profile:qwen_image_21_int8_comfy@1/Q1",
    "image_profile:qwen_image_21_int8_comfy@1/Q5",
    "image_profile:qwen_image_21_int8_comfy@1/Q7",
    "image_profile:qwen_image_21_turbo_int8_comfy@1/Q1",
    "image_profile:qwen_image_21_turbo_int8_comfy@1/Q5",
    "image_profile:qwen_image_21_turbo_int8_comfy@1/Q7",
    "image_profile:z_image_turbo_bf16@5/Z10",
    "image_profile:z_image_turbo_bf16@5/Z2",
    "image_profile:z_image_turbo_bf16@5/Z3",
    "image_profile:z_image_turbo_bf16@5/Z8",
    "image_profile:z_image_turbo_bf16@5/Z9b",
    "image_profile:z_image_turbo_fp8_scaled@6/Z10",
    "image_profile:z_image_turbo_fp8_scaled@6/Z2",
    "image_profile:z_image_turbo_fp8_scaled@6/Z3",
    "image_profile:z_image_turbo_fp8_scaled@6/Z8",
    "image_profile:z_image_turbo_fp8_scaled@6/Z9b",
    "surface:executor_stage_bounds@-/S6",
    "surface:forge_sdxl_controlnet@-/S4",
    "surface:motion_source_preparation@-/V37",
    "surface:sdxl_comfy_txt2img@-/S1",
    "surface:sdxl_comfy_txt2img@-/S2",
    "surface:sdxl_comfy_txt2img@-/S3",
    "surface:seedvr2_upscale@-/V27",
    "surface:svd_native@-/V12",
    "surface:video_conditioning_controls@-/V18",
    "surface:video_finishing_caps@-/V13",
    "surface:video_sequences@-/V23",
    "surface:video_sequences@-/V24",
    "surface:video_sequences@-/V25",
    "surface:video_sequences@-/V26",
    "surface:video_sequences@-/V6",
    "surface:video_workflow_batch@-/V29",
    "surface:wan_helper_loras@-/V21",
    "video_workflow:ltx25_distilled_flf_v1@1.0.0/V11",
    "video_workflow:ltx25_distilled_flf_v1@1.0.0/V5",
    "video_workflow:ltx25_distilled_i2v_audio_v1@1.1.0/V11",
    "video_workflow:ltx25_distilled_i2v_audio_v1@1.1.0/V5",
    "video_workflow:ltx25_distilled_i2v_v1@1.1.0/V11",
    "video_workflow:ltx25_distilled_i2v_v1@1.1.0/V5",
    "video_workflow:wan22_fun_control_5b_canny_i2v_v1@1.1.0/V4",
    "video_workflow:wan22_fun_control_5b_canny_i2v_v1@1.1.0/V9",
    "video_workflow:wan22_fun_control_5b_pose_i2v_v1@1.0.0/V4",
    "video_workflow:wan22_fun_control_5b_pose_i2v_v1@1.0.0/V9",
    "video_workflow:wan22_i2v_a14b_4step_ck_v1@1.0.0/V1",
    "video_workflow:wan22_i2v_a14b_4step_ck_v1@1.0.0/V7",
    "video_workflow:wan22_i2v_a14b_4step_ck_v1@1.0.0/V8",
    "video_workflow:wan22_i2v_a14b_4step_full_picture_standard_v1@1.0.0/V1",
    "video_workflow:wan22_i2v_a14b_4step_full_picture_standard_v1@1.0.0/V8",
    "video_workflow:wan22_i2v_a14b_4step_full_picture_v1@1.1.0/V1",
    "video_workflow:wan22_i2v_a14b_4step_full_picture_v1@1.1.0/V8",
    "video_workflow:wan22_i2v_a14b_4step_v1@1.3.0/V1",
    "video_workflow:wan22_i2v_a14b_4step_v1@1.3.0/V7",
    "video_workflow:wan22_i2v_a14b_4step_v1@1.3.0/V8",
    "video_workflow:wan22_i2v_a14b_flf_v1@1.1.0/V1",
    "video_workflow:wan22_i2v_a14b_flf_v1@1.1.0/V8",
    "video_workflow:wan22_i2v_a14b_svi@1.3.0/V1",
    "video_workflow:wan22_i2v_a14b_svi@1.3.0/V8",
    "video_workflow:wan22_ti2v_5b_i2v_720p_v1@1.0.0/V2",
    "video_workflow:wan22_ti2v_5b_i2v_v1@1.3.0/V2",
    "video_workflow:wan22_ti2v_5b_i2v_v1@1.3.0/V9",
    "video_workflow:wan22_ti2v_5b_i2v_v1@1.4.0/V2",
    "video_workflow:wan_animate2_drive_i2v_v1@1.3.0/V3",
    "video_workflow:wan_animate2_drive_i2v_v1@1.3.0/V9",
    "video_workflow:wan_animate2_prompt_i2v_v1@1.2.0/V3",
    "video_workflow:wan_animate2_prompt_i2v_v1@1.2.0/V9",
)

#: Workflows that are retired (owner decision 2026-11-28, audit V40) and so carry no record.
RETIRED_WORKFLOWS = frozenset(
    {"hunyuan_video15_i2v_480p_8step_v1", "hunyuan_video15_i2v_480p_12step_v1"}
)

#: Audit limit ids with no record, and why: resolved by a merged package, retired, or an architecture invariant.
NO_RECORD = {
    "Z4": "ADetailer after txt2img only: superseded by v5 and v6 (LIM-IMAGE, ZIMAGE-FU 2)",
    "Z5": "ADetailer shift: the companion passes shift 9 (IMAGE_PIPELINE.md, companion 1.1.0)",
    "Q2": "Qwen 20B sizes: opened by v2 and v3 (LIM-QWEN)",
    "Q3": "Qwen 20B negative prompt: sent at cfg 4 on main, kept by v2 and v3 (LIM-QWEN)",
    "V20": "helper LoRAs in sequences: LIM-SEQ",
    "V39": "one video stage per job is an architecture invariant (AGENTS.md section 2), not a limit",
    "V40": "retired entries (evidence and owner decisions): nothing to re-check",
}


@pytest.fixture(scope="module")
def loaded() -> tuple[list[lr.LimitRecord], dict]:
    return lr.load_all(ROOT)


@pytest.fixture(scope="module")
def current() -> dict[str, str]:
    return lr.current_pins(ROOT)


def _image_profiles() -> set[tuple[str, int]]:
    from src.image_backends import (
        comfy_qwen_image_profile,
        diffusers_ideogram4_profile,
        forge_flux1_profile,
        forge_klein_profile,
        forge_zimage_profile,
    )

    published = [
        *forge_zimage_profile.ZIMAGE_PROFILES,
        forge_klein_profile.KLEIN_PROFILE_V1,
        forge_klein_profile.KLEIN_PROFILE_V2,
        forge_flux1_profile.FLUX1_DEV_PROFILE_V1,
        forge_flux1_profile.FLUX1_SCHNELL_PROFILE_V1,
        *diffusers_ideogram4_profile.IDEOGRAM4_PROFILES,
        *comfy_qwen_image_profile.QWEN_IMAGE_PROFILES,
        *comfy_qwen_image_profile.QWEN_IMAGE_20B_FP8_PROFILES,
    ]
    return {(profile.profile_id, int(profile.version)) for profile in published}


def _video_workflows() -> set[tuple[str, str]]:
    from src.video.workflow_catalog import build_builtin_workflow_specs

    return {(spec.workflow_id, spec.workflow_version) for spec in build_builtin_workflow_specs()}


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


# --- the files -------------------------------------------------------------------------------------------------------


def test_the_records_are_well_formed_and_honest(loaded) -> None:
    records, headers = loaded
    assert records, "no limit records were loaded"
    assert lr.structure_problems(records, headers, ROOT) == []


def test_every_record_names_a_published_version_that_is_on_main(loaded) -> None:
    records, _ = loaded
    images, workflows = _image_profiles(), _video_workflows()
    unknown = []
    for record in records:
        if (
            record.subject_kind == "image_profile"
            and (record.subject_id, record.subject_version) not in images
        ):
            unknown.append(record.label)
        if (
            record.subject_kind == "video_workflow"
            and (record.subject_id, record.subject_version) not in workflows
        ):
            unknown.append(record.label)
    assert unknown == [], f"records for versions that are not published on this branch: {unknown}"


def test_the_newest_version_of_every_profile_and_workflow_has_records(loaded) -> None:
    """A new profile or catalog version needs its limit records in the same pull request (old versions are never edited)."""

    records, _ = loaded
    have = {(r.subject_kind, r.subject_id, r.subject_version) for r in records}
    missing: list[str] = []
    newest_image: dict[str, int] = {}
    for profile_id, version in _image_profiles():
        newest_image[profile_id] = max(version, newest_image.get(profile_id, 0))
    for profile_id, version in sorted(newest_image.items()):
        if ("image_profile", profile_id, version) not in have:
            missing.append(f"image profile {profile_id} v{version}")
    newest_video: dict[str, str] = {}
    for workflow_id, version in _video_workflows():
        if workflow_id in RETIRED_WORKFLOWS:
            continue
        if workflow_id not in newest_video or _version_key(version) > _version_key(
            newest_video[workflow_id]
        ):
            newest_video[workflow_id] = version
    for workflow_id, version in sorted(newest_video.items()):
        if ("video_workflow", workflow_id, version) not in have:
            missing.append(f"workflow {workflow_id} {version}")
    assert missing == [], (
        f"add limit records (see the conventions in the records files) for: {missing}"
    )


def test_the_audit_tables_are_covered(loaded) -> None:
    """Every limit id in the audit's tables has a record or a stated reason it has none."""

    records, _ = loaded
    recorded = {re.sub(r"[a-z]+$", "", record.limit_id) for record in records}
    audit = (ROOT / "docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md").read_text(
        encoding="utf-8"
    )
    listed = set(re.findall(r"^\| ([ZKFIQSV]\d+) \|", audit, re.M))
    assert listed, "the audit tables were not found"
    assert sorted(listed - recorded - set(NO_RECORD)) == []
    assert sorted(set(NO_RECORD) & recorded) == [], (
        "a limit with a record no longer belongs in NO_RECORD"
    )


def test_the_records_are_never_an_admission_input() -> None:
    """Nothing under src/ reads a limit record: a record is metadata, never a second admission authority."""

    offenders = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "src").rglob("*.py")
        if "limit_records" in path.read_text(encoding="utf-8", errors="replace")
    ]
    assert offenders == [], f"application modules must not read limit records: {offenders}"


# --- the refusal policy ----------------------------------------------------------------------------------------------


def test_a_qualification_or_resource_limit_that_refuses_is_on_the_known_list_or_gives_a_reason(
    loaded,
) -> None:
    records, _ = loaded
    found = {record.label for record in lr.refusal_candidates(records)}
    new = sorted(found - set(KNOWN_REFUSALS_TO_CONVERT))
    assert new == [], (
        "these limits refuse although their origin is qualification, resource or unknown: warn (N1) or swap with a "
        "notice instead, or give the record a refusal_reason saying why it cannot. Do not add them to the known list: "
        f"{new}"
    )


def test_the_known_refusal_list_only_shrinks(loaded) -> None:
    records, _ = loaded
    found = {record.label for record in lr.refusal_candidates(records)}
    stale = sorted(set(KNOWN_REFUSALS_TO_CONVERT) - found)
    assert stale == [], (
        f"converted or reasoned limits must come off the known list (it only shrinks): {stale}"
    )
    assert list(KNOWN_REFUSALS_TO_CONVERT) == sorted(set(KNOWN_REFUSALS_TO_CONVERT)), (
        "keep it sorted, no repeats"
    )


def _record(**changes) -> lr.LimitRecord:
    values = {
        "domain": "image",
        "subject_kind": "image_profile",
        "subject_id": "p",
        "subject_version": 1,
        "subject_source": None,
        "runtime": "forge",
        "limit_id": "L1",
        "limit": "a limit",
        "origin": "qualification",
        "behaviour": "refusal",
        "evidence": {"ref": "AGENTS.md", "date": "2026-12-05", "kind": "physical_run"},
        "measured_on": {"forge_revision": "old", "gpu": "g", "ram": "r"},
        "confirmed_on": {},
        "review_trigger": "t",
        "depends_on": ("forge_revision", "gpu", "ram"),
        "requalify": None,
        "refusal_reason": None,
        "log_match": None,
    }
    values.update(changes)
    return lr.LimitRecord(**values)


def test_the_refusal_check_flags_each_origin_and_honours_a_reason() -> None:
    reason = {"reason": "the vendor card forbids it", "ref": "AGENTS.md"}
    flagged = [
        _record(origin="qualification"),
        _record(origin="resource"),
        _record(origin="unknown"),
    ]
    spared = [
        _record(origin="model"),
        _record(origin="backend"),
        _record(origin="licence"),
        _record(origin="safety"),
        _record(origin="qualification", refusal_reason=reason),
        _record(origin="qualification", behaviour="warning"),
        _record(origin="resource", behaviour="swap"),
    ]
    assert lr.refusal_candidates(flagged) == flagged
    assert lr.refusal_candidates(spared) == []


def test_the_structure_check_catches_invented_evidence_and_a_reason_that_cannot_stand() -> None:
    headers = {"image": {"requalification_lists": {}}}
    invented = _record(
        evidence={"ref": "docs/no/such/file.md", "date": "2026-12-05", "kind": "physical_run"}
    )
    unknown_with_a_ref = _record(
        evidence={"ref": "AGENTS.md", "date": "unknown", "kind": "unknown"}
    )
    bad_origin = _record(origin="vibes")
    reason_on_a_warning = _record(
        behaviour="warning", refusal_reason={"reason": "x", "ref": "AGENTS.md"}
    )
    for bad in (invented, unknown_with_a_ref, bad_origin, reason_on_a_warning):
        assert lr.structure_problems([bad], headers, ROOT), bad
    assert lr.structure_problems([_record()], headers, ROOT) == []


# --- the pins --------------------------------------------------------------------------------------------------------


def test_every_record_matches_todays_pins_and_declared_host_or_is_listed(loaded, current) -> None:
    records, headers = loaded
    assert lr.pin_problems(records, headers, current) == []


def test_current_pins_come_from_the_runtime_configs_and_the_declared_host(current) -> None:
    assert set(current) == set(lr.PIN_KEYS)
    assert re.fullmatch(r"[0-9a-f]{40}", current["forge_revision"])
    assert current["forge_torch"].startswith("2.") and current["comfy_torch"].startswith("2.")
    assert current["comfyui_version"].count(".") == 2
    assert current["gpu"] and current["ram"]
    host = lr._read_json(ROOT / lr.DECLARED_HOST)
    assert host["gpu"]["vram_mib"] == 12282


@pytest.mark.parametrize(
    ("key", "new"),
    [
        ("forge_revision", "f" * 40),
        ("forge_torch", "9.9.9+cu999"),
        ("comfyui_version", "9.9.9"),
        ("comfy_torch", "9.9.9+cu999"),
        ("gpu", "rtx_9090_48gb"),
        ("ram", "ram_96gb"),
    ],
)
def test_a_pin_or_host_change_fails_until_each_record_is_reconfirmed_or_listed(
    loaded, current, key, new
) -> None:
    records, headers = loaded
    changed = {**current, key: new}
    affected = [record for record in records if key in record.depends_on]
    assert affected, f"no record depends on {key}"
    problems = lr.pin_problems(records, headers, changed)
    assert len(problems) == len(affected)
    assert all(f"depends on {key}" in problem for problem in problems)
    # Re-confirming every affected record on the new value clears the failure ...
    reconfirmed = [
        replace(record, confirmed_on={**record.confirmed_on, key: new})
        if key in record.depends_on
        else record
        for record in records
    ]
    assert lr.pin_problems(reconfirmed, headers, changed) == []
    # ... and so does listing them against the new value in the same pull request.
    new_list = {"ref": "AGENTS.md", "against": {**current, key: new}}
    relisted_headers = {
        domain: {
            **header,
            "requalification_lists": {**header.get("requalification_lists", {}), "next": new_list},
        }
        for domain, header in headers.items()
    }
    relisted = [
        replace(record, requalify="next") if key in record.depends_on else record
        for record in records
    ]
    assert lr.pin_problems(relisted, relisted_headers, changed) == []


def test_a_list_made_against_an_older_value_does_not_excuse_a_newer_change() -> None:
    now = dict.fromkeys(lr.PIN_KEYS, "x") | {"forge_revision": "new", "gpu": "g", "ram": "r"}
    lists = {
        "image": {
            "requalification_lists": {
                "L": {"against": {"forge_revision": "mid", "gpu": "g", "ram": "r"}}
            }
        }
    }
    assert lr.pin_problems([_record(requalify="L")], lists, now)
    lists["image"]["requalification_lists"]["L"]["against"]["forge_revision"] = "new"
    assert lr.pin_problems([_record(requalify="L")], lists, now) == []
    # A record with no recorded measurement is never current; only a list can carry it.
    assert lr.pin_problems([_record(measured_on={})], {"image": {}}, now)
