"""PHONE-CONTROL P3 (CTL-PACKS) on the PC: the pack sections and ``run_pack`` through the Operator Site's compile.

Hermetic: a real ``AppController`` without a window, the real PromptPack builder and Preview compiler, and admission
through ``admit_phone_records`` into a real ``JobService`` whose runner must never be called.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.app.phone_control import registry, run_pack
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections import envelope
from src.app.phone_control.sections_packs import (
    MAX_ROWS,
    build_sections,
    pack_id,
    pack_pages,
    packs_section,
    read_pack,
)
from src.app.review_gateway_protocol import CONTROLS, ControlRequest, encode_json, utc_now
from src.app.site_pack_catalog import pack_digest
from src.image_backends import model_backend_routing as routing
from src.pipeline.phone_settings_provenance import PHONE_CONTROL_KEY
from src.utils.prompt_packs import PromptPackInfo
from tests.app.test_phone_control_flow import ControlEnv, _summary
from tests.controller.test_site_phone_admission import native  # noqa: F401 - the fixture
from tests.helpers.review_gateway_fakes import validate_def

ROWS = [
    {"text": "misty path, golden light", "negative": "blurry, low quality"},
    {"text": "old oak, low sun", "loras": [["detail_tweaker", 0.6]]},
    {"text": r"red door, C:\Users\someone\refs\door.png, \(sharp\)"},
]


def write_pack(folder, name="forest", rows=ROWS, preset=None):
    path = folder / f"{name}.json"
    document = {
        "schema_version": 1,
        "pack_data": {"name": name, "slots": rows},
        "preset_data": preset or {},
    }
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


@pytest.fixture
def site(native, tmp_path):  # noqa: F811 - the imported fixture
    path = write_pack(tmp_path)
    native.app.packs = [PromptPackInfo("forest", path)]
    native.app.app_state.set_resources(
        {
            "models": ["sdxl-fixture.safetensors", "sub\\other-model.safetensors"],
            "samplers": ["Euler a", "DPM++ 2M"],
            "schedulers": ["Karras"],
            "vaes": ["sdxl_vae.safetensors"],
        }
    )
    context = ControlContext(app=native.app, host=native.host, repository=native.repository)
    native.context = context
    native.pack = path
    native.target = {"pack": pack_id("forest"), "digest": pack_digest(path)}
    return native


def request(
    site, rows=(1,), settings=None, *, step="prepare", target=None, **params
) -> ControlRequest:
    return ControlRequest(
        "run_pack",
        step,
        target or site.target,
        {"rows": list(rows), **params},
        settings=tuple(sorted((settings or {}).items())),
        settings_version=run_pack.SETTINGS_VERSION if settings else None,
    )


def compiled(site, *args, **kwargs):
    return run_pack.HANDLER.compile(site.context, request(site, *args, **kwargs), None, lambda: 7)


def refused(site, *args, **kwargs) -> str:
    with pytest.raises(ActionRefused) as found:
        compiled(site, *args, **kwargs)
    return found.value.detail


def same_job(left, right) -> dict:
    """An NJR as a comparable document, without what each compile mints afresh."""

    def plain(record):
        document = json.loads(json.dumps(record.to_dict(), default=str))
        document.pop("job_id", None)
        document.get("provenance", {}).pop("seed", None)
        return document

    assert plain(left) == plain(right)
    return plain(left)


# -- sections -----------------------------------------------------------------------------------------------------


def test_the_packs_section_lists_the_sites_packs_by_id_and_digest_without_paths(site):
    sections = {section.name: section for section in build_sections(site.context)}
    listed = sections["packs"].body["packs"]

    assert [pack["id"] for pack in listed] == [hashlib.sha256(b"forest").hexdigest()[:16]]
    [pack] = listed
    assert (pack["label"], pack["digest"], pack["row_count"], pack["pages"]) == (
        "forest",
        site.target["digest"],
        3,
        1,
    )
    assert [row["index"] for row in pack["rows"]] == [1, 2, 3]
    assert [row["has_negative"] for row in pack["rows"]] == [True, False, False]
    page = sections[f"pack/{pack['id']}"].body
    assert page["rows"][1] == {
        "index": 2,
        "positive": "old oak, low sun",
        "negative": "",
        "loras": 1,
        "embeddings": 0,
    }
    # A drive path inside a prompt crosses as its last part only; the prompt's own escapes stay.
    assert page["rows"][2]["positive"] == r"red door, door.png, \(sharp\)"
    for section in sections.values():
        payload = envelope(section, utc_now())
        validate_def(payload, "catalog_section")
        validate_def(payload["body"], "section_body_" + section.name.split("/")[0])
        assert "Users" not in json.dumps(payload) and str(site.pack.parent) not in json.dumps(
            payload
        )


def test_a_pack_outside_the_pack_folder_or_unreadable_is_not_offered(site, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    site.app.packs = [
        PromptPackInfo("forest", site.pack),
        PromptPackInfo("away", write_pack(outside, "away")),
        PromptPackInfo("broken", broken),
    ]

    listed = build_sections(site.context)[0].body["packs"]

    assert [pack["label"] for pack in listed] == ["forest"]


def test_a_long_pack_is_paged_and_a_crowded_list_is_cut_and_marked(site, tmp_path):
    words = ", ".join(f"word{index}" for index in range(500))  # about 4,000 characters a row
    path = write_pack(tmp_path, "long", [{"text": words, "negative": "x" * 2500}] * 60)
    pack = read_pack(PromptPackInfo("long", path))
    assert pack is not None

    pages = pack_pages(pack)
    assert len(pages) > 1 and sum(len(rows) for rows in pages) == 60
    assert pages[0][0]["cut"] is True and len(pages[0][0]["negative"]) == 2000
    listing = packs_section([(pack, len(pages))] * 30)
    assert listing.truncated is True
    assert len(encode_json(listing.body)) <= 60 * 1024
    validate_def(listing.body, "section_body_packs")

    many = read_pack(PromptPackInfo("many", write_pack(tmp_path, "many", [{"text": "a"}] * 250)))
    assert many is not None
    assert sum(len(rows) for rows in pack_pages(many)) == MAX_ROWS


def test_the_settings_set_is_the_sites_create_settings_with_runs_and_stages(site, monkeypatch):
    # No backend model installed on this machine (Ideogram, Qwen-Image) is offered: the list is the fixture's alone.
    monkeypatch.setattr(routing, "_OFFERS", ())
    [found] = run_pack.HANDLER.setting_sets(site.context)
    validate_def(found, "setting_set")
    keys = [item["key"] for item in found["settings"]]
    assert keys[:6] == ["model", "steps", "cfg_scale", "width", "height", "loop_count"]
    assert {"seed", "sampler", "adetailer", "upscale", "scheduler", "vae"} <= set(keys)
    models = next(item for item in found["settings"] if item["key"] == "model")["choices"]
    # A checkpoint goes by an opaque id; its label is the file name, never the folder.
    assert sorted(choice["label"] for choice in models) == [
        "other-model.safetensors",
        "sdxl-fixture.safetensors",
    ]
    assert all(len(choice["id"]) == 16 and "\\" not in choice["id"] for choice in models)


# -- the compile --------------------------------------------------------------------------------------------------


def test_an_untouched_phone_run_compiles_the_sites_jobs(site):
    from src.app.site_pack_catalog import SitePackCatalog

    phone = compiled(site, rows=(1, 3))
    catalog = SitePackCatalog(site.pack.parent, list(site.app.packs))
    key = next(iter(catalog.packs))
    desk = site.host.compile_pack(catalog.prepare(key, site.target["digest"], (0, 2)))

    assert len(phone.records) == 2 and phone.kind == "promptpack" and phone.reprocess is False
    for mine, theirs in zip(phone.records, desk.records, strict=True):
        same_job(mine, theirs)
    assert phone.records[0].positive_prompt.startswith("misty path")
    assert phone.changes == () and phone.title == "Run forest"
    assert "The pack file is not changed." in phone.lines


def test_settings_reach_the_jobs_through_the_sites_overrides(site):
    from src.app.site_pack_catalog import SitePackCatalog

    settings = {"steps": 300, "cfg_scale": 5.5, "width": 1001, "height": 1216, "loop_count": 2}
    phone = compiled(site, rows=(1,), settings=settings)
    catalog = SitePackCatalog(site.pack.parent, list(site.app.packs))
    key = next(iter(catalog.packs))
    typed = (
        ("cfg_scale", 5.5),
        ("height", 1216),
        ("loop_count", 2),
        ("steps", 150),
        ("width", 1000),
    )
    command = replace(catalog.prepare(key, site.target["digest"], (0,)), overrides=typed)
    desk = site.host.compile_pack(command)

    assert len(phone.records) == 2  # one row, two batch runs
    for mine, theirs in zip(phone.records, desk.records, strict=True):
        same_job(mine, theirs)
    job = phone.records[0]
    assert (job.steps, job.cfg_scale, job.width, job.height, job.batch_total) == (
        150,
        5.5,
        1000,
        1216,
        2,
    )
    notes = {change["key"]: change.get("note") for change in phone.changes}
    assert (
        notes["steps"] == "clamped" and notes["width"] == "clamped" and notes["cfg_scale"] is None
    )
    assert phone.settings == {
        "steps": 150,
        "cfg_scale": 5.5,
        "width": 1000,
        "height": 1216,
        "loop_count": 2,
    }
    assert phone.resolved["steps"]["source"] == "desktop"


def test_a_checkpoint_sampler_and_seed_are_chosen_from_the_pcs_lists(site):
    [found] = run_pack.HANDLER.setting_sets(site.context)
    models = next(item for item in found["settings"] if item["key"] == "model")["choices"]
    other = next(choice["id"] for choice in models if choice["label"] == "other-model.safetensors")

    phone = compiled(site, settings={"model": other, "sampler": "DPM++ 2M", "seed": 1234})

    job = phone.records[0]
    assert job.base_model == "sub\\other-model.safetensors"
    assert job.sampler_name == "DPM++ 2M" and job.seed == 1234
    assert refused(site, settings={"sampler": "Not listed"}) == "setting_invalid"
    assert refused(site, settings={"denoise": 0.4}) == "setting_unknown"


def test_a_row_edit_runs_the_owners_words_and_never_writes_the_pack(site):
    before = site.pack.read_bytes()
    edits = {"2": {"positive": "old oak in the snow, low sun"}, "1": {"negative": "blurry"}}

    phone = compiled(site, rows=(1, 2), row_edits=edits)

    by_row = {job.prompt_pack_row_index: job for job in phone.records}
    assert by_row[1].positive_prompt.startswith("old oak in the snow, low sun")
    assert "detail_tweaker" in json.dumps(by_row[1].to_dict(), default=str)  # its LoRA is kept
    assert "low quality" not in by_row[0].negative_prompt
    assert {change["key"] for change in phone.changes} >= {"row_2", "row_1_negative_removed"}
    assert site.pack.read_bytes() == before
    assert "Your words in 2 rows, for this run only." in phone.lines
    # The words the pack already has are no edit.
    same = compiled(site, rows=(1,), row_edits={"1": {"positive": "  misty path,  golden light "}})
    assert same.changes == ()


@pytest.mark.parametrize(
    "change, detail",
    [
        ({"target": {"pack": "0" * 16, "digest": "0" * 64}}, "choice_unavailable"),
        ({"target_digest": "0" * 64}, "source_changed"),
        ({"rows": (4,)}, "choice_unavailable"),
        ({"rows": (1, 1)}, "setting_invalid"),
        ({"row_edits": {"2": {"positive": "x"}}}, "setting_invalid"),  # not a row of this run
        ({"row_edits": {"1": {"positive": "<lora:..\\..\\secret:1>"}}}, "setting_invalid"),
        ({"row_edits": {"1": {"positive": "   "}}}, "prompt_required"),
    ],
)
def test_what_cannot_be_run_is_refused_with_a_closed_code(site, change, detail):
    kwargs = dict(change)
    if "target_digest" in kwargs:
        kwargs["target"] = {**site.target, "digest": kwargs.pop("target_digest")}
    rows = kwargs.pop("rows", (1,))
    assert refused(site, rows=rows, **kwargs) == detail


def test_txt2img_off_on_the_desktop_is_unsupported(site):
    site.app.app_state.set_pipeline_stage_enabled("txt2img", False)

    assert refused(site) == "operation_unsupported"


def test_a_changed_pack_waits_for_nothing_and_is_refused(site):
    write_pack(site.pack.parent, rows=[*ROWS, {"text": "a fourth row"}])

    assert refused(site) == "source_changed"


# -- through the steps --------------------------------------------------------------------------------------------


@pytest.fixture
def env(site, tmp_path):
    environment = ControlEnv(tmp_path / "gateway", controls=dict(registry.CONTROLS))
    environment.actions._context = site.context
    environment.pair()
    yield SimpleNamespace(env=environment, site=site)
    environment.close()


def test_prepare_then_confirm_admits_the_run_once_with_its_provenance(env):
    gateway, site = env.env, env.site
    prepared = gateway.control(
        "run_pack", site.target, rows=[1, 2], settings={"steps": 25}, settings_version=1
    )
    summary = _summary(gateway.answer(prepared))

    assert summary["job_count"] == 2 and summary["title"] == "Run forest"
    assert gateway.admitted() == []
    ack = gateway.answer(gateway.confirm_control(prepared, summary["revision"]))

    assert ack["outcome"] == "applied" and len(ack["receipt"]["job_ids"]) == 2
    jobs = gateway.admitted()
    assert {job.steps for job in jobs} == {25}
    block = jobs[0].provenance.metadata[PHONE_CONTROL_KEY]
    assert (block["name"], block["settings"], block["kind"]) == (
        "run_pack",
        {"steps": 25},
        "control_request",
    )


def test_a_run_made_while_the_pc_was_away_is_compiled_and_admitted_on_arrival(env):
    gateway, site = env.env, env.site
    before = site.pack.read_bytes()

    ack = gateway.answer(
        gateway.control(
            "run_pack",
            site.target,
            step="queue",
            rows=[3],
            row_edits={"3": {"positive": "blue door"}},
        )
    )

    assert ack["outcome"] == "applied"
    [job] = gateway.admitted()
    assert job.positive_prompt.startswith("blue door")
    assert job.provenance.metadata[PHONE_CONTROL_KEY]["deferred"] is True
    assert site.pack.read_bytes() == before


def test_run_pack_has_landed():
    # The choice of computer wraps the pack run's own handler.
    assert "run_pack" in CONTROLS and registry.CONTROLS["run_pack"].inner is run_pack.HANDLER
    assert run_pack.HANDLER.setting_sets(ControlContext()) == []
    assert run_pack.HANDLER.section_sources(ControlContext()) == ()
    with pytest.raises(ActionRefused) as found:
        run_pack.HANDLER.compile(ControlContext(), None, None, lambda: 1)
    assert found.value.detail == "control_unavailable"


def test_a_stage_is_switched_on_for_this_run_only(site):
    before = site.app._build_stage_flags()

    phone = compiled(site, settings={"upscale": True})

    assert all("upscale" in job.stage_chain_labels for job in phone.records)
    assert {change["key"]: change["to"] for change in phone.changes}["upscale"] == "on"
    assert site.app._build_stage_flags() == before  # the desktop's own stages are not changed
    assert compiled(site, settings={"upscale": False}).changes == ()  # already off on the desktop


def test_face_pass_keeps_the_character_lora_for_this_run_only(site):
    """LORA-ID-08: the phone setting reaches the frozen job's stage and provenance; the desktop's own config is untouched."""

    on = compiled(site, settings={"adetailer": True, "face_lora": True})
    assert all(
        job.provenance.metadata.get("adetailer_keep_character_lora") is True for job in on.records
    )
    stage = next(s for s in on.records[0].stage_chain if s.stage_type == "adetailer")
    assert stage.extra.get("adetailer_keep_character_lora") is True

    off = compiled(site, settings={"adetailer": True})
    assert all(
        "adetailer_keep_character_lora" not in job.provenance.metadata for job in off.records
    )


# -- INSTANTID-USE: one choice on the phone, both units in the compiled job


@pytest.fixture
def instantid_site(site, tmp_path, monkeypatch):
    """The site with a Forge folder that holds InstantID's files (stand-ins) and one face picture."""

    from src.image_backends import forge_klein_assets as klein_assets
    from tests.conditioning.openpose_fixtures_210 import png_bytes, write_controlnet_weights
    from tests.image_backends.test_forge_identity_cl0 import Install

    webui = tmp_path / "webui"
    for name in ("instant-id_face-adapter_sdxl", "instant-id_controlnet_sdxl"):
        write_controlnet_weights(webui / "models" / "ControlNet" / f"{name}.safetensors", "sdxl")
    (webui / "models" / "OpenPose").mkdir(parents=True)
    monkeypatch.setenv("STABLENEW_WEBUI_ROOT", str(webui))
    install = Install(tmp_path, monkeypatch)
    install.write_all()
    monkeypatch.setattr(
        klein_assets, "resolve_owned_forge_data_dir", lambda *_a, **_k: install.data
    )
    faces = tmp_path / "identity_references"
    faces.mkdir()
    picture = png_bytes(200, 260, (120, 60, 30))
    (faces / "me.png").write_bytes(picture)
    monkeypatch.setattr(
        "src.pipeline.openpose_compile.default_snapshot_root", lambda: tmp_path / "snap" / "pose"
    )
    for module in ("conditioning.openpose_library", "pipeline.openpose_compile"):
        monkeypatch.setattr(f"src.{module}.identity_reference_root", lambda: faces)
    site.face = {
        "row": 2,
        "kind": "face",
        "picture": hashlib.sha256(picture).hexdigest(),
        "model": "instant-id_face-adapter_sdxl",
    }
    return site


def test_instantid_from_the_phone_compiles_to_exactly_both_units_and_is_shown_first(instantid_site):
    site = instantid_site
    plain = compiled(site, rows=(2,))
    action = compiled(site, rows=(2,), row_units=[site.face])
    [record] = action.records
    units = record.config["controlnet_units"]["units"]
    assert [
        (
            u["modality"],
            u["model"],
            u["asset"],
            u["weight"],
            u["guidance_start"],
            u["guidance_end"],
        )
        for u in units
    ] == [
        ("identity", "instant-id_face-adapter_sdxl", "me.png", 0.6, 0.0, 1.0),
        ("identity_keypoints", "instant-id_controlnet_sdxl", "me.png", 0.7, 0.0, 0.6),
    ]
    assert record.cfg_scale == plain.records[0].cfg_scale != 4.5  # never changed by itself
    [shown] = [change for change in action.changes if change["key"] == "row_2_face"]
    assert shown["to"] == (
        "InstantID · me.png · strength 0.6 · keypoints 0.7, guidance 0 to 0.6"
        f" · CFG {record.cfg_scale:g}"
    )
    with_cfg = compiled(site, rows=(2,), settings={"cfg_scale": 4.5}, row_units=[site.face])
    assert with_cfg.records[0].cfg_scale == 4.5
    assert "CFG 4.5" in next(c["to"] for c in with_cfg.changes if c["key"] == "row_2_face")
    assert "row_2_face" not in [change["key"] for change in plain.changes]


def test_the_packs_and_the_runs_settings_are_listed_by_name(site, tmp_path):
    from src.app.phone_control.run_pack import descriptor_set

    site.app.packs = [
        PromptPackInfo(name, write_pack(tmp_path, name)) for name in ("set 10", "Set 2", "alpha")
    ]
    listed = build_sections(site.context)[0].body["packs"]
    assert [pack["label"] for pack in listed] == ["alpha", "Set 2", "set 10"]

    found = descriptor_set(
        {"models": ["z/Alpha.safetensors", "a/beta.safetensors"], "samplers": ["Euler", "DDIM"]}
    )
    entries = {entry["key"]: entry for entry in found["settings"]}
    assert [choice["label"] for choice in entries["model"]["choices"]] == [
        "Alpha.safetensors",
        "beta.safetensors",
    ]
    assert [choice["id"] for choice in entries["sampler"]["choices"]] == ["DDIM", "Euler"]
    assert "default" not in entries["model"] and "default" not in entries["sampler"]


def test_a_run_says_which_lora_is_not_on_the_pc(site, monkeypatch):
    """LORA-FITS-LEFT: Forge would skip it without a word; row 2 of the pack uses it."""

    from src.controller.app_controller_services import pack_run_settings

    monkeypatch.setattr(pack_run_settings, "MissingLoras", lambda: {"detail_tweaker"}.__contains__)
    monkeypatch.setattr(pack_run_settings, "engine_refuses_missing", lambda *_args: False)
    action = compiled(site, rows=(2,))
    [record] = action.records
    assert not record.lora_tags and "<lora:" not in record.positive_prompt
    [line] = [line for line in action.lines if "Left out" in line]
    assert "detail_tweaker" in line and "its file is not on the PC" in line


def test_a_single_sdxl_run_leaves_out_what_is_made_for_sd1(site, monkeypatch):
    """LORA-FITS-LEFT: the filter also runs when no other model family is in the run."""

    from src.controller.app_controller_services import pack_run_settings
    from src.image_backends import model_policy_lora
    from src.image_backends.forge_klein_lora import KleinLoraStatus
    from src.pipeline.batch_extras_fit import OTHER_FAMILY, EmbeddingFamilies

    made_for_sd1 = SimpleNamespace(status=KleinLoraStatus.INCOMPATIBLE)
    monkeypatch.setattr(pack_run_settings, "_fit_family", lambda *_args: ("sdxl", ""))
    monkeypatch.setattr(
        model_policy_lora, "resolver_for_rule", lambda *_args: lambda _name: made_for_sd1
    )
    monkeypatch.setattr(EmbeddingFamilies, "__call__", lambda _self, _name: "sd1")
    rows = [
        {
            "text": "old oak",
            "loras": [["sd1_style", 0.6]],
            "negative_embeddings": [["old_neg", 1.0]],
        }
    ]
    path = write_pack(site.pack.parent, rows=rows)
    site.target = {"pack": pack_id("forest"), "digest": pack_digest(path)}
    action = compiled(site)
    [record] = action.records
    assert not record.lora_tags and "old_neg" not in record.negative_prompt
    [line] = [line for line in action.lines if "Left out" in line]
    assert "sd1_style" in line and "old_neg" in line and OTHER_FAMILY in line
