"""A file-backed keyring for scenario runs: fake keys only, never the real OS keychain.

PYTHON_KEYRING_BACKEND=tests.backend.fixtures.file_keyring.FileKeyring
PP_TEST_KEYRING=<path to a JSON file>
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class FileKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    @staticmethod
    def _file() -> Path:
        return Path(os.environ.get("PP_TEST_KEYRING", "/tmp/pp-test-keyring.json"))

    def _load(self) -> dict[str, str]:
        f = self._file()
        return json.loads(f.read_text()) if f.is_file() else {}

    def _save(self, d: dict[str, str]) -> None:
        self._file().write_text(json.dumps(d))

    def get_password(self, service: str, username: str) -> str | None:
        return self._load().get(f"{service}/{username}")

    def set_password(self, service: str, username: str, password: str) -> None:
        d = self._load()
        d[f"{service}/{username}"] = password
        self._save(d)

    def delete_password(self, service: str, username: str) -> None:
        d = self._load()
        if f"{service}/{username}" not in d:
            raise PasswordDeleteError(username)
        del d[f"{service}/{username}"]
        self._save(d)
