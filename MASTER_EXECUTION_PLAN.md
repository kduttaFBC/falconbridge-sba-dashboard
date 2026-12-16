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
9. **Engineering principles (owner, 2026-12-16):** use dynamic, dataset-derived and centralized rules instead of hardcoded values. See `ENGINEERING_PRINCIPLES.md`, which also holds the register of hardcoded values and duplicated logic.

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
| C-14 | Earliest CPR year (client approved 2026-12-16; closes U-6) | Annual Implied CPR charts and the Average Implied CPR start in **2006**. The SBA FOIA data have no PaidInFullDate before May 2005, and every earlier payoff is dated 2005, so the rates of years before 2006 are not reliable. Rules: (1) the earliest year that can be averaged is 2006 (`prepayment.PIF_DATES_RELIABLE_FROM`); (2) the maximum N stays dataset-derived, from the completed calendar years from 2006 within the selected period (C-13), with no fixed cap; (3) annual figures before 2006 remain in the Annual figures tables, greyed, with the existing data-quality caveats; (4) the same rule applies to the lender vs SBA card and to the SBA industry section. |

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
| ~~U-6~~ | ~~Display of years before 2006~~ | **Closed 2026-12-16: client approved, recorded as C-14 (§3).** |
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
| Production version | **Deployed 2026-12-07 ~17:38 UTC: `78e5a88`** on falconbridge-foia (https://falconbridge-foia.onrender.com). Rollback target `820a31f` (fallback `12cc7ef`). Pre-release backup `/var/data/app_data_backup_20261207_prerelease.tgz` (SHA-256 f663d111…6b915); disk snapshot 2026-12-06 16:27. |
| Post-deployment checklist | **All 13 items closed 2026-12-08.** Items 1–10 and 12 PASS. Item 11 PASS under the revised criteria (§6.1): M-1 to M-6 measured; M-7: Render Application logs (last 2 days) contain only the deploy/startup lines (manifest verified, service live 17:36:40 UTC), no Traceback, ERROR or Killed; Render Events show no event after 'Deploy live for 78e5a88'; request-log excerpts show 200/304, 404 favicon and two 499 client cancellations, no 5xx. Item 13: this record. |

### 6.1 Memory acceptance criteria (revised 2026-12-08)

The Render container figure (`memory.current`, `memory.peak`, and the Render Metrics chart) includes the Linux file cache. The startup manifest check and the release streams fill that cache up to the 2 GiB limit, where the kernel reclaims it, so a container figure near 2,048 MiB is expected and is **not** a failure. The original "below 1.9 GB" test was written against that figure and is replaced by:

| # | Measure (Render Shell, cgroup v2) | Pass | Rollback trigger |
|---|---|---|---|
| M-1 | Working memory = `anon` + `shmem` + (`kernel` − `slab_reclaimable`) from `memory.stat` | ≤ 1,300 MiB with no workbook job running | > 1,900 MiB sustained for 10 minutes |
| M-2 | File cache: `file` / `inactive_file` | Informational only; excluded from M-1 | None |
| M-3 | Memory pressure: `memory.pressure` | `full avg300` < 1.0 and `some avg300` < 5.0 | `full avg60` > 10 |
| M-4 | OOM: `memory.events` `oom_kill`, `oom_group_kill` | 0, unchanged since the deploy | Any increase |
| M-5 | Restarts: start time of `python -m webapp`; Render Events | Equals the deploy time; no "instance restarted" / out-of-memory event | Any restart |
| M-6 | Refusals: `*_refused*` in the audit log | Only the memory guard's documented refusals | Any unexplained refusal |
| M-7 | Render Logs | No `Traceback`, `ERROR` or HTTP 5xx (other than guard 503s) | Any |

`memory.events max` counts the kernel reclaiming cache at the limit; it is expected and is not a trigger when M-3 and M-4 pass.

Measured for R-2026-12-07 on 2026-12-08 ~00:27 UTC (6 h 50 min after deploy): working memory 503 MiB (`anon` 501, `shmem` 0, unreclaimable kernel 2); file cache 1,496 MiB (1,494 inactive); `memory.current` 2,018 MiB; pressure all averages 0.00 (70 ms total stall); `oom_kill` 0; one web process since 17:36:29 UTC; no refusals since the deploy (the 4 in the log are Wells Fargo generation refusals of 2026-12-01, by design). M-1 to M-7 PASS.

## 8. Delivery D-2026-12-08: client requirements received 2026-12-07

Base for all work: production `78e5a88`. Each stream works on its own branch and worktree. Nothing is pushed or deployed without the owner's authorization. Financial methodology changes only with client approval (rule §1).

### 8.1 Requirements register

| ID | Priority / area | Requirement | Type | Status |
|---|---|---|---|---|
| R-1 | P1 Static pool, Workbook tables | Prepayment table (PIF by vintage × PIF year): newest vintage first | Presentation | **In production** (`fe09d16`, 2026-12-08); Excel keeps oldest-first (Q-9 confirmed) |
| R-2 | P1 Static pool, Workbook tables | Loss table (gross charge-offs by vintage × charge-off year): newest vintage first | Presentation | **In production** (`fe09d16`, 2026-12-08) |
| R-3 | P2 Compare Lenders | Cumulative prepayment by loan age | New analysis (reuses static-pool curves) | **Approved 2026-12-08** (Q-2: existing method); release `release-2026-12-08` |
| R-4 | P2 Compare Lenders | Cumulative loss by loan age | New analysis (reuses static-pool curves) | **Approved 2026-12-08** (Q-2); release `release-2026-12-08` |
| R-5 | P3 Industry analysis | Exclude missing and N/A NAICS from industry analysis; overall portfolio totals preserved | Display scope | **Approved 2026-12-08** (Q-1): N/A and missing excluded from industry analysis and SBA industry comparisons; shares over classified loans; release `release-2026-12-08` |
| R-6 | P4 Benchmark | SBA prepayment | Partly exists (annual rates, cumulative by vintage, industry-matched) | Annual rates in production; **approved** industry-matched (Q-3) |
| R-7 | P4 Benchmark | SBA triangle tables | New: release-wide vintage × year grid | **Approved 2026-12-08** (Q-3: lender industries only); release `release-2026-12-08` |
| R-8 | P4 Benchmark | SBA loan age analysis | New, derived from R-7 grid | **Approved 2026-12-08**; release `release-2026-12-08` |
| R-9 | P4 Benchmark | SBA liquidation | Annual rate exists; by vintage/age new | **Open (Q-4)**: by-vintage liquidation table stays provisional (off) |
| R-10 | P4 Benchmark | SBA charge-off analysis | Triangle + severity, from R-7 grid | SBA charge-off triangle approved with R-7; by-vintage gross charge-off and severity **open (Q-4)**, off |
| R-11 | Executive Portfolio | Remove PURCH(NOT C/O) (%) from the displayed report; calculation unchanged | Presentation | **In production** (`1034234`) |
| R-12 | Lending Activity | Investigate "Gross vs prior" | Investigation | **Answered** (§8.3); renamed "% Change Orig. Volume", **in production** (`e2da3f8`) |
| R-13 | Lending Activity | Rename "Now in default status" → "# of Loans Defaulted" | Label | **In production** (`1034234`) |
| R-14 | Lending Activity | Rename chart → "Cumulative Default % across Origination Vintages" | Label | **In production** (`1034234`); subtitle removed in `e2da3f8` (in production) |
| R-15 | Prepayments & liquidations | Investigate "SBA paid-in-full rate" | Investigation | **Answered** (§8.3) |
| R-16 | Benchmark | CRE / Non-CRE bank split (D-06) | Extension | **Approved 2026-12-08** (Q-5): CRE = term > 120 months; 180 not approved; release `release-2026-12-08` |
| R-17 | Prepayments | Implied CPR = 1 − (1 − cumulative prepayment share)^(1 / seasoning years), each vintage and pooled vintages; zero seasoning, partial years and invalid shares handled explicitly | New measure over the validated cumulative share | **Approved 2026-12-08**; branch `r17-implied-cpr`; seasoning convention to confirm (Q-10) |
| R-18 | Prepayments | By industry: any year, retrieved on request; selected year, SBA population and comparison basis stated | Presentation (same calculations) | Built (`6e99148`); in `release-2026-12-08` |
| R-19 | Prepayments | Balance at Year-End by industry × year (workbook sheet ChgOffs_byNAICs&ChgOffYr) shown on the dashboard | Presentation | In the Excel workbook; dashboard display not requested yet |

### 8.2 Streams, ownership and estimates

| Stream | Scope | Files owned | Reuses | Estimate | Earliest completion |
|---|---|---|---|---|---|
| **A: Presentation and NAICS** | R-1, R-2 (done), R-11, R-13, R-14, R-5 | `dashboard.html` (Executive, Static pool, Industries sections), `static/activity.js`, `_activity.html`, `lending_activity.py` (display flag only), `insights.py` industry lists | Existing payload values; N/A already isolated as "Not classified" | Labels/removal 2 h; NAICS 0.5 day after Q-1 | **Dec 8 midday** (NAICS by Dec 8 EOD if Q-1 answered by Dec 8 morning) |
| **B: Lender comparisons by loan age** | R-3, R-4 | `compare.py`, compare template, new `loan_age.py` (pure functions over the static-pool vintage curves) | `static_pool.py` vintage curves `curve_pif`, `curve_co` (validated vs workbook col F) | 1–1.5 days after Q-2 | Dec 9 |
| **C: SBA benchmark enhancements** | R-6 to R-10 (R-16 if approved) | new `benchmark_static_pool.py` (streaming release grid, cached like `prepayment_grid_*`), `prepayment.py` (read-only reuse of `_add`), `dashboard.html` Benchmark section, audit section | Prepayment engine `_add`, F4 date rule, release-grid cache and signature, Ricky benchmark workbook validator | 2–3 days after Q-3/Q-4 (+2.5–3 days for R-16) | Dec 10–11 |

**Dependencies.** A has none beyond Q-1/Q-6–Q-8. B and C share the definition of "cumulative by loan age" (Q-2): B builds `loan_age.py` first and C reuses it on the SBA grid. A and C both touch `dashboard.html`: merge order A → B → C, each rebased on the previous. C needs a memory test (new release grid) before release.

**Recommended Dec 8 delivery:** Stream A (R-1, R-2, R-11, R-13, R-14; R-5 if Q-1 is answered), plus the written answers R-12 and R-15. B and C follow as separate releases once their rules are confirmed; they are not achievable with validation by Dec 8.

### 8.3 Investigation answers (read-only, verified on production code `78e5a88`)

**R-12 "Gross vs prior"** (Lending Activity table, `lending_activity.py` `_series` / `_change`):
- Annual view: (Gross(Y) − Gross(Y−1)) ÷ Gross(Y−1). Quarterly view: vs the preceding quarter.
- Gross(period) = SUM GrossApproval of the lender's eligible loans (LoanStatus present and not CANCLD, FirstDisbursementDate present) whose FirstDisbursementDate falls in the period. Original approval amounts, not balances.
- Shown "–" for the first period, when the prior period is 0, and for the partial current year.
- The "Last four quarters" KPI uses the same formula on the last four quarters vs the four before.
- Purpose: origination volume growth (momentum); it says nothing about credit performance.

**R-13 "Now in default status" → "# of Loans Defaulted":** the count is loans in status group CHGOFF (LoanStatus CHGOFF or CLSLN, template Lookup table), the same population as the Executive "# of Loans Defaulted" and the numerator of % Cum. Defaulted. Verified equal: United Business Bank 187 = 187, Bank of Hope 12,753 = 12,753 (Sept 2026 release); annual rows sum to the total. The label is supported. It counts loans by status, not by charge-off date; PURCH(NOT C/O) loans are not included, as in the workbook.

**R-15 "SBA paid-in-full rate"** (Prepayments & liquidations, `prepayment.py`):
- Rate(Y) = PIForig(Y) ÷ Opening(Y), not annualized (partial year labelled with months).
- Numerator PIForig(Y): SUM GrossApproval of benchmark loans with YEAR(PaidInFullDate) = Y, any status, disbursed and paid off on or before the AsOfDate.
- Denominator Opening(Y): estimated opening balance = prior year-end of the roll-forward Balance_end(Y) = Balance_end(Y−1) + Orig(Y) − COorig(Y) − PIForig(Y), on original amounts.
- Population: every eligible SBA 7(a) loan in the release (all lenders, the bank's own loans included) whose NaicsDescription is one of the lender's industries (N/A included when the lender has N/A loans) (C-8). Example: UBB 2025 = 11.770% vs bank 14.637%.
- Distinction from "prepayment rate": the FOIA data have no prepayment flag, so paid in full includes payoffs at or after maturity (client rule C-1); this is the client-confirmed annual prepayment measure, on original amounts with no amortization, so it is not a CPR. It also differs from cumulative prepayment by vintage (denominator = the vintage's original amount) and from the status-based "Paid in full by vintage" chart (LoanStatus P I F).
- Caveat: PIF dates before 2006 are unreliable (C-9 / PIF_DATES_RELIABLE_FROM).

### 8.4 Validation and regression (independent of the implementer)

| Gate | Applies to | Acceptance |
|---|---|---|
| V-1 Production baseline DOM diff (headless Chrome, `scratchpad/p1/grab.mjs` + `cmp.py`) | A (every presentation change) | Every displayed value equals production `78e5a88`; only the intended order/labels differ |
| V-2 Payload diff vs production | A, B | Existing payload keys byte-identical; only new keys added |
| V-3 Full suite | All | 0 failed (baseline 557 passed, 5 skipped) |
| V-4 Workbook diff (generated Excel, every cell) | All | Identical to `78e5a88` unless a change to the workbook is approved |
| V-5 Audit download recalculation (LibreOffice) | B, C, R-5 | 0 FAIL; no borrower fields |
| V-6 Independent oracle | B: hand-computed vintages + static-pool col F; C: Ricky's benchmark workbook (16,230 cells), FinWise oracle | 0 unexplained differences |
| V-7 Memory: 15-min concurrent load, 2 GB guard | C (new grid), B | Peak ≤ release baseline 1,592 MiB + 50 MiB; no restart |
| V-8 Saved analyses | All | Historical saved figures unchanged |

R-1/R-2 evidence: full suite 557 passed, 5 skipped, 0 failed (36 min). 6 lender views (UBB full and 10-year, Bank of Hope, US Metro, FinWise, Shoreham), both tables, % and $mm, 21,842 table cells in all: every cell equal to production in reverse order; header, row count and columns unchanged; rows strictly descending; note text differs only by "most recent first". The generated Excel ChargeOffsByVintage sheet is unchanged (FalconBridge's template order).

### 8.5 Business rules needing client confirmation

| Q | Question | Blocks | Recommended default |
|---|---|---|---|
| Q-1 | NAICS exclusion: which views (Industries tab, Lending Activity industry tables, top-five, concentration, prepayment industry table)? Should the prepayment **benchmark** industry match also drop N/A (currently included, C-8)? Are shares computed over classified loans only, with an "excluded: N/A" reconciling line? | R-5 | Display views only; benchmark unchanged; shares over classified loans; reconciling line so totals are preserved |
| Q-2 | Cumulative by loan age: pool vintages weighted by original amount, using only vintages observed through each age? Include the partial current year? Minimum loans per age point? | R-3, R-4, R-8 | Weighted, observed vintages only, partial year excluded, ≥ 10 loans flagged |
| Q-3 | Benchmark triangles population: industry-matched (C-8) or all SBA? $ and %? 1991–2026? | R-6 to R-10 | Industry-matched, % and $mm, as the bank tables |
| Q-4 | "Liquidation" and "Charge-off analysis": which measures beyond the existing annual rates (by vintage, by age, severity by vintage)? | R-9, R-10 | Liquidation and gross charge-off by vintage × year and by age; severity by vintage |
| Q-5 | Is CRE/Non-CRE (D-06) in this delivery? 10-year rule kept (U-4)? | R-16 | Not in Dec 8; 10-year rule |
| Q-6 | PURCH(NOT C/O) removal: Executive only, or also the Benchmark scorecard and Compare Lenders? | R-11 | Executive only, as written |
| Q-7 | Apply "# of Loans Defaulted" also to the KPI "Loans now in default status" and the Geography column "In default status"? | R-13 | Yes, for consistency |
| Q-8 | The chart to rename is Lending Activity "Defaulted loans by origination year" (% Cum. Defaulted by origination year)? | R-14 | Yes |
| Q-9 | Newest-first order on the dashboard only; the generated Excel keeps FalconBridge's oldest-first rows? | R-1, R-2 | Yes |

**Client decisions received 2026-12-08:** Q-1 exclude N/A (and missing) NAICS from industry analysis and SBA industry comparisons, shares over classified loans · Q-2 existing cumulative loan-age method sufficient · Q-3 SBA triangles cover the lender's industries only · **Q-4 outstanding** · Q-5 CRE = term > 120 months · Q-9 Excel ordering preserved. Q-6, Q-7, Q-8 were implemented as recommended and are in production.

| Q | Open question (2026-12-08) | Blocks |
|---|---|---|
| Q-4 | Liquidation and charge-off measures (by-vintage liquidation %, gross charge-off %, severity; original amount vs charge-off amount) | R-9, R-10 by-vintage tables only |
| Q-10 | Implied CPR seasoning years: mid-year convention (AsOfDate − 1 July of the vintage) for bank and SBA alike, or another definition? | R-17 (implemented with the mid-year default, disclosed) |
| Q-11 | Should the N/A exclusion also change the confirmed "All SBA 7(a) industry-matched" benchmark population (Benchmark tab, Executive scorecard), which the Excel workbook reproduces? Not changed in this release | R-5 scope |
| Q-12 | Store the approved sections (NAICS exclusion, CRE/Non-CRE, SBA triangles) in saved analyses and audit downloads? Not in this release | Saved analyses |

### 8.6 Consolidated integration and regression (Streams A–D)

**Integration branch** `integration-2026-12-08`, created from `1034234` (Stream A: both presentation releases), merging in order: Stream B `streamb-loan-age` → Stream C `streamc-benchmark-triangles` (carries B's `71c47a7` as cherry-pick `2d7c22c`; identical content) → Stream D `streamd-cre-split`. Expected textual conflicts: `webapp/settings.py` (the identical `ENABLE_PENDING_METHODOLOGY` line), `webapp/templates/dashboard.html`, `webapp/app.py`, `webapp/saved.py`, `webapp/compare.py`. Conflicts are resolved by keeping every stream's additions; no calculation is edited during the merge.

**Indicators and suppression (owner direction 2026-12-08), Streams B and C:**
- "Includes pre-2005 vintages" (informational): a contributing vintage was disbursed before 2005; cumulative totals complete, early payoff timing approximate.
- "Payoffs dated 2005 — understated" (warning): some contributing vintage V has V + age < 2005; cumulative prepayment at that age is understated.
- Minimum contributing vintages: setting, provisionally 5. Ages below it are calculated and retained in the payload but not displayed, with a disclosure on each view.

| Gate | Configuration | Scope | Acceptance |
|---|---|---|---|
| I-1 | Flag **off** (production) | Full suite | 0 failed (baseline 557 passed, 5 skipped, plus the new tests) |
| I-2 | Flag off | Byte comparison vs production `1034234` code: dashboards (UBB full / 10y, Bank of Hope, US Metro, FinWise, Shoreham), Compare (2 and 5 lenders), saved analysis, audit downloads (every section, UBB), Excel workbook (US Metro) | Identical apart from checkout path and timestamps |
| I-3 | Flag off | Benchmark cache files | Byte-identical (SHA-256) |
| I-4 | Flag **on** (each stream's defaults; CRE 120 and 180) | Each stream's targeted tests and acceptance scripts on the merged code | All pass; 0 differences vs independent recomputations |
| I-5 | Flag on | Headless Chrome: all tabs for 6 lender views and Compare (5 lenders) | No JS errors; displayed values equal payload; provisional labels and disclosures present |
| I-6 | Flag on | Cross-stream consistency: SBA loan-age (C) and bank loan-age (B) use the same `pooled_curves` and settings vocabulary; CRE groups (D) sum to totals | Exact |
| I-7 | Flag off and on | 15-minute concurrent load test, 2 GB guard (acceptance/audit/render_load_test.py) | Flag off: within +50 MiB of the R-2026-12-07 baseline; flag on: measured and reported (working memory) |
| I-8 | Flag on | Saved analyses and audit downloads | No provisional key stored or exported |

Independent validation: the integration and gates are run by a reviewer that did not build the streams, from the branch heads, with the stream authors' acceptance scripts plus its own spot recomputations. Production releases continue separately (Stream A); integration never blocks them.

### 8.7 Release R-2026-12-08b (approved methodology and R-17)

**Production baseline and immediate rollback target: `e2da3f8`** (live, confirmed in Render 2026-12-08); earlier fallbacks `1034234`, `fe09d16`, `78e5a88`.

**Branch reconciliation against `e2da3f8`:** `release-2026-12-08` = `afd03da` (Streams B, C, D, R-5) + merge `e2da3f8` + merge `6e99148` (R-18). Every stream and integration branch is contained in it. `preview-workstream-b` is already in production as an equivalent patch. `workbook-tables-descending` holds only this plan. `registration-stage1-1.8` (2026-11-30, generator registration) is not part of this delivery and is not merged.

**Approval model:** approved sections on by default (`FBX_APPROVED_METHODOLOGY`, "0" = kill switch restoring `e2da3f8` output); `FBX_ENABLE_PENDING_METHODOLOGY` (off) now governs only Q-4 sections and exploratory setting overrides. Approved settings are fixed in code. Excel workbooks, audit downloads and saved records unchanged.

**Validation:** gates I-1 to I-8 (§8.6) repeated independently against `e2da3f8`, with the approved configuration as "on" and the kill switch as "off", plus R-17 recomputed independently. No deployment until the gates pass and the owner authorizes.

### 8.8 NAICS N/A exclusion: population differences and benchmark comparability (R-5, client decision 1)

**What the exclusion removes.** The SBA's N/A industry (no NAICS code) is the same population for every lender of a release. It is small among FY2000-onward approvals (16,875 loans, $3.87B in 20260930) but large over every approval year (about $37B of originations), because older SBA loans often carry no NAICS code. Lenders without N/A loans (US Metro, FinWise) are unaffected: their industry list has no N/A row.

**Impact on the SBA comparison (with N/A → without; release 20260930 unless noted; measured on `release-2026-12-08`):**

| Lender | Bank N/A loans | SBA orig. (all years) | Cum. prepayment, age 5 | Implied CPR, age 5 | Implied CPR, age 10 | Cum. loss, age 10 | SBA PIF rate, last full year | SBA liquidation rate |
|---|---|---|---|---|---|---|---|---|
| United Business Bank | 76 | $459.7B → $422.4B | 36.93% → 41.10% | 8.81% → 10.05% | 10.62% → 11.47% | 7.00% → 7.24% | 11.77% → 11.78% | 0.65% → 0.65% |
| Bank of Hope | 1,029 | $501.1B → $463.9B | 37.33% → 41.16% | 8.92% → 10.06% | 10.73% → 11.52% | 7.08% → 7.30% | 11.87% → 11.88% | 0.66% → 0.66% |
| Shoreham Bank | 138 | $400.0B → $362.7B | 35.99% → 40.70% | 8.54% → 9.92% | 10.41% → 11.33% | 6.91% → 7.17% | 11.87% → 11.89% | 0.63% → 0.63% |
| US Metro Bank (20260630) | 0 | unchanged | unchanged | unchanged | unchanged | unchanged | unchanged | unchanged |
| FinWise Bank (20260630) | 0 | unchanged | unchanged | unchanged | unchanged | unchanged | unchanged | unchanged |

Annual rates barely move (the N/A loans are mostly closed); cumulative and loan-age measures move materially (+3.8 to +4.7 points of cumulative prepayment at age 5; +1.1 to +1.4 points of Implied CPR).

**Confirmed "All SBA 7(a) industry-matched" groups (FY2000 onward; Benchmark tab, Executive scorecard, Excel workbook), if N/A were also excluded there (not done in this release, Q-11):** UBB loans 1,223,158 → 1,206,283; cumulative default 6.87% → 6.76%; severity 66.62% → 66.72%; cumulative loss 4.57% → 4.51%. Bank of Hope 6.94% → 6.84%, 66.90% → 67.00%, 4.64% → 4.58%. Shoreham 6.85% → 6.72%, 66.47% → 66.60%, 4.55% → 4.48%. US Metro and FinWise unchanged. **Workbook impact** (lenders with N/A loans only): PerformanceSummary benchmark columns X:CE — totals (rows 6 and 60), the vintage rows 1999–2012 (All, Small, Non-CRE groups; 1999–2006 for Standard and CRE; later vintages have no SBA N/A loans), and the N/A sector row; the hidden Combined_* sheets that feed them; Benchmark_Notes ("Lender's industry list" count and its N/A note); the Validation / Generation_Info industry count. FalconBridge's reference workbooks (FinWise, US Metro) have no N/A row, so their exact reproduction is not affected.

**Comparability statement for the release.**
1. Live SBA industry comparisons (Industries tab, Benchmark tab industry table, Prepayments SBA rates and by-industry, year selector, SBA triangles, SBA loan-age curves and SBA Implied CPR) exclude N/A and missing, as approved.
2. The bank's portfolio-level static pool, loan-age curves and Implied CPR include the bank's N/A loans (portfolio totals preserved, R-5). Bank-vs-SBA loan-age comparisons therefore compare the whole bank portfolio with an SBA population of the bank's classified industries. The bank's N/A share is small (UBB 76 loans, 1.1% of original amount), so the bank-side effect is minor; the SBA-side effect is the one quantified above.
3. The confirmed "All SBA 7(a) industry-matched" groups, the SBA side of the CRE / Non-CRE comparison, Compare Lenders benchmark columns, Excel workbooks, audit downloads and saved analyses still include N/A; every live view that shows them says so. Until Q-11 is answered, figures from the two SBA populations must not be combined or compared directly.

## 9. Flexible loan population analysis (client meeting 2026-12-08): assessment, NOT started

Status: **assessment only; no development until the owner approves.** Separate from release R-2026-12-08b (§8.7), which continues unchanged.

### 9.1 Requirements

| ID | Requirement |
|---|---|
| FP-1 | Population of all lenders, one lender, or several lenders |
| FP-2 | Industry selection |
| FP-3 | Include or exclude missing and N/A NAICS, with their loan count displayed |
| FP-4 | Original loan amount ranges |
| FP-5 | All terms, custom term ranges, CRE and Non-CRE |
| FP-6 | Analysis horizon on FirstDisbursementDate, not ApprovalDate |
| FA-1 | Loan age = years since first disbursement |
| FA-2 | Cumulative prepayment and charge-off % by loan age |
| FA-3 | Implied CPR, individual and pooled vintages, with static pool graphs |
| FA-4 | Historical performance of the selected population |
| D-1 | Password protection: **deferred** |
| T-1 | User activity audit history: **separate track** (not part of FP/FA) |

### 9.2 Date requirement verified against the current code (read-only, `e2da3f8` + `release-2026-12-08`)

| Calculation | Date basis today | Meets the client's date requirement? |
|---|---|---|
| Vintage (every view, workbook, benchmark) | Calendar year of FirstDisbursementDate | Yes |
| Executive "Avg. Loan Age (mths)" (F1) | Months from FirstDisbursementDate to the AsOfDate, active loans with a valid date | Yes |
| Static pool, loan-age curves, Implied CPR (R-17) | k = calendar year − year of FirstDisbursementDate (year 0 = disbursement year, a partial year) | Base date yes; **unit is calendar-year buckets, not exact anniversaries** (Q-14) |
| Analysis horizon (`horizon.py`, hz-1.0, approved D1) | **ApprovalDate** cohort, start and end inclusive | **No** — FP-6 asks for FirstDisbursementDate (Q-13) |
| SBA benchmark FY2000-onward restriction | ApprovalFiscalYear ≥ 2000 | Approval-based; interaction with an FD horizon to decide (Q-13) |
| Release-wide population arrays (`benchmark.population`) | Holds the FD **year** and the ApprovalDate ordinal, not the FD date | An FD horizon at day precision needs the FD ordinal added |

### 9.3 Architecture assessment

**Reusable**
- `benchmark.population`: the whole release as compact per-loan arrays (industry, FD year, gross, charge-off, flags, approval ordinal), disk-cached (36.5 MiB file, 20260930). This is the natural base of one central loan table.
- Single-lender extraction and eligibility (`source_data.extract_bank`, `exclusion_reason`, F4 Date exceptions): unchanged rules for any population.
- Calculation shapes that already take aggregated inputs: `static_pool` triangle, `loan_age.pooled_curves` (approved), `implied_cpr` (R-17), `prepayment.rates`/`cumulative`, `benchmark_static_pool` grids, CRE term proxy (`benchmark.is_cre`, > 120).
- NAICS exclusion rules (`naics_exclusion.excluded_name`) and reconciling-line pattern; size threshold rounding (`benchmark.above`).
- Saved-analysis integrity (source SHA-256, frozen basis, `saved_source_problems`), audit logging (`audit()`), memory guard (`memguard`), one-at-a-time job queue.

**Gaps**
1. No population specification: every route is keyed by one lender (period, name, state, cert, location IDs) plus threshold and horizon. Compare Lenders shows lenders side by side, never pooled.
2. No release-wide loan table with lender, term, FD date, payoff and charge-off dates: the population arrays lack lender, TermInMonths, FD ordinal, PIF/CO dates; per-industry grids (prepayment, SBA triangles, term band) are pre-aggregated by industry only, so amount/term/lender filters cannot be applied to them.
3. Horizon is ApprovalDate-based (approved D1); FD-based selection is new methodology.
4. Benchmark matching is defined for one lender (industry-matched); undefined for "all lenders" or multi-lender pools.
5. Saved analyses: schema is per lender; a population analysis needs a new record type with its specification and basis.
6. Excel: the generated workbook is FalconBridge's per-lender template with the loan list on the FOIA tab; Excel's 1,048,576-row limit makes an all-lender loan-level workbook impossible (~1.9 M records in 20260930). Audit downloads have the same limit and already take up to ~1,200 s (p95) for large lenders.
7. Performance and memory: no numpy (pure Python); a filter pass over ~1.9 M loans is seconds, not milliseconds; production 2 GB guard with ~1.3 GB idle working-memory budget. A central loan table with the extra fields is estimated at ~60–80 MiB resident; results must be cached by a hash of the specification (bounded LRU).

### 9.4 Requirements traceability matrix

| Req | Existing support | Gap | Planned component | Validation |
|---|---|---|---|---|
| FP-1 | One lender (all views); several lenders side by side (Compare); all SBA = benchmark population | Pooled multi-lender and all-lender populations | Population spec + central loan table (P1) | Single-lender pool = existing lender figures exactly |
| FP-2 | Industry rows per lender; industry-matched benchmark | Industry as a filter | Spec filter (P1) | Industry pool = benchmark per-industry grids exactly |
| FP-3 | R-5 exclusion with reconciling counts (release R-2026-12-08b) | Toggle per population | Spec flag + count line (P1/P3) | Classified + excluded = total |
| FP-4 | Threshold groups (> / ≤ one amount) | Arbitrary ranges | Spec range on rounded GrossApproval (P1) | Range at the threshold = existing groups |
| FP-5 | CRE/Non-CRE (> 120 months, approved); term band cache | Custom term ranges | Spec range on TermInMonths (P1) | CRE + Non-CRE = total |
| FP-6 | ApprovalDate horizon | FD horizon | FD ordinal in loan table; horizon basis setting (P1) — after Q-13 | Full history = no filter, identical |
| FA-1 | Calendar-year loan age; F1 months | Exact-years variant only if Q-14 asks | None if calendar-year confirmed | — |
| FA-2 | Bank and SBA loan-age curves (approved) | Over an arbitrary population | Aggregator to triangle shape (P2) | Equal to existing curves for a single lender / industry |
| FA-3 | Implied CPR (R-17), static pool charts | Over an arbitrary population | Same functions on the pool triangle (P2/P3) | Formula recomputation |
| FA-4 | Vintage, status, prepayment, liquidation per lender | Over an arbitrary population | Population results page (P3) | Totals reconcile to selection |
| Saved | Per-lender records | Population records | New record type (P5) | Reopen identical |
| Audit / Excel | Per-lender template workbook, per-lender audit | Large pools exceed Excel rows | Aggregate workbook + capped/CSV loan list (P5) — Q-19 | Reconciliation guide |
| Memory | 2 GB guard, caches | Central table | Measured load test (P6) | §6.1 criteria |
| D-1 | — | Deferred | — | — |
| T-1 | `audit()` event log (JSON lines) | History view/reporting | Separate track | — |

### 9.5 Implementation plan — revised 2026-12-08 (minimum change; supersedes the 3-week plan)

Objective: flexible historical loan performance analysis of a filtered population, reusing the validated calculations and charts. Not a platform redesign: existing lender dashboards, Compare, workbooks, audit downloads and saved analyses are not changed.

**Minimum architectural change (three components, nothing else):**
1. **Release-wide loan table**: one compact per-loan array set per release, built in one streaming pass with the *lender* eligibility rules (`exclusion_reason`, F4 Date exceptions) over every approval year, disk-cached like the benchmark population. Fields: lender key (as resolved by the lender directory), NaicsDescription index (N/A and missing flagged), GrossApproval (rounded), TermInMonths, FirstDisbursementDate ordinal, paid-in-full and charge-off year, GrossChargeOffAmount. Estimated ~60–70 MiB resident for ~1.9 M records. (The existing benchmark arrays cannot be reused as is: FY2000-onward only, no lender, term or FD date.)
2. **Population filter**: one validated specification — lenders (all / one / several, pooled), industries, NAICS N/A and missing include/exclude with counts, GrossApproval range, term (all / range / CRE > 120 / Non-CRE), FirstDisbursementDate horizon (start and end inclusive; performance observed through the AsOfDate) — hashed as the cache key (bounded LRU), checked by the memory guard.
3. **Aggregator**: filtered loans → the input shapes the validated modules already take (static-pool triangle cells, prepayment year grid). Downstream unchanged: `static_pool` tables and charts, `loan_age.pooled_curves` (approved), `implied_cpr` (R-17), `prepayment.rates`/`cumulative`, vintage summary.

Plus one page: the population filter form and its results, reusing the dashboard's static-pool, loan-age, Implied CPR and prepayment chart/table code (moved into shared partials, without changing their output).

**Acceptance that proves reuse:** a one-lender population equals that lender's existing static pool, loan-age, CPR and prepayment figures exactly (UBB, Bank of Hope, US Metro, FinWise, Shoreham); an industry population equals the release benchmark grids; classified + N/A/missing = total; CRE + Non-CRE = total.

| Phase | Delivers | Independent? | Estimate |
|---|---|---|---|
| A | Loan table, filter, aggregator, equality tests | Engine only (no UI) | 2 days |
| B | Population page: filters, counts (N/A shown), static-pool tables and graphs, cumulative prepayment and charge-off by loan age, Implied CPR (vintages and pooled), annual prepayment/liquidation, vintage summary, disclosures | **A+B+C = first deliverable** | 2–3 days |
| C | Independent validation gates, memory and latency (all-lender population), Render cold-start cache build | | 1–1.5 days |
| — | **Core release** | | **~5–6.5 working days (about 1 week)** |
| D | Comparison against all SBA loans with the same filters except lender (the engine run twice) | Optional, after core | 1 day |
| E | Exports for populations: aggregate tables to Excel/CSV; loan list capped or CSV (Excel row limit) | Separate track | 2–3 days |
| F | Saved population analyses | Separate track | 2 days |
| G | FirstDisbursementDate horizon on the existing lender dashboards and workbooks (only if Q-13 extends it) | Separate track | 2–3 days |
| T-1 | User activity audit history | Separate track | 1–2 days |
| D-1 | Password protection | Deferred | — |

Prerequisite: release R-2026-12-08b (approved loan-age methodology and R-17) deployed first, since the population page reuses it. Decisions needed before A: Q-14 (default: validated calendar-year loan age), Q-17, Q-18, Q-20 (defaults: rounded GrossApproval, inclusive bounds, TermInMonths, CRE > 120, unchanged eligibility rules). Q-15 only for D, Q-19 only for E, Q-13 only for G; Q-16 answered by FP-1 as pooled (side by side stays in Compare).

**Owner approval 2026-12-08: Phases A, B and C**, to start only after release R-2026-12-08b is deployed and validated. Conditions:
1. The population filter is a reusable application component (one module and one shared form partial), not page-specific code.
2. Historical performance horizons use FirstDisbursementDate.
3. Loan amount filters use the actual original GrossApproval (not rounded), with inclusive bounds. Where a comparison involves the existing threshold groups (which round to whole dollars), loans at a boundary are listed explicitly.
4. Approved eligibility rules and the CRE classification (TermInMonths > 120) are preserved.
5. N/A and missing NAICS can be included or excluded; their counts are always displayed.
6. Validated calculations and charts are reused, not re-implemented.
7. Existing and new results are compared on identical loan populations and identical date criteria.
8. Performance is validated within the existing 2 GB Render allocation (§6.1 criteria).
Phase A must pass its validation before Phase B starts. Deferred: expanded exports (E), saved population analyses (F), password protection (D-1), activity tracking (T-1). No deployment without authorization.

### 9.6 Client questions

| Q | Question |
|---|---|
| Q-13 | FD-based horizon: for the new population analysis only, or replacing the approved ApprovalDate horizon (D1) application-wide (changes existing dashboards, workbooks and the meaning of saved horizons)? How does it combine with the benchmark's FY2000-onward approval restriction? |
| Q-14 | "Years since first disbursement": keep the validated calendar-year loan age (year 0 = disbursement year), or exact elapsed years? |
| Q-15 | Benchmark for a custom pool: none, all SBA loans with the same filters, or industry-matched? |
| Q-16 | Several lenders: one pooled population, side by side, or both? |
| Q-17 | Amount ranges on original GrossApproval (rounded to whole dollars, as the threshold groups); bounds inclusive? |
| Q-18 | Term ranges on TermInMonths; CRE = > 120 months as approved? |
| Q-19 | Outputs for pools larger than an Excel sheet: aggregate-only workbook plus CSV loan list, or loan-level output capped? |
| Q-20 | Eligibility rules and F4 Date exceptions unchanged for pools? |

## 7. Change log

| Date | Change |
|---|---|
| 2026-12-06 | Plan established. Branch `prepayment-analytics` created from 820a31f + b6be16d. |
| 2026-12-06 | M1–M5 delivered: engine, release grid, independent reconciliation, dashboard section, audit download. U-7 recorded. |
| 2026-12-07 | M6 regression and memory validation; release R-2026-12-07 prepared (not pushed). Load harness covers the prepayment download and United Business Bank. |
| 2026-12-07 | R-2026-12-07 deployed (`78e5a88`). Delivery plan D-2026-12-08 added (§8); R-1/R-2 implemented on `workbook-tables-descending` (not pushed). |
| 2026-12-08 | Memory acceptance criteria revised (§6.1): working memory, file cache, pressure, OOM, restarts. Owner accepted the R-2026-12-07 memory diagnostics. |
| 2026-12-08 | Streams B and C dashboard integration started on their branches behind `FBX_ENABLE_PENDING_METHODOLOGY` (off by default; provisional figures not stored in saved analyses or audit downloads). Stream D (bank CRE / Non-CRE, 120 or 180 months) authorized and started. |
| 2026-12-08 | R-2026-12-07 checklist closed (items 11 and 13). `fe09d16` (Workbook tables newest first) pushed to main for deployment; rollback target `78e5a88`. |
| 2026-12-08 | Streams B/C: two pre-2005 indicators and minimum contributing vintages (5, setting) directed; consolidated integration and regression plan added (§8.6). |
| 2026-12-08 | **`fe09d16` deployed** (Render, manual, live 2026-12-08 01:13 UTC / Dec 7 5:13 PM PT; manifest verified). Post-deployment: `/healthz` ok; deployed template confirmed; both Workbook tables on six lender views (UBB full and 10-year, Bank of Hope, US Metro, FinWise, Shoreham; % and $mm; 21,842 cells) equal the `78e5a88` production captures in reverse order, rows strictly newest first, headers unchanged: PASS. Rollback target `78e5a88`. |
| 2026-12-08 | `1034234` (PURCH(NOT C/O) removed from Executive; "# of Loans Defaulted"; "Cumulative Default % across Origination Vintages") approved and pushed to main (fast-forward from `fe09d16`). Rollback target `fe09d16`; earlier fallback `78e5a88`. |
| 2026-12-08 | `e2da3f8` ("% Change Orig. Volume"; chart subtitle removed) pushed and **deployed** (confirmed in Render); production validation of `1034234` on six lender views PASS. |
| 2026-12-08 | Consolidated integration gates I-1..I-8 on `65c3da7` and `afd03da`: PASS (no blocking defect; findings 1–9 recorded). |
| 2026-12-08 | Client methodology decisions received (Q-1, Q-2, Q-3, Q-5, Q-9; Q-4 open). R-17 Implied CPR added. Release R-2026-12-08b started (§8.7); `release-2026-12-08` reconciled against `e2da3f8`. |
| 2026-12-08 | Flexible loan population analysis (FP-1..FP-6, FA-1..FA-4) assessed (§9): architecture, traceability, plan, questions Q-13..Q-20. Not started pending approval. Password protection deferred; activity audit history a separate track. |
| 2026-12-08 | §9.5 revised: minimum-change plan (loan table, filter, aggregator, one page), core ~1 week; exports, saved populations, FD horizon on lender dashboards and activity history as separate tracks. Not started. |
| 2026-12-08 | Owner approved population analysis Phases A, B, C (conditions §9.5), starting after R-2026-12-08b is deployed and validated; A validated before B. |
| 2026-12-16 | U-6 closed: the client approved 2006 as the earliest Average Implied CPR year (C-14). Documentation only: the floor was already implemented and disclosed (introduced 2026-12-06 as data-quality handling; disclosure directed by the owner 2026-12-15). |
