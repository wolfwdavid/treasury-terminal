# Treasury Terminal: build plan (deadline 4:00 PM ET, 2026-12-05)

Base spec: `docs/SPEC.md`. Critique: `docs/CRITIQUE.md`. Research: `docs/RESEARCH.md`.
**Where they conflict, the amendments below override SPEC.md.**

## Amendments (from critique + local-LLM test)
- [ ] LLM providers: `LLM_PROVIDER=ollama|gemini|anthropic|none`. **Default ollama / `gemma4:e4b`** (a Google DeepMind model; tested at ~9 s per step, `think:false`, `format:json`). Keep `none` as the fully demoable fallback.
- [ ] Flatten the LLM step schema to `{thought, tool:str|null, args_json:str, answer:str|null}`. Send tool results back as `user` turns. Tag SSE agent steps with `run_id`.
- [ ] Scorers: LR + Beta-Binomial + Rules + ensemble. The survival model is a per-customer scipy Weibull stub used as the time-to-pay model; switch to the lifelines AFT model only if it is green by 1:30.
- [ ] Overdue invoices: show conditional P(paid within 30d) = 1 − S(a+30)/S(a). Not-yet-due invoices: p = 1 − S(terms+grace)/S(a).
- [ ] Labels: open invoices past due+grace count as late; drop open invoices that are not yet due. `disputed` counts only as of the issue date.
- [ ] Definitions: `idle_cash = balance − buffer`. "Invest all idle cash" should be BLOCKED by the buffer check (P5 path). The ladder recommender then sizes from min-P5 and passes.
- [ ] Proposal statuses: BLOCKED | RECOMMEND_ONLY | PENDING_APPROVAL | AUTO_EXECUTED_SIM | EXECUTED_SIM | REJECTED.
- [ ] Tiered autonomy: proposals ≤ $200k inside policy auto-execute (simulated); above $250k need Treasurer + CFO approval.
- [ ] Freshness: judge staleness by the age of `data_date` in business days, not by whether the fetch failed (snapshot fallback must not kill the demo).
- [ ] Frankfurter returns ccy-per-USD: invert EUR and GBP before displaying EURUSD/GBPUSD. Convert act/360 rates to a 365 basis before computing T-bill pickup.
- [ ] CUSUM: h = 5σ, exclude disputed invoices, skip thin-history customers. Beta prior k floored at 2.
- [ ] Variance: compare against a prior snapshot generated as of ASOF−28d on the truncated ledger. Skip the timing/volume/FX split unless time allows.
- [ ] "Since Last Run": a prior snapshot as of ASOF−7d, so deltas are real.
- [ ] No hard-coded numbers in the UI; everything comes from the snapshot.
- [ ] Cut: IBM/Kaggle calibration (needs auth), FX hedge proposals, Playwright mobile tests. MongoDB audit mirror only if an Atlas URI exists by noon.
- [ ] Audit append guarded by a threading.Lock.

## Checkpoints
- [ ] 11:15 skeleton + contracts + sample snapshot committed → parallel module build
- [ ] 12:30 CP1: real data → scores → forecast → UI; money-shot flow working offline (`none`)
- [ ] 2:00 CP2: full demo script click-through with ollama and none
- [ ] 3:15 feature freeze, tests green, fresh market snapshot
- [ ] 3:45 README, video, submission text
- [ ] 4:00 submitted

## Review
Final integration check at 11:40 ET, after four parallel fixes: story (Halcyon drift, 8M idle cash, customer delta cards), doubtful AR, FX matched horizon, hybrid agent mode + reset.

Verified:
- `uv run pytest -q -p no:warnings`: 69 passed, 1 skipped (28 s).
- Pipeline (7 s, 6/6 sources live): cash $13.43M, buffer $5.43M, idle $8.00M. Ladder 13w $2.00M + 8w $0.12M + 4w $2.00M = $4.12M, p_breach 0.052. No NaN/Infinity in the snapshot.
- Doubtful AR: no overdue invoice has P(paid 30d) above 0.95. Lumenfield INV-003011 (68 dpd) has 0.04 and is flagged doubtful / escalate_credit_hold.
- FX: EUR AP is matched to AR over 60 days (net -$0.70M; 13-week -$1.73M). VaR95 is $26k.
- Live HTTP demo on :8002 (ollama gemma4:e4b, hybrid). Invest all idle cash: BLOCKED (buffer_p5_path, daily_limit), then the $4.12M ladder is PENDING_APPROVAL (13.5 s). Treasurer approval, a second Treasurer approval refused with 409, then CFO gives EXECUTED_SIM. Chase overdue invoices: 1 AUTO_EXECUTED_SIM + 1 PENDING (10.6 s). Which customers are slipping: answer names Halcyon (8.9 s). Audit chain verified (37 entries). Reset leaves no proposals and a new chain with n=1.
- Headless Chrome at 1440x900: badge shows GEMMA 4 · LOCAL · HYBRID, Since Last Run has a Halcyon card, all 5 tabs render, the scoring drawer opens, the trace streams (planner steps under 0.5 s, LLM answer at 13 s), and two approvals give EXECUTED_SIM. No console errors. Screenshots are in docs/screenshots/.
- Integration fixes: collections rows carry p_paid_30d, and the planner quotes it for overdue invoices (before, it said "P(pay) 57%" for the doubtful Lumenfield invoice). The UI delta cards keep the "P(on-time)" label for string from/to values and show the detail line. Contract comments are updated. SPEC and RESEARCH now give the Halcyon drift as +0.6 d/invoice from month 16. The web fixture has been regenerated.
- Cleaned out/ (proposals, audit*, sim_ledger). Kept snapshot.json and history/.

Not verified / known:
- Mobile layout and LITE mode were not rechecked. Agentic mode is about 75 s per question; use hybrid on stage.
- The LLM sometimes repeats a customer in the slipping answer, or leaves out the probability in the collections answer. The $ check covers dollar amounts only, not percentages.
- Isola Cosmetics (a false CUSUM alarm) takes the first Since Last Run card, ahead of Halcyon, because it has more open dollars.
- The backtest still uses the Weibull-only recovery, with no doubtful hazard.

## Review: meat retailer reframe integration (12:30 ET)
- Forecast: receipts = wholesale AR + POS cash receipt paths (MC adds POS paths); disbursements = payables + vendor Tue/Thu runs (open book via engine.ap, HOLD excluded, discounts net) + run-rate projected purchases (engine.ap.schedule.projected_purchases). Weekly split fields + held_usd.
- Pipeline (6/6 live): cash $16.30M, buffer $8.19M, idle $8.11M; invest-all BLOCKED (worst week 8); ladder $5.00M (13w 2.0 + 8w 2.0 + 4w 1.0) p_breach 0.003. Next run Tue 12/08 $0.35M; Thu 12/10 $3.03M; AP held $0.50M (4 planted exceptions); POS MAPE 2.6% vs 4.2% naive. No NaN.
- Agent: get_payables, get_sales_forecast, propose_payment_run (policy: Tue/Thu bank day, no HOLD, open invoices, P5 >= buffer in run week, never auto-executes, >$250k = 2 approvers). Duplicate invoices keyed by (invoice_no, source).
- UI: PAYABLES + PAPER INTAKE tabs, stacked AR/POS/vendor/other/held bars, 2 KPI tiles, 2 chips, ?tab= deep link. CDP check clean.
- Not done: Discord MCP (not in this step).

## Review: final verification, meat retailer reframe (12:40 ET)
Pass:
- `uv run pytest -q -p no:warnings`: 110 passed, 2 skipped in 44.27s.
- Pipeline: 6/6 live, 10.9 s, no NaN/Infinity. Cash $16.30M, buffer $8.19M, idle $8.11M. Runs: Tue 12/08 $353k (7 inv), Thu 12/10 $3.03M (38 inv, -$16,488 disc), Tue 12/15 $283k; all 8 runs Tue/Thu. Held $499,642 = the 4 planted: BRP-36696 no warehouse signature, CLV-11620 short ship, GCPC-16946 paper duplicate, HBP-24751 price variance. Discounts: take 8 of 9 eligible, 21.28% vs 4.32% T-bill. POS MAPE 2.6% vs 4.2% seasonal naive. Ladder $5.00M (13w 2.0 + 8w 2.0 + 4w 1.0) p_breach 0.003.
- HTTP on :8003 (ollama gemma4:e4b, hybrid): invest all BLOCKED (buffer_p5_path, daily_limit) then ladder PENDING (12.9 s); Treasurer, Treasurer again 409, CFO gives EXECUTED_SIM. "What are we paying Thursday?" gives a payment_run, PENDING_APPROVAL, 2 approvers, all 4 checks green (11.0 s). "Should we take early-pay discounts?" answers 21.28% vs 4.32%, $16,488 saved, no proposal (10.8 s). Intake via vision: invoice_1 MATCHED (28.9 s cold), invoice_2 SHORT_SHIP (12.3 s), invoice_3 EXCEPTION NO_WAREHOUSE_SIGNATURE -> HOLD (14.0 s). Audit chain verified.
- Headless Chrome 1440x900: all 7 tabs render, KPI tiles, 8 run cards, 4 held rows, 21.28%; UI intake on invoice_3 shows EXCEPTION / NO WAREHOUSE SIGNATURE -> HOLD (14.8 s); chip + two UI approvals give EXECUTED_SIM; no console errors; no horizontal scroll. Screenshots: docs/screenshots/{main,payables,intake,agent-approved}.png.
Fixed:
- Intake 3-way match assumed received qty = billed, so paper CLV-11620 showed MATCHED on PAPER INTAKE but HOLD (short ship) on PAYABLES. `app/intake_routes.py` now looks up PO and warehouse-received qty from the ERP ledger by po_no (falls back to billed with a stated assumption). Test: `tests/test_intake.py::test_match_uses_erp_receiving`.
Known, not fixed:
- The LLM's "paying Thursday" answer listed 3 of the 4 held invoices (none of them are in the Thursday run). Only $ figures are checked.
- Held duplicate reads "duplicate of GCPC-16946" (same number: the ERP copy). Correct but reads oddly on stage.
- First vision call is ~29 s (model warm-up); later ones are 12-15 s. Warm up with one extraction before going on stage.
- The ladder sits exactly at the $5M daily limit: RESET DEMO before the money shot. The P5-P95 band is faint behind the stacked bars. Pipeline CLI prints pandas/NumPy timedelta DeprecationWarnings (harmless).
- Discord MCP: not done.
- Cleaned out/ (proposals, audit*, sim_ledger). snapshot.json regenerated by the pipeline run.
