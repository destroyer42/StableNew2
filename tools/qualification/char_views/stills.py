"""Part 1: candidate stills (Klein 4B edit) and their one sitting.

    python -m tools.qualification.char_views.stills --dry-run
    python -m tools.qualification.char_views.stills --run        # GPU: the caller pauses and resumes the app queue
    python -m tools.qualification.char_views.stills --build-sitting [--register]

``--run`` starts its own managed ComfyUI on its own port and stops only that one. Every picture is an edit of the pinned
reference itself, never of an earlier edit. Copied in shape from the LORA-ID-02 runner.
"""

from __future__ import annotations

import argparse
import json
import shutil
import socket
import sys
import time
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from tools.qualification.char_views import plan as plan_mod

WORK = Path.home() / "qual" / "char-views-test"
TASK_ID = "char-views-stills"
PORT = 8198


def graph_for(plan: Mapping[str, Any], still: plan_mod.Still, image: str) -> dict[str, Any]:
    """Klein 4B single-reference edit (the LORA-ID-02 recipe)."""

    k, models = plan["stills"]["klein"], plan["stills"]["models"]
    width, height = plan["stills"]["views"][still.view]["size"]

    def node(class_type: str, **inputs: Any) -> dict[str, Any]:
        return {"class_type": class_type, "inputs": inputs}

    return {
        "1": node("UNETLoader", unet_name=models["unet"], weight_dtype="default"),
        "2": node("CLIPLoader", clip_name=models["clip"], type="flux2"),
        "3": node("VAELoader", vae_name=models["vae"]),
        "4": node("CLIPTextEncode", text=plan_mod.still_prompt(plan, still), clip=["2", 0]),
        "10": node("LoadImage", image=image),
        "20": node("VAEEncode", pixels=["10", 0], vae=["3", 0]),
        "30": node("ReferenceLatent", conditioning=["4", 0], latent=["20", 0]),
        "40": node("BasicGuider", model=["1", 0], conditioning=["30", 0]),
        "41": node("KSamplerSelect", sampler_name=k["sampler"]),
        "42": node(
            "BasicScheduler",
            model=["1", 0],
            scheduler=k["scheduler"],
            steps=k["steps"],
            denoise=1.0,
        ),
        "43": node("EmptyFlux2LatentImage", width=width, height=height, batch_size=1),
        "44": node("RandomNoise", noise_seed=still.seed),
        "45": node(
            "SamplerCustomAdvanced",
            noise=["44", 0],
            guider=["40", 0],
            sampler=["41", 0],
            sigmas=["42", 0],
            latent_image=["43", 0],
        ),
        "50": node("VAEDecode", samples=["45", 0], vae=["3", 0]),
        "60": node("SaveImage", images=["50", 0], filename_prefix=still.key),
    }


def references(plan: Mapping[str, Any]) -> dict[str, Path]:
    return {
        name: plan_mod.pinned(c["reference"], c["reference_sha256"])
        for name, c in plan["characters"].items()
    }


def face_crop(plan: Mapping[str, Any], name: str, target: Path) -> Path:
    """Only the face of the reference goes into a sitting, without metadata."""

    character = plan["characters"][name]
    source = plan_mod.pinned(character["reference"], character["reference_sha256"])
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as image:
        image.convert("RGB").crop(tuple(character["face_box"])).save(target, format="PNG")
    return target


def generate(plan: Mapping[str, Any], work: Path) -> int:
    from src.video.comfy_api_client import ComfyApiClient
    from src.video.comfy_process_manager import ComfyProcessConfig, ComfyProcessManager
    from src.video.managed_comfy_runtime import detect_managed_comfy, load_managed_comfy_contract

    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:
            raise plan_mod.Refused(f"something already listens on port {PORT}")
    pictures = references(plan)
    contract = load_managed_comfy_contract()
    live = detect_managed_comfy(contract, port=PORT)
    runtime = work / "comfy_runtime"
    for folder in contract.runtime_folders:
        (runtime / folder).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(
        live.runtime_dir / contract.extra_model_paths_file,
        runtime / contract.extra_model_paths_file,
    )
    found = detect_managed_comfy(contract, port=PORT, runtime_dir=runtime)
    if not found.command:
        raise plan_mod.Refused("the managed ComfyUI is not ready: " + "; ".join(found.problems))
    manager = ComfyProcessManager(
        ComfyProcessConfig(
            command=list(found.command),
            working_dir=found.workdir,
            base_url=found.base_url,
            startup_timeout_seconds=300.0,
            log_path=runtime / "comfy.log",
        )
    )
    out, inputs = work / "stills", work / "inputs"
    out.mkdir(parents=True, exist_ok=True)
    inputs.mkdir(parents=True, exist_ok=True)
    failed = 0
    try:
        if not manager.ensure_running():
            raise plan_mod.Refused("the managed ComfyUI did not become ready")
        print(f"ComfyUI up, pid {manager.pid}", flush=True)
        client = ComfyApiClient(base_url=str(found.base_url), direct=True)
        for name, path in pictures.items():
            copy = inputs / f"char_views_{name}.png"
            shutil.copyfile(path, copy)
            client.upload_image(copy, overwrite=True)
        for still in plan_mod.stills_of(plan):
            target = out / f"{still.key}.png"
            if target.exists():
                continue
            graph = graph_for(plan, still, f"char_views_{still.character}.png")
            started = time.monotonic()
            reply = client.queue_prompt({"prompt": graph, "client_id": uuid.uuid4().hex})
            prompt_id = str(reply.get("prompt_id") or "")
            entry = None
            while prompt_id and entry is None and time.monotonic() - started < 600:
                entry = (client.get_history(prompt_id) or {}).get(prompt_id)
                status = (entry or {}).get("status") or {}
                if entry and not (
                    status.get("status_str") == "error"
                    or status.get("completed")
                    or entry.get("outputs")
                ):
                    entry = None
                if entry is None:
                    time.sleep(1.0)
            images = ((entry or {}).get("outputs") or {}).get("60", {}).get("images")
            if not images:
                print(f"{still.key}: FAILED {str((entry or {}).get('status'))[:600]}", flush=True)
                failed += 1
                break
            saved = images[0]
            client.download_view(
                saved["filename"],
                target,
                subfolder=saved.get("subfolder", ""),
                file_type=saved.get("type", "output"),
            )
            print(f"{still.key}: {time.monotonic() - started:.1f} s", flush=True)
    finally:
        manager.stop()
    return 1 if failed else 0


def build_sitting(plan: Mapping[str, Any], work: Path, rejected: tuple[str, ...] = ()) -> Path:
    """One sitting of the candidates; which seed an item is stays in ``<task>.key.json`` outside the sitting folder."""

    from src.video.video_eval_rating_task import SCHEMA, validate_spec

    root = work / "sitting" / TASK_ID
    if root.exists():
        raise plan_mod.Refused(f"{root} exists; sittings are never rebuilt over their answers")
    stills = [s for s in plan_mod.stills_of(plan) if s.key not in rejected]
    missing = [s.key for s in stills if not (work / "stills" / f"{s.key}.png").is_file()]
    if missing:
        raise plan_mod.Refused(f"not generated: {missing}")
    order = sorted(stills, key=lambda s: (s.character, s.view, plan_mod.opaque(s.key)))
    items, key = [], {}
    for number, still in enumerate(order, start=1):
        ident = "i-" + plan_mod.opaque(still.key)[:12]
        face_crop(plan, still.character, root / "reference" / f"{ident}.png")
        result = root / "results" / f"{ident}.png"
        result.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(work / "stills" / f"{still.key}.png") as image:
            image.convert("RGB").save(result, format="PNG")
        label = plan["characters"][still.character]["label"]
        items.append(
            {
                "item_id": ident,
                "title": f"Still {number}: {label}",
                "context": f"Asked for: {plan['stills']['views'][still.view]['title']}",
                "reference": f"reference/{ident}.png",
                "clips": [{"clip_id": "A", "label": "Result", "path": f"results/{ident}.png"}],
            }
        )
        key[ident] = {
            "character": still.character,
            "view": still.view,
            "seed": still.seed,
            "key": still.key,
        }
    options = [("yes", "Yes"), ("partly", "Partly"), ("no", "No")]
    spec = {
        "schema": SCHEMA,
        "task_id": TASK_ID,
        "title": "Character views: approve a start picture",
        "kind": "scores",
        "instructions": "The face on the left is the character. For each view, say Yes only if you would let a clip start from this picture.",
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "root": str(root.resolve()),
        "criteria": [
            {
                "criterion_id": "approve",
                "label": "Is this the same person, and is this the view it says?",
                "type": "enum",
                "required": True,
                "options": [{"value": v, "label": t} for v, t in options],
            }
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{TASK_ID}.json"},
    }
    validate_spec(spec)
    (root / "answers").mkdir(parents=True, exist_ok=True)
    (root / "rating_set.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    (work / "sitting" / f"{TASK_ID}.key.json").write_text(
        json.dumps(key, indent=1), encoding="utf-8"
    )
    return root / "rating_set.json"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = p.add_mutually_exclusive_group(required=True)
    for flag in ("dry-run", "run", "build-sitting"):
        mode.add_argument(f"--{flag}", action="store_true")
    p.add_argument("--workdir", default=str(WORK))
    p.add_argument(
        "--reject", nargs="*", default=[], help="still keys left out after looking at them"
    )
    p.add_argument("--register", action="store_true", help="put the built sitting in To Rate")
    args = p.parse_args(argv)
    plan, work = plan_mod.load_plan(), Path(args.workdir)
    try:
        if args.dry_run:
            references(plan)
            stills = plan_mod.stills_of(plan)
            for still in stills:
                graph_for(plan, still, "x.png")
            print(
                f"{len(stills)} stills, plan digest {plan_mod.digest(plan)[:12]}; references match their SHA-256"
            )
            return 0
        if args.run:
            return generate(plan, work)
        spec = work / "sitting" / TASK_ID / "rating_set.json"
        if not (args.register and spec.is_file()):
            spec = build_sitting(plan, work, tuple(args.reject))
        print(f"sitting: {spec}")
        if args.register:
            from src.app.review_gateway_ratings import default_rating_folder
            from src.video.rating_set_rules import register_checked

            data = json.loads(spec.read_text(encoding="utf-8"))
            print(
                f"registered: {register_checked(data, default_rating_folder(), on_purpose='none')}"
            )
        return 0
    except plan_mod.Refused as exc:
        print(f"STOP: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
