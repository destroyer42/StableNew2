"""The AI worker may run any patch of the approved major.minor; everything else fails closed."""

import json

import pytest

from src.ai_assist.contracts import OutcomeCode
from src.ai_assist.remote_preview import (
    ENDPOINT,
    SETTINGS_NAME,
    RemoteApproval,
    disable_remote_preview,
    enable_remote_preview,
    read_remote_settings,
    select_remote_model,
    write_remote_approval,
)
from src.ai_assist.worker_pins import RUNTIME_VERSION, version_in_range

from .test_remote_preview import APPROVAL, LFM, Worker, assist_request, service_for

MAJOR, MINOR, PATCH = map(int, RUNTIME_VERSION.split("."))
OLDER = f"{MAJOR}.{MINOR}.{PATCH - 1}"
NEWER = f"{MAJOR}.{MINOR}.{PATCH + 1}"
BELOW = f"{MAJOR}.{MINOR - 1}.{PATCH}"
ABOVE = f"{MAJOR}.{MINOR + 1}.0"
SERIES = f"{MAJOR}.{MINOR}"
REFUSED = [
    BELOW,
    ABOVE,
    f"{MAJOR + 1}.{MINOR}.{PATCH}",
    f"{SERIES}{PATCH}",
    f"{SERIES}0.1",
    SERIES,
    f"{SERIES}.",
    f"{SERIES}.x",
    f"{SERIES}.01",
    f"{SERIES}.-1",
    f"{SERIES}.1.2",
    f"{SERIES}.\u0661",
    f"{RUNTIME_VERSION}-rc1",
    f"{RUNTIME_VERSION}+build",
    f"{RUNTIME_VERSION}\n",
    f" {RUNTIME_VERSION}",
    f"v{RUNTIME_VERSION}",
    "",
    None,
    0.4,
    [RUNTIME_VERSION],
]


@pytest.mark.parametrize("version", [f"{SERIES}.0", OLDER, RUNTIME_VERSION, NEWER])
def test_any_patch_of_the_approved_minor_is_accepted(version):
    assert version_in_range(version)
    assert RemoteApproval(ENDPOINT, APPROVAL.model, APPROVAL.digest, version).version == version


@pytest.mark.parametrize("version", REFUSED)
def test_anything_else_is_refused_as_an_approval(version):
    assert not version_in_range(version)
    with pytest.raises(ValueError):
        RemoteApproval(ENDPOINT, APPROVAL.model, APPROVAL.digest, version)


@pytest.mark.parametrize("version", [OLDER, NEWER])
def test_a_worker_on_another_patch_answers_and_the_record_names_its_exact_version(
    installation, version
):
    worker = Worker()
    worker.version = version
    service, spy, remote = service_for(installation, worker)
    outcome = service.run(assist_request())
    assert outcome.ok and spy.calls == 0
    assert outcome.details["runtime_build_id"] == f"ollama-{version}"
    assert remote.validate_delivery(outcome).ok
    records = [
        json.loads(line)
        for path in installation.root.rglob("*.jsonl")
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert [row["runtime_build_id"] for row in records] == [f"ollama-{version}"]


@pytest.mark.parametrize("version", REFUSED)
def test_a_worker_outside_the_range_gets_no_prompt(installation, version):
    worker = Worker()
    worker.version = version
    service, spy, _ = service_for(installation, worker)
    outcome = service.run(assist_request())
    assert (outcome.code, outcome.reason) == (
        OutcomeCode.INTEGRITY_FAILED,
        "remote_identity_mismatch",
    )
    assert worker.calls == [("/api/version", None)] and spy.calls == 0


def test_a_worker_that_reports_no_version_gets_no_prompt(installation):
    worker = Worker()
    service, spy, remote = service_for(installation, worker)
    answer = worker.__call__
    remote._transport = lambda path, *rest: (
        (200, b"{}") if path == "/api/version" else answer(path, *rest)
    )
    outcome = service.run(assist_request())
    assert outcome.code is OutcomeCode.INTEGRITY_FAILED
    assert worker.calls == [] and spy.calls == 0


@pytest.mark.parametrize("build", [f"ollama-{ABOVE}", RUNTIME_VERSION, "", None])
def test_a_result_naming_a_version_outside_the_range_is_not_delivered(installation, build):
    service, _, remote = service_for(installation, Worker())
    outcome = service.run(assist_request())
    outcome.details["runtime_build_id"] = build
    refused = remote.validate_delivery(outcome)
    assert refused.code is OutcomeCode.INTEGRITY_FAILED and refused.suggestion is None


def _stored(schema: int, version: object) -> str:
    if schema == 1:
        approval = {
            "endpoint": ENDPOINT,
            "model": APPROVAL.model,
            "digest": APPROVAL.digest,
            "version": version,
        }
        return json.dumps({"schema": 1, "preferred": True, "approval": approval})
    return json.dumps(
        {
            "schema": 2,
            "preferred": True,
            "endpoint": ENDPOINT,
            "version": version,
            "approvals": {APPROVAL.model: APPROVAL.digest, LFM.model: LFM.digest},
            "active_model": "default",
        }
    )


@pytest.mark.parametrize("schema", [1, 2])
def test_an_approval_stored_under_an_older_patch_stays_valid_and_keeps_its_version(
    tmp_path, schema
):
    path = tmp_path / SETTINGS_NAME
    path.write_text(_stored(schema, OLDER), encoding="utf-8")
    settings = read_remote_settings(tmp_path)
    assert not settings.damaged and settings.approval is not None
    assert settings.approval.version == OLDER
    disable_remote_preview(tmp_path)
    enable_remote_preview(tmp_path)
    assert read_remote_settings(tmp_path).approval == settings.approval
    if schema == 2:
        select_remote_model(tmp_path, settings.approvals[1])
        assert read_remote_settings(tmp_path).approval == settings.approvals[1]
    write_remote_approval(tmp_path, APPROVAL)
    assert json.loads(path.read_bytes())["version"] == RUNTIME_VERSION


@pytest.mark.parametrize("schema", [1, 2])
@pytest.mark.parametrize("version", REFUSED)
def test_a_stored_approval_outside_the_range_reads_as_damaged(tmp_path, schema, version):
    (tmp_path / SETTINGS_NAME).write_text(_stored(schema, version), encoding="utf-8")
    settings = read_remote_settings(tmp_path)
    assert settings.damaged and settings.preferred and settings.approval is None
