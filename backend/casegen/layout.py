"""Page layout for generated PDFs.

Text is wrapped here, at build time, with the same font metrics the renderer uses. case.json therefore
holds every line exactly as it is drawn, which is also the OCR ground truth for scanned pages.
"""
from __future__ import annotations

from typing import Any

import pymupdf

PAGE_W, PAGE_H = 612.0, 792.0
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 60.0, 58.0, 64.0
STYLES = {  # style -> (font, size, line height)
    "title": ("hebo", 15.0, 22.0),
    "h": ("hebo", 11.0, 17.0),
    "body": ("helv", 10.0, 14.0),
    "small": ("helv", 8.5, 12.0),
    "mono": ("cour", 9.0, 12.5),
}


def text_width(text: str, style: str = "body") -> float:
    font, size, _ = STYLES[style]
    return pymupdf.get_text_length(text, fontname=font, fontsize=size)


def wrap(text: str, style: str = "body", width: float = PAGE_W - 2 * MARGIN_X) -> list[str]:
    if text_width(text, style) <= width:
        return [text]
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}" if cur else word
        if cur and text_width(trial, style) > width:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines or [""]


class DocBuilder:
    """Builds the page/line spec of one document. Pages overflow onto a new page automatically."""

    def __init__(self, doc_id: str, name: str, folder: str, received_at: str, scan: bool | str = False,
                 letterhead: list[str] | None = None):
        self.doc_id, self.name, self.folder, self.received_at = doc_id, name, folder, received_at
        self.default_scan = scan
        self.letterhead = letterhead or []
        self.pages: list[dict[str, Any]] = []
        self.y = 0.0
        self.new_page()

    @property
    def page_no(self) -> int:
        return len(self.pages)

    def new_page(self, scan: bool | str | None = None) -> int:
        """scan: False (text layer), True (office scan) or "fax" (low resolution, binarized)."""
        self.pages.append({"scan": self.default_scan if scan is None else scan, "lines": []})
        self.y = MARGIN_TOP
        for i, line in enumerate(self.letterhead):
            self._put(line, "h" if i == 0 else "small", 0.0)
        if self.letterhead:
            self.rule()
        return self.page_no

    def _put(self, text: str, style: str, indent: float) -> None:
        _, _, lh = STYLES[style]
        if self.y + lh > PAGE_H - MARGIN_BOTTOM:
            self.new_page()
        self.pages[-1]["lines"].append({"t": text, "s": style, "x": round(MARGIN_X + indent, 1), "y": round(self.y + lh * 0.75, 1)})
        self.y += lh

    def add(self, text: str, style: str = "body", indent: float = 0.0, space_before: float = 0.0) -> int:
        """Add a paragraph; returns the page it starts on."""
        self.y += space_before
        lines = wrap(text, style, PAGE_W - 2 * MARGIN_X - indent)
        _, _, lh = STYLES[style]
        if self.y + lh > PAGE_H - MARGIN_BOTTOM:
            self.new_page()
        page = self.page_no
        for line in lines:
            self._put(line, style, indent)
        return page

    def field(self, label: str, value: str) -> int:
        return self.add(f"{label}: {value}")

    def space(self, pts: float = 8.0) -> None:
        self.y += pts

    def rule(self) -> None:
        self.pages[-1]["lines"].append({"t": "", "s": "rule", "x": MARGIN_X, "y": round(self.y + 2, 1)})
        self.y += 10.0

    def spec(self) -> dict[str, Any]:
        return {"id": self.doc_id, "name": self.name, "folder": self.folder, "received_at": self.received_at,
                "pages": self.pages}


def page_text(page: dict[str, Any]) -> str:
    return "\n".join(line["t"] for line in page["lines"] if line["s"] != "rule")
