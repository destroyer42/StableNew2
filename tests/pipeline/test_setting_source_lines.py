"""UXM-05: the words of "What will run, and why"."""

from __future__ import annotations

from src.pipeline.setting_source_lines import NOT_RECORDED, SHORT_LINES, source_lines
from src.pipeline.setting_sources import (
    APP,
    CHANGED,
    DRAWN,
    LEFT_OUT,
    PACK,
    PAGE,
    PROGRAM,
    RECIPE,
    RULES,
    Source,
)


def test_each_kind_of_source_reads_as_the_approved_design_says() -> None:
    lines = source_lines(
        [
            {
                "cfg_scale": Source(5.5, CHANGED, 7.0, PACK),
                "steps": Source(28, RECIPE, 30, PACK),
                "adetailer": Source(True, PAGE),
                "global_negative": Source(True, APP),
                "sampler": Source("Euler", PACK),
                "clip_skip": Source(2, PROGRAM),
            }
        ]
    )
    assert lines.short == (
        "CFG 5.5: changed here (the pack says 7)",
        "Steps 28: the model's recipe (the pack says 30)",
        "Face pass on: from the Pipeline page",
        "Global negative words added: from the app's settings",
        "2 more settings come from the pack, the program or the app's settings.",
    )
    assert "Sampler Euler: the pack" in lines.full and "CLIP skip 2: the program" in lines.full


def test_replaced_and_ignored_settings_come_first() -> None:
    lines = source_lines(
        [
            {
                "steps": Source(28, CHANGED),
                "negative_prompt": Source(True, PACK, unused=True),
                "cfg_scale": Source(1.0, RULES, 5.5, PAGE),
                "loras_left_out": Source(("other",), LEFT_OUT),
            }
        ]
    )
    assert lines.short == (
        "Negative prompt: not used by this model",
        "CFG 1: replaced by the model's rules (you set 5.5)",
        "LoRAs left out other: do not fit this model",
        "Steps 28: changed here",
    )


def test_the_short_list_is_cut_and_says_how_much_is_missing() -> None:
    names = ("model", "sampler", "scheduler", "steps", "cfg_scale", "seed", "clip_skip", "vae")
    sources = {name: Source(f"v{index}", CHANGED) for index, name in enumerate(names)}
    sources.update(hires=Source(True, CHANGED), refiner=Source(True, CHANGED))
    lines = source_lines([sources])

    assert len(lines.short) == SHORT_LINES + 1
    assert lines.short[-1] == "and 2 more"
    assert len(lines.full) == 10


def test_width_and_height_are_one_size_unless_two_layers_gave_them() -> None:
    both = {"width": Source(1024, PAGE, 832, PACK), "height": Source(1024, PAGE, 1216, PACK)}
    assert source_lines([both]).short == (
        "Size 1024 x 1024: from the Pipeline page (the pack says 832 x 1216)",
    )

    split = {"width": Source(896, CHANGED), "height": Source(1216, PACK)}
    assert source_lines([split]).full == ("Width 896: changed here", "Height 1216: the pack")


def test_pictures_that_differ_say_so() -> None:
    first = {"steps": Source(20, CHANGED), "cfg_scale": Source(7.0, CHANGED)}
    second = {"steps": Source(30, CHANGED), "cfg_scale": Source(7.0, CHANGED)}
    assert source_lines([first, second]).short == (
        "Steps: differs per picture",
        "CFG 7: changed here",
    )


def test_a_job_without_a_map_is_never_given_a_guess() -> None:
    assert source_lines([None]).short == (NOT_RECORDED,)
    assert source_lines([]).short == ()
    mixed = source_lines([{"steps": Source(20, CHANGED)}, None])
    assert mixed.short == ("Steps 20: changed here", "1 job: source not recorded.")


def test_hidden_content_mode_hides_lora_names() -> None:
    sources = {
        "recipe_loras": Source(("secret-name", "other"), RECIPE),
        "loras_left_out": Source(("private-one",), LEFT_OUT),
    }
    hidden = source_lines([sources], visible=False)
    text = " ".join(hidden.short + hidden.full)

    assert "secret-name" not in text and "private-one" not in text
    assert "Recipe LoRAs 2 (names hidden): the model's recipe" in hidden.short
    assert "secret-name" in " ".join(source_lines([sources]).short)


def test_a_switch_that_is_off_is_news_only_when_it_was_on() -> None:
    assert source_lines([{"adetailer": Source(False, PAGE)}]).short == ()
    turned_off = source_lines([{"adetailer": Source(False, PAGE, True, PACK)}])
    assert turned_off.short == ("Face pass off: from the Pipeline page (the pack says on)",)


def test_a_drawn_seed_is_not_shown_as_a_number() -> None:
    assert source_lines([{"seed": Source(-1, DRAWN)}]).full == ("Seed: drawn for each picture",)
