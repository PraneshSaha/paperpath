from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")


@pytest.fixture()
def settings(tmp_path: Path):
    from paperpath.config import Settings

    s = Settings(home=tmp_path / "home", port=7878)
    s.ensure_dirs()
    return s


# ---- never touch the real OS keyring from tests -------------------------------------------------
import keyring  # noqa: E402
from keyring.backend import KeyringBackend  # noqa: E402


class _MemoryKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        from keyring.errors import PasswordDeleteError

        if (service, username) not in self.store:
            raise PasswordDeleteError(username)
        del self.store[(service, username)]


@pytest.fixture(autouse=True)
def memory_keyring():
    kr = _MemoryKeyring()
    previous = keyring.get_keyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(previous)


@pytest.fixture()
def app_client(settings):
    """Full app (with lifespan: DB opened + migrated) behind the localhost guard."""
    from fastapi.testclient import TestClient

    from paperpath.app import create_guarded_app

    asgi = create_guarded_app(settings, token="tok")
    with TestClient(asgi, base_url="http://127.0.0.1:7878", headers={"x-paperpath-token": "tok"}) as client:
        yield client


# ---- M16: pass 4 needs code on a primary paper --------------------------------------------------
def add_pass4_code(c, paper_id: int, *, state: str = "ok", eid: str | None = None) -> str:
    """Link a pass 4 experiment to the paper with one notebook cell that finished `state` (ok unlocks pass 4's
    Mark done). The one way every test that marks pass 4 done on a primary paper sets this up."""
    import uuid

    now = "2026-12-26T10:00:00+00:00"
    eid = eid or f"exp-{uuid.uuid4().hex[:12]}"
    if c.execute("SELECT 1 FROM experiments WHERE id = ?", (eid,)).fetchone() is None:
        c.execute(
            "INSERT INTO experiments(id, title, status, created_at, updated_at) VALUES (?,?,?,?,?)",
            (eid, "Pass 4: one mechanism", "running", now, now),
        )
    c.execute(
        "INSERT INTO experiment_papers(experiment_id, paper_id, purpose) VALUES (?,?,'pass4') "
        "ON CONFLICT(experiment_id, paper_id) DO UPDATE SET purpose = 'pass4'",
        (eid, paper_id),
    )
    sid = f"nbs-{uuid.uuid4().hex[:12]}"
    c.execute(
        "INSERT INTO notebook_sessions(id, experiment_id, notebook, runner_id, kind, status, env_hash, "
        "idle_timeout_s, started_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (sid, eid, "main.ipynb", "local", "local", "ended", "h", 60, now),
    )
    c.execute(
        "INSERT INTO notebook_requests(session_id, gen, seq, batch, cell_id, state, created_at, finished_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (sid, 0, 0, "one-0", "c1", state, now, now),
    )
    return eid


@pytest.fixture()
def pass4_code():
    """`pass4_code(c, paper_id)`: see add_pass4_code."""
    return add_pass4_code


# ---- path builds on the synthetic world (M3; M18 moved them here) -------------------------------------
def build(client, **body) -> dict:
    """Build a path through the worker and return it as a draft (default: "R-CNN and fast object detection",
    Quick depth)."""
    from tests.backend.integration.test_library_reader import wait_idle

    r = client.post(
        "/api/paths", json={"topic": "R-CNN and fast object detection", "depth": "overview", **body}
    )
    assert r.status_code == 201, r.text
    wait_idle(client, timeout=60)
    p = client.get(f"/api/paths/{r.json()['id']}").json()
    assert p["status"] == "draft", (p["status"], p["error"], p["steps"])
    return p


def expand_parent(client) -> dict:
    """M18: a built and finalised "R-CNN and fast object detection" with Faster R-CNN (A4) on it: the parent
    an expansion grows from. Returns the active path."""
    from tests.backend.integration.test_library_reader import wait_idle

    p = build(client)
    assert any(n["title"].startswith("Faster R-CNN") for n in p["nodes"]), [n["title"] for n in p["nodes"]]
    assert client.post(f"/api/paths/{p['id']}/finalise").status_code == 200
    wait_idle(client, timeout=60)
    return client.get(f"/api/paths/{p['id']}").json()
