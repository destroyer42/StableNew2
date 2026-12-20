"""PHONE-UX-23: the phone's send list (``core/outbox-*.js`` and ``sw-outbox.js``) run under Node against a fake browser
(``fake_phone.mjs``): the move from the old store, restarts, and one sender among two tabs and the worker. Skipped where
Node is not installed; the browser journeys are in ``tests/phone_e2e/test_send_list.py``."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.review_gateway_service.conftest import GATEWAY_ROOT

STATIC = GATEWAY_ROOT / "review_gateway" / "static"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")
NAMES = "disk, entry, faults, gateway, oldKeys, seed, sleep, small, stored, syncs, tab, worker"


@pytest.fixture
def run(tmp_path: Path):
    def go(source: str) -> Any:
        copies = [tmp_path / f"tab{index}" for index in range(3)]
        for copy in copies:
            shutil.copytree(STATIC / "core", copy)
            (copy / "package.json").write_text('{"type": "module"}', encoding="utf-8")
        phone = (Path(__file__).parent / "fake_phone.mjs").as_uri()
        script = tmp_path / "case.mjs"
        script.write_text(
            f"import * as phone from {json.dumps(phone)};\nconst {{ {NAMES} }} = phone;\n"
            f"phone.report(await (async () => {{ {source} }})());\n",
            encoding="utf-8",
        )
        done = subprocess.run(
            [NODE, str(script), str(STATIC), *map(str, copies)],
            capture_output=True,
            encoding="utf-8",
            check=False,
            timeout=60,
        )
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    return go


# --- the move -------------------------------------------------------------------------------------------------------


def test_the_move_takes_every_entry_in_order_and_clears_the_old_store(run) -> None:
    found = run("""
        seed(["a", "b", "c"], ["r"]);
        const one = await tab();
        return [one.waiting(), one.refused(), stored().sort(), Object.keys(small), one.notMoved()];
    """)
    rows = ["rg.rejected/r", "rg.unsent/a", "rg.unsent/b", "rg.unsent/c"]
    assert found == [["a", "b", "c"], ["r"], rows, [], False]


# Each is a place where the move stops, as a crash or a failing disk would stop it.
STOPS = {
    "no database": "faults.open = true",
    "a database that never answers": "faults.hang = true",
    "the copies are not written": "faults.writes = 0",
    "the copies do not read back": "faults.badRead = true",
    "the mark is not written": "faults.stopAt = 'rg.outbox.moved'",
    "the old list is not cleared": "faults.stopAt = 'rg.unsent'",
    "half of the old store is cleared": "faults.stopAt = 'rg.rejected'",
    "the copies are not let in": "faults.writes = 1",
}


@pytest.mark.parametrize("stop", STOPS.values(), ids=STOPS.keys())
def test_a_move_that_stops_anywhere_loses_nothing_and_a_second_run_sends_each_once(
    run, stop: str
) -> None:
    found = run(f"""
        seed(["a", "b"], ["r"]);
        {stop};
        const told = (await tab()).notMoved();
        const kept = [...oldKeys("rg.unsent"), ...stored().map((id) => id.split("/")[1])];
        Object.assign(faults, {{ open: false, hang: false, writes: Infinity, badRead: false, stopAt: "" }});
        const second = await tab();
        const lists = [second.waiting(), second.refused()];
        const third = await tab();
        await Promise.all([second.flush(), third.flush(), worker().send()]);
        return {{ told, kept, lists, posts: gateway.posts, left: Object.keys(small), stored: stored() }};
    """)
    assert found["told"] is True, "Needs you says so"
    assert {"a", "b"} <= set(found["kept"])
    assert found["lists"] == [["a", "b"], ["r"]]
    assert found["posts"] == ["a", "b"]
    assert found["left"] == [] and found["stored"] == ["rg.rejected/r"]


def test_until_the_move_works_the_old_store_is_used_and_still_sent(run) -> None:
    found = run("""
        seed(["a"]);
        faults.open = true;
        const one = await tab();
        one.add(entry("b"));
        const old = oldKeys("rg.unsent");
        await one.flush();
        return [old, gateway.posts, oldKeys("rg.unsent")];
    """)
    assert found == [["a", "b"], ["a", "b"], []]


def test_with_nothing_waiting_a_browser_without_the_database_is_no_trouble(run) -> None:
    assert run("faults.open = true; return (await tab()).notMoved();") is False


def test_two_tabs_opened_together_move_the_entries_once(run) -> None:
    found = run("""
        seed(["a", "b"]);
        const [one, two] = await Promise.all([tab(), tab()]);
        await Promise.all([one.flush(), two.flush()]);
        return [gateway.posts, stored()];
    """)
    assert found == [["a", "b"], []]


# --- sending --------------------------------------------------------------------------------------------------------


def test_two_tabs_and_the_worker_never_send_one_entry_twice_or_two_at_a_time(run) -> None:
    found = run("""
        const one = await tab(), two = await tab();
        const keys = [..."abcdefghijkl"];
        keys.forEach((key, i) => (i % 2 ? one : two).add(entry(key)));
        await Promise.all([one.flush(), worker().send(), two.flush(), worker().send(), one.flush()]);
        await Promise.all([one.flush(), two.flush()]);
        await sleep(50);
        const left = [one.waiting(), two.waiting(), stored()];
        return { posts: gateway.posts.sort().join(""), most: gateway.most, left, heard: two.answers.length };
    """)
    assert found == {"posts": "abcdefghijkl", "most": 1, "left": [[], [], []], "heard": 12}


def test_a_lost_reply_is_sent_again_with_the_same_key_by_whoever_is_next(run) -> None:
    found = run("""
        const one = await tab();
        one.add(entry("a"));
        gateway.loseReply = 1;
        await one.flush();
        const asked = [...syncs], waiting = one.waiting();
        await worker().send();
        await sleep(50);
        return [asked, waiting, gateway.posts, gateway.records.size, one.waiting(), one.answers];
    """)
    assert found == [["rg-outbox"], ["a"], ["a", "a"], 1, [], [["a", "pending", "elsewhere"]]]


def test_the_worker_without_a_signal_fails_so_that_the_browser_tries_again(run) -> None:
    found = run("""
        const one = await tab();
        one.add(entry("a"));
        await one.latest("rg.unsent");
        gateway.down = true;
        return [await worker().send().then(() => "ended", () => "failed"), stored()];
    """)
    assert found == ["failed", ["rg.unsent/a"]]


def test_a_refusal_in_the_worker_is_kept_for_needs_you(run) -> None:
    found = run("""
        const one = await tab();
        one.add(entry("a"), entry("b"));
        await one.latest("rg.unsent");
        gateway.answer = (sent) => sent.idempotency_key === "a" && [404, "unknown_item"];
        await worker().send();
        await sleep(50);
        return [one.waiting(), one.readList("rg.rejected").map((e) => [e.idempotency_key, e.reason])];
    """)
    assert found == [[], [["a", "unknown_item"]]]


def test_a_held_decision_is_sent_by_nobody_and_an_undo_takes_it_back_everywhere(run) -> None:
    found = run("""
        const one = await tab(), two = await tab();
        one.add(entry("a", { held_until: Date.now() + 150 }));
        await one.latest("rg.unsent");
        const work = worker().send();
        await two.flush();
        await sleep(100);
        one.changeList("rg.unsent", one.without("a"));
        await work;
        await two.flush();
        return [gateway.posts, stored()];
    """)
    assert found == [[], []]


def test_a_change_to_an_entry_the_worker_has_sent_does_not_bring_it_back(run) -> None:
    found = run("""
        const one = await tab();
        one.add(entry("a"));
        await one.latest("rg.unsent");
        const work = worker().send();
        await sleep(1);
        one.changeList("rg.unsent", (list) => list.map((e) => ({ ...e, note: "x" })));
        await work;
        one.changeList("rg.unsent", (list) => list.map((e) => ({ ...e, note: "y" })));
        await one.flush();
        return [gateway.posts, stored()];
    """)
    assert found == [["a"], []]


# --- restarts -------------------------------------------------------------------------------------------------------


def test_the_list_survives_a_page_that_died_before_its_write_was_done(run) -> None:
    found = run("""
        const one = await tab();
        one.add(entry("a"));
        await one.latest("rg.unsent");
        faults.writes = 0;
        one.add(entry("b"));
        one.changeList("rg.unsent", one.without("a"));
        await one.latest("rg.unsent");
        const before = [stored(), one.waiting()];
        faults.writes = Infinity;
        const two = await tab();
        const after = two.waiting();
        await two.flush();
        await one.flush(); // the first page was alive after all: its changes are not carried out a second time
        return [before, after, gateway.posts, Object.keys(small), stored()];
    """)
    assert found == [[["rg.unsent/a"], ["b"]], ["b"], ["b"], [], []]


def test_a_database_that_fails_later_does_not_stop_the_sending(run) -> None:
    found = run("""
        const one = await tab();
        faults.writes = 0;
        one.add(entry("a"), entry("b"));
        await one.flush();
        faults.writes = Infinity;
        return [gateway.posts, (await tab()).waiting()];
    """)
    assert found == [["a", "b"], []]


def test_entries_keep_the_order_they_are_put_in(run) -> None:
    found = run("""
        const one = await tab();
        one.add(entry("a"), entry("b"), entry("c"));
        one.changeList("rg.unsent", ([a, b, c]) => [c, b, a]);
        one.add(entry("d"));
        await one.latest("rg.unsent");
        return [one.waiting(), (await tab()).waiting()];
    """)
    assert found == [["c", "b", "a", "d"]] * 2


def test_the_worker_and_the_page_have_the_same_rules(run) -> None:
    found = run("""
        const page = (await tab()).rules, work = worker(), out = [];
        const entries = [entry("d", { reason: "x", held_until: 1, note: "n" }),
          { action: "fix_face", params: {}, idempotency_key: "r" },
          { control: "run_pack", target: {}, params: {}, idempotency_key: "c", extra: 1 }];
        const answers = [{}, ...["pending", "applied", "refused", "cancelled"].map((state) => ({ state })),
          { error: "too_many_pending" }, { error: "busy" }];
        for (const one of entries) {
          out.push([page.requestFor(one), work.request(one)]);
          for (const status of [0, 200, 400, 401, 404, 409, 429, 500, 503])
            for (const data of answers) out.push([page.judge(one, status, data), work.judge(one, status, data)]);
        }
        return out;
    """)
    assert len(found) == 3 * (1 + 9 * 7)
    for page, worker in found:
        assert page == worker
    path, body = found[0][0]
    assert path == "/api/decisions" and "held_until" not in body and "reason" not in body
