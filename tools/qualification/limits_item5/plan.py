"""The LIMITS-AUDIT item 5 plan: its digest, the arms and runs it names, and the limit records it re-baselines.

``plan.json`` is the block the owner approves. ``load_plan`` adds the *bindings* the operator supplies for this host (the
Custom-profile recipes of the four image arms and the still picture the video arms start from) and returns the expanded plan.
The digest is the canonical-JSON SHA-256 of that expanded plan, so it also covers the bindings: a batch written for one set of
recipes cannot be reported against another. Nothing here touches a GPU, a runtime or the network.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.qualification.char_lib_cls1 import plan as cls1_plan

PLAN_FILE = Path(__file__).with_name("plan.json")
PLAN_SCHEMA = "stablenew.limits-item5-plan.v1"
ROUTE_INBOX = "inbox"
ROUTE_DIRECT = "direct"
LIMIT_KINDS = ("floors", "setting")
INTENT_KINDS = ("video_workflow", "image_recipe")
#: The ``bindings`` keys the image arms name (``recipes``) and the video arms name (``sources``).
RECIPE_KEYS = ("ideogram4", "qwen20", "qwen21", "qwen21_turbo")
SOURCE_KEYS = ("still",)

plan_digest = cls1_plan.plan_digest
canonical_json = cls1_plan.canonical_json


def normalise_bindings(bindings: Mapping[str, Any] | None) -> dict[str, Any]:
    """``{"recipes": {key: {"recipe": name, "revision": n}}, "sources": {key: absolute path}}``; unknown keys are refused."""

    raw = dict(bindings or {})
    unknown = sorted(set(raw) - {"recipes", "sources"})
    if unknown:
        raise ValueError(f"bindings: unknown keys {unknown}")
    recipes: dict[str, dict[str, Any]] = {}
    for key, value in dict(raw.get("recipes") or {}).items():
        if key not in RECIPE_KEYS:
            raise ValueError(f"bindings.recipes: unknown recipe key {key!r}")
        name, revision = str(value.get("recipe", "")).strip(), value.get("revision")
        if not name or isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise ValueError(
                f"bindings.recipes.{key} needs a recipe name and a whole revision of 1 or more"
            )
        recipes[key] = {"recipe": name, "revision": revision}
    sources: dict[str, str] = {}
    for key, value in dict(raw.get("sources") or {}).items():
        if key not in SOURCE_KEYS:
            raise ValueError(f"bindings.sources: unknown source key {key!r}")
        sources[key] = str(value)
    return {"recipes": recipes, "sources": sources}


def load_plan(path: Path = PLAN_FILE, bindings: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The plan with the operator's bindings added, checked for shape. Raises ``ValueError`` on a malformed plan."""

    block = json.loads(Path(path).read_text(encoding="utf-8"))
    if block.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"{path} is not a {PLAN_SCHEMA}")
    plan = copy.deepcopy(block)
    plan["bindings"] = normalise_bindings(bindings)
    _check_shape(plan)
    return plan


def _check_shape(plan: Mapping[str, Any]) -> None:
    arms = plan["arms"]
    order = plan["arm_order"]
    if sorted(order) != sorted(arms):
        raise ValueError("arm_order and arms name different arms")
    for name, arm in arms.items():
        if arm["route"] not in (ROUTE_INBOX, ROUTE_DIRECT):
            raise ValueError(f"arm {name}: route must be inbox or direct")
        if not arm.get("runs"):
            raise ValueError(f"arm {name}: no runs")
        if arm["route"] == ROUTE_INBOX and arm.get("intent") not in INTENT_KINDS:
            raise ValueError(f"arm {name}: an inbox arm names video_workflow or image_recipe")
        if arm["route"] == ROUTE_DIRECT and not arm.get("why_direct"):
            raise ValueError(f"arm {name}: a direct arm must say why the inbox cannot carry it")
    seen: set[str] = set()
    for limit in plan["limits"]:
        if limit["id"] in seen:
            raise ValueError(f"limit {limit['id']} appears twice")
        seen.add(limit["id"])
        if limit["kind"] not in LIMIT_KINDS:
            raise ValueError(f"limit {limit['id']}: kind must be one of {LIMIT_KINDS}")
        named = list(limit.get("arms", [])) + [
            limit[key] for key in ("baseline_arm", "trial_arm") if key in limit
        ]
        unknown = [arm for arm in named if arm not in arms]
        if unknown:
            raise ValueError(f"limit {limit['id']} names unknown arms {unknown}")


def arms_of(plan: Mapping[str, Any], route: str | None = None) -> tuple[str, ...]:
    return tuple(a for a in plan["arm_order"] if route is None or plan["arms"][a]["route"] == route)


@dataclass(frozen=True)
class Run:
    """One job: an arm's ``index``-th run. ``role`` is cold, warm or cold_again; the seed is the plan's."""

    arm: str
    index: int
    role: str
    seed: int

    @property
    def label(self) -> str:
        return f"{self.arm}/{self.role}"


def runs_of(plan: Mapping[str, Any], arm: str) -> list[Run]:
    return [
        Run(arm, i, str(run["role"]), int(run["seed"]))
        for i, run in enumerate(plan["arms"][arm]["runs"])
    ]


def unbound_reason(plan: Mapping[str, Any], arm: str) -> str | None:
    """Why the arm cannot be written yet (a recipe or a still picture that the bindings do not name), or ``None``."""

    spec = plan["arms"][arm]
    bindings = plan["bindings"]
    if spec.get("intent") == "image_recipe" and spec["binding"] not in bindings["recipes"]:
        return f"no recipe is bound for {spec['binding']}"
    if spec.get("source") and spec["source"] not in bindings["sources"]:
        return f"no source picture is bound for {spec['source']}"
    return None


def check_register(plan: Mapping[str, Any], records: Iterable[Any]) -> list[str]:
    """Problems between the plan and the limit register: a record the plan names that is gone, or whose text no longer shows
    the figure the plan recorded it with. The register is read, never written; no limit value changes here."""

    by_label = {record.label: record for record in records}
    problems: list[str] = []
    for limit in plan["limits"]:
        record = by_label.get(limit["record"])
        if record is None:
            problems.append(f"{limit['id']}: no limit record {limit['record']}")
            continue
        for text in limit.get("register_text", []):
            if text not in record.limit:
                problems.append(f"{limit['id']}: {limit['record']} no longer says {text!r}")
    return problems


def describe(plan: Mapping[str, Any], arms: Sequence[str] | None = None) -> list[str]:
    """One line per arm for the dry run."""

    lines = []
    for arm in arms or plan["arm_order"]:
        spec = plan["arms"][arm]
        what = spec.get("workflow") or spec.get("binding")
        flag = unbound_reason(plan, arm)
        lines.append(
            f"{arm:<14} {spec['route']:<6} {what} x{len(spec['runs'])}"
            + (f"  [unbound: {flag}]" if flag else "")
        )
    return lines
