import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["SIGNING_KEY_PATH"] = f"{_tmp}/test_key.pem"
os.environ["ACCOUNTS"] = "0"  # account gate off by default; the auth tests switch it on
for k in ("GEMINI_API_KEY", "MISTRAL_API_KEY", "GROQ_API_KEY", "LOCAL_LLM_URL"):
    os.environ[k] = ""


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Every test starts with empty rate-limit windows (they all come from the same test client)."""
    from app import ratelimit

    ratelimit.reset()
    yield
