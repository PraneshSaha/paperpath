"""Test seeding for volumes: versions are read-only on disk (docs/phases/M9c.md §c.12), so a test that puts a
file into one (as a run would have) unlocks it, writes, and locks it again."""

from __future__ import annotations

from pathlib import Path

from paperpath.services import volumes as vol


def seed(home: Path, vid: str, n: int, rel: str, text: str) -> Path:
    d = vol.version_dir(home, vid, n)
    vol.set_read_only(d, False)
    p = d / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    vol.set_read_only(d, True)
    return p
