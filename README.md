# ClearCase

[![CI](https://github.com/hrushh22/ClearCase/actions/workflows/ci.yml/badge.svg)](https://github.com/hrushh22/ClearCase/actions/workflows/ci.yml)
[![Pages](https://github.com/hrushh22/ClearCase/actions/workflows/pages.yml/badge.svg)](https://github.com/hrushh22/ClearCase/actions/workflows/pages.yml)
[![Health](https://github.com/hrushh22/ClearCase/actions/workflows/health.yml/badge.svg)](https://github.com/hrushh22/ClearCase/actions/workflows/health.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**A visual case digest for personal-injury firms, and a status page for the medical providers treating their clients on a lien.**

**Try it:** [hrushh22.github.io/ClearCase](https://hrushh22.github.io/ClearCase/) opens a fictional case at once, at any hour,
with no sign-up ([how](#the-always-on-demo)). Nothing in the demo is real.

![ClearCase demo: the case digest, a cited scan opened at the highlighted quote, the settlement waterfall, the case assistant, Case X-Ray with time travel, and a provider link whose signatures are checked in the browser](docs/demo.gif)

ClearCase reads one matter (Sapini) live from Clio Manage, read-only. It turns about 200 records and 660 pages of documents (most of them scans) into one dashboard an attorney can absorb in about 90 seconds. Every number, date and sentence on screen opens the note, email, task or exact PDF page it came from, with the supporting text highlighted, including inside scans.

## What you see

**Attorney dashboard** (`/`)
- **Snapshot.** Client photo (found by face detection in the scanned photo ID), matter, stage, incident date, SOL, responsible attorney, and when anyone last actually spoke to the client.
- **Two KPIs that matter.** Estimated case value, and the coverage behind it. Coverage is reported exactly as the file states it: here, a $100,000 per-person driver's policy confirmed in writing, while Metro-North is a self-insured public authority with no limit to find. Also medical specials (reconciled against the provider bills found in the file) and firm spend.
- **What changed since you last opened.** A diff against your last-viewed digest, plus everything dated since your last visit.
- **The ten that matter.** Out of 125 notes, emails and tasks, each with a one-line "why it matters".
- **Needs attention.** Overdue, coming up, and waiting on someone else.
- **Injuries and treatment.** From the scanned medical records, with page-level sources.
- **Settlement waterfall.** Gross, then fee, costs and each lien, then client net. Includes a settlement slider, per-lien "negotiate down" control, payment order, include/exclude, and fully / partly / not covered status at the chosen gross. Fee %, reductions and order are labeled assumptions with a reset button.
- **Stage tracker.** Treatment → Demand sent → Negotiation → Litigation → Settlement, classified from evidence with sources, plus the last-movement date.
- **Timeline with time travel.** Every date has a source. Drag the slider to see the case as of any day.
- **Dig deep mode.** Every verified fact, searchable and filterable, plus every document.

**Provider sharing** (`/share`, then `/p/<token>`)
- The **Share-Policy agent** proposes what a provider may see: status, stage, their own bill and place in line, what the firm needs from their office, upcoming visits. It also proposes what to hold back: strategy, valuation, liability problems, other providers' money.
- The attorney toggles each item and sees a **live preview of exactly the provider's page**.
- Approved items are **signed with Ed25519**. The provider's browser checks each signature against the firm's public key and shows "Verified by [Firm], as of [time]".
- Links **expire and can be revoked**. Every open is written to an **access log**. Providers can ask to be **notified when the case moves**: stage changes re-issue a signed stage claim and send an email (Resend if configured, otherwise a labeled in-app mock).
- **The allowlist is enforced on the server.** The provider endpoint only ever returns signed claims the attorney approved. Nothing is filtered in the browser.

**Case X-Ray** (`/xray`, attorney-only)
- **Case Constellation:** an interactive evidence graph built from verified facts (pan, zoom, drag, filter, click any edge or node). Documents and notes → facts → propositions and issues → providers, parties and injuries, with typed edges (supports, contradicts, missing evidence for, treated by, billed by, depends on). **Show Me Why** isolates the evidence chain behind any proposition, injury or fact, and every node opens the source viewer at the cited page.
- **Contradiction Inspector:** deterministic checks first (incident dates, Clio charge totals vs. stated amounts, liability limits, lien amounts, entries dated before the incident, inconsistencies the file itself records). Then one cached AI pass pairs facts that conflict in meaning. Results show side by side, with both sources one click away. ClearCase never decides which side is right.
- **Evidence Gap Detector + care-chain Gap Map:** providers without records or bills, imaging without reports, recommended procedures with no record of a date, material the file says is outstanding, open requests waiting on others, and chronology gaps. Framed as "ClearCase could not locate expected supporting evidence in the available case file." **Resolve this gap** drafts a records request or follow-up, creates an internal follow-up, or marks the issue reviewed, snoozed or explained. All of this is stored in ClearCase; nothing is sent and nothing is written to Clio.
- **Evidence coverage:** a support state per key proposition (well corroborated / supported / limited / incomplete / conflicting) from countable components, with the rule shown. No percentages and no outcome scores.
- **Injury X-Ray map:** body regions only where the text names a body part (side only when stated). Each region shows its findings, imaging, treatment, providers, known billed total and issues. Anything else stays unmapped.
- **Stress Test My Case:** a supporting analyst, an adversarial reviewer (using only the file) and an evidence judge. Every item must cite real, verified facts or it is rejected.
- **AI Spotlight:** steps through the highest-ranked open issues with a deterministic ranking (severity, deadline, money, facts affected, recency).
- **What changed and Time Travel:** issue lifecycle (first detected / resolved / reopened) and a "New evidence impact" strip after each sync. The Time Travel slider reconstructs "what the file showed as of [date]" from persisted facts without calling an LLM.

> Case X-Ray evaluates consistency and evidence completeness within the available file. It does not determine legal truth, predict case outcomes, or replace attorney judgment.

**Case assistant (chat + voice)**: a chat button sits in the bottom-right corner of every page.
- **Attorney assistant**: answers only from the case's verified facts, the dashboard's headline values and X-Ray issues,
  retrieved for each question. Every answer carries numbered citations that open the source page. Unknown or uncited
  item numbers are dropped, and unsupported facts are never sent to the model.
- **Provider assistant** (on each provider link): answers only from the claims the attorney approved and signed for
  that link. Nothing else is put in the prompt, so it cannot leak strategy, valuation or other providers' data. Anything
  else gets "I can't share that here. Please contact the firm."
- **Voice**: tap the mic, speak, tap again. With a `GROQ_API_KEY` the server transcribes it with Groq Whisper
  (`whisper-large-v3-turbo`). Without one, and always in the static demo, Whisper runs in the browser instead
  (`whisper-tiny.en` through Transformers.js, about 41 MB downloaded from the Hugging Face Hub on first use, then
  cached), so the audio never leaves the device. The speaker toggle reads answers aloud with the browser's own voice.
  Audio is not stored either way.

## How it works

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 520}}}%%
flowchart TD
  clio["Clio API (GET only)"] --> ingest["Ingest into its own SQLite DB<br/>raw records, sources, documents, pages"]
  ingest --> docs["Document agent<br/>PDF text layer, or local OCR (RapidOCR) with boxes for scans; cached by SHA-256"]
  docs --> extract["Extraction agent<br/>structured Clio fields → facts in code; notes, emails, pages → facts via Mistral"]
  extract --> verify["Verifier<br/>quote must be in the cited source (code) + does it support the claim? (Groq)"]
  verify --> agents["KPI · stage · timeline · priority · injuries (LLM reads, code sums) · attention · contact (code)"]
  agents --> cache["Digest cache<br/>keyed by a content hash of every Clio record and document"]
  cache --> views["Dashboard · Case X-Ray · case assistant · MCP tools"]
  cache --> share["Share-policy agent → attorney review → Ed25519 signer → provider link"]
```

- **Read-only Clio, enforced twice.** All Clio traffic goes through [`ClioReadClient`](backend/app/clio_client.py), which only exposes `get()`. A transport hook also refuses any non-GET request, even one that bypasses the client. Both are covered by [tests](backend/tests/test_clio_readonly.py).
- **No AI on open.** Opening the dashboard reads the cached digest. Sync re-reads Clio and only re-runs the pipeline if the content hash changed, and then only for the sources that changed. Every LLM response is cached by prompt hash.
- **No fact without a source.** Each fact stores `source_type`, `source_id`, `page`, an exact `quote` and highlight boxes. A claim whose quote is not in its source is hidden and can never be shared or signed.
- **Deterministic money.** Waterfall math, specials sums and firm spend are plain code with [unit tests](backend/tests/test_waterfall.py). The coverage headline is LLM-written, but any dollar figure in it must appear in a cited quote, or a code-built headline replaces it.

### Models (free tiers) and cost per case

| Job | Model |
|---|---|
| Bulk extraction, timeline milestones, KPI/injury reading | Mistral `mistral-small-latest` |
| Verifier, Top-10 ranking, stage, share policy | Groq `openai/gpt-oss-120b` |
| Vision / page understanding (failover) | Google Gemini, newest Flash model the key lists |
| Any text job, no key (optional, tried last) | An open model on your machine via `LOCAL_LLM_URL`, e.g. llama.cpp + Qwen3.5-4B ([setup](docs/EVAL.md#llm-configurations)) |

Failover on 429 or error: Gemini → Mistral → Groq → local. Per-provider rate limiters keep the run inside free-tier limits. Every call's tokens are logged (`GET /api/usage`). On free tiers, one Sapini run costs **$0**. At paid list prices, a full first run is estimated at a few cents to tens of cents (see `/api/usage` after a run). Re-opening costs nothing.

If no LLM key is set, ClearCase still runs end to end in a clearly labeled **heuristic mode** (rule-based extraction and ranking), so the UI never pretends AI ran when it didn't.

## Run it

**With Docker** (one command, http://localhost:8000):

```bash
docker compose up --build
```

With no `.env`, this loads a fictional demo case (see [Synthetic case files](#synthetic-case-files)) and runs in
heuristic mode, so it works with no Clio account and no API keys. Set `CLIO_SOURCE=live` in `.env` to read Clio instead.

**Without Docker.** Requirements: Python 3.12, Node 24.

```bash
# 1. keys (optional): cp .env.example .env and fill in what you have
# 2. backend (exact, hash-locked versions; direct dependencies live in requirements.in)
cd backend
pip install --require-hashes -r requirements.txt
python -m uvicorn app.main:app --port 8000
# 3. frontend (dev)
cd ../frontend
npm install
npm run dev            # http://localhost:5173
```

Or build the frontend once (`npm run build`) and open http://localhost:8000; the backend serves `frontend/dist`.

**Clio connection.** Create a Clio developer app with redirect URI `http://localhost:8000/auth/clio/callback` and read access to Matters, Contacts, Notes, Communications, Tasks, Calendars, Activities, Documents, Custom Fields, Users and Practice Areas. Put `CLIO_CLIENT_ID` and `CLIO_CLIENT_SECRET` in `.env`, then open http://localhost:8000/auth/clio/login once. You can also paste a `CLIO_ACCESS_TOKEN` directly. Then press **Sync from Clio**.

The first sync OCRs about 520 scanned pages locally (roughly 5 to 10 s per page on a laptop CPU). That happens once: results are cached by file hash. To pre-warm the cache: `python scripts/ocr_documents.py`.

**Offline mirror (development only).** `CLIO_SOURCE=mirror` reads the organizers' `sapini-clio-data.json`, the exact bodies their setup app sends to Clio. The UI labels this "offline mirror, not live Clio".

**Fictional demo case.** `CLIO_SOURCE=fixture` reads a generated case from `backend/cases/<FIXTURE_CASE>/` (default `demo`)
instead of Clio. Its PDFs are rendered on first use. The UI labels this "fictional demo case".

Scripts: `python scripts/sync.py [--force]` (sync and build from the CLI), `python scripts/run_digest.py` (print the cached digest).

Tests and lint (the same checks CI runs on every push):

```bash
pip install --require-hashes -r backend/requirements-dev.txt
ruff check backend scripts
(cd backend && python -m pytest -q)        # read-only guard, waterfall math, verifier, signing, auth, X-Ray, case generator
(cd frontend && npm test && npm run typecheck)   # includes checking the server's signatures in browser code
```

## Synthetic case files

Real case files are confidential, so ClearCase is demonstrated and evaluated on generated ones. `backend/casegen`
writes 19 fictional personal-injury cases: one showcase case (`demo`) and three evaluation splits (`dev-01..06` for
tuning, `test-01..06` for reporting, `holdout-01..06` generated after the last rule change and scored once). Each case
is a Clio-shaped bundle (custom fields, contacts, notes, emails, calls, tasks, calendar, expenses) plus 10 to 16 PDFs. About a third of the pages are image-only scans or faxes that have to be OCR'd.

Each case deliberately contains some of 14 kinds of problems. Examples: a different date of loss in an adjuster's
email, a stale provider total, a lien with transposed digits, a denied prior injury that the old records contradict,
a provider who billed but sent no records, a recommended surgery that never happened, and a 6-month treatment gap.
`gold.json` records the right answer for every case: key facts with exact source quotes, money, the planted issues,
the stage, Q&A pairs and OCR ground truth. The app never reads it.

```bash
cd backend
python -m casegen build     # regenerate backend/cases/*/case.json and gold.json (deterministic)
python -m casegen render    # render the PDFs into backend/data/fixtures/
python -m casegen check     # validate, then run the no-LLM pipeline against the gold
```

All people, companies, places and amounts are invented. Phone numbers use the 555-01xx fiction range and emails
use reserved example domains. Details: [docs/SYNTHETIC_CASES.md](docs/SYNTHETIC_CASES.md).

## Evaluation

The full pipeline is scored against the gold answers of the generated cases. Rules are tuned on `dev`; `holdout`
was generated after the last change and scored once.

| Holdout, heuristic mode (no LLM), real OCR | Result |
|---|---|
| Explicitly stated planted issues found | 100% (28/28) |
| Unplanned findings | 0 |
| Key facts extracted with an exact source quote | 94% |
| Stage, incident date, every money figure | exact |
| Hardest issue: a denied prior injury that only an old faxed record contradicts | 1 of 3 cases (3 of 3 with perfect OCR) |

What the evaluation changed: stage accuracy 67% → 100% and lien accuracy 67% → 100% on test (rule fixes), and OCR
character error on office scans 2.2% → 0.1% (a misbehaving line-angle classifier turned off). CI re-runs the
evaluation on all 19 cases on every push and fails below the thresholds in `backend/evals/gates.json`. Method, full
table and known limits: [docs/EVAL.md](docs/EVAL.md).

Chat retrieval: hybrid search (word overlap fused with bge-small embeddings) puts the answer in the chat's context for
94% of paraphrased holdout questions, up from 88% with word overlap, while sending 26 items instead of 34. With no
model connected, chat still answers with the 3 best-matching verified facts, cited. Provider leakage: 1,760
adversarial prompts against 88 provider links, with a model that repeats everything it was shown, found no
privileged text on any link the attorney didn't explicitly confirm.

## Use it from an AI assistant (MCP)

ClearCase is also a [Model Context Protocol](https://modelcontextprotocol.io) server, so an AI assistant (Cursor, the MCP Inspector or
any other MCP client) can work on the case with the same verified, cited data as the dashboard. All seven
tools are read-only (annotated `readOnlyHint`); none syncs, saves, shares or signs anything.

| Tool | Returns |
|---|---|
| `case_overview` | matter, stage with its evidence, incident date, SOL, case value, coverage, specials, each provider's balance |
| `search_case` | the verified facts and X-Ray issues that best match a question (hybrid retrieval), each with its source |
| `ask_case` | a direct answer with numbered citations (the cited best-matching facts when no model is connected) |
| `list_issues` | contradictions, amount mismatches, missing evidence and timeline gaps, with the evidence for each |
| `case_timeline` | dated events in order, optionally between two dates |
| `read_source` | the text of a cited note, email or task, or one page of a document, to check a quote in context |
| `settlement_waterfall` | fee, costs, each lien in the saved payment order and the client's net for a gross amount |

Every result carries `source_type`, `source_id`, `page` and the exact `quote`. The tests read every citation the tools
return on the demo case back through `read_source` and check that the quoted words are there.

**Desktop clients** (stdio): add this to the client's MCP config (the `mcpServers` format most clients use, e.g.
Cursor's `.cursor/mcp.json`), then restart it:

```json
{
  "mcpServers": {
    "clearcase": {
      "command": "/absolute/path/to/your/venv/bin/python",
      "args": ["-m", "app.mcp_server"],
      "env": { "PYTHONPATH": "/absolute/path/to/ClearCase/backend" }
    }
  }
}
```

It reads the same `.env` and database as the app, so run a sync first (or set `CLIO_SOURCE=fixture` for the demo case).

**Over HTTP**: the running app serves `POST /mcp` (Streamable HTTP, stateless JSON). It needs the same sign-in as the
API (`Authorization: Bearer <session token>`); `MCP_PUBLIC=1` opens it without sign-in, and only takes effect while
the app serves the fictional demo case. Requests must name this server in `Host`, and in `Origin` when a browser
sends one (DNS-rebinding protection; add hostnames in `MCP_ALLOWED_HOSTS`). Each client gets 60 calls per minute. Try it with
`npx @modelcontextprotocol/inspector` and the URL `http://localhost:8000/mcp`. Tool calls appear on `/status` with
their latency.

## Status page, tracing and rate limits

- **`/#/status`** (public, no sign-in) shows whether the server is up, the build commit, the data source, the digest's
  age, which models are connected, the retrieval method, p50/p95 latency per API route, pipeline stage and model
  provider, rate-limit refusals and memory. Its JSON is `GET /api/health/details`. Nothing about the case is on it.
- **OpenTelemetry traces**: one span per API request (named by route template, never the URL, since links and
  tokens travel in paths), per pipeline stage, per OCR'd page, per model call (with token counts), per retrieval
  and per MCP tool call.
  Spans stay in memory for `/status`; `OTEL_TRACES_EXPORTER=otlp` and `OTEL_EXPORTER_OTLP_ENDPOINT=...` send them to
  any OTLP collector (Jaeger, Grafana Tempo...), `=console` prints them.
- **Rate limits** per client address, for the routes that spend model calls, CPU or password attempts: chat 10 per
  minute and 200 per day, voice 5 per minute and 60 per day, sync 3 per 10 minutes, sign-in and sign-up 10 per 5
  minutes, MCP 60 per minute and 2,000 per day. A refusal is HTTP 429 with `Retry-After`. Behind a proxy that appends the client address to
  `X-Forwarded-For`, set `TRUST_PROXY=1` (on by default on Render, so visitors don't share the proxy's limits).
  `RATE_LIMITS=0` turns them off.

Measured on the demo case (16 GB Apple M4, no model): a whole sync takes 1.1 s once OCR is cached; a chat question
7.7 ms median and 10.9 ms p95; opening the dashboard 4 ms.

## Host it (GitHub Pages + Hugging Face Space)

GitHub Pages serves only static files, so the frontend goes on Pages and the Python backend runs on a free
Hugging Face Space (Docker). The Space URL alone also works: it serves the full app.

1. **Backend:** `HF_TOKEN=hf_xxx python scripts/deploy_space.py`. This creates
   `<you>/clearcase` (public Space; code only, never `.env`, keys, the database or PDFs), sets the secrets from your
   `.env` plus your firm signing key and `HF_TOKEN`, and a **private** dataset `<you>/clearcase-state`
   that keeps the database across restarts. The first boot syncs from Clio by itself (about 15 minutes on Groq's free tier).
2. **Frontend:** push this repo to GitHub, then in the repo: Settings → Pages → Source: **GitHub Actions**, and
   Settings → Secrets and variables → Actions → Variables → `CLEARCASE_API_BASE` = the Space URL printed by step 1.
   The workflow `.github/workflows/pages.yml` publishes `frontend/` on every push to `main`.
3. Open `https://<github-user>.github.io/<repo>/`, create an account (email + new password) or sign in. Provider links
   look like `https://<github-user>.github.io/<repo>/#/p/<token>` and need no account.

**Accounts:** attorneys sign up with an email and a new password (`POST /api/signup`) and sign in later with the
same pair (`POST /api/login`). Passwords are stored only as salted scrypt hashes; sessions are random tokens whose
SHA-256 is kept in the `sessions` table. The browser keeps the token in `sessionStorage`, so closing the browser
signs you out; the server also expires sessions after 24 hours, and **Sign out** (`POST /api/logout`) deletes the
session at once. Every attorney route needs a session; provider links, the firm public key and the Clio OAuth callback
stay public. Sign-up is open to anyone with the URL. On hosts with a temporary disk, a new account is backed up to the
private dataset right away. `ACCOUNTS=0` turns the login screen off (local hacking only).

**Live provider links:** after every sync (and when the attorney saves or resets the settlement scenario) every live
link is refreshed: changed items are re-signed, items that no longer apply are withdrawn, and new items flow in
for categories the attorney already shared (status, what the firm needs, visits, the office's own bill). The provider
page checks for updates every 30 seconds and shows each change in its "Case movement" feed.

### The always-on demo

The public demo runs on free hosting, where the server sleeps after 15 idle minutes and takes about 30 seconds to wake.
So it has two halves:

- **Static demo (GitHub Pages).** `.github/workflows/pages.yml` builds the app with `VITE_STATIC_DEMO=1` and records
  every API answer it needs from the fictional case (`backend/app/static_demo.py`) into the site. It opens in a fraction
  of a second at any hour. Time travel, PDF highlights, the settlement waterfall, chat (word-overlap ranking over the
  verified facts, the same as the server's) and voice all work in the browser; saving and sharing say they need the live
  server. The site is re-recorded weekly so "days ago" stays true.
- **Live demo (the Docker image, e.g. a free Render web service).** The image builds the fictional case at build time
  (`python -m app.prebuilt`, including the OCR) and installs it on first start, so a cold server serves it at once
  and never runs OCR. `PUBLIC_DEMO=1` (honoured only with `CLIO_SOURCE=fixture`) adds one-click sign-in as a shared
  demo attorney, opens the MCP endpoint, and turns off rebuilds and provider emails. The static demo pings it in the
  background and offers **Go live** once it answers. `render.yaml` deploys it with no settings required (add
  `GROQ_API_KEY` for AI answers and server-side voice); then set the repository variable `CLEARCASE_API_BASE` to its URL.

Every push runs the static demo in a fresh Chrome against a public-demo server (`frontend/e2e/demo.mjs`, including a
spoken question through a fake microphone). `.github/workflows/health.yml` checks both halves every six hours from
outside (`scripts/check_deploy.py`), records how long the server took to wake, and opens an issue if either is down.

## Honest limits

- **This is signed selective disclosure, not zero-knowledge.** A provider can verify that each shared claim came from the firm unaltered (Ed25519) and was cut from a specific source (`source_hash`, so the firm can later reveal the source and anyone can check it). That gives the practical benefit of ZK sharing: verify a claim without seeing the file. It is not a ZK-SNARK. Range proofs (for example "coverage ≥ your bill") and Merkle inclusion proofs are on the roadmap.
- Fee %, lien reductions and payment order are not in the data, so they are adjustable assumptions. Provider bills may overlap with amounts already paid by no-fault or Medicaid; the waterfall lets the attorney untick lines.
- OCR on low-quality scans can miss text. When the exact quote cannot be located, the viewer opens the right page without a box and says so.
- See [NOTES_FOR_JUDGES.md](docs/hackathon/NOTES_FOR_JUDGES.md) and [DATA_NOTES.md](docs/hackathon/DATA_NOTES.md).

## Roadmap

- Range proofs ("coverage ≥ your bill") and Merkle inclusion proofs for provider claims, on top of today's signatures.
- More than one matter per deployment (today one, chosen by `CLIO_MATTER_QUERY`).
- Published evaluation rows for the hosted and local model configurations (the numbers above are heuristic mode).

## Where data lives

Clio is input only. Everything ClearCase stores lives in its own SQLite file (`clearcase.db`, gitignored): raw Clio responses with fetch timestamps, normalized sources, document pages, facts, digests, share links, signed claims, access log and change events. Downloaded documents and OCR results live in `backend/data/` (gitignored). The firm's signing key lives in `secrets/` (gitignored).

## Repo map

```
backend/app/        main.py (API), clio_client.py (GET-only), clio_auth.py, source.py (live + mirror),
                    ingest.py, documents.py (OCR + highlight locator), llm.py (routing, failover, cache),
                    digest.py (pipeline + cache), chat.py + embed.py (retrieval), waterfall.py, signing.py,
                    sharing.py, ratelimit.py, telemetry.py (OpenTelemetry), health.py (/status),
                    mcp_server.py (MCP tools, stdio + HTTP)
backend/evals/      evaluation runner, verifier benchmark, retrieval benchmark, leakage suite (docs/EVAL.md)
backend/app/agents/ extraction, verifier, kpi, stage, priority, timeline (+ injuries), share_policy, code_agents
backend/app/xray/   Case X-Ray: common, contradictions, gaps, evidence_quality (+ injury map), graph, stress_test, service, routes
backend/tests/      read-only guard, waterfall, verifier, signing, chat, X-Ray, accounts, tracing, MCP
frontend/src/       pages (Dashboard, ShareBuilder, ProviderPortal) and components (Snapshot, KpiCards,
                    Waterfall, Tracker, Timeline with time travel, Top10, Attention, ChangesFeed, Injuries,
                    Heatmap, DigDeep, SourceViewer with pdf.js highlight overlay, ProviderView)
frontend/e2e/       demo.mjs (the browser check CI runs on the demo)
scripts/            sync.py, run_digest.py, ocr_documents.py, deploy_space.py, check_deploy.py (outside health check)
```

## License

MIT. See [LICENSE](LICENSE).
