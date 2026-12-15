"""PHONE-UX-04: saved pictures of the phone app's key screens, compared on every change.

Each screen in ``SCREENS`` is opened with fixed data, a fixed clock and no animation, then photographed at every size in
``sizes.SIZES``, one image pixel per CSS pixel. On the hosted CI platform (GitHub Actions, Linux) each picture is
compared with the saved one, ``screens/<size>/<name>.png`` beside this file. A difference, or no saved picture, fails.
Elsewhere system fonts differ, so the pictures are only written out and nothing is compared.

The output folder is ``STABLENEW_PHONE_SCREENS_OUT`` (pytest's temporary folder when unset):

- ``screens/<size>/<name>.png``: every new picture; CI uploads them as the ``phone-screens`` artifact on every run;
- ``diff/<size>/<name>.png``: the changed pixels in red over the new picture; the ``phone-screens-diff`` artifact.

**To accept a change** (or to save the first set), look at the new pictures, then replace the saved ones with that CI
run's and commit them. From the repository root, in PowerShell (``<run-id>`` is the number in the run's address)::

    Remove-Item -Recurse -Force tests/phone_e2e/screens -ErrorAction SilentlyContinue
    gh run download <run-id> --name phone-screens --dir tests/phone_e2e/screens
    git add -A tests/phone_e2e/screens

CI never commits pictures. Take them from a run of a branch that already holds current ``main``.
"""

from __future__ import annotations

import base64
import os
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e import harness
from tests.phone_e2e.harness import RUN, hook, pair, png, ready, wait_for
from tests.phone_e2e.sizes import DEVICE, SIZES, viewport
from tests.phone_e2e.test_clip_groups import open_group
from tests.phone_e2e.test_clip_groups import start as start_clip_group
from tests.phone_e2e.test_clip_review import start as start_clips
from tests.phone_e2e.test_compare_and_actions import actions, summary
from tests.phone_e2e.test_queue_tab import publish as publish_queue
from tests.phone_e2e.test_queue_tab import snapshot
from tests.phone_e2e.test_review_lanes_view import start as start_lanes
from tests.phone_e2e.test_run_pack import publish_pack
from tests.phone_e2e.test_stage_pairs import group_ready, publish_group
from tests.phone_e2e.test_stage_pairs import start as start_pairs

SAVED = Path(__file__).parent / "screens"
SAVED_CAP = 2 * 1024 * 1024  # all saved pictures together
# How far one colour channel of a pixel may be off and still count as the same.
CHANNEL_TOLERANCE = 24
PIXEL_TOLERANCE = 30  # how many pixels may differ, so that a stray soft edge does not fail the job
#: What the phone and the gateway both say the time is when a screen is opened.
START = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
HOSTED_CI = os.environ.get("GITHUB_ACTIONS") == "true" and sys.platform == "linux"

# Fonts loaded, every picture decoded (the lazy ones too) and two frames drawn. The running job's timer on Queue
# counts real seconds, so it is left blank, keeping its room.
SETTLED = """async () => {
  document.getElementById("queue-elapsed")?.style.setProperty("visibility", "hidden");
  await document.fonts.ready;
  const images = [...document.images].filter((image) => image.getAttribute("src"));
  for (const image of images) image.loading = "eager";
  const limit = new Promise((resolve) => setTimeout(resolve, 3000));
  await Promise.race([limit, Promise.all(images.map((image) => image.decode().catch(() => {})))]);
  await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
}"""

# Both PNGs on a canvas: how many pixels differ, and the new picture, paled, with those pixels in red.
COMPARE = """async ([saved, taken, tolerance]) => {
  const load = async (data) => {
    const image = new Image();
    image.src = "data:image/png;base64," + data;
    await image.decode();
    return image;
  };
  const [before, after] = await Promise.all([load(saved), load(taken)]);
  const width = Math.max(before.width, after.width);
  const height = Math.max(before.height, after.height);
  const canvas = () => Object.assign(document.createElement("canvas"), { width, height });
  const pixels = (image) => {
    const context = canvas().getContext("2d", { willReadFrequently: true });
    context.drawImage(image, 0, 0);
    return context.getImageData(0, 0, width, height).data;
  };
  const one = pixels(before);
  const two = pixels(after);
  const out = canvas();
  const context = out.getContext("2d");
  const marked = context.createImageData(width, height);
  let changed = 0;
  for (let i = 0; i < one.length; i += 4) {
    const off = [0, 1, 2, 3].some((c) => Math.abs(one[i + c] - two[i + c]) > tolerance);
    changed += off ? 1 : 0;
    const paled = [0, 1, 2].map((c) => 170 + two[i + c] / 3);
    marked.data.set(off ? [255, 0, 0, 255] : [...paled, 255], i);
  }
  context.putImageData(marked, 0, 0);
  const same = before.width === after.width && before.height === after.height;
  return { changed, same, diff: out.toDataURL("image/png").split(",")[1] };
}"""


class SteadyClock(harness.RealClock):
    """``START`` when the gateway is made, then running, so that ages and dates on screen are the same every run."""

    def __init__(self) -> None:
        self._made = time.monotonic()

    def __call__(self) -> datetime:
        return START + timedelta(seconds=time.monotonic() - self._made)


@pytest.fixture
def gateway(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    monkeypatch.setattr(harness, "RealClock", SteadyClock)
    instance = harness.TestGateway(tmp_path / "gateway")
    try:
        yield instance
    finally:
        instance.close()


@pytest.fixture
def phone_device(playwright: Any) -> dict[str, Any]:
    """The usual test phone, with what would differ between machines or runs pinned down."""

    return {
        **playwright.devices[DEVICE],
        "device_scale_factor": 1,
        "locale": "en-US",
        "timezone_id": "UTC",
        "color_scheme": "dark",
        "reduced_motion": "reduce",
    }


@pytest.fixture(scope="session")
def output(tmp_path_factory: pytest.TempPathFactory) -> Path:
    named = os.environ.get("STABLENEW_PHONE_SCREENS_OUT")
    return Path(named).resolve() if named else tmp_path_factory.mktemp("phone-screens")


def differences(browser: Any, saved: bytes, taken: bytes) -> dict[str, Any]:
    context = browser.new_context()
    try:
        encoded = [base64.b64encode(data).decode() for data in (saved, taken)]
        return context.new_page().evaluate(COMPARE, [*encoded, CHANNEL_TOLERANCE])
    finally:
        context.close()


#: In a whole-page picture the fixed tab bar would be drawn across the middle of the page, over what is there.
#: Invisible rather than removed, so that nothing else moves. Set on the element: the page's content security policy
#: refuses an added style sheet.
HIDE_TAB_BAR = "() => { document.querySelector('#tabs').style.visibility = 'hidden'; }"


def steady_shot(phone: Any, *, whole_page: bool) -> bytes:
    """A picture of the screen once two in a row are the same."""

    if whole_page:
        phone.evaluate(HIDE_TAB_BAR)
    last = b""
    for _ in range(20):
        phone.evaluate(SETTLED)
        shot = phone.screenshot(animations="disabled", caret="hide", full_page=whole_page)
        if shot == last:
            return shot
        last = shot
        phone.wait_for_timeout(250)
    raise AssertionError("the screen never stopped changing")


# --- the screens ---------------------------------------------------------------------------------------------------
# Each opens its screen on a phone that is already the right size.


def kit(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    pair(phone, gateway)
    phone.goto("/#/kit")
    expect(hook(phone, "kit.part-button")).to_be_visible()


def home(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    start_lanes(phone, gateway)


def run_grid(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    for index in range(7):
        gateway.publish(f"n{index}", colour=index)
    pair(phone, gateway)
    phone.goto(f"/#/run/{RUN}")
    expect(hook(phone, "inbox.tile")).to_have_count(7)


def one_picture(phone: Any, gateway: Any) -> None:
    for index in range(3):
        gateway.publish(f"n{index}", colour=index)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.goto(f"/#/triage/{RUN}/lib-n0______")
    ready(phone)


def decide_picture(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    one_picture(phone, gateway)


def decide_clip(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    start_clips(phone, gateway, size)
    # start() ends on a reload of the home screen, and only home's own status read (status.js headerLine) fills the
    # header's line there: a reload at an empty hash does not ask again. Moving on before that read answers drops it,
    # and the decide screen then never gets a line. So let the home screen finish first.
    expect(hook(phone, "core.pc-line")).to_contain_text("PC not seen yet")
    phone.goto(f"/#/triage/{RUN}/lib-a_______")
    expect(phone.locator(".triage.cr")).to_be_visible()
    ready(phone)


def compare(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    original = gateway.publish("orig")
    result = gateway.publish(
        "result", run_id="20261125_120000_reprocess", parent=original, colour=2
    )
    pair(phone, gateway)
    phone.goto(f"/#/triage/{RUN}/{result['library_id']}")
    expect(phone.locator("#state")).to_be_visible()
    expect(phone.locator(".triage img").first).to_be_visible()


def stage_pair(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    members = publish_group(gateway, "pair")
    start_pairs(phone, gateway)
    phone.goto(f"/#/triage/{RUN}/{members[-1]['library_id']}")
    group_ready(phone)


def clip_group(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    count = start_clip_group(phone, gateway, size)
    open_group(phone, count)


def lane_item(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    refs = start_lanes(phone, gateway)
    phone.goto(f"/#/lanes/rework/{refs['n0']['library_id']}")
    expect(phone.locator(".triage .stage > img")).to_be_visible()


def queue(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    gateway.outbox_page()  # the PC has just been there
    publish_queue(gateway, snapshot())
    hook(phone, "tabs.queue").click()
    expect(phone.locator(".queue-heading").first).to_be_visible()


def create(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    publish_pack(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.packs') !== null"),
        what="the pack list on the phone",
        page=phone,
    )
    hook(phone, "tabs.create").click()
    expect(hook(phone, "create.packs")).to_be_visible()


def more(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    hook(phone, "tabs.more").click()
    expect(hook(phone, "core.settings")).to_be_visible()


# The request sheet, one picture at each step: choose the action, wait for the PC, check its summary, queued.


def request_choose(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    one_picture(phone, gateway)
    hook(phone, "triage.open-rework").click()
    expect(hook(phone, "triage.tool-sheet").locator(".fixes button").first).to_be_visible()


def request_asking(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    request_choose(phone, gateway, size)
    hook(phone, "triage.tool-sheet").locator(".fixes button").first.click()  # Fix face
    wait_for(lambda: actions(gateway, "prepare"), what="the prepare request", page=phone)
    expect(phone.locator(".sheet p.muted")).to_be_visible()


def request_summary(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    request_asking(phone, gateway, size)
    (prepared,) = actions(gateway, "prepare")
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": summary(gateway)})
    expect(phone.locator(".sheet .sheet-actions button.primary:visible")).to_be_visible()  # Queue


def request_queued(phone: Any, gateway: Any, size: tuple[int, int]) -> None:
    request_summary(phone, gateway, size)
    phone.locator(".sheet .sheet-actions button.primary:visible").click()  # Queue
    (confirmed,) = wait_for(
        lambda: actions(gateway, "confirm"), what="the confirm request", page=phone
    )
    expect(phone.locator(".sheet .sheet-actions button")).to_have_count(1)  # waiting
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={"job_ids": ["a" * 32], "action_summary": summary(gateway)},
    )
    expect(phone.locator(".sheet .sheet-actions button.primary:visible")).to_be_visible()


Screen = Callable[[Any, Any, tuple[int, int]], None]
SCREENS: dict[str, Screen] = {
    "kit": kit,
    "home": home,
    "run-grid": run_grid,
    "decide-picture": decide_picture,
    "decide-clip": decide_clip,
    "compare": compare,
    "stage-pair": stage_pair,
    "clip-group": clip_group,
    "lane-item": lane_item,
    "queue": queue,
    "create": create,
    "more": more,
    "request-1-choose": request_choose,
    "request-2-asking": request_asking,
    "request-3-summary": request_summary,
    "request-4-queued": request_queued,
}
#: Where the PC has been to the gateway, so the header's line says so; on every other screen it has not.
PC_SEEN = {"queue", "request-2-asking", "request-3-summary", "request-4-queued"}
#: The kit page is the list of every component, so all of it is in the picture, not only the first screenful.
WHOLE_PAGE = {"kit"}


@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
@pytest.mark.parametrize("name", list(SCREENS))
def test_the_screen_looks_as_saved(
    browser: Any, phone: Any, gateway: Any, output: Path, name: str, size: tuple[int, int]
) -> None:
    phone.clock.install(time=START)
    phone.set_viewport_size(viewport(size))
    SCREENS[name](phone, gateway, size)
    # The header's line arrives after the screen does; a picture taken before it has no line.
    expect(hook(phone, "core.pc-line")).to_contain_text(
        "PC last seen just now" if name in PC_SEEN else "PC not seen yet"
    )
    shot = steady_shot(phone, whole_page=name in WHOLE_PAGE)

    where = Path(f"{size[0]}x{size[1]}") / f"{name}.png"
    taken = output / "screens" / where
    taken.parent.mkdir(parents=True, exist_ok=True)
    taken.write_bytes(shot)
    if not HOSTED_CI:
        return

    saved = SAVED / where
    assert saved.is_file(), (
        f"no saved picture: screens/{where.as_posix()} (see this file's docstring)"
    )
    found = differences(browser, saved.read_bytes(), shot)
    if found["same"] and found["changed"] <= PIXEL_TOLERANCE:
        return
    diff = output / "diff" / where
    diff.parent.mkdir(parents=True, exist_ok=True)
    diff.write_bytes(base64.b64decode(found["diff"]))
    pytest.fail(
        f"screens/{where.as_posix()} differs from the saved picture in {found['changed']} pixels"
        + ("" if found["same"] else " and in size")
        + "; see the phone-screens-diff artifact"
    )


def test_the_compare_sees_a_change_and_passes_the_same_picture(browser: Any) -> None:
    dark, light = png(20, 20, (10, 10, 10)), png(20, 20, (200, 10, 10))
    assert differences(browser, dark, dark)["changed"] == 0
    assert differences(browser, dark, png(20, 20, (20, 10, 10)))["changed"] == 0
    assert differences(browser, dark, light)["changed"] == 400
    assert not differences(browser, dark, png(20, 30, (10, 10, 10)))["same"]


def test_the_saved_pictures_stay_small() -> None:
    total = sum(path.stat().st_size for path in SAVED.rglob("*.png"))
    assert total <= SAVED_CAP, f"the saved pictures take {total} bytes, over {SAVED_CAP}"
