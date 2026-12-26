"""Tiny wheels built by hand for the live-install tests (docs/phases/M9b.md §9b.13), under names that can't
exist on PyPI, so a test that reached the network would fail instead of passing by luck. uv reads them with
`UV_OFFLINE=1`, a fresh `UV_CACHE_DIR` and `UV_FIND_LINKS=<folder>`.

    python -m tests.backend.fixtures.ppzq_wheels <folder>     # writes the wheels (scenario runs)

- ppzq-base 1.0 and 2.0 (`ppzq_base.__version__`)
- ppzq-dep 1.0, needs ppzq-base>=1; ships `ppzq_dep_hook.pth` (sets PPZQ_PTH=1 when the overlay is a site dir)
- ppzq-new 1.0, needs ppzq-base>=2 (a dependency that wasn't asked for would have to move)
- ppzq-tool 1.0, a console script `ppzq-tool`
- ppzq-reg 1.0, a regular package `ppzqreg` (for the env); ppzq-sub 1.0 installs `ppzqreg/sub` into it
"""

from __future__ import annotations

import base64
import hashlib
import os
import subprocess
import sys
import zipfile
from pathlib import Path

WHEELS: dict[tuple[str, str], dict[str, object]] = {
    ("ppzq-base", "1.0"): {"files": {"ppzq_base/__init__.py": '__version__ = "1.0"\n'}},
    ("ppzq-base", "2.0"): {"files": {"ppzq_base/__init__.py": '__version__ = "2.0"\n'}},
    ("ppzq-dep", "1.0"): {
        "requires": ["ppzq-base>=1"],
        "files": {
            "ppzq_dep/__init__.py": "import ppzq_base\nOK = True\n",
            "ppzq_dep_hook.pth": "import os; os.environ.setdefault('PPZQ_PTH', '1')\n",
        },
    },
    ("ppzq-new", "1.0"): {"requires": ["ppzq-base>=2"], "files": {"ppzq_new/__init__.py": "OK = True\n"}},
    ("ppzq-tool", "1.0"): {
        "files": {"ppzq_tool/__init__.py": "def main():\n    print('ppzq-tool ran')\n"},
        "scripts": {"ppzq-tool": "ppzq_tool:main"},
    },
    ("ppzq-reg", "1.0"): {"files": {"ppzqreg/__init__.py": "REG = True\n"}},
    ("ppzq-sub", "1.0"): {"files": {"ppzqreg/sub/__init__.py": "SUB = True\n"}},
}


def _record_line(name: str, data: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    return f"{name},sha256={digest},{len(data)}"


def build(out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    for (name, ver), spec in WHEELS.items():
        mod = name.replace("-", "_")
        info = f"{mod}-{ver}.dist-info"
        files: dict[str, bytes] = {k: v.encode() for k, v in dict(spec["files"]).items()}  # type: ignore[call-overload]
        meta = f"Metadata-Version: 2.1\nName: {name}\nVersion: {ver}\n"
        for r in spec.get("requires", []):  # type: ignore[attr-defined]
            meta += f"Requires-Dist: {r}\n"
        files[f"{info}/METADATA"] = meta.encode()
        files[f"{info}/WHEEL"] = (
            b"Wheel-Version: 1.0\nGenerator: ppzq\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        )
        scripts = dict(spec.get("scripts", {}))  # type: ignore[call-overload]
        if scripts:
            ep = "[console_scripts]\n" + "".join(f"{k} = {v}\n" for k, v in scripts.items())
            files[f"{info}/entry_points.txt"] = ep.encode()
        record = [_record_line(k, v) for k, v in files.items()] + [f"{info}/RECORD,,"]
        files[f"{info}/RECORD"] = ("\n".join(record) + "\n").encode()
        with zipfile.ZipFile(out / f"{mod}-{ver}-py3-none-any.whl", "w") as z:
            for k, v in files.items():
                z.writestr(k, v)
    return out


def offline_env(wheels: Path, cache: Path) -> dict[str, str]:
    """uv's settings for these wheels only: offline, a fresh cache, the folder as its one source."""
    return {"UV_OFFLINE": "1", "UV_CACHE_DIR": str(cache), "UV_FIND_LINKS": str(wheels)}


def make_env(uv: str, where: Path, wheels: Path, cache: Path, pkgs: list[str]) -> Path:
    """A uv venv with `pkgs` from the wheel folder (offline). Returns its python."""
    env = {**os.environ, **offline_env(wheels, cache)}
    env.pop("VIRTUAL_ENV", None)
    subprocess.run([uv, "venv", "--quiet", "--python", sys.executable, str(where)], check=True, env=env)
    py = where / "bin" / "python"
    subprocess.run([uv, "pip", "install", "--quiet", "--python", str(py), *pkgs], check=True, env=env)
    return py


if __name__ == "__main__":
    print(build(Path(sys.argv[1])))
