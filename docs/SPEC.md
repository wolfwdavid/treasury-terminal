# Build spec: TREASURY TERMINAL, a cash-and-risk agent you can trust
Agentic Finance Hack, Finance Ops track. Build window is 10:30 to 4:00 PM ET (official cutoff 4:30). This spec is final unless a checkpoint fails.

---

## 1. Pitch and 90-second demo

**One-line pitch:** An agent that forecasts every dollar of the next 13 weeks. It scores each open invoice with four independent models and spots customers whose payments are starting to slip before it shows in the averages. It then proposes moving idle cash into T-bills at live Treasury rates. Nothing moves until deterministic policy checks pass and a human approves, and every step is written to a hash-chained audit log.

**Demo script (the judge watches the screen; one presenter, one laptop)**

| t | Click or action | What the judge sees | What we say |
|---|---|---|---|
| 0:00 | Open `localhost:8000` | Boot screen ("SYNCING TREASURY FEEDS...") lists each source with a green tick: NY Fed, Treasury, FRED, ECB/Frankfurter, ledger. Then the dashboard loads. | "Live Treasury, Fed and ECB data. The invoice book is synthetic but calibrated, and we say so." |
| 0:10 | (no click) | Left rail: Operating Cash $14.2M, Runway 19 wks, **Idle Cash $6.1M**, Blended Yield 0.50%, plus FX gauges. Top ticker: SOFR 3.93, EFFR 3.89, 4W/13W/26W bills, EURUSD. | "We're earning 0.5% on $6M of cash we won't need." |
| 0:20 | Point at the center chart | 13-week cash forecast. The P50 line sits inside a P5–P95 band, the buffer line is dashed amber, and the 4 past weeks of actuals are overlaid. | "5,000 Monte Carlo paths with a shared shock, so customers pay late together." |
| 0:30 | Click the **Scoring Signals** tab, then the "Halcyon Retail" row | Per-invoice table: Logistic \| Bayesian (with CI bar) \| Survival \| Rules grade \| Ensemble \| confidence flag. The four models disagree on Halcyon, and it is flagged LOW CONFIDENCE → HUMAN. | "Four separate scoring methods. When they disagree, the agent escalates to a person instead of guessing." |
| 0:40 | Click the **Trend** sub-panel | Halcyon's days-late series with the CUSUM line crossing threshold **5 invoices before** its on-time rate visibly drops. Theil-Sen slope is +1.6 d/invoice. | "This is the trend model. It caught the slip early." |
| 0:50 | Point at **Since Last Run** in the right rail | Delta cards: ESCALATED Halcyon P(on-time) 0.71→0.38; IMPROVED Northwind; FX EURUSD −1.2%. | |
| 0:55 | Type in the agent box: "Invest all our idle cash" | Agent trace streams tool calls: `get_forecast`, `get_market_rates`, `propose_tbill_ladder(amount=6.1M)`. Proposal card turns **red: BLOCKED**, "breaches P5 buffer in wk 7; exceeds single-action limit $250k×…". | "Bold enough to act. But the policy engine is plain code outside the LLM, and it said no." |
| 1:10 | Agent auto-revises; card shows ladder: $1.8M 13W @4.18% CEY, $1.1M 8W, $0.9M 4W. Green ticks on each policy check. "+$21.4k vs operating account." | Click **Approve** (approver: "Treasurer"). The second approver is required above $250k, so click again as "CFO". | "Two-person rule. The agent can't approve its own proposals." |
| 1:20 | Click the **Audit** tab | Hash-chained log: prompt → tool calls → proposal → policy decision → approvals → simulated execution. A "CHAIN VERIFIED ✓" badge. | "Every step is tamper-evident. No real money moves; it executes against a simulated broker." |
| 1:28 | (end) | | "Safe enough to trust." |

Backup demo: a screen recording, `docs/demo.mp4`, made by 3:30.

---

## 2. Stack and repo layout

**Decision: one runtime, Python 3.12 via uv.** The modelling libraries (scikit-learn, lifelines, scipy, numpy) require Python. FastAPI serves the API, SSE and the static dashboard from one process.
- Front end: plain HTML/CSS/JS with **no build step**. Charts use **ECharts 5.5.1** from cdnjs (`https://cdnjs.cloudflare.com/ajax/libs/echarts/5.5.1/echarts.min.js`). Fonts come from Google Fonts.
- Node is not needed. Dropping it removes a toolchain and a CORS hop.

```
uv python pin 3.12
uv init --app .
uv add numpy pandas scipy scikit-learn lifelines fastapi "uvicorn[standard]" httpx sse-starlette python-dotenv google-genai anthropic pymongo
uv add --dev pytest
```

Run with `uv run uvicorn app.main:app --port 8000`. Precompute with `uv run python -m engine.pipeline`.

```
agentic_finance_hack/
  pyproject.toml  .python-version  .env.example  README.md  policy.json
  engine/
    contracts.py        # [LEAD, 10:45] column schemas, Snapshot TypedDicts, constants. Everyone imports; only lead edits.
    data/
      generator.py      # [M1] synthetic AR/AP ledger (seeded)
      market.py         # [M1] live fetchers + cache + snapshot fallback
      calibrate.py      # [M1, stretch] fit generator params to IBM AR sample
    scoring/
      features.py       # [M2] leakage-safe as-of features
      logistic.py       # [M2] A
      beta_binom.py     # [M2] B
      survival.py       # [M2] C (also exports time-to-pay model for M3)
      rules.py          # [M2] D
      ensemble.py       # [M2] blend + disagreement + metrics
    forecast/
      twcf.py           # [M3] deterministic 13-week forecast
      montecarlo.py     # [M3] MC bands, cash-at-risk
      variance.py       # [M3] backtest + timing/volume/FX waterfall
      ladder.py         # [M3] T-bill ladder recommender
      fx.py             # [M3] exposure, VaR, hedge
    trends/
      detect.py         # [M4] CUSUM, Theil-Sen, DSO/ADD, z-scores
      delta.py          # [M4] since-last-run diff + tiered alerts
    pipeline.py         # [LEAD] run_all(asof) -> Snapshot; writes out/snapshot.json + out/history/<ts>.json
  agent/
    llm.py              # [M5] provider adapters: gemini | anthropic | none
    tools.py            # [M5] tool registry (read-only + propose_*)
    policy.py           # [M5] deterministic policy engine
    audit.py            # [M5] hash-chained append-only log (JSONL, mirrored to Mongo if MONGODB_URI)
    loop.py             # [M5] agent loop + rule-based fallback
  app/
    main.py             # [M5] FastAPI: static, /api/*, /api/stream (SSE)
  web/
    index.html  styles.css  app.js  charts.js  panels/*.js   # [M6]
  data/
    raw/                # downloaded datasets (gitignored except snapshots)
    snapshots/market_snapshot.json   # [M1] committed offline fallback, captured ~11:30
  out/                  # pipeline outputs (gitignored)
  tests/
    test_data.py test_scoring.py test_forecast.py test_trends.py test_agent.py test_api.py
  docs/ demo.mp4 architecture.png
```

---

## 3. Data

### 3a. Live market data (all fetched server-side in `engine/data/market.py`)
| Key | URL | Use |
|---|---|---|
| `nyfed_all` | `https://markets.newyorkfed.org/api/rates/all/latest.json` | SOFR, EFFR, OBFR, SOFRAI 30/90-day averages |
| `nyfed_sofr30` | `https://markets.newyorkfed.org/api/rates/secured/sofr/last/30.json` | SOFR sparkline |
| `tbill_daily` | `https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2026/all?type=daily_treasury_bill_rates&field_tdr_date_value=2026&page&_format=csv` | 4/6/8/13/17/26/52-week bank discount + CEY. **Map columns by inspecting the header once; do not hardcode them blind.** |
| `tbill_xml` (fallback) | `https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_bill_rates&field_tdr_date_value_month=202612` | `ROUND_B1_YIELD_4WK_2` etc. |
| `auctions` | `https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query?sort=-auction_date&filter=security_type:eq:Bill&page[size]=20&fields=cusip,security_term,auction_date,issue_date,maturity_date,high_discnt_rate,high_investment_rate,bid_to_cover_ratio` | "Next auction" ticker; drop rows where the rate is `"null"` |
| `fred_hist` | `https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3,DTB4WK,DTB6,DFF` | 2-year history for rate trend sparklines (trim on our side) |
| `fx_latest` | `https://api.frankfurter.dev/v1/latest?base=USD&symbols=EUR,GBP,JPY,CAD,MXN` | spot |
| `fx_hist` | `https://api.frankfurter.dev/v1/2025-12-01..?base=USD&symbols=EUR,GBP,JPY,CAD,MXN` | 1-year daily returns → Σ, vol, VaR |

`market.py` API:
```python
def fetch_all(timeout=8.0) -> MarketData       # parallel httpx; per-source try/except
# MarketData = {"asof": str, "rates": {...}, "tbills": {"4w": {"bdr": f, "cey": f}, ...},
#               "fx_spot": {...}, "fx_hist": pd.DataFrame, "fred": pd.DataFrame,
#               "sources": [{"key","ok","stale","fetched_at","data_date"}]}
```
- Cache each response to `data/raw/<key>.json|csv`.
- If a fetch fails, use the cache, then `data/snapshots/market_snapshot.json`, and set `stale=True`.
- The `sources` list drives the boot screen and the "data freshness" guardrail.

### 3b. Ledger: synthetic, seeded and calibrated (`engine/data/generator.py`)
We use synthetic invoices because no clean public AR dataset has a known license. We tell judges this.

```python
def generate(seed=42, asof="2026-12-04", n_customers=40, months=24) -> Ledger
# Ledger = {"customers": DataFrame, "invoices": DataFrame, "payables": DataFrame, "opening_cash": float}
```
- **customers:** `customer_id, name, currency, terms_days, credit_limit, tenure_start, mu_late, sigma_late, dispute_rate, size_mu, size_sigma`. Use invented names: "Halcyon Retail", "Northwind Logistics", "Kaito Trading KK", etc.
- **invoices:** `invoice_id, customer_id, currency, amount, issue_date, due_date, paid_date (NaT=open), disputed, fx_rate_at_issue`. Target about 3,000–4,000 rows.
- **Distributions:**
  - Currency mix: USD 70%, EUR 15%, GBP 10%, JPY 5%.
  - Terms: Net 30/45/60.
  - Amount: lognormal(size_mu_c, size_sigma_c), with size_mu_c ~ N(ln 40k, 0.8).
  - mu_late ~ Gamma(k=2, θ=3) − 2.
  - days_late = max(−5, mu_c + sigma_c·ε + quarter_end_bump(+3 if due in last 5 days of quarter) + macro_shock(month)).
  - Disputed invoices get +15 days.
  - Billing is weekly with Poisson counts per customer.
- **Planted stories (seed-fixed; tests assert them):**
  1. Halcyon Retail drifts +0.6 days late per invoice from month 16.
  2. Northwind Logistics, a large customer, improves by −0.5 d/invoice from month 15.
  3. Kaito Trading KK (JPY) has sigma 3× the median.
  4. Two thin-history customers (fewer than 4 invoices) exercise Bayesian shrinkage.
- **payables:** `item_id, category(payroll|rent|saas|ap|tax|debt), currency, amount, due_date`.
  - Biweekly payroll $1.1M, rent $180k monthly.
  - AP invoices paid on their due date (about 20% EUR).
  - Quarterly estimated tax, monthly debt service.
- **Opening cash** is set so that idle cash is about $5–7M and the P5 path dips close to the buffer around week 7. This makes the blocked-proposal moment real.
- **Calibration, stretch (`calibrate.py`):**
  - Download IBM AR sample `https://www.kaggle.com/api/v1/datasets/download/hhenry/finance-factoring-ibm-late-payment-histories` (zip, into its own `data/raw/ibm/` directory).
  - Fit the empirical P(late) and days-late quantiles, then rescale the Gamma parameters to match.
  - Report "LR AUC on IBM sample = x" as an external sanity check.
  - If the download fails, keep the defaults. Nothing else depends on it.

---

## 4. Models

Everything is computed as of `ASOF = 2026-12-04`. Time-split holdout: invoices issued in the last 90 days.

### 4a. Features (`scoring/features.py`)
```python
def build_features(invoices, customers, asof_col="issue_date") -> DataFrame  # one row per invoice, only past-paid info
FEATURES = ["log_amount","amt_vs_cust_median","terms_days","tenure_days","n_prior","prior_ontime_rate_smoothed",
            "mean_days_late","std_days_late","ewma_days_late_a03","theilsen_slope_last8","utilization",
            "n_open_overdue","non_usd","disputed","due_in_qtr_end"]
label: ontime = paid_date <= due_date + GRACE (GRACE=3)
```
Leakage rule: customer aggregates use only invoices with `paid_date < row.issue_date`. Add a unit test for this.

### 4b. The four scorers
Each scorer implements the same interface:
```python
class Scorer(Protocol):
    name: str
    def fit(self, train: DataFrame) -> "Scorer": ...
    def predict(self, X: DataFrame) -> np.ndarray   # P(on-time) in (0,1)
```

| Model | Method | Explainability shown in UI |
|---|---|---|
| **A Logistic** | `StandardScaler` + `LogisticRegression(C=1.0)`. p = σ(β₀+Σβⱼxⱼ) | Top-3 coefficients as odds ratios per +1 SD |
| **B Beta-Binomial** | Portfolio prior by method of moments: k = m(1−m)/v − 1 (capped at 20), α₀ = mk, β₀ = (1−m)k. Recency weight w = 0.5^(age/180). α = α₀ + Σw·ontime, β = β₀ + Σw·(1−ontime). p = α/(α+β). CI = `beta.ppf([.05,.95],α,β)` | CI bar; shrinkage visible for thin-history customers |
| **C Survival** | lifelines `WeibullAFTFitter` on T = days from issue to pay; open invoices right-censored at age. S(t\|x) = exp(−(t/λ(x))^ρ). p = 1 − S(terms+grace\|x). For age a: P(paid by t \| unpaid at a) = 1 − S(t)/S(a) | exp(γⱼ) time ratios, e.g. "disputed ×1.8" |
| **D Rules** | Start at 100: −min(30, avg days late over 12m); −20 if any invoice >60d late; −15 disputed; −10 utilization >80%; −10 slope >+1; −5 if ≥2 overdue; +5 tenure >2y. Grades A≥85, B≥70, C≥55, D≥40, else E. Platt-scale points to p | Grade + which rules fired |

The survival module **also exports** the timing model that M3 uses:
```python
def time_to_pay_model(fitted) -> TTP
# TTP.sf(t: np.ndarray, X: DataFrame) -> np.ndarray[n_inv, len(t)]
# TTP.params(X) -> (lam: ndarray, rho: float)
```

### 4c. Ensemble (`ensemble.py`)
- logit(p_ens) = Σ wₘ·logit(pₘ), with wₘ ∝ 1/Brierₘ on the holdout.
- disagreement = std(logit pₘ).
- `low_confidence = disagreement > 0.75 or (beta_ci_hi − beta_ci_lo) > 0.4`.
- Metrics per model: AUC, Brier, and a 10-bin reliability curve.
```python
def score_open_book(ledger) -> (scores: DataFrame, metrics: dict, ttp: TTP)
# scores cols: invoice_id, customer_id, amount_usd, days_to_due, p_lr, p_beta, beta_lo, beta_hi, p_surv, rules_pts, grade, p_ens, disagreement, low_confidence
```

### 4d. 13-week forecast (`forecast/twcf.py`, `forecast/montecarlo.py`)
- Weeks run Monday to Sunday, w = 1..13 from ASOF.
- **Open AR receipts:** R_w = Σᵢ amtᵢ·fxᵢ·[F(e_w|aᵢ) − F(s_w|aᵢ)], where F(t|a) = 1 − S(t)/S(a). Invoices aged over 120 days are treated as bad debt and excluded.
- **Not-yet-issued billing:** the 12-week average run-rate, spread across later weeks with the portfolio time-to-pay curve.
- **Disbursements:** from the payables schedule.
- **Cash roll:** End_w = End_{w−1} + R_w − D_w.
- **Monte Carlo** (N = 5000, vectorized, seed 7):
  - Common shock z ~ N(0,1) per path, λᵢ·exp(0.15z).
  - Pay day by inverse CDF conditional on t > a: t = λ·(−ln(u·S(a)))^(1/ρ).
  - FX: GBM with historical vol.
  - New billing ~ N(rate, sd).
  - AP is deterministic.
- **Outputs:** P5/P50/P95 per week. Cash-at-risk = P5 of the minimum balance across the path.
- **Assert:** |MC P50 − deterministic| / deterministic < 3% for each week's ending cash.
```python
def forecast_13w(ledger, scores, ttp, market, asof, n_paths=5000) -> dict
# {"weeks":[{"week_start","receipts","disbursements","end_det","p5","p50","p95"}...], "cash_at_risk": f, "min_week": int}
```

### 4e. Trends and anomalies (`trends/detect.py`)
- **CUSUM per customer:** x_t = dl_t − μ₀, where μ₀ and σ₀ come from the first 12 months. S_t = max(0, S_{t−1} + x_t − 0.5σ₀). Alarm when S_t > 4σ₀. Return `first_alarm_invoice_idx`.
- **Theil-Sen:** `scipy.stats.theilslopes` over the last 8 invoices; alert when slope > +1 d/invoice.
- **DSO, weekly:** DSO = AR / sales over 90 days × 90. BPDSO = current AR / sales over 90 days × 90. ADD = DSO − BPDSO.
- **Rolling z-score** on DSO and weekly receipts over a 13-week window; flag when |z| > 2.
- **Market trend:** EWMA(span=20) and a 60-day Theil-Sen slope on DTB3 and EURUSD, giving a "rates drifting ↑/↓" chip.
```python
def detect_all(ledger, market) -> {"customers":[{customer_id, cusum:[...], alarm_idx, slope, status}], "dso":[...], "zflags":[...], "market_trends":{...}}
```

### 4f. Variance analysis (`forecast/variance.py`)
- Re-run the deterministic forecast as of T−4..T−1 weeks on the ledger truncated to that date. Compare against actual receipts and payments.
- Per category: variance, %, WAPE = Σ|A−F|/ΣA, bias = Σ(A−F)/ΣA.
- AR split, matched by invoice_id:
  - **timing** = forecast receipts that landed in another week.
  - **FX** = Σ foreign amount × (actual rate − forecast rate).
  - **volume** = the remainder.
- Waterfall order: forecast → timing → volume → FX → actual.
```python
def backtest(ledger, market, asof, lookback_weeks=4) -> {"weeks":[...], "by_category":[...], "waterfall":[{"label","value"}], "wape":f, "bias":f}
```

### 4g. T-bill ladder (`forecast/ladder.py`)
- Buffer B = max(policy.min_buffer_weeks × avg weekly outflow, |min(0, cash_at_risk)|).
- F_t = P5_t − B. L_k = min_{t≤k} F_t for k ∈ {13, 8, 4}.
- Allocate longest tenor first:
  - A13 = max(0, L13)
  - A8 = max(0, L8 − A13)
  - A4 = max(0, L4 − A13 − A8)
- Price per 100 face = 100(1 − d·days/360).
- Pickup = Σ A_k (CEY_k − r_dep)·days_k/365, with r_dep = policy.deposit_rate (0.50%). The MMF comparison uses EFFR.
```python
def recommend_ladder(fc, market, policy) -> {"legs":[{"tenor","amount","bdr","cey","price","maturity"}], "buffer":f, "pickup_usd":f, "p_need_before_maturity":f}
```
- **Assert:** P5_t − Σ(legs locked at t) ≥ B for all t.

### 4h. FX exposure (`forecast/fx.py`)
- E_c = Σ openAR_c·p_ens − Σ AP_c, converted to USD at spot.
- Covariance Σ of daily log returns over 1 year.
- Parametric VaR_{95,10d} = 1.645·√10·√(wᵀΣw). Also report the 99% figure.
- Proposed hedge = Σ amt·1[p_ens ≥ 0.8], capped at policy.max_hedge_ratio = 50%. Show VaR before and after.
```python
def fx_risk(scores, ledger, market, policy) -> {"exposure":[{ccy, usd, vol_ann}], "var95":f, "var99":f, "hedge":[{ccy, notional}], "var95_hedged":f}
```

### 4i. Collections priority
cost_of_carry = amount × (1 − p_ens) × E[days late] × (EFFR/365). Take the top 10, each with a "draft dunning email" action.

### 4j. Snapshot contract (`engine/contracts.py`): the only thing the UI and agent read
```python
Snapshot = {
  "asof": str, "generated_at": str, "version": str,           # version = sha1 of inputs
  "kpis": {"operating_cash","runway_weeks","idle_cash","blended_yield","cash_at_risk","dso","add"},
  "market": MarketData-sans-DataFrames + sparklines,
  "sources": [...],
  "forecast": ..., "variance": ..., "scores": [...], "model_metrics": {...},
  "trends": ..., "ladder": ..., "fx": ..., "collections": [...],
  "alerts": [{"tier":"FLASH|PRIORITY|ROUTINE","code","title","detail","evidence":{...}}],
  "delta": [{"kind","subject","from","to","tag":"ESCALATED|IMPROVED|NEW","severity"}]
}
```
At 10:45 the lead commits `out/snapshot.sample.json` with plausible hand-filled values, so M5 and M6 can start immediately.

**Alert tiers (`trends/delta.py`):**
- FLASH: P5 cash below buffer within 14 days.
- PRIORITY: an invoice ≥ $250k with p_ens < 0.5, or a CUSUM alarm.
- ROUTINE: idle cash ≥ $500k that is investable, or an FX move > 1% since the last run.

The delta compares the current snapshot with the newest file in `out/history/`.

---

## 5. Agent layer

### 5a. Provider (`agent/llm.py`)
The provider is chosen by one env var, `LLM_PROVIDER=gemini|anthropic|none`. Other settings: `LLM_MODEL` (optional override), `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`.
```python
class LLM(Protocol):
    def complete_json(self, system: str, messages: list[dict], schema: dict) -> dict: ...
```
- **gemini:** `from google import genai; client = genai.Client(api_key=...)`, then `client.models.generate_content(model=LLM_MODEL, contents=..., config=genai.types.GenerateContentConfig(system_instruction=system, response_mime_type="application/json", response_schema=schema))`.
  - `LLM_MODEL` is required: copy the current Flash model ID from AI Studio.
- **anthropic:** `anthropic.Anthropic().messages.create(model=LLM_MODEL or "claude-opus-5-5", max_tokens=4000, system=..., messages=..., output_config={"format": {"type":"json_schema","schema":schema}, "effort":"low"})`.
  - Do not send `temperature` or `thinking: disabled`; both return a 400.
  - Check `stop_reason == "refusal"` before parsing.
  - Optionally add the server-side fallback (`betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`) via `client.beta.messages.create`.
  - `LLM_MODEL=claude-fable-5-2` works if credits allow, but it is slower and costs 2× Opus. It is not needed for this demo.
- **none:** a rule-based planner, `loop.fallback_plan(user_text)`. It matches keywords (invest / ladder / collect / hedge / explain / why) to a fixed tool sequence and fills templated explanations from the snapshot. **The demo must fully work in this mode.**

**One loop for both providers.** We do not use provider-native function calling. Each turn the LLM returns:
```json
{"thought": "...", "action": {"tool": "<name>", "args": {...}} | null, "answer": "..." | null}
```
- At most 6 steps per request.
- Tool results are appended as user messages with role "tool_result".
- One code path runs both providers.

### 5b. Tools (`agent/tools.py`): read-only tools plus propose_* tools; **no execute tool exists for the agent**
| Tool | Args | Returns |
|---|---|---|
| `get_cash_position` | – | kpis |
| `get_forecast` | `weeks?` | forecast weeks + cash_at_risk |
| `get_market_rates` | – | tbills, SOFR/EFFR, FX spot, freshness |
| `get_invoice_scores` | `customer_id?`, `min_amount?`, `low_confidence_only?` | rows (max 25) |
| `get_trends` | `customer_id?` | CUSUM/slope/DSO |
| `get_variance` | – | waterfall + WAPE/bias |
| `get_fx_risk` | – | exposure, VaR, hedge |
| `propose_tbill_ladder` | `amount?` (default = recommender output), `tenors?` | Proposal (status from policy) |
| `propose_collection` | `invoice_ids[]` | Proposal + drafted email text |
| `propose_fx_hedge` | `ccy`, `notional` | Proposal |

`Proposal = {id, kind, params, rationale, evidence_refs, policy:{passed:bool, checks:[{name, ok, detail}]}, status: BLOCKED|PENDING_APPROVAL, approvals_required:int, created_by:"agent"}`

### 5c. Guardrails (`agent/policy.py`, `policy.json`)
`policy.json` is shown in the UI:
```json
{"max_single_action_usd":250000,"two_approver_above_usd":250000,"daily_agent_limit_usd":5000000,
 "min_buffer_weeks":2,"allowed_instruments":["TBILL_4W","TBILL_8W","TBILL_13W","MMF","DEPOSIT"],
 "max_tenor_weeks":13,"max_hedge_ratio":0.5,"max_low_conf_ar_share":0.20,"max_data_staleness_days":3,
 "deposit_rate":0.005,"dry_run":true}
```
`validate(proposal, snapshot, policy) -> checks[]`. These are pure functions; no LLM is involved.
- Instrument is allowlisted and tenor ≤ 13 weeks.
- P5 path minus locked amounts stays ≥ buffer for every week.
- Daily total stays ≤ the daily limit.
- Low-confidence AR share stays ≤ 20%. Otherwise the result is "recommend only".
- Market data is fresh, i.e. `stale=False` and age ≤ policy. Otherwise the result is "recommend only".
- Hedge ≤ 50% of exposure.
- Amount above `two_approver_above_usd` requires 2 distinct approvers.

> Fix before build: the demo script in §1 expects a $6.1M "invest all" to be BLOCKED for exceeding the single-action limit, yet in a ladder each leg is above $250k. **Decision:** `max_single_action_usd` applies per leg and is set to **$2,000,000**. `two_approver_above_usd` stays at **$250,000**. The block in the demo comes from the **buffer check**, which is the more convincing reason anyway.

**Approval:** `POST /api/proposals/{id}/approve {approver}`.
- Rejected if the approver is `"agent"` or if the same approver approves twice.
- At the required count, status becomes EXECUTED_SIMULATED and a row is written to `out/sim_ledger.jsonl`.

**Audit (`agent/audit.py`):** append-only JSONL at `out/audit.jsonl`.
- Entry: `{seq, ts, actor, type(prompt|tool_call|tool_result|proposal|policy|approval|execution), payload, prev_hash, hash}`, where `hash = sha256(prev_hash + canonical_json(entry_without_hash))`.
- `verify() -> (ok, first_bad_seq)`.
- If `MONGODB_URI` is set, also `insert_one` into `treasury.audit_log`. Mongo failures are logged but never block.

**Kill switch:** `POST /api/kill` sets proposals to read-only. The UI shows a red banner.

### 5d. HTTP API (`app/main.py`)
| Route | Purpose |
|---|---|
| `GET /` | static `web/` |
| `GET /api/snapshot` | latest Snapshot |
| `POST /api/recompute` | runs pipeline, then SSE `snapshot` event |
| `GET /api/stream` | SSE events: `snapshot`, `agent_step`, `proposal`, `audit`, `tick` (market every 60s from cache) |
| `POST /api/agent` `{message}` | runs loop; streams `agent_step` over SSE; returns final answer + proposal ids |
| `GET /api/proposals`, `POST /api/proposals/{id}/approve|reject` | HITL |
| `GET /api/audit`, `GET /api/audit/verify` | audit view + chain check |
| `GET /api/policy` | policy.json |
| `POST /api/kill` | kill switch |

On startup the server loads `out/snapshot.json`, or runs the pipeline if the file is missing.

---

## 6. UI (`web/`)

Inspired by a dense OSINT-terminal look. We copy no code, names or wording. Our own wordmark is **"TREASURY TERMINAL"**, styled with a gold accent.

**Tokens (`:root`)**
```css
--bg:#05070b; --panel:rgba(10,14,20,.85); --glass:rgba(16,22,30,.6);
--border:rgba(245,196,81,.12); --border-bright:rgba(245,196,81,.35);
--text:#eef2f0; --dim:#7c8a86; --accent:#f5c451 /*gold*/; --accent2:#44ccff /*cyan*/;
--up:#69f0ae; --down:#ff5f63; --warn:#ffb84c; --purple:#b388ff;
--mono:'IBM Plex Mono',monospace; --sans:'Space Grotesk',sans-serif;
```
- Fonts: Google Fonts IBM Plex Mono 400/500/600 and Space Grotesk 500/700.
- Body 10–11px mono. Labels uppercase 9px with letter-spacing .14em. Big numbers 18–22px.
- Border radius 2px. Panels use `backdrop-filter: blur(8px)` and a faint grid background.
- Live dot uses a `pulse` keyframe. A LITE toggle, stored in localStorage inside try/catch, disables blur, the scanline and the marquee.

**Layout:** `grid-template-columns: 240px 1fr 340px`. At ≤1100px the right rail is 300px; at ≤760px everything stacks in one column.
- **Topbar:** wordmark, "● LIVE" plus data as-of date, ET clock, source freshness pills, `LLM: gemini/anthropic/rules`, LITE toggle, KILL button.
- **Ticker (marquee):** SOFR, EFFR, 4W/8W/13W/26W CEY, EURUSD, USDJPY, GBPUSD, plus recent events (payment received, invoice overdue).
- **Left rail:**
  1. Cash KPIs: Operating Cash, Runway, Idle Cash, Blended Yield, Cash-at-Risk, DSO/ADD.
  2. Risk Gauges: liquidity coverage, FX VaR95, AR concentration (top-5 share), low-confidence AR share. Horizontal meters with amber and red thresholds.
  3. Rates + FX: compact grouped tickers with sparklines.
- **Center (tabs):**
  1. **Forecast:** ECharts line for P50, band area P5–P95, dashed buffer line, the last 4 weeks of actuals as dots, bars for receipts and disbursements.
  2. **Scoring Signals:** sortable table with columns LR | Bayes (CI bar) | Survival | Rules (grade chip) | Ensemble | flag. Row click opens a drawer with the customer's CUSUM chart, Theil-Sen line and coefficient explanations. Below the table: model metrics (AUC/Brier per model) and a reliability plot.
  3. **Variance:** waterfall plus a WAPE/bias table.
  4. **FX Risk:** exposure bars per currency, VaR before and after hedge.
  5. **Audit:** log table with a "CHAIN VERIFIED" badge.
- **Right rail:**
  1. Agent console: input box plus a streaming step trace.
  2. Recommended Actions: proposal cards with confidence, cited evidence, policy checklist (✓/✗), projected buffer, and Approve/Reject with an approver dropdown (Treasurer, CFO).
  3. Since Last Run: delta cards tagged ESCALATED/IMPROVED.
  4. Alerts with FLASH/PRIORITY/ROUTINE chips.
- **Boot screen:** about 1.5 seconds, listing sources with ticks from `snapshot.sources`.

---

## 7. Work breakdown: parallel modules

**Rule:** module owners only touch their own folders. `engine/contracts.py`, `engine/pipeline.py` and `out/snapshot.sample.json` belong to the LEAD. Use the same seed everywhere (42).

**LEAD, 10:30–10:50 (blocking, kept short):**
- uv init, dependencies, folder skeleton.
- `contracts.py`, `policy.json`, `snapshot.sample.json`.
- `pipeline.py` calling stub functions that return sample shapes.
- `app/main.py` serving `/api/snapshot` from the sample file.
- Commit, then fan out.

| Module | Owner scope | Inputs | Output interface | Acceptance tests |
|---|---|---|---|---|
| **M1 Data** | `engine/data/*`, `data/snapshots/` | none | `generate()`, `fetch_all()` (§3) | `test_data.py`: (1) 3,000–4,000 invoices, all 4 currencies within ±3% of the target mix; (2) generation is deterministic for seed 42 (hash equal); (3) Halcyon mean days-late in months 19–24 exceeds months 1–12 by ≥ 6; (4) open invoices = paid_date NaT, none issued after ASOF; (5) `fetch_all()` with network patched to fail returns the snapshot with all `stale=True`; (6) live run produces tbills 4w/13w/26w with 0 < cey < 15 |
| **M2 Scoring** | `engine/scoring/*` | Ledger | `score_open_book()`, `TTP` | `test_scoring.py`: leakage test (shuffling future rows leaves past-row features unchanged); every model has AUC > 0.65 on the holdout; ensemble Brier ≤ min single + 0.005; a thin-history customer's Beta CI width > 0.3; Halcyon's open invoices have p_ens < portfolio median; TTP.sf is monotone non-increasing |
| **M3 Forecast & Risk** | `engine/forecast/*` | Ledger, scores, TTP, MarketData, policy | `forecast_13w`, `backtest`, `recommend_ladder`, `fx_risk` | `test_forecast.py`: MC P50 within 3% of deterministic; P5 ≤ P50 ≤ P95 every week; ladder never breaches buffer (assert across 3 seeds); ladder pickup > 0 when CEY > deposit rate; variance waterfall sums to actual within $1; VaR99 > VaR95 > 0; hedged VaR < unhedged. **Until M2 lands, use a stub TTP:** per-customer Weibull with ρ = 1.5 and λ from empirical mean days-to-pay. |
| **M4 Trends & Alerts** | `engine/trends/*` | Ledger, MarketData, two Snapshots | `detect_all`, `diff(prev, cur)`, `tier_alerts(snapshot)` | `test_trends.py`: CUSUM alarms on Halcyon at an invoice index ≥ 4 before the 6-invoice rolling on-time rate drops below 50%; no alarm on ≥ 90% of the stable customers; Northwind slope < 0; delta between two seeds' snapshots yields ESCALATED/IMPROVED tags; tiering rules produce exactly the expected tier on hand-built fixtures |
| **M5 Agent/API** | `agent/*`, `app/*` | Snapshot (sample first), policy.json | routes in §5d | `test_agent.py`: "invest all idle cash" with `LLM_PROVIDER=none` gives a BLOCKED proposal with a failing buffer check; the revised ladder passes; approve by "agent" → 403; one approver on > $250k stays PENDING, the second gives EXECUTED_SIMULATED; tampering with one audit line makes `verify()` false at that seq; stale market leads to "recommend only". `test_api.py`: TestClient hits every route with 200, and the SSE stream emits `snapshot` within 2s. Gemini and Anthropic adapters are smoke-tested behind `@pytest.mark.live` (skipped with no key). |
| **M6 UI** | `web/*` | `/api/snapshot` (sample), SSE | the pages in §6 | Manual checklist plus a Playwright screenshot at 1440px and 390px: no console errors; every panel renders from the sample snapshot; no horizontal scroll at 390px; LITE toggle persists; approve button moves a card to EXECUTED via SSE without reload; renders correctly with `sources` all stale (badge shows STALE) |
| **M7 Story** (human) | `README.md`, `docs/` | everything | submission | README covers setup in 3 commands, architecture diagram, "data is synthetic, market data is live" disclosure and the sponsor list; 90s video recorded; demo rehearsed twice under 95s |

Integration is owned by the LEAD and happens only at checkpoints: wire the real functions into `pipeline.py` behind the same signatures.

---

## 8. Timeline (ET)

| Time | Checkpoint |
|---|---|
| 10:30–10:50 | LEAD skeleton committed; modules fan out. Ask at the 11:00 kickoff: credit provider (GCP/AWS), Monk demo org, Gemini model ID. |
| 11:30 | M1 generator + `market_snapshot.json` committed (unblocks M2/M3/M4 on real data). M6 shell renders from the sample. |
| **12:30** | **CP1:** pipeline runs end to end with real M1, M2 (A, B, D at minimum) and M3 deterministic forecast; `out/snapshot.json` is real; UI shows KPIs, forecast and scores; M5 runs the rule-based agent and policy engine; all M1 tests green. |
| 1:30 | Lunch in shifts. Survival model and MC landed. Gemini key wired. |
| **2:00** | **CP2:** all 4 scorers + ensemble, MC bands, ladder, FX VaR, CUSUM/delta, approval flow and audit chain working in the UI; the demo script runs click by click with `LLM_PROVIDER=none` **and** with gemini. |
| 2:00–3:15 | Polish: variance waterfall, drawer charts, boot screen, ticker. Optional: MongoDB audit mirror, IBM calibration. Rehearse. |
| **3:15** | **FEATURE FREEZE.** Bug fixes only. `pytest` all green. Fresh market snapshot captured. Tag `v1`. |
| 3:15–3:45 | Record the 90s video, screenshots, README, architecture diagram, submission text. |
| **3:45** | **Submission package complete:** repo link, video, description, sponsor tech used (Gemini, MongoDB if done). |
| **4:00** | **Submitted.** (Official cutoff 4:30.) |

**Cut order if behind:**
1. IBM calibration
2. MongoDB mirror
3. Variance split (keep the totals)
4. FX hedge (keep VaR)
5. Survival (MC uses the stub Weibull; remove "Survival" from the table)

**Never cut:** generator stories, LR + Beta + Rules + ensemble, 13-week MC, ladder + policy BLOCK + two-approver flow + audit chain, rule-based fallback.

---

## 9. Top risks and fallbacks

| Risk | Fallback |
|---|---|
| Venue Wi-Fi or a market API is down during the demo | Every fetch falls back to cache, then to `market_snapshot.json`; the UI shows STALE pills; the policy engine downgrades to "recommend only". That itself demonstrates a guardrail. Run with a snapshot captured at 3:15. |
| No LLM key or quota at demo time | `LLM_PROVIDER=none` is fully demoable (rule-based planner with templated rationale). Gemini is set as the default once the key arrives; Anthropic is the alternative. |
| lifelines or scipy wheel problems | Python pinned to 3.12. If lifelines still fails, use the stub Weibull fitted by scipy `weibull_min.fit` on paid invoices per customer, and mark censoring as a known limitation. |
| Planted stories don't show (CUSUM fails to fire early) | Tests in M1/M4 catch this at CP1; tune drift and seed, not the detector. |
| MC too slow | Vectorize over (paths × invoices) with ~600 open invoices, which is about 3M draws in under 1s. Otherwise drop to 2,000 paths. |
| Judges question synthetic data | Say it upfront: live market data, synthetic ledger calibrated to typical AR distributions, planted scenarios for reproducibility, and the scorers are dataset-agnostic (any AR export fits the `invoices` schema). Frame it as "a treasury layer on top of an AR system like Monk", not as a Monk competitor. |
| Treasury CSV header differs from what we assume | M1 maps columns by header search, with the XML endpoint as fallback, then the snapshot. |
| AGPL contamination from the reference site | No code copied; own wordmark, panel names, palette (gold, not mint). Write this in the README. |
| Merge conflicts across agents | Strict folder ownership; only the LEAD edits contracts and pipeline; integrate only at checkpoints. |
| Demo overruns 90s | Pre-load the browser tab; the agent prompt sits ready in the clipboard; the backup video is cued. |

**Answers to the open user questions (for the lead to relay):**
- **Credits for Fable:** depends on which provider the organizers give credits through (ask at kickoff).
  - AWS Activate-style credits can cover Claude on Bedrock.
  - Google Cloud free-trial credits cannot cover partner models such as Claude.
  - Fable (`claude-fable-5-2`) works in our adapter by setting `LLM_MODEL`, but it is the most expensive model and unnecessary for this app. Its runtime role is explanation and proposal drafting, which Gemini Flash or the default Claude Opus 5.5 handle well.
- **crucix.live as reference:** yes, for visual patterns only. It is AGPL-3.0, so we copy no code, names or wording.

---

I did not check the current Gemini model ID, the exact column headers in the Treasury bill-rate CSV, or whether lifelines installs cleanly on this machine. All three are handled by checkpoint tests and fallbacks above. Two numbers in my plan need confirming before build: the generator's default distribution parameters (so planted Halcyon/Northwind stories reproduce with seed 42) and the policy-limit fix in §5c, which drives the BLOCKED demo moment.