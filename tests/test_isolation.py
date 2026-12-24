"""Environment isolation assertions that pytest actually collects.

These tests live in a ``test_*.py`` module on purpose: functions defined in
``conftest.py`` are fixtures/hooks, not collected test items. Nothing here reads
any real user config file — real user paths are only compared as strings.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from agentcheckup import discovery

REAL_USER_HOME = Path(os.environ["AGENTCHECKUP_REAL_HOME"])
SANDBOX_HOME = Path(os.environ["AGENTCHECKUP_TEST_HOME"])


def test_environment_is_isolated_from_real_user_configs() -> None:
    assert discovery.HOME == SANDBOX_HOME
    assert discovery.HOME != REAL_USER_HOME
    assert discovery._appdata().is_relative_to(SANDBOX_HOME.parent)
    # Candidate user-level paths all live inside the sandbox root.
    sandbox_root = SANDBOX_HOME.parent
    for location in discovery.candidate_paths(Path(sandbox_root / "cwd")):
        assert location.path.is_relative_to(sandbox_root), location


def test_all_home_and_config_env_vars_point_to_sandbox() -> None:
    sandbox_root = SANDBOX_HOME.parent
    for key in (
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "XDG_CONFIG_HOME",
        "CODEX_HOME",
    ):
        value = Path(os.environ[key])
        assert value.is_relative_to(sandbox_root), (key, value)
        assert value != REAL_USER_HOME, (key, value)


def test_subprocess_inherits_isolated_environment(tmp_path) -> None:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, json; print(json.dumps({k: os.environ.get(k) for k in "
            "['HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'XDG_CONFIG_HOME', 'CODEX_HOME']}))",
        ],
        env=env,
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    import json

    child_env = json.loads(proc.stdout)
    for key, value in child_env.items():
        assert value == os.environ[key], (key, value)
        assert Path(value).is_relative_to(SANDBOX_HOME.parent)


def test_outbound_non_loopback_socket_is_blocked_without_network() -> None:
    # TEST-NET-1 (RFC 5737) address: the autouse fixture raises before any packet.
    with pytest.raises(OSError, match="test isolation"), socket.socket() as sock:
        sock.settimeout(0.1)
        sock.connect(("192.0.2.1", 9))
