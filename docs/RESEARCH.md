## reference
## What it is
- **Crucix** calls itself "Your own intelligence terminal. 27 sources. One command. Zero cloud." It is a self-hosted OSINT dashboard. crucix.live is the public demo.
- **Repo:** https://github.com/calesthio/Crucix
  - JavaScript, about 12,280 stars, last push 2026-05-20.
  - One fork exists: https://github.com/allengaller/Crucix
- **Sweep cycle (every 15 min):**
  1. Query all sources in parallel.
  2. Turn the results into dashboard data.
  3. Compute the change from the last sweep (`lib/delta/engine.mjs`).
  4. Optionally generate LLM "trade ideas".
  5. Run tiered alert evaluation.
  6. Push to browsers over SSE, and optionally to Telegram/Discord bots.
- **Data sources:** `apis/sources/*.mjs`. Several are relevant to us, and most need no key:
  - `fred.mjs` (FRED rates and macro data)
  - `treasury.mjs` (US Treasury fiscal data)
  - `yfinance.mjs` (Yahoo Finance prices, no key)
  - `bls.mjs`, `eia.mjs`, `gscpi.mjs` (NY Fed supply chain pressure index)
  - `ofac.mjs` and `opensanctions.mjs` (useful for counterparty risk)
- **LLM layer** (`lib/llm/`): adapters for Anthropic, OpenAI, Gemini, OpenRouter, Mistral, Grok, MiniMax, Ollama and Codex. A rule-based fallback takes over when no LLM is set up, which is the "safe enough to trust" story the hackathon theme asks for.

## Tech stack (from the live HTML and repo tree)
- **Server:** Node 22+ ESM, Express (its only server dependency). `server.mjs` serves `dashboard/public/jarvis.html`, a single self-contained HTML file that `dashboard/inject.mjs` fills with data. Updates are pushed over SSE.
- **Front-end libraries loaded on the live page:**
  - gsap 3.12.5 (cdnjs)
  - d3 v7 and topojson v3 (flat map)
  - three 0.160.0 and globe.gl 2.33.0 (unpkg)
  - Google Analytics
- **Front-end framework:** none. It is plain JS with template literals, plus an i18n `t()` helper (`locales/en.json`, `fr.json`).

## License: can we fork or reuse it?
- The license is **AGPL-3.0**: the LICENSE file says "GNU AFFERO GENERAL PUBLIC LICENSE Version 3", and the GitHub API reports spdx `AGPL-3.0`. One news article calls it MIT; that is wrong.
- Forking or copying code is legal, but our whole derived app then becomes AGPL. We would have to release our full source under AGPL to anyone who uses it over a network, and keep their copyright notices.
- For a hackathon demo, that is acceptable only if we are happy to open-source our project under AGPL.
- **Recommendation:** do not copy code. Reimplement the visual patterns, since look-and-feel and layout ideas are not covered by copyright. Design tokens such as hex values are just facts and are fine to use, though we should shift the palette so it doesn't look like a clone.
- Do not use the Crucix name or logo, the "Jarvis" or "Signal Core" panel names, or their wording.

## Visual style (pulled from the live page's CSS)
**Color tokens on `:root`:**

| Token | Value | Role |
|---|---|---|
| `--bg` | `#020408` | near-black blue page background |
| `--panel` | `rgba(6,14,22,0.82)` | translucent panels |
| `--glass` | `rgba(10,20,32,0.55)` | overlays |
| `--border` | `rgba(100,240,200,0.12)` | hairline borders |
| `--border-bright` | `rgba(100,240,200,0.3)` | hover/active borders |
| `--text` | `#e8f4f0` | main text |
| `--dim` | `#6a8a82` | labels |
| `--accent` | `#64f0c8` | mint/teal, the main accent |
| `--accent2` | `#44ccff` | cyan |
| `--warn` | `#ffb84c` | amber |
| `--danger` | `#ff5f63` | red |

- **Secondary data colors:** `#69f0ae` (up/green), `#4dd0e1`, `#81d4fa`, `#b388ff`/`#ce93d8` (purple series), `#ffe082`/`#ffd54f` (yellow), `#c8d8d2`/`#b0bec5` (muted text).
- **Typography:**
  - `--mono: 'IBM Plex Mono'` covers almost everything (about 52 uses).
  - `--sans: 'Space Grotesk'` is used only for headings and the wordmark.
  - Both load from Google Fonts in weights 300–700.
- **Density:** very high.
  - Body text is 8–11px; 10px is the most common size, then 9px and 11px.
  - Labels are uppercase with letter-spacing of 0.08–0.2em.
  - Big numbers are only 14–24px.
  - Border-radius is close to zero (1–2px), with 50% for status dots. The look is sharp and "terminal".
- **Layout:**
  - A `topbar` with wordmark, status ("TERMINAL ACTIVE"), clock, region filters and a VISUALS FULL/LITE toggle.
  - A main `.grid` of `240px 1fr 340px` (320px at narrower widths): a left rail, the globe or map in the center, and a right rail.
  - Inner grids include `repeat(4,1fr)` metric rows, `repeat(2,1fr)` and `auto-fill minmax(130px,1fr)` source tiles.
- **Effects:**
  - Panels use backdrop blur.
  - Radial and grid background overlays, plus a `#scanline` overlay.
  - Keyframe animations: `@keyframes pulse` (live dots) and `@keyframes dash` (animated arc dashes).
  - A scrolling marquee news ticker, and a boot or "Initializing" loading screen.
  - LITE mode switches the effects off and turns the marquees into static lists. The setting is remembered in localStorage.
- **Panels on the live page:** Sensor Grid, Nuclear Watch, Risk Gauges, Space Watch, Live News Ticker, Macro + Markets (sub-groups INDEXES / ENERGY + METALS / CRYPTO), Leverageable Ideas, Cross-Source Signals, Signal Core, Sweep Delta, OSINT Stream. There is also a "Signal Guide" modal ("signals are interpretation guides, not conclusions; corroborate across layers").
- **Globe:**
  - Globe.gl with atmosphere glow, a star field and auto-rotation.
  - 9 marker types and animated arcs between hubs.
  - Region filter buttons rotate the globe; there is a flat d3 map toggle and +/- zoom controls.

## Which patterns to borrow for a treasury command center
1. **Three-column HUD layout.** Use `grid-template-columns: 240px 1fr 340px` and collapse to one column on phones.
   - Left rail: cash position KPIs (operating cash, days of runway, idle cash, blended yield) and FX exposure gauges.
   - Center: a 13-week cash-flow forecast chart with a confidence band, actual vs forecast and a variance overlay. Optionally a globe or map of FX exposure by currency or entity, with arcs for payment flows (AR from customers to us, AP from us to vendors).
   - Right rail: the agent's action feed and recommendations.
2. **"Risk Gauges" becomes treasury risk gauges.** Liquidity coverage, FX VaR by currency, how concentrated AR is among a few customers, and the DSO trend. Use the same small labelled meters with amber and red thresholds.
3. **"Macro + Markets" becomes "Rates + FX".** Live T-bill yields for 4w, 13w and 26w (FRED series DTB4WK, DTB3, DTB6), SOFR, the Fed funds rate, and spot rates for EURUSD, GBPUSD, USDJPY, USDMXN. Use their tight grouped-ticker layout. The same free sources apply: FRED, the Treasury fiscal data API, and Yahoo Finance.
4. **"Sweep Delta" becomes "Since last run".** Show what changed: forecast variance, invoices whose payment probability dropped, newly overdue invoices, and FX moves past a threshold, tagged ESCALATED or IMPROVED with severity. This is the most valuable pattern to borrow, because it gives users trend awareness.
5. **Tiered alerts (FLASH / PRIORITY / ROUTINE).** Use them for agent actions too, for example: FLASH = liquidity shortfall in under 14 days; PRIORITY = a high-value invoice whose on-time probability is below 50%; ROUTINE = $X of idle cash that could go into a 4-week T-bill.
6. **"Leverageable Ideas" becomes "Recommended Actions".** Each card has a confidence score, the data it cites, and Approve / Reject buttons. This human approval step is what makes the agent "safe enough to trust".
7. **Rule-based fallback when there is no LLM.** We have no keys yet, so deterministic scoring runs first and the LLM only explains it. That fits a demo without API keys.
8. **"Cross-Source Signals" becomes "Scoring Signals".** Show our different scoring methods side by side per customer: payment-history logistic score, days-late trend, an RFM-style score and macro stress (credit spreads). Each tile shows which signals agree with each other.
9. **Bottom marquee ticker.** Scroll real events: payment received, invoice past due, rate moves, FX moves.
10. **Live updates and loading.** Push updates over SSE from a small Node/Express server, add a pulsing green "LIVE" dot, and show a short boot screen while data loads.
11. **Visual tokens.** Reuse the dense mono typography: IBM Plex Mono for numbers and Space Grotesk for headings are both free fonts, with 9–11px uppercase tracked labels and 1–2px radii. Keep a near-black background, but **pick our own accent** so it doesn't look like a clone. For example, a gold or amber primary (`#f5c451`) with a cyan secondary, keeping green `#69f0ae` for up and red `#ff5f63` for down.
12. **LITE toggle.** It is cheap to add and keeps the demo laptop smooth.

## Sources
- https://www.crucix.live/
- https://github.com/calesthio/Crucix
- https://raw.githubusercontent.com/calesthio/Crucix/master/README.md
- https://raw.githubusercontent.com/calesthio/Crucix/master/LICENSE
- https://dev.to/repairxpert/crucix-an-open-osint-dashboard-aggregating-27-real-time-data-sources-1jo2

Local copies of the README, LICENSE, live HTML and repo tree are in C:\Users\Mkaru\AppData\Local\Temp\claude\7bb0f0b4b42e9dc5\8135e09d-15b3-4ee0-8e1a-c393732c1018\scratchpad\crucix\

## What I did not check
- I did not open the screenshots (docs/dashboard.png and others) or run the app locally.
- Panel order in the grid is inferred from the source code, not seen in a rendered page.

## data
## Ranked data sources (all tested live on 2026-12-05 with curl, CORS checked by sending an `Origin` header)

"CORS: yes" means the server returned `Access-Control-Allow-Origin`, so the browser can call it directly. "No" means call it through our backend.

### A. Treasury yields and T-bill rates
| # | Source | Endpoint | Status | CORS | Sample fields |
|---|---|---|---|---|---|
| 1 | **US Treasury Fiscal Data: T-bill auctions** | `https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query?sort=-auction_date&filter=security_type:eq:Bill&page[size]=20&fields=cusip,security_term,auction_date,issue_date,maturity_date,high_discnt_rate,high_investment_rate,bid_to_cover_ratio` | 200 JSON | yes (`*`) | `cusip, security_term ("6-Week"), auction_date, maturity_date, high_investment_rate, bid_to_cover_ratio`. Upcoming auctions that have been announced come back first with rates set to "null", so filter those out. |
| 2 | **Fiscal Data: average interest rates** | `.../v2/accounting/od/avg_interest_rates?sort=-record_date&page[size]=20` | 200 JSON | yes | `record_date 2026-11-30, security_desc "Treasury Bills", avg_interest_rate_amt "4.101"` (monthly) |
| 3 | **Treasury.gov daily par yield curve, CSV** | `https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2026/all?type=daily_treasury_yield_curve&field_tdr_date_value=2026&page&_format=csv` | 200 CSV | **no** | `Date,1 Mo,1.5 Month,2 Mo,3 Mo,4 Mo,6 Mo,1 Yr,...,30 Yr`. Latest row 12/03/2026: 1M 4.29, 3M 4.34, 6M 4.52, 10Y 5.08. Use `type=daily_treasury_bill_rates` for T-bills. |
| 4 | **Treasury.gov T-bill rates, XML** | `https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_bill_rates&field_tdr_date_value_month=202612` | 200 XML (OData Atom) | **no** | `INDEX_DATE, ROUND_B1_CLOSE_4WK_2 4.13, ROUND_B1_YIELD_4WK_2 4.20, ..._13WK_2 4.32, ..._26WK_2 4.53` |
| 5 | **FRED without a key** | `https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3` (comma-separated ids work: `id=DTB3,DGS10,DEXUSEU`) | 200 CSV | **no** | `observation_date,DTB3`. Returns the full history (about 300KB) back to 1954. `cosd=` did not filter the multi-series call, so trim it on our side. Good for training the trend model. |
| x | FRED JSON API | `api.stlouisfed.org/fred/series/observations` | **400 "api_key is not set"** | - | Needs a free key (instant signup). Skip it and use #5. |

### B. FX spot and history
| # | Source | Endpoint | Status | CORS | Sample |
|---|---|---|---|---|---|
| 1 | **Frankfurter (ECB reference rates)** | `https://api.frankfurter.dev/v1/latest?base=USD&symbols=EUR,GBP,JPY,CNY,MXN` | 200 JSON | yes (`*`) | `{"base":"USD","date":"2026-12-04","rates":{"EUR":0.92584,"GBP":0.77227,"JPY":161.05,"CNY":6.6706,"MXN":19.8037}}` |
| 1b | Frankfurter time series | `https://api.frankfurter.dev/v1/2026-06-01..?base=USD&symbols=EUR,JPY` | 200 JSON | yes | `rates: {"2026-10-30":{"EUR":0.89509,"JPY":157.25}, ...}` (daily, good for FX volatility and value-at-risk) |
| note | The old `api.frankfurter.app` domain returns a **301 redirect** to `api.frankfurter.dev/v1`. Use the new domain so the browser never has to follow the redirect. |
| 2 | **ECB data API (official backup)** | `https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A?lastNObservations=30&format=csvdata` | 200 CSV | yes | `TIME_PERIOD 2026-12-03, OBS_VALUE 1.0827` (USD per EUR) |
| 3 | open.er-api.com | `https://open.er-api.com/v6/latest/USD` | 200 JSON | yes | `result, time_last_update_utc, rates{...}`. Updates daily, covers about 160 currencies, no history. Use it for currencies the ECB does not publish. |
| 4 | FRED `DEXUSEU`, `DEXJPUS`, ... via fredgraph.csv | see A5 | 200 | no | Long daily history |

Rate limits: the Frankfurter, ECB and Fiscal Data docs publish no hard limits for normal use. Cache responses for each demo session anyway.

### C. Money-market and deposit benchmark rates
| # | Source | Endpoint | Status | CORS | Sample |
|---|---|---|---|---|---|
| 1 | **NY Fed: SOFR** | `https://markets.newyorkfed.org/api/rates/secured/sofr/last/30.json` | 200 JSON | yes (echoes the Origin) | `refRates[{effectiveDate "2026-12-03", type "SOFR", percentRate 3.93, percentPercentile1/25/75/99, volumeInBillions 3298}]` |
| 2 | **NY Fed: EFFR (Fed funds)** | `https://markets.newyorkfed.org/api/rates/unsecured/effr/last/30.json` | 200 JSON | yes | `percentRate 3.89, targetRateFrom 3.75, targetRateTo 4.00` |
| 3 | **NY Fed: all latest** | `https://markets.newyorkfed.org/api/rates/all/latest.json` | 200 JSON | yes | One call returns SOFR, EFFR, OBFR, TGCR, BGCR and SOFRAI (`average30day 3.93536, average90day 3.88915, index 1.2698`) |

For the "idle cash yield" story: compare deposit (EFFR/SOFR, about 3.9%) with 4-week to 26-week T-bills (4.20-4.53% from A4). That spread, multiplied by the forecast idle cash and the investable horizon, gives the "extra yield $" KPI.

### D. Invoice, AR and payment datasets (direct download, no login)
| # | Dataset | Direct URL | Status | CORS | Shape and fields |
|---|---|---|---|---|---|
| 1 | **IBM Watson AR late-payment sample (`WA_Fn-UseC_-Accounts-Receivable.csv`)** | `https://www.kaggle.com/api/v1/datasets/download/hhenry/finance-factoring-ibm-late-payment-histories` | 302 redirect, then 200 zip (58KB, **no Kaggle login needed**) | yes (both hops) | 2,466 invoices. `countryCode,customerID,PaperlessDate,invoiceNumber,InvoiceDate,DueDate,InvoiceAmount,Disputed,SettledDate,PaperlessBill,DaysToSettle,DaysLate`. Synthetic, but has a clean on-time/late label, so it is the best fit for the P(on-time) scoring model. It is a zip, so unzip on the backend or ahead of time. |
| 2 | **HighRadius B2B invoices (real corporate AR extract, 50k rows)** | `https://raw.githubusercontent.com/SkywalkerHub/Payment-Date-Prediction/5758490d89867c68cff428658e43c91d57004d92/Dataset.csv` (7.9MB). Mirrors: `https://raw.githubusercontent.com/Lavanya-2702/invoice-payment-forecasting/1873cf1eeee530ae92b93d2665ab79644b60356f/dataset_project.csv`, `https://raw.githubusercontent.com/19nixon19/Highradius_internship/main/Project/Dataset.csv` | 200 CSV | yes | 50,000 rows. `business_code,cust_number,name_customer ("WAL-MAR corp"),clear_date,posting_date,due_in_date,invoice_currency (USD/CAD),total_open_amount,cust_payment_terms,invoice_id,isOpen`. The most realistic option: real customer names, payment terms and multiple currencies, which also feeds FX exposure. Rows with `isOpen=1` serve as the open AR book to forecast. License unknown (intern extract). |
| 3 | **Kaggle AR and payment delay analysis** | `https://www.kaggle.com/api/v1/datasets/download/sonalisingh1411/accounts-receivable-and-payment-delay-analysis` | 200 zip (491KB, no login) | yes | 45,839 rows. `Cust_Num,Payment_Method_description,Amount,Region,Payment_Term,Days_Overdue_Delay,Delay_Bins,Doc_Date,Net_Due_Date,Clearing_date,No_of_orders_by_customer,DelayFlag,...` |
| 4 | **LA City Controller checkbook (real, live, current invoices and payments)** | `https://controllerdata.lacity.org/resource/pggv-e4fn.json?$limit=1000` (Socrata, supports `$where`) | 200 JSON | yes | `vendor_name, inv_num, inv_date 2026-10-20, transaction_date 2026-11-17, dollar_amount, payment_method EFT, payment_status PAID, department_name`. This is accounts payable, not AR: useful for real outflow timing and live "invoice to payment lag". Socrata without an app token is throttled under heavy use, which is fine for a demo. |

## Recommended stack for the demo
- **Live market panel (calls straight from the browser):** NY Fed `rates/all/latest.json`, Frankfurter `/v1/latest` plus the time series, and Fiscal Data `auctions_query`.
- **Backend (Node or uv Python, no CORS):** the treasury.gov yield-curve CSV and fredgraph.csv (DTB3, DGS1MO, SOFR, DEXUSEU history for the trend model). Download the IBM zip and the HighRadius CSV once at startup and cache them as local files so the demo still works if the network fails.
- **Scoring models:** (1) P(on-time) per invoice, logistic or gradient-boosted, trained on IBM `DaysLate>0` and HighRadius `clear_date - due_in_date`; (2) customer risk score from late-payment history, dispute rate and amount; (3) FX exposure score (the share of open AR in CAD/EUR times the 30-day volatility from Frankfurter); (4) yield-opportunity score (the T-bill vs EFFR spread times forecast idle cash). Trend detection: rolling z-score or a simple linear/EWMA forecast on the FRED/Treasury series and the DSO series.

I did not check written rate limits or license terms. The HighRadius and IBM data have no clear license, so call them sample data in the pitch. The Kaggle public-download URLs worked without a login today but are not a documented guarantee, so cache them locally before the demo. I did not answer the user's separate questions about Fable credits or crucix.live.

## models
# Forecasting and scoring plan for the treasury agent

## 0. What I checked live today (2026-12-05)
- **FRED, keyless CSV:** `https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3&cosd=2026-11-01` returns the 3-month T-bill rate (4.22 on 12/03). The same pattern should work for `DFF` (fed funds), which is a sensible operating-cash rate to compare against. I did not test that one.
- **US Treasury daily T-bill rates (CSV):** `https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2026/all?type=daily_treasury_bill_rates&field_tdr_date_value=2026&page&_format=csv`. It covers 4, 6, 8, 13, 17, 26 and 52 weeks, with both bank discount and coupon-equivalent rates (13-week CEY was 4.18 on 12/03).
- **FX, keyless:** `https://api.frankfurter.dev/v1/latest?base=USD&symbols=EUR,GBP,JPY` (the old api.frankfurter.app now returns a 301). History: `https://api.frankfurter.dev/v1/2025-12-01..?base=USD&symbols=EUR,GBP,JPY`.
- **Environment:** uv 0.12.6 and Python 3.14.7. Run `uv python pin 3.12` so lifelines and scikit-learn install from prebuilt wheels without trouble.
- The working directory currently holds only `tasks/`.

## 1. Stack decision
**Python engine plus a TypeScript dashboard.** Set it up with `uv init engine && uv add numpy pandas scipy scikit-learn lifelines fastapi uvicorn httpx`. statsmodels is optional.

Why:
- scikit-learn gives logistic regression with calibration and metrics in about 10 lines.
- lifelines' `WeibullAFTFitter` handles censored time-to-pay data. Building that in TypeScript would mean writing your own maximum-likelihood fit, roughly an hour of risk, and judges trust a known library more.
- scipy covers `beta.ppf`, `theilslopes` and `norm.ppf`.

Shape of the engine:
- `engine/run.py` builds everything into `out/*.json`.
- `engine/api.py`, a FastAPI app, has two endpoints: `/recompute` and `/act` (proposes the ladder and waits for approval).
- The Node/Vite dashboard reads the JSON.
- If the team must stay in one language, only the Beta-Binomial, rules score, Monte Carlo and ladder are easy in TypeScript. Precompute the other models anyway.

## 2. Data: as real as possible
- **Live:** T-bill rates, fed funds and FX, as listed above.
- **Invoices:** a generated ledger.
  - About 40 customers, 24 months of history, 3,000 to 4,000 invoices.
  - Currencies: USD 70%, EUR 15%, GBP 10%, JPY 5%.
  - Terms: Net 30, 45 or 60.
  - Amounts follow a lognormal distribution and differ by customer.
  - Each customer has hidden traits: average days late μ_c (drawn from a Gamma distribution), noise σ_c, dispute rate, and a credit limit.
  - Days late = max(−5, μ_c + σ_c·ε + quarter-end bump + macro shock).
  - **Planted stories for the trend detector:**
    - Customer "Halcyon Retail" slips by +0.6 days per invoice starting in month 16.
    - One large customer improves.
    - One JPY customer is volatile.
  - Unpaid invoices are kept open (censored) as of today.
- **Payables:** biweekly payroll, monthly rent and SaaS, AP invoices paid on their due dates, quarterly estimated tax, and monthly debt service.
- **Optional:** set the generator's parameters to match the public IBM "Accounts Receivable late payment" sample dataset. I did not check that dataset.

## 3. Per-invoice probability of on-time payment (four mechanisms, shown side by side)
**Label:** `ontime = paid_date <= due_date + grace` (grace is 0 or 3 days).

**Rule against leakage:** customer features use only invoices paid before the new invoice was issued.

**Split by time:** train on invoices issued more than 90 days ago, test on the most recent 90 days. Report AUC and Brier score for each model, and show a reliability plot.

**Shared feature list** (computed as of the issue date):
- log(amount)
- amount ÷ customer's median amount
- terms_days
- tenure_days
- number of prior invoices for the customer
- prior on-time rate (smoothed)
- mean days late
- standard deviation of days late
- EWMA of days late (α = 0.3)
- Theil-Sen slope of days late over the last 8 invoices
- open AR ÷ credit limit (utilization)
- number of the customer's invoices currently overdue
- non-USD flag
- disputed flag
- due date falls in the last 3 days of a quarter

**A. Logistic regression** (`StandardScaler` + `LogisticRegression(C=1.0, class_weight=None)`)
- p = σ(β₀ + Σβⱼxⱼ).
- On stage, show the top coefficients, e.g. "+1 SD in recent days-late cuts the odds of paying on time by about 45%".
- If time allows, swap in `HistGradientBoostingClassifier`, but logistic regression is easier to explain.

**B. Bayesian Beta-Binomial for each customer**
- Prior Beta(α₀, β₀) fitted to the whole portfolio by method of moments on customer on-time rates: m = mean, v = variance, k = m(1−m)/v − 1, α₀ = m·k, β₀ = (1−m)·k. Cap k at 20.
- Recency weight for each past invoice: w = 0.5^(age_days/180).
- Posterior: α = α₀ + Σw·ontime, β = β₀ + Σw·(1−ontime).
- p = α/(α+β). The 90% credible interval is `beta.ppf([.05,.95], α, β)`.
- Story: new customers with little history shrink toward the portfolio average, and the uncertainty bar is visible.

**C. Survival / time-to-pay** (lifelines `WeibullAFTFitter`)
- Target T = days from issue to payment. Open invoices are right-censored at their current age.
- S(t|x) = exp(−(t/λ(x))^ρ), where λ(x) = exp(γᵀx).
- p_ontime = 1 − S(terms + grace | x).
- For an open invoice already aged a days, use the conditional: P(paid by t | unpaid at a) = 1 − S(t)/S(a).
- This is also the timing engine for the 13-week forecast.
- On stage: exp(γⱼ) is a time ratio, e.g. "disputed invoices take 1.8× longer".

**D. Rules-based credit score** (the AR-team baseline, 0 to 100 points)
- Start at 100.
- −min(30, 1.0 × average days late over the last 12 months)
- −20 if any invoice was more than 60 days late in the last 12 months
- −15 if the invoice is disputed
- −10 if utilization is above 80%
- −10 if the slope is above +1 day per invoice
- −5 if the customer has 2 or more overdue invoices
- +5 if tenure is over 2 years
- Grades: A ≥ 85, B ≥ 70, C ≥ 55, D ≥ 40, E below 40.
- To turn points into a probability, fit a one-feature logistic regression on the training window (Platt scaling).

**Ensemble**
- Average in log-odds space: logit(p_ens) = Σ wₘ·logit(pₘ), with wₘ ∝ 1/Brierₘ measured on the holdout set.
- An alternative is a stacking logistic regression trained on the holdout.
- **Disagreement** = standard deviation of the four logit(pₘ) values. If it is above 0.75, or the Beta credible interval is wider than 0.4, mark the invoice "low confidence" and route it to a person. This is the "safe enough to trust" story.
- The dashboard table shows, for each invoice: LR | Beta (with CI) | Survival | Rules (grade) | Ensemble | flag.

## 4. 13-week cash forecast (industry-standard TWCF)
**Weeks:** w = 1..13, each Monday to Sunday.

**Receipts, open AR:**
- Wk_w,i = (1 − S(e_w|a_i)/S(a_i)) − (1 − S(s_w|a_i)/S(a_i)), where s_w and e_w are the week's start and end measured in invoice age.
- R_w = Σᵢ amount_i · fx_i · Wk_w,i.
- Invoices still unpaid after 120 days are treated as bad debt and kept out of the forecast.

**Receipts, invoices not yet issued:**
- Weekly billing run-rate = average of the last 12 weeks (optionally Holt smoothing in statsmodels).
- Spread each week's new billing across later weeks using the portfolio's average time-to-pay curve.

**Disbursements:** payroll, rent, AP due dates, tax and debt service, all from the payables schedule.

**Cash roll:** Net_w = R_w − D_w, End_w = End_{w−1} + Net_w.

**Monte Carlo** (N = 5,000, vectorized in numpy, under one second)
- For each run, draw a common shock z ~ N(0,1). It scales every Weibull λ by exp(0.15·z), so customers pay late together. Independent draws would understate the tail.
- Payment day for each invoice by inverse CDF: t = λ(−ln u)^(1/ρ), conditioned on t > a, with u ~ U(0,1).
- FX: geometric Brownian motion using historical volatility from the Frankfurter data.
- New billing ~ Normal(run-rate, run-rate standard deviation).
- AP: deterministic.
- **Output:** P5, P50 and P95 of ending cash for each week. **Cash-at-risk** = P5 of the lowest balance across the 13 weeks.
- **Self-check:** the Monte Carlo P50 should be within about 3% of the deterministic forecast. Use an assert.

## 5. Trend and anomaly detection
**Customer CUSUM** (Page's method, on days late)
- x_t = days_late_t − μ₀, where μ₀ and σ₀ come from the customer's first 12 months (or a trailing baseline).
- S_t = max(0, S_{t−1} + x_t − k), with k = 0.5σ₀.
- Alarm when S_t > h = 4σ₀.
- Expected result: it should catch Halcyon about 4 to 6 invoices before its on-time rate visibly drops. That is the demo moment.

**Slope:** `scipy.stats.theilslopes` on the last 8 invoices' days late. Alert above +1 day per invoice. It is robust to outliers.

**Portfolio DSO** (weekly)
- DSO = AR_end / credit sales over the last 90 days × 90.
- Best possible DSO (BPDSO) = current (not overdue) AR / sales over 90 days × 90.
- **ADD** = DSO − BPDSO. This separates real collection problems from changes in mix and terms, which is a finance-credible distinction.

**Rolling z-score:** z = (DSO_w − mean of the last 13 weeks) / standard deviation of the last 13 weeks. Flag when |z| > 2. Apply the same test to weekly receipts.

**Optional:** statsmodels `seasonal_decompose` on weekly receipts to show quarter-end seasonality.

## 6. Variance analysis (forecast vs actual)
**Backtest:** freeze the generated data at T−4, T−3, T−2 and T−1 weeks, run the forecast as of each date, and compare it to what actually happened.

**By category** (AR by customer, payroll, AP, tax, other):
- Variance = Actual − Forecast, also shown as % of forecast.
- WAPE = Σ|A−F| / ΣA.
- Bias = Σ(A−F) / ΣA.

**Splitting the AR variance:**
- **FX** = Σ foreign amount × (actual rate − forecast rate).
- **Timing** = cash forecast for week w that arrived in a later week (or earlier). It is matched by invoice ID.
- **Volume** = whatever remains: new billing that differed from forecast, plus short payments and write-offs.

Show this as a waterfall chart: forecast → timing → volume → FX → actual. Also show a calibration chart for the on-time probabilities.

## 7. The action step: T-bill ladder
**Buffer** B = max(policy minimum, e.g. 2 weeks of operating spend, and |cash-at-risk shortfall|).

**Free cash path:** F_t = P5 ending cash_t − B.

**Locked limit for each tenor:** L_k = min over t ≤ k of F_t, for k in {13, 8, 4} weeks (all three are on the Treasury CSV).

**Fill the longest tenor first:**
- A13 = max(0, L13)
- A8 = max(0, L8 − A13)
- A4 = max(0, L4 − A13 − A8)
- Whatever is left stays in the sweep or money market fund.

**Pricing:**
- Price per 100 face = 100·(1 − d·days/360), where d is the bank discount rate.
- Use coupon-equivalent yield to compare against deposits.
- Extra interest earned = Σ A_k·(CEY_k − r_deposit)·days_k/365, where r_deposit is the operating account rate (say 0.5%) or DFF for a money market fund.

**Example output:** "Buy $X of 13-week bills at 4.18% CEY. That earns $Y more than the operating account. There is a 5% chance we would need this cash before maturity, and the buffer covers it."

**Guardrails** (the "trust" part):
- Never invest below the buffer.
- Stop if more than 20% of AR by value is low-confidence.
- Require human approval above a set threshold.
- Log every recommendation with its inputs: yields as of date X, the forecast version, and the P5 path.

**Second action:** a collections priority list ranked by amount × (1 − p_ens) × expected days late × daily rate. That is the cost of carry. The agent can draft dunning emails for the top items; Gemini is a sponsor, so it could write them.

## 8. FX exposure
**Net exposure per currency:** E_c = Σ open AR_c × p_collect − Σ AP_c, converted at spot to USD. This gives the vector w.

**Data:** one year of daily log-returns r from Frankfurter. Covariance Σ.

**Parametric VaR:** VaR_{α,h} = z_α·√h·√(wᵀΣw), with z₉₅ = 1.645, z₉₉ = 2.326, and h = 10 days or the exposure horizon.

**Historical VaR:** revalue w using every overlapping 10-day return in history and take the 5th percentile of the losses.

**Hedge recommendation:** hedge only the confident part, i.e. Σ amount × 1[p_ens ≥ 0.8], with forwards. Show VaR before and after hedging. This connects the scoring models to risk management.

## 9. Build order (about 2 hours of engine work)
| Time | Work |
|---|---|
| 0:00–0:25 | Generator, live data fetchers, JSON cache with fallback if a fetch fails |
| 0:25–1:00 | Features, scorers A–D, ensemble, AUC/Brier, calibration |
| 1:00–1:30 | Survival-based 13-week forecast and Monte Carlo |
| 1:30–1:50 | CUSUM, Theil-Sen, DSO/ADD, z-scores, variance backtest |
| 1:50–2:10 | Ladder, FX VaR, FastAPI `/act` with approval |

**If behind, cut in this order:** gradient boosting, statsmodels, historical VaR, splitting the backtest variance. Keep the four scorers, Monte Carlo and the ladder.

**Asserts to include:**
- The ensemble's Brier score is no worse than the best single model's.
- Monte Carlo P50 roughly equals the deterministic forecast.
- The ladder never takes the P5 path below the buffer.
- CUSUM fires on Halcyon and does not fire on the stable customers.

**Not covered:** I did not check whether the Kaggle/IBM dataset can be downloaded, whether `DFF` or the crucix.live site are reachable, or whether lifelines installs on Python 3.14. Pin Python 3.12 to avoid that.

**Risk:** the invoice data is generated, so tell judges that up front. The market data is live, and Treasury and FRED publish with a one-day lag (the latest figures are for 12/03).

## sponsors
## Event facts (luma.com/financehack, fetched today)
- **Schedule:** kickoff 11:00, lunch 1:30, **project submission 4:30 PM**, finalist demos 5:00, awards 7:00. Our 4:00 PM deadline is a 30-minute buffer.
- **Judges:** engineers from Monk, Coder, Archil, Cognee, You.com, MongoDB, Google and **AWS**. AWS is not on the sponsor list but does judge.
- **Compute credits:** the page says the organizers provide "the compute credits" but does not name a provider. Judging criteria and prizes are not listed. The theme line is "bold enough to act and safe enough to trust".

## Sponsors: what each is and the fastest way to use it today

| Sponsor | What it is | Fastest use in our project | Package and snippet |
|---|---|---|---|
| **Google DeepMind / Gemini** | Gemini models through the Gemini API, with a free API key from AI Studio | The agent's reasoning model: explains forecasts and variances, drafts the T-bill and deposit ladder, calls our tools. Structured JSON output for proposed actions. | `npm i @google/genai` or `uv add google-genai`. TypeScript: `const ai=new GoogleGenAI({apiKey:process.env.GEMINI_API_KEY}); const r=await ai.models.generateContent({model:"<flash model id from AI Studio>",contents:prompt});` |
| **MongoDB Atlas** | Document database with a free M0 cluster, time-series collections and Atlas Vector Search | Collections for `invoices`, `payments`, `cash_positions` (time-series), `forecasts`, `proposals`, `audit_log`. The audit log is append-only, so it shows the trust story. | `npm i mongodb`: `const db=new MongoClient(uri).db("treasury"); await db.collection("audit_log").insertOne({...})` |
| **Monk** (judge) | AI-native accounts receivable: collections, cash application, AR forecasting. Has a read-only MCP server at `https://app.monk.com/mcp` with OAuth and tools for invoices, overdue items, balances by currency and collections tasks. | Ideal real AR source, but it needs a Monk account and org. Ask the Monk judges at kickoff for a demo org. If none is available, mirror the shape of their data in our synthetic AR, then pitch the project as a treasury layer on top of Monk's AR data. | `claude mcp add --transport http monk https://app.monk.com/mcp`. For stdio clients: `npx -y mcp-remote@latest https://app.monk.com/mcp`. No public sandbox was found. |
| **Nimble** | Web search and data infrastructure for agents | Live web signals: customer news (layoffs, downgrades) feeding a customer risk score, plus FX and macro headlines | `npm i @nimble-way/nimble-js`: `new Nimble({apiKey:process.env.NIMBLE_API_KEY}).search({query:"<customer> credit downgrade",country:"US",search_depth:"standard"})`. Python: `nimble_python`. Free trial key. |
| **You.com** | Search API for agents | Same role as Nimble: news and risk signals per customer and currency. Pick one of the two. | REST call `POST https://ydc-index.io/v1/search` with header `X-API-Key`. New accounts get $100 in credits. LiteLLM docs also list a keyless free tier at `api.you.com/v1/agents/search`, about 100 queries a day. |
| **Cognee** | Open-source memory and knowledge graph for agents (add, then cognify, then search) | Agent memory of each customer's payment history and notes ("Acme always pays 9 days late in Q4") that feeds the risk score | `uv add cognee`, Python: `await cognee.add(text); await cognee.cognify(); await cognee.search("...")`. It needs an LLM key and defaults to OpenAI. Gemini can be configured through env vars (not verified). Budget 30–45 minutes. |
| **Archil** | S3-backed POSIX disks plus serverless sandbox exec for agents | Run the forecast or backtest job in a sandbox and persist model artifacts and reports on a disk | `npx disk create treasury` then `npx disk exec <id> "python forecast.py"`. Node: `npm i disk`. Free plan: 5 disks, 1,000 tool calls and 1 hour of sandbox compute per month. |
| **Coder** | Self-hosted development workspaces for humans and AI coding agents ("Coder Agents", which replaces Coder Tasks) | Low demo value. At most, mention that we built in a Coder workspace if they give us one. | Skip unless they provide a hosted instance. |

### Ranking (judging upside per hour)
1. **Gemini (about 30 minutes):** it is the agent's brain, Google is judging, and the key is free. Highest upside per minute.
2. **MongoDB Atlas (about 30–45 minutes):** a real persistence layer plus an append-only audit log, which is the trust story. Free M0 cluster.
3. **Monk MCP if they hand us a demo org, otherwise You.com or Nimble (about 30 minutes):** Monk is the judge closest to our track. Search adds a live risk signal to the scoring.
- Optional bonus: Cognee customer memory, or Archil to run the forecast job, only if time remains after 2:30 PM.
- Positioning risk: Monk's own marketing says it does AR forecasting ("Tesorio tells you what will happen. Monk changes what happens"). Frame our project as treasury and cash deployment on top of an AR system like Monk, not as a Monk competitor.

## Compute credits and Claude
- **Provider:** unknown. It is not named on the event page or on the earlier tokens& NYC hack page. Google DeepMind sponsors and AWS judges, so Gemini/Google Cloud and/or AWS credits are the likely guess. Ask at the 11:00 kickoff.
- **Google Cloud credits and Claude on Vertex AI:** the official free-trial page says Free Trial credits **cannot** be used for generative AI partner models offered as managed APIs, which includes Claude. Startup-program credits **can** cover partner models in Model Garden, including Anthropic. Hackathon promo codes depend on their terms (unknown). Claude on a new Vertex project may also start at zero quota, a common report in the forums.
- **AWS credits and Claude on Bedrock:** AWS Activate credits **are** accepted for third-party models on Bedrock, including Anthropic, billed through AWS Marketplace. Generic promotional codes depend on their terms (unknown).
- **"Fable":** Claude Fable 5.2 (`claude-fable-5-2`) is Anthropic's most capable widely released model, at $8/$40 per million tokens, so it is expensive. It is on Bedrock where AWS offers it. Availability on Vertex was not confirmed. A hackathon demo does not need Fable: Gemini Flash, or Claude Sonnet or Haiku, is enough and cheaper. Also note that the coding agents you build with are separate from the runtime model in the app.

## Data as real as possible (free, no-key or free-key sources)
- **US Treasury rates:** fiscaldata.treasury.gov API (no key) or FRED series DGS1MO, DGS3MO and DGS6MO (free key). These drive "park excess cash in 4-week vs 13-week bills".
- **FX:** Frankfurter (ECB reference rates, no key) for history and volatility, used for FX exposure and value-at-risk.
- **Invoices:** synthetic but realistic data: about 200 customers with lognormal invoice sizes, net-30/60 terms, a per-customer days-late distribution, seasonality and a few bad payers. Seed it deterministically.

## Several scoring mechanisms (each one easy to explain on stage)
1. Per-invoice probability of on-time payment: logistic or gradient-boosted model on the customer's history (average days late, variance, invoice size relative to the customer's average, days to due date).
2. Customer risk score: payment behaviour combined with a news-sentiment signal from You.com or Nimble.
3. Cash forecast: 13-week rolling forecast as the sum over invoices of P(paid in week w) times amount, minus payables. Show a confidence band.
4. Trend and variance detection: forecast vs. actual variance, plus a z-score or CUSUM change-point alert ("Customer X's days-late rose 3 weeks running").
5. FX exposure score: open receivables per currency times historical volatility, giving a 1-day 95% value-at-risk and a hedge suggestion.

## "Safe to trust" guardrails (concrete and demoable)
1. **Policy file** (`policy.json`, shown in the UI): max single action $250k, daily agent limit $1M, minimum operating cash buffer of 2 weeks of outflows, allowlisted instruments (T-bills ≤13 weeks, MMF, bank deposit), allowlisted counterparties and accounts, no FX hedge above 50% of exposure.
2. **Action tiers:** read and analyse runs automatically. Proposing (draft a T-bill purchase, collection reminder or hedge) runs automatically but executes nothing. Executing **always** needs human approval for money movement, and two approvers above $250k. The agent cannot approve its own proposals.
3. **Deterministic policy engine outside the LLM:** the model only emits a structured proposal (JSON schema). Plain code validates it against the policy and the live cash buffer and rejects it with a reason. Demo moment: ask the agent to "invest everything" and show the blocked proposal with its reason.
4. **Human-in-the-loop UI:** an approve/reject card showing the rationale, forecast evidence, the policy checks that passed (green ticks), and the projected cash buffer after the action.
5. **Append-only audit log in MongoDB:** every prompt, tool call, proposal, policy decision, approver and timestamp, with each entry hash-chained to the previous one so tampering is visible. Show it on screen during the demo.
6. **Kill switch and dry-run mode:** execution goes to a simulated bank or broker ledger. Say plainly that no real money moves.
7. **Confidence gating:** if the forecast confidence band is wide or the data is stale (rates older than 1 day), the agent downgrades to "recommend only".

## Sources
- https://luma.com/financehack
- https://luma.com/nycagenthack
- https://docs.monk.com/mcp-access
- https://monk.com/compare/monk-vs-tesorio
- https://archil.com/skill.md
- https://docs.nimbleway.com/nimble-sdk/sdks/node.md
- https://you.com/docs/quickstart
- https://docs.litellm.ai/docs/search/you_com
- https://docs.cognee.ai/examples/getting-started
- https://coder.com/blog/introducing-coder-agents
- https://docs.cloud.google.com/free
- https://services.google.com/fh/files/misc/startup_perks_partner_models.pdf
- https://aws.amazon.com/aws-startups/learn/aws-activate-credits-now-accepted-for-third-party-models-on-amazon-bedrock/
- https://docs.cloud.google.com/vertex-ai/generative-ai/docs/partner-models/claude

Not checked: current Gemini model IDs (copy one from AI Studio), the Cognee Gemini config, and whether Fable 5.2 is on Vertex. The provider behind the credits and their terms are unknown until the organizers are asked.