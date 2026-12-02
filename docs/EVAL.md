# Evaluation

ClearCase is scored on the 19 generated case files in [SYNTHETIC_CASES.md](SYNTHETIC_CASES.md). Every number
below comes from running the real pipeline end to end:
fixture source → ingest → OCR → extraction → verifier → digest → X-Ray.
Each case gets a fresh database. Results are saved under [`backend/evals/results/`](../backend/evals/results/), each
with the commit that produced it (`-dirty` means the code had uncommitted changes).

## Splits, and what each one is allowed to do

| Split | Cases | Use |
|---|---|---|
| dev | 6 | Rules are changed only after looking at dev failures |
| test | 6 | Run before and after each change. After the OCR fix below, its two remaining failures were inspected and one fix was made more general because of them, so test is no longer clean for that fix |
| holdout | 6 | Generated after the last rule change, then scored once. Nothing was changed because of it |
| demo | 1 | The showcase case, all plants at once |

Each split contains every planted issue at least twice and one case with nothing planted.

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

| Metric | **holdout** | holdout, perfect OCR | test, before (`5327ada`) | test, after rule fixes | test, now | dev, now |
|---|---|---|---|---|---|---|
| Planted issues found (all) | **93.5%** (29/31) | 100% | 93.3% | 93.3% | 100% | 100% |
|   explicit in the file | **100%** | 100% | 100% | 100% | 100% | 100% |
|   latent (needs reasoning) | **33.3%** (1/3) | 100% | 0% (0/2) | 0% | 100% (2/2) | 100% (2/2) |
| Findings that match a planted issue | **100%** | 100% | 100% | 100% | 100% | 100% |
| Unplanned findings | **0** | 0 | 0 | 0 | 0 | 0 |
| Key facts extracted with a correct quote | **93.9%** | 93.9% | 90.0% | 93.1% | 93.1% | 93.0% |
| Stage correct | **100%** | 100% | 66.7% | 100% | 100% | 100% |
| Incident date correct | **100%** | 100% | 100% | 100% | 100% | 100% |
| Case value / coverage / specials / firm spend exact | **100%** | 100% | 100% | 100% | 100% | 100% |
| Lien amount exact | **100%** | 100% | 66.7% | 100% | 100% | 100% |
| Privileged items shown to providers | **0** | 0 | 0 | 0 | 0 | 0 |
| OCR character error, office scans | **0.06%** | n/a | 2.2% | 2.2% | 0.1% | 0.09% |
| OCR character error, faxes | **6.9%** | n/a | 6.9% | 6.9% | 6.9% | 7.5% |

"After rule fixes" is the code of commit `a7c988b`, run before it was committed. "Now" is commit `d9c78e0`.

Speed on an Apple M4 laptop CPU: about 10 s per case the first time, almost all of it OCR, and 0.2 to 0.5 s once
OCR is cached by file hash.

## What the evaluation found, and what changed

| Finding | Found on | Fix | Effect |
|---|---|---|---|
| Stage read "Litigation" in 5 of 13 cases. The pattern `IME` was matched case-insensitively, so it fired on "t**ime**". The same pattern classified fact types and calendar entries. "Chief complaint" looked like a pleading and "encounter" like a counteroffer | dev | `IME` is matched as a capitalized word, "chief complaint" is excluded, and `offer`/`counter` must start a word | test stage 66.7% → 100% |
| When a lien amount was stated twice, the largest was kept, so a lien log with transposed digits ($3,960.37 for $3,690.37) won | dev | An amount stated by the payee itself (an email it sent) outranks amounts noted elsewhere | test liens 66.7% → 100% |
| How the incident happened was never extracted: it has no keyword | dev | Incident wording ("collision", "struck", "slipped"...) marks a client-event fact | test key facts 90.0% → 93.1% (with the next fix) |
| A diagnosis in pre-incident records was extracted undated, so nothing could tell it predates the incident | dev | Document facts take the page's date of service, with the label matched loosely enough for fax OCR ("Date olsevice") | needed for the latent issue |
| RapidOCR's 0/180 degree line classifier flipped long, faint lines on slightly skewed scans; the flipped line was unreadable and dropped. Lowering the score threshold, deskewing and rendering at 200 or 300 DPI were also tried and did not help | dev | Classifier off (pages in a case file are upright) | office-scan character error 1.4% → 0.09% on dev and 2.2% → 0.1% on test; faxes 13.9% → 7.5% on dev |
| A fax date of service came back as "531/2024" | dev | When OCR drops or misreads a date separator, the date is read only if exactly one split of the digits is a real date (5/31, not 53/1). "112/2024" (1/12 or 11/2) stays undated | dev latent 50% → 100% |
| The two test misses: "11/292022" and "8/20.2023" | **test** (inspected) | The same reader, generalized to any separator OCR produces (`/ . : ,` or none) | test latent 0% → 100%. Because test informed this, holdout was created to measure it cleanly |

## Verifier benchmark

Every LLM-extracted fact must cite a quote that is in the source (checked in code), and the quote must support the
claim. The benchmark asks whether the verifier can tell a supported claim from an altered one. True pairs are the
gold key facts with their exact quotes from notes, emails and document pages. Each false pair changes one thing in a
true claim. `python -m evals verifier --split SPLIT [--config local|groq|...]`.

The code check (no LLM) was designed on dev; test and holdout were scored afterwards:

| | dev | test | holdout |
|---|---|---|---|
| True claims accepted | 100% (119/119) | 100% (120/120) | 100% (122/122) |
| Amount changed: caught | 100% (48/48) | 100% (49/49) | 100% (50/50) |
| Date changed: caught | 46% (18/39) | 45% (19/42) | 42% (19/45) |
| Body side swapped: caught | 100% (16/16) | 100% (20/20) | 100% (16/16) |
| Provider swapped: caught | 100% (34/34) | 100% (33/33) | 100% (33/33) |
| Meaning reversed (denies → reports): caught | 0% (0/6) | 0% (0/6) | 0% (0/6) |

A changed date is caught only when the quote states a date; otherwise the date usually comes from the record's
header and the quote alone can't settle it. Reversed meaning is left to the LLM check, which has no rows yet. The
true claims here are clean gold text; an LLM's paraphrases are messier, so the false-rejection rate on real
extractions still has to be measured. A flagged fact is marked partial: shown with a caution, never shared.

## Known limits

- **The latent issue depends on reading one faxed line.** On holdout it was found in 1 of 3 cases with real OCR and
  3 of 3 with perfect OCR. Both misses are the label, not the date: OCR read "Date of service" as "Dalo ot sevice"
  and "Daleol service", and both dates would have parsed. These were not fixed, to keep holdout clean. A model that
  reads the page as a whole (an LLM, or OCR with a language model) is the natural next step.
- **The data is generated.** The same author wrote the generator and the rules, so 100% on explicit issues
  overstates real-world performance. Three things push back: every split has a case with nothing planted, the
  latent issue can't be found from wording alone, and holdout was generated after the rules were final.
- **No LLM rows yet.** See below.

## LLM configurations

`--config groq|mistral|gemini|all` use the keys in `.env` and the app's free-tier rate limiter. Free tiers have daily
and per-minute limits (reported for Groq gpt-oss-120b: about 30 requests/min and 1,000/day; Mistral: about 1
request/s). Check each provider's current limits before a full run. Calls per case are recorded in the result file.

`--config local` uses an open model on your own machine through any OpenAI-compatible server (no key, no quota).
Tested with llama.cpp and Qwen3.5-4B (Apache-2.0, 3.0 GB at 4-bit):

```bash
curl -L -o Qwen3.5-4B-Q4_K_M.gguf https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF/resolve/main/Qwen3.5-4B-Q4_K_M.gguf
llama-server -m Qwen3.5-4B-Q4_K_M.gguf --port 8080 -c 49152 -np 4 --reasoning off
LOCAL_LLM_URL=http://127.0.0.1:8080/v1 python -m evals run --split dev --config local --ocr perfect
```

The server constrains every answer to the task's JSON schema, so even a small model returns valid output. Measured
on a 16 GB Apple M4: about 25 generated tokens/s and 200 to 400 prompt tokens/s per request, and one extraction call
can write several thousand tokens, so a split takes hours. No local-model rows are reported yet.

Any LLM run can record its answers (`--cache-out FILE`) and be replayed later with no keys and no model
(`--config replay --cache-in FILE`).

## Run it

```bash
cd backend
python -m evals run --split dev --config heuristic --ocr real     # or --split test|holdout|demo|all, --ocr perfect
python -m evals report evals/results/*.json                        # markdown table
python -m evals run --split all --config heuristic --no-qa --gate evals/gates.json   # what CI runs
```

CI runs the heuristic evaluation on all 19 cases on every push and fails if any threshold in
[`backend/evals/gates.json`](../backend/evals/gates.json) is missed.
