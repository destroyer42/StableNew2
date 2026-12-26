"""NIGHTLY-RUN-PHONE: the ``nightly_check`` section and control. Made-up names, nothing is run."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.app.nightly_check import compose
from src.app.nightly_check.names import NAME_FIELDS, NameBook, read_names
from src.app.nightly_check.service import NightlyCheck
from src.app.phone_control import nightly
from src.app.phone_control.plan import ControlContext
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_MODEL_NAME
from tests.app.test_phone_control_flow import ControlEnv
from tests.helpers.review_gateway_fakes import validate_def

NAME = nightly.CONTROL


def make_book(folder, offered=None):
    offered = offered or {}
    return NameBook(
        folder,
        {key: (lambda key=key: offered.get(key, [("one", "One")])) for key, _ in NAME_FIELDS},
    )


@pytest.fixture
def phone(tmp_path):
    settings = {}
    manager = SimpleNamespace(
        get_setting=lambda key, default=None: settings.get(key, default),
        update_settings=lambda values: settings.update(values) or True,
    )
    check = NightlyCheck(
        tmp_path / "check",
        tmp_path / "out",
        job_service=None,
        steps=list,
        outputs_of=lambda _job: [],
        version=lambda: "v1",
        enabled=lambda: settings.get("nightly_check_enabled") is not False,
        names=make_book(tmp_path / "check", {"lora": [("sub/detail", "sub/detail")]}),
    )
    env = ControlEnv(tmp_path / "env", controls={NAME: nightly.HANDLER})
    env.pair()
    app = SimpleNamespace(job_service=env.jobs, config_manager=manager, nightly_check=check)
    context = ControlContext(app=app, repository=env.repository)
    env.actions._context = context

    def ask(**params):
        return env.answer(env.control(NAME, {}, step="queue", **params))

    yield SimpleNamespace(check=check, settings=settings, context=context, ask=ask)
    env.close()


def test_the_section_has_the_line_and_every_name(phone):
    body, cut = nightly.body_of(phone.check)
    validate_def(body, "section_body_nightly_check")
    assert body["on"] and body["line"] == "Nightly check: not run yet" and not cut
    assert [row["key"] for row in body["names"]] == [key for key, _ in NAME_FIELDS]
    assert all(row["chosen"] == "" for row in body["names"])


def test_a_full_path_in_a_failure_is_not_told_to_the_phone():
    for text in (
        r"SDXL on Forge: cannot open C:\Users\someone\models\a.safetensors",
        "Klein: missing /home/someone/models/a.safetensors",
        r"Klein: \\server\share\a.safetensors is gone",
    ):
        assert "someone" not in nightly.without_paths(text)
        assert "server" not in nightly.without_paths(text)
    kept = "LoRA: the LoRA sub/detail <lora:x:0.8> is not installed"
    assert nightly.without_paths(kept) == kept


def test_the_switch_turns_off_and_on(phone):
    answer = phone.ask(act="off")
    assert answer["outcome"] == "applied" and phone.check.enabled() is False
    phone.ask(act="on")
    assert phone.check.enabled() is True


def test_a_name_is_kept_and_automatic_takes_it_back(phone):
    answer = phone.ask(act="name", name="lora", choice=nightly.key_of("sub/detail"))
    assert answer["outcome"] == "applied"
    assert read_names(phone.check.names.path.parent) == {"lora": "sub/detail"}
    body, _cut = nightly.body_of(phone.check)
    row = next(one for one in body["names"] if one["key"] == "lora")
    assert row["chosen"] == nightly.key_of("sub/detail") and row["missing"] == ""
    phone.ask(act="name", name="lora", choice="")
    assert read_names(phone.check.names.path.parent) == {}


def test_a_name_that_is_gone_is_shown_as_missing(phone):
    path = phone.check.names.path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"embedding": "old one"}', encoding="utf-8")
    body, _cut = nightly.body_of(phone.check)
    validate_def(body, "section_body_nightly_check")
    row = next(one for one in body["names"] if one["key"] == "embedding")
    assert row["missing"] == "old one" and row["chosen"] == nightly.key_of("old one")


def test_an_unknown_setting_or_choice_is_refused(phone):
    for name, choice in (("lora", nightly.key_of("nope")), ("no_such", "")):
        answer = phone.ask(act="name", name=name, choice=choice)
        assert answer["outcome"] != "applied"
    assert not phone.check.names.path.exists()


def test_without_a_check_there_is_no_section():
    (source,) = nightly.HANDLER.section_sources(ControlContext(app=SimpleNamespace()))
    assert source.build() == () and source.due() is False


def test_an_unknown_installed_list_is_asked_again(tmp_path):
    lists = [[], [("a", "a")]]
    choices = {key: (lambda: [("m", "m")]) for key, _ in NAME_FIELDS}
    choices["klein_model"] = lambda: lists.pop(0)
    book = NameBook(tmp_path, choices)

    def klein():
        return next(row.choices for row in book.rows() if row.key == "klein_model")

    assert klein() == ()
    assert klein() == (("a", "a"),)
    assert klein() == (("a", "a"),)


def test_the_built_check_offers_names(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.review.archive.configured_output_root", lambda _manager: str(tmp_path / "out")
    )
    app = SimpleNamespace(job_service=object())
    check = compose.build_nightly_check(app, folder=tmp_path / "check")
    assert check.names is not None and check.names.path.parent == tmp_path / "check"


def test_klein_offers_only_the_comfyui_entry(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.review.archive.configured_output_root", lambda _manager: str(tmp_path / "out")
    )
    monkeypatch.setattr(
        "src.generation_profiles.startup.available_model_names",
        lambda _resources: {"flux-2-klein-4b-fp8.safetensors", KLEIN_COMFY_MODEL_NAME},
    )
    check = compose.build_nightly_check(
        SimpleNamespace(job_service=object()), folder=tmp_path / "check"
    )
    assert check.names is not None
    check.names._choices = {
        key: (value if key == "klein_model" else lambda: [("m", "m")])
        for key, value in check.names._choices.items()
    }
    klein = next(row for row in check.names.rows() if row.key == "klein_model")
    assert [value for value, _ in klein.choices] == [KLEIN_COMFY_MODEL_NAME]


def test_a_hidden_lora_is_not_named_or_called_missing(phone):
    book = phone.check.names
    book._hidden = {"lora": lambda: ["private one"]}
    book.path.parent.mkdir(parents=True, exist_ok=True)
    book.path.write_text('{"lora": "private one"}', encoding="utf-8")
    body, _cut = nightly.body_of(phone.check)
    validate_def(body, "section_body_nightly_check")
    row = next(one for one in body["names"] if one["key"] == "lora")
    assert row["missing"] == "" and "private one" not in str(body)
    assert {"id": row["chosen"], "name": "a hidden LoRA"} in row["choices"]
    book.set("lora", "private one")  # keeping what is stored is always fine
