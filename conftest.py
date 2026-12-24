"""Make ``pytest`` work without installing the package — and never read real configs.

Keeping the test suite runnable straight from a clone matters for contributors:
`pip install -e .` needs network, a build backend and a writable site-packages.
None of that should stand between a first-time contributor and a green run.

Isolation: this file runs *before* any test module is imported, and therefore
before ``agentcheckup.discovery`` computes its module-level ``HOME``. Redirecting
every home/config environment variable to a fresh temp directory here means no
test can touch a developer's real ``~/.claude.json``, ``~/.codex/``, ``~/.cursor/``
or ``AppData`` files — even tests that forget to pass ``cwd`` or monkeypatch
``discovery.HOME``.
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

REAL_USER_HOME = Path.home()

SRC = Path(__file__).parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _sandbox_home() -> Path:
    root = Path(tempfile.mkdtemp(prefix="agentcheckup-test-home-"))
    paths = {
        "HOME": root / "home",
        "USERPROFILE": root / "home",
        "APPDATA": root / "appdata",
        "LOCALAPPDATA": root / "localappdata",
        "XDG_CONFIG_HOME": root / "xdg",
        "CODEX_HOME": root / "codex",
    }
    for key, value in paths.items():
        value.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(value)
    # Local mock HTTP servers must always be reached directly.
    os.environ["NO_PROXY"] = "127.0.0.1,localhost,::1"
    os.environ["no_proxy"] = "127.0.0.1,localhost,::1"
    atexit.register(shutil.rmtree, root, True)
    return paths["HOME"]


TEST_HOME = _sandbox_home()
os.environ["AGENTCHECKUP_REAL_HOME"] = str(REAL_USER_HOME)
os.environ["AGENTCHECKUP_TEST_HOME"] = str(TEST_HOME)
