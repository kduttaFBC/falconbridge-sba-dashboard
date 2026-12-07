# FalconBridge SBA FOIA application: master execution plan

This is the authoritative development document for the FOIA application. Every change is planned, tracked and accepted here. Detailed evidence lives in the investigation reports under `reports/`, which Git ignores because they quote confidential FalconBridge workbooks and loan-level data.

- **Owner:** FalconBridge (product owner: K. Dutta)
- **Last updated:** 2026-12-06

## 1. Governing rules (apply to every milestone)

1. **No push, staging provisioning or deployment** without the owner's separate authorization for that step.
2. **Validated calculations are preserved.** These must stay cell-for-cell identical unless a client decision recorded here changes them:
   - existing headline, vintage, industry, benchmark (Orig_v2), static pool and Lending Activity figures;
   - generated workbooks and audit downloads.
3. **No invented business rules.** Only methodology confirmed by the client (section 3) is implemented. Open questions stay in section 4 until decided.
4. **No reproduction of workbook errors.** Formula defects found in FalconBridge or reference workbooks are corrected and disclosed (the D-1 precedent of 5 November 2026), never copied.
5. **Data protection:**
   - borrower names, streets, cities and ZIP codes never appear in any output or download;
   - loan-level evidence and confidential workbooks never enter Git.
6. **Download logging and the memory guard (2 GB instance) are kept.** New analytics must not duplicate the FOIA dataset.
7. **Workstreams stay separate.** Prepayment work runs on its own branch, separate from the SOUP 2026 release and from uncommitted work on other branches.
8. **On hold:** Investor Intelligence and Statistical Peer Benchmarking.

## 2. Repository and release status (verified 2026-12-06)

| Item | State |
|---|---|
| origin/main | `820a31f`: memory-optimization release (pushed). Production version not verifiable from the repository (no hostname recorded; `/healthz` carries no version); owner to confirm. |
| eligibility-audit | `b6be16d` (ae685a3 + b6be16d: eligibility reconciliation, section audit downloads, traceability, P-03, D-01, public-mode downloads). Plus **15 uncommitted files** (client-friendly refusal messages, version notice, C-3/C-4/C-5 wording) awaiting the owner's approval to commit. These are left untouched in their worktree, with a backup patch kept outside Git. |
| prepayment-analytics | New branch: origin/main `820a31f` with `b6be16d` merged (clean merge, `9bc5128`). Worktree `falconbridge-sba-generator-prepay`. |

## 3. Client-confirmed methodology: prepayment and liquidation (confirmed 2026-12-06)

For a population of loans, keyed by industry (NaicsDescription) and calendar year Y:

| # | Measure | Rule |
|---|---|---|
| C-1 | Prepayment | Every loan with a PaidInFullDate counts, including payoffs at or after maturity |
| C-2 | Estimated balance | `Balance_end(Y) = Balance_end(Y−1) + Orig(Y) − COorig(Y) − PIForig(Y)`, where Orig = GrossApproval of loans with YEAR(FirstDisbursementDate) = Y; COorig = GrossApproval of loans with YEAR(ChargeOffDate) = Y; PIForig = GrossApproval of loans with YEAR(PaidInFullDate) = Y. A running roll-forward of original amounts with no scheduled paydown. `Opening(Y) = Balance_end(Y−1)`. |
| C-3 | Annual paid-in-full rate | `PIForig(Y) / Opening(Y)` |
| C-4 | Cumulative prepayment rate | Cumulative paid-in-full original amount of a vintage ÷ that vintage's original amount |
| C-5 | Liquidation rate | `COorig(Y) / Opening(Y)`: the original amount, not the charge-off amount |
| C-6 | Loss severity | `COamount(Y) / COorig(Y)`: GrossChargeOffAmount ÷ original amount of the loans charged off in Y |
| C-7 | Partial year | Shown as observed, labelled with the months covered; **never annualized** |
| C-8 | Benchmark | All eligible SBA 7(a) loans in the lender's industries. The $350,000 and term overlays are optional, and wait for U-3 and U-4. |
| C-9 | Past-maturity data | "Treat like paid in full" in principle. **Not implemented** until U-2 specifies it. |

**Existing validated rules applied unchanged**
- **Eligibility** (`source_data.exclusion_reason`): LoanStatus present and not CANCLD, with a FirstDisbursementDate.
- **F4 date exceptions:** a year holds a loan only if its disbursement, and the event for payoff or charge-off years, is on or before the AsOfDate. Other records are reported as date exceptions.
- **Industry "N/A"** is included as its own industry, as in the hidden workbook tabs.

**Implementation notes, not new rules**
- **Where the roll-forward starts:** it starts with the earliest vintage present, so every origination whose payoff or charge-off is subtracted is also added.
- **Loans paid off in the year they were made** enter that year's numerator but never an opening balance. This is a property of C-2, and it is disclosed.
- **Cumulative prepayment** uses PaidInFullDate (as the static pool does). A check confirms it equals the status-based CumPrepayments sheet.

## 4. Unresolved decisions (not implemented)

| ID | Decision | Current handling |
|---|---|---|
| U-1 | Multi-year aggregation: balance-weighted vs arithmetic mean; opening vs year-end balances; window; whether the partial year is included | No pooled "Total" figures shown. Annual figures only. |
| U-2 | Past-maturity payoff inference (C-9): the date, grace period, scope (analytics vs headline status), term-0 loans, charge-offs without a date, paid-in-full dates before disbursement, and pre-2005 missing dates | Published dates only. Candidates counted and disclosed. |
| U-3 | $350,000 boundary: the benchmark uses ≤ $350,000 = Small; the Lending Activity KPI uses < $350,000 | No size overlay on the prepayment analytics |
| U-4 | CRE term rule: the workbook uses > 120 months (D-06 direction of 2026-12-04); the client described > 15 years as real estate | No term overlay on the prepayment analytics |
| U-5 | Approval-year filter for the prepayment benchmark | None applied (C-8 "all eligible loans"). Orig_v2 (FY2000+) is unchanged. |
| U-6 | Display of years before 2006 (the public data has no PaidInFullDate before 2005) | Table: grey rows with a caveat. Charts start in 2006. |
| U-7 | Analysis horizon and the prepayment benchmark: the release grid has no approval-date dimension | Under a horizon the lender cohort is shown alone, with a note. The benchmark is shown for Full history. |
| D-01 to D-13 | Existing client decision register | See `reports/investigation_2026-12-04/Prepayment_Analytics_Decision_and_Implementation_Plan_2026-12-06.md`, Part B |

## 5. Phase 1 milestones: prepayment and liquidation analytics

| Milestone | Scope | Acceptance criteria | Status |
|---|---|---|---|
| M0 | Branch, backup of uncommitted eligibility work, baseline full test suite, this document | Branch created; backup checksummed; baseline suite recorded | done: baseline 492 passed, 1 failure (missing local link to validated outputs; fixed). |
| M1 | Calculation engine `webapp/prepayment.py` (pure functions: grid, add, rates, cumulative, panel) | Unit tests on hand-computed loans: roll-forward, same-year events, F4 exceptions, partial year, empty years. Engine equals FalconBridge's FinWise ChgOffs and CumPrepayments values except the documented template defects, which equal their corrected values. | done: `tests/test_prepayment.py`, 9 tests. FinWise oracle passes (more than 40,000 cells), with the D-1 cells equal to their corrected values. |
| M2 | Release-wide industry grid: one streaming pass, cached per release, no loan-level copy | Grid file ≤ 5 MB per release; peak memory ≤ 80 MiB above baseline; Orig_v2 cache bytes unchanged | done: 2.9 MB per release, 9 s pass, peak memory +21 to +24 MiB; Orig_v2 cache untouched |
| M3 | Independent validation | (a) Engine with no industry filter vs Ricky's benchmark workbook (June 2026 release): every difference classified as a workbook formula defect, an import defect or a methodology difference, with 0 unexplained. (b) United Business Bank: lender engine vs its generated workbook's hidden ChgOffs and CumPrepayments, recalculated independently in LibreOffice. (c) UBB's industry-matched benchmark vs Ricky's industry rows. | done: (a) 16,230 cells, 0 unexplained (`acceptance/prepayment/validate_benchmark_workbook.py`); (b) UBB 126,067 + 1,179 cells, 0 differences (`validate_lender_workbook.py`); (c) UBB's 120 industry rows in the workbook: every difference is M or M+F-13 |
| M4 | Dashboard panel (Analysis tab): annual rates by year, lender vs industry-matched benchmark, counts, cumulative prepayment by vintage, caveats | Values equal the engine; partial year labelled, not annualized; existing tabs unchanged | done: Portfolio Analysis > Prepayments & liquidations. Rendered in headless Chrome with no script errors; legacy saved analyses show the section as unavailable. |
| M5 | Excel audit download section "Prepayments and liquidations" | LibreOffice recalculation 0 FAIL; no borrower fields; logged; memory guard | done: audit section 'prepayment' (bank figures from Loans, opening balance in closed form; benchmark from Benchmark_grid). Two event-year columns are added to this section's Loans sheet only. UBB: 830/830 PASS (Full history) and 145/145 (10-year horizon) after LibreOffice recalculation. |
| M6 | Regression and release evidence | Full suite passes; generated workbooks and existing audit downloads unchanged; memory test | done: full suite 557 passed, 5 skipped, 0 failed. Generated workbook vs origin/main 820a31f, every cell compared: only the approved P-03 cells, version labels and added Validation checks differ; the prepayment commit changes no workbook output. 15-minute concurrent load, 2 GB guard: peak web 1,592 MiB (origin/main 1,591 MiB, same load); no restart; refusals were by the memory guard as designed. |

**Later phases (blocked by decisions):** pooled rates and Compare Lenders rows (U-1); $350,000 and term overlays (U-3, U-4, D-06); payoff inference (U-2); D-06 CRE across the headline and Compare.

## 6. Release R-2026-12-07: prepayment and liquidation analytics

| Item | State |
|---|---|
| Release commit | The head of `prepayment-analytics` after this entry. Contents over origin/main `820a31f`: ae685a3, b6be16d (eligibility audit, approved 2026-12-02), ed3234d (prepayment Phase 1), plus the acceptance harness and this plan. |
| Not in the release | The 15 uncommitted eligibility files (refusal wording, version-notice canonicalisation, workbook label disclosures C-3/C-4/C-5); CRE/Non-CRE bank split (D-06); U-1 to U-7; D-01 to D-13 |
| Production version | **Not verified.** Render auto-deploy is off and the production hostname is not recorded. Confirm in Render (service → Events) before deploying. |
| Authorization | Push and deployment await the owner's authorization |

## 7. Change log

| Date | Change |
|---|---|
| 2026-12-06 | Plan established. Branch `prepayment-analytics` created from 820a31f + b6be16d. |
| 2026-12-06 | M1–M5 delivered: engine, release grid, independent reconciliation, dashboard section, audit download. U-7 recorded. |
| 2026-12-07 | M6 regression and memory validation; release R-2026-12-07 prepared (not pushed). Load harness covers the prepayment download and United Business Bank. |
