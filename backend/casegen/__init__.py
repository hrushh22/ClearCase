"""Synthetic personal-injury case files for demos and evaluation.

Every person, company, place, phone number and amount here is invented. A case is built
deterministically from its profile (backend/casegen/profiles.py):

  cases/<id>/case.json   the Clio-shaped bundle ClearCase ingests, plus a page-by-page spec of each PDF
  cases/<id>/gold.json   what is true about the case: key facts, money, planted contradictions and gaps,
                         stage, Q&A pairs, provider-private details, OCR ground truth for scanned pages

The app never reads gold.json. PDFs are rendered on demand from case.json (python -m casegen render).
"""
from pathlib import Path

CASES_DIR = Path(__file__).resolve().parents[1] / "cases"
ANCHOR_DATE = "2026-11-25"  # "today" inside the committed cases
