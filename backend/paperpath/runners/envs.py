"""Python environments for exercises: one uv venv per requirements hash (PLAN §8.3).

`~/.paperpath/envs/<hash>/` is created once, after you confirm the package list. The uv cache is shared,
so torch downloads once however many envs use it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import re
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from paperpath.runners.proc import Proc, scrubbed_env

PYTHON_VERSION = "3.12"
# installed without a second look; anything else is highlighted before you confirm
ALLOWLIST = frozenset(
    {
        "torch", "torchvision", "torchaudio", "numpy", "scipy", "pytest", "tensorboard", "datasets",
        "pycocotools", "pillow", "matplotlib", "tqdm", "einops", "pandas", "scikit-learn",
    }
)  # fmt: skip
PYTEST_PIN = "pytest==9.2.0"
_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*(.*)$")


def name_of(req: str) -> str:
    m = _NAME.match(req)
    return (m.group(1) if m else req).lower().replace("_", "-")


def normalise(reqs: list[str]) -> list[str]:
    """Sorted, de-duplicated, with pytest always present (tests need it)."""
    out: dict[str, str] = {}
    for r in reqs:
        r = " ".join(r.split())
        if not r or r.startswith(("-", "#")) or "://" in r or r.startswith((".", "/")):
            continue  # no options, URLs or local paths: only named packages
        out[name_of(r)] = r
    out.setdefault("pytest", PYTEST_PIN)
    return [out[k] for k in sorted(out)]


def env_hash(reqs: list[str]) -> str:
    blob = json.dumps([PYTHON_VERSION, platform.system(), platform.machine(), normalise(reqs)])
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def review(reqs: list[str]) -> list[dict[str, Any]]:
    """Each package with whether it's on the allowlist and pinned, for the confirmation dialog."""
    return [
        {"req": r, "name": name_of(r), "allowlisted": name_of(r) in ALLOWLIST, "pinned": "==" in r}
        for r in normalise(reqs)
    ]


def env_dir(home: Path, h: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{16}", h):
        raise ValueError("bad env hash")
    return home / "envs" / h


def python_of(env: Path) -> Path:
    return env / "bin" / "python"


def dir_size(p: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(p):
        for f in files:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(root, f)).st_size
    return total


def uv_binary() -> str | None:
    return os.environ.get("PAPERPATH_UV") or shutil.which("uv")


def uv_settings() -> dict[str, str]:
    """This process's uv settings (UV_*, proxies, certificates): what reaches uv on top of a scrubbed env."""
    return {
        k: v
        for k, v in os.environ.items()
        if k.startswith("UV_")
        or k in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE", "XDG_CACHE_HOME")
    }


def _uv_env() -> dict[str, str]:
    # uv needs the network and its cache; proxies and certificates pass through, nothing else
    return scrubbed_env(None, uv_settings())


class InstallError(RuntimeError):
    pass


async def install(
    home: Path,
    h: str,
    reqs: list[str],
    on_line: Callable[[str], Awaitable[None] | None] | None = None,
    proc: Proc | None = None,
) -> Path:
    """Create the venv and install the pinned packages. Raises InstallError with a sentence."""
    uv = uv_binary()
    if not uv:
        raise InstallError(
            "uv isn't installed or on PATH, so exercise environments can't be created. Install uv and retry."
        )
    env = env_dir(home, h)
    remove_env(home, env)  # a half-installed leftover from a crash or Stop
    env.parent.mkdir(parents=True, exist_ok=True)
    req_file = env.parent / f"{h}.requirements.txt"
    req_file.write_text("\n".join(normalise(reqs)) + "\n")
    ok = False
    try:
        r = await (proc or Proc()).run(
            [uv, "venv", "--python", PYTHON_VERSION, "--quiet", str(env)],
            cwd=home,
            env=_uv_env(),
            timeout_s=600,
            on_line=on_line,
        )
        if not r.ok:
            raise InstallError(
                "Couldn't create the Python environment (uv venv failed). The console has uv's output."
            )
        r = await (proc or Proc()).run(
            [uv, "pip", "install", "--python", str(python_of(env)), "-r", str(req_file)],
            cwd=home,
            env=_uv_env(),
            timeout_s=3600,
            on_line=on_line,
        )
        if r.cancelled:
            raise InstallError("Stopped.")
        if not r.ok:
            raise InstallError(
                "Installing the packages failed. The console shows which one; check the network, or the versions the exercise pinned."
            )
        ok = True
        return env
    finally:
        req_file.unlink(missing_ok=True)
        if not ok:
            remove_env(home, env)


def remove_env(home: Path, env: Path) -> bool:
    """Delete one env folder, only if it really is <home>/envs/<16 hex>."""
    root = (home / "envs").resolve()
    try:
        target = env.resolve()
    except OSError:
        return False
    if target.parent != root or not re.fullmatch(r"[0-9a-f]{16}", target.name) or not target.is_dir():
        return False
    shutil.rmtree(target, ignore_errors=True)
    return True


_WHEEL_OK = re.compile(r"(cp312|py3|py2\.py3|abi3)")


async def estimate_download(reqs: list[str], get_json: Callable[[str], Awaitable[Any]]) -> int | None:
    """Rough download size: the matching wheel of each pinned package (dependencies of dependencies not
    counted, so it's a lower bound). None when PyPI can't be asked."""
    plat = {
        "Darwin": ("macosx", "arm64" if platform.machine() == "arm64" else "x86_64"),
        "Linux": ("manylinux", platform.machine()),
    }.get(platform.system(), ("", ""))
    total = 0
    try:
        for r in normalise(reqs):
            if "==" not in r:
                continue
            name, ver = name_of(r), r.split("==", 1)[1].strip()
            d = await get_json(f"https://pypi.org/pypi/{name}/{ver}/json")
            files = d.get("urls") or []
            best = None
            for f in files:
                fn = f.get("filename", "")
                if not fn.endswith(".whl") or not _WHEEL_OK.search(fn):
                    continue
                if "none-any" in fn or (plat[0] in fn and plat[1] in fn):
                    best = f
                    break
            if best is None and files:
                best = files[0]
            total += int((best or {}).get("size") or 0)
    except Exception:
        return None
    return total
