# Reconciliation guide: figures added in release R-2026-12-08b

Audience: analysts who need to reproduce the new dashboard figures independently. In this release the new sections
are **not** in the Excel audit downloads, the generated Excel workbook or saved-analysis records (open client question
Q-12). Every input they use is, however, available, and every figure follows from a short definition. Nothing below
introduces a calculation that is not already in the validated or approved methodology.

## 1. Inputs

| Input | Where | Use |
|---|---|---|
| **Loans sheet** of any audit download of the analysis (e.g. the *Prepayments, liquidations and loss severity* section) | Dashboard → Download audit (.xlsx) | Every bank figure. One row per loan of the lender, with: `GrossApproval`, `FirstDisbursementDate`, `PaidInFullDate`, `ChargeOffDate`, `GrossChargeOffAmount`, `TermInMonths`, `NaicsCode`, `NaicsDescription`, `LoanStatus`, `AsOfDate`, and the application's flags `Eligible (Y/N)`, `In analysis population (Y/N)`, `Vintage (year of FirstDisbursementDate …)`, `Paid-in-full year (YEAR(PaidInFullDate), any status …)`, `NaicsDescription is N/A (Y/N)` |
| **Public SBA 7(a) FOIA files** of the same release (the files named in the audit download's README and the dashboard's data-quality section) | SBA FOIA | Every SBA benchmark figure |
| **Generated Excel workbook** of the lender | Dashboard → Excel workbook | Cross-check: `ChargeOffsByVintage` (bank static pool), `ChgOffs_byNAICs&ChgOffYr` (balance at year-end by industry), `CumPrepayments` |
| **Independent recompute scripts** in the repository | `acceptance/` | Reproduce the SBA figures from the FOIA files (section 8) |

Population of every bank figure: loans with `In analysis population = Y` (eligible and, under an analysis horizon,
approved in the window). Date exceptions (a disbursement, payoff or charge-off dated after the AsOfDate) are in no
cell, exactly as in the static pool.

## 2. Static pool cells (unchanged, validated)

For vintage V (= YEAR(FirstDisbursementDate)) and calendar year Y:

- Orig(V) = SUMIFS(GrossApproval, Vintage = V)
- PIF$(V, Y) = SUMIFS(GrossApproval, Vintage = V, Paid-in-full year = Y)
- CO$(V, Y) = SUMIFS(GrossChargeOffAmount, Vintage = V, YEAR(ChargeOffDate) = Y), **any LoanStatus**

Use YEAR(ChargeOffDate) from the date column for CO$, not the Loans sheet's "Charge-off year" column: that column
is the status-based charge-off year of the PerformanceSummary measures (LoanStatus CHGOFF only), whereas the static
pool (`ChargeOffsByVintage` FOIA!AQ) takes every loan with a ChargeOffDate. Paid-in-full year is any status in both.

These equal the Workbook tables on the dashboard and the `ChargeOffsByVintage` sheet. Paid-in-full dates before 2005
are not in the SBA data (such loans carry a 2005 date): the existing warnings apply.

## 3. Loan age and cumulative shares (approved, client decision 2)

- Loan age k = Y − V (k = 0 is the calendar year of first disbursement, a partial year).
- Cumulative prepayment share s(V, k) = Σ PIF$(V, Y) for Y ≤ V + k, ÷ Orig(V).
- Cumulative loss share = Σ CO$(V, Y) for V ≤ Y ≤ V + k, ÷ Orig(V).

**Pooled curve** (weighted_observed, partial year excluded, minimum 5 contributing vintages):
- Last complete year C = last observed year (the AsOfDate year) − 1. The approved method ("partial year excluded") always drops the last observed year, even for an AsOfDate of 31 December; all current releases end before 31 December, so that year is partial.
- Vintage V contributes at age k when V + k ≤ C.
- Pooled share at k = Σ over contributing V of cumulative $ through V + k, ÷ Σ over contributing V of Orig(V).
- Ages with fewer than 5 contributing vintages are calculated but not displayed (the page says which).
- Indicators: "Includes pre-2005 vintages" when a contributing vintage is before 2005; "Payoffs dated 2005 —
  understated" when some contributing V has V + k < 2005.

## 4. Implied CPR (R-17)

CPR = 1 − (1 − s)^(1 / k), with s the cumulative prepayment share of section 3 at loan age k:
- each vintage: s = s(V, k); pooled: s = the pooled share at k (the displayed curve point).
- No value (reason shown instead): k = 0 ("no seasoning"); V + k = AsOfDate year when the AsOfDate is not 31 December
  ("partial year — not annualized"); Orig = 0 ("no originations"); s < 0 or s > 1 ("invalid share"); a suppressed
  pooled point. s = 1 gives 100%.
- Excel check for one cell: `=1-(1-s)^(1/k)`.

## 5. NAICS N/A and missing exclusion (approved, client decision 1)

- Industry views list only loans with `NaicsDescription is N/A = N` and a non-blank description.
- Industry shares = industry original amount ÷ the original amount of classified loans.
- Reconciling line on each view: classified + excluded = portfolio total (count and original amount): SUMIFS over the
  Loans sheet with `NaicsDescription is N/A` = Y and = N.
- SBA industry comparisons use the lender's industries **without** N/A and missing.
- Where N/A is still included (the confirmed "All SBA 7(a) industry-matched" groups of the Benchmark tab and Executive
  scorecard, the SBA side of the CRE / Non-CRE comparison, Compare Lenders benchmark columns, Excel workbook, audit
  downloads, saved analyses), the page says so. The bank's portfolio-level static pool, loan-age curves and Implied CPR
  include the bank's N/A loans (portfolio totals are preserved).

## 6. CRE / Non-CRE (approved, client decision 5)

CRE = `TermInMonths` > 120; Non-CRE = the rest. Each group's figures are the existing figures over its loans:
SUMIFS(..., TermInMonths, ">120") and SUMIFS(..., TermInMonths, "<=120"); CRE + Non-CRE = total.

## 7. Prepayments, By industry for any year (R-18)

Same roll-forward as the annual table, per industry: Balance_end(Y) = Balance_end(Y−1) + Orig(Y) − COorig(Y) −
PIForig(Y); opening(Y) = Balance_end(Y−1); paid-in-full rate = PIForig(Y) ÷ opening(Y); liquidation rate =
COorig(Y) ÷ opening(Y); loss severity = COamt(Y) ÷ COorig(Y). The balance at year-end equals the workbook sheet
`ChgOffs_byNAICs&ChgOffYr` (section "Balance at Year-End").

## 8. SBA benchmark figures (triangles, loan-age curves, Implied CPR, prepayment benchmark)

Population: every eligible SBA 7(a) loan of the release (the application's eligibility rule, the same as the Loans
sheet's `Eligible` column), all approval years, whose `NaicsDescription` is one of the lender's industries other than
N/A and missing. The cells, curves and CPR then follow sections 2–4 and 7 on that population.

Scripts (from the repository root, `FBX_APP_DATA` set to a scratch folder; each exits 1 on any difference):

| Figure | Script |
|---|---|
| Bank loan-age curves | `acceptance/prepayment/validate_loan_age.py OUT.json` |
| SBA triangles | `acceptance/prepayment/validate_benchmark_static_pool.py RELEASE OUT.json --lender CERT NAME STATE` |
| SBA section (triangles, loan age) | `acceptance/prepayment/validate_benchmark_analysis.py RELEASE OUT.json --lender CERT NAME STATE` |
| Bank CRE / Non-CRE | `acceptance/cre/validate_bank_cre.py` |
| NAICS exclusion and reconciling lines | `acceptance/naics/validate_naics_exclusion.py` |
| Implied CPR | `tests/test_implied_cpr.py` (recomputes every bank and SBA cell of United Business Bank from the triangle cells) |

## 9. Worked check (United Business Bank, CA, cert 57716, release 2026-09-30)

| Figure | Value |
|---|---|
| Bank vintage 2020, k = 1 | Implied CPR 10.87% |
| Bank vintage 2015, k = 5 | 13.42% |
| Bank pooled, k = 5 | cumulative 49.14% → CPR 12.65% |
| SBA pooled, k = 5 (N/A excluded, 379 industries) | CPR 10.05% (8.81% with N/A included, 380 industries) |
