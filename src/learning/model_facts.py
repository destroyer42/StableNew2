"""MODEL-PAGE: everything the app knows about one model, as one record. The PC and phone model pages only draw it.

**The record.** :func:`build_model_facts` returns a :class:`ModelFactsReport`. Its ``models`` hold one
:class:`ModelRecord` per checkpoint file (the same bytes in two folders are one model), and every question a page asks
is one field of it:

=================  ===================================================================================================
``works``          Does it run here? The owner's saved verdict, and what the job history shows.
``keep_rate``      How many of its pictures were kept. Always with the number of decisions; ``too_few`` says the
                   number is below the app's own limit for comparing models.
``best_settings``  The saved recipe the app uses for it, and the recipe a probe verdict named best.
``settings_used``  What its completed runs most often used. This is habit, not advice.
``speed``          Measured times, one fact per stage and PC memory size. They are never averaged.
``features``       LoRA, ControlNet, hires and so on: yes, no, or built but unproven. ``lora`` is a shortcut.
``failures``       Failure messages in groups: how often, first and last day, and how many runs completed since.
``limits``         Fixed settings, sizes and refusals, and the limits the catalogue lists.
``family``,        What kind of model it is, by each source, and the layout read from the file itself.
``architecture``
``pros``, ``cons``, ``ratings``, ``notes``   As the catalogue records them.
=================  ===================================================================================================

**An answer.** Each field is an :class:`Answer`: a list of :class:`Fact` and one ``state``:

* ``not known``: no source says anything. Show exactly that; it is never a zero.
* ``known``: at least one source says something and none contradicts another.
* ``clash``: two sources disagree. All of them are in ``facts``; show them all, pick none.

**A fact.** ``value`` is what was found, ``source`` who says so, and ``date`` the day it is from ("" when the source
keeps no day; ``date_note`` then says why). ``scope`` says what it is about, and a page must show it:

* ``file``: this very file.
* ``family``: the model's family or a group of files. It was **not** measured on this file.
* ``shared name``: the records name a file name that two different files here have, so it may be about the other one.

**Joining.** By the file's SHA-256 where a source has one (verdicts), else by the file's name
(``checkpoint_key``: history, decisions). A catalogue entry is joined by the file name it lists, else by the exact
profile it lists, else by a rule in ``_NAME_RULES``; an entry that fits several files is about the group.
What fits no file is in ``report.unjoined``. Nothing is guessed from a similar name.

Read-only and observational, no Tk and no I/O here (``model_facts_reader`` reads the sources). Nothing in it feeds a
recommendation, a recipe or a run. Pictures only for now: ``kind`` leaves room for video models.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from src.image_backends.model_policy import (
    FAMILY_FLUX1,
    FAMILY_FLUX2_KLEIN,
    ControlMode,
    ModelPolicy,
    Support,
)
from src.learning.decision_rates import (
    MIN_IMAGES_PER_SIDE,
    Counts,
    Decision,
    JobFacts,
    build_report,
    enough_to_compare,
)
from src.learning.model_run_history import FailureGroup, ModelRunSummary
from src.learning.probe_verdict import RUNS_ARTIFACTS, RUNS_LABELS, RUNS_NO, RUNS_YES, ProbeVerdict
from src.utils.checkpoint_identity import checkpoint_key, checkpoint_stem

NOT_KNOWN = "not known"
KNOWN = "known"
CLASH = "clash"

SCOPE_FILE = "file"
SCOPE_FAMILY = "family"
SCOPE_SHARED_NAME = "shared name"

KIND_IMAGE = "image"

SOURCE_CATALOGUE = "model catalogue"
SOURCE_DECISIONS = "keep and delete decisions"
SOURCE_HISTORY = "job history"
SOURCE_POLICY = "app rules for this model"
SOURCE_REGISTRY = "file check"
SOURCE_VERDICT = "your probe verdict"

DATE_IN_APP = "a rule in the app, without a day"
DATE_NOT_RECORDED = "the source records no day"

#: Catalogue entries about a whole family: entry id -> the policy family of the files it is about.
_FAMILY_ENTRIES = {"image:sdxl": "sdxl"}
#: Catalogue entries that name neither a file nor a profile: entry id -> what a file's name must contain.
_NAME_RULES = {
    "image:sdxl-hades": re.compile(r"hades"),
    "image:sdxl-photomomentum": re.compile(r"photo-?_?momentum"),
    "image:zimage-juggernautz": re.compile(r"z-?_?image.*juggernaut|juggernaut-?_?z"),
    "image:klein-9b": re.compile(r"klein.*9b"),
}
_FEATURE_CLAIM = {"validated": "yes", "tested": "yes", "built": "yes", "no": "no"}
_FEATURE_TEXT = {
    "validated": "yes, a real run is recorded",
    "tested": "yes, automated tests only",
    "built": "built, not proven",
    "branch": "not in the app yet",
    "no": "no",
}
_LINEAGE_FAMILY = {
    "sd15": "sd1",
    "sd2": "sd2",
    "sdxl": "sdxl",
    "pony": "sdxl",
    "illustrious": "sdxl",
    "sdxl_turbo": "sdxl",
    "sdxl_lightning": "sdxl",
    "flux": "flux",
}
#: The app rules split FLUX into lines the file check and the verdict call "flux": the same family, not a clash.
_POLICY_FAMILY = {FAMILY_FLUX1: "flux", FAMILY_FLUX2_KLEIN: "flux"}
_VERDICT_CLAIM = {RUNS_YES: "yes", RUNS_ARTIFACTS: "yes", RUNS_NO: "no"}


# -- the record ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Fact:
    value: Any
    source: str
    date: str = ""
    #: Why there is no ``date``, or what the day means when it is not the day of the measurement.
    date_note: str = ""
    scope: str = SCOPE_FILE
    #: How the source was joined to this model, in words.
    joined_by: str = ""
    #: What this fact asserts in comparable form. Two facts of one scope that give one key two values clash.
    claims: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Answer:
    facts: tuple[Fact, ...] = ()

    @property
    def state(self) -> str:
        if not self.facts:
            return NOT_KNOWN
        said: dict[tuple[str, str], str] = {}
        for fact in self.facts:
            for name, value in fact.claims.items():
                if said.setdefault((fact.scope, name), value) != value:
                    return CLASH
        return KNOWN

    @property
    def about_family_only(self) -> bool:
        """Something is known, but none of it about this very file."""

        return bool(self.facts) and all(fact.scope != SCOPE_FILE for fact in self.facts)


@dataclass(frozen=True)
class KeepRate:
    """The value of a ``keep_rate`` fact."""

    kept: int
    deleted: int
    favorites: int
    #: Below ``MIN_IMAGES_PER_SIDE`` decisions, here or on the other models: too few to compare.
    too_few: bool
    #: The difference from the other models as the keep-rates report words it; "" when there are too few.
    difference: str = ""
    delete_reasons: tuple[tuple[str, int], ...] = ()

    @property
    def decisions(self) -> int:
        return self.kept + self.deleted

    def describe(self) -> str:
        text = f"{self.kept} of {self.decisions} kept"
        if self.too_few:
            return f"{text}; too few decisions to compare (at least {MIN_IMAGES_PER_SIDE} needed)"
        return f"{text} ({100 * self.kept / self.decisions:.0f}%)"


@dataclass(frozen=True)
class Speed:
    """The value of a ``speed`` fact. ``host`` is the PC's memory size."""

    seconds: float
    stage: str = ""
    low: float | None = None
    high: float | None = None
    warm_cold: str = "unknown"
    host: str = "unknown"
    settings: str = ""


@dataclass(frozen=True)
class ModelRecord:
    """One model. Every field but the first block is an :class:`Answer` (see the module text)."""

    #: The name without folder and extension, lower case; ``name`` keeps the case.
    key: str
    name: str
    kind: str = KIND_IMAGE
    #: "" when the file has not been hashed or is not in the checkpoint library.
    sha256: str = ""
    paths: tuple[str, ...] = ()
    #: False for a model the app knows by an exact profile but whose file the checkpoint library does not list.
    in_library: bool = True

    works: Answer = Answer()
    keep_rate: Answer = Answer()
    best_settings: Answer = Answer()
    settings_used: Answer = Answer()
    speed: Answer = Answer()
    features: Mapping[str, Answer] = field(default_factory=dict)
    failures: Answer = Answer()
    limits: Answer = Answer()
    family: Answer = Answer()
    architecture: Answer = Answer()
    pros: Answer = Answer()
    cons: Answer = Answer()
    ratings: Answer = Answer()
    notes: Answer = Answer()

    @property
    def lora(self) -> Answer:
        return self.features.get("lora", Answer())


@dataclass(frozen=True)
class Unjoined:
    """Something a source says about a model that fits no file here."""

    source: str
    name: str
    reason: str
    #: How many rows of the source it covers.
    count: int = 1


@dataclass(frozen=True)
class ModelFactsReport:
    models: tuple[ModelRecord, ...] = ()
    unjoined: tuple[Unjoined, ...] = ()
    #: A source that could not be read, in words. What it would say is then "not known" in every record.
    problems: tuple[str, ...] = ()
    #: When the sources were read (ISO, UTC); set by the reader.
    read_at: str = ""

    def find(self, name_or_sha256: str) -> tuple[ModelRecord, ...]:
        """The records of a SHA-256 or of any spelling of a checkpoint's name (two when two files share it)."""

        wanted = str(name_or_sha256 or "").strip()
        by_sha = tuple(m for m in self.models if m.sha256 and m.sha256 == wanted.lower())
        key = checkpoint_key(wanted)
        return by_sha or tuple(model for model in self.models if key and model.key == key)


# -- what goes in -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LibraryFile:
    """One checkpoint of the asset registry: one content, wherever it lies."""

    name: str
    sha256: str = ""
    paths: tuple[str, ...] = ()
    architecture: str = ""
    #: ``(family, where the evidence comes from)`` of each piece of family evidence.
    family_evidence: tuple[tuple[str, str], ...] = ()
    in_library: bool = True

    @property
    def key(self) -> str:
        return checkpoint_key(self.name)


@dataclass(frozen=True)
class SavedRecipe:
    """The saved recipe the model picker applies to a model."""

    label: str
    settings: Mapping[str, Any]
    created_at: str = ""
    #: Written for a whole family, not for this file.
    family_wide: bool = False
    #: Prompt text and LoRAs the recipe adds, in words.
    adds: tuple[str, ...] = ()


@dataclass(frozen=True)
class Sources:
    """The facts already read by each source's own reader. ``None`` or empty means that source says nothing."""

    library: Sequence[LibraryFile] = ()
    policy_for: Callable[[str], ModelPolicy | None] = lambda _name: None
    recipe_for: Callable[[str], SavedRecipe | None] = lambda _name: None
    history: Mapping[str, ModelRunSummary] = field(default_factory=dict)
    decisions: Sequence[Decision] = ()
    #: Job id -> what the job ran, for the decisions.
    jobs: Mapping[str, JobFacts] = field(default_factory=dict)
    verdicts: Mapping[str, ProbeVerdict] = field(default_factory=dict)
    #: A validated ``model_catalogue_v1`` document.
    catalogue: Mapping[str, Any] | None = None


# -- building -----------------------------------------------------------------------------------------------------


@dataclass
class _Model:
    file: LibraryFile
    policy: ModelPolicy | None
    shared: bool
    answers: dict[str, list[Fact]] = field(default_factory=dict)
    features: dict[str, list[Fact]] = field(default_factory=dict)

    @property
    def profile_id(self) -> str:
        reference = self.policy.profile_ref if self.policy is not None else None
        return str((reference or {}).get("id") or "")

    def add(self, name: str, fact: Fact) -> None:
        self.answers.setdefault(name, []).append(fact)

    def name_join(self) -> dict[str, Any]:
        """``scope`` and ``joined_by`` of a fact that names this model by its file name."""

        if self.shared:
            return {"scope": SCOPE_SHARED_NAME, "joined_by": "file name, which two files here have"}
        return {"scope": SCOPE_FILE, "joined_by": "file name"}

    def record(self) -> ModelRecord:
        answers: dict[str, Any] = {
            name: Answer(tuple(facts)) for name, facts in self.answers.items()
        }
        return ModelRecord(
            key=self.file.key,
            name=checkpoint_stem(self.file.name),
            sha256=self.file.sha256.lower(),
            paths=self.file.paths,
            in_library=self.file.in_library,
            features={name: Answer(tuple(facts)) for name, facts in sorted(self.features.items())},
            **answers,
        )


def build_model_facts(
    sources: Sources, *, cancelled: Callable[[], bool] = lambda: False
) -> ModelFactsReport:
    """Join every source to the library's models. Raises ``InterruptedError`` when ``cancelled`` says so."""

    files = [*sources.library, *_profile_models(sources)]
    names = [file.key for file in files]
    models = []
    for file in files:
        if cancelled():
            raise InterruptedError("Model facts cancelled")
        model = _Model(file, sources.policy_for(file.name), names.count(file.key) > 1)
        _add_file_facts(model)
        _add_policy(model)
        _add_recipe(model, sources.recipe_for(file.name))
        models.append(model)
    unjoined = [
        *_add_verdicts(models, sources.verdicts),
        *_add_history(models, sources.history),
        *_add_decisions(models, sources.decisions, sources.jobs),
        *_add_catalogue(models, sources.catalogue),
    ]
    records = sorted((model.record() for model in models), key=lambda m: (m.key, m.sha256))
    return ModelFactsReport(tuple(records), tuple(unjoined))


def _profile_models(sources: Sources) -> list[LibraryFile]:
    """Models that ran, that the library does not list, and that the app knows by an exact profile (for example one
    that ComfyUI loads from its own folders). Any other name in the history is a file that is gone: unjoined."""

    known = {file.key for file in sources.library}
    found = []
    for key in sorted(sources.history):
        if key not in known and (policy := sources.policy_for(key)) is not None:
            if policy.exact_identity_authority:
                found.append(LibraryFile(key, in_library=False))
    return found


def _add_file_facts(model: _Model) -> None:
    dated: dict[str, Any] = {
        "source": SOURCE_REGISTRY,
        "date_note": DATE_NOT_RECORDED,
        "joined_by": "the file itself",
    }
    if model.file.architecture:
        model.add("architecture", Fact(model.file.architecture, **dated))
    for family, evidence in dict.fromkeys(model.file.family_evidence):
        found = Fact(
            family,
            **{**dated, "source": f"{SOURCE_REGISTRY}: {evidence}"},
            claims={"family": family},
        )
        model.add("family", found)


def _add_policy(model: _Model) -> None:
    policy = model.policy
    if policy is None:
        return
    # An exact profile is about this model; a family's rules are about every file of the family.
    shared: dict[str, Any] = {
        "source": SOURCE_POLICY,
        "date_note": DATE_IN_APP,
        "scope": SCOPE_FILE if policy.qualified else SCOPE_FAMILY,
        "joined_by": f"profile {model.profile_id}"
        if policy.qualified
        else f"family {policy.family}",
    }
    if policy.qualified:
        family = _POLICY_FAMILY.get(policy.family, policy.family)
        model.add("family", Fact(policy.family, **shared, claims={"family": family}))
    for name, feature in policy.features.items():
        if feature.support is Support.UNVERIFIED:
            continue  # The app allows it but claims nothing: not known.
        text = "yes" if feature.supported else "no"
        if feature.supported and feature.limit is not None:
            text += f", at most {feature.limit}"
        if feature.supported and feature.stages:
            text += f" ({', '.join(feature.stages)})"
        claim = "yes" if feature.supported else "no"
        model.features.setdefault(name, []).append(Fact(text, **shared, claims={name: claim}))
    for name, control in policy.controls.items():
        setting = "sampler_name" if name == "sampler" else name
        if control.mode is ControlMode.FIXED and control.at_steps is not None:
            model.add("limits", Fact(f"{setting} is fixed: {control.value_text}", **shared))
        elif control.mode is ControlMode.FIXED:
            claims = {setting: _comparable(control.value)}
            text = f"{setting} is fixed at {control.value}"
            model.add("limits", Fact(text, **shared, claims=claims))
            model.add("best_settings", Fact({setting: control.value}, **shared, claims=claims))
        elif control.mode is ControlMode.UNSUPPORTED:
            model.add("limits", Fact(f"{setting} is not supported", **shared))
        elif control.allowed:
            choices = ", ".join(_choice(option) for option in control.allowed)
            model.add("limits", Fact(f"{setting} must be one of {choices}", **shared))
    if policy.refusal:
        # N1: the old refusal sentence is no longer true, since Queue runs such a model with a warning.
        model.add("works", Fact("Not tested here; it can be tried (Queue warns first)", **shared))
    elif policy.note:
        model.add("notes", Fact(policy.note, **shared))


def _choice(option: Any) -> str:
    return "x".join(map(str, option)) if isinstance(option, (tuple, list)) else str(option)


def _comparable(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{float(value):g}"
    return " ".join(str(value).split()).casefold()


def _add_recipe(model: _Model, recipe: SavedRecipe | None) -> None:
    if recipe is None:
        return
    value = dict(recipe.settings)
    if recipe.adds:
        value["adds"] = recipe.adds
    fact = Fact(
        value,
        f"saved recipe, {recipe.label}",
        recipe.created_at[:10],
        "" if recipe.created_at else DATE_NOT_RECORDED,
        SCOPE_FAMILY if recipe.family_wide else SCOPE_FILE,
        "a recipe for the family" if recipe.family_wide else "the recipe's model",
        {name: _comparable(setting) for name, setting in recipe.settings.items()},
    )
    model.add("best_settings", fact)


def _add_verdicts(models: Sequence[_Model], verdicts: Mapping[str, ProbeVerdict]) -> list[Unjoined]:
    by_sha = {digest.lower(): verdict for digest, verdict in verdicts.items()}
    joined = set()
    for model in models:
        verdict = by_sha.get(model.file.sha256.lower())
        if verdict is None:
            continue
        joined.add(model.file.sha256.lower())
        shared: dict[str, Any] = {
            "source": SOURCE_VERDICT,
            "date": verdict.recorded_at[:10],
            "date_note": "" if verdict.recorded_at else DATE_NOT_RECORDED,
            "joined_by": "SHA-256 of the file",
        }
        runs = {"runs": _VERDICT_CLAIM[verdict.runs]}
        model.add("works", Fact(RUNS_LABELS[verdict.runs], **shared, claims=runs))
        if verdict.best_recipe:
            model.add("best_settings", Fact(verdict.best_recipe, **shared))
        if verdict.notes:
            model.add("notes", Fact(verdict.notes, **shared))
        if family := _LINEAGE_FAMILY.get(verdict.lineage):
            model.add("family", Fact(verdict.lineage, **shared, claims={"family": family}))
    return [
        Unjoined(SOURCE_VERDICT, verdict.model or digest, "no file here has this SHA-256")
        for digest, verdict in sorted(by_sha.items())
        if digest not in joined
    ]


def _add_history(
    models: Sequence[_Model], history: Mapping[str, ModelRunSummary]
) -> list[Unjoined]:
    known = set()
    for model in models:
        known.add(model.file.key)
        summary = history.get(model.file.key)
        if summary is None or not summary.total:
            continue
        shared: dict[str, Any] = {
            "source": SOURCE_HISTORY,
            "date": summary.last_run,
            "date_note": "last run" if summary.last_run else DATE_NOT_RECORDED,
            **model.name_join(),
        }
        runs = "yes" if summary.completed else "no" if summary.failed else ""
        model.add("works", Fact(summary.verdict(), **shared, claims={"runs": runs} if runs else {}))
        used = dict(summary.settings) | {"size": summary.resolution}
        if used := {name: values for name, values in used.items() if values}:
            model.add("settings_used", Fact(used, **shared))
        for group in summary.failures:
            dated = {**shared, "date": group.last}
            dated["date_note"] = "last time" if group.last else DATE_NOT_RECORDED
            model.add("failures", Fact(group, **dated))
        if not summary.failed and summary.completed:
            model.add("failures", Fact(f"none in {summary.completed} completed runs", **shared))
    return [
        Unjoined(SOURCE_HISTORY, key, "no file here has this name", summary.total)
        for key, summary in sorted(history.items())
        if key not in known
    ]


def describe_failure(group: FailureGroup) -> str:
    """One failure group in words. It says what happened since the last time, never that the cause is gone."""

    times = "once" if group.count == 1 else f"{group.count} times"
    if not group.last:
        return f"{group.message}: {times}, days not known"
    days = f"on {group.last}" if group.first == group.last else f"{group.first} to {group.last}"
    if group.completed_after is None:
        since = "runs since then not known"
    elif not group.completed_after:
        since = "no completed run since"
    else:
        plural = "" if group.completed_after == 1 else "s"
        since = f"not seen since {group.last}, {group.completed_after} completed run{plural} later"
    return f"{group.message}: {times}, {days}; {since}"


def _add_decisions(
    models: Sequence[_Model], decisions: Sequence[Decision], jobs: Mapping[str, JobFacts]
) -> list[Unjoined]:
    rows = {
        checkpoint_key(row.option): row
        for row in build_report(decisions, jobs).models
        if row.option
    }
    total = sum(row.counts.decided for row in rows.values())
    days: dict[str, str] = {}
    without_job = 0
    for decision in decisions:
        if decision.video:
            continue
        job = jobs.get(decision.job_id)
        if job is None:
            without_job += 1
            continue
        key = job.model or checkpoint_key(decision.model)
        days[key] = max(days.get(key, ""), decision.decided_at[:10])
    known = set()
    for model in models:
        known.add(model.file.key)
        row = rows.get(model.file.key)
        if row is None:
            continue
        counts = row.counts
        too_few = not enough_to_compare(counts, Counts(kept=total - counts.decided))
        day = days.get(model.file.key, "")
        rate = KeepRate(
            counts.kept,
            counts.deleted,
            counts.favorites,
            too_few,
            "" if too_few else row.difference,
            counts.delete_reasons,
        )
        note = "last decision" if day else DATE_NOT_RECORDED
        model.add("keep_rate", Fact(rate, SOURCE_DECISIONS, day, note, **model.name_join()))
    left = [
        Unjoined(SOURCE_DECISIONS, row.option, "no file here has this name", row.counts.decided)
        for key, row in sorted(rows.items())
        if key not in known
    ]
    if without_job:
        left.append(Unjoined(SOURCE_DECISIONS, "", "the picture's job is not known", without_job))
    return left


# -- the catalogue ------------------------------------------------------------------------------------------------


def _entry_names(entry: Mapping[str, Any]) -> set[str]:
    """The words of an entry that may be a file name or a profile id."""

    listed = [entry.get("variant"), entry.get("name"), *_texts(entry.get("aliases"))]
    words = {word for text in listed for word in re.split(r"[\s,;()]+", str(text or "")) if word}
    return {checkpoint_key(word) for word in words}


def _texts(value: Any) -> list[str]:
    listed = value if isinstance(value, list) else [value]
    return [str(text).strip() for text in listed if str(text or "").strip()]


def match_entry(
    entry: Mapping[str, Any], models: Sequence[_Model]
) -> tuple[list[_Model], str, str]:
    """``(models, scope, how it was joined)`` of one catalogue entry; no models when it fits none."""

    entry_id = str(entry.get("id") or "")
    if family := _FAMILY_ENTRIES.get(entry_id):
        found = [m for m in models if m.policy is not None and m.policy.family == family]
        return found, SCOPE_FAMILY, f"every {family} file"
    names = _entry_names(entry)
    rule = _NAME_RULES.get(entry_id)
    for found, how in (
        ([m for m in models if m.file.key in names], "the file name in the entry"),
        ([m for m in models if m.profile_id and m.profile_id in names], "the profile in the entry"),
        ([m for m in models if rule and rule.search(m.file.key)], f"the name rule for {entry_id}"),
    ):
        if len(found) == 1:
            return found, SCOPE_FILE, how
        if found:
            return found, SCOPE_FAMILY, f"{how}, which fits {len(found)} files"
    return [], "", ""


def _add_catalogue(models: Sequence[_Model], catalogue: Mapping[str, Any] | None) -> list[Unjoined]:
    if catalogue is None:
        return []
    written = str(catalogue.get("generated_at") or "")[:10]
    unjoined: list[Unjoined] = []
    joined: dict[str, tuple[list[_Model], dict[str, Any]]] = {}
    for entry in _image_rows(catalogue, "models"):
        found, scope, how = match_entry(entry, models)
        if not found:
            reason = "no file here fits this entry"
            unjoined.append(Unjoined(SOURCE_CATALOGUE, str(entry.get("name")), reason))
            continue
        shared: dict[str, Any] = {"scope": scope, "joined_by": how}
        joined[str(entry["id"])] = (found, shared)
        dated: dict[str, Any] = {"date": written, "date_note": "the day the catalogue was written"}
        for name in ("pros", "cons", "limits", "notes"):
            for text in _texts(entry.get(name)):
                _give(found, name, Fact(text, _source(entry), **dated, **shared))
    adders = {"timings": _timing_facts, "ratings": _rating_facts, "features": _feature_facts}
    orphans: dict[str, int] = {}
    for kind, facts_of in adders.items():
        for row in _image_rows(catalogue, kind):
            match = joined.get(str(row.get("model_id") or ""))
            if match is None:
                name = str(row.get("model_name") or "")
                orphans[name] = orphans.get(name, 0) + 1
                continue
            found, shared = match
            for name, fact in facts_of(row, written, shared):
                _give(found, name, fact)
    unjoined.extend(
        Unjoined(SOURCE_CATALOGUE, name, "measurements of a model that fits no file here", count)
        for name, count in sorted(orphans.items())
    )
    return unjoined


def _give(models: Sequence[_Model], name: str, fact: Fact) -> None:
    for model in models:
        if name.startswith("feature:"):
            model.features.setdefault(name.removeprefix("feature:"), []).append(fact)
        else:
            model.add(name, fact)


def _image_rows(catalogue: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    return [row for row in catalogue.get(key) or () if row.get("area") == KIND_IMAGE]


def _source(row: Mapping[str, Any]) -> str:
    return f"{SOURCE_CATALOGUE}: {row.get('source') or 'source not named'}"


def _with_other_source(row: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The row and what the other source recorded for the same thing."""

    return [row, *({**row, **other} for other in row.get("also_recorded") or ())]


_Facts = list[tuple[str, Fact]]


def _own_date(row: Mapping[str, Any]) -> dict[str, Any]:
    day = str(row.get("date") or "")
    return {"date": day, "date_note": "" if day else DATE_NOT_RECORDED}


def _timing_facts(row: Mapping[str, Any], _written: str, shared: Mapping[str, Any]) -> _Facts:
    facts: _Facts = []
    for entry in _with_other_source(row):
        if (seconds := entry.get("seconds")) is None:
            continue  # Listed as not measured: not a fact, and not zero.
        value = Speed(
            float(seconds),
            str(entry.get("stage") or ""),
            entry.get("low"),
            entry.get("high"),
            str(entry.get("warm_cold") or "unknown"),
            str(entry.get("host") or "unknown"),
            str(entry.get("settings") or ""),
        )
        claims = {str(row["id"]): _comparable(value.seconds)}
        fact = Fact(value, _source(entry), **_own_date(entry), **shared, claims=claims)
        facts.append(("speed", fact))
    return facts


def _rating_facts(row: Mapping[str, Any], _written: str, shared: Mapping[str, Any]) -> _Facts:
    value = {name: row.get(name) for name in ("measure", "result", "score")}
    return [("ratings", Fact(value, _source(row), **_own_date(row), **shared))]


def _feature_facts(row: Mapping[str, Any], written: str, shared: Mapping[str, Any]) -> _Facts:
    facts: _Facts = []
    name = str(row.get("feature") or "")
    for entry in _with_other_source(row):
        state = str(entry.get("state") or "")
        if state not in _FEATURE_TEXT:
            continue  # "unknown" is what an empty answer already says.
        claim = _FEATURE_CLAIM.get(state)
        fact = Fact(
            _FEATURE_TEXT[state],
            _source(entry),
            written,
            "the day the catalogue was written",
            **shared,
            claims={name: claim} if claim else {},
        )
        facts.append((f"feature:{name}", fact))
    return facts


__all__ = [
    "CLASH",
    "KNOWN",
    "NOT_KNOWN",
    "SCOPE_FAMILY",
    "SCOPE_FILE",
    "SCOPE_SHARED_NAME",
    "Answer",
    "Fact",
    "KeepRate",
    "LibraryFile",
    "ModelFactsReport",
    "ModelRecord",
    "SavedRecipe",
    "Sources",
    "Speed",
    "Unjoined",
    "build_model_facts",
    "describe_failure",
]
