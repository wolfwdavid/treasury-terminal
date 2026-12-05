# Chinatown counter assistant
## Field research and implementation brief

This is a proposed Finance Ops product for the Agentic Finance Hack. Start with one Manhattan Chinatown storefront run by its owners, sometimes a husband and wife, with no checkout system. The research question is whether a phone placed beside the counter can build a useful, trustworthy history while the owners sell, buy stock, and talk to customers as usual.

### The people behind the problem

“I’ve been doing this since 1997,” one owner told the team. Another described opening a second store in Brooklyn’s Chinatown and later closing it. Start a presentation with those stories. Attribute them to separate conversations. The interviews establish neither the cause of the closure nor that software could have prevented it.

One experienced buyer described in the research notes has around 30 years of experience. The notes describe purchasing decisions that depend on quality, color, and customer preferences. Someone taking over could inherit a supplier list and still have little idea which products to order. A history of purchases and subsequent sales can reveal patterns. An owner’s own explanation, when offered, can preserve the reason behind a choice. Keep those two kinds of evidence distinguishable.

Owners raised economic turnover, parking, and uncertainty around succession. One reported having no problem at all. Respect that answer. The product has to earn its place on the counter by helping with a decision the owners already make. Language barriers came up directly. A workflow that requires correcting everything in English would shift the work back onto the people the product serves.

### What the team heard

| Topic | Evidence from the supplied interview synthesis | Product implication to test |
| --- | --- | --- |
| Sales and cash | Interview notes mention cash transactions, cash counters, bank payments, and experience-based sales forecasts. | Can the phone capture enough completed exchanges to produce a useful daily total? |
| Stock and suppliers | Buyers consider quality, color, and preferences. Some businesses source goods from China and use Chase for supplier payments. | Can an owner recall an order, its delivery date, and which details the supplier actually confirmed? |
| Financial obligations | Rent falls on fixed dates. Timing of income and outgoings matters. | Combine reviewed sales with opening cash and dated obligations to answer an affordability question. |
| Operations | The wider set of interviews mentions part-time workers, managers, multiple locations, in-house systems, and Chowbus. | Start with the owner-only, no-checkout segment. Avoid assuming every Chinatown business fits it. |
| Continuity | A buyer has decades of experience and succession is uncertain. | Let a successor trace a decision to a purchase, a sales pattern, or the owner’s stated preference. |
| Neighborhood | Owners mentioned fees, government policy, parking, customer traffic, and competition from other neighborhoods. | Sales trends can document when conditions changed. Establishing the cause requires other evidence. |

These are qualitative findings. The team supplied a synthesis, without a sample size or interview transcripts. Treat forecasting difficulty, losses from duplicate orders, willingness to record, and willingness to pay as hypotheses. The handwritten figures referenced in the notes (8–9%, 3%, seven stores, and five to ten years) need clarification before public use.

### Public evidence for the pitch

| Geography and period | Finding | What it supports |
| --- | --- | --- |
| Manhattan Chinatown, winter and spring 2022 | Among 215 merchants surveyed, 22% reported 21 or more years in business, 52% reported zero to two full-time employees, and 32% selected access to financing as a resource that would help them grow. | Local evidence of long tenure, small teams, and interest in financing. The employment band includes firms with employees. [NYC Small Business Services, p. 7](https://home4.nyc.gov/assets/sbs/downloads/pdf/neighborhoods/avenyc-cdna-chinatown.pdf#page=7) |
| United States, 2024 | The Census Bureau counted 32 million businesses without paid employees and $1.8 trillion in receipts across industries. | Owner-run businesses have economic weight. The figure includes many businesses outside storefront retail and should not be used as the addressable market. [Census Bureau](https://www.census.gov/newsroom/press-releases/2026/characteristics-of-employer-and-nonemployer-business-owners.html) |
| United States, 2025 | Cash accounted for about one in five in-person payments. | Cash exchanges still matter. Measure the payment mix separately at each pilot shop. [Federal Reserve, 2026 Diary, p. 8](https://frbservices.org/wp-content/uploads/2026-diary-consumer-payments-choice.pdf#page=8) |
| United States, March 2026 | In a Chase survey of about 1,000 small-business owners, 70% were early in planning or had no formal succession plan. | Succession is a broader concern. Local interviews provide the detail about what knowledge could be lost. [Chase survey and methodology](https://media.chase.com/news/local-snapshot-succession-survey) |
| United States, lending guidance | Lenders may ask for cash-flow statements, profit and loss statements, and other financial records. | Reviewed operating history can help prepare those materials. The product has no demonstrated effect on loan approvals, rates, or sale prices. [SBA credit application guidance](https://legacy.sba.gov/blog/how-have-stand-out-business-credit-application) |

### What belongs on the counter

Use a plugged-in phone aimed at the transaction area. During an owner-controlled session it can observe item and cash handoffs and hear orders. A sale should never require tapping a button, scanning a barcode, dictating a note, or producing a receipt. Make the current recording state obvious and pause readily accessible. For development and judging, stage the interactions with consenting participants and synthetic financial records. Before any field deployment, resolve consent, notices, retention, and access for the actual shop setting. Keep raw media retention minimal and owner-controlled.

Use short spoken answers, large totals, and one place to review uncertain events. Support Cantonese, Mandarin, English, and switches within an exchange. Preserve the original wording alongside a translation when it matters, especially for numbers, product names, quantities, and dates. Test Cantonese and Mandarin independently with fluent speakers. An English translation alone cannot establish that either language works reliably.

### Decisions the bot must model

| Counter event | Write to the history | Effect on money |
| --- | --- | --- |
| Customer asks the price of a vase and leaves | At most a price inquiry | Zero sales |
| Customer hears $20, pays, and takes the vase | One sale with linked evidence and amount | Count $20 once |
| Handoff is visible but the price is inaudible | Possible sale with unknown amount | Show separately until reviewed |
| Owner requests six trays for Friday on a call | Supplier order, six trays requested. Track confirmation separately | Record a commitment when supported. A request alone is no payment |
| Customer asks to reserve two orchids and the owner agrees | Reservation and pickup date | Count revenue only when payment is evidenced |
| Owner corrects a mistaken $50 entry to $15 | Preserve original evidence and dated correction | Recompute totals and downstream views |

A supplier order, delivery, invoice, and payment can describe one purchase at different stages. Link them so they cannot count as four cash outflows. Reprocessing the same clip or retrying an upload must produce a single event. An absent supplier voice leaves confirmation unknown. Preserve ambiguity when overlapping voices, off-camera handoffs, or translation errors change the meaning.

### Business value over time

**Daily business intelligence.** Answer what sold today, what is due Friday, and which items appear to sell through before a holiday. Show the time covered and unresolved events next to each total. A camera pointed away for an hour creates a gap. Distinguish sales, available cash, and profit. Profit also needs costs and expenses.

**Theft and loss.** Reconcile opening stock, deliveries, recorded sales, returns, spoilage, and a closing count. For a mismatch, show what the owners can check. A shortage may stem from a short delivery, an unobserved sale, a counting error, or theft. Help owners document discrepancies without identifying or scoring people as suspects. Any claim of reduced losses needs a pilot baseline.

**Succession and a future sale.** With permission, let a family successor retrieve supplier terms, seasonal buying patterns, and explanations the owner shared. For a prospective buyer, export a dated, owner-reviewed summary with coverage gaps and reconciliation status. This could make diligence easier and the business history more credible. Valuation effects remain untested.

**Access to financing.** Give owners control over whether to share a monthly sales and obligations summary with a lender. Identify estimated, owner-confirmed, and bank-reconciled figures. A future lender integration could help an owner seek or compare offers. The demo should neither promise financing nor present counter observations as audited books.

**Neighborhood economy.** Owner-operated shops sustain supplier relationships and serve local customers. If merchants choose to contribute aggregate summaries later, a business association could use them to examine sales changes during street works or delivery disruptions. Any such comparison needs dates, coverage, and context. Individual recordings and shop-level finances stay outside that use case.

### First build in Treasury Terminal

Read the repository README and trace the existing payment, snapshot, and UI paths before editing. The supplied Prime Cut Provisions dataset models six butcher shops and wholesale receivables. Keep it available. Add a distinct Chinatown demo with one synthetic shop and clearly labeled sample balances, bills, and media. Avoid carrying meat-specific units, payment days, or corporate approval roles into this shop without evidence.

1. **Build the counter history first.** Define event ID, observed time, event type, item, quantity and unit, amount and currency, language, source reference, review state, and any correction. Use nullable values for missing evidence. Attach supplier and due date only when known. Start with staged audio/video clips and fixture events so the rest of the team can work in parallel. Label prerecorded, scripted, and live paths visibly.
2. **Connect capture and review.** Extend FastAPI and the plain web UI. Inspect `app/intake_routes.py` and `engine/intake/` for reusable upload and validation patterns. The existing intake handles invoice images. Verify the complete new audio/video path separately. Present a single counter view with a capture control, confirmed total, unresolved event count, and spoken question entry.
3. **Make answers traceable.** Look up reviewed events for sales and supplier questions. Calculate money in deterministic code. Use the model to interpret speech and explain retrieved facts. Link each answer to its supporting records. Return the missing input when a question cannot be answered.
4. **Connect one finance decision.** Inspect `engine/forecast/`, `engine/ap/`, and the snapshot boundary in `engine/pipeline.py`. For “Can I afford this order before rent?”, start with dated available cash, add expected settled receipts, and subtract obligations through rent day. Show the proposed order once, the projected balance after rent, and the assumptions. Preserve the repo’s simulated-money behavior.
5. **Deliver the demo through the normal app.** Document setup next to the implementation, include a repeatable demo reset, run `uv run pytest -q`, and exercise the counter screen on a phone-sized viewport. Report which languages and capture modes were tested. Forecasting, ledger integrity, and a working owner-facing interaction take precedence over a dense dashboard.

### Acceptance walkthrough

Use a fictional flower shop. Begin with $500 available cash before the staged encounters. Stage one $20 completed cash sale, one $30 price inquiry, one unclear handoff, and a spoken request for six trays. The counter should show $20 in confirmed sales, one unresolved possible sale, and six trays requested. Replay the source and verify the total still reads $20. Ask the question in Cantonese, repeat in Mandarin, and test one mixed-language exchange.

Add $400 rent due Friday. The owner considers a new $150 supplier purchase payable before Friday. With no other cash movements, projected cash after rent and the purchase is **negative $30** ($500 + $20 − $400 − $150). Show the $30 shortfall and why the unclear sale was excluded. Remove the opening balance and verify the agent asks for it. Ensure a missing fact cannot silently become zero.

Close the demo by handing the phone to the other owner. They should be able to tell what sold, what was ordered, whether delivery was confirmed, and whether the purchase fits before rent. A question about why the owner chose a specific color should retrieve an actual explanation or acknowledge that none was recorded.

### Field validation and claims

Start with the owners’ stories. Ask how they chose their first supplier, what their partner notices that they miss, and what they would want a future owner to know. Ask permission before recording a story or quoting it publicly. Then observe a cash sale and a supplier order from the spot where the phone could realistically sit.

Compare the event history with an independently observed shift. Report completed sales captured, false sales from inquiries, exact amounts recovered, missed orders, mistaken supplier confirmations, and minutes spent correcting records. Break results out by language and noise conditions. Ask which answer changed a real decision and whether the owners would leave the phone there tomorrow. Accuracy, theft reduction, financing outcomes, and successor usefulness remain open questions until measured.

### Spoken pitch

“I’ve been doing this since 1997,” one Chinatown owner told us. Another told us about opening a second shop in Brooklyn and having to close it. Behind those counters are decades of judgment about what sells, what to buy, and who delivers on time.

We’re building a phone-based assistant for shops run by the owners themselves. It sits beside the counter and is designed to understand Cantonese, Mandarin, and English. As the owners sell and order stock, it builds a history they can check in their own language. Today that helps answer, “Did we order more?” and “Can we afford it before rent?” Over time, it gives them a record to investigate missing stock, bring to a lender, show a buyer, or hand to whoever opens the shop next.
