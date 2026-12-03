"""Write the backend's word-overlap chat ranking on the demo case, for the static demo's tests (frontend/src/lib/demo.ts).

The fixture holds the demo case's citable chat items and, for each question in its answer key (plus the suggested
questions and a few odd ones), the top 3 items chat.rank picks with method "lexical". The browser ranks the same
items the same way when the live server is asleep. backend/tests/test_chat.py re-ranks the fixture's own items, so it
fails if the ranking code changes without this file.
Run from the repo root: python scripts/make_chat_rank_fixture.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "frontend" / "src" / "lib" / "__fixtures__" / "chat-rank-cases.json"
sys.path.insert(0, str(ROOT / "backend"))

EXTRA = ["", "the", "zzz unknown words", "$26,000", "MRI cervical spine", "who is the adjuster at Ironwood?", "medicaid lien lien LIEN"]


def ranked(items: list[dict], questions: list[str]) -> list[dict]:
    from app.chat import rank

    pos = {id(it): i for i, it in enumerate(items)}
    return [{"query": q, "top": [pos[id(it)] for it in rank(items, q, 3, "lexical")]} for q in questions]


def main() -> None:
    from app import prebuilt
    from app.static_demo import CHAT_FIELDS, SUGGESTIONS

    prebuilt.build(Path(tempfile.mkdtemp()))  # the demo case, as the Docker image and the static demo build it
    from app import chat

    items = [{k: it.get(k) for k in CHAT_FIELDS} for it in chat._key_items() + chat._items()]
    gold = json.loads((ROOT / "backend" / "cases" / "demo" / "gold.json").read_text())
    questions = [x["q"] for x in gold["qa"]] + json.loads(SUGGESTIONS.read_text())["attorney"] + EXTRA
    OUT.write_text(json.dumps({"items": items, "cases": ranked(items, questions)}, indent=None) + "\n")
    print(f"{len(items)} items, {len(questions)} questions -> {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
