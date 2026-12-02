"""Verifier benchmark: can the verifier tell a claim its quote supports from one it does not?

True pairs are the gold key facts with their exact source quotes (notes, emails, document pages: the sources whose
facts the verifier checks). False pairs change one thing in a true claim: an amount, a date, a body side, the
provider, or the meaning (denies -> reports). The code check runs always; the LLM check runs when the chosen
config has a provider.
"""
from __future__ import annotations

import random
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .runner import CONFIGS, _env, load

CHECKED_SOURCES = ("note", "communication", "document")
NEGATIONS = [(r"\bdenies\b", "reports"), (r"\bdenied\b", "reported"), (r"\bwas not\b", "was"), (r"\bdid not\b", "did"),
             (r"\bno prior\b", "a prior"), (r"\bnot obtained\b", "obtained")]


def _swap_side(text: str) -> str | None:
    if not re.search(r"\b(left|right)\b", text, re.I):
        return None
    return re.sub(r"\b(left|right)\b", lambda m: {"left": "right", "right": "left"}[m.group(1).lower()], text, flags=re.I)


def _shift_date(text: str, rng: random.Random) -> str | None:
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if not m:
        return None
    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3))) + timedelta(days=rng.choice([-40, -12, 9, 23, 61]))
    return text[:m.start()] + d.isoformat() + text[m.end():]


def _change_amount(text: str, rng: random.Random) -> str | None:
    m = re.search(r"\$(\d{1,3}(?:,\d{3})*(?:\.\d{2})?)", text)
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    new = round(v * rng.choice([0.8, 1.15, 1.5]) + rng.choice([0, 7, 40]), 2 if "." in m.group(1) else 0)
    shown = f"{new:,.2f}" if "." in m.group(1) else f"{new:,.0f}"
    return text[:m.start()] + "$" + shown + text[m.end():]


def _swap_entity(text: str, entity: str | None, others: list[str]) -> str | None:
    if not entity or entity not in text:
        return None
    choices = [o for o in others if o != entity and o not in text]
    return text.replace(entity, choices[0]) if choices else None


def _negate(text: str) -> str | None:
    for pat, rep in NEGATIONS:
        if re.search(pat, text, re.I):
            return re.sub(pat, rep, text, count=1, flags=re.I)
    return None


def build_pairs(case_ids: list[str], seed: int = 7) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    pairs = []
    for cid in case_ids:
        case, gold = load(cid)
        entities = sorted({f["entity"] for f in gold["facts"] if f.get("entity")})
        names = sorted({c["name"] for c in case["bundle"]["contacts"] if c.get("type") == "Company"}, key=len, reverse=True)
        for f in gold["facts"]:
            ref = next((r for r in f["refs"] if r["source_type"] in CHECKED_SOURCES), None)
            if not ref:
                continue
            base = {"case": cid, "fact": f["id"], "quote": ref["quote"], "amount": None, "date": None, "names": names}
            pairs.append({**base, "id": f"{cid}:{f['id']}", "text": f["text"], "label": "true", "change": None})
            for change, new in (("amount", _change_amount(f["text"], rng)), ("date", _shift_date(f["text"], rng)),
                                ("side", _swap_side(f["text"])), ("provider", _swap_entity(f["text"], f.get("entity"), entities)),
                                ("meaning", _negate(f["text"]))):
                if new and new != f["text"]:
                    pairs.append({**base, "id": f"{cid}:{f['id']}:{change}", "text": new, "label": "false", "change": change})
    return pairs


def run(case_ids: list[str], config: str, work: Path) -> dict[str, Any]:
    import app.db as db
    import app.llm as llm
    from app.agents.verifier import llm_verdicts, value_mismatch

    pairs = build_pairs(case_ids)
    for p in pairs:
        p["code"] = value_mismatch(p["text"], p["quote"], p["amount"], p.pop("names")) is None  # True = accepted
    work.mkdir(parents=True, exist_ok=True)
    env = {"DATABASE_URL": f"sqlite:///{work / 'verifier.db'}", **CONFIGS[config]}
    with _env(env):
        db._initialized = False
        use_llm = config != "heuristic" and bool(llm.available_providers())
        if use_llm:
            batch = 30
            for i in range(0, len(pairs), batch):
                chunk = [{**p, "fact_id": p["id"]} for p in pairs[i:i + batch]]
                verdicts = llm_verdicts(chunk)
                for p in pairs[i:i + batch]:
                    v = verdicts.get(p["id"])
                    p["llm"] = v.verdict if v else "missing"
        models = sorted(r["model"] for r in db.query("SELECT DISTINCT model FROM llm_calls WHERE ok=1"))
        db._initialized = False

    def rate(rows, key):
        return round(sum(key(r) for r in rows) / len(rows), 4) if rows else None

    true_rows = [p for p in pairs if p["label"] == "true"]
    out: dict[str, Any] = {"pairs": len(pairs), "true": len(true_rows), "models": models,
                           "true_accepted": {"code": rate(true_rows, lambda r: r["code"])}, "false_caught": {}}
    if use_llm:
        out["true_accepted"]["llm"] = rate(true_rows, lambda r: r["llm"] == "supported")
        out["true_accepted"]["code+llm"] = rate(true_rows, lambda r: r["code"] and r["llm"] == "supported")
    for change in ("amount", "date", "side", "provider", "meaning"):
        rows = [p for p in pairs if p["change"] == change]
        res = {"n": len(rows), "code": rate(rows, lambda r: not r["code"])}
        if use_llm:
            res["llm"] = rate(rows, lambda r: r["llm"] != "supported")
            res["code+llm"] = rate(rows, lambda r: not r["code"] or r["llm"] != "supported")
        out["false_caught"][change] = res
    out["examples_missed_by_code"] = [{"claim": p["text"], "quote": p["quote"], "change": p["change"]}
                                      for p in pairs if p["label"] == "false" and p["code"]][:8]
    out["true_rejected_by_code"] = [{"claim": p["text"], "quote": p["quote"]} for p in true_rows if not p["code"]]
    return out
