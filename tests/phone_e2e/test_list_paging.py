"""PHONE-UX-22 in a real browser: a long list is read a page at a time, and its counts are the gateway's.

A run's grid and a review read 60 entries at a time, a section 30 runs. More is read as the end comes near, the order
is the unpaged one, and what acts on the whole run ("Keep the rest") reads it all first.
"""

from __future__ import annotations

from urllib.parse import unquote

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, decisions, hook, label, pair, release_held, wait_for

PAGE, ITEMS = 60, 70
RUNS_PAGE, RUNS = 30, 33


def long_run(gateway, count: int = ITEMS) -> None:
    for number in range(count):
        gateway.publish(f"i{number:03d}")


def tiles(phone):
    return hook(phone, "inbox.tile")


def test_a_long_run_shows_a_page_first_and_the_rest_on_scroll(phone, gateway) -> None:
    long_run(gateway)
    pair(phone, gateway)
    phone.goto(f"/#/run/{RUN}")

    # The counts are the whole run's from the first page on.
    expect(hook(phone, "inbox.grid-todo")).to_have_text(label("inbox.grid_todo", n=ITEMS))
    expect(tiles(phone)).to_have_count(PAGE)
    expect(hook(phone, "inbox.keep-rest")).to_have_text(label("inbox.keep_rest", n=ITEMS))

    hook(phone, "core.more").scroll_into_view_if_needed()
    expect(tiles(phone)).to_have_count(ITEMS)
    expect(hook(phone, "core.more")).to_have_count(0)

    # Left and opened again, it is as long as before.
    phone.goto("/#/")
    expect(hook(phone, "inbox.review-all")).to_have_text(label("inbox.review_all", n=ITEMS))
    phone.goto(f"/#/run/{RUN}")
    expect(tiles(phone)).to_have_count(ITEMS)


def test_a_review_goes_on_past_the_first_page_in_the_grids_order(phone, gateway) -> None:
    long_run(gateway)
    pair(phone, gateway)
    phone.goto(f"/#/run/{RUN}")
    expect(tiles(phone)).to_have_count(PAGE)

    phone.goto(f"/#/triage/{RUN}")
    seen = []
    for number in range(1, ITEMS + 1):
        expect(hook(phone, "triage.position")).to_have_text(
            label("triage.more_info", n=number, total=ITEMS)
        )
        seen.append(unquote(phone.url.rsplit("/", 1)[1]))
        if number < ITEMS:
            hook(phone, "triage.next").click()
    expect(hook(phone, "triage.next")).to_be_disabled()
    assert len(set(seen)) == ITEMS

    phone.goto(f"/#/run/{RUN}")
    expect(tiles(phone)).to_have_count(ITEMS)
    assert [tiles(phone).nth(at).get_attribute("data-anchor") for at in range(ITEMS)] == seen


def test_keep_the_rest_covers_what_was_not_loaded(phone, gateway) -> None:
    long_run(gateway)
    pair(phone, gateway)
    phone.goto(f"/#/run/{RUN}")
    expect(tiles(phone)).to_have_count(PAGE)

    hook(phone, "inbox.keep-rest").click()
    expect(hook(phone, "inbox.keep-rest")).to_have_count(0)
    release_held(phone)

    wait_for(lambda: len(decisions(gateway.outbox())) == ITEMS, what="every item kept", page=phone)


def test_one_undo_takes_back_keep_the_rest_past_what_was_loaded(phone, gateway) -> None:
    long_run(gateway)
    pair(phone, gateway)
    phone.goto(f"/#/run/{RUN}")
    expect(tiles(phone)).to_have_count(PAGE)

    hook(phone, "inbox.keep-rest").click()
    hook(phone, "core.undo").click()
    expect(hook(phone, "inbox.keep-rest")).to_have_text(label("inbox.keep_rest", n=ITEMS))
    release_held(phone)
    assert decisions(gateway.outbox()) == []


def test_a_section_shows_its_runs_a_page_at_a_time(phone, gateway) -> None:
    for number in range(RUNS):
        gateway.publish(f"r{number:03d}", run_id=f"20261125_1000{number:02d}_run")
    pair(phone, gateway)
    phone.goto("/#/section/pipeline")

    expect(hook(phone, "inbox.review-all")).to_have_text(label("inbox.review_all", n=RUNS))
    expect(hook(phone, "inbox.run")).to_have_count(RUNS_PAGE)
    hook(phone, "core.more").scroll_into_view_if_needed()
    expect(hook(phone, "inbox.run")).to_have_count(RUNS)
    expect(hook(phone, "core.more")).to_have_count(0)
