"""ASKED-EQUALS-SENT: change one setting of a job, and see what became of it in the engine's request.

The settings come from the code that defines them (``settings``), a job goes through the real pack planner and
``compile_njr``, and its stages run through the real handler and backend; only the engine itself is a stand-in. A leg is
one model family on one engine. A later slice adds a ``Leg`` and its tables, not machinery.
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import inspect
import json
import textwrap
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

import pytest

from src.gui.app_state_v2 import PackJobEntry
from src.gui_v2.adaptation_notice import (
    compact_adaptation_notice,
    job_notice,
    manifest_from_effective_configuration,
)
from src.pipeline import prompt_pack_job_builder, prompt_pack_record_payload
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.prompt_pack_parser import PackRow
from src.pipeline.unread_settings import LABELS, unread_settings
from src.utils.config import ConfigManager

#: The local names the two planner modules give the sections of the merged configuration.
_SECTION_OF_NAME = {
    "txt2img": "txt2img",
    "pipeline_section": "pipeline",
    "pipeline": "pipeline",
    "merged_config": "",
    "source_config": "",
}


class Outcome(Enum):
    SENT = "sent"  # the request changes
    REFUSED = "refused"  # the app says why
    NOT_USED = "not used"  # the app names it to the user
    DROPPED = "dropped"  # none of the three: a fault


@dataclass(frozen=True)
class Leg:
    """One model family on one engine. ``send`` returns the engine's requests, or raises the app's refusal."""

    name: str
    model: str
    backend_id: str
    send: Callable[[Any, Path, pytest.MonkeyPatch], list[Any]]
    builder_options: Mapping[str, Any] = field(default_factory=dict)
    #: What this leg's job needs beside the common one (a fixed recipe, for instance).
    base: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Seen:
    requests: list[Any]
    notices: str
    refusal: str = ""


def _reads(module: Any) -> set[str]:
    """Every setting the planner module reads from the merged configuration by a literal name."""

    found = set()
    for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(module)))):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in _SECTION_OF_NAME
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            section = _SECTION_OF_NAME[node.func.value.id]
            found.add(f"{section}.{node.args[0].value}" if section else str(node.args[0].value))
    return found


def _leaves(value: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, item in value.items():
        path = f"{prefix}{key}"
        out.update(
            _leaves(item, f"{path}.") if isinstance(item, Mapping) and item else {path: item}
        )
    return out


def settings(tmp_path: Path) -> dict[str, Any]:
    """Path -> default of every setting: the default configuration, the planner's own reads, and a pack row's fields."""

    found = _leaves(ConfigManager(presets_dir=tmp_path / "presets").get_default_config())
    sections = {path.split(".")[0] for path in found if "." in path}
    for module in (prompt_pack_record_payload, prompt_pack_job_builder):
        for path in _reads(module) - sections:
            found.setdefault(path, None)
    found.update({f"row.{item.name}": None for item in dataclasses.fields(PackRow)})
    return found


def card_controls(write: Callable[..., Any]) -> list[tuple[str, ...]]:
    """The keys each control of a stage card saves, read from the card's own code: one entry per control.

    A control saved under two names (``mask_blur`` and ``ad_mask_blur``) is one entry: both change together.
    """

    found: dict[str, list[str]] = {}
    for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(write)))):
        pairs: list[tuple[Any, ast.expr]] = []
        if isinstance(node, ast.Dict):
            pairs = list(zip(node.keys, node.values, strict=True))
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript):
            pairs = [(node.targets[0].slice, node.value)]
        for key, value in pairs:
            # A value that is a name of the whole section ({"img2img": payload}) is not a control.
            if isinstance(key, ast.Constant) and not isinstance(value, ast.Dict):
                if not (isinstance(value, ast.Name) and value.id == "payload"):
                    found.setdefault(ast.unparse(value), []).append(key.value)
    return [tuple(keys) for keys in found.values()]


def changed_value(default: Any) -> Any:
    """Another value of a switch or a number; ``None`` when only a table can say what another value is."""

    if isinstance(default, bool):
        return not default
    if isinstance(default, int):
        return default + 8 if default >= 0 else 8
    return round(default * 0.5 + 0.1, 4) if isinstance(default, float) else None


def _put(config: dict[str, Any], path: str, value: Any) -> None:
    *sections, name = path.split(".")
    for section in sections:
        if not isinstance(config.get(section), dict):
            config[section] = {}
        config = config[section]
    config[name] = value


class _Settings(ConfigManager):
    """The default configuration with a test's changes, and none of this PC's saved settings."""

    def __init__(self, tmp_path: Path, config: dict[str, Any]) -> None:
        super().__init__(presets_dir=tmp_path / "presets")
        self.packs_dir = tmp_path / "packs"
        self._config = config

    def load_pack_config(self, pack_id: str) -> dict[str, Any] | None:
        return copy.deepcopy(self._config)

    def resolve_config(self, **_layers: Any) -> dict[str, Any]:
        return copy.deepcopy(self._config)

    def get_global_positive_prompt(self) -> str:
        return str(self._config.get("global_positive_prompt") or "")

    def get_global_negative_prompt(self) -> str:
        return str(self._config.get("global_negative_prompt") or "")


def _notices(record: Any) -> str:
    """Everything the Preview tells the user about settings of this job that are changed or left out."""

    metadata = record.extra_metadata or {}
    manifest = metadata.get("prompt_adaptation") or manifest_from_effective_configuration(
        metadata.get("effective_configuration")
    )
    unread = [LABELS[name] for name in unread_settings(record)]
    return "\n".join([compact_adaptation_notice(manifest), job_notice(record), *unread])


def compile_jobs(
    leg: Leg, changes: Mapping[str, Any], base: Mapping[str, Any], tmp_path: Path
) -> list[Any]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    manager = ConfigManager(presets_dir=tmp_path / "presets")
    config = manager.get_default_config()
    row = {"embeddings": (), "quality_line": "", "subject_template": "a paper lantern on a lake",
           "lora_tags": (), "negative_embeddings": (), "negative_phrases": ()}  # fmt: skip
    engine = {"backend_options": {"image": {"backend_id": leg.backend_id}}}
    for path, value in {**engine, "txt2img.model": leg.model, **base, **changes}.items():
        if path.startswith("row."):
            row[path.removeprefix("row.")] = value
        else:
            _put(config, path, copy.deepcopy(value))
    ids = iter(range(10_000))
    settings_of_job = _Settings(tmp_path, config)
    builder = prompt_pack_job_builder.PromptPackNormalizedJobBuilder(
        config_manager=settings_of_job,
        job_builder=JobBuilderV2(time_fn=lambda: 1.0, id_fn=lambda: f"job-{next(ids)}"),
        packs_dir=settings_of_job.packs_dir,
        **leg.builder_options,
    )
    rows = [
        PackRow(**row)
    ]  # as saved in the pack: a run-only row would skip its per-model sections
    if row.get("model_sections"):  # a pack file says so before a row's sections count
        settings_of_job.packs_dir.mkdir()
        slots = {"pack_data": {"slots": [{"model_sections": row["model_sections"]}]}}
        (settings_of_job.packs_dir / "asked.json").write_text(json.dumps(slots), encoding="utf-8")
    builder._load_pack_rows = lambda _pack_id: rows  # type: ignore[method-assign]
    entry = PackJobEntry(
        pack_id="asked",
        pack_name="Asked",
        config_snapshot={
            key: config[key] for key in ("adaptive_refinement", "backend_options") if key in config
        },
        stage_flags={"txt2img": True},
        randomizer_metadata={"enabled": False},
        pack_row_index=0,
    )
    return builder.build_jobs([entry])


def look(
    leg: Leg,
    changes: Mapping[str, Any],
    base: Mapping[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Seen:
    """What the engine would get for the job with ``changes``, and what the app says about it."""

    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: leg.backend_id
    )
    try:
        records = compile_jobs(leg, changes, base, tmp_path)
        requests = []
        for number, record in enumerate(records):
            folder = tmp_path / f"record-{number}"
            folder.mkdir()
            requests += leg.send(record, folder, monkeypatch)
    except Exception as refusal:  # noqa: BLE001 - judged by its words, see ``outcome``
        return Seen([], "", f"{type(refusal).__name__}: {refusal}")
    return Seen(requests, "\n".join(_notices(record) for record in records))


def outcome(path: str, base: Seen, changed: Seen, words: str = "", arrives: str = "") -> Outcome:
    """Which group the setting ``path`` is in. A refusal or a notice counts only when it names the setting.

    ``words`` are what the app calls the setting, when not its own name ("a|b": either).
    ``arrives`` is the text the engine must find in the request, for a setting that can change it without taking effect.
    ``base`` may be refused too: the setting belongs to a feature this leg refuses, and both jobs ask for the feature.
    """

    names = (words or path.rsplit(".", 1)[-1]).lower().split("|")
    named = {*names, *(name.replace("_", " ") for name in names)}

    def says(text: str) -> bool:
        return any(word in text.lower() for word in named)

    refusal = changed.refusal or base.refusal
    if refusal:
        return Outcome.REFUSED if says(refusal) else Outcome.DROPPED
    if changed.requests != base.requests and arrives in json.dumps(changed.requests, default=str):
        return Outcome.SENT
    return Outcome.NOT_USED if says(f"{base.notices}\n{changed.notices}") else Outcome.DROPPED
