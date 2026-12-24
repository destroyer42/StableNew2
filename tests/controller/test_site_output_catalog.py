from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.app.site_output_catalog import SiteOutputCatalog, SiteOutputError
from src.app.site_queue_bridge import SiteSession
from src.gui import site_connection_dialog
from src.video.video_eval_ratings_store import (
    MOTION_RATING_COLUMNS,
    RATING_COLUMNS,
    load_ratings,
    render_csv,
)
from src.video.video_eval_rubric import MOTION_COLUMNS, MOTION_RUBRIC_VERSION
from src.video.video_eval_run import RUN_SCHEMA
from tests.controller.test_site_queue_bridge import request

RUN_ID = "20261116_134153_example_a19ba141"


def _save(path: Path, contents: dict) -> None:
    path.write_text(json.dumps(contents), encoding="utf-8")


@pytest.fixture
def report(tmp_path):
    output = tmp_path / "output"
    directory = output / "video_eval" / RUN_ID
    directory.mkdir(parents=True)
    (output / "source.png").write_bytes(b"source")
    (output / "clip.mp4").write_bytes(b"clip")
    private = tmp_path / "private.png"
    private.write_bytes(b"private")

    jobs = [
        {"job_id": "first", "case_id": "case-one", "arm_id": "baseline"},
        {"job_id": "second", "case_id": "case-two", "arm_id": "baseline"},
    ]
    manifest = {
        "schema": RUN_SCHEMA,
        "run_id": RUN_ID,
        "arms": [{"arm_id": "baseline", "label": "Baseline"}],
        "cases": [
            {
                "case_id": "case-one",
                "image": str(output / "source.png"),
                "image_sha256": hashlib.sha256(b"source").hexdigest(),
                "prompt": "private prompt",
            },
            {
                "case_id": "case-two",
                "image": str(private),
                "image_sha256": hashlib.sha256(b"private").hexdigest(),
            },
        ],
        "jobs": jobs,
    }
    metrics = {
        "schema": "stablenew.video-eval-report.v1",
        "run_id": RUN_ID,
        "cells": [
            {
                **job,
                "state": "playable",
                "path": "output/clip.mp4",
                "artifact_sha256": hashlib.sha256(b"clip").hexdigest(),
            }
            for job in jobs
        ],
    }
    _save(directory / "run.json", manifest)
    _save(directory / "metrics.json", metrics)
    (directory / "index.html").write_text("<script>bad()</script>", encoding="utf-8")
    (output / "video_eval" / "20261117_130000_incomplete").mkdir()
    return output, directory, metrics


def test_site_reports_and_reads_only_hash_matched_media_from_approved_folder(report):
    output, _directory, _metrics = report
    catalog = SiteOutputCatalog(output)
    assert catalog.list_runs() == [RUN_ID]
    view = catalog.get_run(RUN_ID)
    assert "private" not in json.dumps(view)
    one, two = view["clips"]
    assert one["case"] == "case-one"
    assert catalog.read_media(one["clip"]) == ("video/mp4", b"clip")
    assert catalog.read_media(one["source"]) == ("image/png", b"source")
    assert two["source"] is None
    with pytest.raises(SiteOutputError, match="unknown_media"):
        catalog.read_media("index.html")
    (output / "clip.mp4").write_bytes(b"different")
    with pytest.raises(SiteOutputError, match="media_changed"):
        catalog.read_media(one["clip"])


def test_motion_review_preserves_partial_ratings_and_checks_driving_evidence(report):
    output, directory, metrics = report
    path = directory / "ratings.csv"
    run_path = directory / "run.json"
    manifest = json.loads(run_path.read_text())
    first, second = manifest["jobs"]
    original = directory.parent.parent.parent / "private-driver.mp4"
    original.write_bytes(b"original")
    driver = output / "driver.mp4"
    driver.write_bytes(b"driver")
    original_hash = hashlib.sha256(b"original").hexdigest()
    driver_hash = hashlib.sha256(b"driver").hexdigest()
    context = "a" * 64
    first["motion"] = {
        "driver_original_path": str(original),
        "driver_original_sha256": original_hash,
        "driver_effective_path": str(driver),
        "driver_effective_sha256": driver_hash,
    }
    manifest["cases"][0]["motion"] = {"action": "Head turn", "expected_outcome": "Turns left"}
    _save(run_path, manifest)
    artifact = metrics["cells"][0]["artifact_sha256"]
    metrics["motion_evaluation"] = {"rubric_version": MOTION_RUBRIC_VERSION}
    metrics["identity_assessment"] = {
        "cells": [
            {
                **first,
                "artifact_sha256": artifact,
                "motion": {
                    "integrity": "verified_comparable",
                    "driver_original_sha256": original_hash,
                    "driver_effective_sha256": driver_hash,
                    "driving_context_sha256": context,
                },
            }
        ]
    }
    _save(directory / "metrics.json", metrics)
    first_key = {key: first[key] for key in ("case_id", "arm_id", "job_id")}
    row = {
        **first_key,
        "requested_action": "achieved",
        "source_fidelity_1_to_5": "4",
        "artifact_sha256": artifact,
        "operator_extra": "Keep",
    }
    header = (*RATING_COLUMNS, *MOTION_RATING_COLUMNS, "operator_extra")
    path.write_bytes(render_csv(header, [row, {**second, "notes": "Another clip"}]).encode())
    cat = SiteOutputCatalog(output)
    view = cat.get_run(RUN_ID, review=True)
    clip = view["clips"][0]
    assert clip["motion"]["original_driver"] is None
    assert str(original) not in json.dumps(view)
    assert cat.read_media(clip["motion"]["driver"]) == ("video/mp4", b"driver")
    assert "motion" not in view["clips"][1]
    judgments = {
        "subject_attachment": "correct_subject",
        "motion_fidelity_1_to_5": "4",
        "action_timing": "minor_difference",
        "root_displacement": "not_applicable",
        "motion_comments": "First phase late.\nComparison still useful.",
    }
    body = {
        **first_key,
        "scope": cat.scope,
        "revision": view["revision"],
        "source_sha256": clip["source_sha256"],
        "artifact_sha256": artifact,
        "driving_context_sha256": context,
        "rebind": False,
        "judgments": judgments,
        "sync": {
            "root": view["rating_root"],
            "base": dict.fromkeys(judgments, ""),
            "base_artifact_sha256": artifact,
            "operation": "c" * 32,
            "actor_time": "2026-11-25T08:00:00.000Z",
        },
    }
    before = path.read_bytes()
    with pytest.raises(SiteOutputError, match="invalid_rating"):
        cat.save_rating(RUN_ID, {**body, "judgments": {**judgments, "action_timing": "late"}})
    with pytest.raises(SiteOutputError, match="motion_context_changed"):
        cat.save_rating(RUN_ID, {**body, "driving_context_sha256": "b" * 64})
    assert path.read_bytes() == before
    assert cat.save_rating(RUN_ID, body)["saved"]
    loaded = load_ratings(path)
    saved, other = loaded.rows
    assert all(saved[key] == value for key, value in {**row, **judgments}.items())
    assert saved["driving_context_sha256"] == context
    assert saved["rubric_version"] == MOTION_RUBRIC_VERSION
    assert other["notes"] == "Another clip"
    assert (
        cat.get_run(RUN_ID, review=True)["clips"][0]["rating"]["action_timing"]
        == "minor_difference"
    )
    on_disk = path.read_bytes()
    assert cat.save_rating(RUN_ID, body)["saved"]
    assert path.read_bytes() == on_disk

    new_context = "d" * 64
    metrics["identity_assessment"]["cells"][0]["motion"]["driving_context_sha256"] = new_context
    _save(directory / "metrics.json", metrics)
    with pytest.raises(SiteOutputError, match="motion_context_changed"):
        cat.save_rating(RUN_ID, body)

    updated_view = cat.get_run(RUN_ID, review=True)
    updated_body = {
        **{key: value for key, value in body.items() if key != "sync"},
        "revision": updated_view["revision"],
        "driving_context_sha256": new_context,
        "judgments": {"action_timing": "major_difference"},
    }
    with pytest.raises(SiteOutputError, match="rereview_required"):
        cat.save_rating(RUN_ID, updated_body)
    assert path.read_bytes() == on_disk
    updated_body.update(
        rebind=True,
        judgments={
            **dict.fromkeys(MOTION_COLUMNS, ""),
            "requested_action": "achieved",
            "action_timing": "major_difference",
        },
    )
    assert cat.save_rating(RUN_ID, updated_body)["saved"]
    saved = load_ratings(path).rows[0]
    assert saved["source_fidelity_1_to_5"] == "4"
    assert saved["operator_extra"] == "Keep"
    assert saved["subject_attachment"] == ""
    assert saved["driving_context_sha256"] == new_context
    assert saved["action_timing"] == "major_difference"
    on_disk = path.read_bytes()
    driver.write_bytes(b"changed")
    with pytest.raises(SiteOutputError, match="media_changed"):
        cat.save_rating(RUN_ID, updated_body)
    assert path.read_bytes() == on_disk


def test_durable_video_edits_merge_fields_and_replay_without_reapplying(report):
    output, directory, _metrics = report
    path = directory / "ratings.csv"
    first = {"case_id": "case-one", "arm_id": "baseline", "job_id": "first"}
    second = {"case_id": "case-two", "arm_id": "baseline", "job_id": "second"}
    path.write_bytes(render_csv(RATING_COLUMNS, [first, second]).encode())
    catalog = SiteOutputCatalog(output)
    view = catalog.get_run(RUN_ID, review=True)
    clip = view["clips"][0]
    body = {
        **first,
        "scope": catalog.scope,
        "revision": view["revision"],
        "source_sha256": clip["source_sha256"],
        "artifact_sha256": clip["artifact_sha256"],
        "rebind": False,
        "judgments": {"notes": "Phone note"},
        "sync": {
            "root": view["rating_root"],
            "base": {"notes": ""},
            "base_artifact_sha256": "",
            "operation": "a" * 32,
            "actor_time": "2026-11-18T19:07:00.123Z",
        },
    }
    assert catalog.save_rating(RUN_ID, body)["saved"]
    catalog.revoke()
    new = SiteOutputCatalog(output)
    second_patch = {
        **body,
        "scope": new.scope,
        "judgments": {"requested_action": "achieved"},
        "sync": {**body["sync"], "base": {"requested_action": ""}, "operation": "b" * 32},
    }
    assert new.save_rating(RUN_ID, second_patch)["saved"]
    row = load_ratings(path).keyed()[("case-one", "baseline", "first")]
    assert row["notes"] == "Phone note"
    assert row["requested_action"] == "achieved"
    assert body["sync"]["actor_time"] in row["site_rating_receipts"]
    intervening = {
        **body,
        "scope": new.scope,
        "judgments": {"notes": "Changed on PC"},
        "sync": {**body["sync"], "base": {"notes": "Phone note"}, "operation": "c" * 32},
    }
    assert new.save_rating(RUN_ID, intervening)["saved"]
    on_disk = path.read_bytes()
    assert new.save_rating(RUN_ID, {**body, "scope": new.scope})["saved"]
    assert path.read_bytes() == on_disk
    conflict = {**body, "scope": new.scope, "sync": {**body["sync"], "operation": "d" * 32}}
    assert new.save_rating(RUN_ID, conflict)["conflict"] == {"notes": "Changed on PC"}
    assert path.read_bytes() == on_disk
    with pytest.raises(SiteOutputError, match="output_folder_changed"):
        new.save_rating(RUN_ID, {**conflict, "sync": {**conflict["sync"], "root": "0" * 64}})
    (output / "source.png").write_bytes(b"changed")
    with pytest.raises(SiteOutputError, match="media_changed"):
        new.save_rating(RUN_ID, conflict)
    assert path.read_bytes() == on_disk


def test_report_must_match_manifest_and_current_folder_grant(report):
    output, directory, metrics = report
    session = SiteSession()
    options = {"token": session.code}
    route = "/v1/output/runs"
    assert request(session, "GET", route, **options)[0] == 403
    session.set_output_folder(output)
    assert request(session, "OPTIONS", route)[0] == 204
    assert request(session, "GET", route, **options)[2] == {"runs": [RUN_ID]}
    assert request(session, "GET", route + "/" + RUN_ID, **options)[0] == 200
    assert request(session, "GET", route + "/../secret", **options)[0] == 404
    metrics["cells"][0]["arm_id"] = "mismatched"
    _save(directory / "metrics.json", metrics)
    assert request(session, "GET", route + "/" + RUN_ID, **options)[2] == {
        "error": "invalid_report"
    }
    session.set_output_folder(None)
    assert request(session, "GET", route, **options)[2] == {"error": "output_folder_not_shared"}
    session.revoke()
    assert request(session, "GET", route, **options)[0] == 401


def test_paired_review_saves_one_exact_row_and_conflicts_on_stale_bytes(report):
    output, directory, _metrics = report
    csv_path = directory / "ratings.csv"
    header = (*RATING_COLUMNS, "operator_extra")
    rows = [
        {"case_id": "case-one", "arm_id": "baseline", "job_id": "first", "operator_extra": "Keep"},
        {"case_id": "case-two", "arm_id": "baseline", "job_id": "second", "notes": "Other clip"},
        {"notes": "Keyless observation"},
    ]
    csv_path.write_bytes(render_csv(header, rows).encode())
    session = SiteSession()
    session.set_output_folder(output)
    auth = {"token": session.code}
    route = f"/v1/output/review/{RUN_ID}"
    status, _, loaded = request(session, "GET", route, **auth)
    assert status == 200
    assert str(output) not in json.dumps(loaded)
    clip = loaded["clips"][0]
    assert clip["rating"]["notes"] == ""
    body = {
        "case_id": clip["case"],
        "arm_id": clip["arm_id"],
        "job_id": clip["job_id"],
        "scope": loaded["scope"],
        "revision": loaded["revision"],
        "artifact_sha256": clip["artifact_sha256"],
        "source_sha256": clip["source_sha256"],
        "rebind": False,
        "judgments": {"requested_action": "achieved", "notes": "Café\nSecond line"},
    }

    def save(payload):
        return request(
            session, "POST", route + "/rating", body=json.dumps(payload).encode(), **auth
        )

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(
            workers.map(
                save,
                [
                    body,
                    {
                        **body,
                        "judgments": {
                            "requested_action": "partially_achieved",
                            "notes": "Alternative",
                        },
                    },
                ],
            )
        )
    assert sorted(result[0] for result in results) == [200, 409]
    receipt = next(result[2] for result in results if result[0] == 200)
    assert receipt["saved"]
    assert receipt["revision"] == hashlib.sha256(csv_path.read_bytes()).hexdigest()
    saved = load_ratings(csv_path)
    assert saved.rows[0]["operator_extra"] == "Keep"
    assert saved.rows[0]["artifact_sha256"] == clip["artifact_sha256"]
    assert saved.rows[1]["notes"] == "Other clip"
    assert saved.keyless[0]["notes"] == "Keyless observation"
    winner = (
        body
        if results[0][0] == 200
        else {
            **body,
            "judgments": {"requested_action": "partially_achieved", "notes": "Alternative"},
        }
    )
    assert save(winner)[2] == receipt  # acknowledgement lost and retried
    (output / "source.png").write_bytes(b"source changed after opening")
    assert save({**body, "revision": receipt["revision"]})[2] == {"error": "media_changed"}
    assert load_ratings(csv_path) == saved
    session.set_output_folder(None)
    assert save(body)[0] == 403


def test_operator_site_registers_a_visible_toolbar_button_without_opening_connection(monkeypatch):
    native_dialog = Mock()
    monkeypatch.setattr(
        site_connection_dialog, "SiteConnectionDialog", Mock(return_value=native_dialog)
    )
    button = Mock()
    constructor = Mock(return_value=button)
    monkeypatch.setattr(site_connection_dialog.ttk, "Button", constructor)
    header = Mock()
    header.grid_size.return_value = (8, 1)

    root = Mock()
    site_connection_dialog.install_site_connection_control(root, Mock(), header)

    constructor.assert_called_once_with(
        header, text="Operator Site", style="Secondary.TButton", command=native_dialog.open
    )
    button.grid.assert_called_once_with(row=0, column=8, padx=4, pady=4)
    native_dialog.open.assert_not_called()
    native_dialog.start_default.assert_not_called()
    root.after.assert_not_called()  # SITE-OFF-DEFAULT: nothing is scheduled either


def test_site_routes_one_selected_slot_to_the_existing_empty_desktop_draft(tmp_path):
    from src.app.site_pack_catalog import SitePackCatalog
    from src.controller.app_controller import AppController
    from src.gui.app_state_v2 import AppStateV2
    from src.gui.site_connection_dialog import PreviewQueueConnection
    from src.utils.prompt_packs import PromptPackInfo

    pack = tmp_path / "two_slots.json"
    _save(
        pack,
        {
            "schema_version": 1,
            "pack_data": {"name": "two_slots", "slots": [{"text": "first"}, {"text": "second"}]},
            "preset_data": {},
        },
    )
    app = AppController(main_window=None, threaded=False, pipeline_runner=None)
    app.app_state = AppStateV2()
    app._packs_dir = tmp_path
    app.packs = [PromptPackInfo("two_slots", pack)]
    session = SiteSession()
    session.share_packs(SitePackCatalog(tmp_path, app.packs))
    confirmation = Mock(return_value=True)
    connection = PreviewQueueConnection(app, session, Mock(), confirmation)
    auth = {"token": session.code}
    packs = request(session, "GET", "/v1/promptpacks", **auth)[2]["packs"]
    key = packs[0]["id"]
    description = request(session, "GET", f"/v1/promptpacks/{key}", **auth)[2]
    body = json.dumps({"pack_id": key, "revision": description["revision"], "slots": [1]}).encode()
    assert request(session, "POST", "/v1/prepare", body=body, **auth)[0] == 202
    assert app.app_state.job_draft.packs == []
    connection.tick()
    confirmation.assert_called_once()
    assert session.preparation()["state"] == "draft_added"
    assert [entry.pack_row_index for entry in app.app_state.job_draft.packs] == [1]
    assert request(session, "POST", "/v1/prepare", body=body, **auth)[0] == 202
    connection.tick()
    assert session.preparation()["state"] == "desktop_draft_open"
    confirmation.assert_called_once()


def test_remote_draft_revision_never_overwrites_native_draft():
    from src.contracts import PackJobEntry
    from src.gui.app_state_v2 import AppStateV2

    state = AppStateV2()
    initial = state.preview_revision
    state.add_job_draft_part("desktop prompt", "")
    row = PackJobEntry("pack", "Pack", {})
    assert state.add_packs_to_job_draft([row], expected_empty_revision=initial) is False
    assert (
        state.add_packs_to_job_draft([row], expected_empty_revision=state.preview_revision) is False
    )
    assert state.job_draft.parts[0].positive_prompt == "desktop prompt"
    assert state.job_draft.packs == []
