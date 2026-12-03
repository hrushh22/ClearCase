"""Write a claim signed by the backend's own sign_claim(), for the browser verifier's tests.

Uses a throwaway key generated here (never the firm key). Only the public key is saved.
Run from the repo root: python scripts/make_signing_fixture.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "frontend" / "src" / "lib" / "__fixtures__" / "signed-claim.json"


def main() -> None:
    key = Ed25519PrivateKey.generate()
    os.environ["FIRM_SIGNING_KEY_PEM"] = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    sys.path.insert(0, str(ROOT / "backend"))
    from app import signing

    # non-ASCII on purpose: the server signs UTF-8 canonical JSON, and the browser must verify the same bytes
    signed = signing.sign_claim(
        claim="Dr. Muñoz's bill on file with the firm: $1,250.00 — awaiting reduction",
        case_ref="CC-DEMO-0001",
        source_hash="0" * 64,
        expires_at="2099-01-01T00:00:00+00:00",
        issued_at="2026-12-02T00:00:00+00:00",
    )
    fixture = {"payload": signed["payload"], "signature": signed["signature"], "public_key": signing.public_key_b64()}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(fixture, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
