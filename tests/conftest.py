"""Per-test safety net on top of the root conftest's pre-import sandbox.

1. ``discovery.HOME`` is re-pinned to the sandbox home for every test (a test's
   own ``monkeypatch.setattr(discovery, "HOME", ...)`` still wins, because this
   autouse fixture runs first).
2. Outbound TCP connections to anything other than loopback are refused, so an
   HTTP test can only ever talk to a local mock server, never a real endpoint.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from pathlib import Path

import pytest

from agentcheckup import discovery

REAL_USER_HOME = Path(os.environ["AGENTCHECKUP_REAL_HOME"])
SANDBOX_HOME = Path(os.environ["AGENTCHECKUP_TEST_HOME"])


def _is_loopback_host(host: str) -> bool:
    host = (host or "").strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def _isolate_tests(monkeypatch):
    home = Path(os.environ["HOME"])
    monkeypatch.setattr(discovery, "HOME", home)
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(home))
    root = home.parent
    monkeypatch.setenv("APPDATA", str(root / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(root / "localappdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(root / "xdg"))
    monkeypatch.setenv("CODEX_HOME", str(root / "codex"))

    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def _guard(address):
        if isinstance(address, tuple) and address:
            host = str(address[0])
            if not _is_loopback_host(host):
                raise OSError(
                    f"test isolation: outbound connection to {host!r} is forbidden"
                )

    def guarded_connect(self, address):
        _guard(address)
        return original_connect(self, address)

    def guarded_connect_ex(self, address):
        _guard(address)
        return original_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    yield


# NOTE: test functions intentionally do NOT live in this file — pytest does not
# collect ``conftest.py`` during normal runs. Isolation assertions live in
# tests/test_isolation.py. SANDBOX_HOME / REAL_USER_HOME above remain importable.
