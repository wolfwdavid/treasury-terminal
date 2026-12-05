TREASURY TERMINAL spec review (skeptical judge + staff engineer)

(a) CUT: won't finish by 4:00 with ~5h

1. IBM/Kaggle calibration. The Kaggle download URL needs an authenticated API token, so it will fail. Cut it now, not as cut #1 later.
2. Variance backtest as written. Re-running the forecast at T-4..T-1 means refitting the scorers and TTP as of each date, and `backtest()` takes no TTP or scores argument. AP is "paid on due date", so AP variance is zero by construction. Replace it with a forecast-vs-actual from one saved snapshot four weeks ago, or cut the tab.
3. Survival as a 4th scorer and the lifelines AFT. Use the scipy per-customer Weibull stub as TTP from the start. Add AFT only if it is green by 1:30.
4. FX hedge proposal (`propose_fx_hedge`), the reliability plot, the coefficient drawer, the Playwright 390px tests, the MongoDB mirror (unless an Atlas URI exists by noon), and the Anthropic adapter (unless you have credits). Keep Gemini (a sponsor) plus `none`.
5. The 4 scorers. Keep LR, Beta and Rules plus the ensemble. Three methods still makes the point that "models disagree, so escalate to a human".
6. Seven parallel modules with a single LEAD integrating only at checkpoints is the main schedule risk. Integrate continuously: pipeline.py imports the real function as soon as it lands, with try/except falling back to the stub.

(b) INTERFACE GAPS (will break integration)

1. `forecast_13w` returns only percentiles, but `recommend_ladder` must output `p_need_before_maturity`, which needs the paths. Return `paths_min` or the end-of-week path matrix, or drop the field.
2. "Idle cash" is undefined, and the demo depends on it. If idle cash means investable (min_t P5_t − B, which equals L4), then "invest all idle cash" passes and nothing is BLOCKED. It must be defined as current balance − B ($6.1M) so that the invest-all request breaches P5 at week 7. Write this into contracts.py.
3. `propose_tbill_ladder(amount=6.1M)` does not say how an override is split into legs. Choose one rule, for example "all to the longest allowed tenor" or "scale the legs pro rata".
4. "Recommend only" (low-confidence share >20%, or stale data) is not in the Proposal status enum (BLOCKED|PENDING_APPROVAL). Add RECOMMEND_ONLY, plus EXECUTED_SIMULATED and REJECTED.
5. The staleness guardrail kills the demo. Your Wi-Fi fallback sets stale=True, which forces recommend-only, so Approve is impossible. Base freshness on `data_date` age in business days only, not on whether the fetch failed. Note the publication lag: on Sat 12/5 the latest SOFR is for 12/3.
6. The low-confidence share >20% check is untuned. With disagreement > 0.75 on raw logits, it can easily flag more than 20% of AR, which forces recommend-only and kills the demo. test_agent must run against the real snapshot, not the sample.
7. `two_approver_above_usd` and `daily_agent_limit` do not say whether they apply per leg or per proposal total, or whether pending proposals count. The demo text at 0:55 still says "exceeds single-action limit $250k×…", which contradicts the §5c fix. Update the script text.
8. LLM loop: role "tool_result" is invalid. Anthropic accepts only user/assistant (plus mid-conversation system), and Gemini accepts user/model. The adapter must map it to a user turn. The schema `{"tool":..,"args":{...}} | null` is also a problem: Gemini response_schema rejects free-form objects without properties, and Anthropic structured outputs need additionalProperties:false. Flatten it to `{thought, tool: string|null, args_json: string, answer: string|null}` and parse args_json yourself.
9. `/api/agent` returns a final answer, but its steps go over a shared SSE stream with no `request_id`, so the UI cannot correlate them. Add a run_id.
10. The SSE test with TestClient hangs on an infinite generator. Add `?once=1`, or unit-test the generator.
11. "Since Last Run" needs a prior snapshot, and the first run has none. Generate one by running the pipeline as of ASOF−7d on the truncated ledger, so that Halcyon's 0.71→0.38 is real and not hand-filled.
12. Audit writes from async routes plus the threadpool will race on seq and prev_hash. Use a single threading.Lock around append.
13. Weeks are Mon–Sun, but ASOF 2026-12-04 is a Friday. Define week 1 explicitly as a partial week (Sat/Sun) or as starting Mon 12/7. Bills settle Tue/Thu, which is minor.
14. Demo numbers are hard-coded: 3.93/3.89, 4.18% CEY, +$21.4k, 5,000 paths "5 invoices early". A 13W bill 30bp over EFFR is implausible. Every number on screen must come from the snapshot.

(c) FINANCE-CORRECTNESS ERRORS

1. P(on-time) is meaningless for invoices already past due+grace: it is 0 by definition. LR, Beta and Rules ignore the invoice's current age. For overdue invoices, show the survival-conditional P(paid within 30d) = 1 − S(a+30)/S(a). For not-yet-due invoices, p_surv must be conditional, 1 − S(terms+grace)/S(a), not the unconditional formula.
2. Label censoring bias. The holdout is "invoices issued in the last 90 days", but with Net 30/45/60 terms many of these are still open. Dropping them removes the latest and worst payers (Halcyon's drift), so AUC and Brier are flattered and the drift is hidden. Label open invoices past due+grace as late (the outcome is known). Exclude only open invoices that are not yet due. Alternatively, use a holdout of invoices due between ASOF−150 and ASOF−60.
3. Leakage via `disputed`: the final dispute flag is set after issue and directly adds 15 days. Use "disputed as of issue date" (false at issue), or drop the feature from training. The leakage unit test will not catch this.
4. FX exposure E_c = Σ openAR·p_ens − AP is wrong. A late invoice is still (longer) FX exposure; p_ens is not P(paid). Use full open AR excluding bad debt (>120d), optionally × P(paid within horizon) from TTP. Hedge the net exposure. If EUR AP exceeds EUR AR, hedging the AR side increases VaR, so the test "hedged VaR < unhedged" can fail.
5. Frankfurter with base=USD returns ccy-per-USD. EURUSD and GBPUSD must be inverted (1/x). USDJPY and USDCAD are not. Sign errors otherwise show up in the ticker, the "FX EURUSD −1.2%" card and the variance FX term. Variance is unaffected.
6. Day counts. EFFR, SOFR and the deposit rate are act/360, while CEY is a 365 basis. Convert first (r365 = r360·365/360) before computing the pickup (CEY − r_dep). Collections carry should use /360 for EFFR. Price = 100(1 − d·days/360) is correct. Define whether the leg "amount" is cash invested or face. Lock cash at purchase, and face returns at maturity.
7. The ladder uses per-week marginal P5, which is not a joint 95% guarantee. That is fine, but label it "per-week P5". You already compute cash-at-risk (P5 of the path minimum), so either use that or compute the violation probability from the paths (see b1). The allocation algebra (L_k = min_{t≤k} F_t, longest tenor first) is correct.
8. MC conditional draw: t = λ(−ln(u·S(a)))^(1/ρ) is correct only if S(a) uses the shocked λ·exp(0.15z). The assert |P50 − det|/det < 3% compares a median to an expectation (Jensen effect) and blows up when ending cash is near 0. Normalize by opening cash or gross flows instead. Clip new billing N(rate, sd) at ≥ 0.
9. CUSUM with k = 0.5σ and h = 4σ has an in-control ARL0 of about 168. With 50–100 post-baseline invoices per customer and skewed data (floor at −5, disputes +15), the test "no alarm on ≥90% of stable customers" will likely fail. Use h = 5 (ARL0 about 465), winsorize or exclude disputed invoices, and keep macro_shock out of the post-baseline window or remove the portfolio mean first. Thin customers have no 12-month baseline, so skip them below n_min.
10. Beta-binomial: k = m(1−m)/v − 1 is correct, but floor k at about 2 because raw v ≥ m(1−m) gives a negative k. With k capped at 20 and fewer than 4 invoices, the 90% CI width is about 0.27, so the test "thin CI > 0.3" fails and the "CI width > 0.4" low-confidence trigger almost never fires (it needs α+β ≲ 10). Align the thresholds with k. ppf(.05, .95) is a 90% CI; label it as such.
11. Collections carry: (1−p_ens)·E[days late] double-counts unless it is E[days late | late]. Say so explicitly.
12. DSO, BPDSO and ADD formulas are correct. Convert FX at a fixed rate, or FX moves will appear as DSO trends. "Runway 19 wks" cannot come from a 13-week forecast, and for a cash-generative company it is undefined. Define it as cash ÷ average weekly gross disbursements, or drop it.
13. Ensemble weights are fit on the same holdout used to report metrics, so the reported metrics are optimistic. Split the holdout, or say so. Weights must be normalized to sum to 1.
14. VaR = z·√10·√(wᵀΣw) on daily log-return covariance is correct (zero mean, z95 = 1.645, z99 = 2.326).

(d) THREE CHANGES THAT MOST RAISE WIN PROBABILITY

1. Build the money shot first and make it unbreakable. By 12:00, on the sample snapshot, get "invest all" → BLOCKED (buffer) → auto-revised ladder → Treasurer + CFO approval → EXECUTED_SIMULATED → CHAIN VERIFIED working end-to-end, offline, with `LLM_PROVIDER=none`. Fix b2, b4, b5 and b6 so offline mode cannot silently turn it into recommend-only. Everything else is decoration around this 30 seconds.
2. Match the theme with tiered autonomy ("bold enough to act"). Today nothing ever executes without a human, so it reads as a recommender. Let the agent auto-execute (simulated) actions under a small limit inside policy, for example a $200k 4W bill or sending a templated dunning email for a ≤$50k invoice, logged to the audit chain. Escalate above that to a two-person approval. Show both paths in the demo.
3. Make the sponsors visible and the "real data" claim honest. Use Gemini for what only an LLM adds: a grounded explanation of why the proposal was blocked, plus dunning email drafts that cite snapshot evidence. Put the audit log in MongoDB if a URI is available by noon. Ask Monk at kickoff for a demo-org AR export or API, because real AR data replacing the synthetic book is the single biggest credibility upgrade. Show one honest out-of-time metric on screen: "CUSUM flagged Halcyon N invoices before the on-time rate fell; LR AUC x on a censoring-corrected holdout."

Verified against the current Claude API reference:
- `claude-opus-5-5` and `claude-fable-5-2` are valid IDs. Fable 5.2 costs $8/$40 per MTok against Opus 5.5 at $4/$20, so it is exactly 2×.
- On Opus 5.5, `temperature` and `thinking: disabled` both return a 400. `output_config: {format: {type: "json_schema", ...}, effort: "low"}` is the right shape, and Opus 5.5's default effort is medium.
- The fallback beta name `server-side-fallback-2026-07-01` with `fallbacks="default"` is correct.
- Role "tool_result" is invalid (see b8).

Not verified:
- The answers about using GCP or AWS credits for Claude. Confirm with the organizers.
- The Treasury CSV headers, the Gemini model ID, and whether lifelines installs on this machine.
- The CUSUM ARL0 figures are textbook values (k = 0.5) and were not simulated on your generator.