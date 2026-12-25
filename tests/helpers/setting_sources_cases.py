"""UXM-05: a fixed set of made-up packs, compiled the way Add to Job, a phone run and a batch compile them.

``tests/fixtures/setting_sources_records.json`` holds what these cases compiled to before the source map existed. To
make it again (only when a deliberate change of what runs has been agreed), run this file with the repository root as
the working directory and ``STABLENEW_SETTINGS_DIR`` set to an empty folder under the temporary folder: ``python -m tests.helpers.setting_sources_cases <empty folder>``.
"""

from __future__ import annotations

import copy
import itertools
import json
import os
import re
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from src.controller.app_controller_services import pack_model_batch_recipes as batch_recipes
from src.controller.app_controller_services import pack_model_batch_service as batch
from src.controller.app_controller_services.gui_config_service import (
    PackDraftConfig,
    build_stage_overrides,
)
from src.controller.app_controller_services.pack_draft_service import (
    build_pack_config,
    build_pack_entries,
)
from src.controller.app_controller_services.pack_run_settings import RunContext, decide_run_settings
from src.controller.recipe_extras_service import RecipeFit, build_lookup
from src.generation_profiles.extras import RecipeExtras
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V1
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.prompt_pack_job_builder import PromptPackNormalizedJobBuilder
from src.promptpacks.storage import CURRENT_PROMPTPACK_SCHEMA_VERSION
from src.utils.config import ConfigManager
from src.utils.file_io import read_prompt_pack
from src.utils.lora_scanner import LoRAResource
from src.utils.prompt_packs import PromptPackInfo
from tests.generation_profiles.test_profile_service import (
    OTHER_SDXL,
    SD15_MODEL,
    SDXL_MODEL,
    WORKING,
    _service,
)
from tests.helpers.own_settings import require_own_settings

KLEIN = KLEIN_PROFILE_V1.transformer.filename
ZIMAGE = ZIMAGE_PROFILE_V1.transformer.filename
BASELINE = Path(__file__).resolve().parents[1] / "fixtures" / "setting_sources_records.json"
FLAGS = {"txt2img": True, "img2img": False, "adetailer": False, "upscale": False}
RANDOMIZER = {"enabled": False, "max_variants": 0}
NO_WORDS = {
    "positive_enabled": False,
    "positive_text": "",
    "negative_enabled": False,
    "negative_text": "",
}
WORDS = {
    "positive_enabled": True,
    "positive_text": "soft light",
    "negative_enabled": True,
    "negative_text": "watermark",
}
#: The Pipeline page as Add to Job captures it.
PAGE = {
    "txt2img": {
        "model": SDXL_MODEL,
        "sampler_name": "Euler",
        "scheduler": "Normal",
        "steps": 22,
        "cfg_scale": 5.5,
        "width": 1024,
        "height": 1024,
        "seed": 1234,
        "clip_skip": 2,
    },
    "pipeline": {"images_per_prompt": 1, "loop_count": 1},
}
PACK = {
    "txt2img": {
        "model": SDXL_MODEL,
        "sampler_name": "DPM++ 2M",
        "scheduler": "Karras",
        "steps": 30,
        "cfg_scale": 7.0,
        "width": 832,
        "height": 1216,
        "seed": 77,
    }
}
RECIPE = {"sampler_name": "Euler a", "steps": 28, "cfg_scale": 6.0}
EXTRAS = RecipeExtras("golden light", "blurry", (("detail", 0.6),))
PACKS: dict[str, dict[str, Any]] = {
    "plain": {"preset": PACK},
    "bare": {"preset": {"pipeline": {"images_per_prompt": 2}}},
    "klein": {"preset": {"txt2img": {**PACK["txt2img"], "model": KLEIN}}},
    "zimage": {"preset": {"txt2img": {**PACK["txt2img"], "model": ZIMAGE}}},
    "family": {"preset": PACK, "model_settings": {"flux2_klein": {"txt2img": {"width": 896}}}},
    "matrix": {
        "preset": PACK,
        "text": "a [[place]] at dawn",
        "matrix": {
            "enabled": True,
            "mode": "fanout",
            "limit": 8,
            "slots": [{"name": "place", "values": ["castle", "harbour"]}],
        },
    },
}


class World:
    """One temporary installation: real settings merge, real compiler, made-up packs and recipes."""

    def __init__(self, root: Path) -> None:
        # Its own settings file, never this machine's: the output folder and the engine choice are in every record
        # of the baseline.
        settings = root / "settings"
        settings.mkdir(parents=True, exist_ok=True)
        own = {"output_dir": "output", "image_backend_default": "automatic"}
        (settings / "settings.json").write_text(json.dumps(own), encoding="utf-8")
        self.settings = settings
        self.config = ConfigManager(
            presets_dir=root / "presets",
            packs_dir=root / "packs",
            global_prompt_dir=root / "g",
            settings_dir=settings,
        )
        self.config.packs_dir.mkdir(parents=True, exist_ok=True)
        for name, pack in PACKS.items():
            row = {"index": 0, "text": pack.get("text", "a castle on a hill"), "negative": "fog"}
            row["loras"] = [["armor", 0.7]] if name == "plain" else []
            no_matrix = {"enabled": False, "mode": "fanout", "limit": 8, "slots": []}
            document: dict[str, Any] = {
                "schema_version": CURRENT_PROMPTPACK_SCHEMA_VERSION,
                "pack_data": {
                    "name": name,
                    "slots": [row],
                    "matrix": pack.get("matrix", no_matrix),
                },
                "preset_data": pack["preset"],
            }
            if "model_settings" in pack:
                document["model_settings"] = pack["model_settings"]
            self.path(name).write_text(json.dumps(document), encoding="utf-8")
        self.service = _service(root)
        saved = self.service.save_custom("Glow", OTHER_SDXL, {**WORKING, **RECIPE}, extras=EXTRAS)
        self.service.set_favorite(OTHER_SDXL, saved.ref)
        ids = itertools.count(1)
        self.builder = PromptPackNormalizedJobBuilder(
            config_manager=self.config,
            job_builder=JobBuilderV2(time_fn=lambda: 1.0, id_fn=lambda: f"job-{next(ids)}"),
            packs_dir=self.config.packs_dir,
        )
        self.context = batch_recipes.RecipeContext(self.service, dict(WORKING), {}, {})

    def path(self, name: str) -> Path:
        return Path(self.config.packs_dir) / f"{name}.json"

    def lookup(self) -> Any:
        detail = LoRAResource("detail", Path("/unused/detail.safetensors"), 12, [], "none")
        records = SimpleNamespace(records_for=lambda _kind: ())
        return build_lookup(self.service, RecipeFit(scan=lambda: ({"detail": detail}, records)))

    def draft(self, page: Mapping[str, Any], override: bool, words: Mapping[str, Any]) -> Any:
        base = copy.deepcopy(dict(page))
        return PackDraftConfig(
            base_config=base,
            global_prompt_policy=dict(words),
            stage_overrides=build_stage_overrides(copy.deepcopy(base)) if override else None,
        )

    def entries(
        self,
        name: str,
        *,
        page: Mapping[str, Any] = PAGE,
        override: bool = False,
        words: Mapping[str, Any] = NO_WORDS,
        typed: tuple[tuple[str, Any], ...] = (),
        flags: Mapping[str, bool] = FLAGS,
        at_choice: Mapping[str, Any] | None = None,
        trail: Any = None,
    ) -> list[Any]:
        """What Add to Job (or, with ``typed`` values, a phone run) puts in the draft for one pack."""

        draft = self.draft(page, override, words)
        pack_config = self.config.load_pack_config(name) or {}
        settings = decide_run_settings(
            RunContext(self.context, at_choice), self.path(name), pack_config, draft, typed
        )
        config = build_pack_config(
            draft,
            pack_config,
            dict(flags),
            dict(RANDOMIZER),
            overrides=typed,
            run_settings=settings,
            **({"trail": trail} if trail is not None else {}),
        )
        return build_pack_entries(
            name,
            PromptPackInfo(name=name, path=self.path(name)),
            list(read_prompt_pack(self.path(name))),
            config,
            dict(flags),
            dict(RANDOMIZER),
            **({"trail": trail} if trail is not None else {}),
        )

    def batch(
        self, *, override: bool, compile_entries: Callable[..., Any] | None = None
    ) -> batch.BatchPlan:
        models = (SDXL_MODEL, OTHER_SDXL, SD15_MODEL, KLEIN, ZIMAGE)
        request = batch.BatchRequest("cases", ("plain", "family"), models)
        base = batch.BatchBase(
            draft_config=self.draft(PAGE, override, NO_WORDS),
            stage_flags=dict(FLAGS),
            randomizer_metadata=dict(RANDOMIZER),
            recipe_context=self.context,
        )
        recipes = batch_recipes.resolve_recipes(self.context, models)
        sources = [
            batch.PackSource(
                name,
                PromptPackInfo(name=name, path=self.path(name)),
                self.config.load_pack_config(name) or {},
                tuple(read_prompt_pack(self.path(name))),
            )
            for name in request.pack_ids
        ]
        cells = batch.compile_cells(
            request, base, sources, compile_entries or self.builder.build_jobs, recipes
        )
        return batch.build_plan(request, cells, None, recipes)


#: Case name -> what ``World.entries`` gets.
CASES: dict[str, dict[str, Any]] = {
    "plain": {"name": "plain"},
    "defaults": {"name": "bare", "page": {"pipeline": {}}},
    "page": {"name": "bare"},
    "override": {"name": "plain", "override": True},
    "words": {"name": "plain", "words": WORDS},
    "face": {"name": "plain", "flags": {**FLAGS, "adetailer": True, "upscale": True}},
    "recipe": {"name": "plain", "typed": (("model", OTHER_SDXL),)},
    "recommended": {"name": "plain", "typed": (("model", SD15_MODEL),)},
    "family": {"name": "family", "typed": (("model", KLEIN),)},
    "klein": {"name": "klein", "words": WORDS},
    "zimage": {"name": "zimage", "words": WORDS},
    "matrix": {"name": "matrix"},
    "phone": {"name": "plain", "typed": (("steps", 41), ("cfg_scale", 3.5))},
}
#: Drawn afresh by every compile, or (the version) moving with every commit.
FRESH = ("job_id", "resolved_config_id", "app_version")


def compile_case(world: World, case: str, *, trail: Any = None, **build: Any) -> list[Any]:
    lookup = world.lookup() if case == "recipe" else None
    entries = world.entries(**CASES[case], trail=trail)
    return world.builder.build_jobs(entries, recipe_extras=lookup, **build)


#: The keys of the engine choice a compiled record keeps.
ENGINE_CHOICE = {"engine", "mode", "reason"}


def frozen(records: Any, root: Path) -> list[Any]:
    """The whole record without its ids and the sentence that explains the picture engine (it has its own tests), and
    with this machine's folders and path style taken out."""

    def clean(value: Any) -> Any:
        if isinstance(value, Mapping):
            skip = {*FRESH, "reason"} if set(value) == ENGINE_CHOICE else FRESH
            return {str(key): clean(item) for key, item in value.items() if key not in skip}
        if isinstance(value, list | tuple):
            return [clean(item) for item in value]
        if isinstance(value, str):
            value = value.replace("\\", "/").replace(root.as_posix(), "<root>")
            return re.sub("custom-[0-9a-f]{12}", "custom-saved", value)
        return value

    return [clean(json.loads(json.dumps(r.to_dict(), default=str))) for r in records]


def all_records(root: Path) -> dict[str, list[Any]]:
    world = World(root)
    # The compiler reads the saved engine choice through this folder, not through the world's own settings object. What
    # Automatic sends to ComfyUI grows with each proven kind; these cases compare settings, so here nothing is proven.
    with (
        patch.dict(os.environ, {"STABLENEW_SETTINGS_DIR": str(world.settings)}),
        patch("src.pipeline.image_engine_choice.PROVEN_ON_COMFYUI", frozenset()),
    ):
        return _records_of(world, root)


def _records_of(world: World, root: Path) -> dict[str, list[Any]]:
    found = {case: frozen(compile_case(world, case), root) for case in CASES}
    for override in (False, True):
        found["batch_override" if override else "batch"] = [
            {
                "cell": [cell.pack_id, cell.model],
                "problem": cell.problem,
                "records": frozen(cell.records, root),
            }
            for cell in world.batch(override=override).cells
        ]
    return found


if __name__ == "__main__":
    require_own_settings(Path(sys.argv[1]))
    text = json.dumps(all_records(Path(sys.argv[1])), sort_keys=True, separators=(",", ":"))
    BASELINE.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(f"{BASELINE.name}: {len(text)} characters")
