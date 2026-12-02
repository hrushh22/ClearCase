"""Retrieval benchmark for the attorney chat, no LLM needed.

For each gold question, the chat's context (dashboard items + the top-k retrieved facts and issues) is built
exactly as the chat builds it. Two checks: does the context contain a gold source record, and does it contain
every expected answer value (so a model could answer it). "top3" scores the answer given when no model is
connected: the 3 best items among dashboard values, facts and issues. Questions are asked as generated and as
hand-written paraphrases that avoid the template's key words, the way a person might ask.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.documents import norm_compact

from .runner import _env, load, run_case

PARAPHRASES = [  # (pattern on the generated question, how a person might ask it)
    (r"What is the date of the incident\?", "When did the accident happen?"),
    (r"What is the insurance claim number\?", "What's our claim # with the carrier?"),
    (r"What procedure did (.+) recommend\?", r"What surgery or treatment did \1 suggest?"),
    (r"What are the at-fault party's liability limits\?", "How much insurance does the other side have?"),
    (r"Who is the defendant's insurance carrier\?", "Which company insures the other side?"),
    (r"How much is the (.+) lien\?", r"What does \1 want paid back out of the settlement?"),
    (r"How much has (.+) billed\?", r"What are \1's charges so far?"),
    (r"How long was the client out of work\?", "How much time did the client miss from the job?"),
    (r"When does the statute of limitations run\?", "What's the deadline to file suit?"),
    (r"What injuries were diagnosed at the emergency department\?", "What did the ER find?"),
    (r"Where does (.+) work\?", r"Who is \1's employer?"),
    (r"Which body parts were injured\?", "What parts of the body got hurt?"),
    (r"What did the MRI of the (.+) show\?", r"What did the \1 scan find?"),
    (r"What is the most recent settlement offer\?", "What's the latest number from the insurer?"),
    (r"When was the (.+) performed\?", r"On what date did the client have the \1?"),
    (r"What is the court case number\?", "What's the docket number for the lawsuit?"),
]


def paraphrase(q: str) -> str | None:
    for pat, rep in PARAPHRASES:
        if re.fullmatch(pat, q):
            return re.sub(pat, rep, q)
    return None


def _answer_in(expect: list[list[str]], blob: str) -> bool:
    return all(any(norm_compact(alt) in blob for alt in group) for group in expect)


def run(case_ids: list[str], methods: list[str], ks: list[int], work: Path) -> dict[str, Any]:
    import app.db as db
    from app import chat

    rows = []
    for cid in case_ids:
        run_case(cid, "heuristic", work, ocr="real", ask=False)
        _, gold = load(cid)
        with _env({"DATABASE_URL": f"sqlite:///{work / f'{cid}.db'}"}):
            db._initialized = False
            key = chat._key_items()
            items = chat._items()
            for qa in gold["qa"]:
                refs = {(r["source_type"], r["source_id"]) for r in qa["refs"]}
                for style, q in (("generated", qa["q"]), ("paraphrased", paraphrase(qa["q"]))):
                    if not q:
                        continue
                    for method in methods:
                        # the no-model answer: the 3 best items among dashboard values, facts and issues
                        top = chat.rank(key + items, q, 3, method)
                        blob3 = norm_compact(" ".join(f"{it['text']} {it.get('quote') or ''}" for it in top))
                        rows.append({"case": cid, "q": q, "style": style, "method": method, "k": "top3",
                                     "source": any((it["source_type"], it["source_id"]) in refs for it in top),
                                     "answer": _answer_in(qa["expect"], blob3), "items": len(top),
                                     "chars": sum(len(it["text"][:240]) for it in top)})
                        for k in ks:
                            ctx = key + chat._attorney_context(q, [], k=k, method=method)
                            blob = norm_compact(" ".join(f"{it['text']} {it.get('quote') or ''}" for it in ctx))
                            rows.append({"case": cid, "q": q, "style": style, "method": method, "k": k,
                                         "source": any((it["source_type"], it["source_id"]) in refs for it in ctx),
                                         "answer": _answer_in(qa["expect"], blob), "items": len(ctx),
                                         "chars": sum(len(it["text"][:240]) for it in ctx)})
            db._initialized = False

    out: dict[str, Any] = {"questions": len({(r["case"], r["q"]) for r in rows if r["style"] == "generated"}), "results": []}
    for style in ("generated", "paraphrased"):
        for method in methods:
            for k in [*ks, "top3"]:
                sel = [r for r in rows if r["style"] == style and r["method"] == method and r["k"] == k]
                if sel:
                    out["results"].append({"style": style, "method": method, "k": k, "n": len(sel),
                                           "source_in_context": round(sum(r["source"] for r in sel) / len(sel), 4),
                                           "answer_in_context": round(sum(r["answer"] for r in sel) / len(sel), 4),
                                           "avg_items": round(sum(r["items"] for r in sel) / len(sel), 1),
                                           "avg_chars": round(sum(r["chars"] for r in sel) / len(sel))})
    out["misses"] = [{"q": r["q"], "case": r["case"], "method": r["method"], "k": r["k"]} for r in rows
                     if not r["answer"] and r["k"] == max(ks)][:30]
    return out
