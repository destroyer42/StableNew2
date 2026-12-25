"""An ``image_recipe`` saved for an exact profile: that profile version with its own engine's file, or a refusal."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.app.batch_inbox import BatchRejected, RejectReason, parse_batch_bytes
from src.app.batch_inbox import exact_recipe as exact_module
from src.app.batch_inbox.planning import ImageRecipePlanner
from src.app.batch_inbox.service import is_reprocess
from src.image_backends.comfy_klein_profile import LATEST_KLEIN_COMFY_PROFILE as KLEIN
from src.image_backends.forge_zimage_profile import latest_zimage_profile
from src.pipeline import image_edit_inputs
from src.pipeline.cli_njr_builder import build_cli_njr
from src.utils.checkpoint_identity import checkpoint_key

ZIMAGE_FILE = "zImageTurbo_turbo.safetensors"
ZIMAGE = latest_zimage_profile(ZIMAGE_FILE)


def recipe(
    profile: Any = ZIMAGE,
    file: str = ZIMAGE_FILE,
    *,
    version: int | None = None,
    flow_shift: float | None = None,
    **settings: Any,
) -> Any:
    reference = dict(profile.reference())
    if version is not None:
        reference["version"] = version
    return SimpleNamespace(
        model=SimpleNamespace(
            kind="exact_profile",
            display_name=profile.display_name,
            model_key=checkpoint_key(file),
            exact_profile=reference,
        ),
        settings=settings,
        phone_values={},
        flow_shift=flow_shift,
        extras=(),
    )


def plan(inbox: Any, saved: Any, offered: Any = (ZIMAGE_FILE,), **intent: Any) -> Any:
    batch = inbox.batch(intents=[inbox.recipe(**intent)])
    parsed = parse_batch_bytes(inbox.encode(batch), source_roots=[inbox.root])
    planner = ImageRecipePlanner(
        lambda name, revision: saved,
        lambda: None if offered is None else list(offered),
        output_dir=lambda: str(inbox.root / "out"),
    )
    (record,) = planner.plan(parsed, 0, parsed.intents[0])
    return record


@pytest.fixture
def pictures(inbox: Any, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setattr(
        image_edit_inputs, "default_snapshot_root", lambda: inbox.root / "snapshots"
    )
    Image.new("RGB", (768, 768), (40, 90, 140)).save(inbox.source)
    mask = Image.new("L", (768, 768), 0)
    mask.paste(255, (256, 256, 512, 512))
    mask.save(inbox.root / "mask.png")
    return {"source": str(inbox.source), "mask": str(inbox.root / "mask.png")}


def pinned(record: Any) -> dict[str, Any]:
    return dict(record.backend_options["image"]["model_profile"])


def test_an_exact_recipe_runs_its_pinned_profile_with_the_profiles_own_values(inbox) -> None:
    record = plan(inbox, recipe(), seed=7)

    (stage,) = record.stage_chain
    assert pinned(record) == dict(ZIMAGE.reference())
    assert stage.model == ZIMAGE_FILE
    assert (stage.sampler_name, stage.scheduler) == (ZIMAGE.sampler, ZIMAGE.scheduler)
    assert (stage.steps, stage.cfg_scale) == (ZIMAGE.steps, ZIMAGE.cfg_scale)
    assert (record.config["width"], record.config["height"]) == ZIMAGE.geometries[0]


@pytest.mark.parametrize("route", ["source", "mask", "outpaint"])
def test_each_picture_route_builds_on_the_pinned_profile(inbox, pictures, route) -> None:
    extra = {
        "source": {},
        "mask": {"mask": {"path": pictures["mask"]}},
        "outpaint": {"outpaint": {"left": 128, "right": 128}},
    }[route]

    record = plan(inbox, recipe(), source=pictures["source"], **extra)

    assert is_reprocess(record)
    assert pinned(record) == dict(ZIMAGE.reference())
    assert record.stage_chain[0].model == ZIMAGE_FILE


@pytest.mark.parametrize(
    ("saved", "intent", "words"),
    [
        ({"steps": ZIMAGE.steps + 3}, {}, "steps"),
        ({"sampler_name": "DPM++ 2M"}, {}, "sampler_name"),
        ({"scheduler": "Karras"}, {}, "scheduler"),
        ({"cfg_scale": 5.0}, {}, "cfg_scale"),
        ({"vae": "other.safetensors"}, {}, "vae"),
        ({}, {"negative_prompt": "blurry"}, "negative prompt"),
        ({"flow_shift": 3.0}, {}, "flow shift"),
    ],
)
def test_a_setting_the_profile_does_not_allow_is_refused_with_the_reason(
    inbox, saved, intent, words
) -> None:
    with pytest.raises(ValueError, match=words):
        plan(inbox, recipe(**saved), **intent)


def test_a_moved_version_an_absent_file_and_an_unknown_list_are_refused(inbox) -> None:
    with pytest.raises(ValueError, match="pins version"):
        plan(inbox, recipe(version=ZIMAGE.version - 1))
    with pytest.raises(BatchRejected) as absent:
        plan(inbox, recipe(), offered=["other.safetensors"])
    assert absent.value.reason is RejectReason.MODEL_MISSING
    with pytest.raises(ValueError, match="not known"):
        plan(inbox, recipe(), offered=None)


def test_a_comfy_profile_asks_its_own_engine_and_refuses_what_it_cannot_do(
    inbox, pictures, monkeypatch
) -> None:
    saved = recipe(KLEIN, KLEIN.model_name)
    monkeypatch.setattr(exact_module, "offered_backend_models", lambda: ())
    with pytest.raises(BatchRejected):  # the WebUI list naming the file does not make it offered
        plan(inbox, saved, offered=[KLEIN.model_name])

    monkeypatch.setattr(
        exact_module,
        "offered_backend_models",
        lambda: ((KLEIN.display_name, KLEIN.model_name),),
    )
    record = plan(inbox, saved, offered=None)
    assert pinned(record) == dict(KLEIN.reference())
    assert (record.config["width"], record.config["height"]) == KLEIN.geometries[0]
    free = plan(inbox, saved, offered=None, width=640, height=512)  # its size rule takes this one
    assert (free.config["width"], free.config["height"]) == (640, 512)
    with pytest.raises(ValueError, match="size 648x512 is not supported"):
        plan(inbox, saved, width=648, height=512)
    for extra in ({}, {"mask": {"path": pictures["mask"]}}):
        with pytest.raises((ValueError, RuntimeError), match="cannot"):
            plan(inbox, saved, source=pictures["source"], **extra)


def test_a_checkpoint_recipe_builds_the_same_record_as_before(inbox) -> None:
    saved = SimpleNamespace(
        model=SimpleNamespace(kind="model", display_name="juggernaut.safetensors"),
        settings={"steps": 20, "width": 832, "height": 1216, "sampler_name": "DPM++ 2M"},
        phone_values={},
    )

    record = plan(inbox, saved, offered=["juggernaut.safetensors"], seed=7)

    txt2img = {
        **saved.settings,
        "model": "juggernaut.safetensors",
        "seed": 7,
        "negative_prompt": "",
    }
    before = build_cli_njr(
        prompt="a lighthouse",
        config={
            "txt2img": txt2img,
            "pipeline": {
                "img2img_enabled": False,
                "adetailer_enabled": False,
                "upscale_enabled": False,
            },
        },
        batch_size=1,
        run_name=None,
    )
    assert record.stage_chain == before.stage_chain
    assert record.config == before.config
