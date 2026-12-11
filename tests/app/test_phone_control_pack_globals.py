"""PHONE-HELPER-GLOBALS: the global prompts in the phone's pack run settings, through the Operator Site's compile.

The phone's pack run reaches the same overlay as the desktop's Preview (``overlay_current_policy``), so a job carries the
desktop's global prompts frozen. These tests pin what is new: the run's own global prompts (text and switch for each of
the positive and negative) replace the desktop's for that run only, the desktop's own are never written, and a host that
cannot read them offers none and refuses any.
"""

from __future__ import annotations

import pytest

from src.app.phone_control import run_pack
from src.app.phone_control.plan import ControlContext
from src.app.review_gateway_protocol import ControlRequest
from src.pipeline.global_prompt_policy import frozen_global_positive_policy
from tests.app.test_phone_control_packs import (  # noqa: F401 - the fixtures and helpers
    compiled,
    refused,
    request,
    site,
)
from tests.controller.test_site_phone_admission import native  # noqa: F401 - the fixture
from tests.helpers.review_gateway_fakes import validate_def

DESKTOP = {
    "positive_enabled": False,
    "positive_text": "masterpiece, best quality",
    "negative_enabled": True,
    "negative_text": "blurry, watermark",
}
GLOBAL_KEYS = (
    "global_positive_prompt",
    "apply_global_positive_txt2img",
    "global_negative_prompt",
    "apply_global_negative_txt2img",
)


@pytest.fixture
def desk(site):  # noqa: F811 - the imported fixture
    """The desktop's global prompts as ``DESKTOP``; ``desk.now`` is what the PC reads, and nothing may write it."""

    desk = site.app
    desk.now = dict(DESKTOP)
    read = lambda: dict(desk.now)  # noqa: E731
    desk.get_current_global_prompt_policy = read
    desk.pipeline_controller.get_current_global_prompt_policy = read
    return site


def frozen(record) -> dict:
    """What one job froze, under the phone's keys."""

    config = record.config
    positive, positive_on = frozen_global_positive_policy(config)
    return {
        "positive_text": positive,
        "positive_enabled": positive_on,
        "negative_text": config.get("global_negative_prompt"),
        "negative_enabled": config["pipeline"]["apply_global_negative_txt2img"],
    }


def table(found: dict) -> dict:
    return {item["key"]: item for item in found["settings"]}


# -- what the PC offers ----------------------------------------------------------------------------------------------


def test_the_run_offers_the_global_prompts_with_the_desktops_values_as_defaults(desk):
    [found] = run_pack.HANDLER.setting_sets(desk.context)

    validate_def(found, "setting_set")
    items = table(found)
    assert set(GLOBAL_KEYS) <= set(items)
    assert (
        items["apply_global_positive_txt2img"]["default"] is False
    )  # the desktop's: off until switched on
    assert items["apply_global_negative_txt2img"]["default"] is True
    assert items["global_positive_prompt"]["default"] == "masterpiece, best quality"
    assert items["global_negative_prompt"]["default"] == "blurry, watermark"
    assert items["global_negative_prompt"]["kind"] == "text"
    assert found["settings_version"] == run_pack.SETTINGS_VERSION == 2


def test_a_long_desktop_text_is_shown_cut_and_an_empty_one_has_no_default(desk):
    desk.app.now["negative_text"] = "word, " * 60
    desk.app.now["positive_text"] = ""

    [found] = run_pack.HANDLER.setting_sets(desk.context)

    validate_def(found, "setting_set")
    items = table(found)
    assert len(items["global_negative_prompt"]["default"]) == 80
    assert items["global_negative_prompt"]["default"].endswith("…")
    assert "default" not in items["global_positive_prompt"]


class OlderPc:
    """A host from before the global prompts: it cannot read the desktop's."""

    def __init__(self, host) -> None:
        self._host = host

    def __getattr__(self, name):
        if name == "global_prompt_policy":
            raise AttributeError(name)
        return getattr(self._host, name)


def test_a_host_that_cannot_read_the_desktops_prompts_offers_none_and_refuses_any(desk):
    older = ControlContext(app=desk.app, host=OlderPc(desk.host), repository=desk.repository)

    [found] = run_pack.HANDLER.setting_sets(older)
    assert not set(GLOBAL_KEYS) & set(table(found))

    desk.context = older
    assert refused(desk, settings={"global_negative_prompt": "x"}) == "setting_unknown"
    assert (
        compiled(desk, settings={"steps": 25}).records[0].steps == 25
    )  # the rest of the run is as before


def test_an_older_phone_that_never_heard_of_them_runs_as_before(desk):
    asked = ControlRequest(
        "run_pack",
        "prepare",
        desk.target,
        {"rows": [1]},
        settings=(("steps", 25),),
        settings_version=1,  # drawn before the global prompts were offered
    )

    phone = run_pack.HANDLER.compile(desk.context, asked, None, lambda: 7)

    assert phone.records[0].steps == 25
    assert frozen(phone.records[0]) == DESKTOP


# -- the compile -----------------------------------------------------------------------------------------------------


def test_an_untouched_run_carries_the_desktops_global_prompts(desk):
    phone = compiled(desk, rows=(1, 3))

    assert [frozen(record) for record in phone.records] == [DESKTOP, DESKTOP]
    assert phone.changes == ()


def test_the_runs_own_negative_words_reach_every_job_and_the_desktop_keeps_its_own(desk):
    phone = compiled(desk, rows=(1, 3), settings={"global_negative_prompt": "extra fingers"})

    for record in phone.records:
        assert frozen(record)["negative_text"] == "extra fingers"
        assert frozen(record)["negative_enabled"] is True
        assert "extra fingers" in record.negative_prompt
        assert "watermark" not in record.negative_prompt
    assert desk.app.now == DESKTOP  # this run only: the desktop's own is not written
    change = next(item for item in phone.changes if item["key"] == "global_negative_prompt")
    assert change["from"] == "blurry, watermark" and change["to"] == "extra fingers"
    assert phone.settings == {"global_negative_prompt": "extra fingers"}
    # The next run, asked for nothing, is the desktop's again.
    assert frozen(compiled(desk).records[0]) == DESKTOP


def test_switching_the_global_negative_off_leaves_it_out_of_this_run_only(desk):
    phone = compiled(desk, settings={"apply_global_negative_txt2img": False})

    job = phone.records[0]
    assert frozen(job)["negative_enabled"] is False
    assert "watermark" not in job.negative_prompt
    assert (
        "blurry" in compiled(desk, rows=(1,)).records[0].negative_prompt
    )  # row 1's own words stay
    assert {c["key"]: c["to"] for c in phone.changes}["apply_global_negative_txt2img"] == "off"
    assert frozen(compiled(desk).records[0])["negative_enabled"] is True


def test_the_runs_global_positive_is_switched_on_with_its_own_words(desk):
    phone = compiled(
        desk,
        settings={"apply_global_positive_txt2img": True, "global_positive_prompt": "film grain"},
    )

    job = phone.records[0]
    assert frozen(job)["positive_text"] == "film grain"
    assert frozen(job)["positive_enabled"] is True
    assert (
        desk.app.now["positive_enabled"] is False
        and desk.app.now["positive_text"] == DESKTOP["positive_text"]
    )


def test_a_switch_alone_uses_the_desktops_words_and_blank_words_keep_them(desk):
    on = compiled(desk, settings={"apply_global_positive_txt2img": True})
    assert frozen(on.records[0])["positive_text"] == "masterpiece, best quality"
    assert frozen(on.records[0])["positive_enabled"] is True

    blank = compiled(desk, settings={"global_negative_prompt": "   "})
    assert frozen(blank.records[0]) == DESKTOP and blank.changes == ()


def test_a_run_that_asks_for_what_the_desktop_has_changes_nothing(desk):
    phone = compiled(
        desk,
        settings={
            "global_negative_prompt": "blurry, watermark",
            "apply_global_negative_txt2img": True,
        },
    )

    assert frozen(phone.records[0]) == DESKTOP
    assert phone.changes == ()


def test_the_words_are_checked_like_every_prompt_text(desk):
    assert (
        refused(desk, settings={"global_negative_prompt": "<lora:../../x:1>"}) == "setting_invalid"
    )
    assert refused(desk, settings={"apply_global_negative_txt2img": "off"}) == "setting_invalid"
    assert refused(desk, settings={"global_positive_prompt": 7}) == "setting_invalid"
    cut = compiled(desk, settings={"global_negative_prompt": "a" * 3000})
    assert len(frozen(cut.records[0])["negative_text"]) == run_pack.POLICY_TEXT_MAX
    assert {c["key"]: c.get("note") for c in cut.changes}["global_negative_prompt"] == "clamped"


# -- what is sent back ----------------------------------------------------------------------------------------------


def test_the_receipts_settings_and_adjustable_set_fit_the_schema(desk):
    phone = compiled(
        desk,
        settings={
            "global_positive_prompt": "film grain",
            "apply_global_positive_txt2img": True,
            "global_negative_prompt": "extra fingers",
            "apply_global_negative_txt2img": False,
            "steps": 25,
        },
    )

    validate_def(phone.settings, "settings_values")
    validate_def(phone.adjustable, "setting_set")
    assert set(GLOBAL_KEYS) <= set(phone.settings)
    assert all(
        len(str(item["value"])) <= 80
        for item in phone.resolved.values()
        if isinstance(item["value"], str)
    )


def test_the_checked_run_names_the_global_prompts_it_was_checked_with(desk):
    first = compiled(desk)
    again = compiled(desk)
    desk.app.now["negative_text"] = "something else"
    moved = compiled(desk)

    assert first.identity == again.identity
    assert (
        first.identity != moved.identity
    )  # a desktop that changed since the check is not queued as checked
