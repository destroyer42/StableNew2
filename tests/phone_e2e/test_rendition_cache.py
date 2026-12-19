"""PHONE-CORE PW-2: the phone renditions the service worker keeps. What is stored and what never is, how long and how
much of it, what goes first, what a 401 does, and that a picture seen once is not asked for again.

What "no network request" means here is what reached the gateway (``gateway.requests``).
"""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import CONTROLLED, hook, pair, png, ready, wait_for

CAP = "rg.media.cap"  # bytes
DAYS = "rg.media.days"
#: The harness's renditions for the first colour; every item of that colour has these very sizes.
PREVIEW_BYTES = len(png(120, 180, (200, 60, 60)))

# The paths in the saved-pictures cache.
KEPT = """async () => {
  if (!(await caches.has("rg-media-1"))) return [];
  const requests = await (await caches.open("rg-media-1")).keys();
  return requests.map((request) => new URL(request.url).pathname).sort();
}"""

# The index rows; with [url, days] it first makes that entry that much older.
INDEX = """async (older) => {
  if (!(await indexedDB.databases()).some((found) => found.name === "rg")) return [];
  const asked = (request) => new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  const db = await asked(indexedDB.open("rg"));
  try {
    const store = db.transaction("media", "readwrite").objectStore("media");
    if (older) {
      const [url, days] = older;
      const row = await asked(store.get(url));
      row.stored_at -= days * 86400000;
      await asked(store.put(row));
    }
    return await asked(db.transaction("media").objectStore("media").getAll());
  } finally {
    db.close();
  }
}"""

# The page's own module for the saved pictures, as the running app has it.
MODULE = """const version = document.querySelector('meta[name="rg-version"]').content;
const saved = await import(`/s/${version}/core/media-cache.js`);"""
FETCH_AHEAD = f"async (urls) => {{ {MODULE} return saved.fetchAhead(urls); }}"
MARK = f"async (marks) => {{ {MODULE} saved.markDecided(marks); }}"

# Shows a picture in the page, as an item view does. The page must not have loaded that address before.
SHOW = """(src) => new Promise((resolve) => {
  const image = new Image();
  image.onload = () => resolve("shown");
  image.onerror = () => resolve("failed");
  image.src = src;
  document.body.append(image);
})"""


def path(item: dict[str, str], variant: str = "preview") -> str:
    return f"/media/{item['library_id']}/{item['sha256']}/{variant}"


def asked(gateway: Any, address: str) -> int:
    return gateway.requests.count(address)


def kept(phone: Any) -> list[str]:
    return phone.evaluate(KEPT)


def previews(phone: Any) -> list[str]:
    return [url for url in kept(phone) if url.endswith("/preview")]


def holds(phone: Any, *addresses: str) -> None:
    """Wait until exactly these previews are saved."""

    expected = sorted(addresses)
    wait_for(
        lambda: previews(phone) == expected,
        what=f"the saved previews to be {expected}, not {previews(phone)}",
        page=phone,
    )


def emptied(phone: Any) -> None:
    """Settings, which shows no pictures, with nothing saved: the home screen's cover thumbnails would be in the sums."""

    phone.evaluate("location.hash = '#/settings'")
    expect(phone.locator("#about-version")).to_be_visible()
    phone.wait_for_timeout(500)  # whatever the home screen was still loading has arrived
    phone.evaluate("caches.delete('rg-media-1')")
    phone.reload()  # opening the app drops the rows whose copy is gone
    expect(phone.locator("#about-version")).to_be_visible()
    wait_for(lambda: phone.evaluate(INDEX, None) == [], what="an empty index", page=phone)


def fetch_ahead(phone: Any, address: str) -> None:
    assert phone.evaluate(FETCH_AHEAD, [address]) is True
    wait_for(
        lambda: any(row["url"] == address for row in phone.evaluate(INDEX, None)),
        what=f"{address} to be saved",
        page=phone,
    )
    phone.wait_for_timeout(20)  # so that no two entries are as old as each other


def opened(phone: Any, gateway: Any, *names: str, cap: int | None = None) -> list[dict[str, str]]:
    """A paired phone on the home screen with the worker in control and nothing to show yet saved."""

    items = [gateway.publish(name) for name in names]
    if cap is not None:
        phone.add_init_script(f"localStorage.setItem('{CAP}', '{cap}')")
    pair(phone, gateway)
    assert phone.evaluate(CONTROLLED)
    return items


def review(phone: Any, count: int) -> None:
    phone.get_by_role("button", name=f"Review all ({count})").click()
    ready(phone)


def at(phone: Any, position: int, count: int) -> None:
    expect(hook(phone, "triage.position")).to_contain_text(f"{position} / {count}")
    ready(phone)


def revoke(gateway: Any) -> None:
    (device,) = [d["device_id"] for d in gateway.outbox_page()["enrolled_devices"]]
    assert gateway.store.revoke_device(device)


def test_the_next_four_are_fetched_ahead_and_a_second_view_asks_the_gateway_nothing(
    phone, gateway
) -> None:
    items = opened(phone, gateway, "one", "two", "three", "four", "five", "six")
    # Items are reviewed newest first or oldest first as the gateway lists them: read the order from the screen.
    order = [
        f"/media/{row['library_id']}/{row['sha256']}/preview"
        for row in phone.request.get("/api/runs/all", headers={"X-Review-Gateway": "1"}).json()[
            "items"
        ]
    ]
    assert sorted(order) == sorted(path(item) for item in items)

    review(phone, 6)

    holds(phone, *order[:5])  # the one on screen and the next four
    assert [asked(gateway, url) for url in order] == [1, 1, 1, 1, 1, 0]

    phone.get_by_role("button", name="Next item").click()
    at(phone, 2, 6)
    holds(phone, *order)  # one further on
    assert [asked(gateway, url) for url in order] == [1] * 6

    # Without the browser's own memory of pictures, only the saved copy can answer without the gateway.
    browser = phone.context.new_cdp_session(phone)
    browser.send("Network.enable")
    browser.send("Network.setCacheDisabled", {"cacheDisabled": True})
    phone.get_by_role("button", name="Previous item").click()
    at(phone, 1, 6)
    phone.reload()
    ready(phone)
    phone.get_by_role("button", name="Next item").click()
    at(phone, 2, 6)
    expect(phone.locator(".stage img")).to_have_js_property("complete", True)

    assert [asked(gateway, url) for url in order] == [1] * 6


def test_when_full_the_decided_go_first_then_the_least_recently_used(phone, gateway) -> None:
    # Room for three and a half: past it, entries go until 90 % of it, which is three.
    items = opened(phone, gateway, "aaa", "bbb", "ccc", "ddd", "eee", cap=PREVIEW_BYTES * 7 // 2)
    a, b, c, d, e = (path(item) for item in items)
    emptied(phone)

    for url in (a, b, c):
        fetch_ahead(phone, url)
    holds(phone, a, b, c)
    assert phone.evaluate(SHOW, a) == "shown"  # a was used after b and c were stored
    wait_for(
        lambda: {row["url"]: row["used_at"] for row in phone.evaluate(INDEX, None)}[a]
        > {row["url"]: row["used_at"] for row in phone.evaluate(INDEX, None)}[c],
        what="the use of the first picture to be noted",
        page=phone,
    )
    phone.evaluate(
        MARK, [[c.removesuffix("/preview"), True]]
    )  # c is decided, though used more recently than b

    fetch_ahead(phone, d)
    holds(phone, a, b, d)

    fetch_ahead(phone, e)
    holds(phone, a, d, e)  # nothing decided is left: b was used longest ago

    assert sorted(row["url"] for row in phone.evaluate(INDEX, None)) == kept(phone)


def test_a_decision_on_screen_marks_the_item_for_the_worker_and_undo_takes_it_back(
    phone, gateway
) -> None:
    items = opened(phone, gateway, "one", "two")
    ours = [f"decided:{path(item).removesuffix('/preview')}" for item in items]
    # The names in "meta" that say an item is decided.
    marks = """async () => {
      if (!(await indexedDB.databases()).some((found) => found.name === "rg")) return [];
      const asked = (request) => new Promise((resolve) => { request.onsuccess = () => resolve(request.result); });
      const db = await asked(indexedDB.open("rg"));
      const keys = await asked(db.transaction("meta").objectStore("meta").getAllKeys());
      db.close();
      return keys.filter((name) => name.startsWith("decided:"));
    }"""
    review(phone, 2)
    assert phone.evaluate(marks) == []

    phone.get_by_role("button", name="Keep", exact=True).click()
    wait_for(
        lambda: len(found := phone.evaluate(marks)) == 1 and found[0] in ours,
        what="the kept item to be marked",
        page=phone,
    )
    phone.get_by_role("button", name="Undo").click()

    wait_for(lambda: phone.evaluate(marks) == [], what="the mark to be taken back", page=phone)


def test_half_of_the_browsers_quota_caps_a_larger_setting(phone, gateway) -> None:
    items = opened(phone, gateway, "aaa", "bbb", "ccc", cap=10**9)
    emptied(phone)
    (worker,) = phone.context.service_workers
    worker.evaluate(
        "(quota) => { navigator.storage.estimate = async () => ({ quota, usage: 0 }); }",
        PREVIEW_BYTES * 5,  # half of it holds two and a half
    )

    a, b, c = (path(item) for item in items)
    fetch_ahead(phone, a)
    fetch_ahead(phone, b)
    holds(phone, a, b)
    fetch_ahead(phone, c)
    holds(phone, b, c)


def test_when_the_browser_says_it_is_full_room_is_made_and_the_picture_saved(
    phone, gateway
) -> None:
    items = opened(phone, gateway, "aaa", "bbb", "ccc")
    emptied(phone)
    a, b, c = (path(item) for item in items)
    fetch_ahead(phone, a)
    fetch_ahead(phone, b)
    (worker,) = phone.context.service_workers
    worker.evaluate(
        """() => {
          const put = Cache.prototype.put;
          let refused = false;
          Cache.prototype.put = function (...args) {
            if (refused) return put.apply(this, args);
            refused = true;
            return Promise.reject(new DOMException("full", "QuotaExceededError"));
          };
        }"""
    )

    fetch_ahead(phone, c)

    holds(phone, b, c)  # the longest unused made way


def test_a_picture_older_than_its_lifetime_is_fetched_again_and_dropped(phone, gateway) -> None:
    items = opened(phone, gateway, "old", "young")
    old, young = (path(item) for item in items)
    for url in (old, young):
        fetch_ahead(phone, url)

    phone.evaluate(INDEX, [old, 15])  # the lifetime is 14 days
    phone.evaluate(INDEX, [young, 13])
    assert phone.evaluate(SHOW, old) == "shown"
    wait_for(lambda: asked(gateway, old) == 2, what="the old one to be fetched again", page=phone)
    assert phone.evaluate(SHOW, young) == "shown"
    assert asked(gateway, young) == 1

    # Opening the app removes what has outlived it, whether or not it is looked at.
    phone.evaluate(INDEX, [old, 15])
    phone.reload()
    holds(phone, young)


def test_a_shorter_lifetime_set_on_the_phone_applies(phone, gateway) -> None:
    phone.add_init_script(f"localStorage.setItem('{DAYS}', '2')")
    (item,) = opened(phone, gateway, "one")
    fetch_ahead(phone, path(item))
    phone.evaluate(INDEX, [path(item), 3])

    phone.reload()

    holds(phone)


def test_originals_videos_and_api_answers_are_never_saved(phone, gateway) -> None:
    (item,) = opened(phone, gateway, "one")
    review(phone, 1)
    phone.locator(".stage img").dblclick()  # the full-resolution viewer asks for the original
    wait_for(
        lambda: asked(gateway, path(item, "original")), what="the original to be asked", page=phone
    )

    assert phone.evaluate(SHOW, path(item, "original")) == "shown"
    assert phone.evaluate(
        FETCH_AHEAD,
        [
            path(item, "original"),
            path(item, "video"),
            "/api/session",
            path(item, "preview") + "?a=1",
        ],
    )
    phone.wait_for_timeout(500)

    assert all(url.endswith(("/thumb", "/preview")) for url in kept(phone)), kept(phone)

    # The one place that stores a rendition refuses an original, whoever asks it.
    (worker,) = phone.context.service_workers
    refused = worker.evaluate(
        """async (url) => {
          try {
            await putPicture(url, new Response("x", { headers: { "Content-Type": "image/png" } }));
            return false;
          } catch {
            return true;
          }
        }""",
        path(item, "original"),
    )
    assert refused is True
    assert path(item, "original") not in kept(phone)


def test_opening_a_saved_picture_by_its_address_still_asks_the_gateway(phone, gateway) -> None:
    # The saved copy is for pictures the page shows. By itself the address is answered by the gateway, which checks
    # the pairing, so a phone that has lost it cannot be walked through the cache by address.
    (item,) = opened(phone, gateway, "one")
    fetch_ahead(phone, path(item))
    revoke(gateway)

    response = phone.goto(path(item))

    assert response.status == 401
    assert not response.from_service_worker


def test_only_a_direct_successful_picture_is_saved(phone, gateway) -> None:
    items = opened(phone, gateway, "page", "gone", "moved", "real")
    page, gone, moved, real = (path(item) for item in items)
    image = png(120, 180, (200, 60, 60))
    gateway.answers[page] = (200, {"content-type": "text/html"}, b"<p>no</p>", 0)
    gateway.answers[gone] = (404, {"content-type": "image/png"}, image, 0)
    gateway.answers[moved] = (302, {"location": real, "content-type": "image/png"}, b"", 0)

    assert phone.evaluate(FETCH_AHEAD, [page, gone, moved, real]) is True
    holds(phone, real)
    phone.wait_for_timeout(300)

    assert previews(phone) == [real]


def test_a_401_wipes_the_saved_pictures_and_keeps_unsent_work(phone, gateway) -> None:
    items = opened(phone, gateway, "one", "two")
    phone.context.route("**/api/decisions", lambda route: route.abort("internetdisconnected"))
    review(phone, 2)
    holds(phone, *(path(item) for item in items))
    phone.get_by_role("button", name="Keep", exact=True).click()
    expect(phone.locator('[data-hook="core.status-chip"]')).to_have_text("Saved on this phone (1)")

    # No gateway is not a refusal: what is saved stays.
    gateway.stop()
    phone.evaluate("location.hash = '#/'")
    expect(phone.get_by_text("Could not reach the PC.")).to_be_visible()
    assert len(previews(phone)) == 2
    gateway.start()

    revoke(gateway)
    phone.reload()
    expect(phone.locator("#title")).to_have_text("Pair this phone")

    wait_for(lambda: kept(phone) == [], what="the saved pictures to go", page=phone)
    wait_for(lambda: phone.evaluate(INDEX, None) == [], what="the index to go", page=phone)
    assert phone.evaluate("caches.keys()") == [
        f"rg-shell-{phone.locator('meta[name=rg-version]').get_attribute('content')}"
    ]
    expect(phone.locator('[data-hook="core.status-chip"]')).to_have_text("Saved on this phone (1)")


def test_a_401_on_a_picture_itself_wipes_them(phone, gateway) -> None:
    items = opened(phone, gateway, "one", "two")
    fetch_ahead(phone, path(items[0]))
    revoke(gateway)

    # No JSON call is made: the refusal comes with the picture.
    assert phone.evaluate(SHOW, path(items[1])) == "failed"

    wait_for(lambda: kept(phone) == [], what="the saved pictures to go", page=phone)


def test_a_picture_still_on_its_way_when_the_phone_is_wiped_is_not_saved(phone, gateway) -> None:
    (item,) = opened(phone, gateway, "one")
    slow = path(item)
    image = png(120, 180, (200, 60, 60))
    gateway.answers[slow] = (200, {"content-type": "image/png"}, image, 1.5)
    assert phone.evaluate(FETCH_AHEAD, [slow]) is True
    wait_for(lambda: asked(gateway, slow), what="the picture to be asked for", page=phone)

    phone.evaluate(f"async () => {{ {MODULE} await saved.wipeMedia(); }}")
    phone.wait_for_timeout(2000)

    assert kept(phone) == []


def test_settings_says_how_many_pictures_are_saved(phone, gateway) -> None:
    (item,) = opened(phone, gateway, "one")
    emptied(phone)
    fetch_ahead(phone, path(item))

    phone.reload()

    expect(phone.locator("#about-pictures")).to_have_text(
        "Pictures saved on this phone: 1 (0.0 MB). Kept up to 14 days, at most 1000 MB."
    )
