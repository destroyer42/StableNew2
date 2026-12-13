"""PHONE-UX-05: the one place the phone tests take their sizes from, as (width, height) in CSS pixels.

A test that runs "at every size" loops or is parametrized over ``SIZES``: a new phone is one line there. A test written
for one size names it. ``tests/review_gateway_service/test_phone_sizes.py`` keeps sizes out of the test files.
"""

from __future__ import annotations

#: The Playwright device whose scale, user agent, touch and first viewport every test phone starts with.
DEVICE = "Pixel 7"

SMALL = (360, 740)
PHONE = (375, 812)  # the owner's check size
LARGE = (412, 915)

SIZES = [PHONE, LARGE]


def viewport(size: tuple[int, int]) -> dict[str, int]:
    """What ``page.set_viewport_size`` takes."""

    return {"width": size[0], "height": size[1]}
