"""PHONE-UX-24: a run downloaded to the phone is reviewed with no signal, and its decisions arrive when the signal is back.

"No signal" is a gateway that does not answer (``gateway.stop``); its return is ``gateway.start`` and the browser's
``online`` event. A clip here is not a playable video: what counts is which bytes the player is given.
"""

from __future__ import annotations

from collections import Counter
from typing import Any
from urllib.parse import quote

from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    CONTROLLED,
    RUN,
    decisions,
    hook,
    pair,
    ready,
    release_held,
    sha,
    wait_for,
)
from tests.phone_e2e.test_clip_review import publish_video
from tests.phone_e2e.test_rendition_cache import INDEX, KEPT, path, revoke
from tests.phone_e2e.test_stage_pairs import group_ready, publish_group
from tests.review_gateway_service.conftest import SCHEMA_VERSION
from tests.review_gateway_service.labels_file import label

# The records of downloads in the worker's store.
RECORDS = """async () => {
  const asked = (request) => new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  const db = await asked(indexedDB.open("rg"));
  try {
    const all = await asked(db.transaction("meta").objectStore("meta").getAll());
    return all.filter((row) => row.name.startsWith("download:"));
  } finally {
    db.close();
  }
}"""


def pinned(phone: Any) -> list[str]:
    return sorted(row["url"] for row in phone.evaluate(INDEX, None) if row.get("pin"))


def files(*items: dict[str, str], large: str = "preview") -> list[str]:
    return sorted(path(item, variant) for item in items for variant in ("thumb", large))


def to_section(phone: Any, section: str = "pipeline") -> None:
    phone.evaluate(f"location.hash = '#/section/{section}'")
    expect(hook(phone, "inbox.run").first).to_be_visible()


def open_phone(phone: Any, gateway: Any, *names: str) -> list[dict[str, str]]:
    items = [gateway.publish(name, colour=n) for n, name in enumerate(names)]
    pair(phone, gateway)
    assert phone.evaluate(CONTROLLED)
    to_section(phone)
    return items


def download(phone: Any) -> None:
    hook(phone, "download.download").click()
    expect(hook(phone, "download.ask-text")).to_contain_text(
        "MB"
    )  # the size comes before the start
    hook(phone, "download.ask-confirm").click()


def downloaded(phone: Any) -> None:
    expect(hook(phone, "download.state-done").first).to_be_visible(timeout=15000)


def signal_back(phone: Any, gateway: Any) -> None:
    gateway.start()
    phone.evaluate("window.dispatchEvent(new Event('online'))")


def decide_all(phone: Any, count: int) -> None:
    for position in range(count):
        expect(hook(phone, "triage.position")).to_contain_text(f"{position + 1} / {count}")
        ready(phone)
        hook(phone, "triage.keep" if position % 2 == 0 else "triage.delete").click()
    expect(hook(phone, "triage.summary")).to_be_visible()


def arrived(gateway: Any) -> Counter[str]:
    return Counter(record["target"]["library_id"] for record in decisions(gateway.outbox()))


def test_a_downloaded_run_is_decided_with_no_signal_and_every_decision_arrives_once(
    phone, gateway
) -> None:
    items = open_phone(phone, gateway, "one", "two", "three")
    download(phone)
    downloaded(phone)
    assert pinned(phone) == files(*items)
    assert not [url for url in phone.evaluate(KEPT) if url.endswith("/original")]

    gateway.stop()
    phone.goto(gateway.url + "/")  # opened anew, with no signal
    hook(phone, "download.review").click()
    decide_all(phone, 3)
    release_held(phone)
    # What was decided does not come up again, also after another cold start.
    phone.evaluate("location.hash = '#/'")
    phone.reload()
    expect(hook(phone, "download.run")).to_be_visible()
    phone.evaluate(f"location.hash = '#/run/{quote(RUN)}'")
    expect(hook(phone, "inbox.grid-todo")).to_contain_text("(0)")

    signal_back(phone, gateway)
    wait_for(lambda: len(arrived(gateway)) == 3, what="the decisions", page=phone, timeout=40)
    phone.wait_for_timeout(1500)
    assert arrived(gateway) == Counter({item["library_id"]: 1 for item in items})
    verdicts = [record["decision"]["verdict"] for record in decisions(gateway.outbox())]
    assert sorted(verdicts) == ["delete", "keep", "keep"]

    # Its storage is freed: no record, no pinned file and none of its copies.
    wait_for(
        lambda: phone.evaluate(RECORDS) == [], what="the download to go", page=phone, timeout=20
    )
    wait_for(lambda: pinned(phone) == [], what="no pinned file", page=phone)
    assert not set(files(*items, large="preview")) & {
        url for url in phone.evaluate(KEPT) if url.endswith("/preview")
    }


# A run read that was asked for before the decisions reached the gateway, and answers after the last one was sent, says
# "to review" again and takes the phone's marks away. This takes them away the same way, without the timing.
FORGET_MARKS = """async () => {
  const db = await new Promise((done, failed) => {
    const open = indexedDB.open("rg");
    open.onsuccess = () => done(open.result);
    open.onerror = () => failed(open.error);
  });
  try {
    const meta = db.transaction("meta", "readwrite").objectStore("meta");
    await new Promise((done, failed) => {
      const gone = meta.delete(IDBKeyRange.bound("decided:", "decided;"));
      gone.onsuccess = done;
      gone.onerror = () => failed(gone.error);
    });
  } finally {
    db.close();
  }
}"""


def test_a_download_goes_after_sending_even_when_the_phones_marks_are_behind(
    phone, gateway
) -> None:
    open_phone(phone, gateway, "one", "two")
    download(phone)
    downloaded(phone)

    gateway.stop()
    phone.goto(gateway.url + "/")
    hook(phone, "download.review").click()
    decide_all(phone, 2)
    release_held(phone)
    phone.evaluate(FORGET_MARKS)

    signal_back(phone, gateway)
    wait_for(lambda: len(arrived(gateway)) == 2, what="the decisions", page=phone, timeout=40)
    wait_for(
        lambda: phone.evaluate(RECORDS) == [], what="the download to go", page=phone, timeout=20
    )


def test_what_was_sent_does_not_come_up_again_when_the_signal_goes_once_more(
    phone, gateway
) -> None:
    open_phone(phone, gateway, "one", "two", "three")
    download(phone)
    downloaded(phone)
    phone.evaluate(f"location.hash = '#/triage/{quote(RUN)}'")
    ready(phone)
    hook(phone, "triage.keep").click()
    release_held(phone)
    wait_for(lambda: len(arrived(gateway)) == 1, what="the decision", page=phone)
    ready(phone)

    gateway.stop()
    phone.goto(gateway.url + "/")
    hook(phone, "download.review").click()

    expect(hook(phone, "triage.position")).to_contain_text("1 / 2")


def test_home_visited_with_no_signal_lists_the_downloads(phone, gateway) -> None:
    open_phone(phone, gateway, "one")
    download(phone)
    downloaded(phone)

    gateway.stop()
    phone.evaluate("location.hash = '#/'")

    expect(hook(phone, "inbox.offline")).to_have_text(label("download.offline_home"))
    expect(hook(phone, "download.run")).to_have_count(1)


def test_a_download_that_stops_halfway_goes_on_with_the_rest_and_never_says_downloaded(
    phone, gateway
) -> None:
    items = open_phone(phone, gateway, "one", "two", "three")
    broken = path(items[1])
    gateway.answers[broken] = (503, {"Content-Type": "text/plain"}, b"away", 0)
    download(phone)

    expect(hook(phone, "download.state-stopped")).to_be_visible()
    expect(hook(phone, "download.state-done")).to_have_count(0)
    phone.reload()  # worked out again from what is saved, not remembered; it tries again by itself and stops again
    expect(hook(phone, "download.state-stopped")).to_be_visible()
    phone.wait_for_timeout(500)
    expect(hook(phone, "download.state-done")).to_have_count(0)
    here = pinned(phone)
    assert broken not in here

    del gateway.answers[broken]
    gateway.requests.clear()
    hook(phone, "download.resume").click()

    downloaded(phone)
    assert pinned(phone) == files(*items)
    asked = [url for url in gateway.requests if url.startswith("/media/")]
    assert broken in asked
    assert not set(asked) & set(here), "a file already saved was asked for again"


def test_a_file_the_phone_lost_makes_the_run_incomplete_again(phone, gateway) -> None:
    items = open_phone(phone, gateway, "one", "two")
    download(phone)
    downloaded(phone)
    lost = path(items[0])
    gateway.answers[lost] = (503, {"Content-Type": "text/plain"}, b"away", 0)

    phone.evaluate("async (url) => (await caches.open('rg-media-1')).delete(url)", lost)
    phone.reload()

    expect(hook(phone, "download.state-stopped")).to_be_visible()
    expect(hook(phone, "download.state-done")).to_have_count(0)


def publish_original_only(gateway: Any, name: str) -> None:
    """A clip whose phone version the PC has not made."""

    thumb = b"thumb-" + name.encode()
    original = b"original-" + name.encode()
    types = {"thumb_320": "image/png", "original": "video/mp4"}
    blobs = {"thumb_320": thumb, "original": original}
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "type": "item_manifest",
        "item": {"library_id": f"lib-{name:_<8}", "sha256": sha(original)},
        "kind": "video",
        "duration_s": 5.0,
        "run_id": RUN,
        "created_at": gateway.clock.stamp(),
        "media": {
            variant: {"sha256": sha(data), "bytes": len(data), "content_type": types[variant]}
            for variant, data in blobs.items()
        },
        "display": {"model": "wan", "prompt_excerpt": "a lighthouse", "seed": 7},
        "source": "video",
    }
    response = gateway.sync.post("/sync/v1/items", json=manifest)
    assert response.status_code == 200, response.text
    by_digest = {sha(data): data for data in blobs.values()}
    for digest in response.json()["missing"]:
        assert gateway.sync.put(f"/sync/v1/media/{digest}", content=by_digest[digest]).is_success


def test_a_clip_is_included_and_one_without_a_phone_version_is_left_out_and_said_so(
    phone, gateway
) -> None:
    clip = publish_video(gateway, "good")
    publish_original_only(gateway, "bare")
    pair(phone, gateway)
    assert phone.evaluate(CONTROLLED)
    to_section(phone, "video")
    download(phone)
    downloaded(phone)

    assert pinned(phone) == files(clip, large="video")
    expect(hook(phone, "download.left-out")).to_have_text(label("download.clips_left_out", n=1))

    gateway.stop()
    phone.goto(gateway.url + "/")
    hook(phone, "download.review").click()
    player = phone.locator("video")
    expect(player).to_have_attribute("src", f"{path(clip, 'video')}?saved")
    expect(hook(phone, "triage.position")).to_contain_text("1 / 1")


def test_a_saved_clip_is_given_out_whole_and_in_parts(phone, gateway) -> None:
    clip = publish_video(gateway, "good")
    pair(phone, gateway)
    assert phone.evaluate(CONTROLLED)
    to_section(phone, "video")
    download(phone)
    downloaded(phone)
    gateway.stop()

    body = b"mobile-good" * 16
    ask = """async ([url, range]) => {
      const response = await fetch(url, { headers: range ? { Range: range } : {} });
      return [response.status, response.headers.get("Content-Range"), await response.text()];
    }"""
    address = f"{path(clip, 'video')}?saved"
    size = len(body)

    assert phone.evaluate(ask, [address, ""]) == [200, None, body.decode()]
    assert phone.evaluate(ask, [address, "bytes=0-"]) == [
        206,
        f"bytes 0-{size - 1}/{size}",
        body.decode(),
    ]
    assert phone.evaluate(ask, [address, "bytes=5-9"]) == [
        206,
        f"bytes 5-9/{size}",
        body[5:10].decode(),
    ]
    assert phone.evaluate(ask, [address, "bytes=-4"]) == [
        206,
        f"bytes {size - 4}-{size - 1}/{size}",
        body[-4:].decode(),
    ]
    assert phone.evaluate(ask, [address, f"bytes={size}-"])[0] == 416


def test_a_small_limit_and_clear_cached_pictures_leave_a_download_alone(phone, gateway) -> None:
    phone.add_init_script("localStorage.setItem('rg.media.cap', '1')")
    items = open_phone(phone, gateway, "one", "two")
    download(phone)
    downloaded(phone)
    phone.evaluate("location.hash = '#/settings'")
    expect(hook(phone, "download.space")).to_contain_text("Runs: 1")

    hook(phone, "settings.clear").click()

    expect(hook(phone, "core.toast")).to_have_text(label("settings.cleared"))
    phone.reload()  # the worker tidies up when the app is opened
    downloaded(phone)
    assert pinned(phone) == files(*items)


def test_a_download_is_removed_by_hand(phone, gateway) -> None:
    open_phone(phone, gateway, "one", "two")
    download(phone)
    downloaded(phone)

    hook(phone, "download.remove").click()
    hook(phone, "download.remove-confirm").click()

    expect(hook(phone, "download.download")).to_be_visible()
    assert phone.evaluate(RECORDS) == []
    assert pinned(phone) == []


def test_a_phone_that_is_no_longer_paired_keeps_no_download(phone, gateway) -> None:
    open_phone(phone, gateway, "one", "two")
    download(phone)
    downloaded(phone)

    revoke(gateway)
    phone.reload()

    wait_for(lambda: phone.evaluate(RECORDS) == [], what="the record to go", page=phone)
    wait_for(lambda: phone.evaluate(KEPT) == [], what="the files to go", page=phone)


def test_a_stage_group_is_downloaded_whole_and_decided_with_no_signal(phone, gateway) -> None:
    members = publish_group(gateway, "grp")
    open_phone(phone, gateway)
    download(phone)
    downloaded(phone)
    assert set(files(*members)) <= set(pinned(phone))
    gateway.stop()
    phone.goto(gateway.url + "/")
    hook(phone, "download.review").click()
    group_ready(phone)
    hook(phone, "stage.neither").click()
    release_held(phone)
    signal_back(phone, gateway)
    wait_for(lambda: len(arrived(gateway)) == 2, what="the decisions", page=phone, timeout=40)
    phone.wait_for_timeout(1500)
    assert arrived(gateway) == Counter({member["library_id"]: 1 for member in members})
    wait_for(
        lambda: phone.evaluate(RECORDS) == [], what="the download to go", page=phone, timeout=20
    )
