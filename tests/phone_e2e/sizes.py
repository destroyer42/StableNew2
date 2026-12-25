"""PHONE-UX-05: the one place the phone tests take their sizes from, as (width, height) in CSS pixels.

A test that runs "at every size" loops or is parametrized over ``SIZES``: a new phone is one line there. A test written
for one size names it. ``tests/review_gateway_service/test_phone_sizes.py`` keeps sizes out of the test files.
"""

from __future__ import annotations

#: The Playwright device whose scale, user agent, touch and first viewport every test phone starts with.
DEVICE = "Pixel 7"

SMALL = (360, 740)
PHONE = (375, 812)  # the check size before the owner's phone was measured
LARGE = (412, 915)
#: The owner's phone, read off the installed app's "This screen" block on 2026-12-13 (pixel ratio 2.813).
OWNER = (384, 750)
#: Its safe areas, in CSS pixels. Both are 0, which the test browser also gives, so no test sets them.
OWNER_SAFE_AREA = {"top": 0, "bottom": 0}

#: OWNER is last, so that ``SIZES[0]``, which the tests of one size use, stays PHONE.
SIZES = [PHONE, LARGE, OWNER]
#: PHONE-UX-33: the same phones turned sideways.
LANDSCAPE = [(height, width) for width, height in SIZES]

#: Not a screen: the original of every picture the harness publishes, in its own pixels.
PICTURE = (240, 360)
#: Not screens: the size a pack asks for, and the nearest one its model can make.
PACK_ASKED = (570, 1000)
PACK_OFFERED = (576, 1008)


def viewport(size: tuple[int, int]) -> dict[str, int]:
    """What ``page.set_viewport_size`` takes."""

    return {"width": size[0], "height": size[1]}
