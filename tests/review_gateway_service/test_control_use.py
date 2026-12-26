"""CONTROL-USE-COUNT: the phone's counts through the gateway to the PC (``/api/control-use``)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from src.app.review_gateway_use import take_phone_use
from src.services.control_use import ControlUse, ControlUseFile

KEY = "use-batch-0001-abcdef"
DAY = "2026-11-25"


def row(name: str, count: int = 1) -> dict:
    return {"day": DAY, "name": name, "count": count}


def send(phone, *counts: dict, key: str = KEY):
    return phone.post("/api/control-use", json={"idempotency_key": key, "counts": list(counts)})


def waiting(rig) -> dict:
    response = rig.sync.get("/sync/v1/control-use")
    assert response.status_code == 200, response.text
    return response.json()


def taken(rig, batch: str) -> None:
    body = {"schema_version": waiting_version(rig), "type": "control_use_taken", "batch": batch}
    assert rig.sync.post("/sync/v1/control-use", json=body).status_code == 200


def waiting_version(rig) -> str:
    return rig.sync.get("/sync/v1/health").json()["schema_version"]


def test_the_pc_is_given_fixed_names_only_and_each_delivery_once(rig) -> None:
    rig.pair()

    assert send(rig.phone, row("tabs.queue", 2), row("what I typed")).json() == {"state": "stored"}
    assert send(rig.phone, row("tabs.queue", 2)).json() == {"state": "duplicate"}
    send(rig.phone, row("tabs.queue"), key="use-batch-0002-abcdef")

    first = waiting(rig)
    assert first["counts"] == [row("tabs.queue", 3)]
    assert waiting(rig) == first  # held until the PC says it has it

    taken(rig, first["batch"])
    assert waiting(rig)["batch"] == ""


def test_only_a_paired_phone_may_send_and_a_bad_batch_is_refused(rig) -> None:
    assert send(rig.phone, row("tabs.queue")).status_code == 401
    rig.pair()

    assert send(rig.phone, {**row("tabs.queue"), "text": "x"}).status_code == 422
    assert send(rig.phone, {**row("tabs.queue"), "day": "yesterday"}).status_code == 422


class _Client:
    """The PC's two calls, over the test gateway."""

    def __init__(self, rig) -> None:
        self.rig = rig

    def control_use(self):
        found = waiting(self.rig)
        rows = [(one["day"], one["name"], one["count"]) for one in found["counts"]]
        return (found["batch"], rows) if found["batch"] else None

    def control_use_taken(self, batch: str) -> None:
        taken(self.rig, batch)


def test_a_pc_that_could_not_store_a_batch_is_given_it_again(rig, tmp_path: Path) -> None:
    rig.pair()
    send(rig.phone, row("tabs.queue", 4))
    today = date.fromisoformat(DAY)
    broken = tmp_path / "broken.json"
    broken.mkdir()

    take_phone_use(_Client(rig), ControlUse(ControlUseFile(broken, lambda: today)))
    good = ControlUse(ControlUseFile(tmp_path / "use.json", lambda: today))
    take_phone_use(_Client(rig), good)

    assert good.file.read()[0] == {DAY: {"phone:tabs.queue": 4}}
    assert waiting(rig)["batch"] == ""
