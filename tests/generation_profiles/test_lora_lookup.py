"""LORA-SCAN-NEW: one press looks up every LoRA without a label. A made-up service, made-up files, no network."""

from __future__ import annotations

import hashlib
import json
import struct
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from src.assets import AssetKind, AssetRegistry
from src.generation_profiles import lora_lookup
from src.generation_profiles.evidence_refresh import EvidenceRefresh
from src.generation_profiles.lora_lookup import LoraLabelDesk, look_up
from src.image_backends.lora_labels import BY_HAND, family_by_id, label_of, write_label


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def pc(tmp_path):
    folder = tmp_path / "webui" / "models" / "Lora"
    folder.mkdir(parents=True)
    registry = AssetRegistry(tmp_path / "webui", cache_path=tmp_path / "state" / "assets.json")
    clock, asked = Clock(), []
    answers = {}

    def add(name: str, base_model=None, **extra):
        header = json.dumps({"__metadata__": {}}).encode()
        path = folder / f"{name}.safetensors"
        path.write_bytes(struct.pack("<Q", len(header)) + header + name.encode())
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if base_model:
            files = [{"hashes": {"SHA256": sha.upper()}}]
            answers[sha] = {"baseModel": base_model, "files": files, **extra}
        return path

    def get(url: str):
        asked.append(url)
        answer = answers.get(url.rsplit("/", 1)[-1].lower())
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise HTTPError(url, 404, "not found", {}, None)
        return answer

    def run(**options):
        service = EvidenceRefresh(get, clock=clock, trained_words=True)
        return look_up(registry, service, sleep=clock.sleep, **options)

    def label(path):
        records = registry.refresh(kinds={AssetKind.LORA}).snapshot.records_for(AssetKind.LORA)
        return next(
            label_of(one, path) for one in records for at in one.locations if at.path == path
        )

    return SimpleNamespace(
        add=add, run=run, label=label, asked=asked, answers=answers, registry=registry, get=get
    )


def sha_of(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_known_file_gets_its_label_and_words_and_only_its_hash_is_sent(pc):
    path = pc.add("made-up style", "Pony", trainedWords=["misty"])
    labelled = pc.add("has one")
    write_label(labelled, "SDXL 1.0", BY_HAND)
    before = path.read_bytes()

    assert pc.run() == "1 of 1 new LoRAs labelled."

    [url] = pc.asked  # the labelled one is not asked about
    assert url.lower().endswith("/" + sha_of(path))
    assert "made" not in url and "style" not in url
    assert path.read_bytes() == before
    assert json.loads(path.with_suffix(".civitai.info").read_text())["trainedWords"] == ["misty"]
    assert pc.label(path).words == "Pony (SDXL) (looked up online)"
    assert pc.label(labelled).source == BY_HAND
    assert pc.run() == "Every LoRA has a label already." and len(pc.asked) == 1


def test_an_unknown_file_stays_without_a_label(pc):
    path = pc.add("nobody knows it")
    assert pc.run().endswith(lora_lookup.UNKNOWN.format(count=1))
    assert pc.label(path).missing and not path.with_suffix(".civitai.info").exists()


def test_offline_is_one_sentence_and_stops_after_two(pc):
    for name in ("one", "two", "three"):
        pc.answers[sha_of(pc.add(name))] = OSError("offline")
    assert pc.run() == f"0 of 3 new LoRAs labelled. {lora_lookup.OFFLINE}"
    assert len(pc.asked) == 2


def test_a_long_rate_limit_is_one_sentence(pc):
    path = pc.add("busy")
    pc.answers[sha_of(path)] = HTTPError("u", 429, "wait", {"Retry-After": "3600"}, None)
    assert pc.run() == f"0 of 1 new LoRAs labelled. {lora_lookup.RATE_LIMIT}"


def test_stop_keeps_what_is_written(pc):
    for name in ("one", "two"):
        pc.add(name, "SDXL 1.0")
    assert pc.run(stopped=lambda: bool(pc.asked)).endswith("Stopped.")
    assert len(pc.asked) == 1
    assert "Stopped." in pc.run(stopped=lambda: True) and len(pc.asked) == 1


def test_the_desk_runs_one_lookup_and_tells_its_listeners(pc):
    path = pc.add("made-up style", "Flux.1 D")
    work, heard = [], []
    desk = LoraLabelDesk(
        lambda: pc.registry,
        lambda: EvidenceRefresh(pc.get, clock=lambda: 0.0, trained_words=True),
        work.append,
    )
    forget = desk.listen(lambda: heard.append(desk.state.running))

    assert desk.start() and not desk.start()
    assert desk.state.running and len(work) == 1
    work.pop()()
    assert heard == [False] and desk.changes == 1 and not desk.state.running
    assert desk.state.text == "1 of 1 new LoRAs labelled."

    assert desk.set_family(path, family_by_id("sdxl")) == "Labelled for SDXL."
    assert len(heard) == 2 and pc.label(path).source == BY_HAND
    forget()
    own = SimpleNamespace(embedded_metadata={"ss_base_model_version": "flux1"})
    assert "FLUX.1" in desk.set_family(path, family_by_id("sdxl"), record=own)
    assert len(heard) == 2
