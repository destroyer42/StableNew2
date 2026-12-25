"""MODEL-AUDIT: per-model list of the files every offered image and video model needs, present or not (read-only).

``src/services/model_file_health.py`` answers "which models have a missing file" for the Models list and checks
presence only. This tool answers the longer question: for each model StableNew offers, which checkpoint or diffusion
file, VAE, text encoder(s), CLIP vision and pinned LoRAs does it use, and is each present, missing, the wrong size or
(with ``--hash``) the wrong SHA-256, and in which search roots was it looked for.

Read-only and offline: it reads settings and ``extra_model_paths.yaml`` (never executes ComfyUI or Forge, never makes a
request, never moves, writes or downloads a model file). Sizes always; SHA-256 only with ``--hash`` (streams every pinned
file once, multi-GB each, so it is off by default).

    python -m tools.diagnostics.model_file_audit [--webui-root DIR] [--out-dir DIR] [--hash]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

PRESENT, MISSING = "present", "missing"
SIZE_MISMATCH, HASH_MISMATCH, HASH_OK = "size-mismatch", "hash-mismatch", "hash-ok"
NOT_CHECKED = "not-checked"
#: Statuses that mean "the file the profile pins is usable as found".
GOOD = frozenset({PRESENT, HASH_OK})

_HASH_CHUNK = 8 * 1024 * 1024
#: Role by the stock ComfyUI loader node a video workflow declares (``version_hint``).
_LOADER_ROLES = {
    "UNETLoader": "diffusion model",
    "CheckpointLoaderSimple": "checkpoint",
    "CLIPLoader": "text encoder",
    "DualCLIPLoader": "text encoder",
    "VAELoader": "vae",
    "LoraLoaderModelOnly": "lora",
    "CLIPVisionLoader": "clip vision",
    "LatentUpscaleModelLoader": "latent upscaler",
}


@dataclass(frozen=True)
class Need:
    """One file a model uses, where it is looked for and what pins it (``size``/``sha256`` ``None`` when none)."""

    kind: str  # "image" or "video"
    model: str
    role: str
    filename: str
    #: ``("forge", "<models subfolder>")``, ``("comfy", "<comfy kind>")`` or ``("hf", "<snapshot subfolder>")``.
    place: tuple[str, str]
    size: int | None = None
    sha256: str | None = None
    #: Where the file must be found when it is not a plain file name (an HF snapshot directory).
    base: str = ""


@dataclass
class Finding:
    need: Need
    status: str
    path: str = ""
    note: str = ""
    roots: tuple[str, ...] = ()


@dataclass
class AuditResult:
    findings: list[Finding] = field(default_factory=list)
    #: Notes about things that could not be looked at (never reported as missing).
    unchecked: list[str] = field(default_factory=list)
    #: The checkpoint picker's own view of the files in the WebUI checkpoint folder.
    pickers: list[dict[str, Any]] = field(default_factory=list)
    roots: dict[str, list[str]] = field(default_factory=dict)

    def models(self) -> list[tuple[str, str]]:
        return list(dict.fromkeys((f.need.kind, f.need.model) for f in self.findings))


# ----------------------------------------------------------------------------------------------------------- needs


def _asset(kind: str, model: str, role: str, asset: Any, place: tuple[str, str]) -> Need:
    return Need(
        kind, model, role, asset.filename, place, int(asset.size) or None, asset.sha256 or None
    )


def forge_needs() -> list[Need]:
    """The pinned files of the exact Forge profiles (Klein 4B, Z-Image FP8 and full precision, FLUX.1 modules)."""

    from src.image_backends.forge_flux1_profile import (
        FLUX1_DEV_PROFILE_V1,
        FLUX1_SCHNELL_PROFILE_V1,
    )
    from src.image_backends.forge_klein_profile import latest_klein_profile
    from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILES

    needs: list[Need] = []
    klein = latest_klein_profile()
    name = f"{klein.display_name} v{klein.version}"
    needs.append(
        _asset(
            "image",
            name,
            "diffusion model",
            klein.transformer,
            ("forge", klein.transformer.models_subdir),
        )
    )
    for role, asset in (("text encoder", klein.text_encoder), ("vae", klein.vae)):
        needs.append(_asset("image", name, role, asset, ("forge", asset.models_subdir)))
    latest_by_file: dict[str, Any] = {}
    for profile in ZIMAGE_PROFILES:  # the last version listed for a transformer file is the latest
        latest_by_file[profile.transformer.filename] = profile
    for profile in latest_by_file.values():
        name = f"{profile.display_name} v{profile.version}"
        needs.append(
            _asset(
                "image",
                name,
                "diffusion model",
                profile.transformer,
                ("forge", profile.transformer.models_subdir),
            )
        )
        for role, asset in (("text encoder", profile.text_encoder), ("vae", profile.vae)):
            needs.append(_asset("image", name, role, asset, ("forge", asset.models_subdir)))
        for lora in profile.loras:
            needs.append(
                _asset("image", name, "lora (pinned)", lora, ("forge", lora.models_subdir))
            )
    for flux in (FLUX1_DEV_PROFILE_V1, FLUX1_SCHNELL_PROFILE_V1):
        name = f"{flux.display_name} {flux.transformer_variant}"
        # The transformer is admitted by structure; no file name is pinned, so only the modules are needs.
        for role, asset in (
            ("text encoder (CLIP-L)", flux.clip_l),
            ("text encoder (T5-XXL)", flux.t5xxl),
            ("vae", flux.vae),
        ):
            needs.append(_asset("image", name, role, asset, ("forge", asset.models_subdir)))
    return needs


def qwen_needs() -> list[Need]:
    from src.image_backends.comfy_qwen_image_profile import (
        QWEN_IMAGE_20B_FP8_PROFILE_V1,
        QWEN_IMAGE_LIGHTNING_8_STEP,
        QWEN_IMAGE_PROFILES,
    )

    needs: list[Need] = []
    for profile in (*QWEN_IMAGE_PROFILES, QWEN_IMAGE_20B_FP8_PROFILE_V1):
        name = profile.display_name
        for role, asset in (
            ("diffusion model", profile.diffusion_model),
            ("text encoder", profile.text_encoder),
            ("vae", profile.vae),
        ):
            if profile.structural_transformer and role in ("diffusion model", "vae"):
                # Any file with the 20B layout, and a renamed VAE with the pinned bytes, are accepted by the app;
                # ``qwen_structural_findings`` resolves both the way the picker does.
                continue
            needs.append(_asset("image", name, role, asset, ("comfy", asset.folder)))
    step_lora = QWEN_IMAGE_LIGHTNING_8_STEP.lora
    needs.append(
        _asset("image", name, "8-step LoRA", step_lora, ("comfy", step_lora.folder))
    )  # the 20B profile, last in the loop
    return needs


def ideogram_needs() -> list[Need]:
    from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_LATEST as profile

    name = f"{profile.display_name} (snapshot {profile.revision[:8]})"
    return [
        Need(
            "image",
            name,
            _ideogram_role(component.subfolder),
            component.filename,
            ("hf", component.subfolder),
        )
        for component in profile.components
    ]


def _ideogram_role(subfolder: str) -> str:
    lowered = subfolder.lower()
    for key, role in (
        ("vae", "vae"),
        ("text_encoder", "text encoder"),
        ("transformer", "diffusion model"),
    ):
        if key in lowered:
            return role
    return f"component ({subfolder or 'root'})"


def video_needs(specs: Iterable[Any]) -> list[Need]:
    """Every required model file of the newest offered version of each ComfyUI video workflow."""

    from src.services.model_file_health import LOADER_FOLDERS

    needs: list[Need] = []
    for spec in specs:
        model = f"{spec.display_name} {spec.workflow_version}"
        pinned = _pinned_files(spec)
        for dependency in spec.dependency_specs:
            if dependency.dependency_kind != "model_file" or not dependency.required:
                continue
            loader = str(dependency.version_hint).partition(".")[0]
            folder = LOADER_FOLDERS.get(loader, "")
            pin = pinned.get(dependency.locator, {})
            needs.append(
                Need(
                    "video",
                    model,
                    _LOADER_ROLES.get(loader, "model file"),
                    dependency.locator,
                    ("comfy", folder),
                    int(pin["size"]) if pin.get("size") else None,
                    str(pin["sha256"]) if pin.get("sha256") else None,
                )
            )
    return needs


def _pinned_files(spec: Any) -> dict[str, Mapping[str, Any]]:
    policy = (getattr(spec, "backend_defaults", None) or {}).get("asset_integrity") or {}
    pinned: dict[str, Mapping[str, Any]] = {}
    for source in (policy, *(policy.get("additional_sources") or ())):
        pinned.update(source.get("files") or {})
    return pinned


# --------------------------------------------------------------------------------------------------------- checking


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(_HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def check_need(
    need: Need,
    roots: Sequence[Path],
    *,
    verify_hash: bool = False,
    hasher: Callable[[Path], str] = sha256_of,
) -> Finding:
    """Look for ``need`` under ``roots``. The first copy that is the right size wins; wrong ones are named."""

    names = tuple(str(root) for root in roots)
    candidates = [root / need.filename for root in roots]
    found = list(dict.fromkeys(path for path in candidates if _is_file(path)))
    if not found:
        return Finding(need, MISSING, roots=names)
    notes: list[str] = []
    for path in found:
        try:
            size = path.stat().st_size
        except OSError as exc:
            notes.append(f"{path}: unreadable ({exc})")
            continue
        if need.size is not None and size != need.size:
            notes.append(f"{path}: {size:,} bytes, pinned {need.size:,}")
            continue
        if size <= 0:
            notes.append(f"{path}: empty file")
            continue
        if verify_hash and need.sha256:
            try:
                digest = hasher(path)
            except OSError as exc:
                notes.append(f"{path}: unreadable ({exc})")
                continue
            if digest != need.sha256:
                notes.append(
                    f"{path}: SHA-256 {digest[:12]}... differs from pinned {need.sha256[:12]}..."
                )
                return Finding(need, HASH_MISMATCH, str(path), "; ".join(notes), names)
            return Finding(need, HASH_OK, str(path), "", names)
        return Finding(
            need, PRESENT, str(path), "" if need.size is not None else "no size pin", names
        )
    return Finding(need, SIZE_MISMATCH, str(found[0]), "; ".join(notes), names)


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


# -------------------------------------------------------------------------------------------------------- sources


def comfy_roots() -> dict[str, list[Path]]:
    """The managed ComfyUI's model folders as it would search them (reads settings and the yaml; starts nothing)."""

    from src.image_backends.comfy_image_readiness import comfy_model_folders

    return comfy_model_folders(
        extra_kinds=("loras", "clip_vision", "latent_upscale_models", "checkpoints"),
        use_registered_launcher=False,
    )


def checkpoint_pickers(webui_root: Path) -> list[dict[str, Any]]:
    """What the checkpoint picker would say about each file in the WebUI checkpoint folder (header reads only)."""

    from src.api.webui_resource_service import WebUIResourceService
    from src.api.webui_resources import WebUIResource, WebUIResourceType
    from src.assets.flux_variant import classify_flux_variant

    folder = webui_root / "models" / "Stable-diffusion"
    if not folder.is_dir():
        return []
    resources = [
        WebUIResource(
            type=WebUIResourceType.MODEL,
            name=path.stem,
            display_name=path.stem,
            raw={"path": str(path)},
        )
        for path in sorted(folder.iterdir(), key=lambda p: p.name.casefold())
        if path.is_file() and path.suffix.lower() in {".safetensors", ".ckpt", ".gguf"}
    ]
    service = WebUIResourceService(client=None, webui_root=str(webui_root))
    from src.assets.hidden_checkpoints import hidden_reason, load_hidden

    hidden = load_hidden()
    rows: list[dict[str, Any]] = []
    for entry in service._classify_pickers(lambda: resources, vae=False):  # noqa: SLF001 - the picker's own classifier
        evidence = entry.picker
        component = getattr(evidence, "component", None)
        flux = classify_flux_variant(component)
        rows.append(
            {
                "name": entry.name,
                "file": Path((entry.raw or {}).get("path", "")).name,
                "family": getattr(evidence, "family", None),
                "architecture": getattr(component, "architecture", ""),
                "role": getattr(component, "role", ""),
                #: ``(layout class, bundled)`` of a FLUX transformer from the file's own header, else ``None``.
                "variant": (flux.variant, flux.bundled) if flux is not None else None,
                #: What a recognised-nothing transformer says it is in its own metadata (e.g. ``f3-image-small``).
                "declared": str(component.fact("declared_architecture") or "") if component else "",
                "excluded": bool(getattr(evidence, "excluded", False)),
                #: Why the picker hides it by default (the recorded never-worked list), else "".
                "hidden": hidden_reason(entry, hidden),
                "block": ""
                if getattr(evidence, "warning", False)
                else str(getattr(evidence, "refusal", "") or ""),
                "warning": str(getattr(evidence, "refusal", "") or "")
                if getattr(evidence, "warning", False)
                else "",
            }
        )
    return rows


def qwen_structural_findings(
    pickers: Sequence[dict[str, Any]], comfy: Mapping[str, Sequence[Path]]
) -> list[Finding]:
    """Qwen-Image 20B FP8 is admitted by file layout: judge each such checkpoint the way the picker does."""

    from src.image_backends.comfy_image_readiness import check_installation
    from src.image_backends.comfy_qwen_image_profile import QWEN_IMAGE_20B_FP8_PROFILE_V1 as profile

    findings: list[Finding] = []
    for row in pickers:
        if row.get("architecture") != "qwen_image_dit":
            continue
        model = f"{profile.display_name} / {row['file']}"
        status = check_installation(profile, folders=dict(comfy), model_name=row["name"])
        problems = list(status.problems)
        diffusion_problems = [p for p in problems if "diffusion_models" in p or "layout" in p]
        diffusion_roots = tuple(str(root) for root in comfy.get("diffusion_models", ()))
        need = Need("image", model, "diffusion model", row["file"], ("comfy", "diffusion_models"))
        findings.append(
            Finding(
                need,
                MISSING if diffusion_problems else PRESENT,
                "",
                "; ".join(diffusion_problems),
                diffusion_roots,
            )
            if diffusion_problems
            else Finding(need, PRESENT, next(iter(status.paths.values()), ""), "", diffusion_roots)
        )
        vae_name = status.loader_names.get("vae") or profile.vae.filename
        vae_path = status.paths.get(vae_name, "")
        vae_need = Need(
            "image", model, "vae", vae_name, ("comfy", "vae"), profile.vae.size, profile.vae.sha256
        )
        vae_problems = [p for p in problems if vae_name in p or "VAE" in p or "vae" in p.lower()]
        findings.append(
            Finding(
                vae_need,
                PRESENT,
                vae_path,
                "renamed copy with the pinned bytes" if vae_name != profile.vae.filename else "",
                (),
            )
            if vae_path
            else Finding(
                vae_need,
                MISSING,
                "",
                "; ".join(vae_problems),
                tuple(str(r) for r in comfy.get("vae", ())),
            )
        )
        encoder = profile.text_encoder
        encoder_need = Need(
            "image",
            model,
            "text encoder",
            encoder.filename,
            ("comfy", "text_encoders"),
            encoder.size,
            encoder.sha256,
        )
        findings.append(check_need(encoder_need, list(comfy.get("text_encoders", ()))))
    return findings


def svd_findings() -> list[Finding]:
    """Native Stable Video Diffusion models: complete snapshots in the Hugging Face cache (never downloaded here)."""

    from src.video.svd_models import (
        get_supported_svd_models,
        is_svd_model_cached,
        resolve_svd_cache_dir,
    )

    root = str(resolve_svd_cache_dir())
    findings: list[Finding] = []
    for model_id, spec in get_supported_svd_models().items():
        need = Need(
            "video", f"{spec.display_name} (native SVD)", "diffusers snapshot", model_id, ("hf", "")
        )
        cached = is_svd_model_cached(model_id)
        findings.append(
            Finding(
                need,
                PRESENT if cached else MISSING,
                "" if not cached else root,
                ""
                if cached
                else "offered in the Make Video list, but not in the local cache (downloaded on first use)",
                (root,),
            )
        )
    return findings


def audit(
    *,
    webui_root: Path | None,
    comfy: Mapping[str, Sequence[Path]] | None,
    hf_cache: Path | None,
    video_specs: Sequence[Any] = (),
    verify_hash: bool = False,
    pickers: Sequence[dict[str, Any]] = (),
    needs_override: Sequence[Need] | None = None,
) -> AuditResult:
    result = AuditResult(pickers=list(pickers))
    if webui_root is not None:
        result.roots["forge/webui models"] = [str(webui_root / "models")]
    for kind, roots in (comfy or {}).items():
        result.roots[f"comfy/{kind}"] = [str(root) for root in roots]
    if hf_cache is not None:
        result.roots["huggingface hub"] = [str(hf_cache)]

    needs = (
        list(needs_override)
        if needs_override is not None
        else [*forge_needs(), *qwen_needs(), *ideogram_needs(), *video_needs(video_specs)]
    )
    for need in needs:
        roots = _roots_for(need, webui_root, comfy, hf_cache)
        if roots is None:
            result.unchecked.append(
                f"{need.model}: {need.filename}: {need.place[0]} search roots are not known."
            )
            result.findings.append(Finding(need, NOT_CHECKED, note="search roots unknown"))
            continue
        result.findings.append(check_need(need, roots, verify_hash=verify_hash))
    if needs_override is None:
        if comfy is not None:
            result.findings.extend(qwen_structural_findings(pickers, comfy))
        result.findings.extend(svd_findings())
    return result


def _roots_for(
    need: Need,
    webui_root: Path | None,
    comfy: Mapping[str, Sequence[Path]] | None,
    hf_cache: Path | None,
) -> list[Path] | None:
    system, place = need.place
    if system == "forge":
        return None if webui_root is None else [webui_root / "models" / place]
    if system == "comfy":
        if comfy is None or place not in comfy:
            return None
        return list(comfy[place])
    if system == "hf":
        if hf_cache is None:
            return None
        from src.image_backends.diffusers_ideogram4_profile import (
            IDEOGRAM4_PROFILE_LATEST as profile,
        )
        from src.image_backends.diffusers_readiness import snapshot_dir

        base = snapshot_dir(profile, hf_cache)
        return [base / place if place else base]
    return None


# -------------------------------------------------------------------------------------------------------- reports


def per_model(result: AuditResult) -> list[dict[str, Any]]:
    rows = []
    for kind, model in result.models():
        mine = [f for f in result.findings if f.need.kind == kind and f.need.model == model]
        bad = [f for f in mine if f.status not in GOOD]
        rows.append(
            {
                "kind": kind,
                "model": model,
                "verdict": "complete" if not bad else "INCOMPLETE",
                "files": [
                    {
                        "role": f.need.role,
                        "file": f"{f.need.place[1]}/{f.need.filename}"
                        if f.need.place[0] == "hf" and f.need.place[1]
                        else f.need.filename,
                        "status": f.status,
                        "path": f.path,
                        "note": f.note,
                        "pinned_size": f.need.size,
                    }
                    for f in mine
                ],
            }
        )
    return rows


def markdown(result: AuditResult) -> str:
    lines = ["# Model file audit (read-only)", ""]
    lines += ["## Search roots", ""]
    for name, roots in result.roots.items():
        lines.append(f"- {name}: " + "; ".join(f"`{root}`" for root in roots))
    for kind, title in (("image", "Image models"), ("video", "Video workflows")):
        lines += [
            "",
            f"## {title}",
            "",
            "| Model | Role | File | Status | Found at / note |",
            "|---|---|---|---|---|",
        ]
        for row in per_model(result):
            if row["kind"] != kind:
                continue
            for item in row["files"]:
                where = item["path"] or ""
                if item["note"]:
                    where = f"{where} ({item['note']})" if where else item["note"]
                lines.append(
                    f"| {row['model']} | {item['role']} | `{item['file']}` | {item['status']} | {where} |"
                )
    if result.pickers:
        lines += ["", "## Checkpoint picker view of the WebUI checkpoint folder", ""]
        lines += ["| File | Family | Role | Picker says |", "|---|---|---|---|"]
        for p in result.pickers:
            says = p["block"] or p["warning"] or "listed"
            if p["excluded"]:
                says = "excluded from the picker"
            elif p.get("hidden"):
                says = f"hidden by default ({p['hidden']})"
            lines.append(f"| `{p['file']}` | {p['family'] or '-'} | {p['role']} | {says[:140]} |")
    if result.unchecked:
        lines += ["", "## Not checked", ""] + [f"- {note}" for note in result.unchecked]
    return "\n".join(lines) + "\n"


def to_json(result: AuditResult) -> dict[str, Any]:
    return {
        "roots": result.roots,
        "models": per_model(result),
        "pickers": result.pickers,
        "unchecked": result.unchecked,
        "findings": [
            {
                **asdict(f.need),
                "status": f.status,
                "path": f.path,
                "note": f.note,
                "roots": list(f.roots),
            }
            for f in result.findings
        ],
    }


# ---------------------------------------------------------------------------------------------- command line


def _video_specs() -> list[Any]:
    from src.video.workflow_registry import (
        build_default_workflow_registry,
        latest_spec_per_workflow,
    )

    return list(
        latest_spec_per_workflow(
            list(build_default_workflow_registry().list_offerable_specs("comfy"))
        )
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--webui-root", default="", help="WebUI/Forge folder (default: the saved webui_workdir)"
    )
    parser.add_argument("--out-dir", default="", help="write model_file_audit.md and .json here")
    parser.add_argument(
        "--hash",
        action="store_true",
        help="also stream SHA-256 of every pinned file (slow, multi-GB)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    webui_root: Path | None = Path(args.webui_root) if args.webui_root else None
    if webui_root is None:
        from src.utils.config import ConfigManager

        saved = str(ConfigManager().load_settings().get("webui_workdir") or "").strip()
        webui_root = Path(saved) if saved else None
    if webui_root is not None and not (webui_root / "models").is_dir():
        webui_root = None
    try:
        comfy: dict[str, list[Path]] | None = comfy_roots()
    except (OSError, ValueError) as exc:
        print(f"ComfyUI model folders unavailable: {exc}", file=sys.stderr)
        comfy = None
    from src.image_backends.diffusers_readiness import hf_hub_cache_dir

    pickers = checkpoint_pickers(webui_root) if webui_root is not None else []
    result = audit(
        webui_root=webui_root,
        comfy=comfy,
        hf_cache=hf_hub_cache_dir(),
        video_specs=_video_specs(),
        verify_hash=args.hash,
        pickers=pickers,
    )
    text = markdown(result)
    if args.out_dir:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "model_file_audit.md").write_text(text, encoding="utf-8")
        (out / "model_file_audit.json").write_text(
            json.dumps(to_json(result), indent=2), encoding="utf-8"
        )
    print(text)
    return (
        1 if any(f.status not in GOOD and f.status != NOT_CHECKED for f in result.findings) else 0
    )


if __name__ == "__main__":
    sys.exit(main())
