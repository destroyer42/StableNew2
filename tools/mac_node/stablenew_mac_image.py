"""StableNew Mac picture helper. Python standard library only. Not deployed.

Serves one thing: the frozen ComfyUI SDXL txt2img graph for one approved checkpoint. It is
separate from the approved video helper and shares no code, key line or approval with it.

Started on demand by the PC over one SSH connection and ends with it: no daemon, no listening
port, no shell, no other program. It talks to ComfyUI on the Mac's 127.0.0.1 only. It writes only
inside its own staging folder: the checkpoint's hash, and one record per send.

Wire format on stdin/stdout: one JSON request line, then one JSON header line
``{"channel": ..., "ok": true, "answer": KIND, "length": N}`` followed by exactly N body bytes,
or ``{"channel": ..., "ok": false, "error": "..."}``. Requests, with exactly these fields besides
``channel`` and ``op``:

- ``describe``: nothing. Answers ``description``.
- ``submit``: ``prompt_id``, ``output_prefix``, ``graph``. Answers ``acknowledgement``, or
  ``receipt`` when this id was sent before; it is then never sent again.
- ``lookup``: ``prompt_id``. Answers ``receipt``.
- ``fetch``: ``prompt_id``. Answers ``picture``, the PNG's bytes.

It must run on the Python that ships with macOS (3.9), so it uses no newer syntax.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import sys
import urllib.error
import urllib.request

# The one approved checkpoint. The key line says which of the two names the file has on this Mac.
CHECKPOINT_FILES = (
    "realvisxlV50_v50Bakedvae.safetensors",
    "RealVisXL_V5.0_fp16.safetensors",
)
CHECKPOINT_SHA256 = "6a35a7855770ae9820a3c931d4964c3817b6d9e3c6f9c4dabb5b3a94e5643b80"
CHECKPOINT_BYTES = 6938065488
# A test compares these with the PC's own list.
NODE_CLASSES = (
    "CLIPSetLastLayer",
    "CLIPTextEncode",
    "CheckpointLoaderSimple",
    "EmptyLatentImage",
    "KSampler",
    "SaveImage",
    "VAEDecode",
)
SAVE_NODE_ID = "9"
FIELDS = {
    "describe": set(),
    "submit": {"prompt_id", "output_prefix", "graph"},
    "lookup": {"prompt_id"},
    "fetch": {"prompt_id"},
}
_PROMPT = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_PREFIX = re.compile(r"stablenew/sdxl_[0-9a-f]{64}")
_CHOICE = re.compile(r"[a-z0-9_]{1,64}")
_EMBEDDING = re.compile(r"\bembedding\s*:", re.IGNORECASE)
_CHANNEL = re.compile(r"[A-Za-z0-9_-]{1,128}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
SAMPLES = 17
SAMPLE_BYTES = 16 * 1024
MAX_REQUEST = 256 * 1024
MAX_TEXT = 64 * 1024
MAX_JSON = 32 * 1024 * 1024
MAX_PICTURE = 32 * 1024 * 1024


class HelperError(Exception):
    """A refusal. The text is sent to the PC: fixed words only, never a path, prompt or value."""


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def self_sha256() -> str:
    with open(os.path.abspath(__file__), "rb") as handle:
        return digest(handle.read())


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
        raise HelperError("Redirect refused")


class Comfy:
    """Plain HTTP to ComfyUI on this Mac's loopback only. No proxies, no redirects."""

    def __init__(self, port: int) -> None:
        self._base = f"http://127.0.0.1:{int(port)}"
        self._open = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect()
        ).open

    def _json(self, target: object, timeout: int) -> object:
        with self._open(target, timeout=timeout) as response:
            body = response.read(MAX_JSON + 1)
        if len(body) > MAX_JSON:
            raise HelperError("ComfyUI answer too large")
        return json.loads(body)

    def get(self, path: str) -> object:
        return self._json(self._base + path, 10)

    def send(self, graph: dict, prompt_id: str) -> None:
        """The only call that can start a render. Called once per id, after its record exists."""
        request = urllib.request.Request(
            self._base + "/prompt",
            data=canonical({"prompt": graph, "prompt_id": prompt_id}),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            answer = self._json(request, 30)
        except urllib.error.HTTPError as exc:
            if exc.code == 400:
                raise HelperError("ComfyUI refused the graph") from None
            raise HelperError("The send was not confirmed; look it up") from None
        except Exception:
            raise HelperError("The send was not confirmed; look it up") from None
        if not isinstance(answer, dict) or answer.get("prompt_id") != prompt_id:
            raise HelperError("ComfyUI did not keep the prompt id")


# -- the request ---------------------------------------------------------------------------------


def _whole(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def _text(value: object) -> bool:
    return isinstance(value, str) and len(value) <= MAX_TEXT and not _EMBEDDING.search(value)


def check_graph(graph: object, checkpoint_file: str, prefix: object) -> None:
    """Only the frozen graph passes: same nodes, inputs and links, with checked values in it."""
    if not isinstance(prefix, str) or not _PREFIX.fullmatch(prefix):
        raise HelperError("The output prefix is not a StableNew picture prefix")
    if not isinstance(graph, dict) or not all(isinstance(node, dict) for node in graph.values()):
        raise HelperError("The graph is malformed")
    classes = [node.get("class_type") for node in graph.values()]
    if not all(isinstance(name, str) for name in classes) or set(classes) != set(NODE_CLASSES):
        raise HelperError("The graph's node classes are not the approved ones")
    try:
        skip = graph["3"]["inputs"]["stop_at_clip_layer"]
        positive = graph["4"]["inputs"]["text"]
        negative = graph["5"]["inputs"]["text"]
        size = graph["6"]["inputs"]
        width, height = size["width"], size["height"]
        sampler = graph["7"]["inputs"]
        seed, steps, cfg = sampler["seed"], sampler["steps"], sampler["cfg"]
        names = sampler["sampler_name"], sampler["scheduler"]
    except (KeyError, TypeError) as exc:
        raise HelperError("The graph is not the approved SDXL graph") from exc
    if not (
        _whole(skip, -12, -1)
        and _text(positive)
        and _text(negative)
        and _whole(width, 64, 4096)
        and _whole(height, 64, 4096)
        and width % 8 == height % 8 == 0
        and _whole(seed, 0, 2**32 - 1)
        and _whole(steps, 1, 150)
        and type(cfg) is float
        and 0.0 <= cfg <= 100.0
        and all(isinstance(name, str) and _CHOICE.fullmatch(name) for name in names)
    ):
        raise HelperError("The graph has a value outside the approved limits")
    nodes = {
        "1": ("CheckpointLoaderSimple", {"ckpt_name": checkpoint_file}),
        "3": ("CLIPSetLastLayer", {"clip": ["1", 1], "stop_at_clip_layer": skip}),
        "4": ("CLIPTextEncode", {"text": positive, "clip": ["3", 0]}),
        "5": ("CLIPTextEncode", {"text": negative, "clip": ["3", 0]}),
        "6": ("EmptyLatentImage", {"width": width, "height": height, "batch_size": 1}),
        "7": (
            "KSampler",
            {
                "model": ["1", 0],
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": names[0],
                "scheduler": names[1],
                "positive": ["4", 0],
                "negative": ["5", 0],
                "latent_image": ["6", 0],
                "denoise": 1.0,
            },
        ),
        "8": ("VAEDecode", {"samples": ["7", 0], "vae": ["1", 2]}),
        SAVE_NODE_ID: ("SaveImage", {"images": ["8", 0], "filename_prefix": prefix}),
    }
    approved = {
        key: {"class_type": name, "inputs": inputs} for key, (name, inputs) in nodes.items()
    }
    if canonical(graph) != canonical(approved):
        raise HelperError("The graph is not the approved SDXL graph")


# -- the checkpoint ------------------------------------------------------------------------------


def _key(path: str) -> str:
    """Path, size, mtime, inode and a digest of small samples spread over the file."""
    with open(path, "rb") as handle:
        st = os.fstat(handle.fileno())
        samples = hashlib.sha256()
        last = max(0, st.st_size - SAMPLE_BYTES)
        for i in range(SAMPLES):
            handle.seek(last * i // (SAMPLES - 1))
            samples.update(handle.read(SAMPLE_BYTES))
    return f"{path}|{st.st_size}|{st.st_mtime_ns}|{st.st_ino}|{samples.hexdigest()}"


def _known_hash(path: str, key: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, str) and _SHA256.fullmatch(value) else None


def checkpoint(args: argparse.Namespace) -> dict:
    """Name and hash of the file itself, or a refusal. Read whole once per version of the file."""
    path = os.path.join(args.comfy_root, "models", "checkpoints", args.checkpoint_file)
    try:
        if os.path.getsize(path) != CHECKPOINT_BYTES:
            raise HelperError("The checkpoint file is not the approved one")
        key = _key(path)
        store = os.path.join(args.staging, "checkpoint.json")
        found = _known_hash(store, key)
        if found is None:
            h = hashlib.sha256()
            with open(path, "rb") as handle:
                for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
                    h.update(block)
            if _key(path) != key:
                raise HelperError("The checkpoint file changed while it was read")
            found = h.hexdigest()
            tmp = f"{store}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump({key: found}, handle)
            os.replace(tmp, store)
    except FileNotFoundError:
        raise HelperError("The approved checkpoint or the staging folder is missing") from None
    if found != CHECKPOINT_SHA256:
        raise HelperError("The checkpoint file is not the approved one")
    return {"file": args.checkpoint_file, "sha256": found}


# -- what was sent -------------------------------------------------------------------------------


def _record_path(args: argparse.Namespace, prompt_id: object) -> str:
    if not isinstance(prompt_id, str) or not _PROMPT.fullmatch(prompt_id):
        raise HelperError("Bad prompt id")
    return os.path.join(args.staging, f"sent-{prompt_id}.json")


def _record(args: argparse.Namespace, prompt_id: object) -> dict | None:
    """What this helper noted before it sent this id; ``None`` when it never sent it."""
    try:
        with open(_record_path(args, prompt_id), encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return None
    except ValueError:
        data = None
    if (
        not isinstance(data, dict)
        or set(data) != {"request_sha256", "output_prefix"}
        or not _SHA256.fullmatch(str(data["request_sha256"]))
        or not _PREFIX.fullmatch(str(data["output_prefix"]))
    ):
        raise HelperError("The record of this send is damaged")
    return data


def _find(comfy: Comfy, prompt_id: str) -> tuple[object, dict | None] | None:
    """The graph ComfyUI holds, and its history entry once finished.

    The queue is read first: a prompt moves from queue to history, so this order cannot miss it.
    """
    queue = comfy.get("/queue")
    for item in [*queue.get("queue_running", []), *queue.get("queue_pending", [])]:
        if item[1] == prompt_id:
            return item[2], None
    history = comfy.get(f"/history/{prompt_id}")
    if isinstance(history, dict) and prompt_id in history:
        return history[prompt_id]["prompt"][2], history[prompt_id]
    return None


def _held(args: argparse.Namespace, comfy: Comfy, prompt_id: str) -> tuple[dict, dict | None]:
    record = _record(args, prompt_id)
    if record is None:
        raise HelperError("Unknown prompt id: this helper never sent it")
    found = _find(comfy, prompt_id)
    if found is None:
        raise HelperError("Sent before, but ComfyUI no longer knows this prompt id")
    graph, history = found
    if digest(canonical(graph)) != record["request_sha256"]:
        raise HelperError("ComfyUI holds another request under this prompt id")
    return record, history


def _picture(args: argparse.Namespace, record: dict, history: dict) -> tuple[str, bytes]:
    """The one picture. Its path comes from the send's own record, never from an answer."""
    name = f"{record['output_prefix']}_00001_.png"
    folder, filename = name.split("/")
    images = [
        (node_id, image.get("type"), image.get("subfolder"), image.get("filename"))
        for node_id, output in history["outputs"].items()
        for image in output.get("images", [])
    ]
    if images != [(SAVE_NODE_ID, "output", folder, filename)]:
        raise HelperError("ComfyUI did not make exactly the one expected picture")
    root = os.path.realpath(os.path.join(args.comfy_root, "output"))
    path = os.path.realpath(os.path.join(root, folder, filename))
    if not path.startswith(root + os.sep):
        raise HelperError("The picture is outside the output folder")
    try:
        with open(path, "rb") as handle:
            body = handle.read(MAX_PICTURE + 1)
    except FileNotFoundError:
        raise HelperError("The picture file is missing") from None
    if not 0 < len(body) <= MAX_PICTURE:
        raise HelperError("The picture is empty or too large")
    return name, body


def _finished(history: dict) -> bool:
    """True on success, False on failure; anything else is not an outcome."""
    status = history.get("status") or {}
    if status.get("status_str") == "error":
        return False
    if status.get("status_str") != "success" or status.get("completed") is not True:
        raise HelperError("Unknown ComfyUI outcome")
    return True


# -- the four operations -------------------------------------------------------------------------


def describe(args: argparse.Namespace, comfy: Comfy) -> dict:
    """What the PC compares with its approval. Renders nothing."""
    found = checkpoint(args)
    schema = {}
    for name in NODE_CLASSES:
        info = comfy.get(f"/object_info/{name}")
        if not isinstance(info, dict) or name not in info:
            raise HelperError("ComfyUI misses an approved node")
        schema[name] = info[name]
    required = schema["CheckpointLoaderSimple"]["input"]["required"]
    if f'"{args.checkpoint_file}"'.encode() not in canonical(required["ckpt_name"]):
        raise HelperError("ComfyUI does not list the approved checkpoint")
    # The folder listing changes with every other file, so it is left out of the digest.
    required["ckpt_name"] = "checkpoint folder listing"
    stats = comfy.get("/system_stats")
    runtime = {
        key: stats["system"].get(key)
        for key in ("comfyui_version", "python_version", "pytorch_version", "argv")
    }
    queue = comfy.get("/queue")
    return {
        "checkpoint": found,
        "node_classes": sorted(NODE_CLASSES),
        "node_schema_sha256": digest(canonical(schema)),
        "helper_sha256": self_sha256(),
        "runtime_sha256": digest(canonical(runtime)),
        "device": (stats.get("devices") or [{}])[0].get("type"),
        "render_idle": not queue.get("queue_running") and not queue.get("queue_pending"),
    }


def lookup(args: argparse.Namespace, comfy: Comfy, prompt_id: str) -> dict:
    record, history = _held(args, comfy, prompt_id)
    data = {
        "prompt_id": prompt_id,
        "request_sha256": record["request_sha256"],
        "checkpoint": None,
        "status": "pending",
        "pictures": None,
    }
    if history is None:
        return data
    if not _finished(history):
        return {**data, "status": "failed"}
    name, body = _picture(args, record, history)
    picture = {"node_id": SAVE_NODE_ID, "type": "output", "name": name, "sha256": digest(body)}
    return {
        **data,
        "checkpoint": checkpoint(args),
        "status": "succeeded",
        "pictures": [picture],
    }


def fetch(args: argparse.Namespace, comfy: Comfy, prompt_id: str) -> bytes:
    record, history = _held(args, comfy, prompt_id)
    if history is None or not _finished(history):
        raise HelperError("There is no finished picture for this prompt id")
    return _picture(args, record, history)[1]


def submit(args: argparse.Namespace, comfy: Comfy, request: dict) -> tuple[str, dict]:
    prompt_id, graph, prefix = request["prompt_id"], request["graph"], request["output_prefix"]
    path = _record_path(args, prompt_id)
    check_graph(graph, args.checkpoint_file, prefix)
    record = {"request_sha256": digest(canonical(graph)), "output_prefix": prefix}

    def again() -> tuple[str, dict]:
        if _record(args, prompt_id) != record:
            raise HelperError("This prompt id was used for another request")
        return "receipt", lookup(args, comfy, prompt_id)

    if os.path.exists(path):
        return again()
    checkpoint(args)
    queue = comfy.get("/queue")
    if queue.get("queue_running") or queue.get("queue_pending"):
        raise HelperError("ComfyUI is busy; nothing was sent")
    if _find(comfy, prompt_id) is not None:
        raise HelperError("ComfyUI already knows this prompt id; nothing was sent")
    # On disk before the send, and only one caller can create it. From here on this id is spent,
    # even if the send fails: a lost answer must never lead to a second render.
    try:
        with open(path, "x", encoding="utf-8") as handle:
            json.dump(record, handle)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        return again()
    comfy.send(graph, prompt_id)
    return "acknowledgement", {"prompt_id": prompt_id, "request_sha256": record["request_sha256"]}


def handle(args: argparse.Namespace, comfy: Comfy, request: dict) -> tuple[str, bytes]:
    op = request.get("op")
    if not isinstance(op, str) or op not in FIELDS:
        raise HelperError("Unknown operation")
    if set(request) != {"channel", "op"} | FIELDS[op]:
        raise HelperError("The request has missing or extra fields")
    if op == "describe":
        return "description", canonical(describe(args, comfy))
    if op == "submit":
        kind, data = submit(args, comfy, request)
        return kind, canonical(data)
    if op == "lookup":
        return "receipt", canonical(lookup(args, comfy, request["prompt_id"]))
    return "picture", fetch(args, comfy, request["prompt_id"])


# -- the connection ------------------------------------------------------------------------------


def _object(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise HelperError("The request names a field twice")
    return result


def serve(args: argparse.Namespace, stdin=None, stdout=None) -> int:
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    comfy = Comfy(args.comfy_port)

    def send(header: dict, body: bytes = b"") -> None:
        stdout.write(canonical({"channel": args.channel, **header}) + b"\n" + body)
        stdout.flush()

    send({"ok": True, "answer": "hello", "length": 0})
    for line in iter(lambda: stdin.readline(MAX_REQUEST + 1), b""):
        if len(line) > MAX_REQUEST:
            return 2
        try:
            request = json.loads(line, object_pairs_hook=_object)
            if not isinstance(request, dict) or request.get("channel") != args.channel:
                raise HelperError("Wrong channel")
            kind, body = handle(args, comfy, request)
        except HelperError as exc:
            send({"ok": False, "error": str(exc)})
            continue
        except Exception as exc:  # the class only; never paths or contents
            send({"ok": False, "error": type(exc).__name__})
            continue
        send({"ok": True, "answer": kind, "length": len(body)}, body)
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    p.add_argument("command", choices=["serve", "forced"])
    p.add_argument("--channel", default="")
    p.add_argument("--comfy-root", required=True)
    p.add_argument("--comfy-port", type=int, required=True)
    p.add_argument("--checkpoint-file", choices=CHECKPOINT_FILES, required=True)
    p.add_argument("--staging", required=True)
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
    if not _CHANNEL.fullmatch(args.channel):
        return 2
    return serve(args)


if __name__ == "__main__":
    sys.exit(main())
