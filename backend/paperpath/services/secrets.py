"""Secrets in the OS keyring (macOS Keychain, Windows Credential Locker, Secret Service).

Never written to the DB, config files or logs. Callers store only the `secret_ref` name.
"""

from __future__ import annotations

import contextlib

import keyring
from keyring.errors import PasswordDeleteError

SERVICE = "paperpath"

# well-known refs
S2_API_KEY = "s2_api_key"
OPENALEX_API_KEY = "openalex_api_key"


def provider_ref(provider_id: str) -> str:
    return f"provider:{provider_id}"


def set_secret(ref: str, value: str) -> None:
    if not value.strip():
        raise ValueError("empty secret")
    keyring.set_password(SERVICE, ref, value.strip())


def get_secret(ref: str) -> str | None:
    return keyring.get_password(SERVICE, ref)


def delete_secret(ref: str) -> None:
    with contextlib.suppress(PasswordDeleteError):
        keyring.delete_password(SERVICE, ref)


def mask(value: str | None) -> str | None:
    if not value:
        return None
    return value[:4] + "…" + value[-4:] if len(value) > 12 else "…" + value[-2:]
