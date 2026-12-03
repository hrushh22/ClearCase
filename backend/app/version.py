"""Release version and the commit the server was built from, shown on /status and attached to traces."""
from __future__ import annotations

import functools
import subprocess

from .config import ROOT, env

VERSION = "2.0"


@functools.lru_cache(maxsize=1)
def commit() -> str:
    """GIT_COMMIT (passed to the Docker build), else Render's RENDER_GIT_COMMIT, else the checkout's HEAD."""
    for name in ("GIT_COMMIT", "RENDER_GIT_COMMIT"):
        if env(name):
            return env(name)[:7]
    try:
        out = subprocess.run(["git", "rev-parse", "--short=7", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=3)
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"
