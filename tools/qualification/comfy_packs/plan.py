"""The frozen plan: one prompt of every live pack that both engines take, compiled twice by the app's own planner.

The plan holds pack names, prompts and model files, so it lives in a folder outside the repository.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from tools.qualification.comfy_facepass.plan import (
    COMFY,
    FORGE,
    PlanRefused,
    lora_tags,
    plan_digest,
)
from tools.qualification.comfy_packs.plain import NEGATIVE, POLICY, for_the_body, held_in

SCHEMA = "stablenew.comfy-packs-plan.v1"
ENGINES = (FORGE, COMFY)
SDXL, KLEIN = "sdxl", "flux2_klein"
#: Running order of the model families, and the only ones with a leg on both engines.
FAMILIES = (SDXL, KLEIN)
FACE_PASS = ("pack", "off")
SEED, VARIATION_SEED = 20261224, 412061122
ROWS_TRIED = 30
PART_MINUTES = 90

#: Written before the first picture and part of the digest. ``verdict`` reads the numbers from the plan, not from here.
RULES: dict[str, Any] = {
    "min_pairs": 8,
    "min_models": {SDXL: 3, KLEIN: 1},
    "forge_share_at_most": 14 / 24,
    "extra_broken_per_pairs": 24,
    "machine_failures_share_at_most": 0.1,
    "text": (
        "A feature is judged on every pair whose job uses it. 'Same' is half a point for each engine. There is enough "
        "evidence for a feature when all of its pairs are answered, at least 8 pairs count, on at least 3 checkpoints "
        "for SDXL (1 for Klein), Forge has at most 14 of every 24 points, ComfyUI has at most one more broken picture "
        "than Forge for every 24 pairs begun, and at most one in ten of its planned pairs fell out at the machine "
        "checks. A face pass pair counts for the face pass only when both engines found and redrew something. Features "
        "are not tested one by one: a pair counts for everything its job uses. Time and memory decide nothing."
    ),
}

#: Seconds, from the owner's Forge jobs since 12 December 2026 (30 steps at about one megapixel: median 13 s, 28 s with
#: the face pass). Loading and starting are cautious guesses, and ComfyUI is taken to be as fast as Forge.
TIMES = {
    "start": 90,
    "job": 6,
    "step_megapixel": 0.3,
    "face_pass": 18,
    "model_load": 30,
}

NEVER_COVERED = {
    "Z-Image": "Z-Image has no ComfyUI leg in StableNew, so there is nothing to compare.",
    "Klein 9B": "Klein 9B has no ComfyUI profile in StableNew: it runs on Forge only.",
}


class CannotCompile(Exception):
    """An engine or the planner refuses this prompt; the text is the reason in the app's own words."""


class Pack(NamedTuple):
    name: str
    sha256: str
    #: The model the pack itself names ("" when it leaves the model open).
    model: str
    family: str
    rows: int
    stages: tuple[str, ...]
    #: Why the model the pack names cannot be used ("": no reason known).
    problem: str = ""


class Compiled(NamedTuple):
    record: dict[str, Any]
    model: str
    prompt: str
    negative: str
    settings: dict[str, Any]
    features: tuple[tuple[str, str], ...]


class PackSource(Protocol):
    def packs(self) -> Iterable[Pack]: ...

    def compile(
        self, pack: Pack, row: int, engine: str, *, face_pass: str, words: str | None = None
    ) -> Compiled:
        """``words``: positive words in place of the pack's own, which then adds no words at all."""
        ...


def _left_out(pack: Pack) -> str | None:
    """Why a pack cannot be in the test at all, before anything is compiled."""

    if not pack.model:
        return "The pack names no model of its own, so there is no fixed model to compare."
    if pack.family == "z_image":
        return NEVER_COVERED["Z-Image"]
    if pack.family == KLEIN and "9b" in pack.model.lower():
        return NEVER_COVERED["Klein 9B"]
    if "upscale" in pack.stages:
        return "The pack uses upscale, which ComfyUI does not do in StableNew."
    return None


def _pair(
    source: PackSource, pack: Pack, row: int, face_pass: str, words: str | None
) -> dict[str, Compiled]:
    own = {} if words is None else {"words": words}
    pair = {e: source.compile(pack, row, e, face_pass=face_pass, **own) for e in ENGINES}
    forge, comfy = pair[FORGE], pair[COMFY]
    if forge.prompt != comfy.prompt:
        raise CannotCompile("the planner picks other words for each engine")
    changed = sorted(
        key
        for key in {*forge.settings, *comfy.settings}
        if forge.settings.get(key) != comfy.settings.get(key)
    )
    if changed:
        raise CannotCompile(f"the planner sets {', '.join(changed)} differently for each engine")
    return pair


def _entry(pack: Pack, row: int, skipped: list[dict[str, Any]], pair: Mapping[str, Compiled]):
    forge = pair[FORGE]
    return {
        "pack": pack.name,
        "pack_sha256": pack.sha256,
        "row": row,
        "prompt": forge.prompt,
        "rows_skipped": skipped,
        "family": pack.family,
        "models": {engine: pair[engine].model for engine in ENGINES},
        "loras": [list(tag) for tag in lora_tags(forge.prompt)],
        "negative": {engine: pair[engine].negative for engine in ENGINES},
        "settings": forge.settings,
        "features": [list(item) for item in forge.features],
        "comfy_only_features": [list(i) for i in pair[COMFY].features if i not in forge.features],
        "records": {engine: pair[engine].record for engine in ENGINES},
    }


def job_seconds(entry: Mapping[str, Any]) -> float:
    """One finished picture on a warm engine that holds the model already."""

    settings = entry["settings"]
    size = settings["width"] * settings["height"] / 1_000_000
    face = TIMES["face_pass"] if ["adetailer", "base"] in entry["features"] else 0
    return TIMES["job"] + TIMES["step_megapixel"] * settings["steps"] * size + face


def estimate_minutes(entries: Sequence[Mapping[str, Any]]) -> float:
    if not entries:
        return 0.0
    jobs = sum(job_seconds(entry) for entry in entries)
    loads = len({entry["models"][FORGE] for entry in entries}) * TIMES["model_load"]
    return round(2 * (TIMES["start"] + jobs + loads) / 60, 1)


def _parts(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Grouped by family and then by checkpoint, cut before a part would pass ``PART_MINUTES``."""

    parts: list[list[dict[str, Any]]] = []
    for family in FAMILIES:
        current: list[dict[str, Any]] = []
        for entry in (e for e in entries if e["family"] == family):
            if current and estimate_minutes([*current, entry]) > PART_MINUTES:
                parts.append(current)
                current = []
            current.append(entry)
        if current:
            parts.append(current)
    found = []
    for number, members in enumerate(parts, start=1):
        # Turned round in every second part, so no engine always runs first.
        order = ENGINES if number % 2 else ENGINES[::-1]
        found.append(
            {
                "part": number,
                "engines": list(order),
                "pairs": [entry["id"] for entry in members],
                "minutes": estimate_minutes(members),
            }
        )
    return found


def _body_lora(source: PackSource, pair: Mapping[str, Compiled]) -> str | None:
    """Why a pack is left out of a plain-words plan, when one of its LoRAs is there for the body."""

    words_of = getattr(source, "lora_words", str)
    for name, _weight in lora_tags(pair[FORGE].prompt):
        if for_the_body(words_of(name)):
            return f"Its LoRA {name} is there for nudity or a body part."
    return None


def _missing_lora(source: PackSource, pair: Mapping[str, Compiled]) -> str | None:
    """Why a pack is left out: ComfyUI refuses a LoRA that is not there, and Forge would run without it."""

    missing = getattr(source, "lora_missing", lambda _name: False)
    for name, _weight in lora_tags(pair[FORGE].prompt):
        if missing(name):
            return f"Its LoRA {name} is not on this PC."
    return None


def _refuse_held_words(
    source: PackSource, pack: Pack, entry: Mapping[str, Any], words: str
) -> None:
    held = getattr(source, "held_words", lambda _pack: ())(pack)
    if found := held_in(entry, held, (words, NEGATIVE)):
        raise PlanRefused(
            f"{pack.name}: the plain words plan still holds saved global or face pass words: "
            f"{', '.join(found[:5])}. No plan is frozen."
        )


def build_plan(
    source: PackSource,
    *,
    face_pass: str = "pack",
    prompts: Sequence[str] | None = None,
    log: Callable[[str], None] = lambda _text: None,
) -> dict[str, Any]:
    """``prompts``: plain positive words, taken in turn by the packs, in place of the packs' own."""

    if face_pass not in FACE_PASS:
        raise PlanRefused(f"the face pass is one of {FACE_PASS}")
    entries: list[dict[str, Any]] = []
    left_out: list[dict[str, Any]] = []
    for pack in source.packs():
        reason = _left_out(pack)
        if reason is None and pack.family not in FAMILIES:
            reason = pack.problem or (
                f"StableNew does not know this model as SDXL or Klein ({pack.family})."
            )
        skipped: list[dict[str, Any]] = []
        words = prompts[len(entries) % len(prompts)] if prompts else None
        for row in range(min(pack.rows, ROWS_TRIED)) if reason is None else ():
            try:
                pair = _pair(source, pack, row, face_pass, words)
            except CannotCompile as exc:
                skipped.append({"row": row, "reason": str(exc)})
                continue
            reason = _missing_lora(source, pair)
            if reason is None and words is not None:
                reason = _body_lora(source, pair)
            if reason:
                left_out.append({"pack": pack.name, "reason": reason})
            else:
                entry = _entry(pack, row, skipped, pair)
                if words is not None:
                    _refuse_held_words(source, pack, entry, words)
                entries.append(entry)
            break
        else:
            if reason is None:
                first = skipped[0]["reason"] if skipped else "the pack has no prompt"
                reason = f"None of the {len(skipped)} prompts tried runs on both engines: {first}"
            left_out.append({"pack": pack.name, "reason": reason})
        log(f"{pack.name}: {reason or 'in the plan'}")
    if not entries:
        raise PlanRefused("no pack can run on both engines")
    entries.sort(
        key=lambda e: (FAMILIES.index(e["family"]), e["models"][FORGE].lower(), e["pack"].lower())
    )
    for number, entry in enumerate(entries, start=1):
        entry["id"] = f"p{number:02d}"
    return {
        "schema": SCHEMA,
        "face_pass": face_pass,
        "words": "plain" if prompts else "pack",
        "seed": SEED,
        "variation_seed": VARIATION_SEED,
        "rules": RULES,
        "times": TIMES,
        "never_covered": NEVER_COVERED,
        "parts": _parts(entries),
        "pairs": entries,
        "left_out": left_out,
    }


def part_of(plan: Mapping[str, Any], number: int) -> Mapping[str, Any]:
    for part in plan["parts"]:
        if part["part"] == number:
            return part
    raise PlanRefused(f"the plan has parts 1 to {len(plan['parts'])}, not {number}")


def pairs_of(plan: Mapping[str, Any], number: int) -> list[Mapping[str, Any]]:
    by_id = {entry["id"]: entry for entry in plan["pairs"]}
    return [by_id[ident] for ident in part_of(plan, number)["pairs"]]


# -- the live packs ---------------------------------------------------------------------------------------------------

_STAGES = ("txt2img", "img2img", "adetailer", "upscale")
_SETTINGS = {FORGE: "webui", COMFY: "comfyui"}


@contextmanager
def picture_engine(engine: str) -> Iterator[None]:
    """Compile as if Settings named this engine. Only this process sees it; the settings file is not touched."""

    from src.api import webui_runtime_identity as identity

    original = identity.load_backend_settings
    identity.load_backend_settings = lambda *args, **kwargs: {
        **original(*args, **kwargs),
        "image_backend_default": _SETTINGS[engine],
    }
    try:
        yield
    finally:
        identity.load_backend_settings = original


class LivePacks:
    """Reads the app's prompt packs and compiles them on the app's own path. It never writes one."""

    def __init__(self, output: Path, config_manager: Any = None, registry: Any = None) -> None:
        from src.controller.global_prompt_policy_service import read_current_policy
        from src.utils.config import ConfigManager

        self.output = str(output)
        self.manager = config_manager or ConfigManager()
        self.policy = read_current_policy(None, self.manager, lambda _text: None)
        self._read: dict[str, tuple[Any, dict[str, Any], list[Any], dict[str, Any]]] = {}
        self._loras: Mapping[str, Any] | None = None
        self._registry = registry
        self._files: tuple[set[str], set[str]] | None = None

    def _scanned_loras(self) -> Mapping[str, Any]:
        if self._loras is None:
            from src.utils.lora_scanner import get_lora_scanner

            try:
                self._loras = get_lora_scanner(None).scan_loras(read_only=True)
            except OSError:
                self._loras = {}
        return self._loras

    def lora_words(self, name: str) -> str:
        """A LoRA's name and the trigger words its own files on this PC give."""

        found = self._scanned_loras().get(name)
        return " ".join([name, *(found.keywords if found else ())])

    def lora_missing(self, name: str) -> bool:
        """Whether no LoRA file here has this name. With no LoRA found at all, nothing is known."""

        found = self._scanned_loras()
        known = {key.casefold() for key in found}
        known |= {item.path.stem.casefold() for item in found.values()}
        return bool(known) and not {name.casefold(), Path(name).name.casefold()} & known

    def _model_problem(self, model: str) -> str:
        """The real reason a named model is not known: its file is not here, or it is a LoRA."""

        from src.assets import AssetKind, AssetRegistry
        from src.image_backends.model_policy_lookup import _model_key

        if self._files is None:
            roots = (self._registry or AssetRegistry()).supported_roots()
            checkpoints: set[str] = set()
            loras: set[str] = set()
            for kind, root in roots:
                wanted = {AssetKind.CHECKPOINT: checkpoints, AssetKind.LORA: loras}.get(kind)
                if wanted is not None and root.is_dir():
                    wanted.update(_model_key(p.name) for p in root.rglob("*") if p.is_file())
            self._files = checkpoints, loras
        checkpoints, loras = self._files
        key = _model_key(model)
        if not checkpoints or key in checkpoints:
            return ""
        if key in loras:
            return f"Its model {model} is a LoRA file, not a checkpoint."
        return f"Its model file {model} is not on this PC."

    def held_words(self, pack: Pack) -> list[str]:
        """The saved global words and the pack's own words, none of which belongs in a plain words plan."""

        _info, config, _rows, _matrix = self._read[pack.name]
        found = [self.policy["positive_text"], self.policy["negative_text"]]
        found += [
            self.manager.get_global_positive_prompt(),
            self.manager.get_global_negative_prompt(),
        ]
        for section, keys in _WORD_SETTINGS.items():
            found += [(config.get(section) or {}).get(key) for key in keys]
        return [str(text) for text in found if text]

    def packs(self) -> Iterator[Pack]:
        from src.image_backends.model_policy import RegistryFamilyLookup, resolve_model_policy
        from src.utils.file_io import read_prompt_pack
        from src.utils.prompt_packs import discover_packs

        for info in discover_packs(self.manager.packs_dir):
            data = info.path.read_bytes()
            config = self.manager.load_pack_config(info.name) or {}
            rows = read_prompt_pack(info.path)
            model, matrix = _own_settings(data)
            switches = config.get("pipeline") or {}
            self._read[info.name] = (info, config, rows, matrix)
            family = str(
                resolve_model_policy(model, family_lookup=RegistryFamilyLookup()).family
                if model
                else ""
            )
            unknown = bool(model) and family not in (*FAMILIES, "z_image")
            yield Pack(
                name=info.name,
                sha256=hashlib.sha256(data).hexdigest(),
                model=model,
                family=family,
                rows=len(rows),
                stages=tuple(s for s in _STAGES if switches.get(f"{s}_enabled")),
                problem=self._model_problem(model) if unknown else "",
            )

    def compile(
        self, pack: Pack, row: int, engine: str, *, face_pass: str, words: str | None = None
    ) -> Compiled:
        from src.controller.app_controller_services.gui_config_service import PackDraftConfig
        from src.controller.app_controller_services.pack_draft_service import (
            build_pack_config,
            build_pack_entries,
        )
        from src.pipeline.image_engine_choice import _comfy_refusal, features_used
        from src.pipeline.job_builder_v2 import JobBuilderV2
        from src.pipeline.prompt_pack_job_builder import PromptPackNormalizedJobBuilder

        info, config, rows, matrix = self._read[pack.name]
        config = _fixed_seeds(config, self.output)
        row_overrides = None
        if words is not None:
            config, matrix = _without_words(config), {}
            row_overrides = {row: _plain_row(info.path, row, pack.family, words)}
        flags = {
            stage: stage in pack.stages and not (stage == "adetailer" and face_pass == "off")
            for stage in _STAGES
        }
        config["pipeline"].update({f"{stage}_enabled": on for stage, on in flags.items()})
        randomizer = {"enabled": False}
        policy = self.policy if words is None else dict(POLICY)
        draft = build_pack_config(PackDraftConfig({}, policy, None), config, flags, randomizer)
        entries = build_pack_entries(
            info.name,
            info,
            rows,
            draft,
            flags,
            randomizer,
            slots=(row,),
            row_overrides=row_overrides,
        )
        if matrix.get("enabled"):
            # One cell of the matrix, drawn from a fixed seed: the same words for both engines.
            one_cell = {**matrix, "limit": 1, "sample_seed": SEED}
            entries = [replace(entry, matrix_override=one_cell) for entry in entries]
        with picture_engine(engine):
            builder = PromptPackNormalizedJobBuilder(
                config_manager=self.manager,
                job_builder=JobBuilderV2(),
                packs_dir=self.manager.packs_dir,
                lora_selection_policy=True,
            )
            if words is not None:
                # The planner reads the pack's saved settings itself: they lose their words here as well.
                read = builder._load_pack_config
                builder._load_pack_config = lambda pack_id: _without_words(read(pack_id) or {})
            try:
                jobs = builder.build_jobs(entries)
            except (ValueError, RuntimeError, LookupError, OSError) as exc:
                raise CannotCompile(str(exc) or type(exc).__name__) from exc
            if not jobs:
                raise CannotCompile("the planner makes no job from this prompt")
            job = jobs[0]
            stamped = (job.backend_options.get("image") or {}).get("backend_id")
            if stamped != engine:
                raise CannotCompile(f"the planner sends this job to {stamped}, not to {engine}")
            refusal = _comfy_refusal(job) if engine == COMFY else None
        if refusal:
            raise CannotCompile(refusal)
        record = json.loads(json.dumps(job.to_dict()))
        return Compiled(
            record=record,
            model=job.base_model,
            prompt=job.positive_prompt,
            negative=job.negative_prompt,
            settings=_settings_of(record),
            features=features_used(job),
        )


def _own_settings(data: bytes) -> tuple[str, dict[str, Any]]:
    """The model and the matrix the pack file itself holds, before the app fills in its defaults."""

    try:
        document = json.loads(data.decode("utf-8-sig"))
    except ValueError:
        return "", {}
    if not isinstance(document, dict):
        return "", {}
    section = (document.get("preset_data") or {}).get("txt2img") or {}
    matrix = (document.get("pack_data") or {}).get("matrix") or {}
    return str(section.get("model") or "").strip(), dict(matrix)


def _fixed_seeds(config: Mapping[str, Any], output: str) -> dict[str, Any]:
    """The pack's settings with one seed for all. A pack that varies the seed still does, from one fixed seed."""

    fixed = deepcopy(dict(config))
    fixed.setdefault("txt2img", {}).update(seed=SEED, subseed=VARIATION_SEED)
    fixed.setdefault("adetailer", {})["seed"] = SEED
    fixed.setdefault("pipeline", {})["output_dir"] = output
    return fixed


_WORD_SETTINGS = {
    "txt2img": ("prompt", "negative_prompt"),
    "adetailer": (
        "prompt",
        "negative_prompt",
        "ad_prompt",
        "ad_negative_prompt",
        "ad_hands_prompt",
        "ad_hands_negative_prompt",
        "adetailer_prompt",
        "adetailer_negative_prompt",
        "adetailer_hands_prompt",
        "adetailer_hands_negative_prompt",
    ),
}


def _without_words(config: Mapping[str, Any]) -> dict[str, Any]:
    """The pack's settings with every word setting blank. Left out, the app's default words would fill it."""

    bare = deepcopy(dict(config))
    for section, keys in _WORD_SETTINGS.items():
        bare[section] = {**(bare.get(section) or {}), **dict.fromkeys(keys, "")}
    return bare


def _plain_row(path: Path, row: int, family: str, words: str) -> Any:
    """The pack's row with its LoRAs and conditioning, and only these words: no negative words, no embeddings."""

    from src.controller.app_controller_services.pack_draft_service import edited_row
    from src.promptpacks.model_sections import apply_row_section
    from src.promptpacks.storage import load_prompt_pack_document, prompt_pack_rows

    rows = prompt_pack_rows(load_prompt_pack_document(path))
    if row >= len(rows):
        raise CannotCompile("the pack's row cannot be read")
    found = apply_row_section(rows[row], family)[0]
    return replace(edited_row(found, words, ""), embeddings=(), negative_embeddings=())


def _settings_of(record: Mapping[str, Any]) -> dict[str, Any]:
    config = record["workload"]["config"]
    stage = next(s for s in record["stages"] if s["stage_type"] == "txt2img")
    keys = ("seed", "subseed", "subseed_strength", "width", "height", "clip_skip", "vae")
    return {
        **{key: config.get(key) for key in keys},
        **{key: stage[key] for key in ("steps", "cfg_scale", "sampler_name", "scheduler")},
    }


__all__ = [
    "COMFY",
    "ENGINES",
    "FORGE",
    "KLEIN",
    "RULES",
    "SDXL",
    "CannotCompile",
    "Compiled",
    "LivePacks",
    "Pack",
    "PlanRefused",
    "build_plan",
    "estimate_minutes",
    "job_seconds",
    "pairs_of",
    "part_of",
    "picture_engine",
    "plan_digest",
]
