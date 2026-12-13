"""PHONE-UX-02: one set of tokens for colour, type, spacing and target size, in the ``:root`` block of ``core.css``."""

from __future__ import annotations

import re

from tests.review_gateway_service.conftest import GATEWAY_ROOT

STATIC = GATEWAY_ROOT / "review_gateway" / "static"
#: Colour literals outside the token block, in all the stylesheets. It may only fall.
LITERALS_ALLOWED = 0
LITERAL = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\(|:\s*(?:white|black)\b")
ROOT = re.compile(r":root\s*\{(?P<body>[^}]*--bg:[^}]*)\}")


def stylesheets() -> dict[str, str]:
    """Each stylesheet without its comments."""

    return {
        path.relative_to(STATIC).as_posix(): re.sub(
            r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.DOTALL
        )
        for path in sorted(STATIC.rglob("*.css"))
    }


def tokens() -> dict[str, str]:
    body = ROOT.search(stylesheets()["core/core.css"])["body"]
    return dict(re.findall(r"(--[\w-]+):\s*([^;]+);", body))


def luminance(colour: str) -> float:
    digits = colour.lstrip("#")
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    parts = [int(digits[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(one: str, other: str) -> float:
    high, low = sorted((luminance(one), luminance(other)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_labels_on_the_filled_controls_can_be_read() -> None:
    found = tokens()
    for fill in ("--keep", "--delete", "--accent"):
        assert contrast(found["--on-fill"], found[fill]) >= 4.5, fill
    assert contrast(found["--on-favorite"], found["--favorite"]) >= 4.5


def test_a_controls_edge_stands_out_from_the_ground() -> None:
    found = tokens()
    assert contrast(found["--border"], found["--bg"]) >= 3


def test_a_rule_that_fills_a_control_says_what_colour_its_words_are() -> None:
    for name, css in stylesheets().items():
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            fill = re.search(r"(?<![-\w])background: var\(--(keep|delete|accent|favorite)\)", body)
            if fill:
                word = "--on-favorite" if fill[1] == "favorite" else "--on-fill"
                assert f"color: var({word})" in body, (name, selector.strip())


def test_text_has_five_sizes_and_none_is_under_12px() -> None:
    sizes = {name: value for name, value in tokens().items() if name.startswith("--text-")}
    pixels = sorted(float(value.removesuffix("rem")) * 16 for value in sizes.values())
    assert pixels == [12, 14, 16, 18, 22]
    for name, css in stylesheets().items():
        for value in re.findall(r"font-size:\s*([^;}]+)", css):
            assert value.strip() in {f"var({size})" for size in sizes}, (name, value)
        for value in re.findall(r"(?<![-\w])font:\s*([^;}]+)", css):
            assert value == "inherit" or value.startswith("var(--text-"), (name, value)


def test_colour_literals_stay_in_the_token_block() -> None:
    found = {}
    for name, css in stylesheets().items():
        outside = ROOT.sub("", css) if name == "core/core.css" else css
        if LITERAL.search(outside):
            found[name] = LITERAL.findall(outside)
    count = sum(len(hits) for hits in found.values())
    assert count <= LITERALS_ALLOWED, f"use a token from core.css's :root: {found}"
    assert count == LITERALS_ALLOWED, "the count fell: lower LITERALS_ALLOWED to match"
