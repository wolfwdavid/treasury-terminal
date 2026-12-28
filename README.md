# Treasury Terminal

Treasury for **Prime Cut Provisions**, a regional meat retailer (6 butcher shops plus a wholesale arm selling to restaurants, hotels and caterers). The app is an agent that forecasts every dollar of the next 13 weeks:

- **Cash in:** retail POS sales from the stores, forecast daily with day-of-week, holiday and seasonal effects, with card sales landing T+1/T+2. Plus wholesale receivables, where each open invoice is scored by four independent models and customers whose payments start to slip are caught before the averages show it.
- **Cash out:** meat vendor invoices, mostly Net 45, some Net 30 and 2/10 Net 45. They arrive from the ERP or on paper, and vendors are paid **only on Tuesday and Thursday payment runs**, never after the due date and never on a bank holiday. Payroll, rent, utilities, tax and debt are also included.
- **Paper invoices:** **Gemma 4 vision reads photos of paper invoices locally**, so vendor data never leaves the building. A **three-way match** (invoice vs PO vs signed warehouse/driver receipt, plus a duplicate check) puts short shipments, price overcharges, unsigned receipts and double-keyed invoices **on hold** before they reach a payment run.
- **Early-pay discounts:** the agent compares the annualized return of each discount with the live 13-week T-bill. Taking 2/10 Net 45 earns about 21% annualized against roughly 4%, so it takes them.
- **Idle cash:** the agent proposes moving it into T-bills at live Treasury rates, with guardrails. Nothing moves until deterministic policy checks pass and a human approves, and every step is written to a hash-chained audit log. The LLM proposes; plain code decides.

## Setup (3 commands)

```bash
uv sync
uv run python -m engine.pipeline            # live market data + models -> out/snapshot.json (~6 s)
uv run uvicorn app.main:app --port 8000     # open http://localhost:8000
```

Agent model, picked with `LLM_PROVIDER`:
- `ollama` (default): Gemma 4 (`gemma4:e4b`) running locally. Pull it with `ollama pull gemma4:e4b`.
- `gemini`: needs `GEMINI_API_KEY`.
- `anthropic`: needs `ANTHROPIC_API_KEY`.
- `none`: a deterministic rule-based planner that needs no model and no network.

Override the model with `LLM_MODEL`. `LLM_MODE` picks how the model is used:
- `hybrid` (default): the deterministic planner runs the tools and policy checks, then one LLM call writes the explanation. Every $ figure in it must match a tool result, or the planner's own answer is shown instead. About 13 s per question on local Gemma 4.
- `agentic`: the LLM drives the whole tool loop (up to 6 steps; slower, ~75 s locally).

With Ollama, `OLLAMA_KEEP_ALIVE` (default `30m`) keeps the model loaded, and the app pre-loads it on startup.
The topbar badge shows provider and mode, e.g. `GEMMA 4 · LOCAL · HYBRID`.

**Auth (required for approvals, kill, reset, recompute):** set these in `.env` or the environment before starting the server.
- `TT_APPROVER_TOKENS=Treasurer:<token>,CFO:<token>`: one distinct random token per approver (`openssl rand -hex 32`). Approve and reject need `Authorization: Bearer <token>`; the approver's name comes from the token, not from the request body, so two approvals need two different tokens.
- `TT_ADMIN_TOKEN=<token>`: needed for `POST /api/kill`, `/api/reset` and `/api/recompute`.
- Unset means those routes answer 503. The UI asks for a token the first time it is needed and keeps it in `sessionStorage` for that tab only.
- `TT_DEMO_INSECURE_NO_AUTH=1` turns auth off for a demo on your own machine (the server logs a warning at startup). Anyone who can reach the port can then approve under any name, so never use it on a shared or public host.

**Demo reset:** the RESET DEMO button (click twice) or `POST /api/reset` (admin token) clears proposals, the sim ledger and the kill switch, and archives the audit log so a new chain starts.

Run the tests with `uv run pytest -q`.

## Architecture

```
engine/                      precompute (pure Python, numpy/pandas/scipy/sklearn)
  data/generator.py          synthetic ledger (seed 42): POS sales, wholesale AR, meat vendor invoices, payables
  ap/                        Tue/Thu payment calendar (Fed holidays), three-way match + duplicates, AP schedule,
                             early-pay discount vs hurdle, run-rate projection of purchases not yet invoiced
  intake/                    paper invoice -> Gemma 4 vision extraction (local Ollama) + validation; sample renderer
  data/market.py             live NY Fed / Treasury / FRED / Frankfurter; cached fallback + staleness by data date
  scoring/                   4 invoice scorers + ensemble, per-customer Weibull time-to-pay model
  forecast/                  13-week cash forecast (deterministic + 5,000-path Monte Carlo), POS sales model, T-bill ladder,
                             variance backtest, FX exposure/VaR, collections priority
  quality/                   data-quality checklist (core + industry packs), dq_score, gating, benchmark
  trends/                    CUSUM drift, Theil-Sen slopes, DSO/BPDSO/ADD z-scores, tiered alerts, since-last-run delta
  pipeline.py                run_all(): everything above -> out/snapshot.json (+ prior snapshot as of ASOF-7d)
agent/                       LLM loop (tool calls over the snapshot), policy engine, proposals, audit chain
app/main.py                  FastAPI: REST + SSE stream, serves web/; app/intake_routes.py: POST /api/intake/upload
web/                         single-page terminal UI (plain HTML/CSS/JS, ECharts from CDN, no build step)
```

The snapshot is the only thing the UI and the agent read. The agent has read tools and `propose_*` tools; it has no tool that executes anything. Approvals happen over HTTP from a human approver identified by a bearer token. Executions are simulated and appended to `out/sim_ledger.jsonl`.

## Data disclosure

- **Live market data:** NY Fed (SOFR, EFFR, OBFR), US Treasury daily bill rates, FRED (T-bill and Fed funds history), and ECB reference rates via Frankfurter (FX spot and 1-year history). If a fetch fails, the app uses the last cached or saved snapshot. A source counts as stale based on how old its data date is, not on whether the fetch failed.
- **Synthetic ledger:** "Prime Cut Provisions" is an invented company. The ledger covers 24 months: 6 stores with about 4,400 store-days of POS sales, 40 wholesale accounts with about 3,500 invoices, 10 meat vendors with about 5,000 invoices (about 15% on paper), plus payroll, rent, utilities, tax and debt schedules. It contains planted scenarios:
  - Halcyon Hospitality Group drifts from paying early to paying late.
  - Northwind Catering improves.
  - Kaito Foods KK is a JPY customer with high variance.
  - Four open vendor invoices fail the three-way match and go on hold: a short shipment (460 lb received vs 500 billed), a 6% price overcharge, a $157k receipt with no warehouse signature, and an invoice keyed twice (ERP plus a paper copy).
  - Two customers have a thin history.
  - Large January tax, loan and bonus outflows set up a buffer squeeze.

  No real company data is used.

## Models

| Area | Method |
|---|---|
| Invoice scoring | Logistic regression (odds-ratio explanations), Beta-Binomial with recency weighting (90% credible interval), points-based rules scorecard (Platt-scaled, A-E grade), per-customer Weibull survival (penalised MLE, shrunk to the portfolio) |
| Ensemble | Logit blend weighted by 1/Brier on a time-split holdout; model disagreement flags low-confidence invoices for a human |
| Retail sales | Least squares on log daily sales: day-of-week, holiday and pre-holiday flags, annual Fourier terms and trend. Bands come from a 7-day block bootstrap of residuals. Sales convert to cash using the card share and settlement lag measured from the data. Backtest MAPE is shown next to a seasonal-naive baseline. Per-store YoY z-score plus CUSUM flags slipping stores |
| Vendor AP | Open invoices are paid on the latest Tue/Thu bank day on or before the due date (the discount deadline when the discount beats max(deposit, 13w T-bill)). Held invoices are excluded from cash out. Purchases not yet invoiced are projected at each vendor's 8-week run rate and paid on the same rule |
| Cash forecast | 13-week receipts: wholesale AR from survival-conditional pay times plus a billing run-rate, and retail POS receipt paths. Monte Carlo has 5,000 paths with a common late-payment shock calibrated from history, gamma-distributed billing noise and correlated FX GBM. Outputs P5/P50/P95 and cash-at-risk |
| Investing | T-bill ladder sized from the per-week P5 path minus the buffer, longest tenor first; act/360 rates converted to a 365 basis for pickup |
| Trends | Per-customer CUSUM on market-adjusted days late (h = 5σ), Theil-Sen slopes, rolling on-time rate, DSO/BPDSO/ADD z-scores |
| Risk | Net FX exposure (open AR vs AP due within 60 days; a 13-week view is also reported) with parametric 10-day VaR (95/99) from 1-year covariance; variance backtest (forecast made as of ASOF−28d vs actuals, WAPE, bias, waterfall) |
| Doubtful AR | Empirical aging curve, P(paid in next 30d \| unpaid at d days past due), caps overdue P(paid 30d); > 60 days past due is doubtful, forecast recovers it at a constant hazard instead of week 1, collections escalates it to credit hold |
| Collections | Carry cost = amount × (1 − p) × E[days late \| late] × EFFR/360 |

## Data quality

Better predictions start with data you can measure. `engine/quality/` runs a declarative checklist (45 checks) over every
dataset the models and controls read. The product is industry-generic; Prime Cut Provisions (a meat retailer) is only the
demo customer.

- **Generic core (43 checks, any company):** AR invoices, customers, vendors, vendor invoices (AP), POS / sales, payables,
  cash history and market data. Examples: required fields, both receiving signatures, lines sum to the total, billed unit
  price within 2% of the PO contract price (`AP-K5`, catches the planted `HBP-24751` PRICE_VARIANCE), duplicates across
  ERP and paper, FK to the masters, bank-change fraud hold (`AP-I3`), robust z-scores on invoice size / store-day sales /
  cash moves.
- **Industry packs (optional):** `policy.json` `"industry_packs": ["meat"]`. The `meat` pack holds the USDA cutout price
  band (`AP-A2`) and the ±3% catch-weight tolerance (`AP-K1`). A disabled pack's checks report `n/a` with reason
  "pack disabled"; the snapshot lists `quality.packs = [{name, enabled, n_checks}]`.

**Frameworks.** Every check carries `frameworks: [{name, ref}]`, tagged only where the framework applies:

| Framework | Tagged on | Why |
|---|---|---|
| DAMA-DMBOK2 | every check (its dimension; plausibility = Reasonability) | the dimension the check measures |
| ISO/IEC 25012 | every check except uniqueness (no 25012 characteristic): Completeness, Accuracy (syntactic = validity, semantic = accuracy), Consistency (incl. referential integrity), Currentness, Credibility (plausibility) | inherent data-quality characteristic |
| BCBS 239 | non-plausibility checks whose data feed the cash forecast, variance, T-bill ladder or FX VaR: P3 Accuracy & Integrity, P4 Completeness, P5 Timeliness | risk / liquidity numbers the treasurer acts on |
| SOX / IPE | completeness/validity/accuracy/consistency/uniqueness/integrity checks on vendor invoices, vendors, payables, cash history | completeness & accuracy of data used in a financial control (payments, AP, cash reconciliation) |
| SR 11-7 | checks whose `used_by` includes a statistical model (AR scorers, survival, cash forecast, sales model, FX VaR) | data quality of model inputs |

The per-check mapping is in `docs/DATA_QUALITY.md`.

**Scoring.** Like industry scorecards: a check's score is its pass rate. Dimension, dataset and overall scores are the
severity-weighted mean (critical 3, major 2, minor 1) of pass rate x 100, so one bad record in 5,013 costs a fraction of a
point instead of failing the dimension. Grades: A ≥ 95, B ≥ 90, C ≥ 80, D ≥ 70, else F. Each check still gets a
pass / warn / fail status against its threshold (critical 100%, major 99%, minor 95%), and critical failures are surfaced
separately (`overall.n_failed_critical`), so a near-perfect score never hides a held payment.

**Gating** is dataset-aware. Each record gets `dq_score = 1 − Σ failed-check weights` (critical 0.6, major 0.25, minor 0.1).
- Record-level datasets (invoices, vendor invoices, ...): a critical failure excludes the record from model training and
  HOLDs its payment (merged with the three-way-match holds, each invoice counted once); `dq_score < 0.8` keeps it with
  `sample_weight = dq_score`.
- Aggregated time series (POS daily sales): critical, flagged and missing store-days are IMPUTED with the store's
  same-weekday median (`score.impute_series`). Record weights do not survive a daily SUM.
- Bank-change fraud control: one demo vendor (V07) changed its bank details 3 days before the as-of date. `AP-I3` holds its
  open invoices with "vendor bank details changed 3 days ago — verify by phone before paying"; the Thursday payment run
  still proposes, without them.
- Policy: `data_quality` is a soft check. A ladder or payment run is RECOMMEND_ONLY when the overall score is below
  `min_dq_score` (80) or a critical check fails in a dataset the proposal depends on.
- Paper intake runs the same AP checks on each uploaded invoice and returns its `dq_score`.

**Benchmark** (`uv run python -m engine.quality.bench`) injects realistic ERP errors (x10 decimal slips, lb/kg mix-ups,
paper re-keys, FK typos, swapped dates), retrains with and without the actual gating policy and scores on clean holdout
data. At 20% injected errors, gating moves AR on-time AUC 0.648 -> 0.670 and POS forecast MAPE 7.6% -> 2.8% (flagged
store-days imputed; down-weighting them instead gives 16.9%); the checklist catches 89% of corrupted records. Ask the
agent "How good is our data?".

## Guardrails

- A deterministic policy engine (`agent/policy.py`) checks every proposal: allowlisted instruments, max tenor, per-action cap, **buffer on the P5 path**, daily agent limit, data freshness and the low-confidence AR share.
- Vendor payment runs: the run date must be a Tuesday or Thursday bank day, and an invoice on hold can never be included. The run's week must keep P5 at or above the buffer. A run never auto-executes, and one above $250k needs two approvers.
- Tiered autonomy:
  - Hard-check failure: BLOCKED.
  - Soft-check failure: RECOMMEND_ONLY.
  - At or below the auto-execute limit: simulated auto-execution.
  - Above $250k: Treasurer + CFO approval.
- The agent cannot approve its own proposals, and the same approver cannot approve twice.
- A kill switch makes everything read-only.
- Audit log: a SHA-256 hash chain covering prompts, tool calls, proposals, policy decisions, approvals and executions, verified at `/api/audit/verify`.
- Dry run only: no real money moves.
- All figures in the UI come from the snapshot; none are hard-coded.

## Chinatown counter assistant (demo)

A phone page for a fictional flower shop. Start the server, open `http://localhost:8000/counter.html` (or use the **COUNTER (CHINATOWN DEMO)** link in the top bar), then press **RESET DEMO**. The API is under `/api/counter` (`state`, `reset`, `events`, `events/{id}/review`, `events/{id}/correct`, `opening_cash`, `ask`).

- **Staged and synthetic:** the shop is marked SYNTHETIC DEMO SHOP, and every counter event is a scripted clip marked STAGED. Nothing records live audio. The MIC button uses the browser's own speech recognition only to type a question. All money is simulated, and events are saved in `out/counter_events.json`.
- **Money:** every figure is calculated in Python. Price inquiries never count as sales. An unknown amount stays unknown and is never added as $0. The walkthrough works out to $500 + $20 − $400 − $150 = −$30, and the unclear sale is left out with an explanation. If opening cash is removed, the assistant asks for it.
- **Languages:** Cantonese (`yue`, Traditional, voice `zh-HK`), Mandarin (`cmn`, Simplified, `zh-CN`) and English (`en-US`). Answers come from fixed templates, so they work with `LLM_PROVIDER=none`. Rewording them with the local LLM is opt-in (`COUNTER_LLM_PHRASE=1`), because in testing Gemma 4 E4B sometimes put the right dollar figures in the wrong places.
- **Tested:** over HTTP, with questions in Cantonese, Mandarin, English and one mixed question ("Can I afford 150蚊 order before rent?"), and in headless Chrome at 390×844 and 1440×900. Speech recognition and voices have not been tested on a real phone.

## Sponsor tech

- **Gemma 4 by Google DeepMind**, running locally through Ollama, is the default agent model and also reads paper invoice photos (`gemma4:e4b` vision). Ledger and vendor data never leave the machine.
- **Gemini API** is supported as a hosted provider (`LLM_PROVIDER=gemini`).

## UI credit

The UI is original work. Its dense dark-terminal look was inspired by an open-source OSINT dashboard, but no code, names or wording were copied.
