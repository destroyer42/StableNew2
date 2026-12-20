"""IMG-LORA-IDEOGRAM4: the file rule, the prompt without its tag, the worker's LoRA step and the backend request."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.assets.compatibility import CompatibilityStatus, ModelFamily
from src.image_backends import diffusers_ideogram4_profile as profiles
from src.image_backends.diffusers_ideogram4_lora_step import ADAPTER_NAME
from src.image_backends.diffusers_ideogram4_worker import run_job
from src.image_backends.diffusers_lora_admission import Ideogram4LoraAdmission
from src.image_backends.forge_klein_lora import (
    KleinLoraStatus,
    classify_lora_fit,
    unavailable_decision,
)
from src.image_backends.ideogram4_lora import IDEOGRAM4_RULE, strip_lora_tags
from tests.helpers import ideogram4_fakes as fakes
from tests.image_backends import test_diffusers_backend_120 as base

V4, V5 = profiles.IDEOGRAM4_PROFILE_V4, profiles.IDEOGRAM4_PROFILE_V5
LAYERS = ("layers.0.attention.to_q", "layers.0.feed_forward.w1")
TAG = "<lora:style:0.8>"


def _record(value=None, family=None, sha="b" * 64):
    metadata = {} if value is None else {"ss_base_model_version": value}
    status = CompatibilityStatus.RESOLVED if family else CompatibilityStatus.UNKNOWN
    return SimpleNamespace(
        sha256=sha,
        embedded_metadata=metadata,
        locations=(),
        compatibility=SimpleNamespace(status=status, family=family),
    )


@pytest.mark.parametrize(
    ("value", "family", "status"),
    [
        ("ideogram4", None, "compatible"),
        ("Ideogram 4", None, "compatible"),
        ("ideogram-ai/ideogram-4-fp8", None, "compatible"),
        ("ideogram4.6", None, "incompatible"),
        ("Ideogram 4.6", None, "incompatible"),
        ("ideogram46", None, "incompatible"),
        ("ideogram-ai/ideogram-4.6", None, "incompatible"),
        ("ideogram_4_6", None, "unverified"),
        ("ideogram3", None, "incompatible"),
        ("ideogram", None, "unverified"),
        ("flux1_dev", None, "incompatible"),
        ("SDXL 1.0", ModelFamily.SDXL, "incompatible"),
        (None, None, "unverified"),
    ],
)
def test_only_a_file_that_names_ideogram_4_fits(value, family, status) -> None:
    decision = classify_lora_fit(IDEOGRAM4_RULE, "style", _record(value, family))
    assert decision.status is KleinLoraStatus(status)
    assert decision.runnable is (status == "compatible")
    if status == "unverified":
        assert '{"baseModel": "Ideogram 4"}' in decision.reason


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("a  quiet room, ", "a  quiet room, "),  # no tag: byte for byte
        (f"a quiet room {TAG}", "a quiet room"),
        (f"{TAG} a quiet room", "a quiet room"),
        (f"a room, {TAG}, soft light", "a room, soft light"),
        (f'{{"high_level_description":  "x"}} {TAG}', '{"high_level_description":  "x"}'),
    ],
)
def test_the_caption_text_has_no_tag(prompt, expected) -> None:
    assert strip_lora_tags(prompt) == expected


def test_v5_takes_one_lora_and_older_versions_none() -> None:
    assert [p.max_loras for p in profiles.IDEOGRAM4_PROFILES] == [0, 0, 0, 0, 1]
    profiles.validate_ideogram4_config({}, prompt=f"a room {TAG}", profile=V5)
    with pytest.raises(profiles.Ideogram4ProfileError, match="does not support LoRA"):
        profiles.validate_ideogram4_config({}, prompt=f"a room {TAG}", profile=V4)
    for tags in (TAG * 2, "<lora:style:0>", "<lora:style:2.1>", "<lora:style>"):
        with pytest.raises(profiles.Ideogram4ProfileError, match="LoRA"):
            profiles.validate_ideogram4_config({}, prompt=f"a room {tags}", profile=V5)


def _lora_file(folder: Path, *keys: str) -> Path:
    keys = keys or tuple(f"transformer.{n}.lora_{s}.weight" for n in LAYERS for s in "AB")
    header = json.dumps(
        {k: {"dtype": "F32", "shape": [0], "data_offsets": [0, 0]} for k in keys}
    ).encode()
    path = folder / "style.safetensors"
    path.write_bytes(len(header).to_bytes(8, "little") + header)
    return path


class _Admission(Ideogram4LoraAdmission):
    """The real check over one made-up file."""

    def __init__(self, path: Path, base_model="ideogram4", peft=True) -> None:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()

        class Files:
            rule = IDEOGRAM4_RULE

            def for_rule(self, rule):
                assert rule is IDEOGRAM4_RULE
                return self

            def __call__(self, name):
                if name != "style":
                    return unavailable_decision(name, "not found")
                return classify_lora_fit(IDEOGRAM4_RULE, name, _record(base_model, sha=digest))

            def locations_for(self, _name):
                return (str(path),)

        super().__init__(Files(), lambda _name: object() if peft else None)


@pytest.fixture
def lora_pipe(monkeypatch):
    """Give the fake pipeline Diffusers' LoRA calls; ``skip`` names layers it fails to add (only a warning there)."""

    seen = SimpleNamespace(skip=(), calls=[])

    def lora_state_dict(self, folder, *, weight_name, local_files_only):
        data = (Path(folder) / weight_name).read_bytes()
        return dict.fromkeys(json.loads(data[8 : 8 + int.from_bytes(data[:8], "little")]))

    def load_lora_weights(self, folder, *, adapter_name, weight_name, local_files_only):
        assert local_files_only and self.transformer.device == "cpu"
        self.world.events.append("lora:load")
        added = [n for n in LAYERS if n not in seen.skip]
        self.transformer.named_modules = lambda: [
            ("", self.transformer),
            *((n, SimpleNamespace(lora_A={adapter_name: object()})) for n in added),
        ]

    def set_adapters(self, names, weights):
        seen.calls.append((names, weights))

    for method in (lora_state_dict, load_lora_weights, set_adapters):
        monkeypatch.setattr(fakes.FakePipe, method.__name__, method, raising=False)
    return seen


def _backend(tmp_path: Path, admission, runner=None):
    made = base.backend(tmp_path, runner)
    made._loras = admission
    return made


def _request(tmp_path: Path, prompt: str, profile=V5):
    options = {"image": {"backend_id": "diffusers", "model_profile": profile.reference()}}
    return base.request(tmp_path, prompt=prompt, backend_options=options)


def test_a_job_with_a_lora_loads_it_before_encoding_and_records_it(tmp_path, lora_pipe) -> None:
    path = _lora_file(tmp_path)
    runner = base.FakeRunner()
    result = _backend(tmp_path, _Admission(path), runner).execute(
        base.Pipeline(), _request(tmp_path, f"A teapot on a table. {TAG}")
    )
    assert lora_pipe.calls == [([ADAPTER_NAME], [0.8])]
    events = runner.world.events
    assert events.index("lora:load") < next(
        i for i, e in enumerate(events) if e.startswith("encode:")
    )
    stage = result.raw_result
    [lora] = stage["ideogram4"]["loras"]
    assert (lora["path"], lora["weight"], lora["layers"]) == (str(path.resolve()), 0.8, 2)
    assert lora["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = json.loads(Path(stage["manifest_path"]).read_text(encoding="utf-8"))
    assert manifest["ideogram4"]["loras"] == [lora]
    assert TAG in manifest["final_prompt"]
    assert "lora" not in manifest["ideogram4"]["caption_json"].lower()


def _child_request(tmp_path, monkeypatch, prompt, profile, path):
    """The request file the parent writes for this prompt."""

    written = {}

    def runner(args, **_kwargs):
        written.update(json.loads((Path(args[3]) / "request.json").read_text(encoding="utf-8")))
        raise RuntimeError("stop after the request")

    with pytest.raises(RuntimeError, match="stop after"):
        _backend(tmp_path, _Admission(path), runner).execute(
            base.Pipeline(), _request(tmp_path, prompt, profile)
        )
    return written


def test_the_request_without_a_lora_is_the_old_one(tmp_path, monkeypatch) -> None:
    path = _lora_file(tmp_path)
    plain = "A teapot on a table."
    old = _child_request(tmp_path, monkeypatch, plain, V4, path)
    assert _child_request(tmp_path, monkeypatch, plain, V5, path) == old
    with_lora = _child_request(tmp_path, monkeypatch, f"{plain} {TAG}", V5, path)
    lora = with_lora.pop("lora")
    assert with_lora == old  # the same caption too
    assert set(lora) == {"path", "sha256", "weight"}


@pytest.mark.parametrize(
    ("base_model", "peft", "message"),
    [
        ("ideogram4.6", True, "names a different model"),
        (None, True, "does not say it was made for Ideogram 4"),
        ("ideogram4", False, "'peft', which is not installed"),
    ],
)
def test_a_refusal_comes_before_the_gpu_is_used(tmp_path, base_model, peft, message) -> None:
    admission = _Admission(_lora_file(tmp_path), base_model, peft)
    transition = base.FakeTransition()
    backend = base.backend(tmp_path, transition=transition)
    backend._loras = admission
    with pytest.raises(profiles.Ideogram4ProfileError, match=message):
        backend.execute(base.Pipeline(), _request(tmp_path, f"A teapot. {TAG}"))
    assert not list((tmp_path / "jobs").iterdir())
    if not peft:  # a job without a LoRA never asks for it
        assert admission.resolve(V5, "A teapot.") is None


def _run_worker(tmp_path, monkeypatch, file, **changes):
    request = _child_request(tmp_path, monkeypatch, f"A teapot. {TAG}", V5, file)
    request["lora"].update(changes)
    job = tmp_path / "job"
    job.mkdir()
    (job / "request.json").write_text(json.dumps(request), encoding="utf-8")
    asked = []
    run_job(job, fakes.fake_loader(), lambda packages: asked.append(packages) or [])
    assert all("peft" in packages for packages in asked)
    return json.loads((job / "result.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("skip", [LAYERS, LAYERS[:1]])
def test_the_worker_stops_when_layers_were_not_added(
    tmp_path, monkeypatch, lora_pipe, skip
) -> None:
    lora_pipe.skip = skip
    result = _run_worker(tmp_path, monkeypatch, _lora_file(tmp_path))
    assert (result["ok"], result["code"]) == (False, "lora_invalid")
    assert f"{len(skip)} of its 2 layers were not added" in result["message"]
    assert lora_pipe.calls == []


@pytest.mark.parametrize(
    ("keys", "message"),
    [
        (("transformer.layers.0.x.dora_scale",), "DoRA"),
        (("text_encoder.layers.0.lora_A.weight",), "do not belong"),
        (("transformer.layers.0.x.lora_A.weight",), "no complete"),
    ],
)
def test_the_worker_refuses_a_file_it_cannot_apply_whole(
    tmp_path, monkeypatch, lora_pipe, keys, message
) -> None:
    result = _run_worker(tmp_path, monkeypatch, _lora_file(tmp_path, *keys))
    assert result["code"] == "lora_invalid" and message in result["message"]


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"sha256": "0" * 64}, "lora_invalid"),
        ({"weight": 0}, "request_invalid"),
        ({"weight": math.inf}, "request_invalid"),
        ({"path": "style.safetensors"}, "request_invalid"),
    ],
)
def test_the_worker_checks_the_request_itself(
    tmp_path, monkeypatch, lora_pipe, changes, code
) -> None:
    result = _run_worker(tmp_path, monkeypatch, _lora_file(tmp_path), **changes)
    assert result["code"] == code
