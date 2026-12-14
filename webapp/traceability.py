"""Metric requirement traceability: for every figure the dashboard and the audit downloads show, its FalconBridge
workbook requirement, formula, numerator, denominator, population, default definition, coverage and basis.

Static registry (documentation only; no calculation reads it). Coverage: Complete | Partial | Missing | Defective |
Dependent on unavailable data. Basis: the public-safe statement of where each definition comes from. The internal approval status (client
decisions, evidence located) is kept in the private requirements tracker, never in the application: these texts are
shown on the public site and in audit downloads. Requirement IDs are opaque references to that tracker."""
VERSION = "traceability-1.0"

BANK_POP = "Analysis population: the lender's eligible loans approved in the analysis horizon (Full history: all)"
FY_POP = "Analysis population restricted to ApprovalFiscalYear >= 2000 (benchmark comparison basis)"
SBA_POP = ("SBA 7(a) loans approved FY2000 onward, not CANCLD, with a FirstDisbursementDate, in the lender's industries "
           "(within the analysis horizon when one is selected)")
STATUS_DEF = "Defaulted = status group CHGOFF (LoanStatus CHGOFF or CLSLN, FalconBridge Lookup!J:K)"
DATE_DEF = "Defaulted = ChargeOffDate present"
TEMPLATE = "FalconBridge template formula"
NA_NOTE = "Includes loans whose NaicsDescription is 'N/A' (the original template's row totals exclude them; disclosed)"

# key, label, workbook requirement, formula, numerator, denominator, population, default, coverage, approval, tracker
ENTRIES = [
    # ---------------- eligibility and populations
    ("eligible", "Eligible loans", "FOIA tab rows (template formulas exclude LoanStatus COMMIT)",
     "Lender records minus: LoanStatus blank; LoanStatus CANCLD; FirstDisbursementDate blank", "-", "-",
     "Lender's records in the SBA FOIA release (BankName, BankState, FDIC certificate, LocationIDs)", "-", "Complete",
     "LoanStatus COMMIT: template criterion. LoanStatus CANCLD, blank LoanStatus, blank FirstDisbursementDate: "
     "application rules (disclosed)", "E-01..E-03"),
    ("missing_fd", "Records without FirstDisbursementDate that carry a payoff or charge-off date", "-",
     "Excluded with the blank-FirstDisbursementDate rule; shown separately from undisbursed commitments", "-", "-",
     "Excluded records", "-", "Partial", "Excluded with the blank-FirstDisbursementDate rule (disclosed; under review)", "E-03"),
    ("analysis", "Analysis population", "-", "Eligible loans with ApprovalDate in the analysis horizon window", "-", "-",
     BANK_POP, "-", "Complete", "Application feature (analysis horizon)", "-"),
    ("fy2000", "FY2000-onward comparison population", "Benchmark basis (FalconBridge benchmark workbook: FY2000 onward)",
     "Analysis population with ApprovalFiscalYear >= 2000", "-", "-", FY_POP, "-", "Complete",
     "Benchmark comparison basis: FY2000 onward", "B-04"),
    ("bench_population", "SBA benchmark population", "FalconBridge benchmark workbook (Combined_Sector / Combined_Vintage)",
     "SBA loans: ApprovalFiscalYear >= 2000, LoanStatus not CANCLD, FirstDisbursementDate present", "-", "-", SBA_POP,
     DATE_DEF, "Complete", "Benchmark methodology preliminary (under review)",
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
     "Complete", TEMPLATE + " with data-quality controls F1/F2 (average over loans with a valid age)", "H-01"),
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
     "Complete (vintage rows 1991-1999 corrected)", "Template LIQUID formula; vintage rows 1991-1999 corrected to it "
     "(they held the cumulative-loss formula or divided by the loan count; correction approved 2026-12-02)", "P-03"),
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
     "Template share definition retained (under review)", "P-05"),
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
     "Complete (faithful to template)", "Template construction: industry severities weighted by defaulted loan count "
     "(under review)", "B-05"),
    ("sba_cum_loss", "SBA % Cum. Loss", "PerformanceSummary AG6", "AE6 x AF6", "SBA % Cum. Defaulted",
     "(product with SBA % Loss Severity)", SBA_POP, DATE_DEF, "Complete (faithful to template)",
     "Template construction: SBA % Cum. Defaulted x SBA % Loss Severity (under review)", "B-05"),
    ("sba_cre", "SBA Non-CRE / CRE", "PerformanceSummary BH:CE (benchmark only)",
     "TermInMonths > 120 = CRE (term-based proxy, not collateral; term 0 = Non-CRE)", "-", "-", SBA_POP, DATE_DEF,
     "Partial", "Benchmark term-based rule; bank-side split not shown (under review)", "B-03"),
    ("comparison", "Bank vs SBA differences", "-", "Bank FY2000+ measure - SBA measure", "-", "-",
     FY_POP + " vs " + SBA_POP, "Bank: " + STATUS_DEF + "; SBA: " + DATE_DEF, "Partial",
     "Bank and SBA default definitions differ (status vs date) - disclosed", "B-04"),
    # ---------------- lending activity
    ("activity", "Lending activity (originations, charge-off events, industry x year)", "-",
     "By year/quarter of FirstDisbursementDate; disbursed after the AsOfDate -> Date exceptions", "-", "-", BANK_POP,
     STATUS_DEF, "Complete", "Application feature; the under-$350,000 KPI counts loans strictly below $350,000", "D-01"),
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


# §9.12 consolidated criteria: the same entries with the population texts of the FirstDisbursementDate basis
CONSOLIDATED_TEXT = {
    BANK_POP: "Analysis population: the lender's eligible loans first disbursed in the analysis horizon, in the selected "
              "loan segment, with the selected N/A option (Full history: every disbursement year)",
    FY_POP: "Analysis population restricted to FirstDisbursementDate on or after 1999-10-01 (benchmark comparison basis)",
    SBA_POP: "SBA 7(a) loans first disbursed on or after 1999-10-01, not CANCLD, in the lender's industries, selected by "
             "the same analysis horizon, loan segment and N/A option",
    "Eligible loans with ApprovalDate in the analysis horizon window":
        "Eligible loans with FirstDisbursementDate in the analysis horizon window, in the selected loan segment, with "
        "the selected N/A option",
    "Analysis population with ApprovalFiscalYear >= 2000": "Analysis population with FirstDisbursementDate >= 1999-10-01",
    "SBA loans: ApprovalFiscalYear >= 2000, LoanStatus not CANCLD, FirstDisbursementDate present":
        "SBA loans: FirstDisbursementDate >= 1999-10-01, LoanStatus not CANCLD, the same horizon, loan segment and N/A "
        "option",
}


def for_section(section, consolidated=False):
    out = [BY_KEY[k] for k in SECTION_KEYS.get(section, ())]
    if consolidated:
        out = [{k: CONSOLIDATED_TEXT.get(v, v) if isinstance(v, str) else v for k, v in e.items()} for e in out]
    return out
