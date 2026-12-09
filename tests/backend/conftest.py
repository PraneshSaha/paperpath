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
