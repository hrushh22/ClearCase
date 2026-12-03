"""Download the sentence-embedding model used by chat retrieval (BAAI/bge-small-en-v1.5, MIT, about 130 MB).

    python scripts/fetch_models.py [TARGET_DIR]

Defaults to EMBED_MODEL_DIR, or backend/data/models/bge-small-en-v1.5. Without it, chat uses word overlap.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.embed import MODEL_ID, REVISION, download  # noqa: E402

target = download(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
print(f"{MODEL_ID}@{REVISION[:7]} -> {target}")
