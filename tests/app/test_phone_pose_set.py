"""REFPACK-POSE-SET on the phone: the ``pose_set`` control and section.

Hermetic: the request goes through the real RG-140 steps (``GatewayActions``) against a fake gateway that checks every
payload against the schema; the pictures are drawn into a temp folder (no GPU, backend or display).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.app.phone_control import pose_set, registry
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.review_gateway_actions import GatewayActions
from src.app.review_gateway_apply import RecordApplier
from src.app.review_gateway_protocol import ControlRequest
from src.app.site_phone_queue import gateway_owner
from src.conditioning import pose_draw, pose_set_service
from src.conditioning.pose_set_service import make_pose_set
from tests.app.test_phone_control_flow import ControlEnv
from tests.helpers.review_gateway_fakes import validate_def


class _Registry:
    def __init__(self, root: Path) -> None:
        self.webui_root = root

    def supported_roots(self) -> list:
        return []

    def refresh(self, **_kwargs: object) -> None:  # pragma: no cover
        raise AssertionError


def _library(root: Path) -> Path:
    return root / "models" / "OpenPose" / "app_made"


def _files(root: Path) -> dict[str, bytes]:
    folder = _library(root)
    return {p.name: p.read_bytes() for p in sorted(folder.iterdir())} if folder.is_dir() else {}


class PoseEnv(ControlEnv):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        self.actions = GatewayActions(
            self.ledger,
            self.compiler,
            lambda *_args: pytest.fail("a pose set admitted a job"),
            owner_of=gateway_owner,
            clock=self.clock,
            controls=registry.CONTROLS,
            context=ControlContext(),
        )
        self.sync._applier = RecordApplier(
            self.ledger,
            self.root,
            tmp_path / "learning.jsonl",
            active_inputs=set,
            actions=self.actions,
        )

    def ask(self, **params: Any) -> tuple[dict, dict]:
        record = self.control("pose_set", {}, **params)
        return record, self.answer(record)


@pytest.fixture
def library(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "webui"
    monkeypatch.setattr(pose_set_service, "_default_registry", lambda: _Registry(root))
    return root


@pytest.fixture
def env(tmp_path, library):
    environment = PoseEnv(tmp_path)
    environment.pair()
    yield environment
    environment.close()


CHOICE = {"bodies": ["wave", "stand"], "angles": ["yaw30", "yaw00", "yaw00_pitchd15"]}


def test_the_real_registry_handles_pose_set() -> None:
    assert isinstance(registry.CONTROLS["pose_set"], pose_set.PoseSetHandler)


def test_a_prepare_draws_nothing_and_a_confirm_makes_the_set_once(env, library) -> None:
    prepared, ack = env.ask(**CHOICE)
    summary = ack["receipt"]["action_summary"]
    assert (summary["title"], summary["job_count"], summary["queue_position"]) == (
        "Make pose set",
        0,
        "none",
    )
    assert "6 OpenPose pictures" in summary["lines"][0]
    assert _files(library) == {}, "a prepare draws nothing"

    done = env.answer(env.confirm_control(prepared, summary["revision"]))

    assert done["outcome"] == "applied", done
    assert done["receipt"]["result"]["pose_set"] == {
        "written": 6,
        "present": 0,
        "rewritten": 0,
        "total": 6,
    }
    assert len(_files(library)) == 6


def test_a_replayed_confirm_draws_nothing_again(env, library) -> None:
    prepared, ack = env.ask(bodies=["stand"], angles=["yaw00"])
    revision = ack["receipt"]["action_summary"]["revision"]
    env.answer(env.confirm_control(prepared, revision))
    before = _files(library)

    # What a restart before the answer does: the same receipt id is applied again.
    action = registry.CONTROLS["pose_set"].compile(
        ControlContext(),
        ControlRequest("pose_set", "prepare", {}, {"bodies": ["stand"], "angles": ["yaw00"]}),
        None,
        lambda: 1,
    )
    assert action.apply is not None
    assert action.apply("receipt-1") == {"written": 0, "present": 1, "rewritten": 0, "total": 1}
    assert _files(library) == before


def test_the_phone_and_the_pc_dialog_make_byte_identical_files_for_the_same_choice(
    env, library, tmp_path
) -> None:
    prepared, ack = env.ask(**CHOICE)
    env.answer(env.confirm_control(prepared, ack["receipt"]["action_summary"]["revision"]))
    phone = _files(library)

    # The dialog calls ``make_pose_set(bodies, angles, size, registry_factory=...)`` with what its ticks give, in
    # the order it lists them.
    pc_root = tmp_path / "pc"
    make_pose_set(
        ["stand", "wave"],
        [(0, 0), (30, 0), (0, -15)],
        (768, 1024),
        registry_factory=lambda: _Registry(pc_root),
    )
    assert phone and phone == _files(pc_root)


def test_the_whole_set_is_the_default(env, library) -> None:
    prepared, ack = env.ask()
    assert "90 OpenPose pictures" in ack["receipt"]["action_summary"]["lines"][0]
    done = env.answer(env.confirm_control(prepared, ack["receipt"]["action_summary"]["revision"]))
    assert done["receipt"]["result"]["pose_set"]["total"] == 90


@pytest.mark.parametrize(
    "params",
    [
        {"bodies": ["nobody"]},
        {"bodies": []},
        {"angles": ["yaw31"]},
        {"bodies": "stand"},
        {"size": [100, 1024]},
        {"size": [768]},
        {"size": [768.0, 1024]},
        {"bodies": ["stand"], "extra": 1},
    ],
)
def test_a_choice_outside_the_set_is_refused_at_prepare(params) -> None:
    request = ControlRequest("pose_set", "prepare", {}, params)
    with pytest.raises(ActionRefused) as refused:
        pose_set.HANDLER.compile(ControlContext(), request, None, lambda: 1)
    assert refused.value.detail in {"setting_invalid", "setting_unknown"}


def test_a_pc_with_no_library_says_so(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(pose_set_service, "_default_registry", lambda: _Registry(None))  # type: ignore[arg-type]
    action = pose_set.HANDLER.compile(
        ControlContext(),
        ControlRequest("pose_set", "prepare", {}, {"bodies": ["stand"], "angles": ["yaw00"]}),
        None,
        lambda: 1,
    )
    assert action.apply is not None
    with pytest.raises(ActionRefused) as refused:
        action.apply("receipt-1")
    assert (refused.value.detail, refused.value.result) == (
        "choice_unavailable",
        {"code": "no_library"},
    )


# -- the section --------------------------------------------------------------------------------------------------


def test_the_section_lists_the_set_and_what_the_library_holds_and_matches_the_schema() -> None:
    held = (
        "app_made/refpack_stand_yaw00.png",
        "app_made/refpack_seated_yawm45.png",
        "app_made/refpack_apose_yaw30_pitchd15.png",
        "app_made/refpack_stand_yaw00_640x832.png",
        "app_made/other.png",
    )
    section = pose_set.pose_section(lambda: held)

    validate_def(section.body, "section_body_pose_set")
    body = section.body
    assert [one["id"] for one in body["bodies"]] == list(pose_draw.BODIES)
    assert len(body["angles"]) == len(pose_draw.ANGLES) == 15
    assert body["in_library"] == [
        "stand_yaw00",
        "seated_yawm45",
        "apose_yaw30_pitchd15",
        "stand_yaw00_640x832",
    ]
    assert body["size"] == [768, 1024]
    assert not section.truncated


def test_the_section_is_built_only_for_a_gateway_that_lists_the_feature() -> None:
    [source] = pose_set.HANDLER.section_sources(ControlContext())
    assert source.feature == pose_set.POSE_SET_FEATURE == "pose_set"
    assert [section.name for section in source.build()] == ["pose_set"]


def test_every_id_the_section_offers_is_one_the_control_takes() -> None:
    body = pose_set.pose_section(lambda: ()).body
    choice = pose_set.choice_of(
        {
            "bodies": [one["id"] for one in body["bodies"]],
            "angles": [one["id"] for one in body["angles"]],
        }
    )
    assert len(choice.items()) == 90
