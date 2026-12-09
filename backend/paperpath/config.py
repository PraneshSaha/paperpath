"""Runtime settings (non-secret). Secrets live in the OS keyring, never here."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

RUNTIME_DIRS = (
    "library",
    "uploads",
    "attachments",
    "cache/http",
    "cache/models",
    "cache/cli",
    "datasets",
    "envs",
    "workspaces",
    "runs",
    "logs",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PAPERPATH_", extra="ignore")

    home: Path = Field(default_factory=lambda: Path.home() / ".paperpath")
    host: str = "127.0.0.1"
    port: int = 7878
    rollover_hour: int = 4
    log_level: str = "INFO"
    dev: bool = False

    @property
    def db_path(self) -> Path:
        return self.home / "paperpath.db"

    @property
    def log_path(self) -> Path:
        return self.home / "logs" / "paperpath.log"

    @property
    def cli_cache_dir(self) -> Path:
        return self.home / "cache" / "cli"

    def ensure_dirs(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        for d in RUNTIME_DIRS:
            (self.home / d).mkdir(parents=True, exist_ok=True)

    def inside_home(self, p: Path) -> bool:
        """True if p resolves to a location strictly inside PAPERPATH_HOME (guards every delete)."""
        try:
            return p.resolve().is_relative_to(self.home.resolve()) and p.resolve() != self.home.resolve()
        except OSError:
            return False


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    return Settings()
