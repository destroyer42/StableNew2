"""VIDEO-04: StableNew's own ComfyUI nodes, from the repository folder to a refused or admitted job.

Temporary folders only; no test here touches a real ComfyUI install.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.video import comfy_dependency_probe as probe_mod
from src.video import comfy_process_manager as manager_mod
from src.video import owned_comfy_nodes as owned_mod
from src.video import workflow_preflight as preflight_mod
from src.video.comfy_dependency_probe import ComfyDependencyProbe, missing_dependency_message
from src.video.comfy_process_manager import ComfyProcessConfig, ComfyProcessManager
from src.video.comfy_runtime_setup import ComfyLaunchFacts
from src.video.managed_comfy_runtime import ManagedComfyContractError
from src.video.workflow_contracts import WorkflowDependencySpec
from tests.helpers.owned_comfy_node import (
    ALLOWED_IMPORTS,
    OWNED_NODES,
    imported_packages,
    load_owned_node,
)
from tests.helpers.video_contract_registry import build_synthetic_contract_registry
from tools.runtime import verify_managed_comfy as verifier

HOLD_FILE, HOLD_CLASS = "stablenew_hold_frames.py", "StableNewHoldStartFrames"
BODY = b"NODE_CLASS_MAPPINGS = {}\n"
SHA = hashlib.sha256(BODY).hexdigest()


# ------------------------------------------------------------------ the list and the node files


def test_the_contract_the_folder_and_the_verifier_agree() -> None:
    owned = owned_mod.load_owned_nodes()
    assert {p.name for p in OWNED_NODES.iterdir() if p.name != "__pycache__"} == set(owned)
    for name, digest in owned.items():
        content = owned_mod.repository_node_bytes(OWNED_NODES / name)
        assert hashlib.sha256(content).hexdigest() == digest
    assert verifier.OWNED_NODE_SOURCE_DIR == owned_mod.OWNED_NODE_SOURCE_DIR
    assert verifier.load_manifest()["custom_nodes"]["owned_files"] == owned


# Adds no node, and needs ComfyUI's web server instead of torch (tests/video/test_comfy_request_guard.py).
_REQUEST_GUARD = OWNED_NODES / "stablenew_request_guard.py"


def test_the_request_guard_imports_only_the_web_server() -> None:
    assert imported_packages(_REQUEST_GUARD) == {"__future__", "re", "aiohttp", "server"}


@pytest.mark.parametrize(
    "path", sorted({*OWNED_NODES.glob("*.py")} - {_REQUEST_GUARD}), ids=lambda p: p.stem
)
def test_every_owned_node_imports_only_torch_and_comfy_and_maps_a_class(path, monkeypatch) -> None:
    assert imported_packages(path) <= ALLOWED_IMPORTS
    mappings = load_owned_node(path, monkeypatch).NODE_CLASS_MAPPINGS
    assert mappings and all(name.startswith("StableNew") for name in mappings)


def test_the_harness_gives_a_node_only_the_comfy_modules_it_is_told_about(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    node = tmp_path / "stablenew_x.py"
    node.write_text("import comfy.utils\nout = comfy.utils.double\n", encoding="utf-8")
    module = load_owned_node(node, monkeypatch, {"comfy.utils": {"double": lambda a: a * 2}})
    assert module.out(np.ones((1, 4, 5, 3, 2))).shape == (1, 4, 5, 3, 2)
    with pytest.raises(ImportError):
        load_owned_node(node, monkeypatch)


# ------------------------------------------------------------------ the copy made at launch


@pytest.fixture
def install(tmp_path: Path) -> SimpleNamespace:
    """A repository holding one listed node, and a marked install without it."""

    root, managed = tmp_path / "repo", tmp_path / "v0-py313"
    origin = root / owned_mod.OWNED_NODE_SOURCE_DIR
    origin.mkdir(parents=True)
    (origin / "stablenew_a.py").write_bytes(BODY.replace(b"\n", b"\r\n"))
    (origin / "stablenew_not_listed.py").write_bytes(BODY)
    manifest = root / "contract.json"
    section = {
        "policy": "owned_only",
        "source_dir": owned_mod.OWNED_NODE_SOURCE_DIR,
        "allowed_entries": ["__pycache__"],
        "owned_files": {"stablenew_a.py": SHA},
    }
    manifest.write_text(json.dumps({"custom_nodes": section}), encoding="utf-8")
    nodes = managed / "source" / "custom_nodes"
    nodes.mkdir(parents=True)
    main = managed / "source" / "main.py"
    main.write_text("", encoding="utf-8")
    marker = managed / owned_mod.INSTALL_MARKER
    # Windows PowerShell writes the marker with a byte-order mark.
    marker.write_text(
        json.dumps({"created_by": "bootstrap_managed_comfy_windows.ps1"}), encoding="utf-8-sig"
    )

    def run() -> dict[str, str]:
        return owned_mod.install_owned_nodes(
            ["python", str(main)], None, manifest=manifest, root=root
        )

    return SimpleNamespace(
        run=run, nodes=nodes, managed=managed, marker=marker, manifest=manifest, origin=origin
    )


def test_launch_copies_the_listed_file_and_nothing_else(install) -> None:
    before = {p.name for p in install.managed.iterdir()}
    assert install.run() == {"stablenew_a.py": SHA}
    assert [p.name for p in install.nodes.iterdir()] == ["stablenew_a.py"]
    assert (install.nodes / "stablenew_a.py").read_bytes() == BODY  # LF, whatever the checkout has
    after = {p.name for p in install.managed.iterdir()}
    assert after == before | {owned_mod.OWNED_LEDGER}  # the record, and no partial file
    source = install.managed / "source"
    assert verifier.check_custom_nodes(source, [], {"stablenew_a.py": SHA}) == []


def test_an_exact_copy_is_left_alone_and_an_old_one_is_replaced(install) -> None:
    target = install.nodes / "stablenew_a.py"
    install.run()
    stamp = target.stat().st_mtime_ns
    install.run()
    assert target.stat().st_mtime_ns == stamp
    target.write_bytes(b"old = 1\n")
    assert install.run() == {"stablenew_a.py": SHA} and target.read_bytes() == BODY


def test_a_third_party_node_is_neither_removed_nor_changed(install) -> None:
    stray = install.nodes / "ComfyUI-GGUF.py"
    stray.write_bytes(b"x = 1\n")
    install.run()
    assert stray.read_bytes() == b"x = 1\n"


@pytest.mark.parametrize("case", ["no_marker", "other_marker", "changed_source", "bad_list", "dir"])
def test_what_cannot_be_installed_is_left_out_without_stopping_the_launch(install, case) -> None:
    if case == "no_marker":  # for example the operator's own ComfyUI
        install.marker.unlink()
    elif case == "other_marker":
        install.marker.write_text('{"created_by": "someone else"}', encoding="utf-8")
    elif case == "changed_source":
        (install.origin / "stablenew_a.py").write_bytes(b"changed = 1\n")
    elif case == "bad_list":
        install.manifest.write_text(
            install.manifest.read_text(encoding="utf-8").replace("stablenew_a.py", "../evil.py"),
            encoding="utf-8",
        )
    else:
        (install.nodes / "stablenew_a.py").mkdir()
    assert install.run() == {}
    assert [p.name for p in install.nodes.iterdir()] == (
        ["stablenew_a.py"] if case == "dir" else []
    )
    assert not (install.nodes.parent / "evil.py").exists()


@pytest.mark.parametrize(
    "change",
    [
        {"policy": "none"},
        {"source_dir": "elsewhere"},
        {"owned_files": {"KJNodes.py": SHA}},
        {"owned_files": {"stablenew_a.py": "abc"}},
    ],
)
def test_a_malformed_list_is_refused_whole(install, change) -> None:
    data = json.loads(install.manifest.read_text(encoding="utf-8"))
    data["custom_nodes"].update(change)
    install.manifest.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ManagedComfyContractError):
        owned_mod.load_owned_nodes(install.manifest)


def test_the_process_manager_installs_before_it_starts_and_forgets_when_it_stops(monkeypatch):
    order: list[str] = []
    alive = SimpleNamespace(poll=lambda: None, pid=1)

    class Managed:
        process = alive
        stdout_tail = stderr_tail = staticmethod(list)

        def __init__(self, *_args, **_kwargs) -> None: ...

        def start(self):
            order.append("start")
            return alive

        def stop(self, **_kwargs) -> bool:
            alive.poll = lambda: 0
            return True

        def is_running(self) -> bool:
            return True

    def install_stub(command, _workdir):
        order.append("install")
        return {HOLD_FILE: SHA}

    monkeypatch.setattr(manager_mod, "install_owned_nodes", install_stub)
    monkeypatch.setattr(manager_mod, "_GLOBAL_COMFY_PROCESS_MANAGER", None)
    manager = ComfyProcessManager(ComfyProcessConfig(command=["wrapper"]), process_factory=Managed)
    assert manager.launched_owned_nodes == {}
    manager.start()
    assert order == ["install", "start"]
    assert manager.launched_owned_nodes == {HOLD_FILE: SHA}
    assert manager_mod.read_comfy_launch_facts(
        SimpleNamespace(load_settings=lambda: {})
    ).owned_nodes == ((HOLD_FILE, SHA),)
    manager.stop()
    assert manager.launched_owned_nodes == {}


# ------------------------------------------------------------------ a job that needs a node


def _spec(*, declares: bool = True) -> SimpleNamespace:
    dependencies = [WorkflowDependencySpec("sampler", "stock_node", "KSampler")]
    if declares:
        dependencies.append(
            WorkflowDependencySpec("hold", "owned_node", HOLD_CLASS, version_hint=HOLD_FILE)
        )
    return SimpleNamespace(workflow_id="x", dependency_specs=tuple(dependencies))


def _served(module: str = "custom_nodes.stablenew_hold_frames") -> dict[str, dict[str, str]]:
    return {"KSampler": {"python_module": "nodes"}, HOLD_CLASS: {"python_module": module}}


def _listed() -> dict[str, str]:
    return owned_mod.load_owned_nodes()


def test_a_listed_node_served_by_stablenews_own_comfyui_is_ready() -> None:
    result = ComfyDependencyProbe().probe_workflow(
        _spec(), object_info=_served(), launched_owned_nodes=_listed()
    )
    assert result.ready and result.missing_required == ()


@pytest.mark.parametrize(
    ("served", "launched", "expected"),
    [
        (_served(), {}, "not installed when ComfyUI started"),
        (_served(), None, "not installed when ComfyUI started"),
        (_served(), {HOLD_FILE: "0" * 64}, "older"),
        ({"KSampler": {}}, _listed(), "does not offer it"),
        (_served("custom_nodes.ComfyUI-KJNodes"), _listed(), "another node file"),
    ],
)
def test_a_missing_or_stale_node_refuses_the_job_that_declares_it(served, launched, expected):
    spec = _spec()
    result = ComfyDependencyProbe().probe_workflow(
        spec, object_info=served, launched_owned_nodes=launched
    )
    assert result.missing_required == ("hold",)
    assert expected in result.details["hold"]["problem"]
    assert expected in missing_dependency_message(spec, result)


def test_an_unlisted_file_is_refused_even_when_comfyui_serves_it(monkeypatch) -> None:
    monkeypatch.setattr(probe_mod, "load_owned_nodes", dict)
    result = ComfyDependencyProbe().probe_workflow(
        _spec(), object_info=_served(), launched_owned_nodes={HOLD_FILE: SHA}
    )
    assert "owned-node list" in result.details["hold"]["problem"]


def test_a_job_that_declares_no_owned_node_runs_without_one(monkeypatch) -> None:
    monkeypatch.setattr(probe_mod, "load_owned_nodes", lambda: pytest.fail("list was read"))
    assert ComfyDependencyProbe().probe_workflow(_spec(declares=False), object_info=_served()).ready


@pytest.mark.parametrize(
    ("launched", "declares", "state"),
    [((), True, "blocked"), (None, True, "ok"), ((), False, "ok")],
)
def test_the_readiness_strip_shows_the_same_answer(monkeypatch, launched, declares, state) -> None:
    nodes = tuple(_listed().items()) if launched is None else launched
    monkeypatch.setattr(
        preflight_mod, "_launch_facts", lambda _probes: ComfyLaunchFacts(owned_nodes=nodes)
    )
    probes = SimpleNamespace(base_url="", fetch_object_info=lambda _url: _served())
    gate, _files, _info = preflight_mod._dependency_gates(
        _spec(declares=declares), probes, preflight_mod.ENDPOINT_HEALTHY
    )
    expected = {"blocked": preflight_mod.GATE_BLOCKED, "ok": preflight_mod.GATE_OK}[state]
    assert gate.state == expected
    assert (HOLD_CLASS in gate.detail) is (state == "blocked")


def test_a_linked_custom_nodes_folder_is_never_written_through(install, tmp_path) -> None:
    other = tmp_path / "another_comfyui"
    other.mkdir()
    install.nodes.rmdir()
    if sys.platform == "win32":  # a junction needs no privilege, and ``is_symlink`` does not see it
        link = ["cmd", "/c", "mklink", "/J", str(install.nodes), str(other)]
        subprocess.run(link, check=True, capture_output=True)
    else:
        install.nodes.symlink_to(other, target_is_directory=True)
    assert install.run() == {}
    assert list(other.iterdir()) == []
    source = install.managed / "source"
    assert "link to another folder" in verifier.check_custom_nodes(source, [], {})[0]


def test_a_model_paths_file_cannot_bring_in_a_node_folder(tmp_path) -> None:
    pytest.importorskip("yaml")
    manifest = verifier.load_manifest()
    for folder in manifest["launch_policy"]["runtime_folders"]:
        (tmp_path / folder).mkdir()
    paths = tmp_path / manifest["launch_policy"]["extra_model_paths_file"]
    paths.write_text("lib:\n  base_path: D:/models\n  vae: VAE\n", encoding="utf-8")
    assert verifier.check_runtime_dir(manifest, tmp_path) == []
    paths.write_text("lib:\n  base_path: D:/x\n  custom_nodes: nodes\n", encoding="utf-8")
    assert "custom_nodes folder" in verifier.check_runtime_dir(manifest, tmp_path)[0]


@pytest.mark.parametrize("ready", [False, True])
def test_the_backend_submits_a_declaring_job_only_when_the_node_is_ready(
    tmp_path, monkeypatch, ready
):
    from src.video import comfy_workflow_backend as backend_mod
    from src.video.workflow_registry import WorkflowRegistry

    original = WorkflowRegistry.get
    monkeypatch.setattr(
        WorkflowRegistry,
        "get",
        lambda *a, **k: replace(original(*a, **k), dependency_specs=_spec().dependency_specs),
    )
    monkeypatch.setattr(backend_mod, "wait_for_comfy_ready", lambda *_a, **_k: True)
    client = Mock()
    client.get_object_info.return_value = _served()
    client.queue_prompt.side_effect = RuntimeError("reached the queue")
    transition = Mock()
    transition.prepare_for.return_value = Mock(ready=True)
    owner = SimpleNamespace(
        ensure_running=lambda: True,
        _config=SimpleNamespace(base_url="http://127.0.0.1:8188"),
        launched_owned_nodes=_listed() if ready else {},
    )
    picture = tmp_path / "a.png"
    picture.write_bytes(b"png")
    backend = backend_mod.ComfyWorkflowVideoBackend(
        client=client,
        process_manager=owner,
        transition=transition,
        workflow_registry=build_synthetic_contract_registry(),
    )
    request = backend_mod.VideoExecutionRequest(
        backend_id="comfy",
        stage_name="video_workflow",
        stage_config={"enabled": True, "workflow_id": "synthetic_anchor_video_v1"},
        output_dir=tmp_path,
        input_image_path=picture,
        end_anchor_path=picture,
    )
    with pytest.raises(RuntimeError) as caught:
        backend.execute(pipeline=Mock(), request=request)
    assert client.queue_prompt.called is ready
    assert (HOLD_CLASS in str(caught.value)) is not ready


# ------------------------------------------------------------------ node care (VIDEO-04-NODE-CARE)


def _delist(install, name: str) -> None:
    data = json.loads(install.manifest.read_text(encoding="utf-8"))
    data["custom_nodes"]["owned_files"].pop(name)
    install.manifest.write_text(json.dumps(data), encoding="utf-8")


def _also_list(install, name: str) -> None:
    (install.origin / name).write_bytes(BODY)
    data = json.loads(install.manifest.read_text(encoding="utf-8"))
    data["custom_nodes"]["owned_files"][name] = SHA
    install.manifest.write_text(json.dumps(data), encoding="utf-8")


def test_a_node_taken_off_the_list_is_removed_with_its_bytecode(install) -> None:
    _also_list(install, "stablenew_b.py")
    assert set(install.run()) == {"stablenew_a.py", "stablenew_b.py"}
    cache = install.nodes / "__pycache__"
    cache.mkdir()
    (cache / "stablenew_b.cpython-313.pyc").write_bytes(b"old")
    (cache / "stablenew_a.cpython-313.pyc").write_bytes(b"kept")
    source = install.managed / "source"
    third_party = install.nodes / "ComfyUI-GGUF.py"
    third_party.write_bytes(b"x = 2\n")
    _delist(install, "stablenew_b.py")
    problems = verifier.check_custom_nodes(source, [], {"stablenew_a.py": SHA})
    assert any(
        "stablenew_b.py" in p for p in problems
    )  # until the next launch the verifier reports it
    assert install.run() == {"stablenew_a.py": SHA}
    assert not (install.nodes / "stablenew_b.py").exists()
    assert not (cache / "stablenew_b.cpython-313.pyc").exists()
    assert (cache / "stablenew_a.cpython-313.pyc").exists() and third_party.exists()
    assert sorted(p.name for p in install.nodes.glob("*.py")) == [
        "ComfyUI-GGUF.py",
        "stablenew_a.py",
    ]
    ledger = json.loads((install.managed / owned_mod.OWNED_LEDGER).read_text(encoding="utf-8"))
    assert ledger == {"stablenew_a.py": SHA}
    assert verifier.check_custom_nodes(source, [], {"stablenew_a.py": SHA}) == [
        "unexpected custom node entry: ComfyUI-GGUF.py (this runtime carries no third-party nodes)"
    ]


def test_a_delisted_node_that_was_changed_or_never_installed_by_us_is_left_alone(install) -> None:
    _also_list(install, "stablenew_b.py")
    install.run()
    (install.nodes / "stablenew_b.py").write_bytes(b"edited = 1\n")
    (install.nodes / "stablenew_hand.py").write_bytes(BODY)  # unrecorded: not ours to delete
    _delist(install, "stablenew_b.py")
    install.run()
    assert (install.nodes / "stablenew_b.py").read_bytes() == b"edited = 1\n"
    assert (install.nodes / "stablenew_hand.py").exists()


def test_an_unreadable_list_removes_nothing(install) -> None:
    _also_list(install, "stablenew_b.py")
    install.run()
    install.manifest.write_text("{not json", encoding="utf-8")
    assert install.run() == {}
    assert (install.nodes / "stablenew_b.py").exists()


def test_the_verifier_never_looks_inside_pycache(tmp_path) -> None:
    body = b"NODE_CLASS_MAPPINGS = {}\n"
    nodes = tmp_path / "custom_nodes"
    (nodes / "__pycache__").mkdir(parents=True)
    (nodes / "__pycache__" / "stablenew_a.cpython-313.pyc").write_bytes(b"stale")
    (nodes / "__pycache__" / "other.pyc").write_bytes(b"stale")
    (nodes / "stablenew_a.py").write_bytes(body)
    owned = {"stablenew_a.py": hashlib.sha256(body).hexdigest()}
    assert verifier.check_custom_nodes(tmp_path, [], owned) == []  # even when not allow-listed
    assert verifier.absent_owned_nodes(tmp_path, owned) == []
    # an owned name that exists only as bytecode is absent, not installed
    (nodes / "stablenew_a.py").unlink()
    assert verifier.check_custom_nodes(tmp_path, [], owned) == []
    assert len(verifier.absent_owned_nodes(tmp_path, owned)) == 1


def test_the_repository_folder_check_ignores_a_pycache_folder(tmp_path, monkeypatch) -> None:
    manifest = verifier.load_manifest()["custom_nodes"]
    folder = tmp_path / owned_mod.OWNED_NODE_SOURCE_DIR
    folder.mkdir(parents=True)
    for name in manifest["owned_files"]:
        (folder / name).write_bytes((OWNED_NODES / name).read_bytes())
    (folder / "__pycache__").mkdir()
    (folder / "__pycache__" / "stablenew_x.cpython-313.pyc").write_bytes(b"stale")
    assert verifier._owned_node_contract_problems(manifest, tmp_path) == []


# Nodes written before the licence-note rule, and so without one; adding a note changes the file's listed SHA-256, which
# the owner decides.  The test below fails when a file gains its note, so the entry is then removed.
_LICENCE_NOTE_PENDING = {"stablenew_hold_frames.py", "stablenew_riflex_patch.py"}
_LICENCE_NOTE = re.compile(r"licen[cs]e[: ]|licensed under", re.IGNORECASE)


def _licence_note(path: Path) -> bool:
    docstring = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""
    return bool(_LICENCE_NOTE.search(docstring))


@pytest.mark.parametrize("name", sorted(owned_mod.load_owned_nodes()))
def test_every_owned_node_carries_its_licence_note(name) -> None:
    has_note = _licence_note(OWNED_NODES / name)
    if name in _LICENCE_NOTE_PENDING:
        assert not has_note, f"{name} now has a licence note: remove it from _LICENCE_NOTE_PENDING"
    else:
        assert has_note, (
            f"{name}'s module docstring needs a licence note (see stablenew_time_to_move.py)"
        )


# ------------------------------------------------------------------ failed install is not owned (VIDEO-04-NODE-CARE-B)


def _ledger(install) -> dict[str, str]:
    return json.loads((install.managed / owned_mod.OWNED_LEDGER).read_text(encoding="utf-8"))


def test_a_failed_install_is_not_listed_and_a_retry_lists_it(install, monkeypatch) -> None:
    real_replace = owned_mod.os.replace

    def corrupt(src, dst):
        if Path(dst).name == "stablenew_a.py":
            Path(src).write_bytes(b"torn = 1\n")
        real_replace(src, dst)

    monkeypatch.setattr(owned_mod.os, "replace", corrupt)
    assert install.run() == {}
    assert not (install.nodes / "stablenew_a.py").exists()  # nothing ComfyUI could load
    assert _ledger(install) == {}
    monkeypatch.setattr(owned_mod.os, "replace", real_replace)
    assert install.run() == {"stablenew_a.py": SHA}
    assert _ledger(install) == {"stablenew_a.py": SHA}


def test_a_failed_update_keeps_our_older_copy_recorded_for_later_removal(install) -> None:
    install.run()
    target = install.nodes / "stablenew_a.py"
    (install.origin / "stablenew_a.py").write_bytes(
        b"changed = 1\n"
    )  # repo no longer matches the list
    target.write_bytes(BODY)
    install.manifest.write_text(
        install.manifest.read_text(encoding="utf-8").replace(SHA, "1" * 64), encoding="utf-8"
    )
    assert install.run() == {}  # not served as installed
    assert _ledger(install) == {"stablenew_a.py": SHA}  # still ours, so delisting can remove it
    _delist(install, "stablenew_a.py")
    install.run()
    assert not target.exists()
