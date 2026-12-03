import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["SIGNING_KEY_PATH"] = f"{_tmp}/test_key.pem"
os.environ["ACCOUNTS"] = "0"  # account gate off by default; the auth tests switch it on
os.environ["MCP_ALLOWED_HOSTS"] = "testserver"  # the Host header FastAPI's TestClient sends
for k in ("GEMINI_API_KEY", "MISTRAL_API_KEY", "GROQ_API_KEY", "LOCAL_LLM_URL"):
    os.environ[k] = ""


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Every test starts with empty rate-limit windows (they all come from the same test client)."""
    from app import ratelimit

    ratelimit.reset()
    yield


@pytest.fixture(scope="module")
def demo_case(tmp_path_factory):
    """The fictional demo case through the whole pipeline, in a database of its own for the module. OCR reads each
    PDF's text layer instead of the scan: these tests are about what the app does with the text, not reading it."""
    import app.db as db
    import app.documents as documents
    import app.source as source
    from app import digest

    tmp = tmp_path_factory.mktemp("demo")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("CLIO_SOURCE", "fixture")
        mp.setenv("FIXTURE_CASE", "demo")
        mp.setenv("DATABASE_URL", f"sqlite:///{tmp}/pipeline.db")
        mp.setattr(db, "_initialized", False)
        mp.setattr(source, "DATA_DIR", tmp)
        mp.setattr(documents, "OCR_CACHE_DIR", tmp)
        mp.setattr(documents, "_ocr_page", lambda page: (page.get_text(), []))
        yield tmp, digest.run_pipeline(force=True)
    db._initialized = False
