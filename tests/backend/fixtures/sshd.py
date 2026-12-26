"""A throwaway, user-space sshd on 127.0.0.1 for SSH runner tests and scenario runs.

Everything lives in one folder: its own host key, a client key, authorized_keys, known_hosts and an
ssh_config whose `Host pp-test` points at it. No system setting, ~/.ssh file or login is touched; the
server runs as you, only accepts that client key, and stops with `stop`.

    python -m tests.backend.fixtures.sshd start <dir>   # prints the port; writes <dir>/ssh_config
    python -m tests.backend.fixtures.sshd stop <dir>
"""

from __future__ import annotations

import contextlib
import getpass
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

SSHD = "/usr/sbin/sshd"
ALIAS = "pp-test"


def available() -> bool:
    return Path(SSHD).exists() and subprocess.run(["which", "rsync"], capture_output=True).returncode == 0


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = int(s.getsockname()[1])
    s.close()
    return port


def _keygen(path: Path) -> None:
    if not path.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)], check=True)


def start(d: Path, port: int | None = None, env: dict[str, str] | None = None) -> int:
    """`env`: set in every session (sshd's SetEnv), e.g. uv pointed at a wheel folder, offline."""
    d = d.resolve()
    d.mkdir(parents=True, exist_ok=True)
    stop(d)
    port = port or _free_port()
    _keygen(d / "host_key")
    _keygen(d / "client_key")
    (d / "authorized_keys").write_text((d / "client_key.pub").read_text())
    host_pub = " ".join((d / "host_key.pub").read_text().split()[:2])
    (d / "known_hosts").write_text(f"[127.0.0.1]:{port} {host_pub}\n")
    (d / "sshd_config").write_text(
        f"Port {port}\nListenAddress 127.0.0.1\nHostKey {d}/host_key\nAuthorizedKeysFile {d}/authorized_keys\n"
        "PasswordAuthentication no\nKbdInteractiveAuthentication no\nUsePAM no\nStrictModes no\n"
        f"PidFile {d}/sshd.pid\nAllowUsers {getpass.getuser()}\n"
        + (f"SetEnv {' '.join(f'{k}={v}' for k, v in env.items())}\n" if env else "")
    )
    (d / "ssh_config").write_text(
        f"Host {ALIAS}\n  HostName 127.0.0.1\n  Port {port}\n  User {getpass.getuser()}\n"
        f"  IdentityFile {d}/client_key\n  IdentitiesOnly yes\n  UserKnownHostsFile {d}/known_hosts\n"
        "  StrictHostKeyChecking yes\n"
        # a second alias whose host key is NOT known, for the unknown-key error
        f"Host pp-unknown\n  HostName 127.0.0.1\n  Port {port}\n  User {getpass.getuser()}\n"
        f"  IdentityFile {d}/client_key\n  IdentitiesOnly yes\n  UserKnownHostsFile {d}/known_hosts_empty\n"
        "  StrictHostKeyChecking yes\n"
    )
    (d / "known_hosts_empty").write_text("")
    subprocess.run([SSHD, "-f", str(d / "sshd_config"), "-E", str(d / "sshd.log")], check=True)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    (d / "port").write_text(str(port))
    return port


def stop(d: Path) -> None:
    pidf = d / "sshd.pid"
    if pidf.exists():
        with contextlib.suppress(OSError, ValueError):
            os.kill(int(pidf.read_text().strip()), signal.SIGTERM)
        pidf.unlink(missing_ok=True)


if __name__ == "__main__":
    # start <folder> [port] [K=V ...]: K=V pairs are set in every session (scenario runs point uv at a wheel folder)
    cmd, where = sys.argv[1], Path(sys.argv[2])
    if cmd == "start":
        rest = sys.argv[3:]
        env = dict(a.split("=", 1) for a in rest if "=" in a)
        nums = [a for a in rest if "=" not in a]
        print(start(where, int(nums[0]) if nums else None, env or None))
    else:
        stop(where)
