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

I edited no files. The main risk: fixes 1 and 3 change the demo's numbers, so update the expected values in the snapshot tests before 3:15.

## Implemented checklist

Generated from `engine.quality.CHECKS` (44 checks). Pass thresholds: critical 100%, major 99%, minor 95% of records; a non-critical check within 5 points of its threshold is a warning.

| ID | Dataset | Dimension | Severity | Rule | Gates |
|---|---|---|---|---|---|
| AR-C1 | invoices | completeness | major | Every AR invoice has id, customer, currency, amount, issue and due date. | lr, beta, surv, rules, ens, cash_forecast, trends |
| CU-C1 | customers | completeness | major | Customer has name, currency, terms and credit limit. | lr, beta, surv, rules, ens, cash_forecast, trends |
| VN-C1 | vendors | completeness | major | Vendor has name, terms and remit address. | ap_schedule, payment_run, run_rate, cash_forecast |
| AP-C1 | vendor_invoices | completeness | major | Vendor invoice has number, vendor, PO, dates, amount and line items. | ap_schedule, payment_run, run_rate, cash_forecast |
| AP-C2 | vendor_invoices | completeness | critical | Receiving ticket signed by both warehouse and driver. | payment_run, ap_schedule |
| POS-C1 | pos_sales | completeness | major | Every store reports every day (no missing store-days). | sales_model, cash_forecast |
| CH-C1 | cash_history | completeness | major | Daily balance history has no missing days. | variance, cash_forecast, trends |
| MK-C1 | market | completeness | minor | Every market source fetched live this run (not cached). | tbill_ladder, fx_var, discount_hurdle, ap_price_check |
| AR-V1 | invoices | validity | critical | Amount is positive and due date is on or after issue date. | lr, beta, surv, rules, ens, cash_forecast, trends |
| AR-V2 | invoices | validity | critical | Paid date is never before the issue date. | lr, beta, surv, rules, ens, cash_forecast, trends |
| AR-V3 | invoices | validity | major | Currency is one of USD/EUR/GBP/JPY. | fx_var, cash_forecast |
| CU-V1 | customers | validity | major | Terms are 30/45/60 days, credit limit > 0, known currency. | lr, beta, surv, rules, ens, cash_forecast, trends |
| VN-V1 | vendors | validity | major | Terms 1-120 days; discount 0-10% with a window shorter than terms. | ap_schedule, discount_hurdle |
| AP-V1 | vendor_invoices | validity | critical | Amount is positive and due date is on or after invoice date. | ap_schedule, payment_run, run_rate, cash_forecast |
| AP-V2 | vendor_invoices | validity | major | Paid date is never before the invoice date. | run_rate, cash_forecast |
| POS-V1 | pos_sales | validity | critical | Sales >= 0, card share in [0,1], card settle date on/after sale date. | sales_model, cash_forecast |
| CH-V1 | cash_history | validity | critical | Balance is a finite number. | variance, cash_forecast |
| PY-V1 | payables | validity | critical | Amount > 0, due date present, category in the allowed list. | cash_forecast |
| AR-A1 | invoices | accuracy | major | USD amount equals invoice amount x FX rate at issue (within 0.5%). | fx_var, cash_forecast, lr |
| AP-A1 | vendor_invoices | accuracy | critical | Sum of lines (lb x $/lb) equals invoice total within $0.01. | ap_schedule, payment_run, run_rate, cash_forecast |
| AP-A2 | vendor_invoices | accuracy | major | Beef/pork $/lb within the USDA cutout band (beef 1.0-3.5x choice cutout, pork 1.5-8x pork cutout). | payment_run, run_rate, ap_price_check |
| PY-A1 | payables | accuracy | minor | USD items: amount_usd equals amount. | cash_forecast |
| AR-K1 | invoices | consistency | major | Due date minus issue date equals the customer's agreed terms. | lr, beta, surv, rules, ens, cash_forecast, trends |
| AP-K1 | vendor_invoices | consistency | critical | Received weight within +-3% of PO weight (catch weight). | payment_run, ap_schedule, run_rate |
| AP-K2 | vendor_invoices | consistency | critical | Billed weight does not exceed received weight (+3%). | payment_run, ap_schedule |
| AP-K3 | vendor_invoices | consistency | major | Due date minus invoice date equals the vendor master terms. | ap_schedule, cash_forecast |
| AP-K4 | vendor_invoices | consistency | minor | Payments happen only on Tuesday/Thursday runs (policy). | run_rate, variance |
| AR-T1 | invoices | timeliness | major | No issue or paid date is later than the as-of date. | lr, beta, surv, rules, ens, cash_forecast, trends |
| AP-T1 | vendor_invoices | timeliness | minor | Invoice dated within 5 days of receipt. | run_rate, cash_forecast |
| MK-T1 | market | timeliness | major | Every market source's data date is fresh (USDA cutout <= 3 business days). | tbill_ladder, fx_var, discount_hurdle, ap_price_check |
| AR-U1 | invoices | uniqueness | critical | Invoice id is unique. | lr, beta, surv, rules, ens, cash_forecast, trends |
| CU-U1 | customers | uniqueness | critical | Customer id is unique. | lr, beta, surv, rules, ens, cash_forecast, trends |
| VN-U1 | vendors | uniqueness | critical | Vendor id is unique. | ap_schedule, payment_run, run_rate, cash_forecast |
| AP-U1 | vendor_invoices | uniqueness | critical | Vendor invoice number appears once across ERP and paper. | payment_run, ap_schedule |
| AP-U2 | vendor_invoices | uniqueness | critical | No two invoices share vendor + amount + invoice date. | payment_run, ap_schedule |
| POS-U1 | pos_sales | uniqueness | critical | One row per store per day. | sales_model, cash_forecast |
| AR-I1 | invoices | integrity | critical | Invoice customer exists in the customer master. | lr, beta, surv, rules, ens, cash_forecast, trends |
| AP-I1 | vendor_invoices | integrity | critical | Invoice vendor exists in the vendor master. | ap_schedule, payment_run, run_rate, cash_forecast |
| AP-I2 | vendor_invoices | integrity | critical | Invoice references a valid PO number. | payment_run, ap_schedule |
| AP-I3 | vendor_invoices | integrity | critical | Open invoices of a vendor whose bank details changed in the last 30 days are held. | payment_run |
| AR-P1 | invoices | plausibility | minor | Invoice size within 4 robust z of the customer's usual size. | lr, rules, cash_forecast |
| POS-P1 | pos_sales | plausibility | major | Daily sales within 4 robust z of the store's same-weekday median. | sales_model, cash_forecast |
| CH-P1 | cash_history | plausibility | minor | Daily balance change within 8 robust z of typical moves. | variance |
| MK-P1 | market | plausibility | critical | Rates 0-15%, FX spot in sane ranges, USDA cutout beef $150-600/cwt and pork $50-200/cwt. | tbill_ladder, fx_var, discount_hurdle, ap_price_check |
