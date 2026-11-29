"""DATA-HOLES: checkpoints that never worked are hidden from pickers, can be shown again, and nothing else changes."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.api.webui_resources import WebUIResource, WebUIResourceType
from src.assets import hidden_checkpoints as hidden
from src.assets.hidden_checkpoints import (
    HiddenList,
    hidden_reason,
    load_hidden,
    never_worked,
    save_hidden,
    set_show_hidden,
    visible_checkpoints,
)
from src.learning.model_run_history import ModelRunSummary
from src.learning.resource_access import get_resource_choices
from src.pipeline.site_create_settings import describe_settings, validate_settings


@pytest.fixture(autouse=True)
def _settings(tmp_path, monkeypatch):
    monkeypatch.setenv("STABLENEW_SETTINGS_DIR", str(tmp_path / "settings"))
    hidden._cache.clear()


def _model(name: str, display: str = "") -> WebUIResource:
    return WebUIResource(
        type=WebUIResourceType.MODEL, name=name, display_name=display or name, raw={}
    )


GOOD = _model("good_v1", "good_v1.safetensors [abc123]")
DEAD = _model("dead_v2", "dead_v2.safetensors [def456]")
FOLDER = _model("Not Working_turbo", "Not Working\\turbo.safetensors")


def test_the_list_and_the_not_working_folder_hide_and_shown_wins():
    assert visible_checkpoints([GOOD, DEAD, FOLDER]) == [GOOD, DEAD]  # nothing recorded yet
    save_hidden(HiddenList({"dead_v2": "never completed: 9 failed jobs"}))

    assert visible_checkpoints([GOOD, DEAD, FOLDER]) == [GOOD]
    assert visible_checkpoints([GOOD, DEAD], keep=("dead_v2.safetensors [def456]",)) == [GOOD, DEAD]
    assert hidden_reason(DEAD, load_hidden()).startswith("never completed")

    save_hidden(replace(load_hidden(), shown=frozenset({"dead_v2"})))
    assert visible_checkpoints([GOOD, DEAD, FOLDER]) == [GOOD, DEAD]
    set_show_hidden(True)
    assert visible_checkpoints([GOOD, DEAD, FOLDER]) == [GOOD, DEAD, FOLDER]


def test_a_damaged_list_hides_nothing_from_the_record():
    path = hidden.hidden_list_path()
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")

    assert visible_checkpoints([GOOD, DEAD]) == [GOOD, DEAD]


def test_never_worked_needs_no_success_enough_failures_and_not_only_environment_errors():
    def summary(completed=0, failed=0, errors=()):
        return ModelRunSummary(completed=completed, failed=failed, errors=errors)

    found = never_worked(
        {
            "dead": summary(failed=5, errors=(("No images were generated successfully", 5),)),
            "works": summary(completed=1, failed=50),
            "twice": summary(failed=2),
            "env": summary(failed=9, errors=(("WebUI runtime identity mismatch: x", 9),)),
        }
    )
    assert list(found) == ["dead"]


def test_learning_pickers_and_phone_offerings_leave_hidden_ones_out_but_still_accept_a_stored_choice():
    save_hidden(HiddenList({"dead_v2": "never completed"}))
    resources = {"models": [GOOD, DEAD], "vaes": [], "samplers": [], "schedulers": []}
    controller = SimpleNamespace(app_state=SimpleNamespace(resources=resources))

    values, _mapping = get_resource_choices(controller, "models")
    assert [v for v in values if "dead" in v] == [] and any("good" in v for v in values)
    offered = describe_settings({"txt2img": {}}, resources)["model"]["choices"]
    assert not any("dead" in str(choice) for choice in offered)
    assert validate_settings({"model": "dead_v2"}, resources) == {"model": "dead_v2"}


def test_the_record_tool_reports_without_writing_then_records_and_shows_again(
    tmp_path, capsys, monkeypatch
):
    from src.queue.job_repository import JobRepository
    from tools.record_hidden_checkpoints import main

    JobRepository(tmp_path / "jobs.sqlite3").close()
    monkeypatch.setattr(
        "src.learning.model_run_history.read_run_history",
        lambda _repository: {
            "dead_v2": ModelRunSummary(
                failed=4, errors=(("No images were generated successfully", 4),)
            )
        },
    )
    args = ["--repository", str(tmp_path / "jobs.sqlite3")]

    assert main(args) == 0 and load_hidden() == HiddenList()
    assert main([*args, "--apply"]) == 0 and "dead_v2" in load_hidden().hidden
    assert main(["--show", "dead_v2.safetensors"]) == 0
    assert visible_checkpoints([GOOD, DEAD]) == [GOOD, DEAD]
    assert "1 checkpoints never worked" in capsys.readouterr().out
