"""Sentence embeddings for chat retrieval, on CPU with ONNX Runtime (no PyTorch).

Model: BAAI/bge-small-en-v1.5 (MIT, 384 dimensions), loaded from EMBED_MODEL_DIR, which must contain
onnx/model.onnx and tokenizer.json. `python scripts/fetch_models.py` downloads them; the Docker image has them.
Without the model, chat retrieval falls back to word overlap.
"""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import numpy as np

from .config import DATA_DIR, env

MODEL_ID = "BAAI/bge-small-en-v1.5"
REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
FILES = ("onnx/model.onnx", "tokenizer.json")
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "  # bge's instruction for short queries

_lock = threading.Lock()
_model = None
_cache: dict[str, np.ndarray] = {}


def model_dir() -> Path:
    return Path(env("EMBED_MODEL_DIR") or DATA_DIR / "models" / "bge-small-en-v1.5")


def available() -> bool:
    return all((model_dir() / f).exists() for f in FILES)


def download(target: Path | None = None) -> Path:
    from huggingface_hub import hf_hub_download

    d = target or model_dir()
    for f in FILES:
        hf_hub_download(MODEL_ID, f, revision=REVISION, local_dir=d)
    return d


def _load():
    global _model
    with _lock:
        if _model is None:
            import onnxruntime as ort
            from tokenizers import Tokenizer

            d = model_dir()
            if not available():
                raise FileNotFoundError(f"Embedding model not found in {d} (run scripts/fetch_models.py)")
            tok = Tokenizer.from_file(str(d / "tokenizer.json"))
            tok.enable_truncation(max_length=256)
            tok.enable_padding()
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            sess = ort.InferenceSession(str(d / "onnx" / "model.onnx"), opts, providers=["CPUExecutionProvider"])
            _model = (tok, sess, {i.name for i in sess.get_inputs()})
    return _model


def save_cache(path: Path) -> int:
    """Write the cached passage embeddings (built with the demo case, so a server that starts cold skips that work)."""
    keys = sorted(_cache)
    vecs = np.stack([_cache[k] for k in keys]) if keys else np.zeros((0, 384), dtype=np.float32)
    np.savez_compressed(path, keys=np.array(keys, dtype="U40"), vecs=vecs.astype(np.float32))
    return len(keys)


def load_cache(path: Path) -> int:
    """Add embeddings written by save_cache (the caller checks they came from the same model revision)."""
    if not path.exists():
        return 0
    with np.load(path, allow_pickle=False) as f:
        for k, v in zip(f["keys"].tolist(), f["vecs"], strict=True):
            _cache[k] = v
        return len(f["keys"])


def encode(texts: list[str], query: bool = False) -> np.ndarray:
    """Unit-length embeddings, one row per text. Passages are cached by content."""
    out: list[np.ndarray | None] = []
    todo = []
    for t in texts:
        key = hashlib.sha1((("q:" if query else "p:") + t).encode()).hexdigest()
        hit = _cache.get(key)
        out.append(hit)
        if hit is None:
            todo.append((len(out) - 1, key, (QUERY_PREFIX + t) if query else t))
    if todo:
        tok, sess, names = _load()
        if len(_cache) > 20_000:  # a case has a few hundred items; this only trims after many re-syncs
            _cache.clear()
        for start in range(0, len(todo), 32):
            batch = todo[start:start + 32]
            enc = tok.encode_batch([t for _, _, t in batch])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in names:
                feed["token_type_ids"] = np.zeros_like(ids)
            hidden = sess.run(None, feed)[0]
            vecs = hidden[:, 0, :]  # bge uses the [CLS] vector
            vecs = vecs / np.linalg.norm(vecs, axis=1, keepdims=True)
            for (i, key, _), v in zip(batch, vecs, strict=True):
                if not query:
                    _cache[key] = v
                out[i] = v
    return np.stack(out) if out else np.zeros((0, 384), dtype=np.float32)
