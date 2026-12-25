"""UXM-05: which layer supplied each setting of a compiled job, noted at the merge steps that already exist.

Nothing here merges a setting or changes one. A caller that merges hands every intermediate result to a ``SourceTrail``;
the compiler finishes the map against what the job really holds, and only when it was given a ``SourceCollector`` (the
Preview does that, a queued job never carries the map). The map travels on ``PackJobEntry.setting_sources``, beside
``config_snapshot``: inside it, it would enter the compile cache key and the job.

Pure: mappings in, a map out; no I/O. The map holds setting names and values, never prompt text.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from src.pipeline.unread_settings import unread_settings
from src.prompting.pack_model_settings import uses_global_negative

# Layers, weakest first. The words for them are in ``setting_source_lines``.
PROGRAM = "program"
APP = "app"
PAGE = "page"
PACK = "pack"
PACK_MODEL = "pack_model"
RECIPE = "recipe"
CHANGED = "changed"  # on the Pipeline page, after its model was picked
TYPED = "typed"
RULES = "rules"
DRAWN = "drawn"
LEFT_OUT = "left_out"

#: The watched numbers and choices of a merged configuration, by the name a run setting has: ``(section, keys)``.
_VALUES: Mapping[str, tuple[str, tuple[str, ...]]] = {
    "model": ("txt2img", ("model",)),
    "vae": ("txt2img", ("vae",)),
    "sampler": ("txt2img", ("sampler_name", "sampler")),
    "scheduler": ("txt2img", ("scheduler",)),
    "steps": ("txt2img", ("steps",)),
    "cfg_scale": ("txt2img", ("cfg_scale",)),
    "width": ("txt2img", ("width",)),
    "height": ("txt2img", ("height",)),
    "clip_skip": ("txt2img", ("clip_skip",)),
    "seed": ("txt2img", ("seed",)),
    "subseed_strength": ("txt2img", ("subseed_strength",)),
    "images_per_prompt": ("pipeline", ("images_per_prompt",)),
    "loop_count": ("pipeline", ("loop_count",)),
    "output_dir": ("pipeline", ("output_dir",)),
}
_SWITCHES: Mapping[str, tuple[str, tuple[str, ...]]] = {
    "hires": ("txt2img", ("enable_hr",)),
    "refiner": ("txt2img", ("use_refiner",)),
    "img2img": ("pipeline", ("img2img_enabled",)),
    "adetailer": ("pipeline", ("adetailer_enabled",)),
    "upscale": ("pipeline", ("upscale_enabled",)),
}
#: Global words: the switch and the text together say whether any are added.
_WORDS: Mapping[str, tuple[str, str]] = {
    "global_positive": ("apply_global_positive_txt2img", "global_positive_prompt"),
    "global_negative": ("apply_global_negative_txt2img", "global_negative_prompt"),
}
STAGE_FIELDS = ("img2img", "adetailer", "upscale")
WATCHED: tuple[str, ...] = (*_VALUES, *_SWITCHES, *_WORDS)


@dataclass(frozen=True, slots=True)
class Source:
    value: Any
    layer: str
    #: The value this one replaced, and its layer ("" when nothing else was stated).
    was: Any = None
    was_layer: str = ""
    #: A mark on the value, not a source: the engine or the model does not use it.
    unused: bool = False


Sources = dict[str, Source]


def _section(config: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    section = config.get(name)
    return section if isinstance(section, Mapping) else {}


def watched(config: Mapping[str, Any] | None) -> dict[str, Any]:
    """The watched settings ``config`` states; an unset one is absent."""

    config = config or {}
    found: dict[str, Any] = {}
    for name, (section, keys) in (*_VALUES.items(), *_SWITCHES.items()):
        holder = _section(config, section)
        value = next((holder[key] for key in keys if holder.get(key) not in (None, "")), None)
        if value is not None:
            found[name] = bool(value) if name in _SWITCHES else value
    pipeline = _section(config, "pipeline")
    for name, (switch, words) in _WORDS.items():
        if switch in pipeline and words in config:
            found[name] = bool(pipeline[switch]) and bool(str(config[words] or "").strip())
    return found


def same(left: Any, right: Any) -> bool:
    if left in (None, "") or right in (None, ""):
        return (left in (None, "")) and (right in (None, ""))
    if isinstance(left, bool) or isinstance(right, bool):
        return bool(left) == bool(right)
    try:
        return abs(float(left) - float(right)) < 1e-9
    except (TypeError, ValueError):
        return str(left).strip().casefold() == str(right).strip().casefold()


def note(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    stated: Mapping[str, Any],
    layer: str | Callable[[str, Any], str],
    sources: Sources,
) -> None:
    """Bring ``sources`` up to date after one merge step.

    A setting that is gone after the step loses its source. One the layer changed, or states with the value that
    resulted, now comes from this layer. Everything else keeps the source it had.
    """

    for name in {**before, **after, **sources}:
        if name not in after:
            sources.pop(name, None)
            continue
        value = after[name]
        kept = name in before and same(before[name], value)
        if kept and not (name in stated and same(stated[name], value)):
            continue
        old = sources.get(name)
        here = layer(name, value) if callable(layer) else layer
        if old is None:
            sources[name] = Source(value, here)
        elif same(old.value, value):  # the same value from a stronger layer: that layer is named
            sources[name] = replace(old, value=value, layer=here)
        else:
            sources[name] = Source(value, here, old.value, old.layer)


class SourceTrail:
    """Follows one pack's settings through its merge steps. ``sources`` is the map so far."""

    def __init__(self, values_at_choice: Mapping[str, Any] | None = None) -> None:
        """``values_at_choice``: the page's values just after its model was picked. ``None`` (unknown, as after a
        restart): the page is named, never "changed here"."""

        self.sources: Sources = {}
        self._seen: dict[str, Any] = {}
        self._at_choice = (
            None if values_at_choice is None else watched({"txt2img": values_at_choice})
        )
        self._choice_keys = frozenset(
            name
            for name, (_section_name, keys) in _VALUES.items()
            if values_at_choice is not None and any(key in values_at_choice for key in keys)
        )

    def _page_layer(self, name: str, value: Any) -> str:
        if self._at_choice is None or name not in self._choice_keys:
            return PAGE
        return PAGE if same(self._at_choice.get(name), value) else CHANGED

    def step(
        self, config: Mapping[str, Any], layer: str, stated: Mapping[str, Any] | None = None
    ) -> None:
        """``config`` is the whole merged configuration after ``layer``; ``stated`` is what the layer itself says
        (a configuration of the same shape; everything in ``config`` when left out)."""

        after = watched(config)
        note(
            self._seen,
            after,
            after if stated is None else watched(stated),
            self._page_layer if layer == PAGE else layer,
            self.sources,
        )
        self._seen = after


def _final(record: Any) -> dict[str, Any]:
    """What the compiled job holds. Its configuration is flat; its stages say what runs."""

    config = record.config if isinstance(record.config, Mapping) else {}
    found = watched({"txt2img": config})
    on = {stage.stage_type for stage in record.stages if stage.enabled}
    found.update({name: name in on for name in STAGE_FIELDS})
    return found


def finish(
    noted: Mapping[str, Source],
    *,
    requested: Mapping[str, Any],
    pack: Mapping[str, Any] | None,
    app: Mapping[str, Any],
    record: Any,
    policy: Any = None,
) -> Sources:
    """The map of one compiled job: ``noted`` (from Add to Job) completed by what the compile added and replaced.

    ``requested``: the resolved settings before the model's rules; ``pack``: the pack file's own settings, without the
    program's defaults a loaded pack is filled with; ``app``: the application-wide defaults.
    """

    before = watched(requested)
    in_pack, in_app = watched(pack), watched(app)

    def base_layer(name: str, value: Any) -> str:
        if name in _WORDS:  # the current words are laid over the draft at every compile
            return APP
        if name in in_pack and same(in_pack[name], value):
            return PACK
        return APP if name in in_app and same(in_app[name], value) else PROGRAM

    sources: Sources = {}
    for name, value in before.items():
        found = noted.get(name)
        if found is None or not same(found.value, value):
            sources[name] = Source(value, base_layer(name, value))
            continue
        if name in _WORDS and found.layer != TYPED:
            found = replace(found, layer=APP)
        elif found.layer == PACK:
            found = replace(found, layer=base_layer(name, value))
        if found.was_layer == PACK:
            found = replace(found, was_layer=base_layer(name, found.was))
        sources[name] = found

    provenance = getattr(record, "provenance", None)
    metadata = getattr(provenance, "metadata", None) or {}
    drawn = bool(getattr(provenance, "config_variant_overrides", None))
    after = _final(record)
    free_seed = same(before.get("seed", -1), -1)
    if free_seed:
        after.pop("seed", None)
    for name in after.keys() - before.keys():  # nothing stated it: the program's own value
        before[name] = after[name]
        sources[name] = Source(after[name], PROGRAM)
    note(before, {**before, **after}, {}, DRAWN if drawn else RULES, sources)
    if free_seed:
        sources["seed"] = Source(-1, DRAWN)

    if getattr(provenance, "matrix_slot_values", None) or metadata.get("matrix_expansion"):
        sources["matrix"] = Source(True, DRAWN)
    extras = metadata.get("model_recipe_extras")
    if isinstance(extras, Mapping):
        if extras.get("positive") or extras.get("negative"):
            sources["recipe_words"] = Source(True, RECIPE)
        if loras := _names(extras.get("loras")):
            sources["recipe_loras"] = Source(loras, RECIPE)
        if left := _names(extras.get("loras_left_out")):
            sources["loras_left_out"] = Source(left, LEFT_OUT)

    if policy is not None and policy.explicit_capabilities:
        if requested.get("negative_prompt") and not policy.feature("negative_prompt").supported:
            sources["negative_prompt"] = Source(True, PACK, unused=True)
        words = sources.get("global_negative")
        if words is not None and words.value and not uses_global_negative(policy):
            sources["global_negative"] = replace(words, unused=True)
    for name in unread_settings(record):
        sources[name] = Source(True, PROGRAM, unused=True)
    return sources


def _names(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, Mapping):
        return tuple(str(name) for name in raw)
    names: list[str] = []
    for item in raw or ():
        if isinstance(item, Mapping):
            item = item.get("name")
        elif isinstance(item, list | tuple):
            item = item[0] if item else ""
        if item:
            names.append(str(item))
    return tuple(names)


@dataclass
class SourceCollector:
    """Given to one compile by the Preview; afterwards ``jobs`` holds ``job_id`` -> map.

    A job whose entry has no map (made by an older path) is left out: its sources are "not recorded".
    """

    jobs: dict[str, Sources] = field(default_factory=dict)

    def add(
        self,
        noted: Mapping[str, Source] | None,
        drafts: Iterable[Any],
        records: Iterable[Any],
        pack: Mapping[str, Any] | None,
        output_dir: Any,
        policy: Any = None,
    ) -> None:
        """``pack`` is the pack file's own settings; ``output_dir`` the application-wide output folder."""

        if noted is None:
            return
        for draft, record in zip(drafts, records, strict=True):
            self.jobs[record.job_id] = finish(
                noted,
                requested=draft.requested_config or {},
                pack=pack,
                app={"pipeline": {"output_dir": output_dir}},
                record=record,
                policy=policy,
            )


__all__ = [
    "APP",
    "CHANGED",
    "DRAWN",
    "LEFT_OUT",
    "PACK",
    "PACK_MODEL",
    "PAGE",
    "PROGRAM",
    "RECIPE",
    "RULES",
    "STAGE_FIELDS",
    "TYPED",
    "WATCHED",
    "Source",
    "SourceCollector",
    "SourceTrail",
    "Sources",
    "finish",
    "note",
    "same",
    "watched",
]
