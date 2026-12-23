"""GATEWAY-PHONE-SHARE: every phone has its own share of the gateway's places."""

from __future__ import annotations

from review_gateway.share import MAXIMUM_DEVICES, Share
from review_gateway.upload_routes import PIECES_AT_ONCE, PIECES_PER_DEVICE
from review_gateway.wakeups import ANSWER_WAITERS, ANSWER_WAITERS_PER_DEVICE


def test_a_phone_has_its_share_and_no_more() -> None:
    share = Share(per_device=2, total=4)

    assert [share.enter("one") for _ in range(3)] == [True, True, False]
    assert share.enter("two")
    share.leave("one")
    assert share.enter("one")


def test_a_full_pool_still_has_one_place_for_a_phone_without_any() -> None:
    share = Share(per_device=2, total=4)
    for phone in ("one", "two"):
        assert share.enter(phone) and share.enter(phone)

    assert share.enter("three")
    assert not share.enter("three")
    assert share.taken == 5


def test_the_places_stay_bounded_and_come_back() -> None:
    share = Share(per_device=2, total=4)
    phones = [f"phone-{number}" for number in range(MAXIMUM_DEVICES)]
    for phone in phones * 2:
        share.enter(phone)
    assert share.taken <= share.bound == 4 + MAXIMUM_DEVICES

    for phone in phones:
        share.leave(phone)
    assert share.taken == 0


def test_two_phones_with_their_whole_share_fit_in_each_pool() -> None:
    assert 2 * PIECES_PER_DEVICE <= PIECES_AT_ONCE
    assert 2 * ANSWER_WAITERS_PER_DEVICE <= ANSWER_WAITERS
