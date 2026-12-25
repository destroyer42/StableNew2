"""PHONE-CONTROL P0a: the catalog sections the PC publishes (design 5.1) and what an older gateway is spared."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from src.app.phone_control.descriptors import choice_entry, entry, setting_set
from src.app.phone_control.plan import ControlContext, ControlHandler, Section, SectionSource
from src.app.phone_control.sections import (
    MAX_SECTION_BYTES,
    SectionPublisher,
    envelope,
    section_sources,
    settings_section,
)
from src.app.review_gateway_catalog import ChoiceCatalog
from src.app.review_gateway_client import GatewayClient
from src.app.review_gateway_protocol import encode_json, utc_now
from src.app.review_gateway_settings import SETTINGS
from src.app.review_gateway_store import SyncLedger
from src.app.review_gateway_sync import ReviewGatewaySync
from tests.app.test_review_gateway_actions import Env
from tests.helpers.review_gateway_fakes import SECRET, FakeGateway
from tests.review_gateway_service.conftest import SCHEMA_PATH

SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
SAMPLERS = ("Euler", "DPM++ 2M", "a/b", "C:\\sampler")


def _valid(payload, name: str) -> None:
    Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": f"#/$defs/{name}"}).validate(payload)


class Package(ControlHandler):
    def __init__(self, *sets, sources=()) -> None:
        self.sets, self.sources = list(sets), tuple(sources)

    def setting_sets(self, context):
        return self.sets

    def section_sources(self, context):
        return self.sources


class Client:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []
        self.accept = True

    def send_catalog_section(self, name, payload) -> bool:
        self.sent.append((name, json.loads(json.dumps(payload))))
        return self.accept


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)


def test_the_settings_section_holds_the_rework_sets_with_no_path():
    section = settings_section(ControlContext(), lambda: SAMPLERS, handlers=())
    payload = envelope(section, utc_now())

    _valid(payload, "catalog_section")
    _valid(payload["body"], "section_body_settings")
    sets = {entry["target"]: entry for entry in payload["body"]["sets"]}
    assert set(sets) == set(SETTINGS)
    assert sets["fix_face"]["action"] == "fix_face" and sets["fix_face"]["hint"]
    [sampler] = [s for s in sets["another_model"]["settings"] if s["kind"] == "choice"]
    assert [choice["id"] for choice in sampler["choices"]] == ["DPM++ 2M", "Euler"]
    assert not any(
        "\\" in text or re.match(r"[A-Za-z]:", text) for text in _strings(payload["body"])
    )


def test_a_packages_sets_join_the_section_and_the_revision_follows_the_body():
    own = setting_set("run_pack", [entry("upscale", "Upscale", "toggle", default=False)], version=2)
    first = settings_section(ControlContext(), lambda: (), handlers=(Package(own),))
    again = settings_section(ControlContext(), lambda: (), handlers=(Package(own),))
    other = settings_section(ControlContext(), lambda: (), handlers=())

    assert first.body["sets"][-1] == own
    revisions = [envelope(section, utc_now())["revision"] for section in (first, again, other)]
    assert revisions[0] == revisions[1] != revisions[2]


def test_a_section_over_the_limit_is_cut_to_fit_and_says_so():
    choices = [choice_entry(f"{index:03d}" + "x" * 70) for index in range(200)]
    big = setting_set(
        "run_pack",
        [entry(f"k{n}", f"K{n}", "choice", choices=choices) for n in range(10)],
        version=1,
    )

    section = settings_section(ControlContext(), lambda: (), handlers=(Package(big),))
    payload = envelope(section, utc_now())

    assert payload["truncated"] is True
    assert len(encode_json(payload)) <= MAX_SECTION_BYTES
    _valid(payload["body"], "section_body_settings")


def test_no_further_source_is_built_once_the_worker_is_told_to_stop():
    from threading import Event

    stop, built = Event(), []

    def first():
        built.append("first")
        if len(built) == 1:
            stop.set()  # the app begins to close while this one is being built
        return (Section("settings", {"sets": []}),)

    def second():
        built.append("second")
        return (Section("packs", {"packs": []}),)

    publisher, client = SectionPublisher((SectionSource(first), SectionSource(second))), Client()

    publisher.step(client, 0.0, stop)

    assert built == ["first"]
    assert client.sent == []  # built while closing, so its lists may be empty: not sent
    stop.clear()
    publisher.step(client, 1.0, stop)  # both are due at once at the next start
    assert built == ["first", "first", "second"]
    assert [name for name, _payload in client.sent] == ["settings", "packs"]


def test_a_section_is_sent_when_it_changes_and_again_after_a_while():
    body = {"sets": []}
    source = SectionSource(lambda: (Section("settings", dict(body)),), build_every=15)
    publisher, client = SectionPublisher((source,)), Client()

    publisher.step(client, 0.0)
    publisher.step(client, 20.0)  # unchanged
    assert [name for name, _payload in client.sent] == ["settings"]
    body["sets"] = [setting_set("fix_face", [], version=1)]
    publisher.step(client, 21.0)  # not due yet
    publisher.step(client, 40.0)
    publisher.step(client, 700.0)  # sent again for a rebuilt gateway
    assert len(client.sent) == 3
    publisher.forget()
    publisher.step(client, 701.0)
    assert len(client.sent) == 4


def test_a_section_the_gateway_did_not_take_is_tried_again():
    source = SectionSource(lambda: (Section("settings", {"sets": []}),), build_every=15)
    publisher, client = SectionPublisher((source,)), Client()
    client.accept = False

    publisher.step(client, 0.0)
    publisher.step(client, 20.0)

    assert len(client.sent) == 2


def test_one_failing_source_does_not_stop_the_others():
    def broken():
        raise RuntimeError("the app is closing")

    sources = (
        SectionSource(broken),
        SectionSource(lambda: (Section("settings", {"sets": []}),)),
    )
    client = Client()

    SectionPublisher(sources).step(client, 0.0)

    assert [name for name, _payload in client.sent] == ["settings"]


def test_the_sources_are_the_settings_and_each_packages_own():
    extra = SectionSource(lambda: ())
    sources = section_sources(ControlContext(), lambda: (), handlers=(Package(sources=(extra,)),))

    assert (
        len(sources) == 18 and sources[17] is extra
    )  # plain, batched, tweaked, clipped, AI looks, clip ratings, face matches, characters (two), their training pictures (two),
    # start pictures, analytics, model pages (two), engine states, LoRAs, the package's


def test_the_client_sends_a_section_to_its_name_and_refuses_another():
    gateway = FakeGateway()
    client = GatewayClient(gateway, SECRET)
    payload = envelope(Section("settings", {"sets": []}), utc_now())

    assert client.send_catalog_section("settings", payload) is True
    assert gateway.calls[-1] == ("PUT", "/sync/v1/catalog-sections/settings")
    # A reserved name is a valid address; a gateway that cannot take its body yet answers 404 or 422.
    assert client.send_catalog_section("pack/0123456789abcdef/2", payload) is not None
    for name in ("../outbox", "settings?x=1", "pack/../../x", "settings\n"):
        with pytest.raises(ValueError):
            client.send_catalog_section(name, payload)


@pytest.mark.parametrize(
    "features, sent", [(["catalog_sections", "deferred_actions"], 1), (["deferred_actions"], 0)]
)
def test_only_a_gateway_that_lists_the_feature_is_sent_sections(tmp_path, features, sent):
    environment = Env(tmp_path)
    try:
        environment.sync._sections = SectionPublisher(
            section_sources(ControlContext(), lambda: SAMPLERS, handlers=())
        )
        environment.gateway.features = features
        environment.sync.run_cycle()
        environment.sync.run_cycle()

        assert len(environment.gateway.sections) == sent
    finally:
        environment.close()


def test_an_older_gateway_is_spared_what_it_would_refuse():
    receipt = {
        "result": {"assist": {}},
        "job_ids_truncated": True,
        "job_ids": ["j"],
        "detail": "control_unavailable",
        "settings": {"action": "fix_face"},
    }
    older = SimpleNamespace(_gateway_features=frozenset({"rework_settings"}))
    newer = SimpleNamespace(_gateway_features=frozenset({"rework_settings", "control_requests"}))

    assert ReviewGatewaySync._for_gateway(older, receipt) == {
        "job_ids": ["j"],
        "detail": "compile_failed",
        "settings": {"action": "fix_face"},
    }
    assert ReviewGatewaySync._for_gateway(newer, receipt) == receipt


def test_an_older_gateway_hears_an_hdr_refusal_as_an_unsupported_clip():
    receipt = {"detail": "choice_unavailable", "result": {"code": "video_hdr"}}
    taking = frozenset({"control_requests", "rework_settings"})
    older = SimpleNamespace(_gateway_features=taking)
    newer = SimpleNamespace(_gateway_features=taking | {"upload_refusal_hdr"})

    sent = ReviewGatewaySync._for_gateway(older, receipt)
    assert sent["result"] == {"code": "video_unsupported"}
    assert ReviewGatewaySync._for_gateway(newer, receipt) == receipt


def test_the_catalog_remembers_the_samplers_the_section_lists(tmp_path):
    listed = ["Euler"]
    catalog = ChoiceCatalog(
        SyncLedger(tmp_path / "ledger.sqlite3"),
        models=tuple,
        warning_of=lambda _name: None,
        video=lambda: "",
        samplers=lambda: listed,
    )
    assert catalog.sampler_names() == ("Euler",)
    listed.clear()
    assert catalog.sampler_names() == ("Euler",)


def test_the_settings_section_names_the_batch_fixes_only_when_asked():
    plain = settings_section(ControlContext(), lambda: SAMPLERS, handlers=())
    batched = settings_section(ControlContext(), lambda: SAMPLERS, handlers=(), batch=True)

    assert "batch" not in plain.body
    assert batched.body["batch"] == {
        "max_items": 50,
        "actions": ["fix_both", "fix_face", "fix_hands"],
    }
    assert batched.body["sets"] == plain.body["sets"]
    _valid(envelope(batched, utc_now())["body"], "section_body_settings")


@pytest.mark.parametrize(
    "features, batch",
    [
        (["catalog_sections"], None),
        (["catalog_sections", "phone_batch"], ["fix_both", "fix_face", "fix_hands"]),
        (
            ["catalog_sections", "phone_batch", "batch_tweak"],
            ["fix_both", "fix_face", "fix_hands", "prompt_edit"],
        ),
        (
            ["catalog_sections", "phone_batch", "batch_tweak", "batch_clips"],
            ["continue_clip", "fix_both", "fix_face", "fix_hands", "prompt_edit", "rerun_clip"],
        ),
    ],
)
def test_each_gateway_gets_the_settings_section_it_can_take(features, batch):
    client = Client()
    client.features = features
    sources = section_sources(ControlContext(), lambda: SAMPLERS, handlers=())

    SectionPublisher(sources).step(client, 0.0)

    [(name, payload)] = client.sent  # one settings section for each gateway, never two
    assert name == "settings"
    assert (payload["body"].get("batch") or {}).get("actions") == batch
    _valid(payload["body"], "section_body_settings")


def test_the_settings_section_names_continue_and_again_only_when_asked():
    tweaked = settings_section(
        ControlContext(), lambda: SAMPLERS, handlers=(), batch=True, tweak=True
    )
    clipped = settings_section(
        ControlContext(), lambda: SAMPLERS, handlers=(), batch=True, tweak=True, clips=True
    )

    assert "continue_clip" not in tweaked.body["batch"]["actions"]
    assert clipped.body["batch"]["actions"] == [
        "continue_clip",
        "fix_both",
        "fix_face",
        "fix_hands",
        "prompt_edit",
        "rerun_clip",
    ]
    _valid(envelope(clipped, utc_now())["body"], "section_body_settings")


def test_the_settings_section_names_tweak_prompt_only_when_asked():
    plain = settings_section(ControlContext(), lambda: SAMPLERS, handlers=(), batch=True)
    tweaked = settings_section(
        ControlContext(), lambda: SAMPLERS, handlers=(), batch=True, tweak=True
    )

    assert plain.body["batch"]["actions"] == ["fix_both", "fix_face", "fix_hands"]
    assert tweaked.body["batch"]["actions"] == ["fix_both", "fix_face", "fix_hands", "prompt_edit"]
    _valid(envelope(tweaked, utc_now())["body"], "section_body_settings")


def test_a_section_a_package_built_wrongly_is_left_out_not_raised():
    sources = (
        SectionSource(lambda: (Section("../outbox", {}),)),
        SectionSource(lambda: (Section("queue", {"running": object()}),)),
        SectionSource(lambda: (Section("settings", {"sets": []}),)),
    )
    client = Client()

    SectionPublisher(sources).step(client, 0.0)

    assert [name for name, _payload in client.sent] == ["settings"]
