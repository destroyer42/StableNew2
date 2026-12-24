"""Discover WebUI models, VAEs, and other resources through the API with local file fallbacks."""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import Any

from src.api.client import SDWebUIClient
from src.api.webui_model_lists import SavedModelLists
from src.assets.picker_compatibility import PickerEvidence
from src.config.webui_root import resolve_webui_root
from src.utils.webui_resource_names import normalize_vae_config_value


class WebUIResourceType(Enum):
    MODEL = auto()
    VAE = auto()
    HYPERNET = auto()
    EMBEDDING = auto()
    UPSCALER = auto()
    STYLE = auto()
    # Add more types as needed


@dataclass
class WebUIResource:
    type: WebUIResourceType
    name: str
    display_name: str
    raw: dict[str, Any] | None = None
    picker: PickerEvidence | None = None


# What the managed Forge (Neo) reads from each model folder.
_CHECKPOINT_SUFFIXES = frozenset({".ckpt", ".safetensors", ".gguf"})
_VAE_SUFFIXES = frozenset({".ckpt", ".pt", ".pth", ".bin", ".safetensors", ".sft", ".gguf"})
_UPSCALER_SUFFIXES = frozenset({".pt", ".pth", ".safetensors"})

# Bounds on one folder walk, far above any real model library.
_MAX_DEPTH = 8
_MAX_FOLDERS = 2000
_MAX_FILES = 20000

# Marks "no client argument supplied" so an explicit ``client=None`` can mean filesystem-only.
DEFAULT_CLIENT: Any = object()


class WebUIResourceService:
    """WebUI resource discovery: API first, filesystem fallback.

    Omitting ``client`` builds a default ``SDWebUIClient`` (API-first). Passing
    ``client=None`` explicitly selects filesystem-only discovery: no client is created and
    no WebUI request is ever made.
    """

    def __init__(
        self,
        client: SDWebUIClient | None = DEFAULT_CLIENT,
        webui_root: str | None = None,
        *,
        saved_lists_path: Path | None = None,
    ):
        self.client = SDWebUIClient() if client is DEFAULT_CLIENT else client
        resolved = resolve_webui_root(webui_root)
        self.root_path = resolved if resolved is not None else Path("stable-diffusion-webui")
        self.webui_root = str(self.root_path)
        self.saved_lists = SavedModelLists(saved_lists_path, self.root_path)
        #: True while the model list shown did not come from a live Forge/A1111 answer.
        self.models_from_saved_copy = False

    def list_models(self) -> list[WebUIResource]:
        # Filesystem-only mode (explicit client=None): never touch a client
        if self.client is None:
            return self._models_on_disk()
        # Try API first
        try:
            api_models = self.client.get_models()
            if api_models:
                resources = [
                    WebUIResource(
                        type=WebUIResourceType.MODEL,
                        name=m.get("model_name", m.get("title", "")),
                        display_name=m.get("title", m.get("model_name", "")),
                        raw=m,
                    )
                    for m in api_models
                ]
                self._remember("models", resources)
                self.models_from_saved_copy = False
                return resources
        except Exception:
            pass
        return self.offline_models()

    def offline_models(self) -> list[WebUIResource]:
        """The checkpoints to offer without a backend: its last answer (files still there), else the folder."""

        saved = self._saved(WebUIResourceType.MODEL, "models")
        resources = _with_new_files(saved, self._models_on_disk())
        self.models_from_saved_copy = bool(resources)
        return resources

    def _models_on_disk(self) -> list[WebUIResource]:
        """The checkpoints in the folder and its subfolders, named as Forge names them."""

        model_dir = self.root_path / "models" / "Stable-diffusion"
        resources: list[WebUIResource] = []
        for file in _model_files(model_dir, _CHECKPOINT_SUFFIXES):
            if file.name.endswith((".vae.ckpt", ".vae.safetensors")):  # Forge lists these as VAEs
                continue
            name = display_name = file.stem
            parts = file.relative_to(model_dir).parts
            if len(parts) > 1:
                # Forge's ``model_name`` and title for ``sub/file.safetensors``: ``sub_file`` and the relative path.
                name = os.path.splitext("_".join(parts))[0]
                display_name = os.path.join(*parts)
            resources.append(
                WebUIResource(
                    type=WebUIResourceType.MODEL,
                    name=name,
                    display_name=display_name,
                    raw={"path": str(file)},
                )
            )
        return resources

    def _remember(self, key: str, resources: list[WebUIResource]) -> None:
        self.saved_lists.save(
            key,
            [
                {
                    "name": item.name,
                    "display_name": item.display_name,
                    "filename": str((item.raw or {}).get("filename") or ""),
                }
                for item in resources
            ],
        )

    def _saved(self, kind: WebUIResourceType, key: str) -> list[WebUIResource]:
        return [
            WebUIResource(
                type=kind,
                name=item["name"],
                display_name=item.get("display_name") or item["name"],
                raw={"filename": item["filename"]},
            )
            for item in self.saved_lists.files(key)
        ]

    def list_vaes(self) -> list[WebUIResource]:
        try:
            api_vaes = self.client.get_vae_models() if self.client is not None else None
            if api_vaes:
                resources: list[WebUIResource] = []
                for item in api_vaes:
                    name = normalize_vae_config_value(item.get("model_name", item.get("title", "")))
                    if not name:
                        continue
                    resources.append(
                        WebUIResource(
                            type=WebUIResourceType.VAE,
                            name=name,
                            display_name=name,
                            raw=item,
                        )
                    )
                self._remember("vaes", resources)
                return resources
        except Exception:
            pass
        return self.offline_vaes()

    def offline_vaes(self) -> list[WebUIResource]:
        """The VAEs to offer without a backend: its last answer (files still there) and files added since."""

        saved = self._saved(WebUIResourceType.VAE, "vaes") if self.client is not None else []
        # Forge names a VAE by its bare file name at any depth, and also takes ``*.vae.*`` beside the checkpoints.
        files = [
            file
            for file in _model_files(
                self.root_path / "models" / "Stable-diffusion", _VAE_SUFFIXES, hidden=False
            )
            if file.stem.endswith(".vae")
        ]
        files += _model_files(self.root_path / "models" / "VAE", _VAE_SUFFIXES, hidden=False)
        resources: dict[str, WebUIResource] = {}
        for file in files:
            name = normalize_vae_config_value(file.name)
            resources[name] = WebUIResource(
                type=WebUIResourceType.VAE,
                name=name,
                display_name=name,
                raw={"path": str(file)},
            )
        return _with_new_files(saved, list(resources.values()))

    def list_hypernetworks(self) -> list[WebUIResource]:
        try:
            api_hypernets = self.client.get_hypernetworks() if self.client is not None else None
            if api_hypernets:
                return [
                    WebUIResource(
                        type=WebUIResourceType.HYPERNET,
                        name=h.get("name", ""),
                        display_name=h.get("name", ""),
                        raw=h,
                    )
                    for h in api_hypernets
                ]
        except Exception:
            pass
        return self.offline_hypernetworks()

    def offline_hypernetworks(self) -> list[WebUIResource]:
        hyper_dir = self.root_path / "models" / "hypernetworks"
        resources = []
        for file in hyper_dir.glob("*"):
            if file.is_file():
                name = file.stem
                resources.append(
                    WebUIResource(
                        type=WebUIResourceType.HYPERNET,
                        name=name,
                        display_name=name,
                        raw={"path": str(file)},
                    )
                )
        return resources

    def list_embeddings(self) -> list[WebUIResource]:
        # No API endpoint in SDWebUIClient, fallback to filesystem only
        emb_dir = self.root_path / "embeddings"
        resources = []
        for file in emb_dir.glob("*"):
            if file.is_file():
                name = file.stem
                resources.append(
                    WebUIResource(
                        type=WebUIResourceType.EMBEDDING,
                        name=name,
                        display_name=name,
                        raw={"path": str(file)},
                    )
                )
        return resources

    def list_upscalers(self) -> list[WebUIResource]:
        try:
            api_upscalers = self.client.get_upscalers() if self.client is not None else None
            if api_upscalers:
                resources = [
                    WebUIResource(
                        type=WebUIResourceType.UPSCALER,
                        name=u.get("name", ""),
                        display_name=u.get("name", ""),
                        raw=u,
                    )
                    for u in api_upscalers
                ]
                self.saved_lists.save("upscalers", [item.name for item in resources if item.name])
                return resources
        except Exception:
            pass
        return self.offline_upscalers()

    def offline_upscalers(self) -> list[WebUIResource]:
        """The backend's last list (it names the built-in upscalers too) and files added since."""

        saved = [
            WebUIResource(WebUIResourceType.UPSCALER, name, name, raw={"saved_copy": True})
            for name in self.saved_lists.names("upscalers")
        ]
        # The managed Forge reads upscaler files from this one folder and its subfolders, named by file stem.
        resources: dict[str, WebUIResource] = {}
        for file in _model_files(self.root_path / "models" / "ESRGAN", _UPSCALER_SUFFIXES):
            resources.setdefault(
                file.stem,
                WebUIResource(
                    type=WebUIResourceType.UPSCALER,
                    name=file.stem,
                    display_name=file.stem,
                    raw={"path": str(file)},
                ),
            )
        return _with_new_files(saved, list(resources.values()))


def _model_files(folder: Path, suffixes: frozenset[str], *, hidden: bool = True) -> Iterator[Path]:
    """Model files in ``folder`` and below, shallowest first; ``hidden=False`` skips dot names.

    Folder links are followed, but never back into a folder already on the way down. A single file linked
    to somewhere outside the folder is left out. Nothing is opened.
    """

    top = os.path.realpath(folder)
    pending: list[tuple[str, tuple[str, ...]]] = [(os.fspath(folder), (top,))]
    files = 0
    for current, chain in pending:  # grows while it is read: breadth first
        try:
            with os.scandir(current) as scan:
                entries = sorted(scan, key=lambda entry: entry.name.casefold())
        except OSError:
            continue
        for entry in entries:
            if not hidden and entry.name.startswith("."):
                continue
            try:
                if entry.is_dir():
                    real = os.path.realpath(entry.path)
                    fits = len(chain) <= _MAX_DEPTH and len(pending) < _MAX_FOLDERS
                    if fits and real not in chain:
                        pending.append((entry.path, (*chain, real)))
                    continue
                if os.path.splitext(entry.name)[1].lower() not in suffixes or not entry.is_file():
                    continue
                if entry.is_symlink():
                    target = Path(os.path.realpath(entry.path))
                    if not (target.is_relative_to(top) or target.is_relative_to(chain[-1])):
                        continue
            except OSError:
                continue
            yield Path(entry.path)
            files += 1
            if files >= _MAX_FILES:
                return


def _with_new_files(
    saved: list[WebUIResource], on_disk: list[WebUIResource]
) -> list[WebUIResource]:
    """The saved list plus files that were added after the backend last answered."""

    known = {_file_key((item.raw or {}).get("filename")) for item in saved}
    names = {item.name for item in saved}
    return saved + [
        item
        for item in on_disk
        if item.name not in names and _file_key((item.raw or {}).get("path")) not in known
    ]


def _file_key(filename: object) -> str:
    return os.path.normcase(os.path.normpath(str(filename or "")))


__all__ = ["WebUIResourceType", "WebUIResource", "WebUIResourceService"]
