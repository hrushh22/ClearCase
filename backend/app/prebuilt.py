"""The fictional demo case, built once when the image is built, so a small host never runs OCR or extraction.

`python -m app.prebuilt` (the Dockerfile runs it) puts the demo case through the whole pipeline and writes to
PREBUILT_DIR (default backend/prebuilt):
  clearcase.db     the database: digest, verified facts, X-Ray and the chat items
  embeddings.npz   the chat items' sentence embeddings, so the first question after a cold start is quick
  bundle.json      what was built: case, case-file hash, version, commit, embedding model revision

It always runs with no model keys (heuristic mode), so the image, the static demo on GitHub Pages and every
restart show the same facts. OCR results land in the image's OCR cache as usual.

On start, install() copies the database into place when the server runs that same fictional case and has no
database yet, and loads the embeddings. A server on a firm's data (CLIO_SOURCE=live) never touches any of it.
Building the case takes about 1 GB of memory with a cold OCR cache, which is why it happens at build time and not
on a 512 MB host.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

from .config import BACKEND, clio_source, database_path, env, fixture_case_dir

MANIFEST = "bundle.json"
MODEL_KEYS = ("GEMINI_API_KEY", "MISTRAL_API_KEY", "GROQ_API_KEY", "LOCAL_LLM_URL")


def prebuilt_dir() -> Path:
    return Path(env("PREBUILT_DIR") or BACKEND / "prebuilt")


def _case_sha() -> str | None:
    f = fixture_case_dir() / "case.json"
    return hashlib.sha256(f.read_bytes()).hexdigest() if f.exists() else None


def manifest(out: Path | None = None) -> dict | None:
    f = (out or prebuilt_dir()) / MANIFEST
    return json.loads(f.read_text()) if f.exists() else None


def build(out: Path | None = None) -> dict:
    """Build the demo case into `out`. Sets this process's environment: run it in a process of its own."""
    out = (out or prebuilt_dir()).resolve()
    out.mkdir(parents=True, exist_ok=True)
    target = out / "clearcase.db"
    for f in (target, out / "clearcase.db-wal", out / "clearcase.db-shm", out / "embeddings.npz", out / MANIFEST):
        f.unlink(missing_ok=True)
    os.environ.update(CLIO_SOURCE="fixture", DATABASE_URL=f"sqlite:///{target}", PUBLIC_DEMO="0",
                      SIGNING_KEY_PATH=str(Path(tempfile.mkdtemp()) / "unused.pem"))  # no private key in the image
    for k in MODEL_KEYS + ("HF_TOKEN", "PERSIST_DATASET"):
        os.environ[k] = ""

    from . import chat, db, digest, embed
    from .version import VERSION, commit

    t = time.time()
    result = digest.run_pipeline(force=True)
    if not digest.load_digest():
        raise SystemExit(f"the demo case did not build: {result}")
    saved = embed.save_cache(out / "embeddings.npz") if chat.retrieval_method() in ("dense", "hybrid") else 0
    conn = sqlite3.connect(target)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # one self-contained file to copy
    conn.close()
    info = {"case": env("FIXTURE_CASE", "demo"), "case_sha256": _case_sha(), "version": VERSION, "commit": commit(),
            "built_at": db.now_iso(), "seconds": round(time.time() - t, 1), "digest": db.get_setting("current_digest"),
            "facts": db.one("SELECT count(*) n FROM facts")["n"], "embeddings": saved,
            "embed_revision": embed.REVISION if saved else None}
    (out / MANIFEST).write_text(json.dumps(info, indent=1))
    return info


def install() -> str:
    """Copy the prebuilt demo case into place (fictional case, no database yet) and load its embeddings."""
    if clio_source() != "fixture":
        return "off"
    m = manifest()
    if not m:
        return "none"
    if m.get("case_sha256") != _case_sha():
        return "skipped: built from another case"
    done = []
    path = database_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(prebuilt_dir() / "clearcase.db", path)
        done.append("database installed")
    from . import embed

    if m.get("embed_revision") == embed.REVISION and embed.available():
        done.append(f"{embed.load_cache(prebuilt_dir() / 'embeddings.npz')} embeddings loaded")
    return "; ".join(done) or "database already present"


if __name__ == "__main__":
    out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else None
    print(json.dumps(build(out), indent=1))
