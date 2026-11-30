# Outstanding items register (recorded at the Step 3 checkpoint, 2026-11-30)

Steps 1–3 are accepted for local development within their validated scope. These items remain open, and none of them is represented as complete.

| # | Item | Status | What is established | What is required to close |
|---|---|---|---|---|
| O-1 | **Wells Fargo recalculated workbook validation** | Open | Payload, population membership and the independent oracle match exactly (baseline, Step 2 and Step 3). Both generated workbooks are preserved (checkpoints step2 / step3). | Recalculation in desktop Excel (preferred) of the preserved workbooks, then `excel_check.py`. The LibreOffice 60-minute limit is unchanged by direction; formula-only comparison is not accepted as a substitute. Step 6 adds four Wells Fargo horizon workbooks (20 years and FY2000 onward, both releases) that exceeded the same limit; they were generated and checked by the job and against the oracle membership, but not recalculated. |
| O-2 | **Desktop Excel compatibility** | Open | F3 / F5 behaviour proven in LibreOffice only. Unattended Excel automation is blocked by a macOS permission dialog. | A person recalculates and saves sample workbooks in Excel (procedure in `excel_check.py`); results are recorded separately from LibreOffice. |
| O-3 | **Hidden year grid extension beyond 2026 (F4 is NOT fully complete)** | Open | Records dated after the reporting date are placed in Date exceptions and reconciled. A release with VALID dates after 2026 stops generation with an explicit governed message (tested); nothing is dropped silently. | Design and approval of a guarded extension of ChgOffs, OrigAmt, CumPrepayments, ChargeOffsByVintage and Status_by_Vintage (year-anchored Grand Totals, template corrections D-1/D-1c/D-1d, year-alignment scan), plus the decision on the fixed 2019–2026 total (kept). Needed before the first release containing 2027 dates. |
| O-4 | **LIQUID (%) methodology confirmation and template correction** | Open: client decision | Template rows 21–28 (vintages 1991–1998, and earlier) compute % Cum. Loss under the LIQUID header (`reports/LIQUID_INVESTIGATION.md`). LIQUID is excluded from F5. | Client chooses: correct (guarded copy-only correction), flag, or remove. No change until confirmed. |
| O-5 | **Initial dashboard loading performance** | Open: measured, not optimised | Cold first load of a release (no disk caches) is about 52–59 s, against 12–17 s before Step 2 (one-time data-quality scan plus release comparison). Warm-disk first load is unchanged (about +0.5 s). | Decision whether to optimise (for example, pre-building the release caches at release installation). No optimisation is made without approval. |
| O-6 | **Formal generator version verification** | Open | stage1-1.6 (Steps 2–3), stage1-1.7 (Steps 4–5) and stage1-1.8 (Step 6) are NOT in the intelligence layer's verified list; analyses made with it are UNVERIFIED there (tested). | A formal verification record for the new generator version, then an explicit registration decision. No automatic registration. |

## Added at Step 4 (approval or later steps required)

| # | Item | Status |
|---|---|---|
| H-1 | Missing or unreadable ApprovalDate under a filtering horizon | **Closed (Step 5):** excluded and disclosed (count, original amount), lender and benchmark alike; Full history unchanged. |
| H-2 | FY2000-onward preset vs the existing FY2000 comparison | **Closed (Step 5):** D4 confirmed for this preset; the difference is documented on the dashboard. |
| H-3 | Vintage coverage ratios and undisbursed approvals in the window (D7) | **Closed (Step 5):** computed, displayed and oracle-validated. |
| H-4 | Wording under a horizon | **Dashboard closed (Step 5); workbook closed (Step 6); saved dashboard and Compare closed (Step 7).** Open: the Executive summary, Evidence, Claims and Benchmark Intelligence views are written for Full history and are refused, with the reason, for an analysis saved under a horizon. Extending them needs a design decision, because their clean-room validation and wording assume every approval year. |
| H-5 | Horizon in the Excel workbook and jobs | **Closed (Step 6):** same population and methodology as the dashboard; jobs record and re-verify the horizon (no silent Full-history fallback); Full history unchanged (`reports/STEP6_REPORT.md`). |
| H-6 | Horizon in saved analyses and the Compare page | **Closed (Step 7, worktree):** saving under every horizon with a recorded basis; reopening never moves the window; live comparison under one horizon; saved-analysis comparison only on an identical basis, with explained incompatibilities (`reports/STEP7_REPORT.md`). Compare Lenders in the main checkout is unchanged; the worktree carries a copy extended for Step 7. |

## Added at Step 6

| # | Item | Status |
|---|---|---|
| T-1 | Existing template: PerformanceSummary column O (Average Balance) has no formula for vintage rows before 2000; column T is left blank when its net charge-off numerator is 0 while the dashboard shows 0 | Observation only, unchanged; the same in Full history. Declared in the Step 6 comparison |
| T-2 | Web job time limit (300 s) under heavy concurrent load | Investigated (`reports/JOB_TIMEOUT_INVESTIGATION.md`): largest selection 94 s unloaded, 116 s under heavy CPU load; the failure needed extreme concurrent load. Limit unchanged. Open: headroom on the hosted server is unmeasured; options listed for decision |

## Added at Step 7

| # | Item | Status |
|---|---|---|
| S7-1 | Test data isolation | **Closed:** enforced by `tests/conftest.py`, `settings.check_test_isolation` and a session tripwire; tested deliberately (`tests/test_isolation.py`). The Step 6 test writes are quarantined, not deleted; legitimate data is intact (hash inventory `reports/app_data_inventory_pre_step7.json`) |
| S7-2 | Lending Activity drill-down ignored the analysis horizon (Step 5 defect) | **Fixed in Step 7:** the live horizon (pinned) or the saved analysis's frozen window is used; tested |
| S7-3 | Evidence integrity check did not count Date exceptions (defect since Steps 2-3); the Executive, Evidence and Claims views failed for lenders with Date exceptions | **Fixed in Step 7:** year rows plus Date exceptions reconcile to the total (F5); no figure changed; tested |
| S7-4 | Analyses saved before Step 7 | Not migrated (per instruction). They open as Full history; their files are never rewritten (tested); they compare as "not recorded", so they are never assumed compatible |

## Added at release preparation (rc1)

| # | Item | Status |
|---|---|---|
| R-1 | Hosted memory for the largest lenders (plan 1 CPU / 2 GB) | **Mitigated in rc2 by the memory guard** (`reports/RELEASE_READINESS.md` section 5a): unsafe generations are refused before they start, with an explanation; large Full-history workbooks are produced offline. Comprehensive memory optimisation is deferred. Original finding: Pre-existing: the live code `a6ce576` already needs 2.71 GB for a Wells Fargo workbook; the release candidate needs 2.80 GB. About 10 lenders over roughly 35,000 loans cannot be generated within 2 GB alongside the web process. Time is within the limit, so do not raise the timeout. Options in `reports/RELEASE_READINESS.md` section 5 |
| T-3 | Tests that build synthetic releases write derived caches into the shared `output/.cache` (for example `*_20270331.json`) | Observation. The caches are signature-keyed (never reused for real data) and git-ignored. The isolation safeguard covers application data, not the generator cache. Left in place |
