"""A job's embeddings on ComfyUI: every stage with words applies them (CPU only: no ComfyUI, model or GPU)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from src.image_backends import ImageBackendRegistry
from src.image_backends.comfy_sdxl_assets import SdxlAssetResolver
from src.image_backends.comfy_sdxl_embeddings import record_context, with_installed_embeddings
from src.image_backends.comfy_sdxl_mapping import EmbeddingRef, embedding_name, translate_prompt
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.pipeline_runner import PipelineRunner
from tests.helpers.comfy_image_fakes import Pipeline
from tests.image_backends import test_comfy_sdxl_backend_381 as base
from tests.image_backends.test_comfy_sdxl_backend_381 import _config, _NoWebUIPipeline, make_backend
from tests.image_backends.test_comfy_sdxl_img2img import Client, _request

pytestmark = pytest.mark.usefixtures("isolated_cwd")
comfy_default = base.comfy_default  # the fixture

GOOD, BAD = "GoodLight", "bad_hands"


class Models(base.Models):
    """The usual fake files plus an embeddings folder with two installed names."""

    def __init__(self, tmp_path: Path, names: tuple[str, ...] = (GOOD, BAD)) -> None:
        super().__init__(tmp_path)
        self.embeddings = self.comfy / "embeddings"
        (self.embeddings / "sub").mkdir(parents=True)
        for index, name in enumerate(names):
            folder = self.embeddings / "sub" if index else self.embeddings
            (folder / f"{name}.safetensors").write_bytes(b"x")
        (self.embeddings / "notes.txt").write_text("not an embedding", encoding="utf-8")

    def resolver(self) -> SdxlAssetResolver:
        usual = super().resolver()._folders
        return replace_folders(super().resolver(), {**usual(), "embeddings": [self.embeddings]})


def replace_folders(resolver: SdxlAssetResolver, folders: dict[str, Any]) -> SdxlAssetResolver:
    resolver._folders = lambda: folders
    return resolver


def _record(positive: tuple[str, ...], negative: tuple[str, ...], **config: Any) -> Any:
    record = JobBuilderV2(time_fn=lambda: 1, id_fn=lambda: "embedding-e2e").build_jobs(
        base_config=_config(**config)
    )[0]
    names = replace(record.provenance, positive_embeddings=positive, negative_embeddings=negative)
    return replace(record, provenance=names)


def _texts(client: Any) -> tuple[str, str]:
    graph = client.payloads[-1]["prompt"]
    return graph["4"]["inputs"]["text"], graph["5"]["inputs"]["text"]


def test_a_record_with_an_embedding_in_both_prompts_reaches_the_graph(
    tmp_path: Path, comfy_default: None
) -> None:
    record = _record(
        (f"({GOOD}:1.2)",),
        (BAD,),
        prompt=f"({GOOD}:1.2) a lighthouse at dusk",
        negative_prompt=f"{BAD}, blurry",
    )
    backend, client, *_ = make_backend(tmp_path, Models(tmp_path))
    registry = ImageBackendRegistry()
    registry.register(backend)
    runner = PipelineRunner(
        Mock(), Mock(), runs_base_dir=str(tmp_path / "runs"), image_backend_registry=registry
    )
    runner._pipeline = _NoWebUIPipeline()

    result = runner.run_njr(record)

    assert result.success is True, result.error
    assert _texts(client) == (
        f"(embedding:{GOOD}:1.2) a lighthouse at dusk",
        f"embedding:{BAD}, blurry",
    )


def test_picture_to_picture_applies_installed_names_it_only_finds_in_the_words(
    tmp_path: Path,
) -> None:
    client = Client()
    backend, *_ = make_backend(tmp_path, Models(tmp_path), client)

    result = backend.execute(
        Pipeline(),
        _request(tmp_path, prompt=f"a castle, {GOOD.lower()}", negative_prompt=f"lowres,{BAD}"),
    )

    assert result is not None and "notices" not in result.backend_metadata
    assert _texts(client) == (f"a castle, embedding:{GOOD}", f"lowres, embedding:{BAD}")


def test_the_face_pass_applies_them_to_its_own_words(tmp_path: Path) -> None:
    pytest.importorskip("cv2")
    from tests.image_backends.test_comfy_face_pass import ONE, Run, _settings

    run = Run(tmp_path, face=ONE, models=Models(tmp_path))
    run.execute(
        _settings(
            adetailer_prompt=f"a calm face, {GOOD}", adetailer_negative_prompt=f"{BAD}, blurry"
        )
    )

    positive, negative = _texts(run.client)
    assert f"embedding:{GOOD}" in positive and f"embedding:{BAD}" in negative


def test_a_missing_embedding_is_left_out_and_named_in_the_notices(tmp_path: Path) -> None:
    backend, client, *_ = make_backend(tmp_path, Models(tmp_path))
    pipeline = Pipeline()

    result = backend.execute(
        pipeline,
        base.request(
            tmp_path,
            prompt=f"a castle, (gone_one:1.1), {GOOD}",
            context_metadata={"provenance": {"positive_embeddings": ["(gone_one:1.1)", GOOD]}},
        ),
    )

    assert _texts(client)[0] == f"a castle, embedding:{GOOD}"
    notice = "The embedding gone_one is not installed, so its name was left out of the words."
    assert result.backend_metadata["notices"] == [notice]
    assert result.diagnostic_payload["notices"] == [notice]
    assert any(notice in str(item.get("stage_detail")) for item in pipeline.statuses)


def test_a_name_with_a_space_is_left_out_with_its_own_reason(tmp_path: Path) -> None:
    models = Models(tmp_path, ("two words",))
    installed = models.resolver().installed_embeddings()
    asked = base.request(
        tmp_path, context_metadata={"provenance": {"negative_embeddings": ["two words"]}}
    )

    request, notices = with_installed_embeddings(asked, installed)

    assert installed == {"two words": "two words"}
    assert notices == [
        "The embedding two words has a space in its file name, so its name was left out of the words."
    ]
    refs = request.context_metadata["provenance"]["negative_embeddings"]
    assert translate_prompt("two words, blurry", embedding_names=refs).text == "blurry"


def test_a_missing_list_of_folders_changes_nothing(tmp_path: Path) -> None:
    asked = base.request(tmp_path)
    assert base.Models(tmp_path).resolver().installed_embeddings() is None
    assert with_installed_embeddings(asked, None) == (asked, [])


def test_the_job_context_only_grows_when_the_record_names_embeddings(comfy_default: None) -> None:
    plain, named = _record((), ()), _record((GOOD,), ())

    assert record_context(plain) == {
        "job_id": plain.job_id,
        "provenance": thaw_json(plain.extra_metadata),
    }
    assert record_context(named)["provenance"] == {
        **thaw_json(named.extra_metadata),
        "positive_embeddings": [GOOD],
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("goodlight and more", "embedding:GoodLight and more"),
        ("a,GoodLight,b", "a, embedding:GoodLight, b"),
        ("(a, GoodLight)", "(a, embedding:GoodLight)"),
        ("((GoodLight))", "((embedding:GoodLight))"),
        ("(GoodLight:1.2), x", "(embedding:GoodLight:1.2), x"),
        ("embedding:GoodLight", "embedding:GoodLight"),
        ("<embedding:GoodLight>", "embedding:GoodLight"),
        ("<embedding:GoodLight:0.8> x", "(embedding:GoodLight:0.8) x"),
        ("GoodLight2 my_GoodLight", "GoodLight2 my_GoodLight"),
        ("GoodLight GoodLight XL", "embedding:GoodLight embedding:GoodLight XL"),
        ("(gone:1.1), sky", "sky"),
        ("sky, gone", "sky"),
    ],
)
def test_names_in_a_text(text: str, expected: str) -> None:
    refs = [EmbeddingRef(GOOD), EmbeddingRef("gone", installed=False)]
    assert translate_prompt(text, embedding_names=refs).text == expected


def test_a_longer_name_wins_over_the_one_it_starts_with() -> None:
    text = translate_prompt("light-v2, light", embedding_names=["light", "light-v2"]).text
    assert text == "embedding:light-v2, embedding:light"


def test_the_bare_name_of_a_recorded_invocation() -> None:
    assert [embedding_name(item) for item in (GOOD, f"({GOOD}:1.20)", " x ", None)] == [
        GOOD,
        GOOD,
        "x",
        "",
    ]
