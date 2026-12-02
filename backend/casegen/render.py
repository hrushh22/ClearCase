"""Renders a case's documents to PDF, deterministically.

Text pages get a real text layer. Scanned pages are drawn, rasterized at 150 DPI in grayscale, then
degraded the way an office scanner or fax degrades a page (slight rotation, paper tone, sensor noise,
blur, toner specks, JPEG compression) and stored as an image only, so ClearCase has to OCR them.
The noise is seeded from the case, document and page, so the same spec always gives the same bytes.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf

from .layout import MARGIN_X, PAGE_H, PAGE_W, STYLES

RENDER_VERSION = "casegen-render/1"
SCAN_DPI = 150


def _draw(page: pymupdf.Page, spec: dict[str, Any]) -> None:
    for line in spec["lines"]:
        if line["s"] == "rule":
            page.draw_line((MARGIN_X, line["y"]), (PAGE_W - MARGIN_X, line["y"]), width=0.6, color=(0.35, 0.35, 0.35))
            continue
        font, size, _ = STYLES[line["s"]]
        page.insert_text((line["x"], line["y"]), line["t"], fontname=font, fontsize=size, color=(0.08, 0.08, 0.08))


def _scan_image(spec: dict[str, Any], seed: int, fax: bool = False) -> bytes:
    tmp = pymupdf.open()
    _draw(tmp.new_page(width=PAGE_W, height=PAGE_H), spec)
    pix = tmp[0].get_pixmap(dpi=SCAN_DPI, colorspace=pymupdf.csGRAY)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w).astype(np.float32)
    tmp.close()
    rng = np.random.default_rng(seed)
    h, w = img.shape
    skew = 1.8 if fax else 0.9
    rot = cv2.getRotationMatrix2D((w / 2, h / 2), float(rng.uniform(-skew, skew)), 1.0)
    rot[:, 2] += rng.uniform(-6, 6, size=2)  # the page is never perfectly centered on the glass
    img = cv2.warpAffine(img, rot, (w, h), flags=cv2.INTER_LINEAR, borderValue=255.0)
    tone = float(rng.uniform(228, 244))
    img = tone - (255.0 - img) * float(rng.uniform(0.82, 0.95))  # paper tone, slightly faded toner
    img = cv2.GaussianBlur(img, (3, 3), float(rng.uniform(0.5, 0.9)))
    img += rng.normal(0.0, float(rng.uniform(5, 9)), img.shape).astype(np.float32)
    if fax:  # ~100 DPI fax: soft, then thresholded to black and white, with line noise
        small = cv2.resize(img, (w * 2 // 3, h * 2 // 3), interpolation=cv2.INTER_AREA)
        img = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
        img += rng.normal(0.0, 16.0, img.shape).astype(np.float32)
        img = np.where(img < float(rng.uniform(150, 175)), 25.0, 248.0).astype(np.float32)
        for y in rng.integers(0, h, int(rng.integers(1, 4))):
            img[y:y + 1, :] = np.minimum(img[y:y + 1, :], 140.0)  # streaks from the fax line
    n = int(rng.integers(40, 160)) * (4 if fax else 1)
    ys, xs = rng.integers(0, h, n), rng.integers(0, w, n)
    img[ys, xs] = rng.uniform(40, 120, n)  # toner specks
    quality = 45 if fax else 55
    ok, jpg = cv2.imencode(".jpg", np.clip(img, 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert ok
    return jpg.tobytes()


def _seed(*parts: str) -> int:
    return int(hashlib.sha256("|".join(parts).encode()).hexdigest()[:8], 16)


def render_document(doc: dict[str, Any], case_id: str, out: Path) -> Path:
    pdf = pymupdf.open()
    for i, spec in enumerate(doc["pages"]):
        page = pdf.new_page(width=PAGE_W, height=PAGE_H)
        if spec["scan"]:
            page.insert_image(page.rect, stream=_scan_image(spec, _seed(case_id, doc["id"], str(i)), fax=spec["scan"] == "fax"))
        else:
            _draw(page, spec)
    pdf.set_metadata({"title": doc["name"].removesuffix(".pdf"), "author": "", "subject": "Fictional case document",
                      "keywords": "", "creator": RENDER_VERSION, "producer": RENDER_VERSION,
                      "creationDate": "", "modDate": "", "trapped": ""})
    out.parent.mkdir(parents=True, exist_ok=True)
    pdf.save(out, garbage=3, deflate=True, no_new_id=True)
    pdf.close()
    return out


def spec_hash(doc: dict[str, Any]) -> str:
    return hashlib.sha256((RENDER_VERSION + json.dumps(doc, sort_keys=True)).encode()).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ensure_rendered(case: dict[str, Any], out_dir: Path) -> list[dict[str, Any]]:
    """Render any document whose spec changed; return the bundle's `documents` list (with local paths and hashes)."""
    out = []
    for i, doc in enumerate(case["documents"]):
        path = out_dir / f"{doc['id']}-{spec_hash(doc)[:12]}.pdf"
        if not path.exists():
            render_document(doc, case["case_id"], path)
        out.append({"id": doc["id"], "clio_id": f"fx{i + 1}", "name": doc["name"], "folder": doc["folder"],
                    "received_at": doc["received_at"], "local_path": str(path), "sha256": sha256_file(path)})
    return out
