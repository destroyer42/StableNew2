"""PHONE-UX-22: the phone's lists a page at a time, counted in the database."""

from __future__ import annotations

import json
from contextlib import contextmanager

import pytest

from tests.review_gateway_service.conftest import sha
from tests.review_gateway_service.test_stage_groups import member, publish

RUN = "20261125_101500_pack"
BATCH = {"batch_id": "0f8fad5b-d9cb-469f-a165-70867728950e", "name": "Lighthouses"}


def pages(rig, path: str, key: str, limit: int) -> tuple[list, dict]:
    """Every page of ``path`` from the start: ``(entries, totals)``."""

    base, _, query = path.partition("?")
    asked = dict(part.split("=") for part in query.split("&") if part)
    found: list = []
    after = None
    while True:
        body = get(rig, base, **asked, limit=limit, **({"after": after} if after else {}))
        assert len(body[key]) <= limit
        found += body[key]
        after = body["next"]
        if after is None:
            return found, body["totals"]
        assert body[key], "an empty page has no next"


def get(rig, path: str, **params) -> dict:
    response = rig.phone.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def world(rig):
    """Three runs, one batch across two runs and a stage pair, newer work arriving later, some of it decided."""

    rig.first = publish(rig, "one")
    rig.clock.advance(minutes=1)
    publish(rig, "stage1", member(1))
    rig.clock.advance(minutes=1)
    publish(rig, "batch1", run_id="20261125_110000_batch", batch=BATCH)
    rig.clock.advance(minutes=1)
    rig.second = publish(rig, "two", run_id="20261125_120000_other", source="pipeline")
    publish(rig, "three", run_id="20261125_120000_other", source="pipeline")
    rig.clock.advance(minutes=1)
    publish(rig, "stage2", member(2))
    publish(rig, "batch2", run_id="20261125_130000_batch", batch=BATCH)
    rig.pair()
    rig.decide(rig.first, "keep", favorite=True)
    rig.decide(rig.second, "delete")
    return rig


LISTS = [
    ("/api/runs", "runs"),
    ("/api/runs?groups=1", "runs"),
    ("/api/runs?source=pipeline&groups=1", "runs"),
    ("/api/runs/all", "items"),
    ("/api/runs/all?groups=1", "items"),
    ("/api/runs/all:other?groups=1", "items"),
    (f"/api/runs/{RUN}", "items"),
    (f"/api/runs/{RUN}?groups=1", "items"),
    (f"/api/runs/batch:{BATCH['batch_id']}?groups=1", "items"),
]


@pytest.mark.parametrize(("path", "key"), LISTS)
@pytest.mark.parametrize("limit", [1, 2, 500])
def test_the_pages_hold_every_entry_once_in_the_unpaged_order(world, path, key, limit) -> None:
    whole = world.phone.get(path).json()[key]

    found, _totals = pages(world, path, key, limit)

    assert whole and found == whole


def test_the_totals_count_the_whole_list_not_the_page(world) -> None:
    runs = world.phone.get("/api/runs?groups=1").json()["runs"]
    stream = world.phone.get("/api/runs/all?groups=1").json()["items"]
    run = world.phone.get(f"/api/runs/{RUN}?groups=1").json()["items"]

    assert get(world, "/api/runs", groups=1, limit=1)["totals"] == {
        "runs": len(runs),
        "undecided": sum(entry["undecided"] for entry in runs),
        "refused": sum(entry["refused"] for entry in runs),
    }
    assert get(world, "/api/runs/all", groups=1, limit=1)["totals"] == {
        "all": len(stream),
        "todo": len(stream),
    }
    assert get(world, f"/api/runs/{RUN}", groups=1, limit=1)["totals"] == {
        "all": len(run),
        "todo": sum(item["state"] in ("undecided", "refused") for item in run),
    }


def test_a_phone_that_asks_for_no_page_gets_what_it_got_before(world) -> None:
    assert set(get(world, "/api/runs")) == {"runs"}
    assert set(get(world, "/api/runs/all", groups=1)) == {"run_id", "name", "items"}
    assert set(get(world, "/api/sections")) == {"now", "sections"}


def test_sections_page_by_section_with_totals_over_all_of_them(world) -> None:
    whole = get(world, "/api/sections", groups=1)["sections"]
    assert [entry["id"] for entry in whole] == ["pipeline", "other"]

    found, totals = pages(world, "/api/sections?groups=1", "sections", 1)

    assert found == whole
    assert totals == {name: sum(entry[name] for entry in whole) for name in ("unreviewed", "new")}


def test_a_stage_group_counts_once_in_the_section_of_its_latest_stage(rig) -> None:
    publish(rig, "stage2", member(2), source="video")
    publish(rig, "stage1", member(1), source="pipeline")
    rig.pair()

    def counted(**params) -> list[tuple[str, int, int]]:
        sections = get(rig, "/api/sections", **params)["sections"]
        return sorted((entry["id"], entry["total"], entry["unreviewed"]) for entry in sections)

    assert counted(groups=1) == [("video", 1, 1)]
    assert counted() == [("pipeline", 1, 1), ("video", 1, 1)]


@pytest.mark.parametrize(
    ("path", "key"),
    [("/api/runs", "runs"), ("/api/runs/all", "items"), ("/api/sections", "sections")],
)
def test_an_unchanged_list_answers_short_until_something_changes(world, path, key) -> None:
    first = get(world, path, groups=1, version="")
    held = first["version"]
    assert first[key]

    world.clock.advance(minutes=1)
    again = get(world, path, groups=1, version=held)

    assert again["unchanged"] is True and again["version"] == held
    assert set(again) == {"unchanged", "version"} | ({"now"} if key == "sections" else set())

    publish(world, "newer", run_id="20261125_140000_newer")
    changed = get(world, path, groups=1, version=held)

    assert changed["version"] != held and changed[key]


def test_a_decision_between_two_pages_does_not_skip_an_entry(world) -> None:
    whole = get(world, "/api/runs/all", groups=1)["items"]
    first = get(world, "/api/runs/all", groups=1, limit=2)
    world.decide({name: first["items"][0][name] for name in ("library_id", "sha256")}, "keep")

    rest = get(world, "/api/runs/all", groups=1, limit=500, after=first["next"])["items"]

    assert [item["library_id"] for item in rest] == [item["library_id"] for item in whole[2:]]


@pytest.mark.parametrize(
    "params",
    [
        {"limit": "0"},
        {"limit": "501"},
        {"limit": "-1"},
        {"limit": "ten"},
        {"after": "nonsense"},
        {"after": "WyJ4Il0x"},
    ],
)
@pytest.mark.parametrize("path", ["/api/runs", "/api/runs/all", "/api/sections"])
def test_a_page_that_cannot_be_read_is_refused(world, path, params) -> None:
    response = world.phone.get(path, params=params)

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "invalid_request"


# --- scale -------------------------------------------------------------------------------------------------------


def fill(store, count: int) -> None:
    """``count`` ready items written straight to the database: runs of ten, batches, stage pairs, rework results, desk
    results, and a decision on every third item."""

    keys = [(f"scale-{number:06d}", sha(str(number).encode())) for number in range(count)]
    with store.write() as db:
        for number, key in enumerate(keys):
            batch = f"batch{number // 500}" if number % 7 == 0 else None
            group = f"group{number // 2}" if number % 10 in (4, 5) else None
            parent = keys[number - 1] if number % 10 == 3 else (None, None)
            made_from = keys[number - 2] if number % 10 == 8 else (None, None)
            db.execute(
                "INSERT INTO item (library_id, sha256, run_id, kind, created_at, display, ready_at, batch_id, batch,"
                " parent_library_id, parent_sha256, stage_group, stage_group_id, input_library_id, input_sha256)"
                " VALUES (?, ?, ?, 'image', ?, '{}', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    *key,
                    f"run{number // 10:04d}",
                    f"2026-11-01T00:00:00.{number:06d}Z",
                    "2026-11-01T01:00:00.000000Z",
                    batch,
                    json.dumps({"batch_id": batch, "name": batch}) if batch else None,
                    *parent,
                    json.dumps({"group": group, "order": number % 2, "of": 2, "stage_path": "a+b"})
                    if group
                    else None,
                    group,
                    *made_from,
                ),
            )
            db.execute(
                "INSERT INTO item_media VALUES (?, ?, 'thumb_320', ?, 1, 'image/jpeg')",
                (*key, sha(b"thumb")),
            )
            if number % 3 == 0:
                record = f"record-{number}"
                db.execute(
                    "INSERT INTO outbox (record_id, idempotency_key, device_id, library_id, sha256, record, status,"
                    " kind) VALUES (?, ?, 'device', ?, ?, ?, 'pending', 'decision')",
                    (record, record, *key, json.dumps({"decision": {"verdict": "keep"}})),
                )
                db.execute(
                    "UPDATE item SET latest_record_id = ? WHERE library_id = ? AND sha256 = ?",
                    (record, *key),
                )


@contextmanager
def queries(store):
    """The statements ``store`` reads with while the block runs."""

    seen: list[str] = []
    connect = store.connection

    @contextmanager
    def traced():
        with connect() as db:
            db.set_trace_callback(
                lambda sql: seen.append(sql)
                if sql.lstrip().startswith(("SELECT", "WITH"))
                else None
            )
            yield db

    store.connection = traced
    try:
        yield seen
    finally:
        store.connection = connect


@pytest.mark.parametrize("count", [40, 3000])
def test_each_list_call_makes_the_same_few_queries_however_long_the_list(rig, count) -> None:
    store = rig.gateway.store
    fill(store, count)
    calls = {
        "sections": lambda: store.sections({}, groups=True),
        "runs": lambda: store.runs(groups=True),
        "runs page": lambda: store.runs_page(None, groups=True, after=None, limit=50),
        "run": lambda: store.run_items("run0000", groups=True),
        "run page": lambda: store.run_items_page("run0000", groups=True, after=None, limit=50),
        "stream": lambda: store.run_items("all", groups=True),
        "stream page": lambda: store.run_items_page("all", groups=True, after=None, limit=50),
    }

    made = {}
    for name, call in calls.items():
        with queries(store) as seen:
            call()
        made[name] = len(seen)

    assert made == {
        "sections": 1,
        "runs": 1,
        "runs page": 1,
        "run": 8,
        "run page": 9,
        "stream": 8,
        "stream page": 9,
    }
    listed = store.run_items_page("all", groups=True, after=None, limit=50)
    assert len(listed["items"]) == min(50, listed["totals"]["todo"])
    assert any(item["compare"] for item in listed["items"])
