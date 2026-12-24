"""StableNew Mac pilot helper. Python standard library only.

Started on demand by the PC over one SSH connection (``serve``) and ends with
it: no daemon, no installer, no listening port. It only reads: ComfyUI on the
Mac's 127.0.0.1, macOS memory counters, the three model files and generated
outputs. Its one write is the model hash cache (``hash-models``).

Wire format on stdin/stdout: one JSON request line, then one JSON header line
``{"channel": ..., "ok": true, "length": N}`` followed by exactly N body bytes,
or ``{"channel": ..., "ok": false, "error": "..."}``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import urllib.request

# Role -> ComfyUI models subfolder. File names come from the PC request.
MODEL_FOLDERS = {
    "diffusion_model": "diffusion_models",
    "text_encoder": "text_encoders",
    "vae": "vae",
}
# Every node class of the registered pilot graph; a test compares this with that graph.
NODE_CLASSES = (
    "CLIPLoader",
    "CLIPTextEncode",
    "KSampler",
    "LoadImage",
    "ModelSamplingSD3",
    "SaveImage",
    "UNETLoader",
    "VAEDecode",
    "VAELoader",
    "Wan22ImageToVideoLatent",
)
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,200}")
_PROMPT = re.compile(r"[A-Za-z0-9-]{1,64}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
SAMPLES = 17
SAMPLE_BYTES = 16 * 1024
MAX_JSON = 32 * 1024 * 1024
PRESSURE = {1: "normal", 2: "warn", 4: "critical"}


class HelperError(Exception):
    pass


def run_command(argv: list[str]) -> str:
    """Single seam for macOS counters; tests replace it."""
    return subprocess.run(argv, capture_output=True, text=True, timeout=3, check=True).stdout


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def self_sha256() -> str:
    with open(os.path.abspath(__file__), "rb") as handle:
        return digest(handle.read())


class Comfy:
    """Plain HTTP to ComfyUI on this Mac's loopback only. No proxies, no redirects."""

    def __init__(self, port: int) -> None:
        self._base = f"http://127.0.0.1:{int(port)}"
        self._open = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect()
        ).open

    def get(self, path: str) -> object:
        with self._open(self._base + path, timeout=3) as response:
            body = response.read(MAX_JSON + 1)
        if len(body) > MAX_JSON:
            raise HelperError("ComfyUI answer too large")
        return json.loads(body)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
        raise HelperError("Redirect refused")


def memory() -> tuple[str, int | None]:
    """Kernel pressure level and Mach free pages (vm_stat excludes speculative) x page size."""
    try:
        level = PRESSURE.get(
            int(run_command(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"]))
        )
        text = run_command(["vm_stat"])
        page = re.search(r"page size of (\d+) bytes", text)
        free = re.search(r"^Pages free:\s+(\d+)\.", text, re.M)
        if level is None or page is None or free is None:
            return "unknown", None
        return level, int(free[1]) * int(page[1])
    except (OSError, ValueError, subprocess.SubprocessError):
        return "unknown", None


def inference_idle(names: list[str]) -> bool:
    """True only when none of the operator-listed local AI processes is running."""
    try:
        running = set(run_command(["ps", "-Axo", "comm="]).split("\n"))
    except (OSError, subprocess.SubprocessError):
        return False
    return not any(os.path.basename(line.strip()) in names for line in running if line.strip())


def _model_path(root: str, role: str, name: str) -> str:
    if role not in MODEL_FOLDERS or not _NAME.fullmatch(name):
        raise HelperError("Unexpected model role or name")
    return os.path.join(root, "models", MODEL_FOLDERS[role], name)


def _key(path: str) -> str:
    """Path, size, mtime, inode and a digest of small samples spread over the file.

    Not st_dev: macOS numbers volumes anew at a restart. The samples take its place, so
    another volume at the same path with equal metadata but another model still misses.
    """
    with open(path, "rb") as handle:
        st = os.fstat(handle.fileno())
        samples = hashlib.sha256()
        last = max(0, st.st_size - SAMPLE_BYTES)
        for i in range(SAMPLES):
            handle.seek(last * i // (SAMPLES - 1))
            samples.update(handle.read(SAMPLE_BYTES))
    return f"{path}|{st.st_size}|{st.st_mtime_ns}|{st.st_ino}|{samples.hexdigest()}"


def _load_cache(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    # Entries of an older helper end in a device number: dropped, so hashed once more.
    return {
        k: v
        for k, v in data.items()
        if _SHA256.fullmatch(k.rpartition("|")[2]) and isinstance(v, str) and _SHA256.fullmatch(v)
    }


def hash_models(args: argparse.Namespace, models: list[list[str]]) -> dict:
    """Slow, outside any observation window: hash each file once per stat key."""
    cache = _load_cache(args.cache)
    for role, name in models:
        path = _model_path(args.comfy_root, role, name)
        key = _key(path)
        if key not in cache:
            h = hashlib.sha256()
            with open(path, "rb") as handle:
                for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
                    h.update(block)
            if _key(path) != key:
                raise HelperError("Model file changed while hashing")
            cache[key] = h.hexdigest()
    cache = {k: v for k, v in cache.items() if os.path.exists(k.rsplit("|", 4)[0])}
    tmp = args.cache + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(cache, handle)
    os.replace(tmp, args.cache)
    return {"hashed": len(models)}


def node_schema(comfy: Comfy) -> dict:
    """Ports and choices of the pilot's own nodes.

    LoadImage's choices are ComfyUI's input folder listing, which the pilot's own upload
    changes, so that one list is left out; otherwise no receipt could match its pin.
    """
    schema = {}
    for name in NODE_CLASSES:
        info = comfy.get(f"/object_info/{name}")
        if not isinstance(info, dict) or name not in info:
            raise HelperError("Missing pilot node")
        schema[name] = info[name]
    schema["LoadImage"]["input"]["required"]["image"] = "input folder listing"
    return schema


def observe(args: argparse.Namespace, comfy: Comfy, models: list[list[str]]) -> dict:
    """Fast: every value is read now. Model hashes are looked up by current stat key only."""
    stats = comfy.get("/system_stats")
    system = stats["system"]
    runtime = {
        key: system.get(key)
        for key in ("comfyui_version", "python_version", "pytorch_version", "argv")
    }
    devices = stats.get("devices") or [{}]
    cache = _load_cache(args.cache)
    found = []
    for role, name in models:
        try:
            value = cache.get(_key(_model_path(args.comfy_root, role, name)))
        except OSError:
            value = None
        found.append([role, name, value])
    queue = comfy.get("/queue")
    pressure, available = memory()
    if available is not None:
        available = max(0, available - args.reserve_bytes)
    return {
        "runtime": runtime,
        "runtime_sha256": digest(canonical(runtime)),
        "device": devices[0].get("type"),
        "models": found,
        "node_schema_sha256": digest(canonical(node_schema(comfy))),
        "sampler_sha256": self_sha256(),
        "pressure": pressure,
        "available_bytes": available,
        "render_idle": not queue.get("queue_running") and not queue.get("queue_pending"),
        "inference_idle": inference_idle(args.inference_process),
    }


def _graph_digests(args: argparse.Namespace, graph: dict) -> tuple[str, str]:
    loaders = [
        n for n in graph.values() if isinstance(n, dict) and n.get("class_type") == "LoadImage"
    ]
    if len(loaders) != 1:
        raise HelperError("Expected one input image")
    name = loaders[0]["inputs"]["image"]
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise HelperError("Unexpected input name")
    with open(os.path.join(args.comfy_root, "input", name), "rb") as handle:
        return digest(canonical(graph)), digest(handle.read())


def _find(comfy: Comfy, prompt_id: str) -> tuple[str, dict, dict | None]:
    if not isinstance(prompt_id, str) or not _PROMPT.fullmatch(prompt_id):
        raise HelperError("Bad prompt id")
    history = comfy.get(f"/history/{prompt_id}")
    if isinstance(history, dict) and prompt_id in history:
        entry = history[prompt_id]
        return "history", entry["prompt"][2], entry
    queue = comfy.get("/queue")
    for item in [*queue.get("queue_running", []), *queue.get("queue_pending", [])]:
        if item[1] == prompt_id:
            return "queue", item[2], None
    raise HelperError("Unknown prompt")


def entry(args: argparse.Namespace, comfy: Comfy, prompt_id: str) -> dict:
    """Acknowledgement digests from what ComfyUI actually holds, not from what was sent."""
    _, graph, _ = _find(comfy, prompt_id)
    request, prepared = _graph_digests(args, graph)
    return {"prompt_id": prompt_id, "request_sha256": request, "prepared_input_sha256": prepared}


def _outputs(args: argparse.Namespace, history: dict, node_id: str) -> tuple[list, dict]:
    images = history["outputs"][node_id]["images"]
    projected = [
        {"type": i["type"], "filename": i["filename"], "subfolder": i["subfolder"]} for i in images
    ]
    paths = {}
    root = os.path.realpath(os.path.join(args.comfy_root, "output"))
    for item in projected:
        if item["type"] != "output":
            raise HelperError("Unexpected output type")
        name = f"{item['subfolder']}/{item['filename']}" if item["subfolder"] else item["filename"]
        path = os.path.realpath(os.path.join(root, *name.split("/")))
        if not path.startswith(root + os.sep):
            raise HelperError("Output escapes the output folder")
        paths[name] = path
    return projected, paths


def receipt(args: argparse.Namespace, comfy: Comfy, prompt_id: str, node_id: str) -> dict:
    where, graph, history = _find(comfy, prompt_id)
    request, prepared = _graph_digests(args, graph)
    data = {
        "prompt_id": prompt_id,
        "request_sha256": request,
        "prepared_input_sha256": prepared,
        "status": "pending",
        "frames": None,
    }
    if where == "queue":
        return data
    status = history.get("status") or {}
    if status.get("status_str") == "error":
        data["status"] = "failed"
        return data
    if status.get("status_str") != "success" or status.get("completed") is not True:
        raise HelperError("Unknown ComfyUI outcome")
    projected, paths = _outputs(args, history, node_id)
    hashes = {}
    for name, path in paths.items():
        with open(path, "rb") as handle:
            hashes[name] = digest(handle.read())
    data["status"] = "succeeded"
    data["frames"] = {"node_id": node_id, "node": {"images": projected}, "sha256": hashes}
    return data


def frame(
    args: argparse.Namespace, comfy: Comfy, prompt_id: str, node_id: str, name: str, limit: int
) -> bytes:
    where, _, history = _find(comfy, prompt_id)
    if where != "history":
        raise HelperError("Prompt not finished")
    _, paths = _outputs(args, history, node_id)
    if name not in paths:
        raise HelperError("Not an output of this prompt")
    with open(paths[name], "rb") as handle:
        body = handle.read(limit + 1)
    if len(body) > limit:
        raise HelperError("Frame exceeds bound")
    return body


def handle(args: argparse.Namespace, comfy: Comfy, request: dict) -> bytes:
    op = request.get("op")
    limit = request.get("limit")
    if type(limit) is not int or limit <= 0:
        raise HelperError("Missing bound")
    if op == "observe":
        body = canonical(observe(args, comfy, request["models"]))
    elif op == "hash_models":
        body = canonical(hash_models(args, request["models"]))
    elif op == "entry":
        body = canonical(entry(args, comfy, request["prompt_id"]))
    elif op == "receipt":
        body = canonical(receipt(args, comfy, request["prompt_id"], request["node_id"]))
    elif op == "frame":
        return frame(args, comfy, request["prompt_id"], request["node_id"], request["name"], limit)
    else:
        raise HelperError("Unknown operation")
    if len(body) > limit:
        raise HelperError("Answer exceeds bound")
    return body


def serve(args: argparse.Namespace, stdin=None, stdout=None) -> int:
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    comfy = Comfy(args.comfy_port)

    def send(header: dict, body: bytes = b"") -> None:
        stdout.write(canonical({"channel": args.channel, **header}) + b"\n" + body)
        stdout.flush()

    send({"ok": True, "length": 0, "hello": True})
    for line in iter(stdin.readline, b""):
        if len(line) > 64 * 1024:
            return 2
        try:
            request = json.loads(line)
            if request.get("channel") != args.channel:
                raise HelperError("Wrong channel")
            body = handle(args, comfy, request)
        except Exception as exc:  # report the class only; never paths or contents
            send({"ok": False, "error": type(exc).__name__})
            continue
        send({"ok": True, "length": len(body)}, body)
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=["serve", "forced"])
    p.add_argument("--channel", default="")
    p.add_argument("--comfy-root", required=True)
    p.add_argument("--comfy-port", type=int, required=True)
    p.add_argument("--reserve-bytes", type=int, required=True)
    p.add_argument("--cache", required=True)
    p.add_argument("--inference-process", action="append", default=[])
    return p


def forced(args: argparse.Namespace, original: str) -> argparse.Namespace:
    """The key line's forced command: the PC may only ask for exactly this helper setup.

    sshd ignores the command the PC sent and passes it in SSH_ORIGINAL_COMMAND. Only its channel
    name is used; any other difference from the key line ends the connection.
    """
    asked = parser().parse_args(shlex.split(original)[2:])
    if {**vars(asked), "channel": ""} != {**vars(args), "command": "serve", "channel": ""}:
        raise HelperError("The PC asked for something the key line does not allow")
    return asked


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "forced":
        try:
            args = forced(args, os.environ.get("SSH_ORIGINAL_COMMAND", ""))
        except (HelperError, ValueError):
            return 2
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", args.channel) or args.reserve_bytes < 0:
        return 2
    return serve(args)


if __name__ == "__main__":
    sys.exit(main())
