"""FLUX.2 Klein 4B LoRA compatibility interpretation and v2 admission (PR-IMG-117).

``AssetRegistry`` stays the only local asset identity authority: it hashes the bytes (SHA-256), reads the
safetensors header and the CivitAI-style sidecar, and keeps that evidence per location. Its generic
``src.assets.compatibility`` profile deliberately knows only coarse families and (by design) does not
recognize ``flux2_klein_4b``. This module is the one narrow *consumer* that answers the Klein-specific
question for profile v2: "does the metadata the registry already preserved explicitly establish
FLUX.2 Klein 4B?". It never hashes, scans, rewrites or caches anything, and it never infers compatibility
from a filename, from Forge listing the adapter, from generic FLUX evidence, or from the operator's choice.

Evidence rules (whole-value matches in one spelling, no substring matching):

* a Klein-4B value in a supported embedded/sidecar base-model field -> compatible;
* an explicit other FLUX variant (a different FLUX.1/FLUX.2 form) -> incompatible;
* a resolved SD1/SD2/SDXL/SD3 family -> incompatible;
* Klein-4B evidence alongside any contradicting evidence -> conflicting;
* a label that says FLUX.2 or Klein but no size -> the file's own layer width decides, where it can be read;
* generic FLUX, unknown, or no evidence -> unverified (not runnable for Klein v2).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, cast

from src.assets.compatibility import (
    EMBEDDED_BASE_MODEL_KEYS,
    SIDECAR_BASE_MODEL_KEYS,
    CompatibilityStatus,
    ModelFamily,
)
from src.assets.presence import prefer_present
from src.prompting.lora_syntax import LORA_OR_LYCO, compile_tag

#: ``_squash``ed values (spaces, dots and dashes do not count) that identify FLUX.2 Klein 4B. The distilled model
#: and the base model share the 4B architecture; adapters are trained on the base and run on the distilled
#: model (Black Forest Labs' documented workflow). Only forms observed in real adapter metadata or published
#: model identifiers belong here; extend it with a proven form, never with a pattern.
KLEIN_4B_BASE_MODEL_VALUES = frozenset(
    {
        "flux2klein4b",
        "flux2kleinbase4b",
        "blackforestlabs/flux2klein4b",
        "blackforestlabs/flux2kleinbase4b",
    }
)

#: ``_squash``ed values that fit Klein 4B but do not settle it: they neither establish the model nor name another one.
_KLEIN_UNDECIDED_VALUES = frozenset(
    {"klein", "flux2", "flux2klein", "blackforestlabs/flux2klein", "flux2klein4bbase"}
)

#: A FLUX.1 / FLUX.2 identifier, tested on ``_squash``ed values and anchored at the start: never a substring test.
_FLUX_VALUE = re.compile(r"^(?:[a-z0-9]+/)?flux[12]")

_LORA_TAG = compile_tag(LORA_OR_LYCO, body="capture_any", capture_kind=True)

#: Weight bounds for the bounded v2 slice. Zero is a no-op adapter and is refused; the upper bound is the
#: conservative limit of this slice (the qualified adapter's published range is 0.5-1.0), not a model claim.
LORA_WEIGHT_MIN_EXCLUSIVE = 0.0
LORA_WEIGHT_MAX = 2.0


class KleinLoraStatus(str, Enum):
    COMPATIBLE = "compatible"
    UNVERIFIED = "unverified"
    INCOMPATIBLE = "incompatible"
    CONFLICTING = "conflicting"


@dataclass(frozen=True, slots=True)
class KleinLoraDecision:
    """The compatibility decision for one named LoRA; free of machine-local paths."""

    name: str
    status: KleinLoraStatus
    reason: str
    #: ``embedded_metadata:<field>`` or ``sidecar_metadata:<field>`` of the admitting evidence ("" otherwise).
    evidence_source: str = ""
    evidence_raw_value: str = ""
    sha256: str = ""

    @property
    def runnable(self) -> bool:
        return self.status is KleinLoraStatus.COMPATIBLE

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status.value,
            "reason": self.reason,
            "evidence_source": self.evidence_source,
            "evidence_raw_value": self.evidence_raw_value,
            "sha256": self.sha256,
        }


LoraResolver = Callable[[str], KleinLoraDecision]


def normalize_evidence_value(raw: Any) -> str:
    return str(raw or "").strip().lower().replace("\\", "/")


def is_klein_4b_value(raw: Any) -> bool:
    return _squash(raw) in KLEIN_4B_BASE_MODEL_VALUES


def is_undecided_klein_value(raw: Any) -> bool:
    """A label such as ``flux2`` or ``FLUX.2 Klein`` that does not say which size is meant."""

    return _squash(raw) in _KLEIN_UNDECIDED_VALUES


def is_other_flux_value(raw: Any) -> bool:
    """An explicit FLUX identifier that is not Klein 4B (never true for the Klein 4B values or an undecided one)."""

    return (
        _FLUX_VALUE.match(_squash(raw)) is not None
        and not is_klein_4b_value(raw)
        and not is_undecided_klein_value(raw)
    )


def _evidence_items(record: Any) -> list[tuple[str, str]]:
    """Every supported base-model field the registry preserved: ``(source, raw value)``, embedded first."""

    items: list[tuple[str, str]] = []
    embedded = getattr(record, "embedded_metadata", None)
    if isinstance(embedded, Mapping):
        for key in EMBEDDED_BASE_MODEL_KEYS:
            value = embedded.get(key)
            if value is not None and str(value).strip():
                items.append((f"embedded_metadata:{key}", str(value).strip()))
    for location in getattr(record, "locations", ()) or ():
        sidecar = getattr(location, "sidecar_metadata", None)
        if isinstance(sidecar, Mapping):
            for key in SIDECAR_BASE_MODEL_KEYS:
                value = sidecar.get(key)
                if value is not None and str(value).strip():
                    items.append((f"sidecar_metadata:{key}", str(value).strip()))
    return items


@dataclass(frozen=True, slots=True)
class LoraFitRule:
    """What a LoRA's own metadata must say to fit one model (IMG-LORA-FAMILIES)."""

    #: The model as a refusal names it.
    label: str
    #: Exact evidence values that establish the model, after ``normalize``.
    values: frozenset[str]
    normalize: Callable[[Any], str]
    #: True for a value that names a different model.
    names_other: Callable[[Any], bool]
    #: What ``names_other`` found, as the refusal words it.
    other_noun: str = "different model"
    #: The registry's own family for this model; another resolved family is a definitive "no".
    registry_family: ModelFamily | None = None
    #: Klein v2 was published with a file-name hint of another family counting against a LoRA; newer rules need metadata.
    filename_hints_refuse: bool = False
    #: How the operator can settle a file that says nothing (empty: the published Klein wording).
    remedy: str = ""
    #: For a file whose metadata does not decide: the source and value in the file itself that prove the model, or None.
    file_proof: Callable[[Any], tuple[str, str] | None] | None = None

    def establishes(self, raw: Any) -> bool:
        return self.normalize(raw) in self.values


#: Anchored identifiers per image/video family, tested on ``_squash``ed values. They only ever refuse a LoRA.
_NAMED_FAMILIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("FLUX.2", re.compile(r"^(?:[a-z0-9]+/)?flux2.*$")),
    ("FLUX.1", re.compile(r"^(?:[a-z0-9]+/)?flux1.*$")),
    ("Z-Image", re.compile(r"^(?:[a-z0-9]+/)?zimage.*$")),
    ("Qwen-Image", re.compile(r"^(?:[a-z0-9]+/)?qwenimage.*$")),
    ("Ideogram", re.compile(r"^(?:[a-z0-9]+/)?ideogram.*$")),
    ("Wan", re.compile(r"^(?:[a-z0-9]+/)?wan(?:video|ai)?[0-9].*$")),
)


def _squash(raw: Any) -> str:
    """One spelling for ``Flux.1 D``, ``flux1_d`` and ``flux-1-d``; a trailing ModelSpec ``/lora`` is dropped."""

    return re.sub(r"[\s._:-]+", "", normalize_evidence_value(raw)).removesuffix("/lora")


def _names_family_other_than(family: str) -> Callable[[Any], bool]:
    def names_other(raw: Any) -> bool:
        value = _squash(raw)
        return any(name != family and pattern.match(value) for name, pattern in _NAMED_FAMILIES)

    return names_other


def _remedy(example: str) -> str:
    return (
        "if you know it was made for this model, put a small text file next to it with the same name ending in "
        f'.civitai.info instead of .safetensors that says {{"baseModel": "{example}"}}, then refresh the LoRA list'
    )


def _proves_klein_4b(record: Any) -> tuple[str, str] | None:
    from src.image_backends.comfy_klein_lora import klein_4b_width_proof  # it imports this module

    return klein_4b_width_proof(record)


KLEIN_4B_RULE = LoraFitRule(
    label="FLUX.2 Klein 4B",
    values=KLEIN_4B_BASE_MODEL_VALUES,
    normalize=_squash,
    names_other=is_other_flux_value,
    other_noun="different FLUX variant",
    registry_family=ModelFamily.FLUX,
    filename_hints_refuse=True,
    remedy=_remedy("FLUX.2 Klein 4B"),
    file_proof=_proves_klein_4b,
)
#: dev and schnell are the same transformer layout (19 double and 38 single blocks), so one adapter format fits both.
#: Kontext, Fill and Krea name the family but not these two models: unverified, never refused as another family.
FLUX1_RULE = LoraFitRule(
    label="FLUX.1",
    values=frozenset(
        {
            "flux1",
            "flux1d",
            "flux1dev",
            "flux1s",
            "flux1schnell",
            "blackforestlabs/flux1dev",
            "blackforestlabs/flux1schnell",
        }
    ),
    normalize=_squash,
    names_other=_names_family_other_than("FLUX.1"),
    registry_family=ModelFamily.FLUX,
    remedy=_remedy("Flux.1 D"),
)
#: A bare ``zimage`` does not say whether the base model or Turbo is meant, so it establishes neither.
ZIMAGE_TURBO_RULE = LoraFitRule(
    label="Z-Image-Turbo",
    values=frozenset({"zimageturbo", "tongyimai/zimageturbo"}),
    normalize=_squash,
    names_other=_names_family_other_than("Z-Image"),
    registry_family=ModelFamily.Z_IMAGE,
    remedy=_remedy("Z-Image-Turbo"),
)


def classify_lora_fit(rule: LoraFitRule, name: str, record: Any) -> KleinLoraDecision:
    """Does this ``AssetRecord`` belong to the rule's model? (SHA-256 and metadata are already preserved there.)"""

    sha256 = str(getattr(record, "sha256", "") or "")
    items = _evidence_items(record)
    own = [(src, raw) for src, raw in items if rule.establishes(raw)]
    other = [(src, raw) for src, raw in items if rule.names_other(raw)]
    profile = getattr(record, "compatibility", None)
    status = getattr(profile, "status", None)
    family = getattr(profile, "family", None)
    usable = rule.filename_hints_refuse or bool(items)
    resolved_other = (
        usable
        and status is CompatibilityStatus.RESOLVED
        and family is not None
        and family is not rule.registry_family
    )
    registry_conflict = usable and status is CompatibilityStatus.CONFLICTING

    def decision(
        kind: KleinLoraStatus, reason: str, source: str = "", raw: str = ""
    ) -> KleinLoraDecision:
        return KleinLoraDecision(name, kind, reason, source, raw, sha256)

    if own and (other or resolved_other or registry_conflict):
        contradicting = (
            other[0][1]
            if other
            else (
                getattr(family, "value", "") if resolved_other else "conflicting registry evidence"
            )
        )
        return decision(
            KleinLoraStatus.CONFLICTING,
            f"its metadata names {rule.label} ('{own[0][1]}') but other evidence contradicts it "
            f"('{contradicting}')",
            *own[0],
        )
    if registry_conflict:
        return decision(
            KleinLoraStatus.CONFLICTING, "its metadata names more than one model family"
        )
    if resolved_other:
        return decision(
            KleinLoraStatus.INCOMPATIBLE,
            f"its metadata resolves to the {getattr(family, 'value', '')} family, not {rule.label}",
        )
    if other:
        return decision(
            KleinLoraStatus.INCOMPATIBLE,
            f"its metadata names a {rule.other_noun} ('{other[0][1]}'), not {rule.label}",
            *other[0],
        )
    if own:
        return decision(KleinLoraStatus.COMPATIBLE, f"explicit {rule.label} metadata", *own[0])
    proof = rule.file_proof(record) if rule.file_proof is not None else None
    if proof is not None:
        return decision(
            KleinLoraStatus.COMPATIBLE, f"its layers have the shape only {rule.label} has", *proof
        )
    if rule.remedy:
        return decision(
            KleinLoraStatus.UNVERIFIED,
            f"its file does not say it was made for {rule.label}; {rule.remedy}",
        )
    return decision(
        KleinLoraStatus.UNVERIFIED,
        "its local metadata does not establish FLUX.2 Klein 4B (generic FLUX, unknown or absent evidence); "
        "the adapter may still be valid, but StableNew cannot verify it for this model",
    )


def classify_klein_lora(name: str, record: Any) -> KleinLoraDecision:
    """Decide Klein-4B compatibility from an ``AssetRecord``."""

    return classify_lora_fit(KLEIN_4B_RULE, name, record)


def resolver_for_rule(resolver: LoraResolver | None, rule: LoraFitRule) -> LoraResolver | None:
    """``resolver`` asking ``rule``'s question. One that only knows Klein answers "unverified" for another model."""

    if resolver is None or rule is KLEIN_4B_RULE:
        return resolver
    bind = getattr(resolver, "for_rule", None)
    if callable(bind):
        return cast("LoraResolver", bind(rule))
    return lambda name: unavailable_decision(
        name, f"no LoRA evidence for {rule.label} is available"
    )


def unavailable_decision(name: str, reason: str) -> KleinLoraDecision:
    return KleinLoraDecision(name, KleinLoraStatus.UNVERIFIED, reason)


def _name_keys(location: Any) -> set[str]:
    keys = {str(getattr(location, "display_name", "") or "").strip().lower()}
    try:
        relative = location.path.relative_to(location.root).with_suffix("")
        keys.add(relative.as_posix().lower())
    except (AttributeError, ValueError):
        pass
    keys.discard("")
    return keys


#: Tag name -> each LoRA record of that name with the files that bear it.
_LoraNames = dict[str, list[tuple[Any, list[Any]]]]
#: The names of the registry snapshot last asked about. A snapshot never changes; a changed registry gives another one.
_NAMES: tuple[Any, _LoraNames] = (None, {})


def _lora_names(snapshot: Any) -> _LoraNames:
    """Made once for each snapshot: a pack list asks thousands of names of hundreds of LoRAs."""

    global _NAMES
    from src.assets import AssetKind

    made_from, names = _NAMES
    if made_from is snapshot:
        return names
    names = {}
    for record in snapshot.records_for(AssetKind.LORA):
        own: dict[str, list[Any]] = {}
        for location in record.locations:
            if location.kind is AssetKind.LORA:
                for key in _name_keys(location):
                    own.setdefault(key, []).append(location.path)
        for key, paths in own.items():
            names.setdefault(key, []).append((record, paths))
    _NAMES = (snapshot, names)
    return names


def find_lora_record(snapshot: Any, name: str) -> tuple[Any | None, str]:
    """The one LoRA ``AssetRecord`` a prompt tag names, or ``(None, reason)`` (missing or ambiguous)."""

    wanted = str(name or "").strip().lower().replace("\\", "/")
    named = _lora_names(snapshot).get(wanted, [])
    matches = [record for record, _paths in prefer_present(named, lambda item: item[1])]
    if not matches:
        return None, f"LoRA '{name}' was not found in StableNew's local asset registry"
    if len(matches) > 1:
        return (
            None,
            f"LoRA name '{name}' matches more than one distinct file in the local asset registry",
        )
    return matches[0], ""


def _file_stems(records: Sequence[Any]) -> set[str]:
    return {
        location.path.stem
        for record in records
        for location in getattr(record, "locations", ()) or ()
    }


def _stems_like(stems: set[str], name: str) -> list[str]:
    """The ``stems`` that ``name`` matches when capitals, outer spaces and a folder do not count."""

    wanted = str(name).replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
    return sorted(stem for stem in stems if stem.strip().lower() == wanted)


def forge_spelling(record: Any, name: str) -> str | None:
    """The file name Forge needs for ``name`` when only capitals, spaces or a folder differ.

    ``None`` when it is right, and when two file names would fit: that is never guessed.
    """

    stems = _file_stems((record,))
    if name in stems:
        return None
    like = _stems_like(stems, name)
    return like[0] if len(like) == 1 else None


class RegistryLoraResolver:
    """Resolve a prompt LoRA name through ``AssetRegistry`` (the single local identity authority)."""

    def __init__(
        self,
        registry: Any | None = None,
        *,
        cache_only: bool = False,
        rule: LoraFitRule = KLEIN_4B_RULE,
    ) -> None:
        self._registry = registry
        self._rule = rule
        #: UI projection mode: read the persisted registry snapshot only (no scan, no hashing). Admission
        #: (the backend) always refreshes, so a stale cache can only make the UI more cautious, never admit.
        self._cache_only = cache_only

    def for_rule(self, rule: LoraFitRule) -> RegistryLoraResolver:
        """The same registry, answering for another model."""

        return RegistryLoraResolver(self._get_registry(), cache_only=self._cache_only, rule=rule)

    def _get_registry(self) -> Any:
        if self._registry is None:
            from src.assets import AssetRegistry

            self._registry = AssetRegistry()
        return self._registry

    def evidence(self) -> Any:
        """What the answers are read from without a scan: another object once the registry has changed."""

        registry = self._get_registry()
        return None if registry.webui_root is None else registry.cached_snapshot()

    def record_for(self, name: str) -> tuple[Any | None, str]:
        from src.assets import AssetKind

        registry = self._get_registry()
        if registry.webui_root is None:
            return None, "no local WebUI root is configured, so LoRA assets cannot be identified"
        if self._cache_only:
            return find_lora_record(registry.cached_snapshot(), name)
        result = registry.refresh(kinds={AssetKind.LORA})
        return find_lora_record(result.snapshot, name)

    def _unclear_capitals(self, name: str) -> str:
        """Why ``name`` cannot choose between installed file names that differ only in capitals ("" when it can)."""

        registry = self._get_registry()
        if registry.webui_root is None:
            return ""
        wanted = str(name).strip().lower().replace("\\", "/")
        named = _lora_names(registry.cached_snapshot()).get(wanted, [])
        stems = _file_stems([record for record, _ in prefer_present(named, lambda item: item[1])])
        like = _stems_like(stems, name)
        if len(like) < 2 or str(name).strip() in like:
            return ""
        listed = " and ".join(f"'{stem}'" for stem in like)
        return (
            f"'{str(name).strip()}' is unclear: the installed names {listed} differ only in capitals, "
            "so rename one of the files"
        )

    def decide(self, name: str) -> tuple[KleinLoraDecision, Any | None]:
        """The fit decision for ``name`` and the ``AssetRecord`` it was read from (None when unverified)."""

        record, reason = self.record_for(name)
        if self._rule == ZIMAGE_TURBO_RULE and (unclear := self._unclear_capitals(name)):
            return unavailable_decision(name, unclear), None
        if record is None:
            return unavailable_decision(name, reason), None
        if self._rule == ZIMAGE_TURBO_RULE and (spelled := forge_spelling(record, name)):
            reason = f"Forge finds a LoRA only by its exact file name, so it must be written exactly as '{spelled}'"
            return unavailable_decision(name, reason), None
        return classify_lora_fit(self._rule, name, record), record

    def __call__(self, name: str) -> KleinLoraDecision:
        return self.decide(name)[0]

    def locations_for(self, name: str) -> tuple[str, ...]:
        """Local file paths of the named LoRA (used only to bind Forge's served file; never persisted)."""

        record, _ = self.record_for(name)
        return tuple(str(location.path) for location in getattr(record, "locations", ()) or ())


@dataclass(frozen=True, slots=True)
class LoraTag:
    name: str
    weight: float


def extract_lora_tags(prompt: str) -> tuple[tuple[LoraTag, ...], tuple[str, ...]]:
    """``<lora:name:weight>`` / ``<lyco:...>`` tags in a prompt, and the malformed ones (never dropped)."""

    tags: list[LoraTag] = []
    malformed: list[str] = []
    for match in _LORA_TAG.finditer(str(prompt or "")):
        body = match.group(2).strip()
        name, sep, weight_text = body.rpartition(":")
        name = name.strip()
        try:
            weight = float(weight_text)
        except ValueError:
            weight = math.nan
        if not sep or not name or not math.isfinite(weight):
            malformed.append(match.group(0))
            continue
        tags.append(LoraTag(name, weight))
    return tuple(tags), tuple(malformed)


def evaluate_klein_loras(
    *,
    max_loras: int,
    prompt: str,
    declared: Sequence[tuple[str, float]] = (),
    lora_strength_overrides: bool = False,
    resolver: LoraResolver | None,
    rule: LoraFitRule = KLEIN_4B_RULE,
) -> tuple[list[str], tuple[KleinLoraDecision, ...], tuple[LoraTag, ...]]:
    """Problems, per-LoRA decisions and the effective tags for a Klein profile that allows LoRA.

    ``declared`` are the NJR's ``LoRATag`` intents: each must appear in the rendered prompt (a declared LoRA
    that Forge would never receive is rejected, never silently dropped). Nothing here rewrites the prompt.
    """

    problems: list[str] = []
    resolver = resolver_for_rule(resolver, rule)
    tags, malformed = extract_lora_tags(prompt)
    problems.extend(f"malformed LoRA tag {tag!r}" for tag in malformed)
    if lora_strength_overrides:
        problems.append(
            "per-LoRA strength overrides (lora_strengths) are not applied by this profile"
        )
    if len(tags) > max_loras:
        listed = ", ".join(f"{tag.name}:{tag.weight:g}" for tag in tags)
        problems.append(
            f"{len(tags)} LoRAs are requested ({listed}) but this profile admits at most {max_loras}"
        )
    rendered = {(tag.name.lower(), round(tag.weight, 9)) for tag in tags}
    for declared_name, declared_weight in declared:
        if (str(declared_name).lower(), round(float(declared_weight), 9)) not in rendered:
            problems.append(
                f"LoRA '{declared_name}' ({declared_weight:g}) is declared by the job but is not in the prompt Forge will receive"
            )
    decisions: list[KleinLoraDecision] = []
    for tag in tags:
        if not (LORA_WEIGHT_MIN_EXCLUSIVE < tag.weight <= LORA_WEIGHT_MAX):
            problems.append(
                f"LoRA '{tag.name}' weight {tag.weight:g} is outside the supported range "
                f"(>{LORA_WEIGHT_MIN_EXCLUSIVE:g} to {LORA_WEIGHT_MAX:g})"
            )
        decision = (
            resolver(tag.name)
            if resolver is not None
            else unavailable_decision(tag.name, "no LoRA compatibility resolver is available")
        )
        decisions.append(decision)
    problems.extend(lora_fit_problems(decisions, rule))
    return problems, tuple(decisions), tags


def lora_fit_problems(decisions: Sequence[KleinLoraDecision], rule: LoraFitRule) -> list[str]:
    return [
        f"LoRA '{item.name}' is not verified for {rule.label} ({item.status.value}): {item.reason}"
        for item in decisions
        if not item.runnable
    ]


def frozen_selection_problems(
    manifest: Any,
    profile_ref: Mapping[str, Any],
    decisions: Sequence[KleinLoraDecision],
    tags: Sequence[LoraTag],
) -> list[str]:
    """Check the chosen frozen adapter against this boundary's refreshed exact evidence."""
    if manifest is None:
        return []  # Historical and non-selection NJRs preserve existing qualification.
    if not isinstance(manifest, Mapping) or manifest.get("contract") != "klein_lora_selection/1":
        return ["unknown frozen Klein selection contract; rebuild Preview"]
    if not isinstance(manifest.get("profile_ref"), Mapping) or dict(
        manifest["profile_ref"]
    ) != dict(profile_ref):
        return ["frozen Klein selection profile differs from execution profile"]
    from src.prompting.pack_lora_selection import selection_manifest_is_consistent

    if manifest.get("policy_id") != profile_ref.get("id") or not selection_manifest_is_consistent(
        manifest
    ):
        return ["frozen Klein selection evidence is inconsistent; rebuild Preview"]
    selected = manifest.get("selected")
    if selected is None:
        return (
            ["frozen Klein selection requests no adapter but prompt contains LoRA tags"]
            if tags
            else []
        )
    if not isinstance(selected, Mapping) or len(tags) != 1 or len(decisions) != 1:
        return ["frozen Klein selection disagrees with effective LoRA count"]
    tag, decision = tags[0], decisions[0]
    if (
        selected.get("name") != tag.name
        or selected.get("weight") != tag.weight
        or not decision.runnable
        or not selected.get("sha256")
        or selected.get("sha256") != decision.sha256
    ):
        return [
            "frozen selected LoRA identity/weight differs from refreshed evidence; rebuild Preview"
        ]
    return []


# Forge's console handler wraps and right-pads each record (``[LORA] Loaded <file>  networks.py :: INFO`` then
# ``for KModel-UNet with 80 keys at weight 0.8 (skipped 0`` then ``keys) with on_the_fly = False``), so the log is
# normalized to one line per ``[LORA]`` record before it is read.
_LOG_SOURCE_TAG = re.compile(r"\b\w+\.py :: (?:INFO|WARNING|ERROR|DEBUG)\b")
_LOADED = re.compile(
    r"^\[LORA\] Loaded (?P<file>\S+) for (?P<model>\S+) with (?P<keys>\d+) keys at weight "
    r"(?P<weight>[-+0-9.eE]+) \(skipped (?P<skipped>\d+)"
)
_MISMATCH = re.compile(r"^\[LORA\] (?:LoRA mismatch|Mismatch)\b")


def observe_lora_consumption(log_lines: Sequence[str], filename_stem: str) -> dict[str, Any]:
    """What Forge's own log says about applying ``filename_stem`` (read-only; never raises).

    ``consumed`` is True only on a ``[LORA] Loaded <file> for <model> with N keys at weight W`` record for that
    file, ``False`` on a mismatch record that names it, and ``None`` when the log says nothing (Forge caches an
    identical adapter set, so a repeated job may legitimately log nothing). The last record decides.
    """

    stem = str(filename_stem or "").lower()
    result: dict[str, Any] = {"consumed": None, "source": "forge_stdout"}
    text = re.sub(
        r"\s+", " ", _LOG_SOURCE_TAG.sub(" ", " ".join(str(line) for line in log_lines or ()))
    )
    for record in re.split(r"(?=\[LORA\])", text):
        record = record.strip()
        if not record.startswith("[LORA]") or (stem and stem not in record[:400].lower()):
            continue
        loaded = _LOADED.match(record)
        if loaded is not None and stem in loaded.group("file").lower():
            result.update(
                consumed=True,
                keys=int(loaded.group("keys")),
                skipped=int(loaded.group("skipped")),
                weight=float(loaded.group("weight")),
                model=loaded.group("model"),
            )
            result.pop("line", None)
        elif _MISMATCH.match(record) is not None:
            result.update(consumed=False, line=record[:300])
    return result


__all__ = [
    "FLUX1_RULE",
    "KLEIN_4B_RULE",
    "ZIMAGE_TURBO_RULE",
    "LoraFitRule",
    "classify_lora_fit",
    "lora_fit_problems",
    "resolver_for_rule",
    "KLEIN_4B_BASE_MODEL_VALUES",
    "LORA_WEIGHT_MAX",
    "LORA_WEIGHT_MIN_EXCLUSIVE",
    "KleinLoraDecision",
    "KleinLoraStatus",
    "LoraTag",
    "RegistryLoraResolver",
    "classify_klein_lora",
    "evaluate_klein_loras",
    "extract_lora_tags",
    "find_lora_record",
    "is_klein_4b_value",
    "is_other_flux_value",
    "is_undecided_klein_value",
    "observe_lora_consumption",
    "unavailable_decision",
]
