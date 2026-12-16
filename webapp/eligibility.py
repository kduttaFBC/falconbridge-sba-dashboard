"""Eligibility and population reconciliation (disclosure only; no figure elsewhere depends on it).

For one lender and one analysis: source records -> each exclusion (with the missing-disbursement-date records split
into undisbursed commitments and records that carry a payoff or charge-off date) -> eligible loans -> the analysis
population (horizon) -> the FY2000-onward comparison population -> the SBA benchmark populations; with the status
provenance of every LoanStatus and the information items the client asked about (NAICS "N/A" loans, disbursements
after the reporting date, the original FalconBridge template's headline population).

The eligibility rule itself is source_data.exclusion_reason (F-006, 15 December 2026: a payoff or charge-off dated
before the first disbursement also excludes the loan, lender and SBA benchmark alike). Every count here is reproduced by formulas in
the eligibility audit download (webapp/audit_export.py)."""
from . import generator_bridge as GB

C, S = GB.GC, GB.S
VERSION = "eligibility-1.0"

REASON_LABELS = {"blank LoanStatus": "LoanStatus blank",
                 "LoanStatus = CANCLD": "Cancelled (LoanStatus CANCLD)",
                 "blank FirstDisbursementDate": "No FirstDisbursementDate",
                 S.DATE_ORDER_REASON: "Paid in full or charged off before FirstDisbursementDate (client decision "
                                      "15 December 2026; excluded from the SBA benchmark too)"}
COMMIT = "Undisbursed commitment (LoanStatus COMMIT, no FirstDisbursementDate)"
MISSING_CO = "Missing FirstDisbursementDate: charged-off record (ChargeOffDate present)"
MISSING_PIF = "Missing FirstDisbursementDate: paid-in-full record (PaidInFullDate present)"
MISSING_OTHER = "Missing FirstDisbursementDate: other record"
DETAIL_ORDER = (COMMIT, MISSING_PIF, MISSING_CO, MISSING_OTHER)

RULE_SOURCE = {
    "lookup": "FalconBridge workbook Lookup!J:K (status group)",
    "COMMIT": "Excluded: no FirstDisbursementDate (application rule); the FalconBridge template's formulas also "
              "exclude LoanStatus COMMIT",
    "CANCLD": "Excluded: application rule (cancelled loans)",
    "blank": "Excluded: application rule (no LoanStatus)",
    "missing_fd": "Excluded: no FirstDisbursementDate (application rule)",
}
TEMPLATE_FIRST, TEMPLATE_LAST = C.TEMPLATE_HIDDEN_TAB_FIRST_YEAR, C.TEMPLATE_HIDDEN_TAB_LAST_YEAR


# Fields of an excluded record kept in the web process (dashboard cache): only those the reconciliation and the audit
# download's Loans sheet read, plus the precomputed stable loan reference - borrower fields are not kept
REF_FIELD = "_loan_ref"
KEEP_FIELDS = ("AsOfDate", "BankName", "BankState", "BankFDICNumber", "LocationID", "LoanStatus", "GrossApproval",
               "SBAGuaranteedApproval", "GrossChargeOffAmount", "ApprovalDate", "ApprovalFiscalYear",
               "FirstDisbursementDate", "PaidInFullDate", "ChargeOffDate", "TermInMonths", "NaicsCode",
               C.F_SECTOR, C.F_SUBPROGRAM, C.F_LOAN_STATUS, C.F_FIRST_DISBURSEMENT, C.F_AS_OF, S.EXCLUSION_FIELD)


def compact(excluded_rows, loan_ref):
    """Excluded records reduced to KEEP_FIELDS (+ the loan reference computed from the full record first)."""
    keep = tuple(dict.fromkeys(KEEP_FIELDS))
    return [dict({k: r[k] for k in keep if k in r}, **{REF_FIELD: loan_ref(r)}) for r in excluded_rows]


def _f(r, field):
    v = (r.get(field) or "").strip()
    return float(v) if v else 0.0


def _has(r, field):
    return bool((r.get(field) or "").strip())


def detail_of(r):
    """Reconciliation category of one excluded record (finer than, and always inside, its exclusion reason)."""
    reason = r[S.EXCLUSION_FIELD]
    if reason != "blank FirstDisbursementDate":
        return REASON_LABELS[reason]
    if r[C.F_LOAN_STATUS].strip() == "COMMIT":
        return COMMIT
    if _has(r, "ChargeOffDate"):
        return MISSING_CO
    if _has(r, "PaidInFullDate"):
        return MISSING_PIF
    return MISSING_OTHER


def _acc(rows):
    return {"loans": len(rows), "orig": sum(_f(r, "GrossApproval") for r in rows)}


def in_template_rows(r):
    """The original FalconBridge template's headline (row 6 = SUM of vintage rows 1991-2026, NaicsDescription not "N/A"):
    vintage = YEAR(FirstDisbursementDate), whatever the AsOfDate."""
    y = S.parse_date(r[C.F_FIRST_DISBURSEMENT]).year
    return TEMPLATE_FIRST <= y <= TEMPLATE_LAST and r[C.F_SECTOR] != C.NA_SECTOR


def reconcile(ext, rows, as_of, status_map, horizon, fy2000_total, bench_total, bench_population, sector_labels):
    """ext: source_data.extract_bank result; rows: the analysis population (horizon); fy2000_total / bench_total:
    the displayed bank FY2000+ and industry-matched SBA totals; bench_population: (loans, orig) of the SBA population."""
    excl = ext.get("excluded_rows", [])
    elig = ext["rows"]
    src = _acc(elig + excl)
    reasons = []
    for reason in REASON_LABELS:
        rs = [r for r in excl if r[S.EXCLUSION_FIELD] == reason]
        if not rs and reason not in ext["excluded"]:
            continue
        cats = []
        for cat in (DETAIL_ORDER if reason == "blank FirstDisbursementDate" else (REASON_LABELS[reason],)):
            cr = [r for r in rs if detail_of(r) == cat]
            if cr or reason != "blank FirstDisbursementDate":
                cats.append({"category": cat, **_acc(cr),
                             "chargeoff": sum(_f(r, "GrossChargeOffAmount") for r in cr)})
        reasons.append({"reason": reason, "label": REASON_LABELS[reason], **_acc(rs), "detail": cats})
    eligible = _acc(elig)
    analysis = _acc(rows)
    late = [r for r in rows if S.parse_date(r[C.F_FIRST_DISBURSEMENT]) > as_of]
    na = [r for r in rows if r[C.F_SECTOR] == C.NA_SECTOR]
    full = not (horizon and horizon.get("filter"))
    template = None
    if full:
        tr = [r for r in rows if in_template_rows(r)]
        m = sum(_f(r, "GrossApproval") for r in tr)
        co = [r for r in rows if status_map[r[C.F_LOAN_STATUS].strip()] == "CHGOFF"]
        template = {**_acc(tr), "defaulted_in_rows": sum(1 for r in tr if status_map[r[C.F_LOAN_STATUS].strip()] == "CHGOFF"),
                    "cum_def": sum(_f(r, "GrossApproval") for r in co) / m if m else None,
                    "cum_loss": sum(_f(r, "GrossChargeOffAmount") for r in co) / m if m else None,
                    "outside_rows_not_na": sum(1 for r in rows if not in_template_rows(r) and r[C.F_SECTOR] != C.NA_SECTOR)}
    statuses = {}
    for r in elig + excl:
        s = r[C.F_LOAN_STATUS].strip()
        e = statuses.setdefault(s, {"status": s or "(blank)", "records": 0, "eligible": 0})
        e["records"] += 1
        e["eligible"] += S.EXCLUSION_FIELD not in r
    for s, e in statuses.items():
        if s == "":
            e["group"], e["source"] = "excluded", RULE_SOURCE["blank"]
        elif s == C.CANCELLED_STATUS:
            e["group"], e["source"] = "excluded", RULE_SOURCE["CANCLD"]
        elif s == "COMMIT":
            e["group"], e["source"] = "excluded", RULE_SOURCE["COMMIT"]
        elif s in status_map:
            e["group"], e["source"] = status_map[s], RULE_SOURCE["lookup"]
            if e["records"] > e["eligible"]:
                e["source"] += ("; records without FirstDisbursementDate, or paid in full / charged off before it, "
                                "excluded (application rule)")
        else:
            e["group"], e["source"] = "not in Lookup", "Not in FalconBridge's Lookup table"
    excluded_total = sum(x["loans"] for x in reasons)
    return {
        "version": VERSION,
        "source": src, "exclusions": reasons, "excluded": {"loans": excluded_total,
                                                           "orig": sum(x["orig"] for x in reasons)},
        "eligible": eligible, "analysis": analysis,
        "outside_horizon": {"loans": eligible["loans"] - analysis["loans"], "orig": eligible["orig"] - analysis["orig"]},
        "fy2000": {"loans": fy2000_total.get("loans"), "orig": fy2000_total.get("orig")},
        "benchmark": {"industry_matched_loans": bench_total.get("loans"), "industry_matched_orig": bench_total.get("orig"),
                      "industries": len(sector_labels), "population_loans": bench_population[0],
                      "population_orig": bench_population[1]},
        "na": {**_acc(na), "defaulted": sum(1 for r in na if status_map[r[C.F_LOAN_STATUS].strip()] == "CHGOFF")},
        "date_exceptions": _acc(late),
        "template_method": template,
        "status_map": sorted(statuses.values(), key=lambda e: -e["records"]),
        "checks": {"source_minus_exclusions_equals_eligible": src["loans"] - excluded_total == eligible["loans"],
                   "detail_sums_to_reason": all(sum(c["loans"] for c in x["detail"]) == x["loans"] for x in reasons),
                   "excluded_counts_match_engine": all(ext["excluded"].get(x["reason"], 0) == x["loans"]
                                                       for x in reasons)},
        "full_history": full,
    }
