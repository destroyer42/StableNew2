"""REFPACK-PHONE-2 in a real browser: a pack row's units on a 375 x 812 phone.

The row sheet shows the row's own units read only, adds a run-only Face reference from the folder of reference pictures
and a Pose from the OpenPose library (named by digest), and the run sends them as ``row_units``. The PC is played through
the sync API; the pictures are neutral samples.
"""

from __future__ import annotations

import hashlib

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_run_pack import (
    DIGEST,
    PACK,
    ROWS,
    RUN_SET,
    controls,
    fits_the_width,
    put_section,
)

FACE = hashlib.sha256(b"ann").hexdigest()
POSE = hashlib.sha256(b"stand").hexdigest()
PICTURES = {
    "pictures": [
        {"name": "ann.png", "digest": FACE, "kind": "face"},
        {"name": "refpack_stand_yaw00.png", "digest": POSE, "kind": "pose"},
    ],
    "face": {"model": "ip-adapter-faceid-plusv2_sdxl", "weight": 0.8},
}
OWN = {
    "type": "identity",
    "model": "ip-adapter-faceid-plusv2_sdxl",
    "weight": 0.8,
    "picture": "me.png",
}


def publish(gateway) -> None:
    rows = [{**row, "units": [OWN] if row["index"] == 1 else []} for row in ROWS]
    listed = [
        {
            "index": row["index"],
            "label": row["positive"],
            "positive": row["positive"],
            "has_negative": bool(row["negative"]),
        }
        for row in ROWS
    ]
    put_section(
        gateway,
        "packs",
        {
            "packs": [
                {
                    "id": PACK,
                    "label": "Forest walk",
                    "digest": DIGEST,
                    "row_count": 3,
                    "pages": 1,
                    "rows": listed,
                }
            ]
        },
    )
    put_section(
        gateway,
        f"pack/{PACK}",
        {"pack": PACK, "digest": DIGEST, "page": 1, "pages": 1, "rows": rows},
    )
    cfg = {"key": "cfg_scale", "label": "CFG", "kind": "number", "min": 1, "max": 30, "step": 0.5}
    run_set = {**RUN_SET, "settings": [*RUN_SET["settings"], cfg]}
    put_section(gateway, "settings", {"sets": [run_set]})
    put_section(gateway, "refpack", PICTURES)


def open_row(phone, gateway, row: int) -> None:
    phone.set_viewport_size(viewport(PHONE))
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate(
            "localStorage.getItem('rg.section.refpack') !== null"
            " && localStorage.getItem('rg.section.packs') !== null"
        ),
        what="the pack and its pictures on the phone",
        page=phone,
    )
    phone.goto(f"/#/create/pack/{PACK}")
    hook(phone, "create.row_edit").nth(row - 1).click()


def test_a_rows_own_units_are_read_only_and_a_face_and_pose_are_sent_for_this_run(
    phone, gateway
) -> None:
    gateway.publish("one")
    publish(gateway)
    gateway.outbox_page()
    open_row(phone, gateway, 1)

    expect(hook(phone, "create.unit.own")).to_have_text(
        "Face reference · ip-adapter-faceid-plusv2_sdxl · 0.8 · me.png"
    )
    face = hook(phone, "create.unit.face")
    pose = hook(phone, "create.unit.pose")
    assert [o.text_content() for o in face.locator("option").all()] == ["None", "ann.png"]
    assert [o.text_content() for o in pose.locator("option").all()] == [
        "None",
        "refpack_stand_yaw00.png",
    ]
    assert fits_the_width(phone)
    face.select_option(label="ann.png")
    pose.select_option(label="refpack_stand_yaw00.png")
    hook(phone, "create.row_use").click()
    expect(hook(phone, "create.row_tick").first).to_be_checked()  # a row with pictures is run
    expect(phone.locator(".pack-row.edited")).to_contain_text(
        "Your Face reference and Pose picture"
    )

    hook(phone, "create.go").click()
    [asked] = wait_for(lambda: controls(gateway, "prepare"), what="the run request", page=phone)
    params = asked["control_request"]["params"]
    assert params["rows"] == [1]
    assert params["row_units"] == [
        {"row": 1, "kind": "face", "picture": FACE},
        {"row": 1, "kind": "pose", "picture": POSE},
    ]


FACE_MODELS = {
    "models": [
        {
            "id": "ip-adapter-faceid-plusv2_sdxl",
            "label": "ip-adapter-faceid-plusv2_sdxl",
            "available": True,
            "missing": [],
        },
        {
            "id": "ip-adapter-plus-face_sdxl_vit-h",
            "label": "ip-adapter-plus-face_sdxl_vit-h",
            "available": False,
            "missing": ["models/ControlNet/ip-adapter-plus-face_sdxl_vit-h.safetensors"],
        },
        {
            "id": "instant-id_face-adapter_sdxl",
            "label": "InstantID",
            "available": True,
            "missing": [],
            "values": {
                "weight": 0.6,
                "keypoints_weight": 0.7,
                "keypoints_start": 0,
                "keypoints_end": 0.6,
            },
            "cfg": 4.5,
        },
    ]
}


def test_instantid_is_one_choice_and_its_cfg_is_used_only_when_ticked(phone, gateway) -> None:
    gateway.publish("one")
    publish(gateway)
    put_section(gateway, "face_models", FACE_MODELS)
    gateway.outbox_page()
    open_row(phone, gateway, 1)

    model = hook(phone, "create.face.model")
    expect(model).to_be_hidden()  # no face picture, no face model
    hook(phone, "create.unit.face").select_option(label="ann.png")
    expect(model).to_be_visible()
    missing = model.locator("option").nth(1)
    expect(missing).to_be_disabled()
    expect(missing).to_contain_text("ip-adapter-plus-face_sdxl_vit-h.safetensors")
    model.select_option(label="InstantID")
    expect(hook(phone, "create.face.keypoints_end")).to_have_value("0.6")
    expect(hook(phone, "create.face.cfg")).not_to_be_checked()
    assert fits_the_width(phone)

    hook(phone, "create.face.weight").fill("9")
    hook(phone, "create.row_use").click()
    expect(hook(phone, "create.row_error")).to_contain_text("between 0 and 2")
    hook(phone, "create.face.weight").fill("0.5")
    hook(phone, "create.row_use").click()

    hook(phone, "create.go").click()
    [asked] = wait_for(lambda: controls(gateway, "prepare"), what="the run request", page=phone)
    params = asked["control_request"]["params"]
    assert params["row_units"] == [
        {
            "row": 1,
            "kind": "face",
            "picture": FACE,
            "model": "instant-id_face-adapter_sdxl",
            "values": {"weight": 0.5},
        }
    ]
    assert "cfg_scale" not in params.get("settings", {})


def test_the_ticked_cfg_stands_in_the_runs_settings(phone, gateway) -> None:
    gateway.publish("one")
    publish(gateway)
    put_section(gateway, "face_models", FACE_MODELS)
    gateway.outbox_page()
    open_row(phone, gateway, 1)
    hook(phone, "create.unit.face").select_option(label="ann.png")
    hook(phone, "create.face.model").select_option(label="InstantID")
    hook(phone, "create.face.cfg").check()
    hook(phone, "create.row_use").click()
    hook(phone, "create.go").click()
    [asked] = wait_for(lambda: controls(gateway, "prepare"), what="the run request", page=phone)
    assert asked["control_request"]["params"]["settings"] == {"cfg_scale": 4.5}
