# Treasury Terminal: submission kit

**Repo:** https://github.com/wolfwdavid/treasury-terminal  ·  **Static demo (phone-friendly):** https://wolfwdavid.github.io/treasury-terminal/
**Track:** Finance Ops (treasury, payables, collections)

## One-liner
An industry-generic treasury agent that forecasts every dollar of the next 13 weeks. It scores the quality of the data underneath that forecast, and it moves money only inside deterministic guardrails, with human approval and a tamper-evident audit trail. *Bold enough to act, safe enough to trust.*

## Short description (paste into the submission form)
Treasury Terminal reads cash in (wholesale receivables and store POS sales) and cash out (vendor invoices from the ERP and from paper). It forecasts the next 13 weeks with Monte Carlo bands and proposes what to do with idle cash: a T-bill ladder priced at live Treasury rates, early-pay discounts, and the vendor payment run.

- **Payment scoring:** four independent models (logistic, Bayesian beta-binomial, Weibull survival, rules) score every receivable for on-time payment. When they disagree, the invoice goes to a human.
- **Trend detection:** CUSUM spots customers who are starting to pay late before it shows in the averages.
- **Paper invoices:** a local vision model (Gemma 4 via Ollama) reads photos of paper invoices, which then go through a 3-way match against the PO and the signed receiving record.
- **Data quality:** a 45-check scorecard across the 8 DAMA dimensions, tagged to ISO/IEC 25012, BCBS 239, SOX/IPE and SR 11-7. Failing records are held from payment and excluded or down-weighted in model training. A corruption benchmark shows this improves predictions: at 20% injected errors, AR AUC goes from 0.648 to 0.670 and POS forecast error from 7.6% to 2.8%, and the checklist catches 89% of the bad records.
- **Industry packs:** the core is industry-neutral, and industry rules plug in as packs. The demo customer is a meat retailer, whose pack checks prices against the live USDA boxed-beef cutout and enforces catch-weight tolerance.
- **Guardrails:** every action passes deterministic policy checks (cash buffer on the P5 path, limits, instruments, Tue/Thu payment days, data quality). Small actions run on their own; anything over $250k needs two people. Every step is hash-chained and mirrored to MongoDB Atlas, where the chain can be re-verified independently.

**Live data:** NY Fed (SOFR/EFFR), US Treasury bill rates, FRED, ECB FX, USDA AMS cutouts. **Synthetic ledger**, seeded with planted scenarios, as the example customer "Prime Cut Provisions".

## Sponsor tech
- **Google DeepMind:** Gemma 4 (gemma4:e4b) runs locally for the agent's explanations and for reading paper invoices. The Gemini API is supported via `LLM_PROVIDER=gemini`.
- **MongoDB Atlas:** stores snapshots, invoices and paper-intake records, a time-series collection of market rates, and a copy of the audit log. Atlas aggregations compute receivables aging and payment-run totals, and the audit chain is re-verified from Atlas alone. Atlas is used only when `MONGODB_URI` is set.
- **Coder:** `scripts/coder_setup.sh` gives a one-command workspace setup; secrets come from Coder Secrets.

## 90-second demo script (click RESET DEMO first; run one paper invoice beforehand to warm up Gemma)
| t | Do | Say |
|---|---|---|
| 0:00 | Dashboard loads. Point at the source pills | "Live NY Fed, Treasury, ECB and USDA data. The demo customer is a meat retailer; the engine is industry-generic." |
| 0:10 | Forecast tab | "$16.3M of cash. 13 weeks, 5,000 Monte Carlo paths. The low point is week 8, against a $7.98M buffer." |
| 0:20 | Scoring tab → Halcyon row | "Four models score every receivable. CUSUM flagged Halcyon 7 invoices before its on-time rate collapsed." |
| 0:30 | Agent: "Invest all our idle cash" | "It tried $8.3M. The policy engine is plain code outside the LLM, and it **blocked** that: week 8 would breach the buffer." |
| 0:45 | Revised ladder card → Approve as Treasurer, then CFO | "$5.0M ladder: 13w $2.0M at 4.32%, 8w $2.0M, 4w $1.0M. That's about $33k over the deposit rate. Over $250k needs two people, and the agent can't approve its own proposal." |
| 0:55 | Payables tab | "Vendors are paid only on Tue/Thu and never late. $1.89M is on hold: a short shipment, an overcharge against the PO, a missing signature, a duplicate, and a vendor whose bank details changed 3 days ago. Taking the 2/10 Net 45 discount is worth 21.28% a year, versus 4.32% on T-bills." |
| 1:05 | Paper Intake → invoice 3 | "A photo of a paper invoice, read locally by Gemma 4. No warehouse signature, so it goes on HOLD." |
| 1:15 | Data Quality tab | "45 checks across 8 dimensions, tagged to DAMA, ISO 25012, BCBS 239, SOX and SR 11-7. Open critical issues cap the grade. At 20% corrupted data, gating restores POS forecast error from 7.6% to 2.8%." |
| 1:25 | Audit tab: CHAIN VERIFIED | "Every step is tamper-evident, and re-verifiable from Atlas alone. Safe enough to trust." |

## Before you submit (checklist)
- [ ] Register the team at the Coder table (if pursuing the Coder track).
- [ ] Record the 90-second screen capture. Run it locally with Ollama running; click RESET DEMO first.
- [ ] Submit on the tokens& platform by 4:30 PM (our own target is 4:00): repo link, Pages link, video, the description above.
- [ ] Screenshots are in `docs/screenshots/` (main, scoring-drawer, agent-approved, payables, intake, quality).

## Run it
```
uv sync
uv run python -m engine.pipeline
uv run uvicorn app.main:app --port 8000     # open http://localhost:8000
```
Ollama with `gemma4:e4b` provides the local LLM and vision model. `LLM_PROVIDER=none` gives a rule-based agent, `gemini` uses `GEMINI_API_KEY`, and `MONGODB_URI` turns on Atlas.
