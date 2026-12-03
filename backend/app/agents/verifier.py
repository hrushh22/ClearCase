"""VERIFIER AGENT: every claim is checked against the source it cites.

1. Code: the quote must appear in the cited source (letters/digits compared, so OCR spacing
   does not matter). If it does not, we try once to re-anchor it: fuzzy-align the quote to the
   source and, at >= 90 similarity, replace it with the source's own words. Otherwise the fact
   is `unsupported` and never shown, shared or signed.
   Then the claim's values are checked against its quote: a dollar amount the quote does not
   contain, or a date or body side the quote contradicts, makes the fact `partial` (shown with a
   caution, never shared) without spending an LLM call.
2. LLM (Groq): "does this quote support this exact claim?" -> supported / partial / unsupported.
   Structured facts (rendered straight from a Clio field) skip this step: the claim *is* the field.
3. Document facts get their page and highlight boxes here, so the viewer can jump straight to them.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from pydantic import BaseModel

from .. import db, telemetry
from ..documents import locate_snippet, norm_compact
from ..llm import LLMUnavailable, available_providers, complete_json


class Verdict(BaseModel):
    id: str
    verdict: Literal["supported", "partial", "unsupported"]
    reason: str


class Verdicts(BaseModel):
    results: list[Verdict]


VERIFY_PROMPT = """You check claims in a legal case digest against the quote each claim cites.
For each item decide if the QUOTE supports the CLAIM exactly as written (numbers, dates, names, direction of meaning).
supported = the quote fully backs the claim; partial = related but the claim says more or differs in a detail;
unsupported = the quote does not back the claim. Give a short reason (<= 15 words).

ITEMS:
{items}

Return {{"results": [{{"id": ..., "verdict": ..., "reason": ...}}]}} with one result per item."""


def _source_text(fact: dict, page_cache: dict) -> tuple[str, list | None, int | None]:
    if fact["source_type"] == "document":
        key = fact["source_id"]
        if key not in page_cache:
            page_cache[key] = db.query("SELECT page, text, words_json FROM doc_pages WHERE doc_id=? ORDER BY page", (key,))
        pages = page_cache[key]
        return "", pages, fact["page"]
    row = db.one("SELECT text FROM sources WHERE source_type=? AND source_id=?", (fact["source_type"], fact["source_id"]))
    return (row or {}).get("text", ""), None, None


def _reanchor(quote: str, text: str) -> str | None:
    from rapidfuzz import fuzz

    if not text or not quote:
        return None
    al = fuzz.partial_ratio_alignment(quote.lower(), text.lower(), score_cutoff=90)
    if not al:
        return None
    return text[al.dest_start:al.dest_end].strip()


_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_US = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_LONG = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})\b", re.I)
_NUMBER = re.compile(r"\d[\d.,]*\d|\d")
_SIDE = re.compile(r"\b(left|right)\b", re.I)


def _dates(text: str) -> set[str]:
    out = {f"{y}-{m}-{d}" for y, m, d in _ISO.findall(text)}
    out |= {f"{y}-{int(m):02d}-{int(d):02d}" for m, d, y in _US.findall(text)}
    out |= {f"{y}-{_MONTHS.index(m.lower()) + 1:02d}-{int(d):02d}" for m, d, y in _LONG.findall(text)}
    return out


def _number(token: str) -> float | None:
    """'3,690.37', '3690.37' and fax OCR's '3.134.50' all read as amounts."""
    m = re.fullmatch(r"(\d{1,3}(?:[.,]\d{3})*|\d+)(?:[.,](\d{2}))?", token)
    if not m:
        return None
    return round(float(re.sub(r"\D", "", m.group(1)) + "." + (m.group(2) or "0")), 2)


def _amounts(text: str, money_only: bool) -> set[float]:
    out = set()
    for m in _NUMBER.finditer(text):
        before = text[max(0, m.start() - 2):m.start()]
        if money_only and "$" not in before:
            continue
        v = _number(m.group())
        if v is not None:
            out.add(v)
    return out


def _date_in(iso: str, quote: str, quote_dates: set[str]) -> bool:
    if iso in quote_dates:
        return True
    y, m, d = iso.split("-")
    digits = re.sub(r"\D", "", quote)  # OCR may drop separators: "531/2024"
    return any(v in digits for v in {f"{int(m)}{int(d)}{y}", f"{m}{d}{y}", f"{int(m)}{d}{y}", f"{m}{int(d)}{y}"})


_DATELIKE = re.compile(r"\d{1,2}[/.]\d{1,2}[/.]?\d{4}|\b\d{3,4}/\d{4}\b")  # incl. OCR-damaged M/D/YYYY


def value_mismatch(claim: str, quote: str, amount: float | None = None, names: list[str] | tuple = ()) -> str | None:
    """Why the claim states something its quote does not back, or None.

    Amounts must appear in the quote. Dates, body sides and names (`names`: the case's organizations) only count when
    the quote states its own and they differ: a fact's date often comes from the record's header, not the quoted
    sentence."""
    quote_amounts = _amounts(quote, money_only=False)
    wanted = _amounts(claim, money_only=True) | ({round(float(amount), 2)} if amount else set())
    for a in sorted(wanted):
        if a not in quote_amounts:
            return f"The claim states ${a:,.2f}; the quote does not."
    quote_dates = _dates(quote)
    has_dates = bool(quote_dates) or bool(_DATELIKE.search(quote))
    for d in sorted(_dates(claim)):
        if has_dates and not _date_in(d, quote, quote_dates):
            return f"The claim states {d}; the quote gives a different date."
    claim_sides = {x.lower() for x in _SIDE.findall(claim)}
    quote_sides = {x.lower() for x in _SIDE.findall(quote)}
    if claim_sides and quote_sides and not claim_sides & quote_sides:
        return f"The claim says {'/'.join(sorted(claim_sides))}; the quote says {'/'.join(sorted(quote_sides))}."
    in_claim = [n for n in names if n and n in claim]
    in_quote = [n for n in names if n and n in quote]
    if in_claim and in_quote and not set(in_claim) & set(in_quote):
        return f"The claim names {in_claim[0]}; the quote names {in_quote[0]}."
    return None


def code_check(fact: dict, page_cache: dict) -> dict:
    """Returns updates for the fact: quote_ok, quote (maybe re-anchored), page, bbox."""
    text, pages, hint = _source_text(fact, page_cache)
    q = fact["quote"] or ""
    if pages is None:
        if norm_compact(q) and norm_compact(q) in norm_compact(text):
            return {"quote_ok": True}
        fixed = _reanchor(q, text)
        return {"quote_ok": bool(fixed), "quote": fixed or q, "reanchored": bool(fixed)}
    # documents: hinted page first, then all pages
    order = list(pages)
    if hint:
        order.sort(key=lambda p: 0 if p["page"] == hint else 1)
    best = None
    for p in order:
        words = json.loads(p["words_json"])
        res = locate_snippet(words, q, min_score=85)
        if res["match"] == "exact" or (res["match"] == "fuzzy" and res["score"] >= 85):
            return {"quote_ok": True, "page": p["page"], "bbox": res["bboxes"], "match": res["match"]}
        if res["score"] and (not best or res["score"] > best[1]["score"]):
            best = (p["page"], res)
    return {"quote_ok": False, "page": hint or (best[0] if best else None), "bbox": []}


def llm_verdicts(facts: list[dict]) -> dict[str, Verdict]:
    """One LLM call: does each quote support its claim? Facts need fact_id, text, amount, date, quote."""
    items = "\n".join(f'- id: {f["fact_id"]}\n  CLAIM: {f["text"]}' + (f' (amount {f["amount"]})' if f["amount"] else "")
                      + (f' (date {f["date"]})' if f["date"] else "") + f'\n  QUOTE: "{f["quote"]}"' for f in facts)
    return {v.id: v for v in complete_json("verifier", VERIFY_PROMPT.format(items=items), Verdicts).results}


def run_verifier(progress=None) -> dict[str, int]:
    facts = db.query("SELECT * FROM facts WHERE verify_status IN ('pending') OR verify_status IS NULL")
    page_cache: dict = {}
    to_llm = []
    # organizations only (providers, insurers, plans): a person may be named in a claim but not in its quote
    names = sorted({r["title"] for r in db.query("SELECT title, meta_json FROM sources WHERE source_type='contact'")
                    if r["title"] and json.loads(r["meta_json"] or "{}").get("type") == "Company"}, key=len, reverse=True)
    stats = {"checked": len(facts), "supported": 0, "partial": 0, "unsupported": 0, "unchecked": 0}
    for i, f in enumerate(facts):
        if progress and i % 50 == 0:
            progress(f"Verifying claims against sources ({i}/{len(facts)})")
        res = code_check(f, page_cache)
        upd = {"quote": res.get("quote", f["quote"]), "page": res.get("page", f["page"]),
               "bbox_json": json.dumps(res.get("bbox") or [])}
        if not res["quote_ok"]:
            upd.update(verify_status="unsupported", verify_reason="Quote not found in the cited source.")
        elif f["extractor"] == "structured":
            upd.update(verify_status="supported", verify_reason="Rendered directly from the Clio record.")
        elif f["extractor"] == "heuristic":
            upd.update(verify_status="supported", verify_reason="Claim is the source sentence itself (heuristic mode).")
        elif reason := value_mismatch(f["text"], upd["quote"], f["amount"], names):
            upd.update(verify_status="partial", verify_reason=reason)
        else:
            upd.update(verify_status="quote_ok",
                       verify_reason="Quote found in source" + (" (re-anchored)." if res.get("reanchored") else "."))
            to_llm.append({**f, **upd})
        with db.tx() as c:
            c.execute("UPDATE facts SET quote=?, page=?, bbox_json=?, verify_status=?, verify_reason=? WHERE fact_id=?",
                      (upd["quote"], upd["page"], upd["bbox_json"], upd["verify_status"], upd["verify_reason"], f["fact_id"]))

    # LLM semantic check, batched
    if to_llm and available_providers():
        batch_size = 30
        batches = [to_llm[b:b + batch_size] for b in range(0, len(to_llm), batch_size)]
        done = [0]

        def one(batch):
            try:
                verdicts = llm_verdicts(batch)
            except LLMUnavailable:
                return  # stays "quote_ok": shown with a caution, never shared or signed
            with db.tx() as c:
                for f in batch:
                    v = verdicts.get(f["fact_id"])
                    if v:
                        c.execute("UPDATE facts SET verify_status=?, verify_reason=? WHERE fact_id=?",
                                  (v.verdict, v.reason, f["fact_id"]))
            done[0] += 1
            if progress:
                progress(f"Checking that each quote supports its claim ({done[0]}/{len(batches)} batches)")

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(telemetry.carry(one), batches))
    for r in db.query("SELECT verify_status s, COUNT(*) n FROM facts GROUP BY verify_status"):
        if r["s"] in stats:
            stats[r["s"]] = r["n"]
        elif r["s"] == "quote_ok":
            stats["unchecked"] = r["n"]
    return stats


VISIBLE = ("supported", "partial", "quote_ok")
SHAREABLE = ("supported",)
