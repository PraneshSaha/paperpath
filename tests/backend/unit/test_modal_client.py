"""M9a-3 (docs/phases/M9a.md §9.3): the Modal adapter, offline.

- Every SDK method and keyword the adapter uses exists in the installed `modal` (inspect.signature).
- Every SDK entry point gets the adapter's own client, never the ambient one from ~/.modal.toml.
- The rates table is dated and gets re-checked; estimates use the sandbox's CPU and memory limits.
- SDK errors reach the learner as sentences, never raw.
"""

from __future__ import annotations

import inspect
import sys
import types
from datetime import date
from pathlib import Path

import pytest

from paperpath.runners import base, machines, modal_client, runpod
from paperpath.runners.modal_client import USES, ModalClient, ModalError, message


def test_every_sdk_method_and_keyword_the_adapter_uses_exists():
    import modal

    for name, kws in USES.items():
        cls, meth = name.split(".")
        f = getattr(getattr(modal, cls), meth)
        params = inspect.signature(f).parameters
        for kw in kws:
            assert kw in params, f"modal.{name} has no {kw!r} (installed modal {modal.__version__})"


class _Rec:
    """A stand-in `modal` module that records how each entry point was called."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        rec = self

        class Obj:
            object_id = "sb-1"
            app_id = "ap-1"
            name = "ws"

            def __getattr__(self, n):
                def f(*a, **kw):
                    rec.calls.append((n, kw))
                    if n in ("read_file",):
                        return iter([b"x"])
                    if n == "listdir":
                        return []
                    if n == "get_tags":
                        return {}
                    if n in ("poll",):
                        return None
                    if n == "batch_upload":
                        return _CM()
                    return Obj()

                return f

        class _CM:
            def __enter__(self):
                return Obj()

            def __exit__(self, *a):
                return False

        def entry(qual):
            def f(*a, **kw):
                rec.calls.append((qual, kw))
                if qual == "Sandbox.list":
                    return iter([Obj()])
                return Obj()

            return f

        self.client = Obj()
        self.mod = types.SimpleNamespace(
            Client=types.SimpleNamespace(from_credentials=lambda i, s: self.client),
            App=types.SimpleNamespace(lookup=entry("App.lookup")),
            Volume=types.SimpleNamespace(from_name=entry("Volume.from_name")),
            Image=types.SimpleNamespace(debian_slim=entry("Image.debian_slim")),
            Workspace=types.SimpleNamespace(from_context=entry("Workspace.from_context")),
            Sandbox=types.SimpleNamespace(
                create=entry("Sandbox.create"), list=entry("Sandbox.list"), from_id=entry("Sandbox.from_id")
            ),
        )


def test_every_sdk_entry_point_gets_the_adapters_client(monkeypatch, tmp_path):
    r = _Rec()
    monkeypatch.setitem(sys.modules, "modal", r.mod)
    a = ModalClient("ak-xxxxxxxx", "as-xxxxxxxx")
    (tmp_path / "f.txt").write_text("x")
    a.hello()
    img = a.build_image(["numpy"])
    a.upload("abc", tmp_path, "runs/run-0123456789ab")
    a.create(
        install="abc",
        image=img,
        args=["python"],
        workdir="/pp/vol",
        tags={"paperpath": "abc"},
        timeout=60,
        gpu=None,
        cpu=(0.125, 0.5),
        memory=(1024, 2048),
    )
    a.find({"paperpath": "abc"})
    a.poll("sb-1")
    a.exec("sb-1", ["true"])
    a.terminate("sb-1")
    a.read("abc", "runs/x/log.txt")
    a.listdir("abc", "runs/x/outputs")
    entries = [(n, kw) for n, kw in r.calls if n in ("App.lookup", "Volume.from_name", "Sandbox.create",
                                                      "Sandbox.list", "Sandbox.from_id", "Workspace.from_context")]  # fmt: skip
    assert {n for n, _ in entries} == {"App.lookup", "Volume.from_name", "Sandbox.create", "Sandbox.list",
                                       "Sandbox.from_id", "Workspace.from_context"}  # fmt: skip
    assert all(kw.get("client") is r.client for _, kw in entries), [
        n for n, kw in entries if kw.get("client") is not r.client
    ]
    create = next(kw for n, kw in r.calls if n == "Sandbox.create")
    # what the caller chose reaches Modal as (request, limit), unchanged (§9.10.3)
    assert create["timeout"] == 60 and create["cpu"] == (0.125, 0.5) and create["memory"] == (1024, 2048)
    assert "idle_timeout" not in create
    assert next(kw for n, kw in r.calls if n == "App.lookup")["create_if_missing"]


def test_rates_are_dated_and_recent_and_estimates_bill_the_limits():
    as_of = date.fromisoformat(modal_client.MODAL_RATES["as_of"])
    assert (date.today() - as_of).days <= 120, "Modal's rates are over 120 days old: check modal.com/pricing"
    r = modal_client.MODAL_RATES

    def per_s(gpu: str, cpu: float = 2.0, mem: int = 8) -> float:
        return machines.modal_rates(machines.modal_machine({"gpu": gpu, "cpu": cpu, "memory_gib": mem}))[
            "per_s"
        ]

    # an estimate bills the machine at its limits: the GPU plus the cores and memory chosen
    assert per_s("", 2.0, 8) == pytest.approx(2 * r["cpu_core_s"] + 8 * r["mem_gib_s"])
    assert per_s("T4", 1.0, 4) == pytest.approx(r["gpu_s"]["T4"] + r["cpu_core_s"] + 4 * r["mem_gib_s"])
    assert per_s("A10") > per_s("T4") > per_s("") > per_s("", 0.5, 1)
    with pytest.raises(machines.MachineError):
        per_s("A10G-fake")
    # the money rule is shared with RunPod: a small margin, never past the budget
    _price, max_h, total, why = runpod.plan_run(price_per_gpu=per_s("H100") * 3600, count=1,
                                               run_timeout_s=3600, budget=1.0, month_spent=0, monthly_cap=50,
                                               setup_s=modal_client.MARGIN_S)  # fmt: skip
    assert total <= 1.0 and max_h < (3600 + modal_client.MARGIN_S) / 3600 and why is None


def test_sdk_errors_read_as_sentences():
    def err(name):
        return type(name, (Exception,), {})("grpc: raw internal text 0xdeadbeef")

    for name, want in [("AuthError", "token"), ("ResourceExhaustedError", "out of that GPU"),
                       ("NotFoundError", "couldn't find"), ("ConnectionError", "reach Modal"),
                       ("InvalidError", "refused"), ("Weird", "Modal returned an error")]:  # fmt: skip
        m = message(err(name))
        assert want in m and "0xdeadbeef" not in m
    with pytest.raises(ModalError) as e, modal_client.mapped():
        raise err("AuthError")
    assert "token" in str(e.value) and "deadbeef" not in str(e.value)


def test_install_id_is_stable_and_only_this_installs_pods_are_ours(tmp_path: Path):
    a = base.install_id(tmp_path)
    assert a == base.install_id(tmp_path) and len(a) == 12
    name = runpod.pod_name("run-0123456789ab", a)
    assert runpod.is_ours(name, a) and runpod.is_ours("paperpath-run-0123456789ab", a)  # old names still ours
    assert not runpod.is_ours(runpod.pod_name("run-0123456789ab", "f" * 12), a)  # another install's: never


def test_listdir_walks_folder_by_folder_never_recursive():
    """A recursive listing of a big folder fails on Modal every time (the user's follow-up spike, F4): the
    adapter walks folders one listing at a time and still returns every file under the path."""
    from types import SimpleNamespace as NS

    tree = {
        "runs/x/outputs": [("runs/x/outputs/a.txt", "FILE", 3), ("runs/x/outputs/sub", "DIRECTORY", 0)],
        "runs/x/outputs/sub": [
            ("runs/x/outputs/sub/b.bin", "FILE", 5),
            ("runs/x/outputs/sub/deep", "DIRECTORY", 0),
        ],
        "runs/x/outputs/sub/deep": [("runs/x/outputs/sub/deep/c", "FILE", 7)],
    }

    class Vol:
        def listdir(self, path, recursive=False):
            if recursive:
                raise ConnectionError("StreamTerminatedError: Connection lost")
            return [NS(path=p, type=NS(name=k), size=n) for p, k, n in tree[path]]

    a = object.__new__(modal_client.ModalClient)
    a.volume = lambda install: Vol()  # type: ignore[method-assign]
    assert a.listdir("abc", "runs/x/outputs") == [
        ("runs/x/outputs/a.txt", 3),
        ("runs/x/outputs/sub/b.bin", 5),
        ("runs/x/outputs/sub/deep/c", 7),
    ]


def test_session_sandboxes_are_v1_mount_the_sessions_volume_and_keep_one_stdin_writer(monkeypatch, tmp_path):
    """§9b.4a, Fable R3-1/R3-7: `sandbox_v2` is set off once, when the adapter is built (a V1 sandbox's stdin
    goes through api.modal.com); a session's sandbox mounts `paperpath-<install>-sessions` at /pp/sess; its
    stdin writer is the create handle's, and one PaperPath didn't create starts at the kept index + 1 000."""
    import modal

    from paperpath.runners import modal_client as mc

    monkeypatch.delenv("MODAL_SANDBOX_V2", raising=False)
    r = _Rec()
    monkeypatch.setitem(sys.modules, "modal", r.mod)
    a = ModalClient("ak-xxxxxxxx", "as-xxxxxxxx")
    monkeypatch.setitem(sys.modules, "modal", modal)
    assert modal.config.config.get("sandbox_v2") is False  # the create path picks SandboxImplV1

    class W:
        def __init__(self, at=1):
            self._index, self.sent = at, []

        def write(self, d):
            self.buf = d

        def drain(self):
            self.sent.append((self._index, self.buf))
            self._index += 1

    created = W()
    monkeypatch.setattr(mc, "_writer", lambda w: w)
    a.create(install="abc", image=None, args=["python"], workdir="/pp/sess/x", tags={}, timeout=60, gpu=None,
             cpu=(0.125, 1.0), memory=(128, 1024), session=True)  # fmt: skip
    made = next(kw for n, kw in r.calls if n == "Sandbox.create")
    assert set(made["volumes"]) == {mc.SESS}
    assert ("Volume.from_name", {"create_if_missing": True, "client": r.client}) in [
        (n, kw) for n, kw in r.calls if n == "Volume.from_name"
    ]
    a._stdin["sb-1"] = created
    assert a.stdin_write("sb-1", b"a\n", None) == 2 and a.stdin_write("sb-1", b"b\n", 2) == 3
    assert created.sent == [(1, b"a\n"), (2, b"b\n")]

    fresh = W()  # PaperPath restarted: a new handle, whose index would start at 1 again (dropped, spike F5)
    a._sb = lambda sid: types.SimpleNamespace(stdin=fresh)  # type: ignore[method-assign]
    assert a.stdin_write("sb-2", b"c\n", 7) == 1008 and fresh.sent == [(1007, b"c\n")]

    class Failing(W):
        def drain(self):
            self._index += 1
            raise ConnectionError("lost")

    bad = Failing(5)
    a._stdin["sb-3"] = bad
    with pytest.raises(ModalError):
        a.stdin_write("sb-3", b"d\n", 5)
    assert bad._index == 5  # the same index (and bytes) can go again


def test_the_stdin_writer_still_has_the_index_the_adapter_keeps():
    """`_writer(w)._index` is private SDK state the adapter relies on (R3-1)."""
    import modal.io_streams as io

    src = inspect.getsource(io._StreamWriterThroughServer)
    assert "self._index = 1" in src and "index = self._get_next_index()" in src
    assert "_impl" in inspect.getsource(io._StreamWriter)


def test_reads_are_bounded_and_only_run_or_session_folders_are_removed():
    class Vol:
        def __init__(self) -> None:
            self.removed: list[str] = []

        def read_file(self, path):
            yield from (b"x" * 10 for _ in range(100))

        def remove_file(self, path, recursive=False):
            self.removed.append(path)

    a = object.__new__(modal_client.ModalClient)
    v = Vol()
    a.volume = lambda install: v  # type: ignore[method-assign]
    assert a.read("abc", "f", max_bytes=50) is None and len(a.read("abc", "f", max_bytes=5000) or b"") == 1000
    a.remove("abc", "runs/run-0123456789ab")
    a.remove("abc-sessions", "nbs-0123456789ab")
    for bad in ("runs/../x", "nbs-0123456789ab/../..", "", "sessions", "runs/run-0123456789ab/outputs"):
        with pytest.raises(ValueError):
            a.remove("abc", bad)
    assert v.removed == ["runs/run-0123456789ab", "nbs-0123456789ab"]
