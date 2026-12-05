# Treasury Terminal

An agent that forecasts every dollar of the next 13 weeks. It scores each open invoice with four independent models and catches customers whose payments start to slip before the averages show it. It then proposes moving idle cash into T-bills at live Treasury rates. Nothing moves until deterministic policy checks pass and a human approves, and every step is written to a hash-chained audit log. The LLM proposes; plain code decides.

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

**Demo reset:** the RESET DEMO button (click twice) or `POST /api/reset` clears proposals, the sim ledger and the kill switch, and archives the audit log so a new chain starts.

Run the tests with `uv run pytest -q`.

## Architecture

```
engine/                      precompute (pure Python, numpy/pandas/scipy/sklearn)
  data/generator.py          synthetic AR/AP ledger with planted scenarios (seed 42)
  data/market.py             live NY Fed / Treasury / FRED / Frankfurter; cached fallback + staleness by data date
  scoring/                   4 invoice scorers + ensemble, per-customer Weibull time-to-pay model
  forecast/                  13-week cash forecast (deterministic + 5,000-path Monte Carlo), T-bill ladder,
                             variance backtest, FX exposure/VaR, collections priority
  trends/                    CUSUM drift, Theil-Sen slopes, DSO/BPDSO/ADD z-scores, tiered alerts, since-last-run delta
  pipeline.py                run_all(): everything above -> out/snapshot.json (+ prior snapshot as of ASOF-7d)
agent/                       LLM loop (tool calls over the snapshot), policy engine, proposals, audit chain
app/main.py                  FastAPI: REST + SSE stream, serves web/
web/                         single-page terminal UI (plain HTML/CSS/JS, ECharts from CDN, no build step)
```

The snapshot is the only thing the UI and the agent read. The agent has read tools and `propose_*` tools; it has no tool that executes anything. Approvals happen over HTTP from a named human approver. Executions are simulated and appended to `out/sim_ledger.jsonl`.

## Data disclosure

- **Live market data:** NY Fed (SOFR, EFFR, OBFR), US Treasury daily bill rates, FRED (T-bill and Fed funds history), and ECB reference rates via Frankfurter (FX spot and 1-year history). If a fetch fails, the app uses the last cached or saved snapshot. A source counts as stale based on how old its data date is, not on whether the fetch failed.
- **Synthetic ledger:** 40 customers, about 3,500 invoices over 24 months, plus AP, payroll, tax and debt schedules. It contains planted scenarios:
  - Halcyon Retail drifts from paying early to paying late.
  - Northwind Logistics improves.
  - Kaito Trading is a JPY customer with high variance.
  - Two customers have a thin history.
  - Large January tax, loan and bonus outflows set up a buffer squeeze.

  No real company data is used.

## Models

| Area | Method |
|---|---|
| Invoice scoring | Logistic regression (odds-ratio explanations), Beta-Binomial with recency weighting (90% credible interval), points-based rules scorecard (Platt-scaled, A-E grade), per-customer Weibull survival (penalised MLE, shrunk to the portfolio) |
| Ensemble | Logit blend weighted by 1/Brier on a time-split holdout; model disagreement flags low-confidence invoices for a human |
| Cash forecast | 13-week receipts from survival-conditional pay times plus a billing run-rate. Monte Carlo has 5,000 paths with a common late-payment shock calibrated from history, gamma-distributed billing noise and correlated FX GBM. Outputs P5/P50/P95 and cash-at-risk |
| Investing | T-bill ladder sized from the per-week P5 path minus the buffer, longest tenor first; act/360 rates converted to a 365 basis for pickup |
| Trends | Per-customer CUSUM on market-adjusted days late (h = 5σ), Theil-Sen slopes, rolling on-time rate, DSO/BPDSO/ADD z-scores |
| Risk | Net FX exposure (open AR vs AP due within 60 days; a 13-week view is also reported) with parametric 10-day VaR (95/99) from 1-year covariance; variance backtest (forecast made as of ASOF−28d vs actuals, WAPE, bias, waterfall) |
| Doubtful AR | Empirical aging curve, P(paid in next 30d \| unpaid at d days past due), caps overdue P(paid 30d); > 60 days past due is doubtful, forecast recovers it at a constant hazard instead of week 1, collections escalates it to credit hold |
| Collections | Carry cost = amount × (1 − p) × E[days late \| late] × EFFR/360 |

## Guardrails

- A deterministic policy engine (`agent/policy.py`) checks every proposal: allowlisted instruments, max tenor, per-action cap, **buffer on the P5 path**, daily agent limit, data freshness and the low-confidence AR share.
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

## Sponsor tech

- **Gemma 4 by Google DeepMind**, running locally through Ollama, is the default agent model. Ledger data never leaves the machine.
- **Gemini API** is supported as a hosted provider (`LLM_PROVIDER=gemini`).

## UI credit

The UI is original work. Its dense dark-terminal look was inspired by an open-source OSINT dashboard, but no code, names or wording were copied.
