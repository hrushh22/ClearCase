# Synthetic case files

Real personal-injury files are confidential, so ClearCase is demonstrated and evaluated on generated ones.
`backend/casegen` builds them deterministically from a profile per case. All names, companies, places,
phone numbers (555-01xx) and email domains (`example.com/.org/.net`) are invented.

## What is generated

| | |
|---|---|
| Cases | 19: `demo` (the showcase), `dev-01..06` (for tuning), `test-01..06` (for reporting), `holdout-01..06` (generated after the last rule change, scored once) |
| Per case | custom fields, contacts, notes, emails and calls, tasks, calendar, Clio expense entries, 10 to 16 PDFs |
| Documents | 251 PDFs, 369 pages: 249 with a text layer, 89 office scans, 31 faxes (image only, must be OCR'd) |
| Mechanisms | rear-end, intersection, left turn (bicycle), premises slip and fall |
| Stages | Treatment, Demand sent, Negotiation, Litigation |

`cases/<id>/case.json` holds the Clio-shaped bundle and a line-by-line layout of every PDF page.
`cases/<id>/gold.json` holds the answers. The app never reads gold.json.

## Planted issues

Each case carries some of 14 planted issues. Every one appears in exactly 2 dev and 2 test cases and in at least 2
holdout cases (`prior_injury`, the hardest, in 3), and each split has one case with none, so false alarms can be
measured. Why holdout exists is explained in [EVAL.md](EVAL.md).

| Plant | What is written | Expected detector |
|---|---|---|
| `date_conflict` | adjuster's email gives a different date of loss | contradiction: date |
| `amount_conflict` | specials tally states a stale total for one provider | contradiction: amount |
| `limit_conflict` | policy-limit field differs from the insurer's written confirmation | contradiction: coverage |
| `lien_conflict` | lien log has the lien with two digits transposed | contradiction: amount (lien) |
| `prior_injury` | client denies prior injuries; pre-incident records show one. Nothing in the file says so | **latent**: needs an LLM (semantic pair or sequence) |
| `flagged_accounts` | a note records different accounts of the incident | contradiction: flagged |
| `missing_records` | a provider treated and billed; no records in the file | gap: records |
| `bill_without_records` | a provider's bill is in the file, no records | gap: records for bill |
| `records_without_bill` | records are in the file, no bill or charge | gap: bill |
| `imaging_missing` | MRI discussed in notes, no imaging report | gap: imaging |
| `procedure_pending` | a recommended procedure never scheduled or performed | gap: procedure |
| `stated_absence` | the file says a police or incident report was not obtained | gap: stated |
| `overdue_request` | a records/billing request to a provider past its due date | gap: dependency |
| `treatment_gap` | 180 to 215 days with no treatment | gap: chronology |

The wording follows the detectors' rules so that only planted issues are real issues. For example, dates written
near "collision" are always the incident date, words like "missing" appear only in planted sentences, and every
recommended procedure is later performed unless planted otherwise. `python -m casegen check` enforces this by running
ClearCase's own no-LLM pipeline on every case.

## Gold file

```text
incident_date, stage, clio_stage, injuries[{region, side, dx, icd10}]
money: case_value, specials_field, provider_bills{name: total}, provider_sum, coverage_per_person,
       liens{holder: amount}, lost_wages, firm_spend, offers[]
facts[]:          key facts, each with refs [{source_type, source_id, page, quote}] whose quote is exact source text
contradictions[]: {id, kind, accept[detector kinds], difficulty explicit|latent, values, refs}
gaps[]:           {id, kind, accept[...], entity | window | region, refs}
qa[]:             {q, expect[[alternatives]...], refs}
privileged[]:     strings that must never reach a provider (case value, offers, risk notes)
provider_private: {provider: [its own amounts]} (never shown to another provider)
ocr_truth:        {doc_id: {page: exact text}} for every scanned page
```

## Rendering and OCR difficulty

PDFs render on demand (`python -m casegen render`, or automatically when `CLIO_SOURCE=fixture`) and are
byte-identical across runs. Text pages carry a real text layer. Scanned pages are rasterized at 150 DPI and degraded:
rotation, paper tone, noise, blur, toner specks, and JPEG. Faxes are also reduced to about 100 DPI, binarized and
streaked.

Measured with ClearCase's OCR (RapidOCR) against `ocr_truth`, as character error rate (CER) on letters and digits,
per page:

| Page type | Pages | Mean CER | Median CER | Worst page |
|---|---|---|---|---|
| Office scan | 89 | 0.07% | 0.0% | 0.4% |
| Fax | 31 | 7.2% | 6.9% | 13.4% |

On the first 13 cases these were 1.85% (worst page 27%) and 10.5% (worst 52%). Most of that error was whole lines
dropped by RapidOCR's line-angle classifier, which is now off (see [EVAL.md](EVAL.md)). What remains on faxes is
misread characters: "lien" as "llen", `$3,134.50` as `s3.134.50`, and date separators dropped ("531/2024").

## Consistency check

`python -m casegen check` (also part of `pytest`) runs the no-LLM pipeline with perfect OCR on every case. It
requires that every explicit planted issue is found, that there are zero unplanned findings (including in both
clean cases), and that the case value, coverage limit, medical specials and firm spend are exact. When this check
was first run, stage was right in only 8 of 13 cases: the pattern `IME` matched the "ime" inside "time". That and
the other fixes it led to are in [EVAL.md](EVAL.md).

## Commands

```bash
cd backend
python -m casegen build [--case ID]    # regenerate case.json and gold.json (commit the result)
python -m casegen render [--case ID]   # PDFs into backend/data/fixtures/<id>/
python -m casegen check [--case ID]    # validate + run the no-LLM pipeline against the gold
CLIO_SOURCE=fixture FIXTURE_CASE=dev-02 python ../scripts/sync.py   # full pipeline on one case
```

To change a case, edit `casegen/story.py` or `casegen/profiles.py`, then run `build` and `check`.
`test_committed_case_matches_generator` fails until the committed files are regenerated.
