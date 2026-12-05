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
(fill in at the end)
