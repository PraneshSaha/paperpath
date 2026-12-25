"""This Mac's own windows (docs/phases/M9c.md §c.12): open a folder in Finder, and the file picker.

Both run only on macOS. In dev mode (`PAPERPATH_DEV=1`) scenario runs replace them: `PAPERPATH_FAKE_OPEN`
names a file each opened path is appended to, and `PAPERPATH_FAKE_PICK` a JSON file `{"files": [...],
"folder": [...]}` of what the picker returns. Tests never open a real window.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

# The picker in JavaScript for Automation: POSIX paths out as JSON (AppleScript's default is comma-joined
# HFS aliases); activated so the dialog comes to the front over the browser.
_JXA = """
function run(argv) {
  const app = Application.currentApplication();
  app.includeStandardAdditions = true;
  app.activate();
  let r;
  if (argv[0] === "folder") {
    r = [app.chooseFolder({ withPrompt: "Pick a folder to add to the volume" })];
  } else {
    r = app.chooseFile({ withPrompt: "Pick files to add to the volume", multipleSelectionsAllowed: true });
    if (!Array.isArray(r)) r = [r];
  }
  return JSON.stringify(r.map((p) => p.toString()));
}
"""
_pick_lock = asyncio.Lock()


class DesktopError(Exception):
    def __init__(self, msg: str, status: int = 409) -> None:
        super().__init__(msg)
        self.status = status


def _fake(name: str) -> str:
    return os.environ.get(name, "") if os.environ.get("PAPERPATH_DEV") == "1" else ""


def available() -> bool:
    """Whether Finder and the picker can be used (macOS, or the dev fakes)."""
    return sys.platform == "darwin" or bool(_fake("PAPERPATH_FAKE_PICK"))


def open_in_finder(path: Path) -> None:
    """Show a folder in Finder, or a file selected in its folder. Callers check the path first (no links)."""
    is_dir = path.is_dir() and not path.is_symlink()
    if not is_dir and not (path.is_file() and not path.is_symlink()):
        raise DesktopError("That isn't there any more.", 404)
    if fake := _fake("PAPERPATH_FAKE_OPEN"):
        with open(fake, "a") as f:
            f.write(f"{path}\n")
        return
    if sys.platform != "darwin":
        raise DesktopError(f"Open it yourself: {path}", 409)
    subprocess.Popen(["open", str(path)] if is_dir else ["open", "-R", "--", str(path)])


async def pick(kind: str, gone: Callable[[], Awaitable[bool]]) -> list[str]:
    """The Mac's own picker: files (several) or one folder. Cancel → []. One picker at a time; it's closed
    when the page that asked goes away (the dialog has no timeout of its own)."""
    if kind not in ("files", "folder"):
        raise DesktopError("Pick files or a folder.", 422)
    if fake := _fake("PAPERPATH_FAKE_PICK"):
        out: list[str] = json.loads(Path(fake).read_text()).get(kind, [])
        return out
    if sys.platform != "darwin":
        raise DesktopError("The file picker is only on a Mac: drop files instead.", 409)
    if _pick_lock.locked():
        raise DesktopError("A file picker is open already: finish with that one first.", 409)
    async with _pick_lock:
        proc = await asyncio.create_subprocess_exec(
            "osascript", "-l", "JavaScript", "-e", _JXA, kind,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        comm = asyncio.ensure_future(proc.communicate())
        while not comm.done():
            await asyncio.wait({comm}, timeout=1)
            if not comm.done() and await gone():
                proc.kill()
                await comm
                return []
        out_b, err_b = comm.result()
        if proc.returncode:
            err = err_b.decode(errors="replace")
            if "-128" in err:  # the user pressed Cancel
                return []
            raise DesktopError(f"The Mac's file picker failed: {err.strip()[-200:]}", 500)
        paths: list[str] = json.loads(out_b.decode() or "[]")
        return paths
