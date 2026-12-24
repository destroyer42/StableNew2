"""MAC-PROMPTPACK-IMAGE, package 2: the Mac's picture helper against a fake ComfyUI. No network.

The helper's real answers go through the PC's own checks in ``src/services/mac_image_request.py``.
"""

from __future__ import annotations

import ast
import io
import json
import sys
import urllib.error
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.queue.serial_attempt import ReceiptOutcome
from src.services.mac_image_request import (
    MAX_ANSWER_BYTES,
    MAX_PICTURE_BYTES,
    NODE_CLASSES,
    MacCheckpoint,
    MacImageRefusal,
    compile_mac_image,
    read_acknowledgement,
    read_receipt,
    verify_picture,
)
from src.utils.njr_identity import snapshot_envelope
from src.video.serial_result_contract import sha256
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tools.mac_node import stablenew_mac_image as helper

FILE = "realvisxlV50_v50Bakedvae.safetensors"
MODEL = bytes(range(256)) * 512
UNKNOWN_ID = "00000000-0000-0000-0000-000000000000"
SOURCE = Path(helper.__file__)


def _compile(attempt_id: str = "attempt-1", **config):
    record = make_pipeline_njr(
        job_id="job-1",
        prompt_pack_id="pack-1",
        prompt_pack_row_index=0,
        positive_prompt="a (red:1.3) boat, café",
        negative_prompt="blurry",
        config={"model": "local", "width": 64, "height": 96, "clip_skip": 2, **config},
        backend_options={"image": {"backend_id": "comfyui"}},
        stage_chain=(make_stage_config(steps=20, cfg_scale=7.0, model="local"),),
        seed=7,
    )
    pin = MacCheckpoint(FILE, sha256(MODEL))
    return compile_mac_image(
        snapshot_envelope("job-1", record.to_dict()),
        job_id="job-1",
        attempt_id=attempt_id,
        checkpoint=pin,
        selected_sha256=pin.sha256,
        enabled=True,
        family_lookup=lambda *_args, **_kwargs: CompatibilityProfile(
            CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ()
        ),
    )


def _png(size=(64, 96)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size).save(out, "PNG")
    return out.getvalue()


class FakeComfy:
    """Holds prompts as ComfyUI does. ``calls`` proves what was asked and how often it rendered."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls: list[str] = []
        self.sent: list[str] = []
        self.queue: list[list] = []
        self.history: dict[str, dict] = {}
        self.listed = [FILE, "another.safetensors"]
        self.lose_answer = False

    def get(self, path: str) -> object:
        self.calls.append(path)
        if path == "/queue":
            return {"queue_running": [], "queue_pending": list(self.queue)}
        if path == "/system_stats":
            return {"system": {"comfyui_version": "1"}, "devices": [{"type": "mps"}]}
        kind, _, name = path[1:].partition("/")
        if kind == "history":
            return {name: self.history[name]} if name in self.history else {}
        assert kind == "object_info"
        fields = {"ckpt_name": [list(self.listed), {}]} if name.startswith("Checkpoint") else {}
        return {name: {"input": {"required": fields}}}

    def send(self, graph: dict, prompt_id: str) -> None:
        self.calls.append("/prompt")
        self.sent.append(prompt_id)
        self.queue.append([0, prompt_id, json.loads(json.dumps(graph))])
        if self.lose_answer:
            raise helper.HelperError("The send was not confirmed; look it up")

    def finish(self, status: str = "success", body: bytes | None = None) -> None:
        _, prompt_id, graph = self.queue.pop()
        images = []
        if status == "success":
            folder, name = graph["9"]["inputs"]["filename_prefix"].split("/")
            path = self.root / "output" / folder / f"{name}_00001_.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_png() if body is None else body)
            images = [{"filename": path.name, "subfolder": folder, "type": "output"}]
        self.history[prompt_id] = {
            "prompt": [0, prompt_id, graph],
            "outputs": {"9": {"images": images}} if images else {},
            "status": {"status_str": status, "completed": status == "success"},
        }


@pytest.fixture
def mac(tmp_path, monkeypatch):
    model = tmp_path / "comfy" / "models" / "checkpoints" / FILE
    model.parent.mkdir(parents=True)
    model.write_bytes(MODEL)
    staging = tmp_path / "staging"
    staging.mkdir()
    # The real pin has its own test; here a small file stands in for the 6.9 GB one.
    monkeypatch.setattr(helper, "CHECKPOINT_SHA256", sha256(MODEL))
    monkeypatch.setattr(helper, "CHECKPOINT_BYTES", len(MODEL))
    comfy = FakeComfy(tmp_path / "comfy")
    monkeypatch.setattr(helper, "Comfy", lambda port: comfy)
    argv = [
        *("--comfy-root", str(tmp_path / "comfy"), "--comfy-port", "8188"),
        *("--checkpoint-file", FILE, "--staging", str(staging)),
    ]

    def ask(op: str, **fields) -> tuple[dict, bytes]:
        """One request through the real wire format."""
        line = json.dumps({"channel": "c1", "op": op, **fields}).encode() + b"\n"
        out = io.BytesIO()
        args = helper.parser().parse_args(["serve", "--channel", "c1", *argv])
        assert helper.serve(args, io.BytesIO(line), out) == 0
        out.seek(0)
        hello, header = json.loads(out.readline()), json.loads(out.readline())
        assert hello == {"answer": "hello", "channel": "c1", "length": 0, "ok": True}
        body = out.read()
        assert len(body) == header.get("length", 0)
        return header, body

    def submit(request, **changes) -> tuple[dict, bytes]:
        fields = {
            "prompt_id": request.prompt_id,
            "output_prefix": request.output_prefix,
            "graph": json.loads(request.graph),
            **changes,
        }
        return ask("submit", **fields)

    return SimpleNamespace(
        comfy=comfy, model=model, staging=staging, argv=argv, ask=ask, submit=submit, root=tmp_path
    )


def _files(root: Path) -> set[Path]:
    return {path for path in root.rglob("*") if path.is_file()}


def _refused(answer: tuple[dict, bytes], text: str) -> None:
    header, body = answer
    assert header["ok"] is False and body == b""
    assert text in header["error"]


# -- 1: one small file with a fixed set of commands ----------------------------------------------


def test_the_helper_is_one_lf_file_for_the_macs_own_python() -> None:
    body = SOURCE.read_bytes()
    assert b"\r" not in body
    tree = ast.parse(body, feature_version=(3, 9))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {name.name.partition(".")[0] for name in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            imported.add(str(node.module).partition(".")[0])
    assert imported <= sys.stdlib_module_names
    assert not imported & {"subprocess", "socket", "ctypes", "shutil", "importlib"}
    # Newer Pythons accept "except A, B:", which 3.9 does not; the parser's version flag may not say so.
    for line in body.decode().splitlines():
        if line.strip().startswith("except ") and "," in line:
            assert "(" in line


@pytest.mark.parametrize("op", ["observe", "hash_models", "frame", "", None, ["submit"]])
def test_any_other_command_is_refused(mac, op) -> None:
    _refused(mac.ask(op), "Unknown operation")
    assert mac.comfy.calls == []


@pytest.mark.parametrize("field", ["path", "name", "node_id", "comfy_root"])
def test_a_request_cannot_name_a_path_or_any_extra_field(mac, field) -> None:
    for op in ("lookup", "fetch"):
        _refused(mac.ask(op, prompt_id=UNKNOWN_ID, **{field: "../x"}), "extra fields")
    _refused(mac.submit(_compile(), **{field: "../x"}), "extra fields")
    assert mac.comfy.calls == []


@pytest.mark.parametrize("prompt_id", ["../../x", "A" * 36, "", 5, None])
def test_a_prompt_id_is_an_id_and_never_a_path(mac, prompt_id) -> None:
    before = _files(mac.root)
    for op in ("lookup", "fetch"):
        _refused(mac.ask(op, prompt_id=prompt_id), "Bad prompt id")
    _refused(mac.submit(_compile(), prompt_id=prompt_id), "Bad prompt id")
    assert mac.comfy.calls == [] and _files(mac.root) == before


def test_it_writes_only_in_its_staging_folder(mac) -> None:
    request, before = _compile(), _files(mac.root)
    mac.submit(request)
    mac.ask("describe")
    mac.ask("lookup", prompt_id=request.prompt_id)
    added = _files(mac.root) - before
    assert {path.parent for path in added} == {mac.staging}
    assert {path.name for path in added} == {"checkpoint.json", f"sent-{request.prompt_id}.json"}


def test_a_wrong_channel_and_an_oversized_or_doubled_request_are_refused(mac) -> None:
    args = helper.parser().parse_args(["serve", "--channel", "c1", *mac.argv])
    for line, error in (
        (b'{"channel":"c2","op":"describe"}\n', "Wrong channel"),
        (b"[]\n", "Wrong channel"),
        (b'{"channel":"c1","op":"describe","op":"describe"}\n', "twice"),
        (b"{\n", "JSONDecodeError"),
    ):
        out = io.BytesIO()
        assert helper.serve(args, io.BytesIO(line), out) == 0
        assert error in json.loads(out.getvalue().splitlines()[1])["error"]
    assert helper.serve(args, io.BytesIO(b"x" * (helper.MAX_REQUEST + 1)), io.BytesIO()) == 2
    assert mac.comfy.calls == []


def test_the_key_line_allows_exactly_its_own_setup(mac, monkeypatch) -> None:
    served = []
    monkeypatch.setattr(helper, "serve", lambda args: served.append(args.channel) or 0)

    def run(asked: list[str]) -> int:
        monkeypatch.setenv("SSH_ORIGINAL_COMMAND", helper.shlex.join(["py", "helper", *asked]))
        return helper.main(["forced", *mac.argv])

    assert run(["serve", "--channel", "c9", *mac.argv]) == 0
    assert served == ["c9"]
    other = [*mac.argv[:-1], str(mac.root)]
    for asked in (
        ["serve", "--channel", "c9", *other],
        ["forced", "--channel", "c9", *mac.argv],
        ["serve", "--channel", "a b", *mac.argv],
        ["serve", *mac.argv],
    ):
        assert run(asked) == 2
    for asked in ([], ["sh", "-c", "id"], ["serve", "--channel", "c9", "--shell", *mac.argv]):
        with pytest.raises(SystemExit):
            run(asked)
    assert served == ["c9"]


# -- 2: the checkpoint is a hash -----------------------------------------------------------------


def test_the_pin_is_the_approved_checkpoint() -> None:
    assert helper.CHECKPOINT_SHA256 == (
        "6a35a7855770ae9820a3c931d4964c3817b6d9e3c6f9c4dabb5b3a94e5643b80"
    )
    assert helper.CHECKPOINT_BYTES == 6938065488
    assert helper.CHECKPOINT_FILES == (FILE, "RealVisXL_V5.0_fp16.safetensors")
    for name in helper.CHECKPOINT_FILES:
        MacCheckpoint(name, helper.CHECKPOINT_SHA256)


def test_no_other_file_name_can_be_configured(mac) -> None:
    argv = ["other.safetensors" if value == FILE else value for value in mac.argv]
    with pytest.raises(SystemExit):
        helper.parser().parse_args(["serve", *argv])


def test_describe_reports_the_name_and_the_hash_it_read_itself(mac) -> None:
    header, body = mac.ask("describe")
    data = json.loads(body)
    assert header["answer"] == "description"
    MacCheckpoint(FILE, sha256(MODEL)).verify(*(data["checkpoint"][k] for k in ("file", "sha256")))
    assert set(data["node_classes"]) == NODE_CLASSES
    assert data["helper_sha256"] == sha256(SOURCE.read_bytes())
    assert data["render_idle"] is True and data["device"] == "mps"
    assert mac.comfy.sent == []
    mac.comfy.listed.append("new.safetensors")  # another file does not change the approval values
    assert json.loads(mac.ask("describe")[1]) == data
    mac.comfy.listed.remove(FILE)
    _refused(mac.ask("describe"), "does not list the approved checkpoint")


@pytest.mark.parametrize(
    "body", [MODEL + b"x", MODEL[:-1] + b"x", None], ids=["longer", "same size", "missing"]
)
def test_a_missing_or_different_file_is_refused_and_nothing_is_sent(mac, body) -> None:
    assert mac.ask("describe")[0]["ok"] is True  # an older hash must not cover the new file
    mac.comfy.calls.clear()
    mac.model.unlink()
    if body is not None:
        mac.model.write_bytes(body)
    text = "missing" if body is None else "not the approved one"
    _refused(mac.ask("describe"), text)
    _refused(mac.submit(_compile()), text)
    assert mac.comfy.calls == []


def test_the_receipt_does_not_vouch_for_a_checkpoint_that_was_swapped(mac) -> None:
    request = _compile()
    mac.submit(request)
    mac.comfy.finish()
    mac.model.write_bytes(MODEL[::-1])
    _refused(mac.ask("lookup", prompt_id=request.prompt_id), "not the approved one")


# -- 3: only the frozen graph --------------------------------------------------------------------


def test_the_node_list_is_the_pcs_own() -> None:
    assert set(helper.NODE_CLASSES) == NODE_CLASSES
    assert len(helper.NODE_CLASSES) == len(NODE_CLASSES)
    assert helper.MAX_PICTURE == MAX_PICTURE_BYTES


GRAPH_CHANGES = {
    "extra node class": lambda g: g.update({"20": {"class_type": "LoraLoader", "inputs": {}}}),
    "missing node class": lambda g: g.pop("8"),
    "second SaveImage": lambda g: g.update({"10": deepcopy(g["9"])}),
    "second checkpoint": lambda g: g.update({"2": deepcopy(g["1"])}),
    "other checkpoint": lambda g: g["1"]["inputs"].update(ckpt_name="other.safetensors"),
    "the other approved name": lambda g: g["1"]["inputs"].update(
        ckpt_name="RealVisXL_V5.0_fp16.safetensors"
    ),
    "batch of two": lambda g: g["6"]["inputs"].update(batch_size=2),
    "batch as a truth value": lambda g: g["6"]["inputs"].update(batch_size=True),
    "other prefix": lambda g: g["9"]["inputs"].update(filename_prefix="stablenew/other"),
    "rewired": lambda g: g["7"]["inputs"].update(positive=["5", 0]),
    "extra input": lambda g: g["7"]["inputs"].update(extra=1),
    "extra node field": lambda g: g["7"].update(_meta={}),
    "huge size": lambda g: g["6"]["inputs"].update(width=100000),
    "odd size": lambda g: g["6"]["inputs"].update(width=65),
    "endless steps": lambda g: g["7"]["inputs"].update(steps=100000),
    "text as a link": lambda g: g["4"]["inputs"].update(text=["3", 0]),
    "embedding file": lambda g: g["4"]["inputs"].update(text="a embedding:x boat"),
    "sampler as a path": lambda g: g["7"]["inputs"].update(sampler_name="../x"),
    "not a node": lambda g: g.update({"8": "VAEDecode"}),
}


@pytest.mark.parametrize("change", GRAPH_CHANGES.values(), ids=GRAPH_CHANGES.keys())
def test_any_other_graph_is_refused_before_comfyui_is_contacted(mac, change) -> None:
    request, before = _compile(), _files(mac.root)
    graph = json.loads(request.graph)
    change(graph)
    _refused(mac.submit(request, graph=graph), "graph")
    assert mac.comfy.calls == [] and _files(mac.root) == before


def test_a_seed_and_a_whole_number_cfg_from_the_pc_pass_up_to_comfyuis_own_limit() -> None:
    request = _compile()
    graph = json.loads(request.graph)
    assert type(graph["7"]["inputs"]["cfg"]) is float  # the PC always writes 7.0, never 7
    prefix = graph["9"]["inputs"]["filename_prefix"]
    graph["7"]["inputs"]["seed"] = 2**64 - 1
    helper.check_graph(graph, FILE, prefix)
    graph["7"]["inputs"]["seed"] = 2**64
    with pytest.raises(helper.HelperError):
        helper.check_graph(graph, FILE, prefix)


@pytest.mark.parametrize("prefix", ["../x", "stablenew/sdxl_" + "0" * 64, "stablenew/x", None])
def test_the_prefix_must_be_the_requests_own(mac, prefix) -> None:
    header, _ = mac.submit(_compile(), output_prefix=prefix)
    assert header["ok"] is False
    assert mac.comfy.calls == []


# -- 4: one id, one render -----------------------------------------------------------------------


def test_the_send_carries_the_pcs_id_and_the_answer_is_its_acknowledgement(mac) -> None:
    request = _compile()
    header, body = mac.submit(request)
    assert header["answer"] == "acknowledgement"
    assert read_acknowledgement(request, body).prompt_id == request.prompt_id
    assert mac.comfy.sent == [request.prompt_id]
    assert mac.comfy.queue[0][2] == json.loads(request.graph)


def test_a_second_submit_answers_with_the_lookup_and_never_renders(mac) -> None:
    request = _compile()
    mac.submit(request)
    for finish in (False, True):
        if finish:
            mac.comfy.finish()
        header, body = mac.submit(request)
        assert header["answer"] == "receipt"
        assert body == mac.ask("lookup", prompt_id=request.prompt_id)[1]
        assert (read_receipt(request, body) is None) is not finish
    assert mac.comfy.sent == [request.prompt_id]


def test_a_lost_answer_or_a_restarted_comfyui_never_leads_to_a_second_render(mac) -> None:
    request = _compile()
    mac.comfy.lose_answer = True
    _refused(mac.submit(request), "look it up")
    mac.comfy.lose_answer = False
    assert read_receipt(request, mac.submit(request)[1]) is None  # found by its id
    mac.comfy.queue.clear()  # ComfyUI was restarted and forgot everything
    _refused(mac.submit(request), "no longer knows")
    _refused(mac.ask("lookup", prompt_id=request.prompt_id), "no longer knows")
    assert mac.comfy.sent == [request.prompt_id]


def test_a_damaged_record_of_a_send_never_leads_to_a_second_render(mac) -> None:
    request = _compile()
    (mac.staging / f"sent-{request.prompt_id}.json").write_bytes(b"")
    _refused(mac.submit(request), "damaged")
    assert mac.comfy.sent == []


def test_two_submits_at_once_render_once(mac, monkeypatch) -> None:
    request, find, other = _compile(), helper._find, []

    def race(comfy, prompt_id):
        if other:
            return find(comfy, prompt_id)
        other.append(None)
        other[0] = mac.submit(request)  # wins between the first one's check and its record
        return None

    monkeypatch.setattr(helper, "_find", race)
    header, body = mac.submit(request)
    assert other[0][0]["answer"] == "acknowledgement"
    assert header["answer"] == "receipt" and read_receipt(request, body) is None
    assert mac.comfy.sent == [request.prompt_id]


def test_the_same_id_for_another_request_is_refused(mac) -> None:
    first, second = _compile(), _compile("attempt-2")
    mac.submit(first)
    _refused(mac.submit(second, prompt_id=first.prompt_id), "another request")
    assert mac.comfy.sent == [first.prompt_id]


def test_an_unknown_id_is_said_plainly_and_renders_nothing(mac) -> None:
    # Also for a prompt that something else gave to ComfyUI: it is not this helper's to report.
    mac.comfy.queue.append([0, UNKNOWN_ID, {}])
    for op in ("lookup", "fetch"):
        _refused(mac.ask(op, prompt_id=UNKNOWN_ID), "Unknown prompt id")
    assert mac.comfy.calls == []


def test_a_busy_comfyui_gets_nothing_and_the_id_stays_free(mac) -> None:
    request = _compile()
    mac.comfy.queue.append([0, UNKNOWN_ID, {}])
    _refused(mac.submit(request), "nothing was sent")
    mac.comfy.queue.clear()
    assert mac.submit(request)[0]["answer"] == "acknowledgement"


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        (b'{"prompt_id": "%s"}' % UNKNOWN_ID.encode(), None),
        (b'{"prompt_id": "another"}', "did not keep the prompt id"),
        (b"{", "not confirmed"),
        (TimeoutError(), "not confirmed"),
        (urllib.error.HTTPError("", 400, "", None, None), "refused the graph"),  # type: ignore[arg-type]
        (urllib.error.HTTPError("", 500, "", None, None), "not confirmed"),  # type: ignore[arg-type]
    ],
)
def test_the_real_send_goes_to_loopback_once_with_our_id(answer, text) -> None:
    comfy, seen = helper.Comfy(8188), []

    def fake_open(request, timeout):
        seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)

    comfy._open = fake_open
    if text is None:
        comfy.send({"1": {}}, UNKNOWN_ID)
    else:
        with pytest.raises(helper.HelperError, match=text):
            comfy.send({"1": {}}, UNKNOWN_ID)
    assert [request.full_url for request in seen] == ["http://127.0.0.1:8188/prompt"]
    assert json.loads(seen[0].data) == {"prompt": {"1": {}}, "prompt_id": UNKNOWN_ID}


# -- 5: the receipt and the picture --------------------------------------------------------------


def test_the_finished_picture_passes_the_pcs_own_checks(mac) -> None:
    request = _compile()
    mac.submit(request)
    _refused(mac.ask("fetch", prompt_id=request.prompt_id), "no finished picture")
    mac.comfy.finish()
    _, body = mac.ask("lookup", prompt_id=request.prompt_id)
    assert len(body) <= MAX_ANSWER_BYTES
    answer = read_receipt(request, body)
    assert answer is not None
    receipt, picture = answer
    assert receipt.outcome is ReceiptOutcome.SUCCEEDED
    assert picture is not None and picture.name == f"{request.output_prefix}_00001_.png"
    header, png = mac.ask("fetch", prompt_id=request.prompt_id)
    assert header["answer"] == "picture"
    verify_picture(request, picture, png)
    with pytest.raises(MacImageRefusal):
        read_receipt(_compile("attempt-2"), body)


def test_a_failed_render_is_a_failed_receipt(mac) -> None:
    request = _compile()
    mac.submit(request)
    mac.comfy.finish("error")
    answer = read_receipt(request, mac.ask("lookup", prompt_id=request.prompt_id)[1])
    assert answer is not None
    assert answer[0].outcome is ReceiptOutcome.FAILED and answer[1] is None
    _refused(mac.ask("fetch", prompt_id=request.prompt_id), "no finished picture")


@pytest.mark.parametrize(
    "fault", ["two", "none", "second number", "temp", "elsewhere", "other node"]
)
def test_anything_but_the_one_expected_picture_is_refused(mac, fault) -> None:
    request = _compile()
    mac.submit(request)
    mac.comfy.finish()
    entry = mac.comfy.history[request.prompt_id]
    images = entry["outputs"]["9"]["images"]
    if fault == "two":
        images.append(dict(images[0]))
    elif fault == "none":
        images.clear()
    elif fault == "second number":
        images[0]["filename"] = images[0]["filename"].replace("_00001_", "_00002_")
    elif fault == "temp":
        images[0]["type"] = "temp"
    elif fault == "elsewhere":
        images[0]["subfolder"] = "../.."
    else:
        entry["outputs"]["8"] = entry["outputs"].pop("9")
    for op in ("lookup", "fetch"):
        _refused(mac.ask(op, prompt_id=request.prompt_id), "exactly the one expected picture")


def test_a_missing_empty_or_oversized_picture_file_is_refused(mac, monkeypatch) -> None:
    request = _compile()
    mac.submit(request)
    mac.comfy.finish()
    path = mac.root / "comfy" / "output" / f"{request.output_prefix}_00001_.png"
    monkeypatch.setattr(helper, "MAX_PICTURE", 10)
    _refused(mac.ask("fetch", prompt_id=request.prompt_id), "too large")
    path.write_bytes(b"")
    _refused(mac.ask("lookup", prompt_id=request.prompt_id), "empty")
    path.unlink()
    _refused(mac.ask("lookup", prompt_id=request.prompt_id), "missing")


def test_another_graph_under_our_id_or_an_unclear_outcome_proves_nothing(mac) -> None:
    request = _compile()
    mac.submit(request)
    mac.comfy.finish()
    entry = mac.comfy.history[request.prompt_id]
    entry["status"] = {"status_str": "success", "completed": False}
    _refused(mac.ask("lookup", prompt_id=request.prompt_id), "Unknown ComfyUI outcome")
    entry["prompt"][2]["7"]["inputs"]["seed"] = 8
    _refused(mac.ask("lookup", prompt_id=request.prompt_id), "another request")


# -- 7: the video helper is untouched ------------------------------------------------------------


def test_the_approved_video_helper_is_unchanged() -> None:
    """Its hash is its approval on the Mac. Changing the file on purpose needs a new approval."""
    assert sha256(SOURCE.with_name("stablenew_mac_node.py").read_bytes()) == (
        "af332690e5df7fab8f025c934778d4d2e792af79e14be7a8c513d465cff713b7"
    )
