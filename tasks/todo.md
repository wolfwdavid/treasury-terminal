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
