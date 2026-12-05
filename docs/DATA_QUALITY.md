## Quality data for Prime Cut's cash forecast

### 1. What you need
**Cash out**
- **Catch-weight lines** (cases, actual lb, $/lb). The billed weight never equals the PO weight. *Lives in: invoice, EDI 856, GS1 case labels.*
- **Price basis per line** (contract price, or USDA cutout plus an adder). Meat cost moves weekly. *Lives in: ERP PO, paper contracts.*
- **Signed receiving record** (signer, lb, temperature, rejects). You pay only for what arrived in good condition. *Lives in: paper delivery ticket, WMS.*
- **Credit memos and claims**. Short or spoiled product reduces what you pay. *Lives in: ERP AP, claims log.*
- **Vendor master** (when the 45 days start, payment method, bank details). It sets the due date and the date cash clears, and it is where fraud holds go. *Lives in: ERP.*

**Cash in**
- **POS sales by payment type, net of card fees** (about 2-3%). *Lives in: POS Z-reports, processor statements.*
- **Wholesale AR**: how many days each customer actually takes to pay, plus short-pays. *Lives in: ERP AR.*

**Controls**
- **Bank statements** (BAI2/camt.053), matched to the books every day. *Lives in: bank portal.*
- **Duplicate check, plus a hold when a vendor's bank details change** (email payment fraud). *Lives in: vendor change log.*

### 2. Have vs. missing
| Area | Status |
|---|---|
| Tue/Thu pay days with Fed holidays skipped | Built and tested. The holiday list ends 2027-11-25 |
| Three-way match on ERP invoices | Built |
| Uploaded paper invoices | **Missing** the price and duplicate checks |
| OCR warning flags | Computed, but they don't hold the invoice |
| Unknown PO number | Assumes received = billed. It should hold |
| Held invoices | Forecast at $0 forever |
| Prices | Fixed for 24 months |
| Catch weight, temperatures, credit memos, card fees, check float, bank matching | **None** |

### 3. Build before 3:15 (about 70 min)
1. **USDA beef and pork cutout prices as an invoice price check** (about 45 min). Add both to `_urls()` in `engine/data/market.py`.
   - Beef: https://mpr.datamart.ams.usda.gov/services/v1.1/reports/2453/Current%20Cutout%20Values?q=report_date=12/04/2026
   - Pork: https://mpr.datamart.ams.usda.gov/services/v1.1/reports/2498/Cutout%20and%20Primal%20Values?q=report_date=12/04/2026
   - Prices come in $/cwt: divide by 100 and strip the commas. There is no report on weekends.
   - *Demo:* "Ribeye invoiced X% over today's USDA price → flagged." The purchase forecast follows the market.
2. **FRED meat price indexes** (about 10 min; the parser already exists). Add `https://fred.stlouisfed.org/graph/fredgraph.csv?id=WPU0221`, plus APU0000703112 (ground beef) and APU0000706111 (chicken). *Demo:* a cost trend past the 45-day window, and a margin sanity check.
3. **Fix paper-invoice intake** (about 15 min, no outside data). At `app/intake_routes.py:59`, pass `po_prices` and `duplicate_of`. Hold the invoice on any OCR flag or unknown PO. *Demo:* an uploaded overcharge or duplicate gets caught. Expected values in some tests may need updating.

### 4. Regulation
- **Net 45 stands for boxed meat.** The Packers & Stockyards next-day payment rule covers only purchases of live animals: https://www.law.cornell.edu/uscode/text/7/228b
- **PACA leaves out meat but covers produce.** Produce is due within 10 days unless longer terms were agreed in writing before the sale: https://www.law.cornell.edu/uscode/text/7/499a

### Not verified
- **Date correction:** Dec 5 + 45 days = **Tue Jan 19, 2027, a valid pay day.** MLK Day is Mon Jan 18. One research result wrongly called Jan 19 MLK Day.
- PACA's 30-day maximum on written terms (eCFR could not be fetched).
- FRED titles for WPU0222 and PCU3116123116121 were inferred from their IDs, not checked.
- Card settlement and check-clearing times are industry norms, not sourced.
- Prices and line numbers come from the research agents. I did not re-fetch the prices or run the tests.

## Implemented checklist

Generated from `engine.quality.CHECKS` (45 checks: 43 core, 2 in the `meat` pack). Pass thresholds: critical 100%, major 99%, minor 95% of records; a non-critical check within 5 points of its threshold is a warning. Checks of a pack not listed in `policy.json` `industry_packs` report `n/a` with reason "pack disabled".

| ID | Pack | Dataset | Dimension | Severity | Rule | Frameworks | Gates |
|---|---|---|---|---|---|---|---|
| AR-C1 | core | invoices | completeness | major | Every AR invoice has id, customer, currency, amount, issue and due date. | DAMA: Completeness; ISO 25012: Completeness; BCBS 239: Principle 4 Completeness; SR 11-7 | lr, beta, surv, rules, ens, cash_forecast, trends |
| AR-V1 | core | invoices | validity | critical | Amount is positive and due date is on or after issue date. | DAMA: Validity; ISO 25012: Accuracy (syntactic); BCBS 239: Principle 3 Accuracy & Integrity; SR 11-7 | lr, beta, surv, rules, ens, cash_forecast, trends |
| AR-V2 | core | invoices | validity | critical | Paid date is never before the issue date. | DAMA: Validity; ISO 25012: Accuracy (syntactic); BCBS 239: Principle 3 Accuracy & Integrity; SR 11-7 | lr, beta, surv, rules, ens, cash_forecast, trends |
| AR-V3 | core | invoices | validity | major | Currency is one of USD/EUR/GBP/JPY. | DAMA: Validity; ISO 25012: Accuracy (syntactic); BCBS 239: Principle 3 Accuracy & Integrity; SR 11-7 | fx_var, cash_forecast |
| AR-I1 | core | invoices | integrity | critical | Invoice customer exists in the customer master. | DAMA: Integrity; ISO 25012: Consistency (referential integrity); BCBS 239: Principle 3 Accuracy & Integrity; SR 11-7 | lr, beta, surv, rules, ens, cash_forecast, trends |
| AR-K1 | core | invoices | consistency | major | Due date minus issue date equals the customer's agreed terms. | DAMA: Consistency; ISO 25012: Consistency; BCBS 239: Principle 3 Accuracy & Integrity; SR 11-7 | lr, beta, surv, rules, ens, cash_forecast, trends |
| AR-A1 | core | invoices | accuracy | major | USD amount equals invoice amount x FX rate at issue (within 0.5%). | DAMA: Accuracy; ISO 25012: Accuracy (semantic); BCBS 239: Principle 3 Accuracy & Integrity; SR 11-7 | fx_var, cash_forecast, lr |
| AR-T1 | core | invoices | timeliness | major | No issue or paid date is later than the as-of date. | DAMA: Timeliness; ISO 25012: Currentness; BCBS 239: Principle 5 Timeliness; SR 11-7 | lr, beta, surv, rules, ens, cash_forecast, trends |
| AR-U1 | core | invoices | uniqueness | critical | Invoice id is unique. | DAMA: Uniqueness; BCBS 239: Principle 3 Accuracy & Integrity; SR 11-7 | lr, beta, surv, rules, ens, cash_forecast, trends |
| AR-P1 | core | invoices | plausibility | minor | Invoice size within 4 robust z of the customer's usual size. | DAMA: Reasonability; ISO 25012: Credibility; SR 11-7 | lr, rules, cash_forecast |
| CU-C1 | core | customers | completeness | major | Customer has name, currency, terms and credit limit. | DAMA: Completeness; ISO 25012: Completeness; BCBS 239: Principle 4 Completeness; SR 11-7 | lr, beta, surv, rules, ens, cash_forecast, trends |
| CU-V1 | core | customers | validity | major | Terms are 30/45/60 days, credit limit > 0, known currency. | DAMA: Validity; ISO 25012: Accuracy (syntactic); BCBS 239: Principle 3 Accuracy & Integrity; SR 11-7 | lr, beta, surv, rules, ens, cash_forecast, trends |
| CU-U1 | core | customers | uniqueness | critical | Customer id is unique. | DAMA: Uniqueness; BCBS 239: Principle 3 Accuracy & Integrity; SR 11-7 | lr, beta, surv, rules, ens, cash_forecast, trends |
| VN-C1 | core | vendors | completeness | major | Vendor has name, terms and remit address. | DAMA: Completeness; ISO 25012: Completeness; BCBS 239: Principle 4 Completeness; SOX/IPE; SR 11-7 | ap_schedule, payment_run, run_rate, cash_forecast |
| VN-V1 | core | vendors | validity | major | Terms 1-120 days; discount 0-10% with a window shorter than terms. | DAMA: Validity; ISO 25012: Accuracy (syntactic); SOX/IPE | ap_schedule, discount_hurdle |
| VN-U1 | core | vendors | uniqueness | critical | Vendor id is unique. | DAMA: Uniqueness; BCBS 239: Principle 3 Accuracy & Integrity; SOX/IPE; SR 11-7 | ap_schedule, payment_run, run_rate, cash_forecast |
| AP-C1 | core | vendor_invoices | completeness | major | Vendor invoice has number, vendor, PO, dates, amount and line items. | DAMA: Completeness; ISO 25012: Completeness; BCBS 239: Principle 4 Completeness; SOX/IPE; SR 11-7 | ap_schedule, payment_run, run_rate, cash_forecast |
| AP-C2 | core | vendor_invoices | completeness | critical | Receiving ticket signed by both warehouse and driver. | DAMA: Completeness; ISO 25012: Completeness; SOX/IPE | payment_run, ap_schedule |
| AP-V1 | core | vendor_invoices | validity | critical | Amount is positive and due date is on or after invoice date. | DAMA: Validity; ISO 25012: Accuracy (syntactic); BCBS 239: Principle 3 Accuracy & Integrity; SOX/IPE; SR 11-7 | ap_schedule, payment_run, run_rate, cash_forecast |
| AP-V2 | core | vendor_invoices | validity | major | Paid date is never before the invoice date. | DAMA: Validity; ISO 25012: Accuracy (syntactic); BCBS 239: Principle 3 Accuracy & Integrity; SOX/IPE; SR 11-7 | run_rate, cash_forecast |
| AP-A1 | core | vendor_invoices | accuracy | critical | Sum of lines (lb x $/lb) equals invoice total within $0.01. | DAMA: Accuracy; ISO 25012: Accuracy (semantic); BCBS 239: Principle 3 Accuracy & Integrity; SOX/IPE; SR 11-7 | ap_schedule, payment_run, run_rate, cash_forecast |
| AP-A2 | meat | vendor_invoices | accuracy | major | Beef/pork $/lb within the USDA cutout band (beef 1.0-3.5x choice cutout, pork 1.5-8x pork cutout). | DAMA: Accuracy; ISO 25012: Accuracy (semantic); SOX/IPE | payment_run, run_rate, ap_price_check |
| AP-K1 | meat | vendor_invoices | consistency | critical | Received weight within +-3% of PO weight (catch weight). | DAMA: Consistency; ISO 25012: Consistency; SOX/IPE | payment_run, ap_schedule, run_rate |
| AP-K2 | core | vendor_invoices | consistency | critical | Billed weight does not exceed received weight (+3%). | DAMA: Consistency; ISO 25012: Consistency; SOX/IPE | payment_run, ap_schedule |
| AP-K3 | core | vendor_invoices | consistency | major | Due date minus invoice date equals the vendor master terms. | DAMA: Consistency; ISO 25012: Consistency; BCBS 239: Principle 3 Accuracy & Integrity; SOX/IPE; SR 11-7 | ap_schedule, cash_forecast |
| AP-K5 | core | vendor_invoices | consistency | major | Billed unit price within 2% of the PO contract price (PRICE_VARIANCE). | DAMA: Consistency; ISO 25012: Consistency; SOX/IPE | payment_run, ap_schedule, run_rate |
| AP-K4 | core | vendor_invoices | consistency | minor | Payments happen only on Tuesday/Thursday runs (policy). | DAMA: Consistency; ISO 25012: Consistency; BCBS 239: Principle 3 Accuracy & Integrity; SOX/IPE | run_rate, variance |
| AP-U1 | core | vendor_invoices | uniqueness | critical | Vendor invoice number appears once across ERP and paper. | DAMA: Uniqueness; SOX/IPE | payment_run, ap_schedule |
| AP-U2 | core | vendor_invoices | uniqueness | critical | No two invoices share vendor + amount + invoice date. | DAMA: Uniqueness; SOX/IPE | payment_run, ap_schedule |
| AP-I1 | core | vendor_invoices | integrity | critical | Invoice vendor exists in the vendor master. | DAMA: Integrity; ISO 25012: Consistency (referential integrity); BCBS 239: Principle 3 Accuracy & Integrity; SOX/IPE; SR 11-7 | ap_schedule, payment_run, run_rate, cash_forecast |
| AP-I2 | core | vendor_invoices | integrity | critical | Invoice references a valid PO number. | DAMA: Integrity; ISO 25012: Consistency (referential integrity); SOX/IPE | payment_run, ap_schedule |
| AP-I3 | core | vendor_invoices | integrity | critical | Open invoices of a vendor whose bank details changed in the last 30 days are held. | DAMA: Integrity; ISO 25012: Consistency (referential integrity); SOX/IPE | payment_run |
| AP-T1 | core | vendor_invoices | timeliness | minor | Invoice dated within 5 days of receipt. | DAMA: Timeliness; ISO 25012: Currentness; BCBS 239: Principle 5 Timeliness; SR 11-7 | run_rate, cash_forecast |
| POS-V1 | core | pos_sales | validity | critical | Sales >= 0, card share in [0,1], card settle date on/after sale date. | DAMA: Validity; ISO 25012: Accuracy (syntactic); BCBS 239: Principle 3 Accuracy & Integrity; SR 11-7 | sales_model, cash_forecast |
| POS-C1 | core | pos_sales | completeness | major | Every store reports every day (no missing store-days). | DAMA: Completeness; ISO 25012: Completeness; BCBS 239: Principle 4 Completeness; SR 11-7 | sales_model, cash_forecast |
| POS-U1 | core | pos_sales | uniqueness | critical | One row per store per day. | DAMA: Uniqueness; BCBS 239: Principle 3 Accuracy & Integrity; SR 11-7 | sales_model, cash_forecast |
| POS-P1 | core | pos_sales | plausibility | major | Daily sales within 4 robust z of the store's same-weekday median. | DAMA: Reasonability; ISO 25012: Credibility; SR 11-7 | sales_model, cash_forecast |
| CH-C1 | core | cash_history | completeness | major | Daily balance history has no missing days. | DAMA: Completeness; ISO 25012: Completeness; BCBS 239: Principle 4 Completeness; SOX/IPE; SR 11-7 | variance, cash_forecast, trends |
| CH-V1 | core | cash_history | validity | critical | Balance is a finite number. | DAMA: Validity; ISO 25012: Accuracy (syntactic); BCBS 239: Principle 3 Accuracy & Integrity; SOX/IPE; SR 11-7 | variance, cash_forecast |
| CH-P1 | core | cash_history | plausibility | minor | Daily balance change within 8 robust z of typical moves. | DAMA: Reasonability; ISO 25012: Credibility | variance |
| PY-V1 | core | payables | validity | critical | Amount > 0, due date present, category in the allowed list. | DAMA: Validity; ISO 25012: Accuracy (syntactic); BCBS 239: Principle 3 Accuracy & Integrity; SOX/IPE; SR 11-7 | cash_forecast |
| PY-A1 | core | payables | accuracy | minor | USD items: amount_usd equals amount. | DAMA: Accuracy; ISO 25012: Accuracy (semantic); BCBS 239: Principle 3 Accuracy & Integrity; SOX/IPE; SR 11-7 | cash_forecast |
| MK-T1 | core | market | timeliness | major | Every market source's data date is fresh (USDA cutout <= 3 business days). | DAMA: Timeliness; ISO 25012: Currentness; BCBS 239: Principle 5 Timeliness; SR 11-7 | tbill_ladder, fx_var, discount_hurdle, ap_price_check |
| MK-C1 | core | market | completeness | minor | Every market source fetched live this run (not cached). | DAMA: Completeness; ISO 25012: Completeness; BCBS 239: Principle 4 Completeness; SR 11-7 | tbill_ladder, fx_var, discount_hurdle, ap_price_check |
| MK-P1 | core | market | plausibility | critical | Rates 0-15%, FX spot in sane ranges, USDA cutout beef $150-600/cwt and pork $50-200/cwt. | DAMA: Reasonability; ISO 25012: Credibility; SR 11-7 | tbill_ladder, fx_var, discount_hurdle, ap_price_check |
