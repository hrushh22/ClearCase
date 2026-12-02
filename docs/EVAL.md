# Evaluation

ClearCase is scored on the 13 generated case files in [SYNTHETIC_CASES.md](SYNTHETIC_CASES.md). Every number
below comes from running the real pipeline end to end:
fixture source → ingest → OCR → extraction → verifier → digest → X-Ray.
Each case gets a fresh database. Results are saved under [`backend/evals/results/`](../backend/evals/results/).

Split discipline: rules were changed only after looking at **dev** cases. The **test** cases were run once before
the changes and once after, and were not used to choose anything.

## What is scored

| Metric | How |
|---|---|
| Planted issues found | A planted contradiction or gap counts as found if X-Ray reports an issue of an accepted kind that cites the same source records, provider or date window |
| Findings that match a planted issue | Share of reported issues that correspond to a planted issue. Anything else counts as an unplanned finding |
| Key facts | Gold facts (incident date, diagnoses, bills, lien, coverage, offers, deadlines...) found among verified facts, with the same source record and an overlapping quote |
| KPIs, stage, incident date | Exact match with the gold (amounts to the cent) |
| Privileged items shown to providers | Default share proposals for every provider, searched for the case value, offers, risk notes and other providers' bills |
| OCR character error | Edit distance on letters and digits against the text that was drawn on each scanned page |
| Q&A | Gold questions asked to the attorney chat. An answer is correct if it contains every expected value, and cited if it cites a gold source. Needs an LLM |

## Results: heuristic mode (no LLM)

Commit `5327ada` is the code before this evaluation existed. The other columns are after the fixes below.

| Metric | test, before | test, after | test, after, perfect OCR | dev, after |
|---|---|---|---|---|
| Planted issues found (all) | 93.3% | 93.3% | 100.0% | 96.7% |
|   explicit in the file | 100.0% | 100.0% | 100.0% | 100.0% |
|   latent (needs reasoning) | 0.0% | 0.0% | 100.0% | 50.0% |
| Findings that match a planted issue | 100.0% | 100.0% | 100.0% | 100.0% |
| Unplanned findings | 0 | 0 | 0 | 0 |
| Key facts extracted with a correct quote | 90.0% | 93.1% | 93.1% | 93.0% |
| Stage correct | 66.7% | **100.0%** | 100.0% | 100.0% |
| Incident date correct | 100% | 100% | 100% | 100% |
| Case value / coverage / specials / firm spend exact | 100% | 100% | 100% | 100% |
| Lien amount exact | 66.7% | **100.0%** | 100.0% | 100.0% |
| Privileged items shown to providers | 0 | 0 | 0 | 0 |
| OCR character error, office scans / faxes | 2.2% / 6.9% | 2.2% / 6.9% | n/a | 1.4% / 13.9% |

Speed: about 4 s per case on an Apple M4 laptop CPU the first time, almost all of it OCR. It takes 0.1 to 0.2 s once the
OCR is cached by file hash.

## What the evaluation found, and what changed

| Finding (dev) | Fix | Effect on test |
|---|---|---|
| Stage read "Litigation" in 5 of 13 cases. The pattern `IME` was matched case-insensitively, so it fired on "t**ime**". The same pattern was used to classify fact types and calendar entries. "Chief complaint" in medical records also looked like a pleading, and "encounter" looked like a counteroffer | `IME` is matched as a capitalized word, "chief complaint" is excluded, and `offer`/`counter` must start a word | stage 66.7% → 100% |
| When a lien amount was stated twice, the largest was kept. A lien log with transposed digits ($3,960.37 for $3,690.37) won | An amount stated by the payee itself (an email it sent) outranks amounts noted elsewhere | liens 66.7% → 100% |
| The description of how the incident happened was never extracted: it has no keyword | Incident wording ("collision", "struck", "slipped"...) marks a client-event fact | key facts 90.0% → 93.1% (with the next fix) |
| A diagnosis in pre-incident records was extracted undated, so nothing could tell that it predates the incident | Document facts take the page's date of service. The label is matched loosely enough for fax OCR ("Date olsevice:5/11/2023") | latent issue found on dev with real OCR. Not on test: see below |

## Known limits

- **OCR is now the bottleneck for the hardest issue.** The latent contradiction (client denies prior injuries; old
  records show one) is found in 100% of test cases with perfect OCR and 0% with real OCR. On those faxes RapidOCR
  drops the slash in the date of service ("531/2024"). It also drops whole lines on skewed scans. This is the next
  target.
- **The data is generated.** The same author wrote the generator and the rules, so 100% on explicit issues
  overstates real-world performance. Two things push back against that: each split has a case with nothing planted,
  and the latent issue can't be found by keyword rules. The test split is held out from tuning.
- **No LLM rows yet.** Hosted free tiers need keys that aren't in this repository. A local open model is the next
  milestone. Any LLM run can record its answers (`--cache-out`) and be replayed later with no keys
  (`--config replay --cache-in`).

## Run it

```bash
cd backend
python -m evals run --split dev --config heuristic --ocr real     # or --split test|demo|all, --ocr perfect
python -m evals report evals/results/*.json                        # markdown table
python -m evals run --split all --config heuristic --no-qa --gate evals/gates.json   # what CI runs
```

LLM configurations (`--config groq|mistral|gemini|all`) use the keys in `.env` and the app's free-tier rate limiter.
Free tiers have daily and per-minute limits (reported for Groq gpt-oss-120b: about 30 requests/min and 1,000/day;
Mistral: about 1 request/s). Check each provider's current limits before a full run. Calls per case are recorded
in the result file.

CI runs the heuristic evaluation on all 13 cases on every push and fails if any threshold in
[`backend/evals/gates.json`](../backend/evals/gates.json) is missed.
