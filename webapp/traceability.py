"""Metric requirement traceability: for every figure the dashboard and the audit downloads show, its FalconBridge
workbook requirement, formula, numerator, denominator, population, default definition, coverage and approval status.

Static registry (documentation only; no calculation reads it). Coverage: Complete | Partial | Missing | Defective |
Dependent on unavailable data. Approval: the evidence actually located - code comments are not treated as client
approval. Tracker IDs refer to reports/investigation_2026-12-02 (Requirements & Remediation Tracker)."""
VERSION = "traceability-1.0"

BANK_POP = "Analysis population: the lender's eligible loans approved in the analysis horizon (Full history: all)"
FY_POP = "Analysis population restricted to ApprovalFiscalYear >= 2000 (benchmark comparison basis)"
SBA_POP = ("SBA 7(a) loans approved FY2000 onward, not CANCLD, with a FirstDisbursementDate, in the lender's industries "
           "(within the analysis horizon when one is selected)")
STATUS_DEF = "Defaulted = status group CHGOFF (LoanStatus CHGOFF or CLSLN, FalconBridge Lookup!J:K)"
DATE_DEF = "Defaulted = ChargeOffDate present"
TEMPLATE = "FalconBridge template formula"
NA_NOTE = ("Includes NaicsDescription 'N/A' loans (application change §5a/§5b; original template excludes them from row "
           "totals): no written client approval located - client decisions D-01/D-02")

# key, label, workbook requirement, formula, numerator, denominator, population, default, coverage, approval, tracker
ENTRIES = [
    # ---------------- eligibility and populations
    ("eligible", "Eligible loans", "FOIA tab rows (template formulas exclude LoanStatus COMMIT)",
     "Lender records minus: LoanStatus blank; LoanStatus CANCLD; FirstDisbursementDate blank", "-", "-",
     "Lender's records in the SBA FOIA release (BankName, BankState, FDIC certificate, LocationIDs)", "-", "Complete",
     "COMMIT: template criterion. CANCLD / blank status / blank disbursement date: application rules, consistent with "
     "FalconBridge's FinWise loan sheet; no written approval located (decision D-04)", "E-01..E-03"),
    ("missing_fd", "Records without FirstDisbursementDate that carry a payoff or charge-off date", "-",
     "Excluded with the blank-FirstDisbursementDate rule; shown separately from undisbursed commitments", "-", "-",
     "Excluded records", "-", "Partial", "Treatment pending client decision D-03 (disclosed, not changed)", "E-03"),
    ("analysis", "Analysis population", "-", "Eligible loans with ApprovalDate in the analysis horizon window", "-", "-",
     BANK_POP, "-", "Complete", "Application feature (analysis horizon)", "-"),
    ("fy2000", "FY2000-onward comparison population", "Benchmark basis (Orig_v2: FY2000 onward)",
     "Analysis population with ApprovalFiscalYear >= 2000", "-", "-", FY_POP, "-", "Complete",
     "Benchmark basis recovered from the client's Orig_v2 workbook", "B-04"),
    ("bench_population", "SBA benchmark population", "External Orig_v2 workbook (Combined_Sector / Combined_Vintage)",
     "SBA loans: ApprovalFiscalYear >= 2000, LoanStatus not CANCLD, FirstDisbursementDate present", "-", "-", SBA_POP,
     DATE_DEF, "Complete", "Recovered from client Orig_v2; methodology PRELIMINARY pending FalconBridge sign-off (D-10)",
     "B-01"),
    ("template_method", "Original template headline (information)", "PerformanceSummary K6/M6/R6 = SUM(rows 21:56); "
     "S6/U6 numerators over every FOIA row", "K6 = COUNT of rows 1991-2026 with NaicsDescription <> 'N/A'; S6 = SUMIFS(O, "
     "AX='CHGOFF') / M6", "All CHGOFF rows (N/A included)", "Vintage rows 1991-2026, N/A excluded", "Full history only",
     STATUS_DEF, "Partial", NA_NOTE, "E-06"),
    # ---------------- PerformanceSummary K:W (bank)
    ("loans", "Loans originated (#)", "PerformanceSummary K", "COUNT of loans (status group <> COMMIT)", "-", "-",
     BANK_POP, "-", "Complete", TEMPLATE + "; " + NA_NOTE, "P-01"),
    ("orig", "Original gross approval ($)", "PerformanceSummary M", "SUM GrossApproval", "-", "-", BANK_POP, "-",
     "Complete", TEMPLATE + "; " + NA_NOTE, "P-01"),
    ("avg", "Average original loan ($)", "PerformanceSummary O", "M / K", "Original gross approval",
     "Loans originated", BANK_POP, "-", "Complete", TEMPLATE, "P-01"),
    ("active", "Active loans (#)", "PerformanceSummary L", "COUNT of status group EXEMPT", "-", "-", BANK_POP, "-",
     "Complete", TEMPLATE, "P-01"),
    ("active_orig", "Original amount of active loans ($) - not a balance", "PerformanceSummary P",
     "SUM GrossApproval of status group EXEMPT", "-", "-", BANK_POP, "-", "Complete", TEMPLATE, "P-01"),
    ("age", "Average age of active loans (months)", "PerformanceSummary Q (FOIA!AT)",
     "SUM DATEDIF(FirstDisbursementDate, AsOfDate, 'm') / COUNT, active loans with a valid age",
     "Sum of valid ages", "Active loans with a valid age (disbursed on or before the AsOfDate)", BANK_POP, "-",
     "Complete", TEMPLATE + " with data-quality controls F1/F2 (no client sign-off located)", "H-01"),
    ("chgoff", "Charged-off loans (#)", "PerformanceSummary R", "COUNT of status group CHGOFF", "-", "-", BANK_POP,
     STATUS_DEF, "Complete", TEMPLATE, "P-01"),
    ("chgoff_orig", "Original amount of charged-off loans ($)", "PerformanceSummary S numerator",
     "SUM GrossApproval of status group CHGOFF", "-", "-", BANK_POP, STATUS_DEF, "Complete", TEMPLATE, "P-01"),
    ("chgoff_amt", "Gross charge-off amount ($)", "PerformanceSummary U numerator",
     "SUM GrossChargeOffAmount of status group CHGOFF", "-", "-", BANK_POP, STATUS_DEF, "Complete", TEMPLATE, "P-01"),
    ("cum_def", "% Cum. Defaulted", "PerformanceSummary S", "chgoff_orig / orig",
     "Original amount of charged-off loans", "Original gross approval", BANK_POP, STATUS_DEF, "Complete",
     TEMPLATE + " (same population in numerator and denominator; " + NA_NOTE + ")", "E-06"),
    ("severity", "% Loss Severity", "PerformanceSummary T", "chgoff_amt / chgoff_orig", "Gross charge-off amount",
     "Original amount of charged-off loans", BANK_POP, STATUS_DEF, "Complete", TEMPLATE + " (pooled)", "P-01"),
    ("cum_loss", "% Cum. Loss", "PerformanceSummary U", "chgoff_amt / orig", "Gross charge-off amount",
     "Original gross approval", BANK_POP, STATUS_DEF, "Complete", TEMPLATE + " (pooled)", "E-06"),
    ("purch_pct", "PURCH(NOT C/O) (%)", "PerformanceSummary W", "SUM GrossApproval of LoanStatus PURCH(NOT C/O) / orig",
     "Original amount, LoanStatus PURCH(NOT C/O)", "Original gross approval", BANK_POP, "-", "Complete", TEMPLATE, "P-01"),
    ("liquid_pct", "LIQUID (%)", "PerformanceSummary V", "SUM GrossApproval of LoanStatus LIQUID / orig",
     "Original amount, LoanStatus LIQUID", "Original gross approval", BANK_POP, "-",
     "Complete (vintage rows 1991-1999 corrected)", "Verified template formula defect on vintage rows <= 1999 "
     "(cumulative-loss formula / division by loan count); correction approved by the user 2026-12-02", "P-03"),
    ("guar", "Original SBA-guaranteed approval ($)", "Threshold_Analysis (supporting)", "SUM SBAGuaranteedApproval",
     "-", "-", BANK_POP, "-", "Complete", "Application supporting measure", "-"),
    ("unguar", "Original unguaranteed approval ($)", "Threshold_Analysis (supporting)", "orig - guar",
     "Original gross approval", "Original SBA-guaranteed approval (subtracted)", BANK_POP, "-", "Complete",
     "Application supporting measure", "-"),
    ("pif_pct", "% Paid in full", "Supplementary", "SUM GrossApproval of status group P I F / orig",
     "Original amount of paid-in-full loans", "Original gross approval", BANK_POP, "-", "Complete",
     "Application supplementary measure", "-"),
    # ---------------- rows
    ("vintage", "Vintage rows", "PerformanceSummary rows 21:56 (1991-2026)",
     "Year of FirstDisbursementDate; loans disbursed after the AsOfDate in the Date exceptions row (F4)", "-", "-",
     BANK_POP, "-", "Complete", TEMPLATE + " extended to earlier years; " + NA_NOTE, "P-02, E-05"),
    ("industry", "Industry (sector) rows", "PerformanceSummary rows 61..", "NaicsDescription; 'N/A' as the last row",
     "-", "-", BANK_POP, "-", "Complete", TEMPLATE + "; " + NA_NOTE, "E-07"),
    ("subprogram", "Subprogram rows", "PerformanceSummary rows 7:19", "Subprogram", "-", "-", BANK_POP, "-",
     "Complete", TEMPLATE + "; " + NA_NOTE, "E-07"),
    ("size_group", "Standard / Small (bank split)", "Threshold_Analysis (enhancement)",
     "GrossApproval rounded to whole dollars > threshold", "-", "-", BANK_POP, "-", "Complete",
     "Enhancement beyond the original workbook (benchmark rule applied to the bank)", "B-02"),
    ("status", "Loan status table", "Status_by_Vintage (template shares omit active loans)",
     "COUNT / SUM GrossApproval by published LoanStatus", "-", "-", BANK_POP, "-", "Complete",
     "Template Status_by_Vintage share definition pending client decision D-08 (not changed)", "P-05"),
    ("chgoff_year", "Charge-offs by year", "ChargeOffsByVintage / ChgOffs grids (FOIA!AQ)",
     "Status group CHGOFF by year of ChargeOffDate; after the AsOfDate -> Date exceptions; no date -> undated",
     "-", "-", BANK_POP, STATUS_DEF, "Complete", TEMPLATE, "H-03"),
    # ---------------- benchmark (SBA)
    ("sba_cum_def", "SBA % Cum. Defaulted", "PerformanceSummary AE6 (and sub-group equivalents)",
     "SUMPRODUCT(industry cum_def, industry orig) / SUM(orig) = SUM charged-off original / SUM original",
     "Original amount of SBA loans with a ChargeOffDate", "Original amount of SBA loans", SBA_POP, DATE_DEF, "Complete",
     TEMPLATE + " (benchmark PRELIMINARY)", "B-01"),
    ("sba_severity", "SBA % Loss Severity", "PerformanceSummary AF6",
     "SUMPRODUCT(industry severity, industry defaulted count) / SUM(defaulted count)",
     "Industry severities weighted by defaulted loan count", "Defaulted loan count", SBA_POP, DATE_DEF,
     "Complete (faithful to template)", "Template construction differs from the bank's pooled severity; open client "
     "question - decision D-13 (not changed)", "B-05"),
    ("sba_cum_loss", "SBA % Cum. Loss", "PerformanceSummary AG6", "AE6 x AF6", "SBA % Cum. Defaulted",
     "(product with SBA % Loss Severity)", SBA_POP, DATE_DEF, "Complete (faithful to template)",
     "Template construction; pooled alternative is 0.15-0.18 pp lower - decision D-13 (not changed)", "B-05"),
    ("sba_cre", "SBA Non-CRE / CRE", "PerformanceSummary BH:CE (benchmark only)",
     "TermInMonths > 120 = CRE (term-based proxy, not collateral; term 0 = Non-CRE)", "-", "-", SBA_POP, DATE_DEF,
     "Partial", "Benchmark rule from Orig_v2; bank-side split and Compare pending decision D-06", "B-03"),
    ("comparison", "Bank vs SBA differences", "-", "Bank FY2000+ measure - SBA measure", "-", "-",
     FY_POP + " vs " + SBA_POP, "Bank: " + STATUS_DEF + "; SBA: " + DATE_DEF, "Partial",
     "Default definitions differ (status vs date) - disclosed; decision D-07", "B-04"),
    # ---------------- lending activity
    ("activity", "Lending activity (originations, charge-off events, industry x year)", "-",
     "By year/quarter of FirstDisbursementDate; disbursed after the AsOfDate -> Date exceptions", "-", "-", BANK_POP,
     STATUS_DEF, "Complete", "Application feature; under-$350,000 KPI approved 2026-12-01 (strictly below)", "D-01"),
]
FIELDS = ("key", "label", "workbook", "formula", "numerator", "denominator", "population", "default", "coverage",
          "approval", "tracker")
REGISTRY = [dict(zip(FIELDS, e)) for e in ENTRIES]
BY_KEY = {e["key"]: e for e in REGISTRY}

SECTION_KEYS = {
    "eligibility": ("eligible", "missing_fd", "analysis", "fy2000", "bench_population", "template_method"),
    "headline": ("loans", "orig", "guar", "unguar", "avg", "active", "active_orig", "age", "chgoff", "chgoff_orig",
                 "chgoff_amt", "cum_def", "severity", "cum_loss", "pif_pct", "purch_pct", "size_group", "subprogram",
                 "template_method"),
    "vintages": ("vintage", "loans", "orig", "active", "age", "chgoff", "chgoff_orig", "chgoff_amt", "cum_def",
                 "severity", "cum_loss", "purch_pct", "liquid_pct"),
    "industries": ("industry", "loans", "orig", "active", "chgoff", "chgoff_orig", "chgoff_amt", "cum_def", "severity",
                   "cum_loss"),
    "status": ("status", "chgoff_year"),
    "benchmark": ("fy2000", "bench_population", "cum_def", "severity", "cum_loss", "sba_cum_def", "sba_severity",
                  "sba_cum_loss", "sba_cre", "comparison"),
    "activity": ("activity",),
}


def for_section(section):
    return [BY_KEY[k] for k in SECTION_KEYS.get(section, ())]
