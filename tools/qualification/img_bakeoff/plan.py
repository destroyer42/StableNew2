"""The IMG-BAKEOFF plan: checkpoints, recipes, sizes, jobs, chunks, hours and the digest (design sections 2 to 5 and 12).

``prompt_set.json`` is private (explicit adult prompt text) and lives outside the repository; this module reads it and keeps only
ids, categories, content classes, shapes, seeds and SHA-256 values in anything it writes or prints. A prompt's ``spec_sha256`` is
verified against its spec on load. Nothing here touches a GPU, a backend or the app.

The plan digest is the SHA-256 of the canonical JSON of everything a run depends on: the schema and translator versions, every
prompt's spec hash, shape and seeds, each checkpoint's id, file SHA-256, recipe, sizes and recorded profile reference, every job's
translated-prompt hash, and the chunk assignment. A run starts only with that digest (``__main__``).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tools.qualification.img_bakeoff import translate as tr

PLAN_SCHEMA = "stablenew.img-bakeoff.plan/1"
PROMPT_SET_SCHEMA = "stablenew.img-bakeoff.prompt-set/1"
ROOT = Path.home() / "qual" / "bakeoff"
DEFAULT_PROMPT_SET = ROOT / "prompt_set.json"
HASH_CACHE = ROOT / "file_hashes.json"
#: Retries, refusals and cold starts: 15% on every chunk but the pre-flight (design section 5).
ALLOWANCE = 1.15
ONE_MP = 1024 * 1024
SHAPE_ASPECT = {"T": 0.75, "S": 1.0}
SEEDS_PER_PROMPT = 3
FORGE, COMFY, DIFFUSERS = "forge_webui", "comfyui", "diffusers"
#: Forge first (one runtime start), then Comfy, then the Diffusers child: the runtime changes twice per chunk at most.
BACKEND_ORDER = (FORGE, COMFY, DIFFUSERS)
#: The SDXL recipe's clip skip: the owner's two recipes do not name one, so this is the smoke harness's SDXL value.
SDXL_CLIP_SKIP = 2
PREFLIGHT, STAGE_A, STAGE_B, STAGE_Q = "pre-flight", "A", "B", "A (optional)"
PREFLIGHT_CHUNK = "C0"
QUALITY_CHUNK = "Q1"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class PromptSetError(ValueError):
    """The prompt set is not as the plan needs it; ``problems`` says each one (ids and field names, never text)."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


class PlanError(ValueError):
    """The plan cannot be built from the inputs; ``problems`` says each one."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


# --------------------------------------------------------------------------------------------------- the prompt set


def spec_sha256(spec: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode("utf-8")).hexdigest()


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest_of(document: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(document).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class Prompt:
    id: str
    content: str
    category: str
    shape: str
    spec_sha256: str
    seeds: tuple[int, ...]
    spec: Mapping[str, Any] = field(repr=False, compare=False)
    checklist: tuple[str, ...] = field(default=(), repr=False, compare=False)


@dataclass(frozen=True)
class PromptSet:
    negative_standard: str = field(repr=False)
    prompts: tuple[Prompt, ...]

    def by_id(self, prompt_id: str) -> Prompt:
        for prompt in self.prompts:
            if prompt.id == prompt_id:
                return prompt
        raise PlanError([f"the prompt set has no prompt {prompt_id!r}"])

    def of_content(self, content: str) -> list[Prompt]:
        return [p for p in self.prompts if p.content == content]


def _prompt_problems(item: Mapping[str, Any], where: str) -> list[str]:
    """Every problem of one prompt entry (field names and ids only; never text)."""

    problems: list[str] = []
    if item.get("content") not in ("SFW", "NSFW"):
        problems.append(f"{where}: content must be SFW or NSFW")
    if item.get("shape") not in SHAPE_ASPECT:
        problems.append(f"{where}: shape must be T or S")
    if not item.get("category"):
        problems.append(f"{where}: category is missing")
    seeds = item.get("seeds")
    if not (
        isinstance(seeds, list)
        and len(seeds) == SEEDS_PER_PROMPT
        and all(isinstance(s, int) and not isinstance(s, bool) for s in seeds)
        and len(set(seeds)) == SEEDS_PER_PROMPT
    ):
        problems.append(f"{where}: seeds must be {SEEDS_PER_PROMPT} distinct integers")
    spec = item.get("spec")
    if not isinstance(spec, dict):
        problems.append(f"{where}: spec is missing")
    elif spec_sha256(spec) != str(item.get("spec_sha256", "")):
        problems.append(f"{where}: spec_sha256 does not match the spec")
    return problems


def parse_prompt_set(data: Mapping[str, Any]) -> PromptSet:
    problems: list[str] = []
    if data.get("schema") != PROMPT_SET_SCHEMA:
        problems.append(f"schema is not {PROMPT_SET_SCHEMA}")
    negative = data.get("negative_standard")
    if not isinstance(negative, str) or not negative.strip():
        problems.append("negative_standard is missing")
    raw = data.get("prompts")
    if not isinstance(raw, list) or not raw:
        raise PromptSetError([*problems, "prompts[] is missing or empty"])
    prompts: list[Prompt] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            problems.append(f"#{index}: not an object")
            continue
        where = str(item.get("id") or f"#{index}")
        if where in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(where)
        found = _prompt_problems(item, where)
        problems += found
        if found:
            continue
        prompts.append(
            Prompt(
                id=where,
                content=str(item["content"]),
                category=str(item["category"]),
                shape=str(item["shape"]),
                spec_sha256=str(item["spec_sha256"]),
                seeds=tuple(int(s) for s in item["seeds"]),
                spec=item["spec"],
                checklist=tuple(str(c) for c in item.get("checklist") or ()),
            )
        )
    if problems:
        raise PromptSetError(problems)
    return PromptSet(str(negative).strip(), tuple(prompts))


def load_prompt_set(path: Path = DEFAULT_PROMPT_SET) -> PromptSet:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PromptSetError(
            [f"{path} does not exist; the private prompt set is not in the repository"]
        ) from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise PromptSetError([f"{path} is not readable JSON ({type(exc).__name__})"]) from exc
    if not isinstance(data, dict):
        raise PromptSetError([f"{path} is not a JSON object"])
    return parse_prompt_set(data)


# --------------------------------------------------------------------------------------------------- the checkpoints


@dataclass(frozen=True)
class Checkpoint:
    id: str
    family: str
    display: str
    #: The name the compile receives (the picker's own name for the file).
    model: str
    backend: str
    #: The file (or, for Ideogram, the pinned snapshot) the checkpoint is: resolved and hashed by ``Environment``.
    file: str
    quant: str
    form: str
    #: Whether the family is given the set's standard negative (SDXL and Qwen-Image 20B only).
    negative: bool
    steps: int
    #: Planning seconds per image (the 2026-12-05/06 smoke, SDXL scaled to 35 steps); ``basis`` says which are assumptions.
    seconds: float
    group: str
    role: str = "main"
    basis: str = "smoke"
    sampler: str = ""
    scheduler: str = ""
    cfg_scale: float = 0.0
    clip_skip: int = 0
    #: Set only for a checkpoint with no exact or family profile that needs the smoke's architecture recipe.
    z_image_recipe: bool = False

    @property
    def recipe(self) -> dict[str, Any]:
        return {
            "steps": self.steps,
            "sampler": self.sampler or "profile",
            "scheduler": self.scheduler or "profile",
            "cfg_scale": self.cfg_scale or "profile",
            "clip_skip": self.clip_skip or "profile",
        }


_IDEOGRAM_MODEL = "ideogram-4-nf4-diffusers@1874bc70"
CATALOG: tuple[Checkpoint, ...] = (
    Checkpoint(
        "sdxl-hades",
        "SDXL",
        "realismFromHadesXL 2nd Anniversary",
        "realismFromHadesXL_2ndAnniversary",
        FORGE,
        "realismFromHadesXL_2ndAnniversary.safetensors",
        "full-size SDXL",
        tr.FORM_TAGS,
        True,
        35,
        27.8,
        "A1",
        sampler="Euler a",
        scheduler="Exponential",
        cfg_scale=6.0,
        clip_skip=SDXL_CLIP_SKIP,
    ),
    Checkpoint(
        "sdxl-photomomentum",
        "SDXL",
        "photoMomentum SDXL NSFW v2.0",
        "photoMomentumSDXLNSFW_v20",
        FORGE,
        "photoMomentumSDXLNSFW_v20.safetensors",
        "full-size SDXL",
        tr.FORM_TAGS,
        True,
        35,
        27.5,
        "A1",
        sampler="DPM++ 2M",
        scheduler="Automatic",
        cfg_scale=7.5,
        clip_skip=SDXL_CLIP_SKIP,
    ),
    Checkpoint(
        "flux-klein4b",
        "FLUX",
        "FLUX.2 Klein 4B FP8",
        "flux-2-klein-4b-fp8",
        FORGE,
        "flux-2-klein-4b-fp8.safetensors",
        "FP8",
        tr.FORM_NL,
        False,
        4,
        28.0,
        "A1",
    ),
    Checkpoint(
        "zimage-fp8",
        "Z-Image",
        "Z-Image Turbo FP8 scaled",
        "zImageTurboQuantized_fp8ScaledE4m3fnKJ",
        FORGE,
        "zImageTurboQuantized_fp8ScaledE4m3fnKJ.safetensors",
        "FP8 scaled",
        tr.FORM_NL,
        False,
        9,
        30.8,
        "A1",
    ),
    Checkpoint(
        "zimage-bf16",
        "Z-Image",
        "Z-Image Turbo BF16",
        "zImageTurbo_turbo",
        FORGE,
        "zImageTurbo_turbo.safetensors",
        "BF16",
        tr.FORM_NL,
        False,
        9,
        49.4,
        "A1",
    ),
    Checkpoint(
        "flux1-dev",
        "FLUX",
        "FLUX.1 dev Q4_K_S",
        "flux1-dev-Q4_K_S.gguf",
        FORGE,
        "flux1-dev-Q4_K_S.gguf",
        "GGUF 4-bit",
        tr.FORM_NL,
        False,
        20,
        90.0,
        "A2",
        basis="assumed",
    ),
    Checkpoint(
        "qwen21-int8",
        "Qwen-Image",
        "Qwen-Image 2.1 int8",
        "qwen_image_2.1_int8_convrot.safetensors",
        COMFY,
        "qwen_image_2.1_int8_convrot.safetensors",
        "int8",
        tr.FORM_NL,
        False,
        25,
        58.2,
        "A2",
    ),
    Checkpoint(
        "qwen20b-fp8",
        "Qwen-Image",
        "Qwen-Image 20B FP8",
        "qwenImage_qwenImageFp8E4m3fn",
        COMFY,
        "qwenImage_qwenImageFp8E4m3fn.safetensors",
        "FP8",
        tr.FORM_NL,
        True,
        20,
        131.2,
        "A3",
    ),
    Checkpoint(
        "ideogram4-nf4",
        "Ideogram",
        "Ideogram 4 NF4",
        _IDEOGRAM_MODEL,
        DIFFUSERS,
        "ideogram-4-nf4-diffusers",
        "NF4",
        tr.FORM_CAPTION,
        False,
        20,
        181.5,
        "A4",
    ),
    # The OD-B1 fallbacks (plan options, not in the default plan) and the OD-B6 arm.
    Checkpoint(
        "flux1-schnell",
        "FLUX",
        "FLUX.1 schnell Q5_K_S",
        "flux1-schnell-Q5_K_S.gguf",
        FORGE,
        "flux1-schnell-Q5_K_S.gguf",
        "GGUF 5-bit",
        tr.FORM_NL,
        False,
        4,
        45.0,
        "A2",
        role="option",
        basis="assumed",
    ),
    Checkpoint(
        "zimage-juggernautz",
        "Z-Image",
        "juggernautZ v10 FP8",
        "juggernautZ_v10ByRundiffusion_pruned_fp8",
        FORGE,
        "juggernautZ_v10ByRundiffusion_pruned_fp8.safetensors",
        "FP8",
        tr.FORM_NL,
        False,
        9,
        31.0,
        "A1",
        role="option",
        basis="assumed",
        sampler="Euler",
        scheduler="Beta",
        cfg_scale=1.0,
        clip_skip=1,
        z_image_recipe=True,
    ),
    Checkpoint(
        "ideogram4-nf4-q48",
        "Ideogram",
        "Ideogram 4 NF4, Quality preset (48 steps)",
        _IDEOGRAM_MODEL,
        DIFFUSERS,
        "ideogram-4-nf4-diffusers",
        "NF4",
        tr.FORM_CAPTION,
        False,
        48,
        358.0,
        "Q1",
        role="quality",
    ),
)
CATALOG_BY_ID = {c.id: c for c in CATALOG}
FLUX_SECOND = {"dev": "flux1-dev", "schnell": "flux1-schnell"}
ZIMAGE_SECOND = {"bf16": "zimage-bf16", "juggernautz": "zimage-juggernautz"}
#: The chunk each group's seed-1 jobs run in, and the B pair its seeds 2 and 3 run in (``a`` and ``b`` are halves by prompt).
GROUPS = ("A1", "A2", "A3", "A4")


# ------------------------------------------------------------------------------------------------------ the sizes


def free_size(aspect: float) -> tuple[int, int]:
    """The 64-multiple size nearest 1 MP for a shape's aspect (3:4 gives 896x1152, 1:1 gives 1024x1024)."""

    width = max(64, round(math.sqrt(ONE_MP * aspect) / 64) * 64)
    height = max(64, round(ONE_MP / width / 64) * 64)
    return width, height


def pick_size(shape: str, allowed: Sequence[tuple[int, int]] | None) -> tuple[tuple[int, int], str]:
    """``((width, height), flag)``: the admitted size nearest 1 MP whose aspect is within 10% of the shape.

    A family that admits any size gets ``free_size``. When no admitted size is in range the flag says so and the nearest aspect
    is used, so the plan lists it instead of hiding it (design section 4).
    """

    target = SHAPE_ASPECT[shape]
    if not allowed:
        return free_size(target), ""

    def aspect_error(size: tuple[int, int]) -> float:
        return abs(size[0] / size[1] / target - 1)

    def area_gap(size: tuple[int, int]) -> int:
        return abs(size[0] * size[1] - ONE_MP)

    close = [s for s in allowed if aspect_error(s) <= 0.10]
    if close:
        return min(close, key=lambda s: (area_gap(s), aspect_error(s), s)), ""
    best = min(allowed, key=lambda s: (aspect_error(s), area_gap(s), s))
    return best, f"no admitted size within 10% of shape {shape}; used {best[0]}x{best[1]}"


# --------------------------------------------------------------------------------------- the world around the plan


def _pair(value: Any) -> tuple[int, int]:
    return int(value[0]), int(value[1])


def live_allowed_sizes(ckpt: Checkpoint) -> tuple[tuple[int, int], ...] | None:
    """The sizes the checkpoint's profile admits, or ``None`` when any size is admitted (reads profile tables only)."""

    if ckpt.id.startswith("flux1"):
        from src.image_backends.forge_flux1_profile import (
            FLUX1_DEV_PROFILE_V2,
            FLUX1_SCHNELL_PROFILE_V2,
        )

        profile = FLUX1_SCHNELL_PROFILE_V2 if ckpt.id == "flux1-schnell" else FLUX1_DEV_PROFILE_V2
        return tuple(_pair(g) for g in profile.geometries)
    if ckpt.id == "qwen20b-fp8":
        from src.image_backends.comfy_qwen_image_profile import LATEST_QWEN_IMAGE_20B_FP8_PROFILE

        return tuple(_pair(g) for g in LATEST_QWEN_IMAGE_20B_FP8_PROFILE.geometries)
    from src.image_backends.model_policy import resolve_model_policy

    geometry = resolve_model_policy(ckpt.model).control("geometry")
    listed = (
        geometry.allowed or geometry.offered
    )  # a profile with a size rule offers its listed sizes
    return tuple(_pair(g) for g in listed) if listed else None


def live_profile_ref(ckpt: Checkpoint) -> str:
    """The recorded profile reference (``id@version``) the compile will freeze for the checkpoint, or ``""`` for none."""

    if ckpt.id.startswith("flux1"):
        from src.image_backends.forge_flux1_profile import (
            FLUX1_DEV_PROFILE_V2,
            FLUX1_SCHNELL_PROFILE_V2,
        )

        profile = FLUX1_SCHNELL_PROFILE_V2 if ckpt.id == "flux1-schnell" else FLUX1_DEV_PROFILE_V2
        return f"{profile.profile_id}@{profile.version}"
    if ckpt.id == "qwen20b-fp8":
        from src.image_backends.comfy_qwen_image_profile import (
            LATEST_QWEN_IMAGE_20B_FP8_PROFILE as qwen,
        )

        return f"{qwen.profile_id}@{qwen.version}"
    from src.image_backends.model_policy import resolve_model_policy

    ref = resolve_model_policy(ckpt.model).profile_ref
    return f"{ref.get('id')}@{ref.get('version')}" if ref else ""


def live_file_path(ckpt: Checkpoint) -> Path | None:
    """Where the checkpoint's file (or the Ideogram snapshot folder) is on this PC (reads settings and folders only)."""

    if ckpt.backend == FORGE:
        from src.utils.config import ConfigManager

        root = str(ConfigManager().load_settings().get("webui_workdir") or "").strip()
        path = Path(root) / "models" / "Stable-diffusion" / ckpt.file if root else None
        return path if path is not None and path.is_file() else None
    if ckpt.backend == COMFY:
        from src.image_backends.comfy_image_readiness import comfy_model_folders

        for folder in comfy_model_folders().get("diffusion_models", ()):
            candidate = Path(folder) / ckpt.file
            if candidate.is_file():
                return candidate
        return None
    from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_LATEST
    from src.image_backends.diffusers_readiness import snapshot_dir

    folder = snapshot_dir(IDEOGRAM4_PROFILE_LATEST)
    return folder if folder.is_dir() else None


def _sha256_file(path: Path, log: Callable[[str], None]) -> str:
    digest = hashlib.sha256()
    done, total = 0, max(1, path.stat().st_size)
    next_mark = 0.25
    with path.open("rb") as stream:
        while block := stream.read(8 * 1024 * 1024):
            digest.update(block)
            done += len(block)
            if done / total >= next_mark:
                log(f"  hashing {path.name}: {int(next_mark * 100)}%")
                next_mark += 0.25
    return digest.hexdigest()


class FileHasher:
    """SHA-256 of a checkpoint file, remembered by (path, size, modification time) so a model is hashed once.

    A folder (the pinned Ideogram snapshot) is the hash of its ``.safetensors`` files' names and SHA-256 values; a Hugging Face
    cache entry that links to a content-named blob is read from the blob name instead of being hashed again.
    """

    def __init__(
        self, cache_path: Path | None = HASH_CACHE, log: Callable[[str], None] | None = None
    ) -> None:
        self.cache_path = cache_path
        self.log = log or (lambda text: print(text, file=sys.stderr))
        self._cache: dict[str, str] = {}
        if cache_path is not None and cache_path.is_file():
            try:
                loaded = json.loads(cache_path.read_text(encoding="utf-8"))
                self._cache = {str(k): str(v) for k, v in loaded.items()}
            except (OSError, json.JSONDecodeError, AttributeError):
                self._cache = {}

    def _remember(self, key: str, value: str) -> None:
        self._cache[key] = value
        if self.cache_path is not None:
            from src.utils.atomic_io import atomic_write_json

            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(self.cache_path, self._cache, indent=1, sort_keys=True)

    def _file(self, path: Path) -> str:
        blob = path.resolve().name
        if _HEX64.match(blob):
            return blob
        stat = path.stat()
        key = f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}"
        if key not in self._cache:
            self.log(
                f"hashing {path.name} ({stat.st_size / 1e9:.1f} GB; remembered after the first time)"
            )
            self._remember(key, _sha256_file(path, self.log))
        return self._cache[key]

    def identity(self, path: Path) -> dict[str, Any]:
        if path.is_dir():
            weights = sorted(p for p in path.rglob("*.safetensors") if p.is_file())
            parts = [f"{p.relative_to(path).as_posix()}:{self._file(p)}" for p in weights]
            return {
                "name": path.name,
                "bytes": sum(p.stat().st_size for p in weights),
                "sha256": hashlib.sha256("\n".join(parts).encode()).hexdigest(),
                "files": len(weights),
            }
        return {"name": path.name, "bytes": path.stat().st_size, "sha256": self._file(path)}


@dataclass
class Environment:
    """What the plan asks the machine: admitted sizes, recorded profile references and the checkpoint files' identity.

    The defaults read the application's own tables and the installed files (no GPU, no backend); a test passes fakes.
    """

    allowed_sizes: Callable[[Checkpoint], Sequence[tuple[int, int]] | None] = live_allowed_sizes
    profile_ref: Callable[[Checkpoint], str] = live_profile_ref
    file_identity: Callable[[Checkpoint], Mapping[str, Any] | None] = field(default=None)  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.file_identity is None:
            hasher = FileHasher()

            def identify(ckpt: Checkpoint) -> Mapping[str, Any] | None:
                path = live_file_path(ckpt)
                return hasher.identity(path) if path is not None else None

            self.file_identity = identify


# ------------------------------------------------------------------------------------------------ jobs and chunks


@dataclass(frozen=True)
class Job:
    checkpoint: str
    prompt: str
    content: str
    #: 1 to 3 are the prompt set's seeds; 0 is the pre-flight's own seed.
    seed_index: int
    seed: int
    chunk: str
    width: int
    height: int
    prompt_sha256: str
    negative_sha256: str
    caption_sha256: str = ""
    positive: str = field(default="", repr=False, compare=False)
    negative: str = field(default="", repr=False, compare=False)

    def row(self) -> dict[str, Any]:
        """What the digest binds for the job (hashes, never text)."""

        return {
            "checkpoint": self.checkpoint,
            "prompt": self.prompt,
            "seed_index": self.seed_index,
            "seed": self.seed,
            "chunk": self.chunk,
            "width": self.width,
            "height": self.height,
            "prompt_sha256": self.prompt_sha256,
            "negative_sha256": self.negative_sha256,
            "caption_sha256": self.caption_sha256,
        }


@dataclass(frozen=True)
class Chunk:
    id: str
    stage: str
    jobs: int
    seconds: float
    hours: float
    note: str = ""

    def row(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "stage": self.stage,
            "jobs": self.jobs,
            "hours": round(self.hours, 3),
            "note": self.note,
        }


@dataclass
class Plan:
    document: dict[str, Any]
    digest: str
    prompts: PromptSet = field(repr=False)
    checkpoints: list[Checkpoint]
    jobs: list[Job]
    chunks: list[Chunk]
    flags: list[str]
    sizes: dict[str, dict[str, tuple[int, int]]]
    profile_refs: dict[str, str]
    files: dict[str, Mapping[str, Any] | None]

    def checkpoint(self, checkpoint_id: str) -> Checkpoint:
        for ckpt in self.checkpoints:
            if ckpt.id == checkpoint_id:
                return ckpt
        raise KeyError(checkpoint_id)

    def chunk_ids(self) -> list[str]:
        return [c.id for c in self.chunks]

    def jobs_of(self, chunk_ids: Iterable[str]) -> list[Job]:
        wanted = set(chunk_ids)
        return [j for j in self.jobs if j.chunk in wanted]

    def hours(self, stage: str | None = None) -> float:
        return sum(c.hours for c in self.chunks if stage is None or c.stage == stage)

    def job_key(self, job: Job) -> str:
        from tools.qualification.img_bakeoff.state import job_key

        return job_key(self.digest, job.checkpoint, job.prompt, job.seed)


def preflight_seed(prompt_id: str) -> int:
    """The pre-flight's own seed for a prompt (not one of the three, so a pre-flight picture never stands in for a plan cell)."""

    return int(hashlib.sha256(f"{prompt_id}:preflight".encode()).hexdigest()[:8], 16) % (2**31)


def _halves(prompts: Sequence[Prompt]) -> tuple[list[Prompt], list[Prompt]]:
    middle = (len(prompts) + 1) // 2
    return list(prompts[:middle]), list(prompts[middle:])


def default_quality_prompts(prompts: PromptSet) -> list[str]:
    """OD-B6's ten: every second prompt of each content class, in file order (S01, S03 ... N01, N03 ...)."""

    chosen: list[str] = []
    for content in ("SFW", "NSFW"):
        chosen += [p.id for p in prompts.of_content(content)][::2]
    return chosen


def _select_checkpoints(
    flux_second: str, zimage_second: str, quality: bool
) -> tuple[list[Checkpoint], list[Checkpoint]]:
    if flux_second not in FLUX_SECOND:
        raise PlanError([f"--flux-second must be one of {', '.join(FLUX_SECOND)}"])
    if zimage_second not in ZIMAGE_SECOND:
        raise PlanError([f"--zimage-second must be one of {', '.join(ZIMAGE_SECOND)}"])
    default_ids = {
        c.id for c in CATALOG if c.role == "main" and c.id not in ("flux1-dev", "zimage-bf16")
    } | {FLUX_SECOND[flux_second], ZIMAGE_SECOND[zimage_second]}
    main = [c for c in CATALOG if c.id in default_ids and c.role in ("main", "option")]
    probes = [c for c in CATALOG if c.role == "option" and c.id not in default_ids]
    if quality:
        main.append(CATALOG_BY_ID["ideogram4-nf4-q48"])
    return main, probes


def _order(ckpt: Checkpoint) -> tuple[int, int]:
    return BACKEND_ORDER.index(ckpt.backend), [c.id for c in CATALOG].index(ckpt.id)


def build_plan(
    prompt_set: PromptSet,
    *,
    flux_second: str = "dev",
    zimage_second: str = "bf16",
    ideogram_quality: bool = True,
    quality_prompts: Sequence[str] = (),
    preflight_prompts: Sequence[str] = (),
    probes: bool = True,
    environment: Environment | None = None,
) -> Plan:
    """The whole plan for a prompt set. Pure given its inputs: the machine is asked only through ``environment``."""

    env = environment or Environment()
    selected, probe_list = _select_checkpoints(flux_second, zimage_second, ideogram_quality)
    probe_list = probe_list if probes else []
    problems: list[str] = []
    sfw, nsfw = prompt_set.of_content("SFW"), prompt_set.of_content("NSFW")
    if not sfw or not nsfw:
        problems.append("the prompt set needs at least one SFW and one NSFW prompt")
    pre_ids = list(preflight_prompts) or [p[0].id for p in (sfw, nsfw) if p]
    q_ids = list(quality_prompts) or default_quality_prompts(prompt_set)
    for label, ids in (("pre-flight", pre_ids), ("Ideogram Quality", q_ids)):
        problems += [
            f"{label} prompt {i!r} is not in the prompt set"
            for i in ids
            if i not in {p.id for p in prompt_set.prompts}
        ]
    if problems:
        raise PlanError(problems)

    everything = sorted([*selected, *probe_list], key=_order)
    flags: list[str] = []
    sizes: dict[str, dict[str, tuple[int, int]]] = {}
    profile_refs: dict[str, str] = {}
    files: dict[str, Mapping[str, Any] | None] = {}
    for ckpt in everything:
        allowed = env.allowed_sizes(ckpt)
        sizes[ckpt.id] = {}
        for shape in SHAPE_ASPECT:
            size, flag = pick_size(shape, allowed)
            sizes[ckpt.id][shape] = size
            if flag:
                flags.append(f"{ckpt.id}: {flag}")
        profile_refs[ckpt.id] = env.profile_ref(ckpt)
        files[ckpt.id] = env.file_identity(ckpt)
        if files[ckpt.id] is None:
            flags.append(
                f"{ckpt.id}: the file {ckpt.file!r} was not found on this PC; a run needs it"
            )

    def make_job(ckpt: Checkpoint, prompt: Prompt, seed_index: int, chunk: str) -> Job:
        try:
            result = tr.translate(
                prompt.spec,
                form=ckpt.form,
                negative_standard=prompt_set.negative_standard,
                with_negative=ckpt.negative,
            )
        except tr.SpecError as exc:
            raise PlanError(
                [f"{prompt.id} -> {ckpt.id}: {problem}" for problem in exc.problems]
            ) from exc
        seed = preflight_seed(prompt.id) if seed_index == 0 else prompt.seeds[seed_index - 1]
        width, height = sizes[ckpt.id][prompt.shape]
        return Job(
            checkpoint=ckpt.id,
            prompt=prompt.id,
            content=prompt.content,
            seed_index=seed_index,
            seed=seed,
            chunk=chunk,
            width=width,
            height=height,
            prompt_sha256=tr.sha256_text(result.positive),
            negative_sha256=tr.sha256_text(result.negative),
            caption_sha256=result.caption_sha256,
            positive=result.positive,
            negative=result.negative,
        )

    jobs: list[Job] = []
    chunk_defs: list[tuple[str, str, str]] = []  # id, stage, note
    pre_prompts = [prompt_set.by_id(i) for i in pre_ids]
    main_only = [c for c in selected if c.role != "quality"]
    for ckpt in sorted([*main_only, *probe_list], key=_order):
        jobs += [make_job(ckpt, p, 0, PREFLIGHT_CHUNK) for p in pre_prompts]
    chunk_defs.append(
        (
            PREFLIGHT_CHUNK,
            PREFLIGHT,
            "one picture per checkpoint on two prompts; decides FLUX.1 dev, juggernautZ, captions",
        )
    )
    all_prompts = list(prompt_set.prompts)
    first_half, second_half = _halves(all_prompts)
    for group in GROUPS:
        members = sorted([c for c in main_only if c.group == group], key=_order)
        if members:
            jobs += [make_job(c, p, 1, group) for c in members for p in all_prompts]
            chunk_defs.append((group, STAGE_A, "seed 1: " + ", ".join(c.id for c in members)))
    quality = [c for c in selected if c.role == "quality"]
    if quality:
        jobs += [make_job(quality[0], prompt_set.by_id(i), 1, QUALITY_CHUNK) for i in q_ids]
        chunk_defs.append(
            (QUALITY_CHUNK, STAGE_Q, "Ideogram Quality preset, seed 1, 10 prompts (OD-B6)")
        )
    for number, group in enumerate(GROUPS, start=1):
        members = sorted([c for c in main_only if c.group == group], key=_order)
        for letter, half in (("a", first_half), ("b", second_half)):
            if members and half:
                chunk = f"B{number}{letter}"
                jobs += [make_job(c, p, k, chunk) for c in members for p in half for k in (2, 3)]
                chunk_defs.append(
                    (
                        chunk,
                        STAGE_B,
                        f"seeds 2 and 3: {', '.join(c.id for c in members)}; prompts {half[0].id} to {half[-1].id}",
                    )
                )

    seconds_of = {c.id: c.seconds for c in everything}
    chunks: list[Chunk] = []
    for chunk_id, stage, note in chunk_defs:
        seconds = sum(seconds_of[j.checkpoint] for j in jobs if j.chunk == chunk_id)
        factor = 1.0 if stage == PREFLIGHT else ALLOWANCE
        chunks.append(
            Chunk(
                chunk_id,
                stage,
                sum(j.chunk == chunk_id for j in jobs),
                seconds,
                seconds * factor / 3600,
                note,
            )
        )

    document = {
        "schema": PLAN_SCHEMA,
        "translator_version": tr.TRANSLATOR_VERSION,
        "allowance": ALLOWANCE,
        "options": {
            "flux_second": flux_second,
            "zimage_second": zimage_second,
            "ideogram_quality": ideogram_quality,
            "quality_prompts": q_ids if ideogram_quality else [],
            "preflight_prompts": pre_ids,
            "probes": [c.id for c in probe_list],
        },
        "prompt_set": {
            "negative_sha256": tr.sha256_text(prompt_set.negative_standard),
            "prompts": [
                {
                    "id": p.id,
                    "content": p.content,
                    "category": p.category,
                    "shape": p.shape,
                    "spec_sha256": p.spec_sha256,
                    "seeds": list(p.seeds),
                }
                for p in prompt_set.prompts
            ],
        },
        "checkpoints": [
            {
                "id": c.id,
                "family": c.family,
                "model": c.model,
                "backend": c.backend,
                "quant": c.quant,
                "form": c.form,
                "negative": c.negative,
                "role": c.role,
                "group": c.group,
                "recipe": c.recipe,
                "sizes": {shape: list(size) for shape, size in sizes[c.id].items()},
                "profile_ref": profile_refs[c.id],
                "file": dict(files[c.id]) if files[c.id] is not None else None,
                "seconds": c.seconds,
            }
            for c in everything
        ],
        "jobs": [j.row() for j in jobs],
        "chunks": [c.row() for c in chunks],
    }
    return Plan(
        document=document,
        digest=digest_of(document),
        prompts=prompt_set,
        checkpoints=everything,
        jobs=jobs,
        chunks=chunks,
        flags=flags,
        sizes=sizes,
        profile_refs=profile_refs,
        files=files,
    )


# ------------------------------------------------------------------------------------------------------- printing


def run_folder(plan: Plan, root: Path = ROOT) -> Path:
    """``<root>/run-<digest12>``: everything one plan writes."""

    return Path(root) / f"run-{plan.digest[:12]}"


def describe(plan: Plan) -> list[str]:
    """The dry-run's plan text: ids, counts, sizes, hashes and hours; never prompt text."""

    prompts = plan.prompts.prompts
    lines = [
        f"IMG-BAKEOFF plan: {len(plan.jobs)} jobs, {len(plan.checkpoints)} checkpoints, {len(prompts)} prompts "
        f"({len(plan.prompts.of_content('SFW'))} SFW, {len(plan.prompts.of_content('NSFW'))} NSFW)",
        f"plan digest: {plan.digest}",
        "",
        "checkpoints (planning seconds per image; 'assumed' means no measurement exists):",
    ]
    for c in plan.checkpoints:
        file = plan.files[c.id]
        sha = str(file["sha256"])[:12] if file else "NOT FOUND"
        lines.append(
            f"  {c.id:<20} {c.family:<10} {c.backend:<10} {c.quant:<15} {c.steps:>2} steps  T {plan.sizes[c.id]['T'][0]}x{plan.sizes[c.id]['T'][1]}"
            f"  S {plan.sizes[c.id]['S'][0]}x{plan.sizes[c.id]['S'][1]}  {c.seconds:g} s ({c.basis})  profile {plan.profile_refs[c.id] or '-'}  file {sha}"
            + (f"  [{c.role}]" if c.role != "main" else "")
        )
    lines += ["", "prompts (id, class, category, shape, spec sha256[:12], seeds):"]
    lines += [
        f"  {p.id:<4} {p.content:<5} {p.category:<34} {p.shape} {p.spec_sha256[:12]}  {', '.join(map(str, p.seeds))}"
        for p in prompts
    ]
    lines += [
        "",
        "chunks (hours include the 15% allowance except the pre-flight):",
        f"  {'chunk':<6} {'stage':<13} {'jobs':>5} {'hours':>6}  contents",
    ]
    lines += [
        f"  {c.id:<6} {c.stage:<13} {c.jobs:>5} {c.hours:>6.2f}  {c.note}" for c in plan.chunks
    ]
    lines += [
        "",
        f"pre-flight {plan.hours(PREFLIGHT):.2f} h, stage A {plan.hours(STAGE_A):.2f} h (+ optional Ideogram Quality {plan.hours(STAGE_Q):.2f} h), "
        f"stage B {plan.hours(STAGE_B):.2f} h; everything {plan.hours():.2f} h",
    ]
    lines += [f"flag: {flag}" for flag in plan.flags]
    return lines
