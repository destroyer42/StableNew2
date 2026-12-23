"""PHONE-PICTURE-TOOLS slice 2 in a real browser: paint over a part of a picture with a finger and say what goes there.

- the tool is there only when the PC publishes its "paint_part" section, and greyed with the PC's reason;
- one finger paints and never scrolls the page; two fingers zoom and move and never paint; Erase, Undo and Clear work;
- what is painted survives a turned phone, Back, and a closed sheet;
- the mask the PC draws from what was sent is what the screen showed, pixel by pixel.

``STABLENEW_PHONE_SHOTS=<folder>`` also writes a picture of each screen.
"""

from __future__ import annotations

import io
import math
from importlib.util import find_spec
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pinch, touch, wait_for
from tests.phone_e2e.sizes import LANDSCAPE, OWNER, PICTURE, SIZES, viewport
from tests.phone_e2e.test_create_from_item import open_picker
from tests.phone_e2e.test_phone_replay_job import put_section
from tests.phone_e2e.test_use_picture import MODELS, REVISION, asked, number, publish, shot, summary
from tests.review_gateway_service.labels_file import label

WHY = "The PC has no checkpoint that can change a part of a picture."
FORM = {
    "action": "use_picture",
    "settings_version": 1,
    "settings": [
        {"key": "tool", "label": "Tool", "kind": "fixed", "default": "part"},
        {"key": "positive", "label": "Words", "kind": "text", "max_length": 4000},
        {
            "key": "checkpoint",
            "label": "Model",
            "kind": "choice",
            "choices": MODELS,
            "default": "b" * 16,
        },
        number("denoise", "Denoise", 1, 0.45),
    ],
}
_PAINTED = """canvas => {
  const { width, height } = canvas;
  const data = canvas.getContext("2d").getImageData(0, 0, width, height).data;
  let bits = "";
  for (let i = 3; i < data.length; i += 4) bits += data[i] > 127 ? "1" : "0";
  return { width, height, bits };
}"""
_SCROLLED = "[scrollY, document.querySelector('.sheet-body').scrollTop]"


def open_tools(phone: Any, gateway: Any, *, why: str = "", there: bool = True) -> None:
    gateway.publish("one")
    publish(gateway)
    body = {"available": not why, "why": why, "models": [] if why else MODELS}
    put_section(gateway, "paint_part", body)
    if there:
        gateway.outbox_page()
    open_picker(phone, gateway, "use_picture")
    hook(phone, "start.pick").click()
    hook(phone, "create.do-use_picture").click()
    expect(hook(phone, "usepicture.tools")).to_be_visible()


def open_part(phone: Any, gateway: Any) -> None:
    hook(phone, "usepicture.do-part").click()
    first = asked(gateway, "prepare", phone)
    assert first["action_request"]["params"] == {"step": "prepare", "settings": {"tool": "part"}}
    gateway.acknowledge(
        first["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "prompt_required", "settings": FORM},
    )
    ready(phone)


def ready(phone: Any) -> None:
    """The picture is there and has its shape, so a finger paints."""

    expect(hook(phone, "kit.draw-frame")).to_be_visible()
    phone.wait_for_function(
        """() => {
          const image = document.querySelector(".kit-draw-stage img");
          const canvas = document.querySelector(".kit-draw-stage canvas");
          return image?.naturalWidth && Math.abs(canvas.width / canvas.height - 2 / 3) < 0.02;
        }"""
    )


def frame(phone: Any) -> dict[str, float]:
    hook(phone, "kit.draw-frame").scroll_into_view_if_needed()
    return hook(phone, "kit.draw-frame").bounding_box()


def paint(phone: Any, *points: tuple[float, float]) -> None:
    """One finger along ``points``, fractions of the frame, in small steps (one point: a tap)."""

    box = frame(phone)
    path = [points[0]]
    for (ax, ay), (bx, by) in zip(points, points[1:], strict=False):
        path += [(ax + (bx - ax) * n / 8, ay + (by - ay) * n / 8) for n in range(1, 9)]
    touch(phone, [(box["x"] + x * box["width"], box["y"] + y * box["height"]) for x, y in path])


def painted(phone: Any) -> tuple[int, int, str]:
    found = hook(phone, "kit.draw-canvas").evaluate(_PAINTED)
    return found["width"], found["height"], found["bits"]


def share(phone: Any) -> float:
    """How much of the picture is painted."""

    width, height, bits = painted(phone)
    return bits.count("1") / (width * height)


def at(phone: Any, x: float, y: float) -> bool:
    width, height, bits = painted(phone)
    return bits[int(y * height) * width + int(x * width)] == "1"


def check(phone: Any, gateway: Any) -> dict[str, Any]:
    """Send the form; what the PC got."""

    hook(phone, "flow.check").click()

    def sent() -> bool:
        return "drawing" in asked(gateway, "prepare", phone)["action_request"]["params"]

    wait_for(sent, what="the request with the drawing", page=phone)
    return asked(gateway, "prepare", phone)


def follows_the_rule(drawing: dict[str, Any], width: int, height: int, bits: str) -> None:
    """A pixel is painted when its centre is within half the thickness of the line, the rule src/pipeline/drawn_strokes.py
    draws by. Every third pixel each way, but not the ones the edge itself runs through."""

    seen = {"0": 0, "1": 0}
    for row in range(0, height, 3):
        for column in range(0, width, 3):
            x, y, painted_here, sure = column + 0.5, row + 0.5, "0", True
            for stroke in drawing["strokes"]:
                points = [(a * width, b * height) for a, b in stroke["points"]]
                away = min(
                    _away(x, y, *a, *b) for a, b in zip(points, points[1:] or points, strict=False)
                )
                radius = stroke["size"] * min(width, height) / 2
                if abs(away - radius) < 1:
                    sure = False
                if away <= radius:
                    painted_here = "0" if stroke["tool"] == "erase" else "1"
            if sure:
                seen[painted_here] += 1
                assert bits[row * width + column] == painted_here, (column, row)
    assert min(seen.values()) > 500


def _away(x: float, y: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    along = ((x - ax) * dx + (y - ay) * dy) / ((dx * dx + dy * dy) or 1)
    along = min(max(along, 0), 1)
    return math.hypot(x - ax - along * dx, y - ay - along * dy)


def same_as_the_pc(drawing: dict[str, Any], width: int, height: int, bits: str) -> None:
    """The mask the PC draws, at the screen's size and at the picture's own, against what the screen showed: they may
    differ only in pixels the edge of the paint runs through."""

    if not (find_spec("numpy") and find_spec("PIL")):
        return  # CI's browser job has neither; ``follows_the_rule`` runs there and tests/pipeline holds the PC to it
    import numpy as np
    from PIL import Image

    from src.pipeline.drawn_strokes import draw_mask

    def drawn(size: tuple[int, int]) -> Any:
        return np.asarray(Image.open(io.BytesIO(draw_mask(drawing, size)))) > 0

    shown = (np.frombuffer(bits.encode(), np.uint8) == ord("1")).reshape(height, width)
    across, down = PICTURE
    rows = ((np.arange(down) + 0.5) / down * height).astype(int)
    columns = ((np.arange(across) + 0.5) / across * width).astype(int)
    sampled = shown[rows][:, columns]
    for mine, theirs in ((shown, drawn((width, height))), (sampled, drawn(PICTURE))):
        edge = np.zeros_like(theirs)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                edge |= np.roll(theirs, (dy, dx), (0, 1)) != theirs
        assert 0.05 < theirs.mean() < 0.6
        assert not ((mine != theirs) & ~edge).any()
        assert (mine != theirs).mean() < 0.01


def test_the_tool_waits_for_the_pcs_section(phone, gateway) -> None:
    gateway.publish("one")
    publish(gateway)
    open_picker(phone, gateway, "use_picture")
    hook(phone, "start.pick").click()
    hook(phone, "create.do-use_picture").click()

    expect(hook(phone, "usepicture.do-larger")).to_be_visible()
    expect(hook(phone, "usepicture.do-part")).to_have_count(0)


def test_a_pc_that_cannot_says_why(phone, gateway) -> None:
    open_tools(phone, gateway, why=WHY)

    expect(hook(phone, "usepicture.do-part")).to_have_attribute("aria-disabled", "true")
    expect(hook(phone, "usepicture.do-part")).to_contain_text(WHY)


@pytest.mark.parametrize("size", [*SIZES, LANDSCAPE[-1]])
def test_a_part_goes_from_a_finger_to_a_queued_request(phone, gateway, size) -> None:
    phone.set_viewport_size(viewport(size))
    open_tools(phone, gateway)
    shot(phone, f"part-1-tools-{size[0]}")
    open_part(phone, gateway)
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    hook(phone, "flow.check").click()
    expect(hook(phone, "core.sheet")).to_contain_text(label("usepicture.part_paint"))

    frame(phone)
    before = phone.evaluate(_SCROLLED)
    paint(phone, (0.2, 0.15), (0.6, 0.2), (0.3, 0.45))
    assert phone.evaluate(_SCROLLED) == before, "painting scrolled the page"
    hook(phone, "kit.draw-size").locator("[data-segment=small]").click()
    paint(phone, (0.8, 0.9), (0.8, 0.3))
    hook(phone, "kit.draw-tool").locator("[data-segment=erase]").click()
    paint(phone, (0.3, 0.3), (0.95, 0.35))
    shot(phone, f"part-2-painted-{size[0]}")
    if size in SIZES:  # held upright, Undo is in reach of the picture
        expect(hook(phone, "kit.draw-undo")).to_be_in_viewport(ratio=1)
    hook(phone, "usepicture.words").fill("a red door")
    shown = painted(phone)
    sent = check(phone, gateway)

    params = dict(sent["action_request"]["params"])
    drawing = params.pop("drawing")
    assert params == {
        "step": "prepare",
        "settings_version": 1,
        "settings": {"tool": "part", "positive": "a red door"},
    }
    assert [stroke["tool"] for stroke in drawing["strokes"]] == ["brush", "brush", "erase"]
    follows_the_rule(drawing, *shown)
    same_as_the_pc(drawing, *shown)

    gateway.acknowledge(sent["record_id"], receipt={"action_summary": summary(gateway, "part")})
    hook(phone, "flow.go").click()
    confirmed = asked(gateway, "confirm", phone)
    assert confirmed["action_request"]["params"] == {
        "step": "confirm",
        "prepared_record": sent["record_id"],
        "summary_revision": REVISION,
    }


def test_two_fingers_zoom_and_never_paint(phone, gateway) -> None:
    phone.set_viewport_size(viewport(OWNER))
    open_tools(phone, gateway)
    open_part(phone, gateway)
    expect(hook(phone, "kit.draw-whole")).to_be_hidden()
    box = frame(phone)

    pinch(phone, box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, 40, 160)

    expect(hook(phone, "kit.draw-whole")).to_be_visible()
    assert share(phone) == 0
    assert phone.evaluate("visualViewport.scale") == 1
    paint(phone, (0.5, 0.5))
    assert at(phone, 0.5, 0.5) and not at(phone, 0.4, 0.5)
    shot(phone, "part-3-zoomed")
    zoomed = share(phone)
    hook(phone, "kit.draw-whole").click()
    expect(hook(phone, "kit.draw-whole")).to_be_hidden()
    assert share(phone) == pytest.approx(zoomed, abs=0.002)
    paint(phone, (0.5, 0.8))
    assert share(phone) > zoomed * 5, "the brush is finer when zoomed in"


def test_undo_and_clear(phone, gateway) -> None:
    phone.set_viewport_size(viewport(OWNER))
    open_tools(phone, gateway)
    open_part(phone, gateway)
    expect(hook(phone, "kit.draw-undo")).to_be_disabled()
    paint(phone, (0.2, 0.2))
    paint(phone, (0.7, 0.7))

    hook(phone, "kit.draw-undo").click()
    assert at(phone, 0.2, 0.2) and not at(phone, 0.7, 0.7)
    hook(phone, "kit.draw-clear").click()
    assert share(phone) == 0
    hook(phone, "kit.draw-undo").click()
    assert at(phone, 0.2, 0.2)


def test_what_is_painted_survives_the_screen_being_drawn_again(phone, gateway) -> None:
    phone.set_viewport_size(viewport(OWNER))
    open_tools(phone, gateway)
    open_part(phone, gateway)
    paint(phone, (0.2, 0.2), (0.5, 0.2))
    before = share(phone)

    phone.set_viewport_size(viewport(LANDSCAPE[-1]))
    ready(phone)
    assert at(phone, 0.3, 0.2) and share(phone) == pytest.approx(before, abs=0.01)
    phone.set_viewport_size(viewport(OWNER))

    hook(phone, "usepicture.words").fill("a red door")
    refused = check(phone, gateway)
    gateway.acknowledge(
        refused["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "operation_unsupported", "result": {"use_picture": {"why": WHY}}},
    )
    expect(hook(phone, "core.sheet")).to_contain_text(WHY)
    hook(phone, "flow.back").click()
    ready(phone)
    assert at(phone, 0.3, 0.2)
    expect(hook(phone, "usepicture.words")).to_have_value("a red door")


def test_with_the_pc_away_the_painting_waits_and_a_closed_sheet_loses_nothing(
    phone, gateway
) -> None:
    open_tools(phone, gateway, there=False)
    hook(phone, "usepicture.do-part").click()
    ready(phone)
    expect(hook(phone, "core.sheet")).to_contain_text(label("usepicture.part_away"))
    paint(phone, (0.4, 0.4))
    hook(phone, "flow.back").click()
    hook(phone, "usepicture.do-part").click()
    ready(phone)
    assert at(phone, 0.4, 0.4)
    hook(phone, "flow.check").click()
    expect(hook(phone, "core.sheet")).to_contain_text(label("usepicture.part_needed"))
    hook(phone, "usepicture.words").fill("a red door")
    hook(phone, "flow.check").click()

    kept = asked(gateway, "queue", phone)["action_request"]["params"]
    assert kept["settings"] == {"tool": "part", "positive": "a red door"}
    ((stroke,),) = (kept["drawing"]["strokes"],)
    assert stroke["points"] == [[pytest.approx(0.4, abs=0.01), pytest.approx(0.4, abs=0.01)]]
